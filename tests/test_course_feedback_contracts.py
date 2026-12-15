"""Feedback and history contracts with synthetic snapshots and no mounted app."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from kanamemory.course_line.feedback_rules import FeedbackCase


def settle(result, *, day0=False, formal=True, eligible=True, kind="vocab_reading"):
    decision = {"settlement_channel": "formal" if formal else "local", "assessment_eligible": eligible}
    return FeedbackCase.settle({"id": "q", "kind": kind}, result, decision, day0=day0)


@pytest.mark.parametrize("day0,assisted,formal", [
    (False, False, True), (False, True, True), (True, False, True), (False, False, False)])
def test_only_a_ratable_success_can_query_pending_probes(day0, assisted, formal):
    original = {"correct": True, "outcome": "correct", "assisted": assisted}
    frozen = deepcopy(original)
    case = settle(original, day0=day0, formal=formal, eligible=formal)
    seen = []
    expected = formal and not day0 and not assisted
    assert case.reduced(lambda key: seen.append(key) or True) is expected
    assert seen == (["q"] if expected else [])
    assert original == frozen and not case.originally_unresolved
    if not formal:
        assert case.result["outcome"] == "unresolved" and case.result["correct"] is None
        assert not case.allow_structure and not case.allow_correction and not case.allow_recheck


@pytest.mark.parametrize("mark", ["assisted", "revealed", "diagnostic_needs_teaching"])
def test_aided_attempts_cannot_generate_a_new_independent_error(mark):
    from kanamemory.course_line.feedback_practice import Practice, correction_for

    case = settle({"correct": False, "outcome": "incorrect", mark: True})
    assert not case.allow_structure and not case.allow_correction
    local = correction_for(case, entered="", shown_entered="", pitch=False, note=None, structure_error=None,
                           explanation="", alternative=None, segment=lambda *args: pytest.fail("looked up a segment"))
    assert local == Practice()


def test_an_originally_unresolved_reading_cannot_trigger_a_context_lookup():
    from kanamemory.course_line.feedback_practice import Practice, with_rechecks

    case = settle({"correct": False, "reading_correct": False, "outcome": "unresolved"})
    case.question["target_id"] = "word"
    assert case.allow_structure and case.allow_correction
    original = Practice(hint="保留提示")
    assert with_rechecks(case, original, known_wrong=None,
                         lookup_item=lambda key: pytest.fail("read another lesson")) == original


def test_history_cutoff_and_next_day_first_attempt_are_independent_of_current_content():
    from kanamemory.browse_bank import answer_progress, recall_cards, service

    assert service._formal_answer_progress is answer_progress.formal_answer_progress
    assert service._listening_recall_card is recall_cards.listening_recall_card
    now = datetime(2026, 2, 5, 12, tzinfo=timezone.utc)
    rows = [{"unit_id": "reading", "occurred_at_utc": (now + timedelta(hours=hours)).isoformat(),
             "outcome": outcome, "assisted": False}
            for hours, outcome in [(-24, "correct"), (-1, "incorrect"), (0, "correct"), (1, "correct")]]
    frozen = deepcopy(rows)
    stats = answer_progress.formal_answer_progress(rows, datetime.date, now)["reading"]
    assert stats["total"] == 3 and stats["correct"] == 2 and stats["next_result"] == "incorrect"
    assert rows == frozen
