"""Resource refresh caching must not cache learning progress or skip validation."""
from copy import deepcopy
import hashlib
import json
import sqlite3
import unicodedata

import pytest

from kanamemory import example_store as module
from kanamemory.example_store import ExampleStore, SETTING, empty_pack, example_id_for, reference_id_for
from support.example_store_support import pack
from support.example_store_support import reference
from support.example_store_support import snapshot
from support.example_store_support import targets
from support.learning_store_fixtures import stores, question, ready, START


def unexpected_rebuild(*args, **kwargs):
    raise AssertionError("Unchanged resources must not be revalidated or merged")


def test_empty_custom_is_validated_once_and_bundle_views_are_detached(stores, monkeypatch):
    store, learning = stores
    calls = []
    original_validate = module.validate_pack

    def tracked_validate(value, *args, **kwargs):
        calls.append(deepcopy(value))
        return original_validate(value, *args, **kwargs)

    monkeypatch.setattr(module, "validate_pack", tracked_validate)
    monkeypatch.setattr(module, "_merge_packs", unexpected_rebuild)
    value = pack()
    resources = ExampleStore(store, learning, targets(), value)
    assert calls == [value, empty_pack()]
    eid = value["examples"][0]["id"]
    assert resources.examples[eid] is resources.bundled["examples"][0]
    before = deepcopy(resources.bundled)

    resources.get(eid)["source_ids"].append("changed")
    resources.references(eid)[0]["spans"][0]["quote"] = "changed"
    resources.for_item("grammar:topic")[0]["reference_options"][0]["hint"].clear()
    resources.all_examples()[0]["reference"]["spans"].clear()
    resources.export_pack()["examples"].append({})
    assert resources.bundled == before
    resources.refresh()
    assert calls == [value, empty_pack()]


@pytest.mark.parametrize("custom", [False, True])
def test_learning_writes_reuse_resources_but_update_ranking_and_status(stores, monkeypatch, custom):
    store, learning = stores
    value = pack()
    second = {**value["examples"][0], "id": example_id_for("私は先生です。"),
              "text": "私は先生です。", "translation": "我是老师。"}
    value["examples"].append(second)
    value["references"].extend([
        reference(second, "grammar:topic", "は"),
        reference(second, "grammar:polite", "です"),
    ])
    if custom:
        store.set_setting(SETTING, value)
    resources = ExampleStore(store, learning, targets(), empty_pack() if custom else value)
    old_examples, old_refs = resources.examples, resources.refs
    old_token = resources._token
    assert all(row["score"] == 0 for row in resources.for_item("grammar:topic"))
    monkeypatch.setattr(module, "validate_pack", unexpected_rebuild)
    monkeypatch.setattr(module, "_merge_packs", unexpected_rebuild)

    target = targets()[1]
    learning.enroll(target, now=START)
    learning.append_questions(question(cid=target["id"]), now=START)
    when = ready(learning, target["id"])
    learning.submit("q1", "正在读书", True, now=when)
    learning.finalize("q1", 3, now=when)
    before = snapshot(store)
    rows = resources.for_item("grammar:topic")
    assert rows[0]["id"] == second["id"]
    assert rows[0]["score"] > rows[1]["score"] > 0
    ref = next(row for row in resources.references(second["id"])
               if row["target_id"] == target["id"])
    assert ref["status"]["is_added"] and ref["familiarity"] > 0
    assert resources.examples is old_examples and resources.refs is old_refs
    assert resources._token != old_token
    assert resources._token == resources._database_token()
    assert snapshot(store) == before


def test_changed_custom_refreshes_indexes_and_removed_custom_returns_to_bundle(stores):
    store, learning = stores
    resources = ExampleStore(store, learning, targets(), empty_pack())
    value = pack()
    store.set_setting(SETTING, value)
    eid = value["examples"][0]["id"]
    assert resources.get(eid)["text"] == value["examples"][0]["text"]
    first_refs = resources.refs
    restored = deepcopy(value)
    restored["references"][0]["target_id"] = "grammar:retired"
    restored["references"][0]["id"] = reference_id_for(restored["references"][0])
    store.set_setting(SETTING, restored)
    refs = resources.references(eid)
    assert resources.refs is not first_refs
    retired = next(row for row in refs if row["target_id"] == "grammar:retired")
    assert retired["target"]["unavailable"] and not retired["status"]["is_added"]
    assert resources.export_pack() == restored
    store.set_setting(SETTING, empty_pack())
    assert resources.get(eid) is None
    assert resources.examples == resources.refs == {}


@pytest.mark.parametrize("change", [
    lambda value: value.update(version=True),
    lambda value: value["references"][0]["spans"][0].update(start=True),
])
def test_type_change_cannot_bypass_validation_and_invalid_restore_does_not_poison_cache(stores, change):
    store, learning = stores
    value = pack()
    store.set_setting(SETTING, value)
    resources = ExampleStore(store, learning, targets(), empty_pack())
    old_examples, old_token = resources.examples, resources._token
    invalid = deepcopy(value)
    change(invalid)
    assert invalid == value  # Python equality conflates bool and int.
    store.set_setting(SETTING, invalid)
    eid = value["examples"][0]["id"]
    for _ in range(2):
        with pytest.raises(ValueError):
            resources.get(eid)
    assert resources.examples is old_examples
    assert resources._token == old_token
    store.set_setting(SETTING, value)
    assert resources.get(eid)["text"] == value["examples"][0]["text"]
    assert resources.examples is old_examples


