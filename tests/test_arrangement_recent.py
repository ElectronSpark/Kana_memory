"""Design 12 section 21 (N1-N5): the pure rules of recently learned course states.

Made-up instants only. Covers the recent predicate at its 14-day edge, the
course order key (scope, recency, due), the clock's attribution of every
kind of action (teaching, first ratings of first and later states, steps,
reviews, unscored answers and practice of recent and old states, kana),
the N2 "serviceable" reading (2-day interval: a day after the rating;
7-day interval and old states: at the due), the credit of an N2 answer,
and the N5 consolidation schedule (gaps, count, a passed probe, a step,
24 hours, deck readiness, the cap, interleaving, the leave pause).
"""
from datetime import datetime, timedelta, timezone

from kanamemory.arrangement.model import (ConsolidationFacts, Credit, FirstRatings, RawEvent, StateRef, StateView,
                                          Unit)
from kanamemory.arrangement.rules import clock, consolidation, credit, focus, recent

T0 = datetime(2030, 5, 1, 8, tzinfo=timezone.utc)
DAY = timedelta(days=1)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def test_word_frequency_needs_spaced_success_and_releases_difficulty_after_two_clean_answers():
    def sample(day, mark, choice=False):
        return T0 + day * DAY, mark, choice
    assert recent.word_pace([sample(0, "easy")]) == "easy"
    assert recent.word_pace([sample(0, "easy", True)]) is None
    assert recent.word_pace([sample(0.03, "easy"), sample(0, "easy")]) != "secure"
    assert recent.word_pace([sample(2, "easy", True), sample(0, "easy", True)]) is None
    assert recent.word_pace([sample(2, "easy"), sample(0, "easy", True)]) == "secure"
    assert recent.word_pace([sample(n, "good") for n in (5, 2, 0)]) == "secure"
    assert recent.word_pace([sample(1, "good"), sample(0, "good")]) == "secure"
    assert recent.word_pace([sample(.99, "good"), sample(0, "good")]) is None
    assert recent.word_pace([sample(2, "good", True), sample(0, "good")]) is None
    assert recent.word_pace([sample(2, "reveal"), sample(0, "reveal")]) == "support"
    assert recent.word_pace([sample(22, "reveal"), sample(0, "reveal")]) is None
    misses = [sample(1, "miss"), sample(0, "hard")]
    assert recent.word_pace(misses[:1]) is None
    assert recent.word_pace(misses) == "weak"
    assert recent.word_pace([sample(24, "hard"), *misses]) is None
    assert recent.word_pace([sample(2, "good"), *misses]) == "recovering"
    assert recent.word_pace([sample(3, "good"), sample(2, "good"), *misses]) is None
    assert recent.word_pace([sample(2, "hard"), sample(1, "hard")]) == "hard"


def test_persistent_needs_three_misses_on_separate_days_and_releases_after_success():
    samples = [(T0 - i * DAY, "miss", False) for i in range(3)]
    assert recent.word_pace(samples) == "persistent"
    assert recent.word_pace(samples[:1] * 3) == "weak"
    assert recent.word_pace([*samples[:2], (T0 - 22 * DAY, "miss", False)]) == "weak"
    clean = (T0 + DAY, "good", False)
    assert recent.word_pace([clean, *samples]) == "recovering"
    assert recent.word_pace([clean, clean, *samples]) is None


def test_long_break_keeps_oldest_first_but_limits_the_weight_of_elapsed_time():
    def key(age, pace=None):
        front, stamp = recent.review_order(-age * 86400, 0, recent=False, focus=pace, bonus=0)
        return not front, stamp
    assert key(7) < key(6)
    assert key(35) < key(28)
    assert key(7, "persistent") < key(35)
    assert key(70) < key(7, "persistent")
    assert key(0, "weak") < key(0, "recovering")


