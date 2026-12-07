"""The question-batch builder: template shapes, defaults, side fields, input errors, assemble and retarget.

Synthetic entries only; the real batches are compared byte for byte outside the test suite.
"""
import importlib.util
import json

import pytest

from support.paths import ROOT

spec = importlib.util.spec_from_file_location("kana_test_build_question_batch", ROOT / "tools/build_question_batch.py")
bqb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bqb)

PROXY = "word:test:1:proxy:sense:1"
REAL = "word:test:2:real:sense:1"
PLAN = {"words": {"新語": {"entry_id": "test:2", "proxy_id": PROXY}}}


def entry(kind="grammar_cloze", **extra):
    base = {"key": f"t.{kind}.001", "target_id": "grammar:x", "kind": kind, "prompt": "あれ（　）です。",
            "task": "补全。", "answer": "は", "feedback": "あれはです。\n那是。\n说明。", "scenario": "daily_routine"}
    if kind != "grammar_cloze" or "choices" in extra:
        base["choices"] = ["は", "が", "を"]
    base.update(extra)
    out = {k: v for k, v in base.items() if v is not None}
    if "strict" not in extra and out.get("kind") in bqb.DEFAULT_FAMILY and bqb.input_mode(out) == "text":
        out["strict"] = True
    return out


def build_one(item, plan=None):
    document, fields = bqb.build_batch([item], "x.authored.json", plan)
    return document["variants"][0], fields[item["key"]]


def no_check(raw, *, target_id=None):
    return None


# --- template shapes ------------------------------------------------------------------------------------------


def test_choice_template_shape_and_key_order():
    variant, _ = build_one(entry("grammar_meaning", choices=["意思", "别的", "其他", "另外"], answer="意思"))
    t = variant["template"]
    assert list(variant) == ["key", "target_id", "kind", "template"]
    assert list(t) == ["prompt", "task", "answer", "choices", "input_mode", "strict", "safe", "feedback", "practice"]
    assert (t["input_mode"], t["strict"], t["safe"]) == ("choice", True, True)
    assert t["practice"] == {"schema_version": 1, "task_family": "grammar_in_context",
                             "context_id": bqb.context_id("grammar:x", "grammar_meaning", t["prompt"], t["task"]),
                             "scaffold": "recognition",
                             "target_spans": [{"start": 2, "end": 5, "quote": "（　）"}],
                             "background_ids": [], "reviewed": True}


def test_context_id_formula_is_pinned():
    assert bqb.context_id("lesson:x", "grammar_cloze", "p（　）", "t") == "context:26341ecbc7bda5100ad12c5e00d4dda7"


def test_cloze_with_choices_is_choice_and_without_is_text():
    with_choices, _ = build_one(entry("grammar_cloze", choices=["は", "が"]))
    assert with_choices["template"]["input_mode"] == "choice"
    assert with_choices["template"]["safe"] is False
    typed, _ = build_one(entry("grammar_cloze", accepted=["ハ", "は"], strict=False))
    t = typed["template"]
    assert list(t) == ["prompt", "task", "answer", "accepted_answers", "choices", "input_mode", "strict", "safe",
                       "feedback", "practice"]
    assert (t["input_mode"], t["choices"], t["strict"], t["safe"]) == ("text", [], False, False)
    assert t["accepted_answers"] == ["は", "ハ"]
    assert t["practice"]["scaffold"] == "retrieval"
    assert "support" not in t and "coverage_scope" not in t["practice"]


@pytest.mark.parametrize("kind", ["grammar_transform", "targeted_correction", "controlled_sentence_production"])
def test_typed_grammar_kinds(kind):
    variant, _ = build_one(entry(kind, prompt="あれがです。", span="が"))
    t = variant["template"]
    assert t["input_mode"] == "text" and t["choices"] == []
    assert t["support"] == {"audio_safe": False, "reading_safe": False, "accent_safe": False}
    assert t["practice"]["task_family"] == bqb.DEFAULT_FAMILY[kind]
    if kind == "targeted_correction":
        assert t["known_wrong"] == ["あれがです。"]
        assert list(t).index("known_wrong") == list(t).index("safe") + 1
    else:
        assert "known_wrong" not in t
    focused = kind != "grammar_transform"
    assert ("assessed_ids" in t["practice"]) is focused
    if focused:
        assert list(t["practice"])[-3:] == ["coverage_scope", "assessed_ids", "reviewed"]
        assert t["practice"]["assessed_ids"] == ["grammar:x"]


def test_production_span_defaults_to_the_whole_prompt():
    variant, _ = build_one(entry("controlled_sentence_production", prompt="说那是书。"))
    assert variant["template"]["practice"]["target_spans"] == [{"start": 0, "end": 5, "quote": "说那是书。"}]


def test_reorder_generates_prompt_choices_answer_and_default_task():
    item = entry("grammar_reorder", prompt=None, task=None, answer=None, choices=None,
                 blocks=["あれは", "本", "です"], accepted=["本あれはです"], hint="那是书。")
    t = build_one(item)[0]["template"]
    assert list(t) == ["prompt", "task", "answer", "accepted_answers", "input_mode", "choices", "strict", "safe",
                       "feedback", "practice", "hint", "hint_policy"]
    assert t["prompt"] == "あれは ＿＿ ＿＿"
    assert t["task"] == bqb.REORDER_TASK
    assert t["answer"] == "あれは本です"
    assert t["accepted_answers"] == ["あれは本です", "本あれはです"]
    assert t["choices"] == ["あれは", "本", "です"]
    assert (t["input_mode"], t["strict"], t["safe"]) == ("reorder", False, False)
    assert t["practice"]["scaffold"] == "cued"
    assert t["practice"]["task_family"] == "sentence_reconstruction"
    assert t["practice"]["target_spans"] == [{"start": 0, "end": len(t["prompt"]), "quote": t["prompt"]}]
    assert (t["hint"], t["hint_policy"]) == ("那是书。", "fold_always")
    assert build_one(dict(item, task="排好。"))[0]["template"]["task"] == "排好。"


@pytest.mark.parametrize("kind,mode,safe", [("vocab_context_choice", "choice", False),
                                            ("vocab_orthography", "choice", False),
                                            ("vocab_usage", "text", False), ("vocab_meaning", "choice", True),
                                            ("vocab_reading", "text", False)])
def test_word_kinds(kind, mode, safe):
    t = build_one(entry(kind, target_id="word:test:3"))[0]["template"]
    assert t["input_mode"] == mode and t["safe"] is safe
    assert t["support"] == bqb.NO_SUPPORT
    assert t["practice"]["coverage_scope"] == "focused"
    assert t["practice"]["assessed_ids"] == ["word:test:3"]
    assert t["practice"]["task_family"] == bqb.WORD_FAMILY[kind]


# --- defaults and overrides -----------------------------------------------------------------------------------


def test_family_span_index_readings_and_hint_overrides():
    item = entry("grammar_meaning", prompt="はは、はい", span="は", span_index=2, family="information_extraction",
                 readings={"母": "はは"}, hint="提示")
    t = build_one(item)[0]["template"]
    assert t["practice"]["task_family"] == "information_extraction"
    assert t["practice"]["target_spans"] == [{"start": 3, "end": 4, "quote": "は"}]
    assert t["readings"] == {"母": "はは"}
    assert list(t)[-3:] == ["readings", "hint", "hint_policy"]


def test_span_defaults_to_whole_prompt_without_a_gap():
    t = build_one(entry("grammar_meaning", prompt="あれです"))[0]["template"]
    assert t["practice"]["target_spans"] == [{"start": 0, "end": 4, "quote": "あれです"}]


