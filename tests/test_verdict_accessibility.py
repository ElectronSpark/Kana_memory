"""Presentation-only verdicts in silent mode and with Android accessibility."""
from copy import deepcopy
from unittest.mock import Mock

import pytest

from kanamemory import ui_components as ui
from kanamemory.answer_feedback import build_answer_feedback, drill_feedback
from kanamemory.kana_practice.display import KanaFeedbackModel
from kanamemory.kana_practice.ui.feedback_pages import feedback_page
from kanamemory.native_answer_ui import verdict_node
from kanamemory.word_blocks import SENTENCE_END_ERROR
from support.app_fixtures import setup_app
from support.fake_ui import View, text_of


@pytest.fixture
def android_signal(setup_app, monkeypatch):
    monkeypatch.setattr(ui, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)


@pytest.mark.parametrize(("data", "state", "symbol", "visible", "spoken"), [
    ({"correct": True}, "correct", "✓", "回答正确", "回答正确"),
    ({"outcome": "incorrect", "correct": True}, "incorrect", "×", "回答错误", "回答错误"),
    ({"diagnostic_outcome": "incorrect", "outcome": "unresolved", "correct": None},
     "incorrect", "×", "回答错误", "回答错误"),
    ({"correct": False, "assisted": True}, "assisted", "↪", "已用提示", "已用提示"),
    ({"correct": False, "revealed": True}, "assisted", "↪", "已显示答案", "已显示答案"),
    ({"outcome": "unresolved", "diagnostic_outcome": "revealed", "assisted": True},
     "assisted", "↪", "已显示答案", "已显示答案"),
    ({"outcome": "skipped", "diagnostic_outcome": "incorrect", "correct": False},
     "ungraded", "…", "已跳过 · 未评分", "已跳过 · 未评分"),
    ({"outcome": "unresolved", "observed_judgement": {"correct": True}},
     "ungraded", "…", "未评分", "本题未评分"),
    ({"outcome": "unresolved", "error_category": "reading", "correct": False},
     "ungraded", "…", "未评分 · 读音不符", "本题未评分，读音不符"),
    ({"outcome": "unresolved", "unresolved_reason": "accepted_unscored"},
     "ungraded", "…", "答法可接受 · 本次未评分", "答法可接受 · 本次未评分"),
])
def test_visible_and_spoken_result_agree_without_colour(android_signal, data, state, symbol, visible, spoken):
    frozen = deepcopy(data)
    widget = build_answer_feedback(data, reference="hidden-key")
    native = verdict_node("v", widget._native_answer["verdict"])
    assert native["text"] == f"{symbol}  {visible}"
    assert native["description"] == spoken
    assert native["live"] == "polite"
    assert native["style"] == "result_" + state
    assert widget._feedback_fragment == {"kind": "answer_feedback", "state": state}
    assert "hidden-key" not in str(native)
    if state == "ungraded":
        assert "未评分" in text_of(widget)
    assert data == frozen


def test_skip_cannot_acquire_ordering_error_metadata(android_signal):
    widget = build_answer_feedback({"outcome": "skipped"}, structure_error=SENTENCE_END_ERROR)
    assert "structure_error" not in widget._feedback_fragment
    assert "已跳过 · 未评分" in text_of(widget)


@pytest.mark.parametrize(("value", "description"), [
    ("correct", "回答正确"), ("wrong", "回答错误"), ("stem", "回答错误"),
    ("unknown", "已显示答案"), ("skip", "已跳过 · 未评分"), ("pending", "本题未评分"),
])
def test_drills_use_the_same_spoken_results(android_signal, value, description):
    verdict = drill_feedback(value)._native_answer["verdict"]
    assert verdict_node("v", verdict)["description"] == description


@pytest.mark.parametrize("word", [True, False])
@pytest.mark.parametrize(("typed", "caption"), [("", "已显示答案"), ("し", "已用提示")])
def test_kana_and_spelling_show_reveal_only_in_place_of_an_answer(android_signal, word, typed, caption):
    info = {"correct": False, "assisted": True, "error_category": "reading"}
    model = KanaFeedbackModel(
        title="作答结果", word_practice=word, feedback_info=info, expected_answer="ち",
        answered_text=typed, correct=False, assisted=True, comparison_text_role="study",
        comparison_size=24, audio_text="", audio_caption="",
    )
    speak, rate = Mock(), Mock()
    for _ in range(2):
        heading, _ = feedback_page(model, comparison=View(), on_speak=speak, on_rate=rate)
        state, symbol, visible, description = heading._native_answer["verdict"]
        assert (state, symbol, visible, description) == ("assisted", "↪", caption, caption)
    assert info == {"correct": False, "assisted": True, "error_category": "reading"}
    speak.assert_not_called()
    rate.assert_not_called()
