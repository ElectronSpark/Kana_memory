"""Sharded (v2) teaching packs: lazy item decoding and file-level checksums."""
from contextlib import closing
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

from kanamemory import content_pack
from kanamemory.content_pack import (ContentPackError, ShardedNamespace, clear_cache, load_namespace,
                                    namespace_document, shard_index, validate_installed_pack, validate_pack)

_ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("build_teaching_content", _ROOT / "tools/build_teaching_content.py")
_BUILDER = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_BUILDER)

PRACTICE = {
    "schema_version": 1,
    "revision": "synthetic-v1",
    "items": {
        "word:a": {"item_fingerprint": "f" * 64, "item_revision": "1",
                   "templates": {"vocab_meaning": [{"prompt": "a"}], "vocab_recall": []},
                   "history": {}, "contexts": {}},
        "word:b": {"item_fingerprint": "e" * 64, "item_revision": "2",
                   "templates": {"vocab_meaning": [{"prompt": "b", "pair": (1, 2)}]}},
    },
    "provenance": [{"source": "synthetic", "tags": {"x", "y"}}],
    "template_retirements": {"word:a": {}},
}


def _write(source, name, value):
    source.mkdir(exist_ok=True)
    (source / (name + ".json")).write_text(json.dumps(namespace_document(name, value)), encoding="utf-8")


@pytest.fixture
def pack(tmp_path, monkeypatch):
    source, path = tmp_path / "source", tmp_path / "teaching.sqlite3"
    _write(source, "varied_practice", PRACTICE)
    _write(source, "lesson", {"values": [1, (2, 3)]})
    _BUILDER.build(source, path, profile="demo")
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(path))
    clear_cache()
    yield path
    clear_cache()


def test_inventory_scan_does_not_pin_unused_lessons(pack):
    content = load_namespace("varied_practice")
    assert isinstance(content, ShardedNamespace)
    assert content.read_item_once("absent") is None
    assert content.read_item_once("word:b") == PRACTICE["items"]["word:b"]
    assert not content.loaded_keys()
    resident = content["items"]["word:a"]
    assert content.read_item_once("word:a") is resident
    assert content.loaded_keys() == {"items/word:a"}


@pytest.mark.parametrize("layout", ["legacy", "sharded"])
def test_optional_audio_namespaces_round_trip_and_remain_per_lesson(tmp_path, monkeypatch, layout):
    from kanamemory import listening_replies, reviewed_audio

    source, path = tmp_path / "source", tmp_path / "speech.sqlite3"
    data = {
        reviewed_audio.NAMESPACE: {"vocab_meaning": {"0" * 64: {
            "target": "日本語", "reading": "にほんご", "parts": ["にほん", "ご"], "pause_ms": [120]}}},
        listening_replies.NAMESPACE: {"listening_comprehension": {"1" * 64: {
            "question": "在哪里？", "accepted": ["学校"], "partial": [], "indeterminate": [], "wrong": ["车站"]}}},
    }
    for name, row in data.items():
        _write(source, name, {"schema_version": 1, "items": {"word:a": row, "word:b": row}})
    _BUILDER.build(source, path, profile="demo", layout=layout)
    validate_pack(path, deep=True)
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(path))
    clear_cache()
    try:
        for name, row in data.items():
            value = load_namespace(name)
            assert value["schema_version"] == 1 and value["items"]["word:b"] == row
            if layout == "sharded":
                assert isinstance(value, ShardedNamespace)
                assert value.loaded_keys() == {"schema_version", "items/word:b"}
    finally:
        clear_cache()


def _tamper(path, sql, *args):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(sql, args)
        connection.commit()
    clear_cache()


