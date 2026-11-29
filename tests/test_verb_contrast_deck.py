"""Tests for Plan A1 cross-class verb conjugation next-day contrast review deck."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from kanamemory.arrangement import display
from kanamemory.arrangement.model import ExtraEntry, Lane, Part, Practice, StateRef, StateView
from kanamemory.arrangement.rules.review_filter import part_lessons
from kanamemory.arrangement.rules.verb_contrast import (
    GODAN_LESSONS,
    ICHIDAN_IRREGULAR_LESSONS,
    VERB_CONJUGATION_LESSONS,
    interleave_verb_classes,
    verb_class_bucket,
    verb_contrast_lessons,
)
from kanamemory.arrangement.services.extra_parts import ExtraParts
from kanamemory.arrangement.services.extra_session import ExtraSession
from kanamemory.arrangement.services.practice_sitting import PracticeSitting
from kanamemory.arrangement.services.presenters import ArrangementPresenter

UTC = timezone.utc


def _day(dt: datetime) -> str:
    return dt.date().isoformat()


def _course_entry(lesson_id: str, ability: str, *, last_rated: datetime, due: datetime) -> ExtraEntry:
    ref = StateRef(Lane.COURSE, lesson_id, ability)
    view = StateView(ref.key, due=due, last_rated=last_rated, in_step=False)
    return ExtraEntry(ref, view)


class _MemoryStates:
    def __init__(self, entries):
        self._entries = list(entries)

    def read(self, now, *, with_part=True):
        return list(self._entries)

    def reread(self, entry, now):
        return next((e for e in self._entries if e.ref.key == entry.ref.key), None)

    def any_learned(self, now):
        return bool(self._entries)


def test_verb_contrast_activation_requires_next_day_and_multiple_verb_classes():
    now = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)
    today_earlier = now - timedelta(hours=3)
    yesterday = now - timedelta(days=1, hours=2)
    two_days_ago = now - timedelta(days=2)

    # Same day only -> never activates ("隔天复习卡组").
    same_day = [
        ("grammar:te_form:ichidan_irregular", today_earlier),
        ("grammar:te_form:godan_mu", today_earlier),
    ]
    assert verb_contrast_lessons(same_day, now, study_day=_day) == frozenset()

    # Only one prior-day verb lesson -> does not activate.
    single = [("grammar:te_form:ichidan_irregular", yesterday)]
    assert verb_contrast_lessons(single, now, study_day=_day) == frozenset()

    # Two godan-only prior-day lessons without ichidan/irregular or cross-class -> does not activate.
    godan_only = [
        ("grammar:te_form:godan_mu", yesterday),
        ("grammar:te_form:godan_uru_tsu", two_days_ago),
    ]
    assert verb_contrast_lessons(godan_only, now, study_day=_day) == frozenset()

    # Godan + ichidan/irregular on prior days -> activates and returns both prior-day lessons!
    godan_plus_ichidan = [
        ("grammar:te_form:godan_mu", yesterday),
        ("grammar:te_form:ichidan_irregular", two_days_ago),
        ("grammar:verb:ta", today_earlier),  # learned today: excluded from next-day contrast deck
        ("word:taberu", yesterday),          # non-verb word lesson: excluded
    ]
    active = verb_contrast_lessons(godan_plus_ichidan, now, study_day=_day)
    assert active == frozenset({"grammar:te_form:godan_mu", "grammar:te_form:ichidan_irregular"})

    # Cross-class lesson + another conjugation lesson on prior days -> activates!
    cross_plus_godan = [
        ("grammar:verb:masu", two_days_ago),
        ("grammar:verb:nai_godan", yesterday),
    ]
    assert verb_contrast_lessons(cross_plus_godan, now, study_day=_day) == frozenset({
        "grammar:verb:masu",
        "grammar:verb:nai_godan",
    })
    assert part_lessons(cross_plus_godan, Part.VERB_CONTRAST, now, study_day=_day) == frozenset({
        "grammar:verb:masu",
        "grammar:verb:nai_godan",
    })


def test_interleave_verb_classes_alternates_buckets_and_lessons():
    raw = [
        ("grammar:te_form:godan_mu", "understanding"),
        ("grammar:te_form:godan_mu", "application"),
        ("grammar:te_form:godan_uru_tsu", "application"),
        ("grammar:te_form:ichidan_irregular", "understanding"),
        ("grammar:te_form:ichidan_irregular", "application"),
        ("grammar:verb:ta", "application"),
    ]
    ordered = interleave_verb_classes(raw, lambda x: x[0])
    assert len(ordered) == len(raw) and set(ordered) == set(raw)
    buckets = [verb_class_bucket(cid) for cid, _ in ordered]
    # First three cards span all 3 distinct buckets: godan, ichidan_irregular, cross_class!
    assert buckets[:3] == ["godan", "ichidan_irregular", "cross_class"]
    # Second godan pick moves to a different godan lesson (godan_uru_tsu) before repeating godan_mu.
    godan_seq = [cid for cid, _ in ordered if cid in GODAN_LESSONS]
    assert godan_seq[:2] == ["grammar:te_form:godan_mu", "grammar:te_form:godan_uru_tsu"]


def test_extra_parts_hides_verb_contrast_until_eligible_and_presents_when_ready():
    now = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)
    yesterday = now - timedelta(days=1)
    future_due = now + timedelta(days=3)

    # Ineligible (only non-verb word lesson): Part.VERB_CONTRAST is omitted completely.
    word_entries = [_course_entry("word:mizu", "understanding", last_rated=now - timedelta(hours=2), due=future_due)]
    parts_plain = ExtraParts(
        lambda _now: word_entries,
        lambda: [("word:mizu", yesterday)],
        study_day=_day,
        scope=lambda: None,
    )
    plain_counts = parts_plain.counts(now)
    assert [c.part for c in plain_counts] == [Part.TODAY, Part.RECENT, Part.ALL]

    # Eligible (godan + ichidan prior-day lessons in pool): Part.VERB_CONTRAST appears with count.
    verb_entries = [
        _course_entry("grammar:te_form:godan_mu", "application", last_rated=now - timedelta(hours=2), due=future_due),
        _course_entry("grammar:te_form:ichidan_irregular", "application", last_rated=now - timedelta(hours=2), due=future_due),
        _course_entry("grammar:verb:ta", "application", last_rated=now - timedelta(hours=2), due=future_due),
    ]
    firsts = [
        ("grammar:te_form:godan_mu", yesterday),
        ("grammar:te_form:ichidan_irregular", yesterday),
        ("grammar:verb:ta", yesterday),
    ]
    parts_ready = ExtraParts(lambda _now: verb_entries, lambda: firsts, study_day=_day, scope=lambda: None)
    ready_counts = parts_ready.counts(now)
    assert [c.part for c in ready_counts] == [Part.TODAY, Part.RECENT, Part.VERB_CONTRAST, Part.ALL]
    vc_count = next(c for c in ready_counts if c.part is Part.VERB_CONTRAST)
    assert vc_count.count == 3

    model = ArrangementPresenter.extra_parts(ready_counts)
    vc_opt = next(opt for opt in model.parts if opt.part == Part.VERB_CONTRAST.value)
    assert vc_opt.startable is True
    assert display.PART_TITLES["verb_contrast"] in vc_opt.caption
    assert "3" in vc_opt.caption


def test_extra_session_interleaves_verb_contrast_practice_deck():
    now = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)
    recent_rated = now - timedelta(hours=2)  # <24h -> practice-only deck
    future_due = now + timedelta(days=3)
    entries = [
        _course_entry("grammar:te_form:godan_mu", "understanding", last_rated=recent_rated, due=future_due),
        _course_entry("grammar:te_form:godan_mu", "application", last_rated=recent_rated, due=future_due),
        _course_entry("grammar:te_form:ichidan_irregular", "understanding", last_rated=recent_rated, due=future_due),
        _course_entry("grammar:te_form:ichidan_irregular", "application", last_rated=recent_rated, due=future_due),
        _course_entry("grammar:verb:ta", "application", last_rated=recent_rated, due=future_due),
    ]
    session = ExtraSession(
        _MemoryStates(entries),
        new_sitting=lambda: PracticeSitting(None, None),
        new_deck=lambda items, sitting: (items, sitting),
    )
    session.start(now)
    step = session.next(now)
    assert isinstance(step, Practice)
    buckets = [verb_class_bucket(item.ref.content_id) for item in step.items]
    assert buckets[:3] == ["godan", "ichidan_irregular", "cross_class"]
    assert all(item.ref.content_id in VERB_CONJUGATION_LESSONS for item in step.items)
    assert GODAN_LESSONS & {item.ref.content_id for item in step.items}
    assert ICHIDAN_IRREGULAR_LESSONS & {item.ref.content_id for item in step.items}
