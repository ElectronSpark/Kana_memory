"""G3: a copula gap's cue carries its answer's form category, never its text."""
from copy import deepcopy

import pytest

from kanamemory.question_kinds.grammar_cloze import COPULA_FORMS, copula_form_cue
from kanamemory.question_presentation import question_presentation


def cloze(answer, task="补全句子：上周不是休息日。", **extra):
    return {"kind": "grammar_cloze", "prompt": "先週は休み（　）。", "task": task,
            "answer": answer, "input_mode": "text", **extra}


@pytest.mark.parametrize("answer,category", [
    ("ではありません", "否定"), ("じゃありません", "否定"), ("ではない", "否定"),
    ("でした", "过去"), ("だった", "过去"),
    ("ではありませんでした", "否定・过去"), ("じゃなかった", "否定・过去"),
    ("ではありませんでした。", "否定・过去"), (" でした ", "过去"),
])
def test_marked_copula_forms_add_only_their_category(answer, category):
    q = cloze(answer)
    before = deepcopy(q)
    view = question_presentation(q)
    assert view == {"instruction": "穴埋め · " + category, "target_spans": [],
                    "folded_hint": "上周不是休息日。", "fold_hint": False, "instruction_role": "ui"}
    assert answer.strip().removesuffix("。") not in view["instruction"] and q == before


@pytest.mark.parametrize("answer", ["です", "だ", "休みでした", "ません", "が", "", None, ["でした"]])
def test_plain_or_non_copula_answers_keep_the_cue(answer):
    assert copula_form_cue(answer) is None
    assert question_presentation(cloze(answer)) == {
        "instruction": "穴埋め", "target_spans": [], "folded_hint": "上周不是休息日。", "fold_hint": False,
        "instruction_role": "study"}


def test_plain_task_cue_also_gains_the_category():
    assert question_presentation(cloze("でした", task="补全括号中的部分。"))["instruction"] == "穴埋め · 过去"


def test_constraint_tasks_kept_verbatim_are_not_rewritten():
    task = "对老师提出请求，保持委婉。"
    assert question_presentation(cloze("ではありません", task=task))["instruction"] == task


@pytest.mark.parametrize("kind", ["grammar_meaning", "grammar_transform", "vocab_context_choice"])
def test_other_kinds_are_unchanged(kind):
    view = question_presentation(cloze("ではありませんでした", kind=kind))
    assert "否定" not in view["instruction"] and "过去" not in view["instruction"]


def test_every_listed_form_is_a_copula_form():
    assert all(form.startswith(("で", "じゃ", "だ")) for form in COPULA_FORMS)
    assert set(COPULA_FORMS.values()) == {None, "否定", "过去", "否定・过去"}


@pytest.mark.parametrize("answer,accepted,expected_suffix", [
    ("みます", ["みます", "見ます"], "礼貌形"),
    ("します", ["します"], "礼貌形"),
    ("のみました", ["のみました", "飲みました"], "礼貌过去"),
    ("おきません", ["おきません", "起きません"], "礼貌否定"),
    ("いいませんでした", ["いいませんでした"], "礼貌过去否定"),
    ("かいます", ["かいます", "買います", "かいました", "買いました"], "礼貌形"),
])
def test_polite_only_vocab_usage_adds_form_category_when_task_omits_it(answer, accepted, expected_suffix):
    q = {
        "kind": "vocab_usage",
        "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
        "prompt": "A：これ、田中さんの家です。\nB：そうですか。私も（　）。",
        "task": "用本课表示“看；观看”的单词补全，用假名作答。",
        "answer": answer,
        "accepted_answers": accepted,
        "input_mode": "text",
    }
    before = deepcopy(q)
    view = question_presentation(q)
    assert view["instruction"] == f"かなで穴埋め · {expected_suffix}"
    assert view["folded_hint"] == "看；观看"
    assert view["instruction_role"] == "ui"
    assert answer not in view["instruction"] and q == before


@pytest.mark.parametrize("q", [
    # Plain form also accepted: no polite-only cue needed.
    {"kind": "vocab_usage", "target_id": "word:jmdict:1456360:よむ:jmdict:1456360:sense:1",
     "prompt": "私は、日本語を少し（　）。", "task": "用本课表示“读”的单词补全，用假名作答。",
     "answer": "よみます", "accepted_answers": ["よみます", "よむ", "読む"], "input_mode": "text"},
    # Authored task already specifies form constraint.
    {"kind": "vocab_usage", "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
     "prompt": "私も（　）。", "task": "用本课表示“看；观看”的单词补全，用假名作答。（用礼貌形）",
     "answer": "みます", "accepted_answers": ["みます"], "input_mode": "text"},
    # Fixed greeting whose lemma itself ends in ます.
    {"kind": "vocab_usage", "target_id": "word:jmdict:2276200:しつれいします:jmdict:2276200:sense:1",
     "prompt": "A：先生、（　）。", "task": "用本课表示“打扰了”的单词补全，用假名作答。",
     "answer": "しつれいします", "accepted_answers": ["しつれいします"], "input_mode": "text"},
    # Choice question does not need a typed form cue.
    {"kind": "vocab_usage", "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
     "prompt": "私も（　）。", "task": "填入表示“看；观看”的本课单词。",
     "answer": "見ます", "choices": ["見ます", "行きます"], "input_mode": "choice"},
])
def test_vocab_usage_skips_polite_cue_when_unneeded(q):
    view = question_presentation(q)
    assert "礼貌" not in view["instruction"]


def test_vocab_usage_skips_polite_cue_when_answer_overlay_adds_plain_form(monkeypatch):
    from kanamemory.answer_policy import source as answer_source
    monkeypatch.setattr(answer_source, "question_row", lambda _q: {"accepted": ["みる", "見る"]})
    q = {
        "kind": "vocab_usage",
        "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
        "prompt": "私も（　）。",
        "task": "用本课表示“看；观看”的单词补全，用假名作答。",
        "answer": "みます",
        "accepted_answers": ["みます", "見ます"],
        "input_mode": "text",
    }
    assert question_presentation(q)["instruction"] == "かなで穴埋め"