def test_sharded_namespace_equals_source_and_decodes_items_on_first_access(pack, monkeypatch):
    reads = []
    original = content_pack._read_shard
    monkeypatch.setattr(content_pack, "_read_shard",
                        lambda path, name, key, sha, size: reads.append(key) or original(path, name, key, sha, size))
    value = load_namespace("varied_practice", {})
    assert isinstance(value, ShardedNamespace) and reads == []
    assert list(value) == list(PRACTICE) and list(value["items"]) == ["word:a", "word:b"]
    assert "word:a" in value["items"] and "missing" not in value["items"] and reads == []
    assert value.get("schema_version") == 1 and reads == ["top:schema_version"]
    record = value.get("items", {}).get("word:b", {})
    assert record == PRACTICE["items"]["word:b"] and type(record["templates"]["vocab_meaning"][0]["pair"]) is tuple
    assert reads == ["top:schema_version", "item:word:b"]
    assert value["items"].get("word:b") is record and reads.count("item:word:b") == 1
    assert value["items"].get("unknown", {}) == {}
    assert value.loaded_keys() == {"schema_version", "items/word:b"}
    # Equality, deepcopy and a full walk match the plain source mapping.
    assert value == PRACTICE
    copied = deepcopy(value)
    assert type(copied) is dict and type(copied["items"]) is dict and copied == PRACTICE
    copied["template_retirements"]["word:b"] = {}
    assert "word:b" not in value["template_retirements"]
    with pytest.raises(TypeError):
        value["items"] = {}


def test_whole_namespaces_decode_fresh_and_remain_isolated(pack):
    first = load_namespace("lesson")
    assert first == {"values": [1, (2, 3)]} and type(first) is dict
    first["values"].append(9)
    assert load_namespace("lesson") == {"values": [1, (2, 3)]}
    assert load_namespace("absent", {"x": []}) == {"x": []}


def test_separate_loads_do_not_share_decoded_records(pack):
    one, two = load_namespace("varied_practice"), load_namespace("varied_practice")
    one["items"]["word:a"]["templates"]["vocab_recall"].append("local edit")
    assert two["items"]["word:a"]["templates"]["vocab_recall"] == []


def test_startup_validation_reads_manifest_only_and_shards_are_checked_when_read(pack):
    result = validate_installed_pack()
    assert result["version"] == "2" and result["namespace_count"] == 2
    assert result["shard_count"] == 1 + 4 + 2  # lesson, four top-level keys, two items
    assert result["manifest_sha256"] == result["content_sha256"]
    assert validate_pack(pack, deep=True)["shard_count"] == result["shard_count"]
    assert shard_index("varied_practice") == {"vocab_meaning": {"f" * 64: "word:a", "e" * 64: "word:b"},
                                              "vocab_recall": {"f" * 64: "word:a"}}
    assert shard_index("lesson") == {}


def _same_size_tamper(path):
    with closing(sqlite3.connect(path)) as connection:
        raw = connection.execute("SELECT payload FROM shard WHERE shard_key='item:word:b'").fetchone()[0]
    changed = raw.replace(b'"b"', b'"c"', 1)
    assert changed != raw and len(changed) == len(raw)
    _tamper(path, "UPDATE shard SET payload=? WHERE shard_key='item:word:b'", changed)


def test_tampered_shard_is_rejected_on_access_and_by_deep_validation(pack):
    _same_size_tamper(pack)
    validate_pack(pack)  # Same size and an intact manifest: startup stays cheap.
    with pytest.raises(ContentPackError, match="checksum"):
        validate_pack(pack, deep=True)
    value = load_namespace("varied_practice")
    assert value["items"]["word:a"]["item_revision"] == "1"
    with pytest.raises(ContentPackError, match="checksum"):
        value["items"]["word:b"]


def test_shard_already_loaded_before_tampering_is_not_reread(pack):
    value = load_namespace("varied_practice")
    record = value["items"]["word:b"]
    _same_size_tamper(pack)
    assert value["items"]["word:b"] is record


def test_batch_reads_only_requested_items_and_reuse_their_decoded_values(pack, monkeypatch):
    value = load_namespace("varied_practice")
    decoded = []
    decode = content_pack._decode_payload

    def counted(payload, sha, size):
        decoded.append(sha)
        return decode(payload, sha, size)

    monkeypatch.setattr(content_pack, "_decode_payload", counted)
    value.prefetch_items(["missing", "word:b", "word:a", "word:b"], include=lambda key: key == "word:b")
    assert value.loaded_keys() == {"items/word:b"}
    assert value["items"]["word:b"] == PRACTICE["items"]["word:b"]
    value.prefetch_items(["word:b"], include=lambda _: pytest.fail("Already cached"))
    assert len(decoded) == 1


