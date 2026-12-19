"""Opening route lessons: rank within available controls, never rescore a response."""

from copy import deepcopy

import pytest

from kanamemory import foundation_practice as foundation
from kanamemory.learning_practice_policy import guided_practice_sequence, select_practice_plan
from support.learning_practice_policy_support import CID, choose, lesson, observed, raw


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
