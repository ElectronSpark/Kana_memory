"""Day-scale course review caps and the shared readings of a synthetic schedule."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import test_breadth_recovery as suite
from fsrs import Rating, State
from kanamemory import app_clock, learning_evidence, practice_round, scheduler_profile as cfg
from kanamemory.admission.costs import AdmissionCosts
from kanamemory.arrangement.model import Part
from kanamemory.arrangement.rules import recent
from kanamemory.arrangement.rules.review_filter import part_lessons
from kanamemory.arrangement.sources.due_reviews import DueReviews
from kanamemory.arrangement.sources.recent import RecentFirsts, serviceable
from kanamemory.home.previews import course_overview_forecast
from kanamemory.records.service import learning_records_snapshot


START = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
DAY = timedelta(days=1)
SECOND = timedelta(seconds=1)


def schedule(window, days, tail):
    return recent.RecentPolicy.from_days(cfg.CourseDays(window=window, days=days, tail=tail))


class CourseDayRules(unittest.TestCase):
    def test_original_defaults_and_cumulative_days(self):
        self.assertEqual(recent.RecentPolicy.from_days(cfg.CourseDays()), recent.DEFAULT_POLICY)
        for elapsed, gap in [(0, 1), (1, 2), (3, 3), (6, 4)]:
            self.assertEqual(recent.recent_max_gap(START, START + elapsed * DAY), gap * DAY)
        policy = schedule(30, (2, 7, 10), 0)
        for age, gap in [(2 * DAY - SECOND, 2), (2 * DAY, 5), (7 * DAY, 3)]:
            last = START + age
            self.assertEqual(recent.serviceable_due(START + 90 * DAY, last, START, last,
                                                    policy=policy), last + gap * DAY)
        self.assertIsNone(recent.recent_max_gap(START, START + 10 * DAY, policy=policy))
        self.assertIsNone(recent.recent_max_gap(START, START - SECOND, policy=policy))

    def test_tail_boundary_no_stages_and_window_expiration(self):
        first, last = START, START + 5 * DAY
        due = last + 4 * DAY
        for stages in ((), (2, 5)):
            policy = schedule(8, stages, 4)
            self.assertEqual(recent.serviceable_due(due, last, first, last, policy=policy), last + DAY)
            self.assertEqual(recent.serviceable_due(due + SECOND, last, first, last,
                                                    policy=policy), due + SECOND)
            self.assertEqual(recent.serviceable_due(due, last, first, first + 8 * DAY - SECOND,
                                                    policy=policy), last + DAY)
            self.assertEqual(recent.serviceable_due(due, last, first, first + 8 * DAY, policy=policy), due)
        for policy in (schedule(8, (), 0), schedule(0, (1, 6), 4), schedule(6, (), 4)):
            # No tail, disabled window, or a cap landing exactly at window expiry.
            self.assertEqual(recent.serviceable_due(due, last, first, last, policy=policy), due)

    def test_short_steps_due_dates_and_word_protection(self):
        due = START + 60 * DAY
        policy = schedule(40, (5,), 0)
        off = schedule(0, (), 0)
        for pace in (None, "easy", "secure", "persistent", "weak", "hard", "recovering", "support"):
            for actual in (START + timedelta(minutes=10), START + DAY):
                self.assertEqual(recent.word_due(actual, START, START, START + DAY, pace,
                                                 policy=policy), actual)
        self.assertEqual(recent.word_due(due, START, START, START, "secure", policy=policy), due)
        self.assertEqual(recent.word_due(due, START, START, START, None, policy=off), due)
        for mode, days in (("weak", 1), ("persistent", 1), ("hard", 3), ("support", 2), ("recovering", 2)):
            for p in (off, policy):
                self.assertEqual(recent.word_due(due, START, START, START, mode, policy=p), START + days * DAY)


class CourseDayQueue(unittest.TestCase):
    def setUp(self):
        self.clock = app_clock.FrozenClock(START)
        self.enterContext(app_clock.using_clock(self.clock))
        self.h = h = suite.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.now = START
        h.add("A")
        h.grade("A", suite.EASY, notify=False)
        self.q = suite.question("A", 2)
        self.unit = h.learning.get_unit(*suite.slot("A"))
        self.raw = self.unit["due_at_utc"]
        self.assertGreater(datetime.fromisoformat(self.raw), START + 6 * DAY)

    def save(self, window=6, days=(4,), tail=0):
        store = self.h.store
        plan = replace(cfg.current(store), course=cfg.CourseDays(window=window, days=days, tail=tail))
        cfg.apply(store, plan)

    def test_read_once_per_pass_and_keep_practice_filter_fixed(self):
        self.save()
        h, unit = self.h, self.unit
        uid = unit["unit_id"]
        at = START + 4 * DAY
        with patch.object(cfg, "course_days", wraps=cfg.course_days) as read:
            firsts = RecentFirsts(h.store)
            self.assertTrue(firsts.recent(uid, START + 6 * DAY - SECOND))
            self.assertFalse(firsts.recent(uid, START + 6 * DAY))
            self.assertEqual(serviceable(unit, self.raw, firsts, at - SECOND), (at.isoformat(), False))
            self.assertEqual(serviceable(unit, self.raw, firsts, at), (at.isoformat(), True))
            read.assert_called_once_with(h.store)
        self.save(0)
        fresh = RecentFirsts(h.store)
        self.assertFalse(fresh.recent(uid, at))
        self.assertEqual(serviceable(unit, self.raw, fresh, at), (self.raw, False))
        self.assertEqual(serviceable(unit, self.raw, firsts, at), (at.isoformat(), True))
        for age, expected in ((14 * DAY - SECOND, {"A"}), (14 * DAY, set())):
            self.assertEqual(part_lessons([("A", fresh.first(uid))], Part.RECENT, START + age,
                                          study_day=datetime.date), expected)

    def test_easy_word_three_day_floor_must_still_fit_inside_window(self):
        h = self.h
        # Mark only the synthetic template as reviewed so its real answer is word-pace evidence.
        with patch.object(learning_evidence, "reviewed_question", return_value=True):
            h.add("E")
            h.grade("E", suite.EASY, notify=False)
        unit = h.learning.get_unit(*suite.slot("E"))
        self.assertEqual(RecentFirsts(h.store).pace(unit["unit_id"]), "easy")
        self.assertEqual(datetime.fromisoformat(unit["due_at_utc"]), START + 8 * DAY)
        for window in (2, 3, 4):
            self.save(window, (1,), 0)
            expected = START + (3 if window == 4 else 8) * DAY
            for when in (START, START + 3 * DAY):
                offered, early = h.learning.serviceable_due(unit, {}, now=when)
                self.assertEqual(datetime.fromisoformat(offered), expected)
                self.assertEqual(early, when == expected)

    def assert_full_step(self, cid, attempt, start, expected_state):
        h = self.h
        unit = h.learning.get_unit(*suite.slot(cid))
        self.assertEqual(unit["scheduler_state"]["state"], expected_state.value)
        due = start + timedelta(hours=36)
        self.assertEqual(datetime.fromisoformat(unit["due_at_utc"]), due)
        q = suite.question(cid, attempt)
        h.learning.append_questions([q], now=start)
        for when in (start + DAY, due - SECOND, due):
            self.clock.set(when)
            self.assertEqual(h.learning.serviceable_due(unit, q, now=when), (due.isoformat(), False))
            self.assertEqual(h.current(cid, when)["type"], "question" if when == due else "waiting")
            self.assertEqual(cid in DueReviews(h.store).course(when, [suite.KIND]), when == due)

    def test_hard_learning_step_longer_than_a_day_ignores_day_one_cap(self):
        h = self.h
        cfg.apply(h.store, replace(cfg.current(h.store), learn=(1440,)))
        h.add("L")
        h.grade("L", Rating.Hard.value, notify=False)
        self.assert_full_step("L", 2, START, State.Learning)

    def test_hard_relearning_step_longer_than_a_day_ignores_tail(self):
        h = self.h
        cfg.apply(h.store, replace(cfg.current(h.store), relearn=(1440,), course=cfg.CourseDays(14, (), 3)))
        at = datetime.fromisoformat(self.raw)
        self.clock.set(at)
        h.learning.append_questions([self.q], now=at)
        h.learning.submit(self.q["id"], "no", False, now=at)
        h.learning.finalize(self.q["id"], Rating.Again.value, now=at)
        q = suite.question("A", 3)
        h.learning.append_questions([q], now=at)
        self.clock.set(at + DAY)
        h.learning.submit(q["id"], "yes", True, now=at + DAY)
        h.learning.finalize(q["id"], Rating.Hard.value, now=at + DAY)
        self.assert_full_step("A", 4, at + DAY, State.Relearning)

    def test_after_restart_dispatch_counts_and_original_due(self):
        h = self.h
        self.save()
        h.restart()
        h.learning.append_questions([self.q], now=START)
        at = START + 4 * DAY
        for when, ready in ((at - SECOND, False), (at, True), (START + 6 * DAY, False),
                            (datetime.fromisoformat(self.raw), True)):
            self.clock.set(when)
            self.assertEqual(h.current("A", when)["type"], "question" if ready else "waiting")
            self.assertEqual(DueReviews(h.store).course(when, [suite.KIND]), ["A"] if ready else [])
            records = learning_records_snapshot(h.learning, now=when)
            self.assertEqual(records["due"], int(ready))
            detail = records["items"][0]["units"][0]
            self.assertEqual(detail["due"], ready)
            self.assertEqual(detail["practice_due_at_utc"], at.isoformat() if when <= at else self.raw)
            self.assertEqual(detail["due_at_utc"], self.raw)
        self.assertEqual(h.learning.get_unit(*suite.slot("A"))["scheduler_state"], self.unit["scheduler_state"])
        self.assertEqual(len(h.learning.history()), 1)

    def test_window_orders_recent_reviews_on_each_new_round(self):
        h = self.h
        h.now = START + 5 * DAY
        self.clock.set(h.now)
        h.add("B")
        h.grade("B", suite.EASY, notify=False)
        h.learning.append_questions([self.q, suite.question("B", 2)], now=h.now)
        now = START + 13 * DAY + SECOND
        self.clock.set(now)
        # A has waited longer. B goes first only when B alone is recent.
        for window, expected, recent_flag in ((10, "B", True), (0, "A", False), (20, "A", True)):
            self.save(window, (), 0)
            practice_round.restart(h.store)
            head = h.learning.current([suite.KIND], now=now, fair_new=True)
            self.assertEqual(head["question"]["target_id"], expected)
            self.assertEqual(bool(head.get("recent_review")), recent_flag)

    def test_independent_queue_floor_and_rating_at_actual_time(self):
        h = self.h
        self.save()
        h.learning.append_questions([self.q], now=START)
        # Simulate an independent checkpoint guard after the course review cap.
        floor = START + 4 * DAY + timedelta(hours=1)
        with h.store._db:
            h.store._db.execute("UPDATE learning_question SET not_before_utc=? WHERE question_id=?",
                                (floor.isoformat(), self.q["id"]))
        for when, ready in ((floor - SECOND, False), (floor, True)):
            self.clock.set(when)
            self.assertEqual(h.current("A", when)["type"], "question" if ready else "waiting")
            self.assertEqual(DueReviews(h.store).course(when, [suite.KIND]), ["A"] if ready else [])
            records = learning_records_snapshot(h.learning, now=when)
            self.assertEqual(records["due"], int(ready))
            detail = records["items"][0]["units"][0]
            self.assertEqual(detail["due"], ready)
            self.assertEqual(detail["practice_due_at_utc"], floor.isoformat())
        h.learning.submit(self.q["id"], "yes", True, now=floor)
        event = h.learning.finalize(self.q["id"], suite.GOOD, now=floor + SECOND)
        self.assertTrue(event["scheduled"])
        self.assertEqual(event["review_count"], 2)
        state = h.learning.get_unit(*suite.slot("A"))["scheduler_state"]
        self.assertEqual(datetime.fromisoformat(state["last_review"]), floor)

    def test_confirmation_is_shared_by_records_and_due_list_until_expiry(self):
        from kanamemory import retention_schedule as rs
        h = self.h
        uid = self.unit['unit_id']
        anchor = h.store.queries.latest_primary_event(uid)['event_id']
        plan = replace(cfg.current(h.store), course=cfg.CourseDays(0), returning=cfg.ReturnPolicy(15, 2, 1))
        cfg.apply(h.store, plan)
        h.learning.append_questions([self.q], now=START)
        with h.store._db:
            h.store._db.execute('BEGIN IMMEDIATE')
            rs.after_formal_event(h.store, uid, anchor, START, episode_id='a'*64)
        cfg.apply(h.store, replace(plan, returning=cfg.ReturnPolicy()))
        at = START + timedelta(hours=2)
        for when, ready in [(at-SECOND, False), (at, True), (START+DAY, False)]:
            self.clock.set(when)
            self.assertEqual(h.current('A', when)['type'], 'question' if ready else 'waiting')
            self.assertEqual(DueReviews(h.store).course(when, [suite.KIND]), ['A'] if ready else [])
            records = learning_records_snapshot(h.learning, now=when)
            self.assertEqual(records['due'], int(ready))
            detail = records['items'][0]['units'][0]
            self.assertEqual(detail['due'], ready)
            self.assertEqual(detail['practice_due_at_utc'], at.isoformat() if when <= at else self.raw)
            self.assertEqual(detail['due_at_utc'], self.raw)

    def test_unqueued_home_forecast_expires_at_configured_window(self):
        self.save()
        h = self.h
        # Supply only the synthetic lesson's next question. All dates and counts use the live services.
        with patch("kanamemory.course_planning.preview_question_plans", return_value=[(self.unit, self.q)]):
            for age, ready, expires in ((3, 0, START + 4 * DAY), (4, 1, START + 6 * DAY),
                                        (6, 0, datetime.fromisoformat(self.raw))):
                self.clock.set(START + age * DAY)
                with h.learning.read_operation(now=self.clock.utc_now()) as read:
                    forecast = course_overview_forecast(h.store, h.learning, enabled=(suite.KIND,),
                                                        costs=lambda: AdmissionCosts(h.store), read=read)
                self.assertEqual(forecast.values[0]["ready"], ready)
                self.assertEqual(forecast.expires, expires)
                self.assertFalse(forecast.current(expires))