def test_batch_read_still_rejects_same_size_shard_corruption(pack):
    _same_size_tamper(pack)
    value = load_namespace("varied_practice")
    with pytest.raises(ContentPackError, match="checksum"):
        value.prefetch_items(["word:b"])
    assert "items/word:b" not in value.loaded_keys()
    with pytest.raises(ContentPackError, match="checksum"):
        value.prefetch_items(["word:b"], project=bool)
    assert value.item_projection("word:b", bool) is None


def test_batch_projection_keeps_only_the_needed_result_and_leaves_rebuild_available(pack):
    value = load_namespace("varied_practice")

    def has_recall(record):
        return "vocab_recall" in record["templates"]

    value.prefetch_items(["word:a", "word:b"], project=has_recall)
    assert value.loaded_keys() == set()
    assert value.item_projection("word:a", has_recall) is True
    assert value.item_projection("word:b", has_recall) is False
    assert value.item_projection("missing", has_recall) is None
    assert value["items"]["word:b"] == PRACTICE["items"]["word:b"]
    assert value.loaded_keys() == {"items/word:b"}
    assert value.item_projection("word:b", has_recall) is None


def test_foreground_item_lookup_can_finish_while_worker_projects_a_distinct_shard(pack):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    value = load_namespace("varied_practice")
    started, release = Event(), Event()

    def check(record):
        started.set()
        assert release.wait(5)
        return bool(record)

    with ThreadPoolExecutor(max_workers=2) as executor:
        background = executor.submit(value.prefetch_items, ["word:b"], project=check)
        try:
            assert started.wait(5)
            foreground = executor.submit(lambda: value["items"]["word:a"])
            assert foreground.result(timeout=2) == PRACTICE["items"]["word:a"]
        finally:
            release.set()
        background.result(timeout=5)


@pytest.mark.parametrize("tampering", [
    "UPDATE shard SET payload=payload||X'20' WHERE shard_key='item:word:a'",
    "UPDATE shard SET sha256='" + "0" * 64 + "' WHERE shard_key='item:word:a'",
    "UPDATE shard SET kinds_json='[\"vocab_recall\"]' WHERE shard_key='item:word:b'",
    "UPDATE shard SET item_fingerprint='" + "1" * 64 + "' WHERE shard_key='item:word:b'",
    "DELETE FROM shard WHERE shard_key='item:word:b'",
    "DELETE FROM shard WHERE shard_key='top:provenance'",
    "DELETE FROM shard WHERE namespace='lesson'",
    "INSERT INTO shard SELECT namespace,'item:word:z',99,kinds_json,item_fingerprint,size,sha256,payload "
    "FROM shard WHERE shard_key='item:word:a'",
    "UPDATE namespace SET structure_json='{\"top\":[\"items\"],\"items_key\":\"items\"}' WHERE name='varied_practice'",
    "UPDATE namespace SET layout='whole' WHERE name='varied_practice'",
    "UPDATE metadata SET value='" + "2" * 64 + "' WHERE key='manifest_sha256'",
    "DELETE FROM metadata WHERE key='manifest_sha256'",
    "UPDATE metadata SET value='personal' WHERE key='profile'",
    "UPDATE metadata SET value='3' WHERE key='version'",
])
def test_broken_manifest_missing_or_extra_shard_rejects_the_pack(pack, tampering):
    _tamper(pack, tampering)
    with pytest.raises(ContentPackError):
        validate_pack(pack)
    with pytest.raises(ContentPackError):
        load_namespace("lesson", {})


def test_pack_replacement_refreshes_manifest(pack, tmp_path):
    source = tmp_path / "source"
    _write(source, "lesson", {"values": [5]})
    _BUILDER.build(source, pack, profile="demo")
    assert load_namespace("lesson") == {"values": [5]}