def test_empty_optional_fields_add_nothing():
    t = build_one(entry("grammar_meaning", hint="", readings={}, family=""))[0]["template"]
    assert "hint" not in t and "readings" not in t
    assert t["practice"]["task_family"] == "grammar_in_context"


def test_new_word_entry_gets_proxy_target_and_new_word():
    item = entry("vocab_meaning", target_id=None, word="新語")
    variant, _ = build_one(item, PLAN)
    assert variant["target_id"] == PROXY
    assert variant["template"]["practice"]["assessed_ids"] == [PROXY]
    assert variant["new_word"] == {"form": "新語", "entry_id": "test:2", "proxy_id": PROXY, "note": bqb.PROXY_NOTE}
    assert "target_id" not in item  # the input entry is not changed


# --- side fields ----------------------------------------------------------------------------------------------


def test_fields_release_default_scenario_and_glosses():
    _, fields = build_one(entry())
    assert fields == {"opens_after_reviews": 0, "scenario_id": "daily_routine"}
    glosses = [{"start": 0, "meaning": "那", "surface": "あれ", "reading": "あれ", "note": "dropped"}]
    _, fields = build_one(entry(release=12, glosses=glosses))
    assert fields == {"opens_after_reviews": 12, "scenario_id": "daily_routine",
                      "glosses": [{"surface": "あれ", "reading": "あれ", "meaning": "那", "start": 0}]}


# --- input errors ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("change,message", [
    ({"kind": "grammar_unknown"}, "t.grammar_cloze.001: kind 'grammar_unknown' not allowed"),
    ({"feedback": None}, "t.grammar_cloze.001: required field 'feedback' missing"),
    ({"task": None}, "t.grammar_cloze.001: required field 'task' missing"),
    ({"target_id": None}, "t.grammar_cloze.001: required field 'target_id' (or 'word') missing"),
    ({"scenario": None}, "t.grammar_cloze.001: scenario missing"),
    ({"span": "が"}, "t.grammar_cloze.001: span 'が' occurrence 0 not in prompt"),
    ({"span_index": 1}, f"t.grammar_cloze.001: span {bqb.GAP!r} occurrence 1 not in prompt"),
    # two occurrences past the only one: the first builder's search wrapped round to it; here it is an error
    ({"span_index": 2}, f"t.grammar_cloze.001: span {bqb.GAP!r} occurrence 2 not in prompt"),
    ({"span_index": -1}, "span_index -1 must be a non-negative integer"),
    ({"release": 41}, "t.grammar_cloze.001: release 41 outside 0..40"),
    ({"release": -1}, "release -1 outside 0..40"),
    ({"release": "3"}, "release '3' outside 0..40"),
    ({"glosses": ["あれ"]}, "t.grammar_cloze.001: glosses must be a list of objects"),
    ({"glosses": {"surface": "あれ"}}, "glosses must be a list of objects"),
    ({"accepted": "は"}, "accepted must be a list"),
])
def test_entry_errors_name_the_key(change, message):
    item = {k: v for k, v in {**entry(), **change}.items() if v is not None}
    with pytest.raises(bqb.BatchError) as caught:
        bqb.build_batch([item], "x.authored.json")
    assert message in str(caught.value)


def test_choice_kind_needs_choices_and_reorder_needs_blocks_that_form_the_answer():
    with pytest.raises(bqb.BatchError, match="required field 'choices' missing"):
        bqb.build_batch([entry("grammar_meaning", choices=None)], "x")
    reorder = entry("grammar_reorder", prompt=None, choices=None, blocks=["あれは", "本", "です"])
    with pytest.raises(bqb.BatchError, match="do not form the answer"):
        bqb.build_batch([dict(reorder, answer="これは本です")], "x")
    assert bqb.build_batch([dict(reorder, answer="あれは本です")], "x")
    with pytest.raises(bqb.BatchError, match="reorder needs blocks"):
        bqb.build_batch([dict(reorder, blocks=[])], "x")


def test_duplicate_and_missing_keys():
    with pytest.raises(bqb.BatchError, match=r"missing 0, duplicated \['t.grammar_cloze.001'\]"):
        bqb.build_batch([entry(), entry()], "x")
    with pytest.raises(bqb.BatchError, match="missing 1"):
        bqb.build_batch([entry(key=None)], "x")


def test_every_problem_is_listed():
    with pytest.raises(bqb.BatchError) as caught:
        bqb.build_batch([entry(key="a", scenario=None), entry(key="b", release=99)], "x")
    assert "a: scenario missing" in str(caught.value) and "b: release 99" in str(caught.value)


def test_new_word_errors():
    item = entry("vocab_meaning", target_id=None, word="新語")
    with pytest.raises(bqb.BatchError, match="need plan.json"):
        bqb.build_batch([item], "x")
    with pytest.raises(bqb.BatchError, match="word '別語' not in plan.json"):
        bqb.build_batch([dict(item, word="別語")], "x", PLAN)


# --- command line, files and the app check ----------------------------------------------------------------------


def write_authored(folder, entries, name="pt.authored.json"):
    (folder / "authored").mkdir(parents=True, exist_ok=True)
    path = folder / "authored" / name
    path.write_text(json.dumps({"variants": entries}, ensure_ascii=False), "utf8")
    return path


def test_main_build_writes_the_two_files_beside_the_input(tmp_path):
    source = write_authored(tmp_path, [entry(), entry("grammar_meaning", key="t.m.001")])
    assert bqb.main(["build", str(source)], validate=no_check) == 0
    document, fields = bqb.build_batch(json.loads(source.read_text("utf8"))["variants"], "pt.authored.json")
    assert document["source"] == "scenario_20261114:pt.authored.json"
    variants = tmp_path / "authored" / "pt.variants.json"
    assert variants.read_text("utf8") == json.dumps(document, ensure_ascii=False, indent=1) + "\n"
    assert (tmp_path / "authored" / "pt.fields.json").read_text("utf8") == json.dumps(
        fields, ensure_ascii=False, indent=1) + "\n"


def test_main_build_options_and_bare_list_input(tmp_path):
    source = tmp_path / "pt.json"
    source.write_text(json.dumps([entry()], ensure_ascii=False), "utf8")
    out = tmp_path / "out"
    out.mkdir()
    assert bqb.main(["build", str(source), "--out-dir", str(out), "--source-prefix", "lab"], validate=no_check) == 0
    assert json.loads((out / "pt.variants.json").read_text("utf8"))["source"] == "lab:pt.json"


def test_main_build_reads_plan_from_the_batch_folder(tmp_path):
    source = write_authored(tmp_path, [entry("vocab_meaning", target_id=None, word="新語")])
    assert bqb.main(["build", str(source)], validate=no_check) == 1  # no plan.json yet
    (tmp_path / "plan.json").write_text(json.dumps(PLAN, ensure_ascii=False), "utf8")
    assert bqb.main(["build", str(source)], validate=no_check) == 0
    variant = json.loads((tmp_path / "authored" / "pt.variants.json").read_text("utf8"))["variants"][0]
    assert variant["target_id"] == PROXY


def test_app_rejection_names_the_key_and_writes_nothing(tmp_path, capsys):
    source = write_authored(tmp_path, [entry()])

    def reject(raw, *, target_id=None):
        raise ValueError("Unsupported reviewed practice metadata")

    assert bqb.main(["build", str(source)], validate=reject) == 1
    assert "t.grammar_cloze.001: practice rejected by the app" in capsys.readouterr().err
    assert not (tmp_path / "authored" / "pt.variants.json").exists()


