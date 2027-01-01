"""Ordering examples use no store. Frozen order and eligibility stay with dispatch."""
from copy import deepcopy

import pytest

from kanamemory.learning.course_order import CourseOrder, resume_priority


def test_resume_only_protects_an_answer_or_user_input():
    assert resume_priority(answered=True, ready=False, draft=None) == (0, 0)
    for draft in ({}, {"answer": " "}, {"audio_ok": True, "presented": True}):
        assert resume_priority(answered=False, ready=True, draft=draft) is None
    assert resume_priority(answered=False, ready=True, draft={"answer": "k"}) == (1, 0)
    assert resume_priority(answered=False, ready=False, draft={"answer": "k"}) is None


@pytest.mark.parametrize("fair", [True, False])
def test_guide_and_read_only_have_different_resume_evidence(fair):
    order = CourseOrder(fair, False, None)
    checkpoint = {"guide_answer": "a", "guide_correct": False}
    assert order.teaching_priority("guide", checkpoint) == (1, 0)
    assert order.teaching_priority("guide", {}) == ((4, -1) if fair else (5, 0))
    assert order.teaching_priority("intro", checkpoint, read_only=True) == ((4, 0) if fair else (5, 0))
    assert order.teaching_priority("bridge", {}) is None


def test_scope_precedes_recency_without_rewriting_the_priority():
    order = CourseOrder(True, False, {"in"})
    def key(content, recent):
        return order.service_priority((3, 9), content_id=content, recent=recent, unassessed=None)

    assert key("in", True) < key("in", False) < key("out", True)
    for priority in [(0, 0), (1, 0), (2, 1)]:
        assert order.service_priority(priority, content_id="out", recent=True, unassessed=None) == (0, priority)


@pytest.mark.parametrize("opened,scope,prefer,expected", [
    (True, {"b"}, True, "introduction"), (False, {"b"}, False, "additional"),
    (False, {"a"}, True, "introduction"), (False, None, True, "additional"),
    (False, {"a", "b"}, False, "introduction")])
def test_open_introduction_beats_focus_then_pool_preference(opened, scope, prefer, expected):
    heads = {pool: {"content": {"id": key}, "question": {"id": key, "ability": "reading", "kind": "read"}}
             for pool, key in [("introduction", "a"), ("additional", "b")]}
    heads["introduction"]["new_dispatch_continue"] = opened
    before = deepcopy(heads)
    selected = CourseOrder(True, prefer, scope).choose_head(heads)
    assert selected["selected_course_pool"] == expected
    assert selected["question"]["id"] == heads[expected]["question"]["id"]
    assert set(selected["service_pool_candidates"]) == set(heads)
    assert heads == before