def test_namespace_not_eligible_for_sharding_stays_whole(tmp_path, monkeypatch):
    source, path = tmp_path / "source", tmp_path / "teaching.sqlite3"
    _write(source, "context_choice", {"items": ["not", "records"]})
    _BUILDER.build(source, path, profile="demo")
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(path))
    clear_cache()
    assert load_namespace("context_choice") == {"items": ["not", "records"]}
    clear_cache()


@pytest.mark.parametrize("versions,level", [
    ({"vocab_usage": [51, 52]}, "lesson fingerprint"),
    ({"f" * 64: {"vocab_meaning": ["c" * 64]}, "vocab_usage": [51]}, "lesson fingerprint"),
    ({"f" * 64: [51]}, "question kind map"),
    ({"f" * 64: {"": []}}, "question kind"),
    ({"f" * 64: {"vocab_usage": "c" * 64}}, "template fingerprint list"),
    ({"f" * 64: {"vocab_usage": ["c" * 64, 51]}}, "invalid template fingerprint"),
    ({"f" * 64: {"vocab_usage": ["x" * 64]}}, "invalid template fingerprint"),
    ([], "version map"),
])
def test_build_rejects_misbound_retirements_without_replacing_pack(tmp_path, versions, level):
    source, path = tmp_path / "source", tmp_path / "pack.sqlite3"
    _write(source, "varied_practice", PRACTICE)
    _BUILDER.build(source, path, profile="demo")
    original = path.read_bytes()
    bad = dict(PRACTICE, template_retirements={"word:a": versions})
    _write(source, "varied_practice", bad)
    with pytest.raises(ContentPackError, match=f"template_retirements.*word:a.*{level}"):
        _BUILDER.build(source, path, profile="demo")
    assert path.read_bytes() == original


@pytest.mark.parametrize("layout", [{"layout": "legacy"}, {"shard": ()}, {}])
def test_retirement_checks_cover_deep_validation_and_incremental_copy(tmp_path, monkeypatch, layout):
    source, path = tmp_path / "source", tmp_path / "old.sqlite3"
    monkeypatch.setattr(_BUILDER, "_CACHE_DIR", tmp_path / "cache")
    bad = dict(PRACTICE, template_retirements={"word:a": {"vocab_usage": [51]}})
    _write(source, "varied_practice", bad)
    _write(source, "lesson", {"values": [1]})
    # Simulate a correctly checksummed pack made before the deep check existed.
    with monkeypatch.context() as old:
        old.setattr(content_pack, "_validate_template_retirements", lambda table: None)
        _BUILDER.build(source, path, profile="demo", **layout)
    validate_pack(path, deep=False)
    for names in (None, {"lesson"}):
        with pytest.raises(ContentPackError, match="template_retirements.*word:a"):
            validate_pack(path, deep=True, deep_namespaces=names)
    if layout.get("layout") != "legacy":
        assert _BUILDER._open_reuse_base(path)
        _write(source, "lesson", {"values": [2]})
        dest = tmp_path / "next.sqlite3"
        with pytest.raises(ContentPackError, match="template_retirements.*word:a"):
            _BUILDER.build(source, dest, profile="demo", reuse_pack=path, **layout)
        assert not dest.exists()


def test_retirement_history_and_empty_lists_survive_incremental_build(tmp_path, monkeypatch):
    monkeypatch.setattr(_BUILDER, "_CACHE_DIR", tmp_path / "cache")
    source, path = tmp_path / "source", tmp_path / "pack.sqlite3"
    history = {"word:a": {"f" * 64: {"vocab_usage": []}, "b" * 64: {"old_kind": ["d" * 64]}}}
    _write(source, "varied_practice", dict(PRACTICE, template_retirements=history))
    _BUILDER.build(source, path, profile="demo")
    dest = tmp_path / "copy.sqlite3"
    result = _BUILDER.build(source, dest, profile="demo", reuse_pack=path)
    assert result["reused_namespaces"] == 1
    assert validate_pack(dest, deep=True)["content_sha256"] == validate_pack(path)["content_sha256"]
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(dest))
    with content_pack.bundled_resources(tmp_path):
        assert load_namespace("varied_practice")["template_retirements"] == history


