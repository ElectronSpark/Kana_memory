"""File formatting must not make a valid example export impossible to import."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory.example_catalogue import bundled_example_pack
from kanamemory.example_store import (
    BUNDLED_LIMITS, ExampleStore, MAX_BYTES, MAX_EXAMPLES, MAX_IMPORT_BYTES,
    empty_pack, parse_pack, serialize_pack, validate_pack,
)
from kanamemory.learning_content import learning_items
from kanamemory.example_ui import ExampleUIMixin
from support import example_support as _es
from support.example_store_support import snapshot
from support.learning_store_fixtures import stores, item, question, START


@pytest.fixture(scope="module")
def complete_material():
    items = learning_items()
    return items, bundled_example_pack(items)


@pytest.fixture(scope="module")
def exchange_material(complete_material):
    """One learner-sized batch, keeping every link attached to the chosen examples."""
    items, pack = complete_material
    examples = pack["examples"][:128]
    ids = {row["id"] for row in examples}
    refs = [row for row in pack["references"] if row["example_id"] in ids]
    assert examples and refs
    return items, {**pack, "examples": examples, "references": refs}


def test_complete_material_uses_the_bundled_budget(complete_material):
    items, pack = complete_material
    assert validate_pack(pack, items, limits=BUNDLED_LIMITS) == pack
    if len(pack["examples"]) > MAX_EXAMPLES:
        with pytest.raises(ValueError, match="超出范围|32 MiB"):
            serialize_pack(pack)


def test_learner_row_limit_roundtrips_at_the_boundary_and_rejects_one_more():
    pack = empty_pack()
    pack["examples"] = [{"id": f"e{i}", "revision": "1", "text": "例。"} for i in range(MAX_EXAMPLES)]
    assert parse_pack(serialize_pack(pack)) == pack
    pack["examples"].append({"id": "overflow", "revision": "1", "text": "例。"})
    with pytest.raises(ValueError, match="数量超出范围"):
        parse_pack(json.dumps(pack))
    with pytest.raises(ValueError, match="数量超出范围"):
        serialize_pack(pack)


def test_pretty_batch_roundtrip_preserves_learning_and_drafts(stores, exchange_material):
    store, learning = stores
    items, pack = exchange_material
    # Keep a real pending learning record alongside the material import.
    saved_item = item("grammar:exchange-preserved")
    learning.enroll(saved_item, now=START)
    saved_question = question(saved_item["id"], "exchange-pending")
    learning.append_questions([saved_question], now=START)
    learning.save_draft(saved_question["id"], {"answer": "未完成的草稿"})
    before = snapshot(store)
    pretty = json.dumps(pack, ensure_ascii=False, indent=2).encode("utf-8")
    # Pretty and compact forms of a valid learner batch must both import.
    assert len(serialize_pack(pack)) < len(pretty) <= MAX_IMPORT_BYTES
    decoded = parse_pack(pretty, items)
    assert decoded == pack
    resources = ExampleStore(store, learning, items, bundled_pack=empty_pack())
    resources.import_pack(decoded)
    exported = serialize_pack(resources.export_pack())
    assert len(exported) <= MAX_BYTES
    assert parse_pack(exported, items) == pack
    changes = store._db.total_changes
    resources.import_pack(parse_pack(exported, items))
    assert store._db.total_changes == changes
    assert snapshot(store) == before
    assert learning.history() == []


def test_batch_import_deduplicates_and_full_export_roundtrips(stores, exchange_material):
    store, learning = stores
    items, pack = exchange_material
    resources = ExampleStore(store, learning, items, bundled_pack=pack)
    before = snapshot(store)
    assert resources.import_pack(pack) == {"examples": 0, "references": 0}
    assert parse_pack(serialize_pack(resources.export_pack(include_bundled=True)), items) == pack
    assert snapshot(store) == before


def test_ui_exports_compact_and_reads_the_legacy_pretty_file(exchange_material):
    _, pack = exchange_material
    captured = []
    pretty = json.dumps(pack, ensure_ascii=False, indent=2).encode("utf-8")

    async def export_backup(data, filename):
        captured.append(data)
        return True

    async def import_backup():
        return pretty

    app = SimpleNamespace(
        example_store=lambda: SimpleNamespace(export_pack=lambda: pack),
        platform=SimpleNamespace(export_backup=export_backup, import_backup=import_backup),
        alert=Mock(), _page_token=1,
        preview_example_import=Mock(),
    )
    _es.set_json_input(app, SimpleNamespace(value=""))
    # The platform stubs complete without I/O. Drive the coroutine directly;
    # Windows' event-loop socketpair is unavailable in restricted test hosts.
    with pytest.raises(StopIteration):
        ExampleUIMixin.export_examples(app).send(None)
    assert len(captured[0]) <= MAX_BYTES
    assert json.loads(captured[0]) == pack
    with pytest.raises(StopIteration):
        ExampleUIMixin.read_examples(app).send(None)
    assert _es.json_input(app).value == pretty.decode("utf-8")
    app.preview_example_import.assert_called_once()
    app.alert.assert_called_once_with('已导出例句与关联。')


@pytest.mark.parametrize("encoding", ["bytes", "unicode-text"])
def test_oversized_raw_input_is_rejected_before_json_parsing(encoding):
    raw = (b" " * (MAX_IMPORT_BYTES + 1) if encoding == "bytes"
           else "界" * (MAX_IMPORT_BYTES // 3 + 1))
    with pytest.raises(ValueError, match="32 MiB"):
        parse_pack(raw)


def test_exact_raw_boundary_and_utf8_bom_remain_valid():
    encoded = serialize_pack(empty_pack())
    at_limit = encoded + b" " * (MAX_IMPORT_BYTES - len(encoded))
    assert parse_pack(at_limit) == empty_pack()
    assert parse_pack(b"\xef\xbb\xbf" + encoded) == empty_pack()
    assert parse_pack("\ufeff" + encoded.decode("utf-8")) == empty_pack()


def test_larger_file_allowance_does_not_raise_the_normalized_material_limit():
    pack = {**empty_pack(), "extra": "x" * MAX_BYTES}
    with pytest.raises(ValueError, match="例句材料超过 32 MiB"):
        serialize_pack(pack)
    # Both budgets are 32 MiB. Text within the raw allowance can still
    # normalize above it (1e15 -> 1000000000000000.0) and is rejected.
    count = MAX_BYTES // 19 + 1
    raw = (json.dumps(empty_pack())[:-1] + ', "extra": [' + ",".join(["1e15"] * count) + "]}").encode()
    assert len(raw) < MAX_IMPORT_BYTES and MAX_BYTES <= count * 19
    with pytest.raises(ValueError, match="例句材料超过 32 MiB"):
        parse_pack(raw)


def test_export_validates_and_import_preview_preserves_explicit_review_gate():
    with pytest.raises(ValueError, match="格式"):
        serialize_pack({**empty_pack(), "format": "wrong"})
    omitted = empty_pack()
    del omitted["status"]
    raw = json.dumps(omitted)
    assert parse_pack(raw)["status"] == "reviewed"  # legacy API compatibility
    with pytest.raises(ValueError, match="审核状态"):
        parse_pack(raw, require_status=True)
    draft = {**empty_pack(), "status": "draft"}
    assert parse_pack(serialize_pack(draft), require_status=True)["status"] == "draft"
