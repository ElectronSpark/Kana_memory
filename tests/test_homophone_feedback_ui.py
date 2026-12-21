"""Feedback distinguishes spelling-only mistakes without changing queue data."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from support.app_fixtures import question_app, setup_app
from support.fake_ui import text_of, descendants
from support.word_spelling_ui_support import spelling_app
from support.word_spelling_ui_support import start
from support.word_spelling_ui_support import word_question
from support.word_spelling_ui_support import buttons
from kanamemory.answer_feedback import build_answer_feedback
from support import kana_support as _ks


@pytest.mark.parametrize("expected,answer,category,caption", [
    ("かんじ", "かんぢ", "spelling", "写法有误 · 读音相同"),
    ("かんじ", "かんし", "reading", "读音不符"),
    ("じず", "ぢす", "mixed", "写法与读音有误"),
])
def test_word_error_category_is_compact_and_persisted(spelling_app, expected, answer, category, caption):
    app = spelling_app
    question = word_question(expected)
    question.metadata["word_romaji_drill"] = True
    question.metadata["practice_config"]["schedule_mode"] = "reinforce"
    # Old automatically generated alternatives must not continue accepting a
    # nonstandard spelling after upgrade; the snapshot itself stays unchanged.
    question = replace(question, accepted_answers=(answer,) if category == "spelling" else ())
    start(app, question)
    original = deepcopy(app.store.get_session_questions(_ks.session_id(app)))
    app.check_answer(answer)
    assert not _ks.answer_correct(app) and caption in text_of(app.body)
    assert "保存并继续" in buttons(app)
    assert "有些困难" not in buttons(app)
    assert not app.store._db.execute("SELECT 1 FROM word_spelling_attempt").fetchone()
    buttons(app)["保存并继续"].on_press(None)
    entry = app.store._db.execute("SELECT correct,evidence_json FROM word_spelling_attempt").fetchone()
    proof = json.loads(entry[1])
    assert entry[0] == 0 and proof["error_category"] == category
    assert app.store.get_session_questions(_ks.session_id(app)) == original
    app.alert.assert_not_called()


def test_permitted_word_variant_has_one_answer_and_keeps_unfinished_tail(spelling_app):
    app = spelling_app
    question = word_question("せかいじゅう")
    question.metadata["word_romaji_drill"] = True
    question.metadata["practice_config"]["schedule_mode"] = "reinforce"
    tail = word_question("がっこう")
    tail.metadata["word_romaji_drill"] = True
    start(app, question, extra=[tail])
    original = deepcopy(app.store.get_session_questions(_ks.session_id(app)))
    app.check_answer("せかいぢゅう")
    assert _ks.answer_correct(app)
    assert "允许的写法" in text_of(app.body)
    # Only the canonical answer is rendered; no duplicate input block.
    assert text_of(app.body).count("せかいじゅう") == 1
    assert "せかいぢゅう" not in text_of(app.body)
    buttons(app)["保存并继续"].on_press(None)
    proof = json.loads(app.store._db.execute("SELECT evidence_json FROM word_spelling_attempt").fetchone()[0])
    assert proof["correct"] and proof["accepted_alternative"]
    assert not proof["units"] and not proof["schedule_adjustments"]
    # The frozen snapshot owns the queue; loading it normalizes the word keyboard.
    assert _ks.question(app) == original[1] and _ks.question(app).answer == tail.answer
    assert app.store.get_session_questions(_ks.session_id(app)) == original
    app.alert.assert_not_called()


def test_revealing_answer_does_not_show_a_spurious_reading_error(setup_app):
    feedback = build_answer_feedback({"correct": False, "assisted": True, "error_category": "reading"})
    assert "已用提示" in text_of(feedback)
    assert "读音不符" not in text_of(feedback)


def test_ungraded_vocabulary_reading_can_explain_spelling_without_failure_signal(setup_app):
    feedback = build_answer_feedback({"outcome": "unresolved", "correct": None, "error_category": "spelling"})
    assert "写法有误 · 读音相同" in text_of(feedback)
    assert feedback._feedback_fragment["state"] == "ungraded"
    assert "×" not in [node.text for node in descendants(feedback)]


@pytest.mark.parametrize("outcome,correct,state,title,description", [
    ("unresolved", None, "ungraded", "…  语序有误 · 本次未评分", "语序有误 · 本次未评分"),
    ("incorrect", False, "incorrect", "×  回答错误 · 已展开中文提示", "回答错误，已展开中文提示"),
])
def test_misplaced_end_block_preserves_the_actual_verdict(
        setup_app, monkeypatch, outcome, correct, state, title, description):
    from unittest.mock import Mock
    from kanamemory import ui_components as u
    from kanamemory.native_answer_ui import verdict_node
    from kanamemory.word_blocks import structure_diagnostic, SENTENCE_END_ERROR
    from support.fake_ui import View

    question = dict(kind="vocab_usage", input_mode="reorder", answer="学校で勉強します。",
                    choices=["学校", "で", "勉強します。"],
                    practice=dict(schema_version=1, reviewed=True, task_family="translation_wordbank"))
    result = dict(outcome=outcome, correct=correct, scheduled=False, answered_text="学校勉強します。で",
                  presentation={"translation_opened": True})
    original = deepcopy(result)
    error = structure_diagnostic(question, result["answered_text"])
    assert error == SENTENCE_END_ERROR
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    signal = build_answer_feedback(result, structure_error=error, distinguish_reveal=True)
    assert result == original
    assert signal._feedback_fragment["state"] == state
    if state == "ungraded":
        assert signal._feedback_fragment["structure_error"] == error
        assert "语序有误 · 本次未评分" in text_of(signal) and "×" not in text_of(signal)
    node = verdict_node("signal", signal._native_answer["verdict"])
    assert node["style"] == "result_" + state
    assert node["text"] == title and node["description"] == description
    signal.children[0]._impl.native.setContentDescription.assert_called_once_with(description)


@pytest.mark.parametrize(("result", "expected", "state"), [
    ({"correct": True}, "已展开中文提示", "correct"),
    ({"correct": False, "error_category": "reading"}, "读音不符 · 已展开中文提示", "incorrect"),
    ({"correct": True, "assisted": True}, "已用提示", "assisted"),
    ({"outcome": "revealed"}, "已显示答案", "assisted"),
    ({"outcome": "unresolved"}, "未评分", "ungraded"),
])
def test_translation_feedback_preserves_grade_and_stronger_help(setup_app, result, expected, state):
    original = dict(result, presentation={"translation_opened": True})
    feedback = build_answer_feedback(original, distinguish_reveal=True)
    assert feedback._feedback_fragment["state"] == state
    assert expected in text_of(feedback)
    if state in {"assisted", "ungraded"}:
        assert "已展开中文提示" not in text_of(feedback)
    legacy = build_answer_feedback(dict(result, presentation={"translation_opened": 1}), distinguish_reveal=True)
    assert "已展开中文提示" not in text_of(legacy)


@pytest.mark.parametrize(("result", "expected"), [
    ({"correct": True, "presentation": {"translation_opened": True}}, "回答正确，已展开中文提示"),
    ({"correct": False, "assisted": True}, "已用提示"),
    ({"outcome": "revealed"}, "已显示答案"),
    ({"correct": True}, "回答正确"),
    ({"outcome": "unresolved"}, "本题未评分"),
    ({"outcome": "unresolved", "error_category": "spelling"}, "本题未评分，写法有误 · 读音相同"),
    ({"outcome": "correct", "scheduled": False, "accepted_homophone": True}, "回答正确，同音答案可接受"),
    ({"outcome": "incorrect", "error_category": "mixed"}, "回答错误，写法与读音有误"),
    ({"diagnostic_outcome": "incorrect", "outcome": "unresolved", "error_category": "reading"},
     "回答错误，读音不符"),
])
def test_native_course_signal_announces_only_the_observed_help(setup_app, monkeypatch, result, expected):
    from unittest.mock import Mock
    from kanamemory import ui_components as u

    icon = Mock()
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(u, "label", Mock(side_effect=[icon, Mock()]))
    monkeypatch.setattr(u, "row", Mock(return_value=Mock(_native_answer={})))
    signal = build_answer_feedback(result, distinguish_reveal=True)
    assert signal._native_answer["verdict"][-1] == expected
    icon._impl.native.setContentDescription.assert_called_once_with(expected)
    icon._impl.native.setAccessibilityLiveRegion.assert_called_once_with(1)
