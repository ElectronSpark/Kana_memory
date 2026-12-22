"""Explanations come from the serving action, never from a fresh dispatch."""
from copy import deepcopy

from kanamemory.course_line.answer_display import practice_reason
from kanamemory.course_line.display import queue_note, wait_model


def test_explanation_is_transient_and_stale_replacements_get_no_reason():
    head = dict(type="question", question=dict(id="q"), dispatch_priority=(3, 1))
    prior = deepcopy(head)
    for key, text in [("depth_review", "深度"), ("breadth_review", "广度")]:
        note = queue_note(head, ("q", key), refill=False)
        assert text in practice_reason(dict(head, queue_note=note))
        assert not queue_note(head, ("old", key), refill=False)
        assert not queue_note(dict(head, draft={"answer": "あ"}), ("q", key), refill=False)
        assert not queue_note(dict(head, result={"status": "correct"}), ("q", key), refill=False)
    assert "接续" in queue_note(head, None, refill=True)
    assert head == prior
    assert "短间隔" in practice_reason(dict(head, dispatch_priority=(2, 1)))


def test_actual_new_lesson_check_and_exposure_are_distinct():
    head = dict(type="instruction", question=dict(id="new"), content=dict(stage="intro"),
                dispatch_priority=(2.5, 0))
    assert "先学" in queue_note(head, ("new", "opening"), refill=False)
    assert "穿插" in queue_note(head, ("new", "lesson"), refill=False)
    check = dict(head, type="question", content=dict(stage="bridge"))
    note = queue_note(check, ("new", "check"), refill=False)
    assert "独立回想" in practice_reason(dict(check, queue_note=note))
    assert "刚看过" in wait_model("稍后", exposure=True).note
    assert "刚学完" in wait_model("稍后", exposure=True, initial_recall=True).note
    assert "刚看过" not in wait_model("稍后").note