def test_word_adjustment_respects_real_due_and_never_delays_a_short_step():
    due = T0 + 30 * DAY
    for pace in (None, "easy", "secure", "weak", "hard", "recovering", "support"):
        short = T0 + timedelta(minutes=10)
        assert recent.word_due(short, T0, T0, T0, pace) == short
        assert recent.word_due(None, T0, T0, T0, pace) is None
    assert recent.word_due(due, T0, T0, T0, "easy") == T0 + 3 * DAY
    assert recent.word_due(due, T0, T0, T0, "secure") == due
    for pace, days in (("weak", 1), ("hard", 3), ("recovering", 2), ("support", 2), ("persistent", 1)):
        assert recent.word_due(due, T0, T0 - 40 * DAY, T0, pace) == T0 + days * DAY


# ---- the predicate

def test_a_state_is_recent_for_fourteen_times_twenty_four_hours_after_its_first_rating():
    assert recent.RECENT_DAYS == 14 and recent.RECENT == timedelta(hours=14 * 24)
    assert recent.is_recent(T0, T0)
    assert recent.is_recent(T0, T0 + recent.RECENT - timedelta(seconds=1))
    assert not recent.is_recent(T0, T0 + recent.RECENT)
    assert not recent.is_recent(None, T0)


# ---- N1: the order key

def test_the_order_key_puts_recent_due_reviews_first_and_keeps_the_due_order_inside_each_group():
    old_early, old_late = (3, 100.0), (3, 200.0)
    recent_late = (3, 300.0)
    keys = sorted([recent.ordered_priority(old_early, False), recent.ordered_priority(recent_late, True),
                   recent.ordered_priority(old_late, False)])
    assert keys == [(3, 0, 300.0), (3, 1, 100.0), (3, 1, 200.0)]
    # tiers 0-2 and new work are unchanged
    for tier in ((0, 0), (1, 0), (2, 50.0), (4, -1), (4, 0), (5, 0)):
        assert recent.ordered_priority(tier, True) == tier


def test_with_a_scope_the_scope_component_stays_in_front_of_the_recency_component():
    inside_old = focus.scoped_priority(recent.ordered_priority((3, 100.0), False), 0)
    outside_recent = focus.scoped_priority(recent.ordered_priority((3, 50.0), True), 1)
    inside_recent = focus.scoped_priority(recent.ordered_priority((3, 400.0), True), 0)
    assert sorted([outside_recent, inside_old, inside_recent]) == [inside_recent, inside_old, outside_recent]
    assert inside_recent == (3, 0, 0, 400.0)


# ---- N3: the clock's attribution

