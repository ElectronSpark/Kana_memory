"""One-shot verdict signals for the Android host, no timers, audio or device."""
from copy import deepcopy
from dataclasses import replace

import pytest

from kanamemory.answer_transition import AnswerTransition
from kanamemory.interaction_policy import RESULT_ROUTE
from kanamemory.native_ui import Page, node


def choices():
    return node("grid", choiceBank=True, columns=1, children=[
        node("button", "a", text="し", enabled=True),
        node("button", "b", text="よん", enabled=True),
    ])


def result(state, identity="v", *, retry=False):
    signal = node("text", identity, style="result_" + state, live="polite", description="verdict")
    session = node("text", "status", live="polite", description="session")
    audio = node("button", "listen", repeatable=True, enabled=True)
    return Page(body=[node("row", children=[signal, session, audio])], dock=[choices()] if retry else [],
                verdict=state, verdict_id=identity, review_allowed=True, reference="よん")


def assert_readable(page, *, live):
    signal, other, _ = page.body[0]["children"]
    assert signal["description"] == "verdict"
    assert signal.get("live") == ("polite" if live else None)
    assert other["live"] == "polite"


@pytest.mark.parametrize("route", ["question", "word_question", "learning_question", "retention_question",
                                   "diagnostic_question", "verb_question", "learning_batch_quiz", "practice_deck"])
@pytest.mark.parametrize("state", ["correct", "incorrect", "assisted", "ungraded"])
def test_only_one_signal_and_no_live_region_replay(route, state):
    transition = AnswerTransition()
    target = RESULT_ROUTE[route]
    token = "q" if route == target else "r"
    first = Page(body=[], dock=[choices()])
    assert transition.project(route, "q", first) is None
    transition.press(route, "q", "a")
    template = result(state)
    untouched = deepcopy(template)
    frame = replace(template)
    graded = state in {"correct", "incorrect"}
    assert transition.project(target, token, frame) == (state if graded else None)
    assert_readable(frame, live=True)
    assert bool(frame.dock) == graded
    review = transition.snapshot()
    for refreshed in (replace(template), result(state, "rebuilt")):
        assert transition.project(target, token, refreshed) is None
        assert_readable(refreshed, live=False)
        assert refreshed.dock == frame.dock
    transition.restore("new", review)
    restored = replace(template)
    assert transition.project(target, "new", restored, restored=True) is None
    assert_readable(restored, live=False)
    assert restored.dock == frame.dock
    assert template == untouched


@pytest.mark.parametrize("action", ["listen", "details", "@feedback"])
def test_redrawn_guide_can_retry_but_never_grades_toolbar(action):
    transition = AnswerTransition()
    def render(identity):
        return transition.project("learning_guide", "g", result("incorrect", identity, retry=True))

    assert render("one") is None
    transition.press("learning_guide", "g", action)
    assert render("rebuilt") is None
    transition.press("learning_guide", "g", "b")
    assert render("retry") == "incorrect"
    assert render("retry") is None


@pytest.mark.parametrize("next_state", ["ungraded", "assisted", "correct"])
def test_review_does_not_outlive_a_replaced_grade(next_state):
    transition = AnswerTransition()
    transition.project("learning_batch_quiz", "q", Page(body=[], dock=[choices()]))
    transition.press("learning_batch_quiz", "q", "a")
    assert transition.project("learning_batch_quiz", "q", result("incorrect")) == "incorrect"
    assert transition.snapshot()
    frame = result(next_state, "updated")
    assert transition.project("learning_batch_quiz", "q", frame) is None
    assert not frame.dock and transition.snapshot() is None


@pytest.mark.parametrize("control", ["audio", "erase", "key"])
def test_edit_and_audio_are_not_grades_and_do_not_replace_a_pending_submission(control):
    transition = AnswerTransition()
    page = Page(body=[node("button", "audio", repeatable=True)],
                dock=[node("row", children=[node("button", "erase", repeatable=True),
                                           node("button", "key", repeatable=True)])])
    transition.project("word_question", "q", page)
    transition.press("word_question", "q", control)
    assert transition.project("feedback", "r", result("correct")) is None
    transition.project("word_question", "new", page)
    transition.press("word_question", "new", "submit")
    transition.press("word_question", "new", control)
    assert transition.project("feedback", "r2", result("correct")) == "correct"


def test_rapid_navigation_drops_delayed_verdict():
    transition = AnswerTransition()
    transition.project("diagnostic_question", "a", Page(body=[]))
    transition.press("diagnostic_question", "a", "submit")
    transition.project("diagnostic_question", "b", Page(body=[]))
    assert transition.project("diagnostic_feedback", "c", result("incorrect")) is None