def test_app_validator_accepts_every_kind_and_leaves_the_output_alone(tmp_path):
    validate = bqb.app_practice_validator()
    assert validate is not None
    entries = [entry(kind, key=f"k.{kind}", target_id="word:test:3", span="あれ" if kind == "targeted_correction" else None)
               for kind in bqb.DEFAULT_FAMILY if kind != "grammar_reorder"]
    entries.append(entry("grammar_reorder", key="k.reorder", prompt=None, answer=None, choices=None,
                         blocks=["あれは", "本", "です"]))
    checked, plain = tmp_path / "checked", tmp_path / "plain"
    for folder, check in ((checked, validate), (plain, no_check)):
        source = write_authored(folder, entries)
        assert bqb.main(["build", str(source)], validate=check) == 0
    for name in ("pt.variants.json", "pt.fields.json"):
        assert (checked / "authored" / name).read_bytes() == (plain / "authored" / name).read_bytes()


# --- assemble -------------------------------------------------------------------------------------------------


def test_assemble_joins_parts_in_stem_order(tmp_path):
    write_authored(tmp_path, [entry(key="b.1"), entry(key="b.2", release=3)], "b_part.authored.json")
    write_authored(tmp_path, [entry(key="a.1")], "a.authored.json")
    for name in ("a.authored.json", "b_part.authored.json"):
        assert bqb.main(["build", str(tmp_path / "authored" / name)], validate=no_check) == 0
    assert bqb.main(["assemble", str(tmp_path)]) == 0
    draft = json.loads((tmp_path / "draft.variants.json").read_text("utf8"))
    assert list(draft) == ["format", "version", "source", "variants"]
    assert draft["source"] == f"scenario_20261114:{tmp_path.name}"
    assert [v["key"] for v in draft["variants"]] == ["a.1", "b.1", "b.2"]
    fields = json.loads((tmp_path / "fields.json").read_text("utf8"))
    assert list(fields) == ["a.1", "b.1", "b.2"] and fields["b.2"]["opens_after_reviews"] == 3


def test_assemble_errors_and_new_word_note():
    doc, fields = bqb.build_batch([entry(key="k")], "a")
    with pytest.raises(bqb.BatchError, match="b: duplicate key k"):
        bqb.assemble_batch([("a", doc, fields), ("b", doc, fields)], "batch")
    with pytest.raises(bqb.BatchError, match="a: fields file lacks 1 keys"):
        bqb.assemble_batch([("a", doc, {})], "batch")
    with pytest.raises(bqb.BatchError, match="a: fields file has 1 keys without a variant"):
        bqb.assemble_batch([("a", doc, {**fields, "z": {}})], "batch")
    word_doc, word_fields = bqb.build_batch([entry("vocab_meaning", key="w", target_id=None, word="新語")], "w", PLAN)
    draft, _ = bqb.assemble_batch([("w", word_doc, word_fields)], "w9")
    assert list(draft) == ["format", "version", "source", "note", "variants"]


# --- retarget -------------------------------------------------------------------------------------------------


def word_entries():
    return [entry("vocab_meaning", key="w.001", target_id=None, word="新語", prompt="しんご", span="しんご",
                  choices=["新词", "旧词"], answer="新词"),
            entry("vocab_usage", key="w.002", target_id=None, word="新語", prompt="新語を書く。", span="新語",
                  answer="しんご"),
            entry("grammar_cloze", key="g.001")]


def direct_entries():
    return [{**{k: v for k, v in e.items() if k != "word"}, "target_id": REAL} if e.get("word") else e
            for e in word_entries()]


@pytest.mark.parametrize("mapping", [{"test:2": REAL}, {"新語": REAL}, {"test:2": REAL, "新語": "word:other"},
                                     [{"id": REAL, "word_id": "test:2", "title": "新語", "reading": "しんご"}]])
def test_retarget_equals_a_direct_build_with_the_real_id(tmp_path, mapping):
    proxy_doc, fields = bqb.build_batch(word_entries(), "w.authored.json", PLAN)
    direct_doc, direct_fields = bqb.build_batch(direct_entries(), "w.authored.json")
    assert proxy_doc != direct_doc and fields == direct_fields
    source, ids, fields_path, out = (tmp_path / n for n in ("w.variants.json", "ids.json", "f.json", "out.json"))
    bqb.write_json(source, proxy_doc)
    bqb.write_json(ids, mapping)
    bqb.write_json(fields_path, fields)
    argv = ["retarget", str(source), "--ids", str(ids), "--fields", str(fields_path), "-o", str(out)]
    assert bqb.main(argv, validate=bqb.app_practice_validator()) == 0
    expected = tmp_path / "direct.json"
    bqb.write_json(expected, direct_doc)
    assert out.read_bytes() == expected.read_bytes()


def test_retarget_of_an_assembled_draft_drops_the_proxy_note():
    proxy_doc, fields = bqb.build_batch(word_entries(), "w", PLAN)
    direct_doc, _ = bqb.build_batch(direct_entries(), "w")
    draft, _ = bqb.assemble_batch([("w", proxy_doc, fields)], "w9")
    direct_draft, _ = bqb.assemble_batch([("w", direct_doc, fields)], "w9")
    assert bqb.retarget_document(draft, bqb.lesson_id_index({"test:2": REAL})) == direct_draft


def test_retarget_leaves_other_variants_unchanged():
    proxy_doc, _ = bqb.build_batch(word_entries(), "w", PLAN)
    result = bqb.retarget_document(proxy_doc, bqb.lesson_id_index({"test:2": REAL}))
    assert result["variants"][2] == proxy_doc["variants"][2]
    assert all("new_word" not in v for v in result["variants"])
    assert "new_word" in proxy_doc["variants"][0]  # the input is not changed


def test_retarget_errors():
    proxy_doc, fields = bqb.build_batch(word_entries(), "w", PLAN)
    with pytest.raises(bqb.BatchError, match=r"2 new-word variants unmapped: w.001 \(新語, test:2\); w.002"):
        bqb.retarget_document(proxy_doc, bqb.lesson_id_index({"test:9": REAL}))
    ambiguous = [{"id": REAL, "word_id": "test:2", "title": "新語"}, {"id": "word:x", "word_id": "test:2", "title": "新語"}]
    with pytest.raises(bqb.BatchError, match="unmapped"):
        bqb.retarget_document(proxy_doc, bqb.lesson_id_index(ambiguous))
    edited = json.loads(json.dumps(proxy_doc))
    edited["variants"][0]["template"]["prompt"] = "かえた"
    with pytest.raises(bqb.BatchError, match="w.001: context_id does not match the proxy target"):
        bqb.retarget_document(edited, bqb.lesson_id_index({"test:2": REAL}))
    with pytest.raises(bqb.BatchError, match="no lesson id"):
        bqb.lesson_id_index({"test:2": ""})
    assert bqb.fields_key_problems(proxy_doc, {}) == ["fields file lacks 3 keys: ['w.001', 'w.002', 'g.001']"]


# --- needs (author-declared dependencies the dependency tool cannot detect) ----------------------------------

NEEDS = ["grammar:test:listing_to", "word:test:5:real:sense:1"]