def test_attribution_of_every_kind_of_action_new_content_pays_the_learning_day():
    """Design 12 N3 (final): new content pays for the day a state is learned and for its consolidation."""
    assert recent.LEARNING_DAY == timedelta(hours=24)
    firsts = {"u1": FirstRatings(at(300), "d1"),             # a new lesson's first state, first rated at 300 s
              "u2": FirstRatings(at(500), "d1"),             # an ability opened later, first rated at 500 s
              "u0": FirstRatings(T0 - 15 * DAY, "d0"),       # an old state
              "k1": FirstRatings(at(100), "d1")}             # a kana state
    raw = [
        RawEvent(at(100), "d1", "course", "u1", teaching_mark=True),   # teaching: new content
        RawEvent(at(200), "d1", "course", "u1"),                       # unscored before the first rating: new
        RawEvent(at(300), "d1", "course", "u1", formal=True),          # first rating of the first state: new
        RawEvent(at(900), "d1", "course", "u1", formal=True),          # same-day step: new
        RawEvent(at(1500), "d1", "course", "u1", formal=True),         # a same-day relearning (a miss, then again): new
        RawEvent(at(950), "d1", "course", "u1"),                       # an unscored answer after the first: course
        RawEvent(at(990), "d1", "course", "u1", consolidation=True),   # a consolidation answer: new
        RawEvent(T0 + 5 * DAY, "d6", "course", "u1", consolidation=True),   # any day: new
        RawEvent(at(400), "d1", "course", "u2"),                       # later ability before its first rating
        RawEvent(at(500), "d1", "course", "u2", formal=True),          # its first check: course review
        RawEvent(at(800), "d1", "course", "u2", formal=True),          # its same-day step: new
        RawEvent(at(600), "d1", "course", "u0", formal=True),          # an old state's review: course
        RawEvent(at(700), "d1", "kana", "k1", formal=True),            # kana: kana practice
        RawEvent(at(300) + DAY - timedelta(seconds=1), "d2", "course", "u1", formal=True),  # 23 h 59 min 59 s: new
        RawEvent(at(300) + DAY, "d2", "course", "u1", formal=True),    # the review at +24 h: course
        RawEvent(T0 + 3 * DAY, "d4", "course", "u1", formal=True)]     # a later review of a recent state: course
    result = clock.attribute(raw, firsts, frozenset({"u2"}))
    assert [item.unit for item in result] == [
        Unit.NEW, Unit.NEW, Unit.NEW, Unit.NEW, Unit.NEW, Unit.COURSE, Unit.NEW, Unit.NEW,
        Unit.COURSE, Unit.COURSE, Unit.NEW,
        Unit.COURSE, Unit.KANA,
        Unit.NEW, Unit.COURSE, Unit.COURSE]
    assert [item.teaching for item in result].count(True) == 1


def test_the_learning_day_edge_is_24_hours_after_the_first_rating():
    assert recent.learning_day(T0, T0 + timedelta(hours=23, minutes=59))
    assert not recent.learning_day(T0, T0 + timedelta(hours=24))
    assert not recent.learning_day(None, T0)


# ---- N2: multi-day recent reviews without changing FSRS or the stored due

def test_a_recent_two_day_interval_is_served_a_day_after_its_rating():
    last, due = T0, T0 + 2 * DAY
    assert recent.serviceable_due(due, last, T0, T0) == T0 + DAY
    assert recent.served_early(due, T0 + DAY, T0 + DAY)
    assert not recent.served_early(due, T0 + DAY, T0 + DAY - timedelta(seconds=1))
    assert not recent.served_early(due, T0 + DAY, due)   # at the due itself it is simply due


def test_recent_review_steps_cap_multi_day_intervals_until_day_ten_then_fsrs_takes_over():
    assert recent.RECENT_REVIEW_STEPS == (
        (timedelta(days=1), timedelta(days=1)),
        (timedelta(days=3), timedelta(days=2)),
        (timedelta(days=6), timedelta(days=3)),
        (timedelta(days=10), timedelta(days=4)),
    )
    # Day 0 -> Day 1 (+1d), Day 1 -> Day 3 (+2d), Day 3 -> Day 6 (+3d), Day 6 -> Day 10 (+4d)
    assert recent.serviceable_due(T0 + 7 * DAY, T0, T0, T0) == T0 + DAY
    assert recent.serviceable_due(T0 + 8 * DAY, T0 + DAY, T0, T0 + DAY) == T0 + 3 * DAY
    assert recent.serviceable_due(T0 + 19 * DAY, T0 + 3 * DAY, T0, T0 + 3 * DAY) == T0 + 6 * DAY
    assert recent.serviceable_due(T0 + 34 * DAY, T0 + 6 * DAY, T0, T0 + 6 * DAY) == T0 + 10 * DAY
    # Day 10+: cap ends; long FSRS intervals are served at their stored due, short lapses still at +1d
    assert recent.serviceable_due(T0 + 53 * DAY, T0 + 10 * DAY, T0, T0 + 10 * DAY) == T0 + 53 * DAY
    assert recent.serviceable_due(T0 + 13 * DAY, T0 + 11 * DAY, T0, T0 + 11 * DAY) == T0 + 12 * DAY
    # Old states (past 14 days) always keep their stored due
    assert recent.serviceable_due(T0 + 2 * DAY, T0, T0 - 20 * DAY, T0) == T0 + 2 * DAY
    # Short same-day steps keep their own due (earlier than any cap)
    assert recent.serviceable_due(T0 + timedelta(minutes=10), T0, T0, T0) == T0 + timedelta(minutes=10)
    assert recent.serviceable_due(None, T0, T0, T0) is None
    assert recent.recent_max_gap(None, T0) is None
    assert recent.recent_max_gap(T0, T0 - timedelta(seconds=1)) is None


