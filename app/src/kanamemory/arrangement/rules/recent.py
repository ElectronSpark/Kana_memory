"""Recently learned course states: the one predicate, their order and their short intervals.

Pure. A course scheduling state (a lesson's ability) is recent while its
FIRST formal rating lies inside the learner's course review window. The
separate “最近 14 天” practice filter always uses the default window.
Every reader asks this module: the order of due course reviews,
the "is it due" of a short interval, what is served before the share
rule, and the consolidation practice of rules/consolidation.
Kana states are never recent. The clock does not use recency: it charges
new content for the day a state is learned (learning_day).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .credit import FORMAL_SPACING

# Product parameters: starting values, not memory-model constants.
RECENT_DAYS = 14
RECENT = timedelta(days=RECENT_DAYS)       # 14 x 24 hours of elapsed time, not calendar days
EARLY_INTERVAL = timedelta(days=3)         # after RECENT_REVIEW_STEPS, a short interval is still served after one day
SERVE_AFTER = FORMAL_SPACING               # one day: the scheduler library's own 24 hours of an early rating
# Multi-day recent review caps within the 14-day window (age since first formal rating < cutoff -> max gap from last
# formal rating): Day 0 -> Day 1 (+1d), Day 1 -> Day 3 (+2d), Day 3 -> Day 6 (+3d), Day 6 -> Day 10 (+4d).
# Stored due_at_utc and FSRS parameters never change; each answer is an early formal rating at its real time.
RECENT_REVIEW_STEPS = (
    (timedelta(days=1), timedelta(days=1)),
    (timedelta(days=3), timedelta(days=2)),
    (timedelta(days=6), timedelta(days=3)),
    (timedelta(days=10), timedelta(days=4)),
)

REVIEW_TIER = 3   # ordinary due reviews; tiers 0-2 (feedback, a started answer, short steps) are never reordered
LEARNING_DAY = timedelta(hours=24)  # the day a state is learned: its formal answers then are new content


@dataclass(frozen=True)
class RecentPolicy:
    """Durations derived once per pass from the validated, cumulative day numbers."""

    window: timedelta = RECENT
    steps: tuple[tuple[timedelta, timedelta], ...] = RECENT_REVIEW_STEPS
    tail: timedelta = EARLY_INTERVAL

    @classmethod
    def from_days(cls, config):
        cutoffs = (timedelta(0), *(timedelta(days=n) for n in config.days))
        steps = tuple((end, end - start) for start, end in zip(cutoffs, cutoffs[1:]))
        return cls(timedelta(days=config.window), steps, timedelta(days=config.tail))


DEFAULT_POLICY = RecentPolicy()


# Hours of ordering priority, never changes to the stored memory model.
FOCUS_HOURS = {"weak": 96, "hard": 48, "recovering": 12, "support": 72, "persistent": 144}
BACKLOG_SECONDS = 7 * 86400


def review_order(due, now, *, recent, focus, bonus):
    """Age ordinary overdue work into the same group as recent reviews.

    Beyond a week, each further week counts as one day for ordering.
    Keep chronological ties deterministic without letting a long absence
    outweigh every subsequent difficulty. The caller retains the real due.
    """
    boundary = now - BACKLOG_SECONDS
    backlog = due <= boundary
    ranked = boundary - (boundary - due) / 7 if backlog else due
    return recent or backlog or bool(focus), ranked - bonus - FOCUS_HOURS.get(focus, 0) * 3600


def word_pace(samples):
    """Newest first (time, outcome, choice-only reading). Never pool a word's abilities.

    Unknown evidence ends the observation window. A quick run of correct taps
    is insufficient to graduate from the early checks. Choice readings keep a
    further opportunity for recall before leaving the early schedule.
    """
    if not samples:
        return None
    # A reveal is neither a failed recall nor credit towards mastery.
    if (len(samples) >= 2 and samples[0][1] == samples[1][1] == "reveal"
            and timedelta(0) <= samples[0][0] - samples[1][0] <= timedelta(days=21)):
        return "support"
    clean = []
    for at, outcome, choice in samples:
        if outcome not in ("good", "easy"):
            break
        clean.append((at, outcome, choice))
    if len(clean) >= 2 and clean[0][0] - clean[-1][0] >= timedelta(hours=18):
        # Keep a third check after difficulty or when a reading was
        # recognized only from a list of candidates.
        spaced_pair = (len(clean) == len(samples) and not any(r[2] for r in clean)
                       and clean[0][0] - clean[-1][0] >= timedelta(days=1))
        easy_pair = not all(r[2] for r in clean) and all(r[1] == "easy" for r in clean)
        if len(clean) >= 3 or spaced_pair or easy_pair:
            return "secure"
    if len(clean) < 2:
        difficulties = [r[1] for r in samples[:4] if r[1] in ("miss", "hard")
                        and timedelta(0) <= samples[0][0] - r[0] <= timedelta(days=21)]
        if len(difficulties) >= 2:
            if clean:
                return "recovering"
            # A string of immediate retries is not evidence of a durable
            # difficulty. Require independent misses across separate days.
            misses = [at for at, outcome, _ in samples[:6] if outcome == "miss"
                      and timedelta(0) <= samples[0][0] - at <= timedelta(days=21)]
            if len(misses) >= 3 and misses[0] - misses[-1] >= timedelta(days=1):
                return "persistent"
            return "weak" if "miss" in difficulties else "hard"
    if clean and clean[0][1] == "easy" and not clean[0][2] and len(clean) == len(samples):
        return "easy"
    return None


def word_due(due, last, first, now, pace, *, policy=DEFAULT_POLICY):
    """Adjust only the extra opportunities, never postpone an actual due or a short step."""
    ordinary = serviceable_due(due, last, first, now, policy=policy)
    if not pace or due is None or last is None or now < last:
        return ordinary
    if pace == "secure":
        return due
    if pace == "easy":
        # The three-day floor can push an otherwise valid cap past expiry.
        offer = max(ordinary, last + timedelta(days=3))
        return offer if offer < due and is_recent(first, offer, policy=policy) else due
    # Two recent difficulties earn one extra check. Two clean answers end
    # that preference. Never pull an early review inside the formal spacing.
    gap = {"persistent": 1, "weak": 1, "hard": 3, "recovering": 2, "support": 2}[pace]
    return min(ordinary, last + timedelta(days=gap))


def is_recent(first_rated: datetime | None, at: datetime, *, policy=DEFAULT_POLICY) -> bool:
    """Whether a state first formally rated at ``first_rated`` is recent at ``at`` (None: never rated)."""
    return bool(policy.window) and first_rated is not None and at - first_rated < policy.window


def learning_day(first_rated: datetime | None, at: datetime) -> bool:
    """Whether ``at`` lies within LEARNING_DAY of a state's first formal rating (the clock's)."""
    return first_rated is not None and timedelta(0) <= at - first_rated < LEARNING_DAY


def recent_max_gap(first_rated: datetime | None, last_rated: datetime | None, *,
                   policy=DEFAULT_POLICY) -> timedelta | None:
    """Maximum spacing from ``last_rated`` for a recent course state's next formal review, or None once past the steps."""
    if not policy.window or first_rated is None or last_rated is None:
        return None
    age = last_rated - first_rated
    if age < timedelta(0):
        return None
    for cutoff, gap in policy.steps:
        if age < cutoff:
            return gap
    return None