def test_needs_go_to_the_fields_file_only_and_leave_everything_else_byte_identical(tmp_path):
    plain, with_needs = tmp_path / "plain", tmp_path / "needs"
    write_authored(plain, [entry(), entry("grammar_meaning", key="t.m.001")])
    write_authored(with_needs, [entry(needs=NEEDS), entry("grammar_meaning", key="t.m.001")])
    for folder in (plain, with_needs):
        assert bqb.main(["build", str(folder / "authored" / "pt.authored.json")], validate=no_check) == 0
    assert ((plain / "authored" / "pt.variants.json").read_bytes()
            == (with_needs / "authored" / "pt.variants.json").read_bytes())
    plain_fields = json.loads((plain / "authored" / "pt.fields.json").read_text("utf8"))
    fields = json.loads((with_needs / "authored" / "pt.fields.json").read_text("utf8"))
    assert "needs" not in plain_fields["t.grammar_cloze.001"] and "needs" not in fields["t.m.001"]
    assert fields["t.grammar_cloze.001"] == {**plain_fields["t.grammar_cloze.001"], "needs": NEEDS}
    assert list(fields["t.grammar_cloze.001"]) == ["opens_after_reviews", "scenario_id", "needs"]


@pytest.mark.parametrize("needs,message", [
    ([], "needs must be a list of 1..8"), ("grammar:x:y", "needs must be a list of 1..8"),
    ([f"grammar:n{i}" for i in range(9)], "needs must be a list of 1..8"),
    (["grammar:a", ""], "needs must be a list of 1..8 non-empty"), (["grammar:a", " "], "needs must be a list"),
    (["grammar:a", 3], "needs must be a list"), (["grammar:a", "grammar:a"], "needs repeats an id"),
    (["grammar:x"], "needs names the entry's own target 'grammar:x'")])
def test_needs_errors_name_the_key(needs, message):
    with pytest.raises(bqb.BatchError, match=f"t.grammar_cloze.001: {message}"):
        build_one(entry(needs=needs))


def test_a_need_naming_a_stand_in_id_is_reported_at_build_and_at_retarget(tmp_path):
    with pytest.raises(bqb.BatchError, match=f"g.001: need '{PROXY}' is a new word's stand-in id"):
        bqb.build_batch([entry(key="g.001", needs=[PROXY])], "w", PLAN)
    # A word entry naming its own stand-in names its own target.
    with pytest.raises(bqb.BatchError, match="names the entry's own target"):
        bqb.build_batch([entry("vocab_meaning", key="w.001", target_id=None, word="新語", needs=[PROXY])], "w", PLAN)
    # retarget never rewrites a need; a stand-in among the needs of the fields file is reported.
    proxy_doc, fields = bqb.build_batch(word_entries(), "w", PLAN)
    fields["g.001"]["needs"] = [PROXY, "grammar:test:listing_to"]
    source, ids, fields_path, out = (tmp_path / n for n in ("w.variants.json", "ids.json", "f.json", "out.json"))
    bqb.write_json(source, proxy_doc)
    bqb.write_json(ids, {"test:2": REAL})
    bqb.write_json(fields_path, fields)
    argv = ["retarget", str(source), "--ids", str(ids), "--fields", str(fields_path), "-o", str(out)]
    assert bqb.main(argv, validate=no_check) == 1 and not out.exists()
    assert bqb.fields_needs_problems(proxy_doc, fields) == [
        f"g.001: need '{PROXY}' is a new word's stand-in id; name the real lesson id"]
    fields["g.001"]["needs"] = [REAL, "grammar:test:listing_to"]
    bqb.write_json(fields_path, fields)
    assert bqb.main(argv, validate=no_check) == 0
    assert json.loads(fields_path.read_text("utf8"))["g.001"]["needs"] == [REAL, "grammar:test:listing_to"]


def test_the_builders_own_limits_equal_the_helpers_and_the_apps():
    # The builder runs without the app and without the helper, so its two limits are copies of theirs.
    from kanamemory.learning_questions import MAX_OPENS_AFTER_REVIEWS
    from practice_authoring_fields import ANSWER_FORM_FIELDS, MAX_NEEDS
    assert (bqb.MAX_NEEDS, bqb.MAX_RELEASE) == (MAX_NEEDS, MAX_OPENS_AFTER_REVIEWS)
    assert bqb.ANSWER_FORM_FIELDS == ANSWER_FORM_FIELDS


# --- strict typed answers, the whole-expression recall question, the answer's display form ----------------------


def recall_entry(**extra):
    """A word lesson's "say the whole expression" question: Chinese situation cue -> the expression, typed."""
    base = {"key": "t.recall.001", "target_id": "word:test:yoroshiku", "kind": "vocab_recall",
            "prompt": "第一次见面，自我介绍完，你最后说什么？", "task": "写出整句表达。",
            "answer": "よろしくお願いします", "accepted": ["よろしくおねがいします"], "strict": True,
            "feedback": "よろしくお願いします。\n请多关照。", "scenario": "self_intro"}
    base.update(extra)
    return {k: v for k, v in base.items() if v is not None}


@pytest.mark.parametrize("kind", ["controlled_sentence_production", "grammar_transform", "grammar_cloze",
                                  "vocab_usage", "vocab_reading"])
def test_typed_kinds_require_explicit_strict_and_keep_authored_value(kind):
    plain = entry(kind, prompt="あれ（　）です。", choices=None) if kind != "grammar_cloze" else entry()
    plain.pop("choices", None)
    plain.pop("strict", None)
    with pytest.raises(bqb.BatchError, match="must explicitly set strict"):
        bqb.build_batch([plain], "x.authored.json")
    strict, _ = build_one({**plain, "strict": True})
    explicit, _ = build_one({**plain, "strict": False})
    assert strict["template"]["input_mode"] == "text" and strict["template"]["strict"] is True
    assert explicit["template"]["strict"] is False
    assert {**strict["template"], "strict": False} == explicit["template"]
    assert list(strict["template"]) == list(explicit["template"])


@pytest.mark.parametrize("change,message", [
    ({"strict": "true"}, "strict must be true or false"),
    ({"strict": True, "choices": ["は", "が"]}, "only on a typed answer"),
    ({"kind": "grammar_meaning", "strict": True, "choices": ["は", "が"]}, "only on a typed answer"),
    ({"kind": "grammar_reorder", "strict": True, "blocks": ["あれ", "は"], "prompt": None, "answer": None},
     "only on a typed answer"),
])
def test_strict_is_refused_where_the_builder_does_not_decide_it(change, message):
    item = {k: v for k, v in {**entry(), **change}.items() if v is not None}
    with pytest.raises(bqb.BatchError) as caught:
        bqb.build_batch([item], "x.authored.json")
    assert message in str(caught.value)


def test_vocab_recall_builds_the_whole_expression_question_of_a_word_lesson():
    variant, fields = build_one(recall_entry())
    t = variant["template"]
    assert variant["kind"] == "vocab_recall" and variant["target_id"] == "word:test:yoroshiku"
    assert list(t) == ["prompt", "task", "answer", "accepted_answers", "choices", "input_mode", "strict", "safe",
                       "feedback", "support", "practice"]
    assert (t["input_mode"], t["strict"], t["safe"], t["choices"]) == ("text", True, False, [])
    assert t["accepted_answers"] == ["よろしくお願いします", "よろしくおねがいします"]
    assert t["support"] == {"audio_safe": False, "reading_safe": False, "accent_safe": False}
    practice = t["practice"]
    assert (practice["task_family"], practice["scaffold"], practice["coverage_scope"], practice["assessed_ids"]) == (
        "expression_recall", "retrieval", "focused", ["word:test:yoroshiku"])
    prompt = t["prompt"]
    assert practice["target_spans"] == [{"start": 0, "end": len(prompt), "quote": prompt}]
    assert fields == {"opens_after_reviews": 0, "scenario_id": "self_intro"}
    # The app's own check accepts the template; the kind is a word kind of the use ability.
    from kanamemory.learning_questions import KIND_ABILITIES, WORD_KINDS, validate_practice
    validate_practice(t, target_id=variant["target_id"])
    assert KIND_ABILITIES["vocab_recall"] == "use" and "vocab_recall" in WORD_KINDS
    # The Chinese cue is shown in the interface face, the typed expression in the Japanese study face (the
    # word_form_recall family is a Japanese gap sentence, so it would put the cue in the study face).
    from kanamemory.question_support import learning_text_role
    question = {"kind": "vocab_recall", "practice": practice}
    assert (learning_text_role(question, "prompt"), learning_text_role(question, "answer")) == ("ui", "study")
    gap, _ = build_one(recall_entry(prompt="（　）。", family="word_form_recall"))
    assert learning_text_role({"kind": "vocab_recall", "practice": gap["template"]["practice"]}, "prompt") == "study"


