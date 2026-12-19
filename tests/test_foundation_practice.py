"""Opening route lessons: rank within available controls, never rescore a response."""

from copy import deepcopy

import pytest

from kanamemory import foundation_practice as foundation
from kanamemory.learning_practice_policy import guided_practice_sequence, select_practice_plan
from support.learning_practice_policy_support import CID, choose, lesson, observed, raw


def test_fluent_reading_needs_three_independent_ratings_and_available_text():
    written = dict(kind="vocab_reading", stage=2, input_mode="text", load_band=0)
    choice = dict(kind="vocab_reading_choice", stage=0, input_mode="choice", load_band=0)
    good = [{"rating": 3}] * 3
    assert foundation.fluent_reading([choice, written], good) == [written]
    for issue in (dict(rating=2), dict(audio_used=True), dict(reading_uncertain=True)):
        assert not foundation.fluent_reading([choice, written], [*good, {"rating": 4, **issue}])
    assert not foundation.fluent_reading([choice], good)
    assert not foundation.fluent_reading([dict(written, relaxed=1)], good)


def test_first_usage_can_skip_a_whole_translation_for_a_short_gap():
    bank = dict(kind="vocab_usage", family="translation_wordbank", input_mode="reorder", stage=1, load_band=2)
    gap = dict(kind="vocab_usage", family="vocab_usage", input_mode="text", stage=2, load_band=0, single_gap=True)
    assert foundation.opening_word_tasks([bank, gap]) == [gap]
    assert foundation.opening_word_tasks([bank]) == [bank]
    assert foundation.opening_word_tasks([bank, dict(gap, single_gap=False)])[0] == bank


def test_long_judgement_needs_a_safe_scene_alternative():
    long = dict(kind="grammar_meaning", family="usage_judgment", long_scenario=True)
    scene = dict(kind="grammar_meaning", family="grammar_in_context", load_band=1)
    assert foundation.japanese_scenes([long, scene]) == [scene]
    assert foundation.japanese_scenes([long, dict(scene, relaxed=1)])[0] == long


def test_evening_scene_keeps_kana_constraint_and_optional_translation():
    from kanamemory.question_presentation import typed_gap_instruction
    question = dict(target_id="word:jmdict:1001780:おやすみなさい:jmdict:1001780:sense:1",
                    kind="vocab_usage", input_mode="text", prompt="ありがとうございます。（　）。",
                    task="用本课表示“晚安（礼貌的说法）”的单词补全，用假名作答。",
                    practice=dict(task_family="vocab_usage", reviewed=True, schema_version=1))
    view = question["task"], "ui", "", False
    text, _, hint, folded = typed_gap_instruction(question, view)
    assert "もうねます" in text and "假名" in text and folded and "晚安" in hint
    for prompt in ("A：私の家、ここです。ありがとうございます。\nB：いえいえ。（　）。",
                   "A：大丈夫ですか。\nB：はい、大丈夫です。（　）。"):
        assert "22:00" in typed_gap_instruction(dict(question, prompt=prompt), view)[0]
    assert "もうねます" not in typed_gap_instruction(dict(question, target_id="other"), view)[0]


def foundation_item(monkeypatch):
    monkeypatch.setattr(foundation, "foundation_ids", lambda: {CID})
    item = lesson()
    tasks = item["question_templates"]["grammar_cloze"]
    tasks[0]["prompt"] = "w" + "窓を開けてください。" * 5
    tasks[1]["prompt"] = "d：はい。"
    tasks[2]["prompt"] = "l：明日、行きますか。\nはい、行き（　）。"
    return item


def test_light_start_then_context_then_independent_recall(monkeypatch):
    item = foundation_item(monkeypatch)
    tasks = item["question_templates"]
    tasks["grammar_transform"].pop(0)
    original = deepcopy(item)
    assert choose(item)["variant"] == 1
    first = observed(item, "grammar_cloze", 1)
    assert choose(item, [first]) == dict(kind="grammar_cloze", variant=2, input_mode="choice")
    second = observed(item, "grammar_cloze", 2)
    assert choose(item, [first, second])["input_mode"] == "text"
    assert choose(item, [first, dict(second, translation_opened=True)])["input_mode"] == "choice"
    assert item == original
    for field in ("personal_revision", "ai_generated"):
        assert not foundation.applies(dict(item, **{field: True}))
    monkeypatch.setattr(foundation, "foundation_ids", lambda: set())
    assert choose(item)["variant"] == 0


@pytest.mark.parametrize("break_key", ["assisted", "translation_opened", "incorrect", "revealed"])
def test_partial_step_is_not_independent_or_mandatory(monkeypatch, break_key):
    item = foundation_item(monkeypatch)
    item["question_templates"]["grammar_transform"].append(
        raw("stem", mode="text", scaffold="cued", family="polite_stem_completion"))
    history = [observed(item, "grammar_cloze", 1)]
    assert choose(item, history)["variant"] == 3
    passed = observed(item, "grammar_transform", 3)
    assert choose(item, [*history, passed])["variant"] in (1, 2)
    interrupted = dict(passed)
    if break_key in ("incorrect", "revealed"):
        interrupted.update(correct=False, outcome=break_key)
    else:
        interrupted[break_key] = True
    assert choose(item, [*history, interrupted])["input_mode"] == "choice"
    assert choose(item, history, state={"non_typing_only": True})["input_mode"] == "choice"
    assert choose(item, history, kinds=["grammar_transform"])["input_mode"] == "text"


def test_intro_respects_controls_and_avoid(monkeypatch):
    item = foundation_item(monkeypatch)
    kinds = list(item["question_templates"])
    pair = guided_practice_sequence(item, kinds, non_typing_only=True)
    assert [q["variant"] for q in pair] == [1, 2]
    plan = select_practice_plan(item, "application", kinds, {}, [], avoid=("grammar_cloze", 1))
    assert plan["variant"] == 2


def test_load_does_not_depend_on_solution_or_choice_position():
    candidate = dict(input_mode="reorder", family="sentence_reconstruction", kind="grammar_reorder")
    q = dict(prompt="私 ＿＿ ＿＿ ＿＿", choices=["私", "は", "学生", "です。"], answer="私は学生です。")
    assert foundation.load_band(q, candidate) == 0
    assert foundation.load_band(dict(q, choices=q["choices"][::-1], answer=""), candidate) == 0
    assert foundation.load_band(dict(q, choices=q["choices"] * 2), candidate) == 2
    assert foundation.load_band(q, dict(candidate, input_mode="multi_cloze")) == 2
    assert foundation.load_band(q, dict(candidate, family="translation_wordbank")) == 2
