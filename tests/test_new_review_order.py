"""Who goes next when new content and reviews are both waiting: new first on a tie, then by share."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from kanamemory.arrangement.model import (Candidate, ClockEvent, Focus, KanaTilt, Orientation, Tilt, Unit, Usage)
from kanamemory.arrangement.rules import shares
from kanamemory.arrangement.services.dispatch import ShareDispatcher

NEW, COURSE, KANA = Unit.NEW, Unit.COURSE, Unit.KANA
NOW = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
FIELD = {NEW: "new", COURSE: "course", KANA: "kana"}


def used(**counts):
    return Usage(**{"new": 0, "course": 0, "kana": 0, **counts})


def run(tilt, steps, present=(NEW, COURSE, KANA), kana=KanaTilt.NORMAL):
    """The units chosen one after another, every unit always having something to offer."""
    weights = shares.weights_for(Focus(tilt=tilt, kana=kana))
    counts, order = Counter(), []
    for _ in range(steps):
        unit = shares.choose_unit(used(**{FIELD[u]: n for u, n in counts.items()}), weights, present)
        counts[unit] += 1
        order.append(unit)
    return order


@pytest.mark.parametrize("present,first", [
    ((KANA, COURSE, NEW), NEW), ((COURSE, NEW), NEW), ((KANA, NEW), NEW), ((KANA, COURSE), COURSE),
])
def test_a_tie_goes_to_new_then_course_then_kana(present, first):
    weights = shares.weights_for(Focus())
    assert shares.choose_unit(used(), weights, present) is first


def test_even_tilt_alternates_new_and_review_starting_with_new():
    assert run(Tilt.EVEN, 6, (COURSE, NEW))[:2] == [NEW, COURSE]
    order = run(Tilt.EVEN, 20)
    assert order[0] is NEW and order[1] is COURSE
    assert Counter(order) == {NEW: 10, COURSE: 7, KANA: 3}


@pytest.mark.parametrize("tilt,new,review", [(Tilt.NEW, 14, 6), (Tilt.EVEN, 10, 10), (Tilt.REVIEW, 6, 14)])
def test_the_tilt_gives_new_content_its_own_share(tilt, new, review):
    counts = Counter(run(tilt, 20))
    assert (counts[NEW], counts[COURSE] + counts[KANA]) == (new, review)


def test_the_only_tilts_keep_the_other_side_waiting():
    assert set(run(Tilt.ONLY_NEW, 5)) == {NEW}
    assert NEW not in run(Tilt.ONLY_REVIEW, 20)
    assert run(Tilt.ONLY_REVIEW, 1, (NEW,)) == [NEW]


def test_the_unit_behind_its_share_goes_next():
    weights = shares.weights_for(Focus())
    assert shares.prefer_new(used(new=1, course=1), weights, (COURSE,))
    assert not shares.prefer_new(used(new=2, course=1), weights, (COURSE,))
    assert not shares.prefer_course(used(course=3, kana=1), weights)
    assert shares.prefer_course(used(course=2, kana=1), weights)


def dispatcher(done):
    events = [ClockEvent(at=NOW - timedelta(minutes=len(done) - i), day="2026-10-03", unit=unit)
              for i, unit in enumerate(done)]
    preferences = SimpleNamespace(focus=lambda: Focus(), orientation=lambda: Orientation.BREADTH)
    return ShareDispatcher(preferences, SimpleNamespace(task_events=lambda now: events))


@pytest.mark.parametrize("done,expected", [([], NEW), ([NEW], COURSE), ([NEW, COURSE], NEW)])
def test_the_dispatcher_offers_new_and_review_in_that_order(done, expected):
    source = SimpleNamespace(review_candidates=lambda: (Candidate(COURSE, "review"),),
                             new_candidate=lambda: Candidate(NEW, "lesson"))
    decision = dispatcher(done).decide(source, NOW)
    assert decision.candidate.unit is expected