def test_reuse_pack_matches_cold_build_and_rejects_tampered_base(tmp_path):
    source = tmp_path / "source"
    _write(source, "varied_practice", PRACTICE)
    _write(source, "lesson", {"values": [1, (2, 3)]})
    cold = tmp_path / "cold.sqlite3"
    cold_meta = _BUILDER.build(source, cold, profile="demo")

    reused_same = tmp_path / "reused_same.sqlite3"
    same_meta = _BUILDER.build(source, reused_same, profile="demo", reuse_pack=cold)
    assert same_meta["content_sha256"] == cold_meta["content_sha256"]
    assert same_meta["reused_namespaces"] == 2
    validate_pack(reused_same, deep=True)

    _write(source, "lesson", {"values": [1, (2, 3), 4]})
    updated_cold = tmp_path / "updated_cold.sqlite3"
    updated_cold_meta = _BUILDER.build(source, updated_cold, profile="demo")
    reused_partial = tmp_path / "reused_partial.sqlite3"
    partial_meta = _BUILDER.build(source, reused_partial, profile="demo", reuse_pack=cold)
    assert partial_meta["content_sha256"] == updated_cold_meta["content_sha256"]
    assert partial_meta["reused_namespaces"] == 1
    validate_pack(reused_partial, deep=True)

    # Size-changing corruption in reuse_pack causes safe fallback to a full clean rebuild.
    _tamper(cold, "UPDATE shard SET payload=X'00' WHERE namespace='varied_practice' AND shard_key='item:word:a'")
    rebuilt = tmp_path / "fallback.sqlite3"
    fallback_meta = _BUILDER.build(source, rebuilt, profile="demo", reuse_pack=cold)
    assert "reused_namespaces" not in fallback_meta
    assert fallback_meta["content_sha256"] == updated_cold_meta["content_sha256"]
    validate_pack(rebuilt, deep=True)

    # Same-size 1-byte flip in a reused shard must still fail final sha256 validation (never written).
    fresh_base = tmp_path / "fresh_base.sqlite3"
    _BUILDER.build(source, fresh_base, profile="demo")
    with closing(sqlite3.connect(fresh_base)) as conn:
        raw_blob = conn.execute(
            "SELECT payload FROM shard WHERE namespace='varied_practice' AND shard_key='item:word:a'"
        ).fetchone()[0]
    flipped = bytes([raw_blob[0] ^ 0x01]) + raw_blob[1:]
    _tamper(fresh_base, "UPDATE shard SET payload=? WHERE namespace='varied_practice' AND shard_key='item:word:a'",
            flipped)
    bad_out = tmp_path / "bad.sqlite3"
    with pytest.raises(ContentPackError):
        _BUILDER.build(source, bad_out, profile="demo", reuse_pack=fresh_base)
    assert not bad_out.exists()


@pytest.mark.parametrize("layout", ["legacy", "sharded"])
def test_partial_rebuild_rechecks_crosslinks_and_preserves_installed_db(tmp_path, layout):
    from kanamemory.learning_questions import template_fingerprint
    template = dict(prompt="昨日は（　）。", answer="食べた", input_mode="text")
    src, dest = tmp_path / "source", tmp_path / "test.db"
    source = deepcopy(PRACTICE)
    source["items"]["word:a"]["templates"] = {"vocab_usage": [template]}
    _write(src, "varied_practice", source)
    _BUILDER.build(src, dest, layout=layout, profile="demo")
    old = dest.read_bytes()
    def update(sha):
        table = {"schema_version": 1, "items": {"word:a": {"vocab_usage": {sha: {"fields": {"prompt": [[0, 99, "きのう", -1]]}}}}}}
        _write(src, "question_readings", table)
        _BUILDER.build(src, dest, layout=layout, profile="demo",
                       reuse_pack=dest if layout == "sharded" else None)
    with pytest.raises(ContentPackError, match="prompt"):
        update(template_fingerprint(template))
    assert dest.read_bytes() == old
    update("0" * 64)
    rows = []
    validate_pack(dest, deep=True, deep_namespaces=set(), link_review=rows)
    assert {"unmatched_source", "missing_reading"} <= {r["reason"] for r in rows}