def test_an_answer_due_only_by_the_short_interval_reading_is_an_early_formal_rating():
    ref = "course:c:understanding"
    early = StateView(ref, T0 + DAY, T0, early=True)
    assert credit.classify(early, T0 + DAY) is Credit.FORMAL_EARLY
    assert credit.classify(StateView(ref, T0 + DAY, T0), T0 + DAY) is Credit.FORMAL_DUE


# ---- N5: consolidation of what was taught today

def facts(**values):
    base = dict(ref=StateRef.course("lesson:a", "understanding"), taught_at=T0, last_rated=at(60),
                due=T0 + 2 * DAY, in_step=False, repeats=0, last_exposure=at(60),
                correct_count=0, formal_correct=1, correct_kinds=frozenset({"grammar_meaning"}), available_kinds=1)
    base.update(values)
    return ConsolidationFacts(**base)


def test_the_repeats_follow_the_shortened_gaps_until_the_pass_gate_is_met():
    assert consolidation.MIN_CONSOLIDATION_CORRECT == 4
    assert consolidation.DAY_ZERO_PASS_CORRECT == 5
    assert consolidation.PASS_DISTINCT_KINDS == 3
    assert consolidation.REPEAT_GAPS == (
        timedelta(minutes=2), timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=30))
    first = facts()
    assert consolidation.ready_at(first, at(61)) == at(60) + timedelta(minutes=2)
    assert not consolidation.is_ready(first, at(60 + 119)) and consolidation.is_ready(first, at(180))
    second = facts(repeats=1, correct_count=1, last_exposure=at(300))
    assert consolidation.ready_at(second, at(400)) == at(300) + timedelta(minutes=5)
    third = facts(repeats=2, correct_count=2, last_exposure=at(1000))
    assert consolidation.ready_at(third, at(1001)) == at(1000) + timedelta(minutes=15)
    fourth = facts(repeats=3, correct_count=3, last_exposure=at(2000))
    assert consolidation.ready_at(fourth, at(2001)) == at(2000) + timedelta(minutes=30)
    # Wrong attempts do not pass; further repeats reuse the last gap until passed or capped
    unpassed_fifth = facts(repeats=4, correct_count=2, last_exposure=at(4000))
    assert consolidation.ready_at(unpassed_fifth, at(4001)) == at(4000) + timedelta(minutes=30)
    # Once passed (4 consolidation right, 5 total right, required kinds covered), no more consolidation
    passed = facts(repeats=4, correct_count=4, formal_correct=1, last_exposure=at(4000))
    assert consolidation.passed(passed) and consolidation.ready_at(passed, at(30000)) is None


def test_passing_requires_unassisted_correct_answers_across_distinct_kinds_and_has_a_safety_cap():
    # Three available kinds: 4 consolidation right + 2 formal right with only 2 kinds still does not pass
    two_kinds = facts(repeats=4, correct_count=4, formal_correct=2,
                      correct_kinds=frozenset({"k1", "k2"}), available_kinds=3)
    assert not consolidation.passed(two_kinds)
    three_kinds = facts(repeats=4, correct_count=4, formal_correct=2,
                        correct_kinds=frozenset({"k1", "k2", "k3"}), available_kinds=3)
    assert consolidation.passed(three_kinds)
    # Total Day-0 correct must reach DAY_ZERO_PASS_CORRECT (if formal_correct == 0, needs 5 consolidation correct)
    no_formal_four = facts(repeats=4, correct_count=4, formal_correct=0,
                           correct_kinds=frozenset({"k1"}), available_kinds=1)
    assert not consolidation.passed(no_formal_four)
    no_formal_five = facts(repeats=5, correct_count=5, formal_correct=0,
                           correct_kinds=frozenset({"k1"}), available_kinds=1)
    assert consolidation.passed(no_formal_five)
    # Zero buildable kinds or reaching the safety cap passes immediately
    assert consolidation.passed(facts(available_kinds=0))
    assert consolidation.passed(facts(repeats=consolidation.MAX_CONSOLIDATION_ATTEMPTS, correct_count=0))