def test_vocab_reading_builds_contextual_reading_question():
    item = {"key": "t.reading.001", "target_id": "word:test:sensei", "kind": "vocab_reading",
            "prompt": "先生に聞いてください。", "span": "先生", "task": "标记部分怎么读？",
            "answer": "せんせい", "strict": True,
            "feedback": "先生：せんせい\n请问老师。", "scenario": "classroom"}
    variant, fields = build_one(item)
    t = variant["template"]
    assert variant["kind"] == "vocab_reading" and variant["target_id"] == "word:test:sensei"
    assert list(t) == ["prompt", "task", "answer", "accepted_answers", "choices", "input_mode", "strict", "safe",
                       "feedback", "support", "practice"]
    assert (t["input_mode"], t["strict"], t["safe"], t["choices"]) == ("text", True, False, [])
    assert t["accepted_answers"] == ["せんせい"]
    assert t["support"] == bqb.NO_SUPPORT
    practice = t["practice"]
    assert (practice["task_family"], practice["scaffold"], practice["coverage_scope"], practice["assessed_ids"]) == (
        "contextual_reading", "retrieval", "focused", ["word:test:sensei"])
    assert practice["target_spans"] == [{"start": 0, "end": 2, "quote": "先生"}]
    assert fields == {"opens_after_reviews": 0, "scenario_id": "classroom"}
    from kanamemory import learning_questions as lq
    lq.validate_practice(t, target_id=variant["target_id"])
    assert lq.KIND_ABILITIES["vocab_reading"] == "reading" and "vocab_reading" in lq.WORD_KINDS
    word_item = {"id": "word:test:sensei", "family": "word", "title": "先生", "reading": "せんせい",
                 "meaning": "老师", "revision": "r1", "abilities": ["understanding", "reading", "use"],
                 "question_templates": {"vocab_reading": [t]}}
    q = lq.build_learning_question(word_item["id"], "vocab_reading", item=word_item, apply_review=False)
    assert lq.grade_learning_answer(q, "せんせい")["status"] == "correct"
    assert lq.grade_learning_answer(q, "せんせ")["status"] == "incorrect"


def test_answer_display_and_reading_go_to_the_fields_never_into_the_template():
    plain_variant, plain_fields = build_one(recall_entry(answer="よろしくおねがいします", accepted=None))
    variant, fields = build_one(recall_entry(answer="よろしくおねがいします", accepted=None,
                                             answer_display="よろしくお願いします"))
    assert variant == plain_variant
    assert fields == {**plain_fields, "answer_display": "よろしくお願いします"}
    _, fields = build_one(recall_entry(answer_display="宜しくお願いします", answer_reading="よろしくおねがいします"))
    assert (fields["answer_display"], fields["answer_reading"]) == ("宜しくお願いします", "よろしくおねがいします")


@pytest.mark.parametrize("change,message", [
    ({"answer_display": ""}, "answer_display must be a non-empty string"),
    ({"answer_display": " 誰 "}, "without surrounding space"),
    ({"answer_display": 3}, "answer_display must be a non-empty string"),
    ({"answer_reading": "だれ"}, "answer_reading is the reading of answer_display; give both"),
])
def test_answer_form_field_types_are_checked_without_the_app(change, message):
    with pytest.raises(bqb.BatchError) as caught:
        bqb.build_batch([{**entry(), **change}], "x.authored.json")
    assert message in str(caught.value)


def test_main_build_checks_the_answer_form_with_the_app_and_writes_nothing_on_a_failure(tmp_path, capsys):
    good = recall_entry(answer="よろしくおねがいします", accepted=None, answer_display="よろしくお願いします")
    bad = recall_entry(key="t.recall.002", answer_display="宜しく", answer_reading="よろしくおねがいします")
    source = write_authored(tmp_path, [good, bad])
    assert bqb.main(["build", str(source)], validate=no_check) == 1
    assert "t.recall.002" in capsys.readouterr().err and not (tmp_path / "authored" / "pt.variants.json").exists()
    source = write_authored(tmp_path, [good])
    assert bqb.main(["build", str(source)], validate=no_check) == 0
    fields = json.loads((tmp_path / "authored" / "pt.fields.json").read_text("utf8"))
    assert fields["t.recall.001"]["answer_display"] == "よろしくお願いします"


def test_wrong_options_become_the_templates_known_wrong_and_are_checked():
    variant, fields = build_one(entry(choices=["は", "が", "わ"], wrong=["わ"]))
    t = variant["template"]
    assert t["known_wrong"] == ["わ"] and "wrong" not in fields
    assert list(t) == ["prompt", "task", "answer", "choices", "input_mode", "strict", "safe", "known_wrong",
                       "feedback", "practice"]
    assert "known_wrong" not in build_one(entry())[0]["template"]  # without the field: unchanged shape
    for change, message in (({"wrong": ["で"]}, "is not one of the choices"), ({"wrong": ["は"]}, "names the answer"),
                            ({"wrong": []}, "non-empty list"), ({"wrong": ["が", "が"]}, "non-empty list"),
                            ({"wrong": ["が"], "choices": None}, "only a choice entry")):
        with pytest.raises(bqb.BatchError) as caught:
            bqb.build_batch([entry(**{"choices": ["は", "が", "を"], **change})], "x.authored.json")
        assert message in str(caught.value)


def test_option_notes_and_expression_lesson_new_kinds_build_and_validate():
    from kanamemory import learning_questions as lq
    # Optional option_notes on a choice entry builds cleanly and leaves entries without it unchanged.
    variant, _ = build_one(entry(choices=["は", "が", "を"],
                                 option_notes={"が": "主语标记。", "を": "宾语标记。"}))
    assert variant["template"]["option_notes"] == {"が": "主语标记。", "を": "宾语标记。"}
    assert "option_notes" not in build_one(entry())[0]["template"]
    for change, message in (
        ({"option_notes": {"に": "x"}}, "not one of the choices"),
        ({"option_notes": {}}, "non-empty object"),
        ({"option_notes": {"は": "  "}}, "non-empty string"),
        ({"option_notes": {"は": "x"}, "choices": None}, "only allowed on a choice entry"),
    ):
        with pytest.raises(bqb.BatchError) as caught:
            bqb.build_batch([entry(**{"choices": ["は", "が"], **change})], "x.authored.json")
        assert message in str(caught.value)
    # Item 7: expression lesson grammar_cloze (partial gap) and grammar_meaning with task_family=usage_judgment.
    expr_item = {"id": "grammar:expression:ojama_shimashita", "family": "grammar", "domain": "expression",
                 "title": "お邪魔しました", "reading": "おじゃましました", "revision": "r1",
                 "abilities": ["understanding", "application"], "question_templates": {}}
    cloze_v, _ = build_one(entry("grammar_cloze", key="expr.cloze.1", target_id=expr_item["id"],
                                 prompt="A：お邪魔（　）。", task="选择恰当的表达。",
                                 choices=["しました", "します", "してください", "でした"], answer="しました"))
    judge_v, _ = build_one(entry("grammar_meaning", key="expr.judge.1", target_id=expr_item["id"],
                                 family="usage_judgment", prompt="刚进别人家门时说「お邪魔しました」。",
                                 task="这种说法对不对？", choices=["不对，离开时才说", "对，进门时说"],
                                 answer="不对，离开时才说"))
    expr_item["question_templates"] = {"grammar_cloze": [cloze_v["template"]],
                                       "grammar_meaning": [judge_v["template"]]}
    q_cloze = lq.build_learning_question(expr_item["id"], "grammar_cloze", item=expr_item, apply_review=False)
    q_judge = lq.build_learning_question(expr_item["id"], "grammar_meaning", item=expr_item, apply_review=False)
    assert q_cloze["ability"] == "application" and q_judge["practice"]["task_family"] == "usage_judgment"
    assert lq.grade_learning_answer(q_cloze, "しました")["status"] == "correct"
    assert lq.grade_learning_answer(q_judge, "不对，离开时才说")["status"] == "correct"


