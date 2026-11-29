"""Cross-class verb conjugation next-day contrast review deck rules (Plan A1, 2026-11-29).

Pure rules: no Toga, database, clock or content loading. Identifies core verb
conjugation grammar lessons across the three Japanese verb classes (godan,
ichidan/irregular, and cross-class forms), determines when a learner is ready
for next-day cross-class contrast review (at least two verb conjugation lessons
spanning multiple verb classes first formally rated on a prior study day), and
interleaves deck items across verb classes and distinct lessons so consecutive
cards contrast conjugation paradigms instead of repeating one class in a row.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from typing import TypeVar

T = TypeVar("T")

GODAN_LESSONS = frozenset({
    "grammar:verb:nai_godan",
    "grammar:te_form:godan_uru_tsu",
    "grammar:te_form:godan_mu",
    "grammar:te_form:godan_bu_nu",
    "grammar:te_form:godan_ku_gu_su",
    "grammar:te_form:iku_exception",
})

ICHIDAN_IRREGULAR_LESSONS = frozenset({
    "grammar:verb:nai_ichidan_irregular",
    "grammar:te_form:ichidan_irregular",
})

CROSS_CLASS_LESSONS = frozenset({
    "grammar:verb:groups",
    "grammar:verb:masu",
    "grammar:verb:masen",
    "grammar:polite_past",
    "grammar:verb:ta",
    "grammar:verb:nakatta",
    "grammar:ability:potential",
    "grammar:volitional:form",
    "grammar:passive:form",
    "grammar:causative:form",
    "grammar:causative_passive:forced",
    "grammar:command:imperative",
})

VERB_CONJUGATION_LESSONS = GODAN_LESSONS | ICHIDAN_IRREGULAR_LESSONS | CROSS_CLASS_LESSONS
_BUCKET_ORDER = ("godan", "ichidan_irregular", "cross_class")


def verb_class_bucket(lesson_id: str) -> str | None:
    """Return the verb-class bucket for a verb conjugation grammar lesson, or None."""
    if lesson_id in GODAN_LESSONS:
        return "godan"
    if lesson_id in ICHIDAN_IRREGULAR_LESSONS:
        return "ichidan_irregular"
    if lesson_id in CROSS_CLASS_LESSONS:
        return "cross_class"
    return None


def verb_contrast_lessons(
    firsts: Iterable[tuple[str, datetime | None]],
    now: datetime,
    *,
    study_day: Callable[[datetime], object],
) -> frozenset[str]:
    """Verb conjugation lessons ready for next-day cross-class contrast review.

    Only considers lessons first formally rated on a strictly earlier study day
    than ``now`` (隔天复习). Activates once the learner has at least 2 distinct
    prior-day verb conjugation lessons spanning multiple verb classes (either
    both godan and ichidan/irregular lessons, or at least one cross-class
    conjugation lesson paired with another conjugation lesson). Returns an empty
    frozenset before that threshold so early learners see no clutter.
    """
    today = study_day(now)
    earliest: dict[str, datetime] = {}
    for lesson, first in firsts:
        if lesson not in VERB_CONJUGATION_LESSONS or first is None or first > now:
            continue
        prev = earliest.get(lesson)
        if prev is None or first < prev:
            earliest[lesson] = first
    prior = frozenset(lesson for lesson, first in earliest.items() if study_day(first) < today)
    if len(prior) < 2:
        return frozenset()
    buckets = {verb_class_bucket(lesson) for lesson in prior}
    has_cross_class = "cross_class" in buckets or {"godan", "ichidan_irregular"} <= buckets
    return prior if has_cross_class else frozenset()


def interleave_verb_classes(items: Sequence[T], lesson_of: Callable[[T], str]) -> list[T]:
    """Round-robin interleave items across verb-class buckets and distinct lessons.

    Preserves relative order within each lesson and never drops or duplicates items.
    Non-verb items (if any are passed) are appended in their original order.
    """
    by_bucket: dict[str, dict[str, deque[T]]] = {b: {} for b in _BUCKET_ORDER}
    other: list[T] = []
    for item in items:
        cid = lesson_of(item)
        bucket = verb_class_bucket(cid)
        if bucket is None:
            other.append(item)
        else:
            by_bucket[bucket].setdefault(cid, deque()).append(item)

    bucket_queues: dict[str, deque[deque[T]]] = {
        b: deque(lesson_map.values()) for b, lesson_map in by_bucket.items() if lesson_map
    }
    active = deque(b for b in _BUCKET_ORDER if b in bucket_queues)
    ordered: list[T] = []
    while active:
        bucket = active.popleft()
        lessons = bucket_queues[bucket]
        lesson_q = lessons.popleft()
        ordered.append(lesson_q.popleft())
        if lesson_q:
            lessons.append(lesson_q)
        if lessons:
            active.append(bucket)
    ordered.extend(other)
    return ordered