def test_consolidation_runs_during_long_learning_steps_but_leaves_imminent_steps_and_ineligible_states_alone():
    now = at(300)
    assert consolidation.ready_at(facts(taught_at=None), now) is None                  # never taught
    assert consolidation.ready_at(facts(taught_at=at(100)), now) is None               # rated before the teaching
    # Inside a 10-minute learning step (> STEP_GUARD away): eligible for consolidation
    in_long_step = facts(in_step=True, due=at(660))
    assert consolidation.eligible(in_long_step, at(300))
    assert consolidation.ready_at(in_long_step, at(300)) == at(60) + timedelta(minutes=2)
    # Within STEP_GUARD (60 s) of the formal step (or a 60 s relearning step): left alone
    assert not consolidation.eligible(in_long_step, at(600))
    assert consolidation.ready_at(in_long_step, at(600)) is None
    assert consolidation.ready_at(facts(in_step=True, due=at(120)), at(61)) is None    # 60 s step
    assert consolidation.ready_at(facts(due=at(200)), now) is None                     # due: formal work
    assert consolidation.ready_at(facts(), T0 + DAY) is None                            # taught 24 h ago
    assert consolidation.ready_at(facts(), T0 + DAY - timedelta(seconds=1)) is not None


def test_nothing_else_makes_unpassed_states_ready_immediately_and_deck_due_uses_ready_wait():
    now = at(10000)
    assert not consolidation.deck_due([], now, nothing_else=True)
    assert not consolidation.deck_due([now, now], now)
    assert consolidation.deck_due([now, now, now], now)
    assert consolidation.deck_due([now - consolidation.READY_WAIT], now)
    assert not consolidation.deck_due([now - consolidation.READY_WAIT + timedelta(seconds=1)], now)
    assert consolidation.deck_due([now], now, nothing_else=True)
    assert not consolidation.deck_due([now + timedelta(seconds=1)], now, nothing_else=True)
    # Freshly answered state (only 10 s ago): not ready mid-round, ready immediately with nothing_else=True
    fresh = facts(last_exposure=at(100), last_rated=at(100))
    assert not consolidation.is_ready(fresh, at(110))
    assert consolidation.is_ready(fresh, at(110), nothing_else=True)
    assert consolidation.ready_at(fresh, at(110), nothing_else=True) == at(100)


def test_a_deck_holds_at_most_eight_items_with_the_lessons_interleaved():
    now = at(10000)
    items = [facts(ref=StateRef.course(f"lesson:{lesson}", ability), last_exposure=at(60 + index))
             for index, (lesson, ability) in enumerate(
                 [(name, ability) for name in "abc" for ability in ("understanding", "reading", "use", "listening")])]
    order = consolidation.deck_order(items, now)
    assert len(order) == consolidation.DECK_SIZE == 8
    assert [item.content_id for item in order[:6]] == ["lesson:a", "lesson:b", "lesson:c"] * 2


def test_after_leaving_a_deck_none_is_offered_for_ten_minutes():
    assert consolidation.paused(T0, T0 + timedelta(minutes=9, seconds=59))
    assert not consolidation.paused(T0, T0 + timedelta(minutes=10))
    assert not consolidation.paused(None, T0)