def test_apology_set_expressions_do_not_trigger_polarity_conflict():
    # すみません / すいません / 申し訳ありません end in ません but are neutral apology expressions.
    for answers in (
        ["ごめんなさい", "すみません", "すいません"],
        ["すみませんでした", "ごめんなさい"],
        ["申し訳ありません", "ごめんなさい"],
        ["とんでもありません", "いいえ、大丈夫です"],
    ):
        assert bqb.polarity_conflict(answers) is None
        variant, _ = build_one(entry("vocab_recall", target_id="word:test:sorry",
                                     prompt="对不起。", answer=answers[0], accepted=answers[1:]))
        assert variant["template"]["accepted_answers"] == answers


# --- 3 new question families (2026-12-03): multi_cloze, reading_comprehension, pronunciation/pitch ------------


def test_multi_cloze_builds_validates_retargets_and_grades_in_app():
    from kanamemory import learning_questions as lq
    # 1. Grammar multi_cloze with 2 primary slots (auto blank anchors, gap1/gap2, canonical cloze1 answer)
    g_item = {"id": "grammar:copula:polite", "family": "grammar", "title": "です", "reading": "です",
              "revision": "r1", "abilities": ["understanding", "application"], "question_templates": {}}
    v_gram, _ = build_one({
        "key": "mc.gram.1", "target_id": g_item["id"], "kind": "grammar_cloze",
        "prompt": "私は会社員（1）。\nわたしは学生（2）。",
        "task": "我是公司职员。\n我是学生。",
        "slots": [
            {"choices": ["です", "ます", "を"]},
            {"choices": ["です", "ます", "を"]},
        ],
        "combinations": [["です", "です"]],
        "feedback": "私は会社員です。\nわたしは学生です。",
        "scenario": "self_intro",
    })
    t_gram = v_gram["template"]
    assert t_gram["input_mode"] == "multi_cloze" and t_gram["strict"] is True and t_gram["safe"] is False
    assert t_gram["answer"] == 'cloze1:["です","です"]'
    assert t_gram["accepted_answers"] == ['cloze1:["です","です"]']
    assert t_gram["choices"] == []
    assert t_gram["practice"]["scaffold"] == "cued"
    assert t_gram["practice"]["task_family"] == "multi_gap"
    assert t_gram["practice"]["coverage_scope"] == "focused"
    assert t_gram["practice"]["assessed_ids"] == [g_item["id"]]
    assert [s["quote"] for s in t_gram["multi_cloze"]["slots"]] == ["（1）", "（2）"]
    g_item["question_templates"] = {"grammar_cloze": [t_gram]}
    q_gram = lq.build_learning_question(g_item["id"], "grammar_cloze", item=g_item, apply_review=False)
    assert lq.grade_learning_answer(q_gram, 'cloze1:["です","です"]')["status"] == "correct"
    assert lq.grade_learning_answer(q_gram, 'cloze1:["です","ます"]')["status"] == "incorrect"

    # 2. Cumulative word multi_cloze (1 background slot + 1 primary slot) + new-word retarget
    w_item = {"id": "word:test:tegami", "family": "word", "title": "手紙", "reading": "てがみ",
              "meaning": "信", "revision": "r1", "abilities": ["understanding", "reading", "use"],
              "question_templates": {}}
    plan = {"words": {"手紙": {"proxy_id": "word:proxy:1", "entry_id": "e:tegami"}}}
    doc, _ = bqb.build_batch([{
        "key": "mc.word.1", "word": "手紙", "kind": "vocab_context_choice",
        "prompt": "（1）に（2）を書きます。",
        "task": "填入恰当的词。",
        "slots": [
            {"choices": ["友達", "手紙", "薬"], "role": "background",
             "target_id": "word:test:tomodachi", "ability": "use"},
            {"choices": ["手紙", "友達", "薬"]},
        ],
        "combinations": [["友達", "手紙"]],
        "feedback": "友達に手紙を書きます。给朋友写信。",
        "scenario": "daily_life",
    }], "mc.authored.json", plan=plan)
    retargeted = bqb.retarget_document(doc, bqb.lesson_id_index({"e:tegami": w_item["id"]}))
    t_word = retargeted["variants"][0]["template"]
    assert t_word["practice"]["coverage_scope"] == "cumulative"
    assert t_word["practice"]["background_ids"] == ["word:test:tomodachi"]
    assert t_word["practice"]["assessed_ids"] == [w_item["id"], "word:test:tomodachi"]
    assert t_word["multi_cloze"]["slots"][1]["target_id"] == w_item["id"]
    w_item["question_templates"] = {"vocab_context_choice": [t_word]}
    q_word = lq.build_learning_question(w_item["id"], "vocab_context_choice", item=w_item, apply_review=False)
    assert lq.grade_learning_answer(q_word, 'cloze1:["友達","手紙"]')["status"] == "correct"

    # 3. Rejections: per-slot notes forbidden, wrong blank count, unsupported kind, strict forbidden
    bad_cases = [
        ({"key": "mc.bad.note", "target_id": g_item["id"], "kind": "grammar_cloze",
          "prompt": "（1）と（2）", "task": "填空。", "feedback": "说明。", "scenario": "s1",
          "slots": [{"choices": ["a", "b"], "note": "逐空说明"}, {"choices": ["c", "d"]}],
          "combinations": [["a", "c"]]}, "per-slot explanations are forbidden"),
        ({"key": "mc.bad.blanks", "target_id": g_item["id"], "kind": "grammar_cloze",
          "prompt": "（1）だけ", "task": "填空。", "feedback": "说明。", "scenario": "s1",
          "slots": [{"choices": ["a", "b"]}, {"choices": ["c", "d"]}],
          "combinations": [["a", "c"]]}, "prompt has 1 blank"),
        ({"key": "mc.bad.kind", "target_id": g_item["id"], "kind": "grammar_meaning",
          "prompt": "（1）と（2）", "task": "填空。", "feedback": "说明。", "scenario": "s1",
          "slots": [{"choices": ["a", "b"]}, {"choices": ["c", "d"]}],
          "combinations": [["a", "c"]]}, "multi_cloze is not allowed"),
        ({"key": "mc.bad.strict", "target_id": g_item["id"], "kind": "grammar_cloze", "strict": True,
          "prompt": "（1）と（2）", "task": "填空。", "feedback": "说明。", "scenario": "s1",
          "slots": [{"choices": ["a", "b"]}, {"choices": ["c", "d"]}],
          "combinations": [["a", "c"]]}, "only on a typed answer"),
        ({"key": "mc.bad.order", "target_id": g_item["id"], "kind": "grammar_cloze",
          "prompt": "私（2）学生（1）。", "task": "填空。", "feedback": "说明。", "scenario": "s1",
          "slots": [{"choices": ["a", "b"]}, {"choices": ["c", "d"]}],
          "combinations": [["a", "c"]]}, "numbered blanks must appear in order"),
        ({"key": "mc.bad.mixed", "target_id": g_item["id"], "kind": "grammar_cloze",
          "prompt": "私（1）学生（\u3000）。", "task": "填空。", "feedback": "说明。", "scenario": "s1",
          "slots": [{"choices": ["a", "b"]}, {"choices": ["c", "d"]}],
          "combinations": [["a", "c"]]}, "mixes numbered and unnumbered blanks"),
    ]
    for bad_entry, msg in bad_cases:
        with pytest.raises(bqb.BatchError, match=msg):
            bqb.build_batch([bad_entry], "bad_mc.authored.json")

    # 4. Audit follow-up: retarget rewrites same-batch new-word proxies in background slots, background_ids, assessed_ids
    plan2 = {"words": {
        "手紙": {"proxy_id": "word:proxy:1", "entry_id": "e:tegami"},
        "友達": {"proxy_id": "word:proxy:2", "entry_id": "e:tomodachi"},
    }}
    doc2, _ = bqb.build_batch([
        {"key": "mc.batch.a", "word": "手紙", "kind": "vocab_context_choice",
         "prompt": "（1）に（2）を書きます。", "task": "填空。",
         "slots": [
             {"choices": ["友達", "手紙"], "role": "background", "target_id": "word:proxy:2", "ability": "use"},
             {"choices": ["手紙", "友達"]},
         ],
         "combinations": [["友達", "手紙"]], "feedback": "友達に手紙を書きます。", "scenario": "s1"},
        {"key": "mc.batch.b", "word": "友達", "kind": "vocab_meaning",
         "prompt": "友達に会います。", "task": "选择意思。", "choices": ["朋友", "老师"],
         "answer": "朋友", "feedback": "朋友。", "scenario": "s1"},
    ], "mc2.authored.json", plan=plan2)
    ret2 = bqb.retarget_document(doc2, bqb.lesson_id_index({"e:tegami": "word:real:tegami", "e:tomodachi": "word:real:tomodachi"}))
    t_a = ret2["variants"][0]["template"]
    assert t_a["multi_cloze"]["slots"][0]["target_id"] == "word:real:tomodachi"
    assert t_a["multi_cloze"]["slots"][1]["target_id"] == "word:real:tegami"
    assert t_a["practice"]["background_ids"] == ["word:real:tomodachi"]
    assert t_a["practice"]["assessed_ids"] == ["word:real:tegami", "word:real:tomodachi"]
    # Unmapped background proxy raises BatchError loudly instead of leaking word:proxy:99
    doc_bad, _ = bqb.build_batch([{
        "key": "mc.batch.orphan", "word": "手紙", "kind": "vocab_context_choice",
        "prompt": "（1）に（2）を書きます。", "task": "填空。",
        "slots": [
            {"choices": ["友達", "手紙"], "role": "background", "target_id": "word:proxy:99", "ability": "use"},
            {"choices": ["手紙", "友達"]},
        ],
        "combinations": [["友達", "手紙"]], "feedback": "说明。", "scenario": "s1",
    }], "mc_bad.authored.json", plan=plan2)
    with pytest.raises(bqb.BatchError, match="unmapped proxy id 'word:proxy:99'"):
        bqb.retarget_document(doc_bad, bqb.lesson_id_index({"e:tegami": "word:real:tegami"}))


