"""Derived example dependencies, all-examples sorting/folding, and offline builder."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kanamemory import content_pack, example_dependencies as ed
from kanamemory.example_store import ExampleStore, empty_pack, example_id_for
from kanamemory.learning_content import get_learning_item, learning_items
from support.app_fixtures import app_module, question_app, setup_app  # noqa: F401
from support.example_store_support import reference, snapshot, targets
from support.example_ui_support import examples_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import click, learning_app, legacy_dump  # noqa: F401
from support.learning_store_fixtures import START, stores  # noqa: F401
from tools import derive_example_dependencies as tool


def test_example_help_uses_exact_nonoverlapping_words_and_omits_guesses(monkeypatch):
    from kanamemory import learning_content
    from kanamemory.question_support import grammar_example_words
    entries = {
        "a": ("学校", "がっこう", "学校"), "b": ("校", "こう", "校"),
        "c": ("雨", "あめ", "雨"), "d": ("彼", "かれ", "他"), "e": ("彼", "か", "那"),
        "f": ("来る", "くる", "来"), "g": ("水", "みず／すい", "水"), "h": ("を", "を", "宾语标记"),
    }
    monkeypatch.setattr(ed, "example_requirements", lambda _: {"words": list(entries)})
    monkeypatch.setattr(learning_content, "get_learning_item", lambda key: dict(
        id=key, family="word", title=entries[key][0], reading=entries[key][1], meaning=entries[key][2]))
    text = "雨の中、彼は水を持って学校に来た。"
    assert grammar_example_words(text, set()) == (("雨", "あめ", "雨"), ("学校", "がっこう", "学校"))
    assert grammar_example_words(text, {"c"}) == (("学校", "がっこう", "学校"),)
    assert grammar_example_words(text, set(), limit=1) == (("雨", "あめ", "雨"),)
    assert not grammar_example_words(text, {"a", "c"})
    assert not grammar_example_words(text, None)


def test_grammar_intro_limits_short_examples_and_preserves_unmapped_or_personal_lessons(monkeypatch):
    from copy import deepcopy
    from kanamemory.example_catalogue import example_identity
    from kanamemory.structured_lessons import grammar_intro_selection
    first, late, short = "電車で行きます。", "駅前で友達と会います。" * 4, "本を読みます。"
    item = {"id": "grammar:example", "instruction": {"example": first, "translation": "坐电车去。",
            "examples": [{"text": late}, {"text": short}, {"text": first}]}}
    before = deepcopy(item)
    deps = {example_identity(first): {"words": ["word:train"], "grammar": [item["id"]]},
            example_identity(late): {}, example_identity(short): {"oov": ["本"]}}
    monkeypatch.setattr(ed, "example_requirements", deps.get)
    def selection(known=(), lesson=item, authored=True):
        shown, rest, notice = grammar_intro_selection(lesson, authored=authored, known_ids=known)
        return [x["example"] for x in shown], [x["example"] for x in rest], notice
    original = ([first], [late, short], "")
    assert selection() == ([first], [late, short], "这句含未学内容，可以对照译文读。")
    assert selection(["word:train"]) == original
    assert selection(None) == selection(authored=False) == selection(lesson=dict(item, personal_revision=2)) == original
    deps[example_identity(late)] = {"kana": ["kana:a:hiragana"], "words": ["word:station"]}
    assert selection() == ([first], [late, short], "这句含未学内容，可以对照译文读。")
    deps[example_identity(first)]["oov"] = ["電車"]
    assert selection() == ([first], [late, short], "这句含未学内容，可以对照译文读。")
    deps[example_identity(short)] = {}
    assert selection() == ([short, first], [late], "这句含未学内容，可以对照译文读。")
    calls = []
    def references(identity, text):
        calls.append((identity, text))
        return [item["id"], "grammar:other"]
    for known, expected in (((), [first]), (["grammar:other"], [short, first])):
        shown, _, note = grammar_intro_selection(item, authored=True, known_ids=known, reference_targets=references)
        assert [x["example"] for x in shown] == expected and note
    assert calls == [(example_identity(short), short)] * 2
    del deps[example_identity(first)]
    assert selection() == original
    assert item == before


def test_intro_shows_ready_pair_without_losing_the_primary_or_explicit_dependencies(monkeypatch):
    from kanamemory.example_catalogue import example_identity
    from kanamemory.structured_lessons import grammar_intro_selection

    main, one, two, third = "学校へ行きます。", "ここへ。", "そこへ。", "あそこへ。"
    item = {"id": "grammar:direction", "instruction": {"example": main},
            "examples": [{"text": text} for text in (one, two, third)]}
    deps = {example_identity(text): {} for text in (main, one, two, third)}
    deps[example_identity(main)] = {"words": ["word:school"]}
    deps[example_identity(one)] = {"words": ["word:here"]}
    monkeypatch.setattr(ed, "example_requirements", deps.get)

    def pick(known, **kwargs):
        shown, rest, note = grammar_intro_selection(item, known_ids=known, authored=True, **kwargs)
        return [x["example"] for x in shown], [x["example"] for x in rest], note

    assert pick([]) == ([two, third], [main, one], "")
    assert pick(["word:here"], word_answers=lambda ids: {}) == ([two, third], [main, one], "")
    assert pick(["word:school"]) == ([main, two], [one, third], "")
    assert pick([], reference_targets=lambda _, text: ["word:late"] if text == third else [])[0] == [two, main]
    del deps[example_identity(main)]
    assert pick([]) == ([main], [one, two, third], "")


def test_available_word_is_still_optional_help_until_independent_in_both_directions(monkeypatch):
    from kanamemory import learning_content
    from kanamemory.question_support import grammar_example_words
    senses = {"a": ("駅", "えき", "车站"), "b": ("学校", "がっこう", "学校"),
              "c": ("雨", "あめ", "雨"), "d": ("雪", "ゆき", "雪")}
    monkeypatch.setattr(ed, "example_requirements", lambda _: {"words": list(senses)})
    monkeypatch.setattr(learning_content, "get_learning_item", lambda k: dict(
        id=k, family="word", title=senses[k][0], reading=senses[k][1], meaning=senses[k][2]))
    text = "駅と学校、雨と雪。"
    known = {"a", "b", "c"}
    evidence = {"a": {"understanding"}, "b": {"reading"}, "c": {"understanding", "reading"}}
    assert grammar_example_words(text, known) == (senses["d"],)
    assert grammar_example_words(text, known, word_answers=lambda ids: evidence) == (
        senses["a"], senses["b"], senses["d"])
    assert grammar_example_words(text, known, limit=1, word_answers=lambda ids: {}) == (senses["d"],)
    assert not grammar_example_words(text, set(senses), word_answers=lambda ids: {i: evidence["c"] for i in ids})


def test_short_companion_uses_independent_background_preserving_the_primary_and_references(monkeypatch):
    from kanamemory.example_catalogue import example_identity
    from kanamemory.structured_lessons import grammar_intro_selection

    texts = ["駅で待ちます。", "家で待ちます。", "店で待ちます。", "海で待ちます。"]
    words = ["word:station", "word:home", "word:shop", "word:sea"]
    deps = {example_identity(text): {"words": [word]} for text, word in zip(texts, words)}
    item = {"id": "grammar:place", "instruction": {"example": texts[0]},
            "examples": [{"text": text} for text in texts[1:]]}
    monkeypatch.setattr(ed, "example_requirements", deps.get)
    calls = []

    def select(evidence):
        visible, rest, _ = grammar_intro_selection(
            item, authored=True, known_ids=words[:3] + ["word:friend"],
            reference_targets=lambda _, text: ["word:friend"] if text == texts[1] else [],
            word_answers=lambda ids: calls.append(ids) or evidence)
        return tuple([row["example"] for row in group] for group in (visible, rest))

    both = {"understanding", "reading"}
    # With no scores, the second sentence's additional explicit link still costs a word.
    assert select({}) == ([texts[0], texts[2]], [texts[1], texts[3]])
    assert select({words[0]: {"reading"}, words[1]: both, words[2]: both}) == (
        [texts[2], texts[0]], [texts[1], texts[3]])
    assert select({w: both for w in calls[0]}) == (texts[:2], texts[2:])
    assert calls == [set(words[:3] + ["word:friend"])] * 3


def test_teaching_links_must_still_match_the_displayed_text():
    from types import SimpleNamespace
    from kanamemory.example_store import ExampleStore
    rows = {"same": {"text": "本。"}, "changed": {"text": "木。"},
            "lost": {"text": "本。", "personal_content_unavailable": True}}
    store = SimpleNamespace(get=rows.get, reference_targets=lambda key: [key])
    for key in ("changed", "lost", "deleted"):
        assert not ExampleStore.teaching_reference_targets(store, key, "本。")
    assert ExampleStore.teaching_reference_targets(store, "same", "本。") == ["same"]


def test_replacement_identity_requires_exact_text_and_lesson_link():
    from types import SimpleNamespace
    from kanamemory.example_store import ExampleStore
    row = {"id": "new", "text": "本。"}
    store = SimpleNamespace(bundled_for_text=lambda text: row, reference_targets=lambda key: ["grammar:a"])
    resolve = ExampleStore.reviewed_teaching_identity
    assert resolve(store, "本。", "grammar:a") == "new"
    assert resolve(store, "本。", "grammar:b") is None
    assert resolve(store, "木。", "grammar:a") is None
    row["personal_content_unavailable"] = True
    assert resolve(store, "本。", "grammar:a") is None

ROOT = Path(__file__).resolve().parents[1]


def test_validate_example_dependencies_schema_and_pack_roundtrip(tmp_path):
    valid = {
        "schema_version": 1,
        "examples": {
            "example:abc123": {
                "words": ["word:a", "word:b"],
                "grammar": ["grammar:topic:wa"],
                "oov": ["未登録語"],
            },
            "example:empty": {},
        },
    }
    assert ed.validate_namespace(valid) is valid

    for bad in (
        {"schema_version": 2, "examples": {}},
        {"schema_version": 1, "items": {}},
        {"schema_version": 1, "examples": {"bad id": {}}},
        {"schema_version": 1, "examples": {"example:1": {"unknown": ["x"]}}},
        {"schema_version": 1, "examples": {"example:1": {"words": ["dup", "dup"]}}},
        {"schema_version": 1, "examples": {"example:1": {"words": [f"w:{i}" for i in range(41)]}}},
        {"schema_version": 1, "examples": {"example:1": {"oov": [" "]}}},
    ):
        with pytest.raises(ed.ExampleDependencyError):
            ed.validate_namespace(bad)

    # Roundtrip through build_teaching_content + content_pack.validate_pack(deep=True).
    builder_spec = importlib.util.spec_from_file_location(
        "build_teaching_content_ed_test", ROOT / "tools" / "build_teaching_content.py"
    )
    builder = importlib.util.module_from_spec(builder_spec)
    builder_spec.loader.exec_module(builder)

    src = tmp_path / "src"
    src.mkdir()
    (src / "example_dependencies.json").write_text(
        json.dumps(content_pack.namespace_document(ed.NAMESPACE, valid), ensure_ascii=False),
        encoding="utf-8",
    )
    out = tmp_path / "pack.sqlite3"
    builder.build(src, out, profile="demo")
    content_pack.validate_pack(out, deep=True)

    # Malformed example_dependencies fails deep validation at build time.
    (src / "example_dependencies.json").write_text(
        json.dumps(
            content_pack.namespace_document(ed.NAMESPACE, {"schema_version": 1, "examples": {"bad id": {}}}),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(content_pack.ContentPackError):
        builder.build(src, tmp_path / "bad.sqlite3", profile="demo")


def test_unlearned_dependencies_combines_references_and_derived_entries(monkeypatch):
    monkeypatch.setattr(
        ed,
        "_loaded_examples",
        lambda: {
            "example:1": {
                "words": ["word:self", "word:known", "word:later"],
                "grammar": ["grammar:future"],
                "oov": ["固有語"],
            }
        },
    )
    missing, oov = ed.unlearned_dependencies(
        "example:1",
        "word:self",
        {"word:known"},
        reference_targets={"word:self", "grammar:ref_later"},
    )
    assert missing == ("grammar:future", "grammar:ref_later", "word:later")
    assert oov == ("固有語",)
    assert not ed.is_example_ready("example:1", "word:self", {"word:known"})

    # When namespace lacks the example, falls back cleanly to reference_targets.
    missing2, oov2 = ed.unlearned_dependencies(
        "example:missing",
        "word:self",
        {"word:known"},
        reference_targets={"word:self", "word:known"},
    )
    assert missing2 == () and oov2 == ()
    assert ed.is_example_ready(
        "example:missing", "word:self", {"word:known"}, reference_targets={"word:self", "word:known"}
    )


def _dependency_page_fixture(stores, monkeypatch):
    store, learning = stores
    items = targets()
    value = empty_pack()
    specs = [
        ("authored_ready", "私は学生です。", {}),
        ("exp_ready", "私は先生です。", {"words": ["word:sensei"]}),
        ("exp_one_unlearned", "私は会社員です。", {"words": ["word:kaishain"]}),
        ("exp_three_unlearned", "私は病院で働きます。", {"words": ["word:byouin", "word:hataraku"], "oov": ["病院外"]}),
    ]
    deps_map = {}
    ids = {}
    for key, text, req in specs:
        eid = example_id_for(text)
        ids[key] = eid
        example = {"id": eid, "revision": "1", "text": text, "translation": key, "source_ids": []}
        value["examples"].append(example)
        value["references"].append(reference(example, "grammar:topic", "は"))
        deps_map[eid] = req
    items[0]["instruction"]["example"] = "私は学生です。"
    monkeypatch.setattr(ed, "_loaded_examples", lambda: deps_map)
    return ExampleStore(store, learning, items, value), ids


def test_for_item_page_sorts_ready_first_and_folds_unlearned_without_writes(stores, monkeypatch):
    service, ids = _dependency_page_fixture(stores, monkeypatch)
    before = snapshot(stores[0])
    known = {"word:sensei"}

    # Backward compatibility: known_ids=None keeps the exact original shape.
    plain = service.for_item_page("grammar:topic", limit=10)
    assert set(plain) == {"total", "examples"}
    assert all("unlearned_count" not in row for row in plain["examples"])

    # Folded mode: only ready examples returned, authored first.
    folded = service.for_item_page("grammar:topic", limit=10, known_ids=known, include_unlearned=False)
    assert folded["total"] == 2
    assert folded["ready_total"] == 2
    assert folded["unlearned_total"] == 2
    assert folded["all_total"] == 4
    assert folded["showing_unlearned"] is False
    assert [row["id"] for row in folded["examples"]] == [ids["authored_ready"], ids["exp_ready"]]
    assert [row["unlearned_count"] for row in folded["examples"]] == [0, 0]

    # Expanded mode: ready examples first, then unlearned sorted by fewest unlearned first.
    expanded = service.for_item_page("grammar:topic", limit=10, known_ids=known, include_unlearned=True)
    assert expanded["total"] == 4
    assert expanded["showing_unlearned"] is True
    assert [row["id"] for row in expanded["examples"]] == [
        ids["authored_ready"],
        ids["exp_ready"],
        ids["exp_one_unlearned"],
        ids["exp_three_unlearned"],
    ]
    assert [row["unlearned_count"] for row in expanded["examples"]] == [0, 0, 1, 3]

    # When zero ready examples exist, include_unlearned=False auto-shows unlearned instead of an empty page.
    monkeypatch.setattr(
        ed,
        "_loaded_examples",
        lambda: {
            ids["authored_ready"]: {"words": ["word:u1", "word:u2"]},
            ids["exp_ready"]: {"words": ["word:u1"]},
            ids["exp_one_unlearned"]: {"words": ["word:u1", "word:u2"]},
            ids["exp_three_unlearned"]: {"words": ["word:u1", "word:u2", "word:u3"]},
        },
    )
    fallback = service.for_item_page("grammar:topic", limit=10, known_ids=set(), include_unlearned=False)
    assert fallback["ready_total"] == 0
    assert fallback["unlearned_total"] == 4
    assert fallback["showing_unlearned"] is True
    assert fallback["total"] == 4
    # Authored example stays first, then fewest unlearned first.
    assert [row["id"] for row in fallback["examples"]] == [
        ids["authored_ready"],
        ids["exp_ready"],
        ids["exp_one_unlearned"],
        ids["exp_three_unlearned"],
    ]
    assert snapshot(stores[0]) == before


def _rendered_sentences(body) -> list[str]:
    return [
        node._sentence_original_text
        for node in descendants(body)
        if getattr(node, "_feedback_fragment", {}).get("kind") == "example_text"
    ]


def _item_and_examples(app, monkeypatch):
    item = get_learning_item("word:kippu:ticket")
    if item is not None:
        service = app.example_store()
        all_entries = service.for_item(item["id"])
        if len(all_entries) >= 3:
            return item, service, all_entries
    item = learning_items()[0]
    value = empty_pack()
    for text, translation in (
        ("これは愛です。", "这是爱。"),
        ("これも愛です。", "这也是爱。"),
        ("あれも愛です。", "那也是爱。"),
    ):
        example = {"id": example_id_for(text), "revision": "1", "text": text, "translation": translation, "source_ids": []}
        value["examples"].append(example)
        value["references"].append(reference(example, item["id"], "です"))
    service = ExampleStore(app.store, app.learning_store, [item], value)
    monkeypatch.setattr(app, "example_store", lambda: service)
    return item, service, service.for_item(item["id"])


def test_show_item_examples_folds_and_expands_unlearned_examples_cleanly(examples_app, monkeypatch):
    app = examples_app
    item, service, all_entries = _item_and_examples(app, monkeypatch)
    assert len(all_entries) >= 3
    ready_entry = all_entries[0]
    unlearned_entries = all_entries[1:]
    # Mark every explicit reference known so only derived example_dependencies drive unlearned counts.
    known = {ref["target_id"] for entry in all_entries for ref in service.references(entry["id"])}
    deps_map = {ready_entry["id"]: {}}
    for idx, entry in enumerate(unlearned_entries, start=1):
        deps_map[entry["id"]] = {"words": [f"word:future_{idx}_{j}" for j in range(idx)]}
    monkeypatch.setattr(ed, "_loaded_examples", lambda: deps_map)
    monkeypatch.setattr(app, "_item_examples_known_ids", lambda: known)

    before = legacy_dump(app.store)
    app.show_item_examples(item["id"])
    body = text_of(app.body)
    sentences = _rendered_sentences(app.body)
    assert app.page == "item_examples"
    assert sentences == [ready_entry["text"]]
    expand_label = f"展开含未学词的例句（{len(unlearned_entries)}）"
    assert expand_label in body
    frag = next(
        n._feedback_fragment
        for n in descendants(app.body)
        if getattr(n, "_feedback_fragment", {}).get("kind") == "example_collection"
    )
    assert frag["sort"] == "learner_dependency_then_progress"
    assert frag["ready_total"] == 1
    assert frag["unlearned_total"] == len(unlearned_entries)
    assert frag["show_unlearned"] is False

    # Expanding reveals unlearned examples sorted after ready ones, with muted badges and collapse button.
    click(app, expand_label)
    expanded_body = text_of(app.body)
    expanded_sentences = _rendered_sentences(app.body)
    assert expanded_sentences[0] == ready_entry["text"]
    assert unlearned_entries[0]["text"] in expanded_sentences
    assert "含 1 项未学词或语法" in expanded_body
    assert "收起含未学词的例句" in expanded_body

    # Collapsing hides unlearned examples again.
    click(app, "收起含未学词的例句")
    collapsed_body = text_of(app.body)
    assert _rendered_sentences(app.body) == [ready_entry["text"]]
    assert expand_label in collapsed_body

    assert legacy_dump(app.store) == before
    assert not app.learning_store.history()


def test_show_item_examples_auto_shows_when_zero_ready_examples_exist(examples_app, monkeypatch):
    app = examples_app
    item, _service, all_entries = _item_and_examples(app, monkeypatch)
    monkeypatch.setattr(
        ed,
        "_loaded_examples",
        lambda: {e["id"]: {"words": ["word:future_only"]} for e in all_entries},
    )
    monkeypatch.setattr(app, "_item_examples_known_ids", set)
    app.show_item_examples(item["id"])
    body = text_of(app.body)
    assert "暂无仅含已学内容的例句" in body
    assert "收起含未学词的例句" not in body
    assert _rendered_sentences(app.body)
    assert set(_rendered_sentences(app.body)) <= {e["text"] for e in all_entries}


def test_derive_example_dependencies_tool_derives_and_checks_cleanly(tmp_path):
    class StubDeriver:
        def __init__(self):
            self.items = {"word:a": {"id": "word:a", "family": "word", "title": "切符"}}
            self.kana_option = "stage0"

        def requirements(self, cid, kind, lines, choices, tokens, kana_texts=(), readings=None, declared=()):
            assert cid == tool.EXAMPLE_TARGET_ID
            assert kind == "example"
            text = lines[0]
            if "買います" in text:
                return {"words": ["word:a", "word:kau", cid], "grammar": ["grammar:polite"], "kana": [], "oov": []}
            return {"words": ["word:a"], "grammar": [], "kana": [], "oov": ["未登録"]}

    stub_ctx = SimpleNamespace(
        deriver=StubDeriver(),
        items=[{"id": "word:a", "family": "word", "title": "切符", "reading": "きっぷ"}],
        cache=tmp_path,
        lib=SimpleNamespace(tokenise=lambda texts, cache_path: {t: {"C": [], "A": []} for t in texts}),
    )
    pack = {
        "examples": [
            {"id": "example:1", "text": "切符を買います。"},
            {"id": "example:2", "text": "切符と未登録。"},
        ],
        "references": [
            {
                "example_id": "example:1",
                "target_id": "word:a",
                "spans": [{"start": 0, "end": 2, "quote": "切符"}],
                "hint": {"reading": "きっぷ"},
            }
        ],
    }

    payload, stats = tool.derive_examples(stub_ctx, pack)
    ed.validate_namespace(payload)
    assert tool.EXAMPLE_TARGET_ID not in stub_ctx.deriver.items
    assert stub_ctx.deriver.kana_option == "stage0"
    assert stats == {"examples": 2, "nonempty": 2, "truncated_fields": 0, "unique_texts": 2}
    assert payload["examples"]["example:1"] == {"words": ["word:a", "word:kau"], "grammar": ["grammar:polite"]}
    assert payload["examples"]["example:2"] == {"words": ["word:a"], "oov": ["未登録"]}

    doc_path = tmp_path / "example_dependencies.json"
    doc_path.write_text(
        json.dumps(content_pack.namespace_document(ed.NAMESPACE, payload), ensure_ascii=False),
        encoding="utf-8",
    )
    assert tool.check_document(doc_path, payload) == []

    # Mutated doc is caught by check_document.
    broken = json.loads(doc_path.read_text(encoding="utf-8"))
    broken["payload"]["examples"]["example:2"] = {"words": ["word:other"]}
    doc_path.write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
    assert any("differing entries: 1" in msg for msg in tool.check_document(doc_path, payload))

    broken["name"] = "question_dependencies"
    doc_path.write_text(json.dumps(broken), encoding="utf-8")
    assert tool.check_document(doc_path, payload)
    doc_path.write_text("{", encoding="utf-8")
    assert tool.check_document(doc_path, payload)

    pack["examples"].append({"id": "example:3", "text": pack["examples"][0]["text"]})
    duplicate, stats = tool.derive_examples(stub_ctx, pack)
    assert stats["unique_texts"] == 2 and stats["examples"] == 3
    assert duplicate["examples"]["example:3"] == payload["examples"]["example:1"]
    stub_ctx.deriver.requirements = lambda *args: {"words": [f"word:{i}" for i in range(41)]}
    with pytest.raises(ed.ExampleDependencyError):
        tool.derive_examples(stub_ctx, pack)
    pack["examples"].append(pack["examples"][0])
    with pytest.raises(ed.ExampleDependencyError, match="Duplicate"):
        tool.derive_examples(stub_ctx, pack)