def serviceable_due(due: datetime | None, last_rated: datetime | None, first_rated: datetime | None,
                    now: datetime, *, policy=DEFAULT_POLICY) -> datetime | None:
    """When the course queue may serve a state as an ordinary due review.

    During the configured window, use the gap of the current stage (default
    days 1, 3, 6, 10). Beyond those stages, intervals up to the tail threshold
    qualify after SERVE_AFTER. Short learning steps and shorter FSRS intervals keep their
    own ``due``. The stored due is never changed: this is the queue's reading
    of it, and the answer is a formal rating at its real time (the scheduler
    discounts the earliness).
    """
    if due is None or last_rated is None or not is_recent(first_rated, now, policy=policy):
        return due
    cap = recent_max_gap(first_rated, last_rated, policy=policy)
    if cap is None:
        if not policy.tail or due - last_rated > policy.tail:
            return due
        cap = SERVE_AFTER
    # A projected early review at or after expiry will never be serviceable.
    if last_rated - first_rated + cap >= policy.window:
        return due
    return min(due, last_rated + cap)


def served_early(due: datetime | None, serviceable: datetime | None, now: datetime) -> bool:
    """Whether a state is due at ``now`` only by the recent-review rule (its stored due still lies ahead)."""
    return (due is not None and serviceable is not None and serviceable <= now < due)


def recency_component(recent: bool) -> int:
    """0 for a recent state, 1 for the others: the component after the tier in the course order."""
    return 0 if recent else 1


def ordered_priority(priority: tuple, recent: bool) -> tuple:
    """The course lane's collection key with the recency component after the tier.

    Only ordinary due reviews (tier 3) get it, so the recent group comes
    first and each group keeps its due order; the other tiers are unchanged.
    A focus scope's component (rules/focus.scoped_priority) is inserted
    after the tier afterwards, so it stays in front of this one.
    """
    if not priority or priority[0] != REVIEW_TIER:
        return tuple(priority)
    return (priority[0], recency_component(recent), *priority[1:])