def test_reading_comprehension_builds_validates_and_grades_in_app():
    from kanamemory import learning_questions as lq
    w_item = {"id": "word:test:kippu", "family": "word", "title": "切符", "reading": "きっぷ",
              "meaning": "车票", "revision": "r1", "abilities": ["understanding", "reading", "use"],
              "question_templates": {}}
    v_rc, _ = build_one({
        "key": "rc.1", "target_id": w_item["id"], "kind": "reading_comprehension",
        "prompt": "これは切符ではありません。",
        "task": "选出整句的意思。",
        "choices": ["这不是车票。", "这是一张车票。", "这些是两张车票。"],
        "answer": "这不是车票。",
        "span": "切符",
        "feedback": "これは切符ではありません。\n这不是车票。",
        "scenario": "station",
        "option_notes": {"这是一张车票。": "句尾是否定ではありません。"},
    })
    t_rc = v_rc["template"]
    assert t_rc["input_mode"] == "choice" and t_rc["strict"] is True and t_rc["safe"] is True
    assert t_rc["support"] == bqb.SAFE_SUPPORT
    assert t_rc["practice"]["task_family"] == "reading_comprehension"
    assert t_rc["practice"]["target_spans"] == [{"start": 3, "end": 5, "quote": "切符"}]
    w_item["question_templates"] = {"reading_comprehension": [t_rc]}
    q_rc = lq.build_learning_question(w_item["id"], "reading_comprehension", item=w_item, apply_review=False)
    assert q_rc["ability"] == "understanding" and q_rc["optional_audio_text"] == t_rc["prompt"]
    assert lq.grade_learning_answer(q_rc, "这不是车票。")["status"] == "correct"