@pytest.mark.parametrize("change", [
    lambda value: value.update(version=True),
    lambda value: value.update(status="draft"),
])
def test_first_empty_custom_still_requires_complete_validation(stores, change):
    store, learning = stores
    invalid = empty_pack()
    change(invalid)
    store.set_setting(SETTING, invalid)
    with pytest.raises(ValueError):
        ExampleStore(store, learning, targets(), pack())


@pytest.mark.parametrize("length", [0, 1, 32, 127, 128, 129, 257])
def test_bounded_catalogue_bytes_and_digest_match_compact_json(length):
    rows = [{"text": '星🌟「あ」\n"\\', "nested": [None, True, n, {"x": []}]} for n in range(length)]
    data = dict(empty_pack(), examples=rows, extra={"#": "a"}, references=list(reversed(rows)))
    expected = module._encoded(data).encode()
    assert "".join(module._pack_blocks(data)).encode() == expected
    limits = module.BUNDLED_LIMITS._replace(max_bytes=len(expected))
    assert module._catalogue_fingerprint(data, limits) == hashlib.sha256(expected).digest()
    with pytest.raises(ValueError, match="96 MiB"):
        module._catalogue_fingerprint(data, limits._replace(max_bytes=len(expected) - 1))


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), object(), "\ud800"])
def test_bounded_catalogue_rejects_invalid_late_records(invalid):
    data = dict(empty_pack(), references=[{}] * 130 + [{"key": invalid}])
    with pytest.raises(ValueError, match="JSON"):
        module._catalogue_fingerprint(data, module.BUNDLED_LIMITS)


def test_text_and_identity_keep_unicode_control_and_space_rules():
    for code in (*range(256), 0x2003, 0x200B, 0x2028, 0x3000, 0xD7FF, 0xD800, 0xDFFF, 0xE000, 0x1F31F):
        char = chr(code)
        text = "a" + char + "b"
        forbidden = unicodedata.category(char) in {"Cc", "Cs"} and char not in "\n\t"
        if forbidden:
            with pytest.raises(ValueError):
                module._string(text, "text", 4)
        else:
            assert module._string(text, "text", 4) == text
        if forbidden or char.isspace():
            with pytest.raises(ValueError):
                module._identity(text)
        else:
            assert module._identity(text) == text


def test_lexical_batches_keep_source_order_verified_senses_and_detached_credits(tmp_path):
    from kanamemory import lexical_review as lex
    source = sqlite3.connect(":memory:")
    source.executescript("CREATE TABLE example(id PRIMARY KEY,text,payload); CREATE TABLE word(id PRIMARY KEY,payload);")
    word = {"readings": ["ねこ"], "senses": ["猫"]}
    source.execute("INSERT INTO word VALUES(?,?)", ("cat", json.dumps(word)))
    path = tmp_path / "reviews.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE metadata(key,value);
            CREATE TABLE association(entry_id,sense_id,reading,active,example_id);
            CREATE TABLE review(id PRIMARY KEY,fingerprint,payload);
            CREATE TABLE reviewed_word(id PRIMARY KEY,fingerprint);
        """)
        db.executemany("INSERT INTO metadata VALUES(?,?)",
                       [(k, json.dumps(v)) for k, v in dict(format=lex.FORMAT, version=lex.VERSION, complete=True).items()])
        db.execute("INSERT INTO reviewed_word VALUES(?,?)", ("cat", lex.word_fingerprint(word)))
        for key in ("b", "a", "stale", "missing", "bad-link"):
            text = "猫です。" + key
            origin = {"text": text, "attribution": "source-" + key}
            if key != "missing":
                source.execute("INSERT INTO example VALUES(?,?,?)", (key, text, json.dumps(origin)))
            link = {"active": True, "entry_id": "cat", "sense_ids": ["animal"],
                    "resolved_reading": "ネコ" if key != "bad-link" else "いぬ",
                    "spans": [{"start": 0, "end": 1, "quote": "猫"}]}
            info = {"id": key, "text": text, "associations": [link], "chinese_translation": {"text": "是猫。"}}
            digest = lex.fingerprint(key, text, origin)
            db.execute("INSERT INTO review VALUES(?,?,?)", (key, digest if key != "stale" else "old", json.dumps(info)))
            db.executemany("INSERT INTO association VALUES('cat','animal','ねこ',1,?)", [(key,), (key,)])
    db.close()
    targets = [dict(id=f"test:{i}", family="word", word_id="cat", sense_id="animal", reading="ねこ")
               for i in range(197)]
    targets.insert(7, dict(targets[0], id="unrelated", sense_id="wrong"))
    review = lex.LexicalReview(path, source)
    try:
        calls = []
        source.set_trace_callback(calls.append)
        review.db.set_trace_callback(calls.append)
        bundle = review.shared_pack(iter(targets))
        assert len(calls) < 20
        assert [row["text"] for row in bundle["examples"]] == ["猫です。a", "猫です。b"]
        refs = bundle["references"]
        assert [r["target_id"] for r in refs] == [f"test:{i}" for i in range(197) for _ in range(2)]
        bundle["examples"][0]["lexical_provenance"][0]["original"].clear()
        refs[0]["spans"].clear()
        scoped = review.shared_pack(targets, target_id="test:0", example_id=module.example_id_for("猫です。a"))
        assert scoped["examples"][0]["lexical_provenance"][0]["original"]["attribution"] == "source-a"
        assert len(scoped["references"]) == 1 and scoped["references"][0]["spans"][0]["quote"] == "猫"
    finally:
        review.close()
    source.execute("UPDATE word SET payload='{}'")
    review = lex.LexicalReview(path, source)
    try:
        assert not review.shared_pack(targets)["references"]
    finally:
        review.close()
        source.close()
