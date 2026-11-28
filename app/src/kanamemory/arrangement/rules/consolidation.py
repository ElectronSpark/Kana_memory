"""Consolidation practice of what was taught today: pass gate, readiness and deck order (design 12 N5).

Pure. A course state whose lesson got its explanation less than TAUGHT_WINDOW
ago in the probe-first flow ("taught today": a failed probe, 还不会, or taught
directly; never a passed probe) is practised outside FSRS until it passes
same-day consolidation: at least MIN_CONSOLIDATION_CORRECT unassisted correct
consolidation answers, at least DAY_ZERO_PASS_CORRECT total Day-0 unassisted
correct answers (formal + consolidation), across at least
min(PASS_DISTINCT_KINDS, available_kinds) distinct question kinds (capped at
MAX_CONSOLIDATION_ATTEMPTS total consolidation attempts).

Consolidation runs whenever the answer is practice only (rules/credit: not due
now, last formal rating less than 24 hours old), including during FSRS's
10-minute learning step (while the step is more than STEP_GUARD away so the
60-second exposure guard does not push an imminent formal check out). Mid-round
(while other work exists), the k-th attempt waits REPEAT_GAPS[min(k, last)]
since the last exposure, and a deck is offered once DECK_READY_COUNT states are
ready or one has been ready for READY_WAIT. When nothing else can be served in
the round (nothing_else=True), every eligible unpassed state is ready right away
so the round keeps practising newly learned items instead of ending early. A
deck holds at most DECK_SIZE items, lessons interleaved. After the learner
leaves a deck (先到这里) no new one is offered for LEAVE_PAUSE.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta

from ..model import ConsolidationFacts
from .credit import FORMAL_SPACING

# Product parameters (design 12 sections 11 and 21).
MIN_CONSOLIDATION_CORRECT = 4        # unassisted correct consolidation answers needed to pass Day 0
DAY_ZERO_PASS_CORRECT = 5            # total unassisted correct Day-0 answers (formal + consolidation) needed
PASS_DISTINCT_KINDS = 3              # distinct question kinds answered right unassisted (capped by available_kinds)
MAX_CONSOLIDATION_ATTEMPTS = 12      # safety cap on same-day consolidation attempts per state
PRACTICE_REPEATS = MIN_CONSOLIDATION_CORRECT
REPEAT_GAPS = (timedelta(minutes=2), timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=30))
STEP_GUARD = timedelta(seconds=60)   # leave imminent in-step formal checks untouched by the 60 s exposure guard
TAUGHT_WINDOW = timedelta(hours=24)
DECK_SIZE = 8
DECK_READY_COUNT = 3
READY_WAIT = timedelta(minutes=3)
LEAVE_PAUSE = timedelta(minutes=10)


def taught_today(taught_at: datetime | None, now: datetime) -> bool:
    """Whether a teaching mark at ``taught_at`` (probe-first flow) lies less than TAUGHT_WINDOW before ``now``."""
    return taught_at is not None and timedelta(0) <= now - taught_at < TAUGHT_WINDOW


def required_kinds(available_kinds: int) -> int:
    """Distinct question kinds required to pass Day-0 consolidation, capped by what the ability can ask."""
    return 0 if available_kinds <= 0 else min(PASS_DISTINCT_KINDS, available_kinds)


def passed(facts: ConsolidationFacts) -> bool:
    """Whether ``facts`` has passed same-day consolidation (or cannot/should not be consolidated further)."""
    if facts.available_kinds <= 0 or facts.repeats >= MAX_CONSOLIDATION_ATTEMPTS:
        return True
    if facts.correct_count < MIN_CONSOLIDATION_CORRECT:
        return False
    if facts.formal_correct + facts.correct_count < DAY_ZERO_PASS_CORRECT:
        return False
    return len(facts.correct_kinds) >= required_kinds(facts.available_kinds)


def eligible(facts: ConsolidationFacts, now: datetime) -> bool:
    """Whether ``facts`` is eligible for same-day consolidation at ``now`` (before repeat-gap spacing)."""
    if not taught_today(facts.taught_at, now) or facts.last_rated is None or facts.last_rated < facts.taught_at:
        return False
    if facts.due is not None and facts.due <= now:
        return False
    if facts.in_step and facts.due is not None and facts.due - now <= STEP_GUARD:
        return False
    if now - facts.last_rated >= FORMAL_SPACING:
        return False
    return not passed(facts)


def _last_exposure(facts: ConsolidationFacts) -> datetime:
    return max(value for value in (facts.last_exposure, facts.last_rated) if value is not None)


def ready_at(facts: ConsolidationFacts, now: datetime, *, nothing_else: bool = False) -> datetime | None:
    """When the state's next consolidation repeat is ready, or None when it gets none now.

    Mid-round (``nothing_else=False``), waits REPEAT_GAPS[min(repeats, last)]
    after the latest formal or practice exposure. When nothing else can be
    served (``nothing_else=True``), any eligible unpassed state is ready at its
    last exposure instant so the round keeps practising newly learned items.
    """
    if not eligible(facts, now):
        return None
    last = _last_exposure(facts)
    if nothing_else:
        return last
    gap = REPEAT_GAPS[min(facts.repeats, len(REPEAT_GAPS) - 1)]
    return last + gap


def is_ready(facts: ConsolidationFacts, now: datetime, *, nothing_else: bool = False) -> bool:
    when = ready_at(facts, now, nothing_else=nothing_else)
    return when is not None and when <= now


def deck_due(ready: Sequence[datetime], now: datetime, *, nothing_else: bool = False) -> bool:
    """Whether a deck is offered now; ``ready``: the ready instants of the states that are ready at ``now``."""
    ready = [value for value in ready if value <= now]
    if not ready:
        return False
    return len(ready) >= DECK_READY_COUNT or min(ready) + READY_WAIT <= now or nothing_else


def paused(left_at: datetime | None, now: datetime) -> bool:
    """Whether the learner left a consolidation deck less than LEAVE_PAUSE ago."""
    return left_at is not None and timedelta(0) <= now - left_at < LEAVE_PAUSE


def deck_order(facts: Iterable[ConsolidationFacts], now: datetime, *, size: int = DECK_SIZE,
               nothing_else: bool = False) -> list[ConsolidationFacts]:
    """The ready states of one deck: longest ready (or longest untouched) first, lessons interleaved, at most ``size``."""
    ready = sorted((item for item in facts if is_ready(item, now, nothing_else=nothing_else)),
                   key=lambda item: (ready_at(item, now, nothing_else=nothing_else), item.correct_count, item.key))
    lessons: dict[str, list[ConsolidationFacts]] = {}
    for item in ready:
        lessons.setdefault(item.content_id, []).append(item)
    order, queues = [], list(lessons.values())
    while queues and len(order) < size:
        for queue in list(queues):
            order.append(queue.pop(0))
            if not queue:
                queues.remove(queue)
            if len(order) >= size:
                break
    return order