def test_pronunciation_choice_text_and_pitch_modes_build_validate_and_grade_in_app():
    from kanamemory import learning_questions as lq
    p_item = {"id": "pronunciation:accent_basics", "family": "grammar", "domain": "pronunciation",
              "title": "声调入门", "reading": "", "revision": "r1",
              "abilities": ["understanding", "application"], "question_templates": {}}
    # 1. pronunciation_rule (choice)
    v_choice, _ = build_one({
        "key": "pr.choice.1", "target_id": p_item["id"], "kind": "pronunciation_rule",
        "prompt": "あめ", "task": "这个词有几拍？",
        "choices": ["2", "1", "3", "4"], "answer": "2",
        "feedback": "雨：あ・め，2拍。", "scenario": "mora_intro",
    })
    t_choice = v_choice["template"]
    assert t_choice["safe"] is False and t_choice["text_roles"] == {"prompt": "study", "answer": "ui"}

    # 2. pronunciation_application (typed text, explicit strict required)
    v_text, _ = build_one({
        "key": "pa.text.1", "target_id": p_item["id"], "kind": "pronunciation_application",
        "prompt": "あめ", "task": "写出这个词的拍数。", "answer": "2", "strict": True,
        "feedback": "雨：あ・め，共2拍。", "scenario": "mora_intro",
    })
    assert v_text["template"]["input_mode"] == "text" and v_text["template"]["strict"] is True

    # 3. pitch_identify (pronunciation_rule)
    v_pid, _ = build_one({
        "key": "pr.pid.1", "target_id": p_item["id"], "kind": "pronunciation_rule",
        "input_mode": "pitch_identify", "task": "判断词有几拍、几型。",
        "pitch_practice": {
            "word": "雨", "reading": "あめ", "morae": ["あ", "め"], "accent": 1,
            "particle": "が", "particle_morae": ["が"],
        },
        "feedback": "雨：2拍、1型。第1拍后下降。", "scenario": "accent_intro",
    })
    t_pid = v_pid["template"]
    assert t_pid["prompt"] == "あめが"
    assert t_pid["answer"] == 'pp1:{"accent":1,"mode":"pitch_identify","mora_count":2}'
    assert t_pid["practice"]["scaffold"] == "recognition"

    # 4. pitch_fill (pronunciation_application)
    v_pfill, _ = build_one({
        "key": "pa.pfill.1", "target_id": p_item["id"], "kind": "pronunciation_application",
        "input_mode": "pitch_fill", "task": "按2型标出高低。",
        "pitch_practice": {
            "word": "橋", "reading": "はし", "morae": ["は", "し"], "accent": 2,
            "particle": "が", "particle_morae": ["が"],
        },
        "feedback": "橋：2拍、2型。第2拍后下降。", "scenario": "accent_intro",
    })
    t_pfill = v_pfill["template"]
    assert t_pfill["prompt"] == "はしが"
    assert t_pfill["answer"] == 'pp1:{"boundaries":[2],"levels":["L","H","L"],"mode":"pitch_fill","morae":["は","し","が"]}'
    assert t_pfill["practice"]["scaffold"] == "cued"

    # 4b. pronunciation_application multi_cloze (sound_multi_gap) with background pronunciation slot
    v_pmc, _ = build_one({
        "key": "pa.mc.1", "target_id": p_item["id"], "kind": "pronunciation_application",
        "prompt": "あめ\n（1） · （2）", "task": "选择调型与拍数。",
        "slots": [
            {"id": "part1", "choices": ["1型", "0型", "2型"]},
            {"id": "part2", "choices": ["2", "1", "3"], "role": "background",
             "target_id": "pronunciation:mora", "ability": "understanding"},
        ],
        "combinations": [["1型", "2"]],
        "feedback": "雨：1型、2拍。", "scenario": "accent_intro",
    })
    t_pmc = v_pmc["template"]
    assert t_pmc["practice"]["task_family"] == "sound_multi_gap"
    assert t_pmc["practice"]["coverage_scope"] == "cumulative"
    assert t_pmc["practice"]["background_ids"] == ["pronunciation:mora"]

    # End-to-end App snapshot + grading validation across all 5 pronunciation templates
    p_item["question_templates"] = {
        "pronunciation_rule": [t_choice, t_pid],
        "pronunciation_application": [v_text["template"], t_pfill, t_pmc],
    }
    q_choice = lq.build_learning_question(p_item["id"], "pronunciation_rule", variant=0, item=p_item, apply_review=False)
    q_pid = lq.build_learning_question(p_item["id"], "pronunciation_rule", variant=1, item=p_item, apply_review=False)
    q_text = lq.build_learning_question(p_item["id"], "pronunciation_application", variant=0, item=p_item, apply_review=False)
    q_pfill = lq.build_learning_question(p_item["id"], "pronunciation_application", variant=1, item=p_item, apply_review=False)
    q_pmc = lq.build_learning_question(p_item["id"], "pronunciation_application", variant=2, item=p_item, apply_review=False)
    assert lq.grade_learning_answer(q_choice, "2")["status"] == "correct"
    assert lq.grade_learning_answer(q_pid, t_pid["answer"])["status"] == "correct"
    assert lq.grade_learning_answer(q_text, "2")["status"] == "correct"
    assert lq.grade_learning_answer(q_pfill, t_pfill["answer"])["status"] == "correct"
    assert lq.grade_learning_answer(q_pmc, 'cloze1:["1型","2"]')["status"] == "correct"

    # 5. Rejections: flat/final-drop pitch_identify without particle, non-pronunciation target, bad text_roles, missing strict on typed pronunciation
    for bad_entry, msg in (
        ({"key": "pp.bad.nopart", "target_id": p_item["id"], "kind": "pronunciation_rule",
          "input_mode": "pitch_identify", "task": "几拍几型？", "feedback": "说明。", "scenario": "s1",
          "pitch_practice": {"word": "鼻", "reading": "はな", "morae": ["は", "な"], "accent": 0}},
         "requires a following particle"),
        ({"key": "pp.bad.target", "target_id": "grammar:copula:polite", "kind": "pronunciation_rule",
          "input_mode": "pitch_identify", "task": "几拍几型？", "feedback": "说明。", "scenario": "s1",
          "pitch_practice": {"word": "雨", "reading": "あめ", "morae": ["あ", "め"], "accent": 1}},
         "pronunciation:\\* target_id"),
        ({"key": "pr.bad.roles", "target_id": p_item["id"], "kind": "pronunciation_rule",
          "prompt": "あめ", "task": "几拍？", "choices": ["2", "3"], "answer": "2",
          "text_roles": {"prompt": "invalid", "answer": "ui"}, "feedback": "说明。", "scenario": "s1"},
         "text_roles must be"),
        ({"key": "pa.bad.nostrict", "target_id": p_item["id"], "kind": "pronunciation_application",
          "prompt": "あめ", "task": "写出拍数。", "answer": "2", "feedback": "说明。", "scenario": "s1"},
         "must explicitly set strict"),
    ):
        with pytest.raises(bqb.BatchError, match=msg):
            bqb.build_batch([bad_entry], "bad_pron.authored.json")

    # Real verb negative vs affirmative (including 住みます / 住みません) still conflicts.
    assert bqb.polarity_conflict(["住みます", "住みません"]) is not None
    assert bqb.polarity_conflict(["行きます", "行きません"]) is not None


def test_vocab_zh_ja_contrast_choice_template_and_app_validation():
    from kanamemory import learning_questions as lq
    cid = "word:jobu:robust"
    item = {
        "key": "t.contrast.001",
        "target_id": cid,
        "kind": "vocab_zh_ja_contrast",
        "prompt": "この靴はとても丈夫です。",
        "span": "丈夫",
        "task": "句意",
        "answer": "这双鞋非常结实。",
        "choices": ["这双鞋非常结实。", "这双鞋是我丈夫的。", "这双鞋很贵。", "这双鞋很大。"],
        "option_notes": {
            "这双鞋非常结实。": "日语「丈夫」表示“结实、健壮”，不是中文“丈夫（老公）”。",
            "这双鞋是我丈夫的。": "把日语「丈夫」误解成了中文的“丈夫”。",
        },
        "feedback": "この靴はとても丈夫です。\n这双鞋非常结实。\n「丈夫」在日语中意为结实、耐用，而非配偶。",
        "scenario": "daily_routine",
    }
    doc, fields = bqb.build_batch([item], "contrast.authored.json")
    variant = doc["variants"][0]
    t = variant["template"]
    assert variant["kind"] == "vocab_zh_ja_contrast"
    assert (t["input_mode"], t["strict"], t["safe"]) == ("choice", True, True)
    assert t["support"] == bqb.SAFE_SUPPORT
    assert t["practice"]["task_family"] == "vocab_zh_ja_contrast"
    assert t["practice"]["coverage_scope"] == "focused"
    assert t["practice"]["assessed_ids"] == [cid]
    assert t["practice"]["target_spans"] == [{"start": 7, "end": 9, "quote": "丈夫"}]
    assert t["option_notes"] == item["option_notes"]
    assert fields[item["key"]] == {"opens_after_reviews": 0, "scenario_id": "daily_routine"}
    assert bqb.app_problems(doc, lq.validate_practice) == []
    assert bqb.answer_form_problems(doc, fields) == []

    # Bare-word prompt defaults span to the whole word and passes validation too.
    bare = {**item, "key": "t.contrast.002", "prompt": "丈夫", "span": None,
            "task": "本课这个日语词应该用于哪种情况？"}
    bare = {k: v for k, v in bare.items() if v is not None}
    doc2, fields2 = bqb.build_batch([bare], "contrast.authored.json")
    t2 = doc2["variants"][0]["template"]
    assert t2["practice"]["target_spans"] == [{"start": 0, "end": 2, "quote": "丈夫"}]
    assert bqb.app_problems(doc2, lq.validate_practice) == []
    assert bqb.answer_form_problems(doc2, fields2) == []
