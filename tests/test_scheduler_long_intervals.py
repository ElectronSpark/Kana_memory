"""Long-term settings through actual course and kana reviews in a temporary learner DB."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
import sqlite3
import unittest
from unittest.mock import patch

import test_breadth_recovery as suite
from fsrs import State
from fsrs.scheduler import DEFAULT_PARAMETERS
from kanamemory import retention_schedule, scheduler_profile as cfg
from kanamemory.domain import StudyStore


def interval(event, at):
    return datetime.fromisoformat(event["due_at_utc"]) - at


class LongIntervalTests(unittest.TestCase):
    def setUp(self):
        self.h = suite.BreadthRecoveryTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()

    def rows(self, table):
        return [tuple(row) for row in self.h.store._db.execute(f"SELECT * FROM {table} ORDER BY 1")]

    def kana(self, cid, rating, at):
        event = self.h.store.record_review(cid, "kana_romaji", "hiragana", rating, now=at)
        self.assertTrue(event["scheduled"])
        self.assertEqual(event["card"]["scheduler_state"]["due"], event["due_at_utc"])
        return event

    def test_cap_applies_at_next_rating_for_both_stores_and_keeps_short_steps(self):
        h = self.h
        goal = h.start("OLD", "NEW", "SHORT")
        old = h.grade("OLD", suite.EASY)
        old_kana = self.kana("test-old", suite.EASY, h.now)
        self.assertEqual(interval(old, h.now), timedelta(days=8))
        self.assertEqual(interval(old_kana, h.now), timedelta(days=8))
        saved = {t: self.rows(t) for t in ("learning_unit", "learning_event", "study_card", "review_event")}
        plan = replace(cfg.current(h.store), maximum_interval=2)
        cfg.apply(h.store, plan)
        self.assertEqual(h.restart().sitting_id, goal.sitting_id)
        self.assertEqual(cfg.current(h.store), plan)
        for table, expected in saved.items():
            self.assertEqual(self.rows(table), expected, table)

        h.learning.append_questions([suite.question("NEW"), suite.question("SHORT")], now=h.now)
        self.assertEqual(interval(h.grade("NEW", suite.EASY), h.now), timedelta(days=2))
        self.assertEqual(interval(h.grade("SHORT", suite.GOOD), h.now), timedelta(minutes=10))
        due = datetime.fromisoformat(old_kana["due_at_utc"])
        reviewed = self.kana("test-old", suite.GOOD, due)
        self.assertEqual(reviewed["card"]["review_count"], 2)
        self.assertEqual(interval(reviewed, due), timedelta(days=2))
        second_due = datetime.fromisoformat(reviewed["due_at_utc"])
        lapse = self.kana("test-old", 1, second_due)
        self.assertEqual(lapse["card"]["scheduler_state"]["state"], State.Relearning.value)
        self.assertEqual(interval(lapse, second_due), timedelta(minutes=10))

    def test_easy_initial_stability_reaches_both_paths_and_fuzzing_respects_cap(self):
        h = self.h
        h.start("COURSE")
        # At 90% retention, a new Easy card's interval is its rounded w3 stability.
        weights = list(DEFAULT_PARAMETERS)
        weights[3] = 12.0
        plan = replace(cfg.current(h.store), parameters=tuple(weights))
        cfg.apply(h.store, plan)
        with patch("fsrs.scheduler.random") as rng:
            course = h.grade("COURSE", suite.EASY, notify=False)
            kana = self.kana("test-plain", suite.EASY, h.now)
            rng.assert_not_called()
        self.assertEqual(interval(course, h.now), timedelta(days=12))
        self.assertEqual(interval(kana, h.now), timedelta(days=12))
        self.assertEqual(h.learning.get_unit(*suite.slot("COURSE"))["scheduler_state"]["stability"], 12)
        cfg.apply(h.store, replace(plan, enable_fuzzing=True, maximum_interval=8))
        with patch("fsrs.scheduler.random", side_effect=[0.0, 0.9999]) as rng:
            early = self.kana("test-early", suite.EASY, h.now)
            late = self.kana("test-late", suite.EASY, h.now)
            self.assertEqual(rng.call_count, 2)
        self.assertLess(interval(early, h.now), interval(late, h.now))
        self.assertEqual(interval(late, h.now), timedelta(days=8))
        self.assertEqual(early["card"]["scheduler_state"]["stability"], 12)

    def test_course_window_changes_queue_only_and_return_visit_uses_saved_gap(self):
        h = self.h
        h.start("WORD")
        graded = h.grade("WORD", suite.EASY, notify=False)
        plan = replace(cfg.current(h.store), course=cfg.CourseDays(18, (4, 8, 12), 4),
                       returning=cfg.ReturnPolicy(14, 12, 5))
        cfg.apply(h.store, plan)
        h.restart()
        q = suite.question("WORD", 2)
        unit = h.learning.get_unit(*suite.slot("WORD"))
        boundary = h.now + timedelta(days=4)
        for when, early in ((boundary - timedelta(seconds=1), False), (boundary, True)):
            self.assertEqual(h.learning.serviceable_due(unit, q, when), (boundary.isoformat(), early))
        cfg.apply(h.store, replace(plan, course=replace(plan.course, window=0)))
        self.assertEqual(h.learning.serviceable_due(unit, q, boundary), (graded["due_at_utc"], False))
        self.assertEqual(h.learning.get_unit(*suite.slot("WORD"))["due_at_utc"], graded["due_at_utc"])
        self.assertIsNone(retention_schedule.visit(h.store, now=h.now)["cycle_id"])
        self.assertTrue(retention_schedule.visit(h.store, now=h.now + timedelta(days=14))["cycle_id"])
        self.assertEqual(len(h.learning.history()), 1)

    def test_old_step_picker_and_cold_start_preserve_all_new_settings(self):
        h = self.h
        before = cfg.current(h.store)
        self.assertEqual((before.maximum_interval, before.enable_fuzzing, before.parameters),
                         (36500, False, DEFAULT_PARAMETERS))
        plan = replace(before, maximum_interval=1, enable_fuzzing=True,
                       parameters=(*before.parameters[:-1], 0.2),
                       course=cfg.CourseDays(21, (2, 4, 9, 15), 5),
                       returning=cfg.ReturnPolicy(21, 48, 6))
        cfg.apply(h.store, plan)
        with self.assertRaises(ValueError):
            cfg.apply(h.store, replace(before, retention=91), expected=before)
        h.store.set_learning_steps_preset("standard")
        h.restart()
        self.assertEqual(cfg.current(h.store), replace(plan, learn=(1, 10)))
        self.assertFalse(h.store.upgrade_default_learning_steps())
        self.assertEqual(interval(self.kana("test-one", suite.EASY, h.now), h.now), timedelta(days=1))

    def test_legacy_unmarked_steps_upgrade_only_on_ui_start_and_preserve_fsrs(self):
        h = self.h
        self.kana("legacy", suite.EASY, h.now)
        cards = self.rows("study_card")
        # A pre-profile database has only the six native scheduler fields in seconds/days.
        raw = h.store.scheduler.to_dict()
        raw.update(learning_steps=[60, 600], maximum_interval=19, desired_retention=0.93)
        raw["parameters"][3] = 11.0
        h.store.set_setting("scheduler", raw, _allow_reserved=True)
        h.restart()
        old = cfg.current(h.store)
        self.assertEqual(old.learn, (1, 10))
        self.assertEqual(h.store.scheduler.to_dict(), raw)
        h.close()
        with closing(StudyStore(h.directory, "UTC", upgrade_defaults=True)) as ui:
            self.assertEqual(cfg.current(ui), replace(old, learn=(1, 10, 30, 120)))
            self.assertFalse(ui.upgrade_default_learning_steps())
        h.restart()
        self.assertEqual(h.store.scheduler.to_dict(), dict(raw, learning_steps=[60, 600, 1800, 7200]))
        self.assertEqual(self.rows("study_card"), cards)

    def test_invalid_values_never_change_live_or_persisted_settings(self):
        store = self.h.store
        initial, live, rows = cfg.current(store), store.scheduler, self.rows("app_setting")
        weights = initial.parameters
        invalid = [
            *[dict(maximum_interval=n) for n in (0, 36501, 1.5, True)],
            dict(enable_fuzzing=1), dict(parameters=weights[:-1]),
            dict(parameters=weights + (0.2,)),
            *[dict(parameters=(n, *weights[1:])) for n in (True, float("inf"), float("nan"), 101)],
            dict(parameters=(*weights[:-1], 0.09)),
            dict(course=cfg.CourseDays(days=(1, 1))), dict(course=cfg.CourseDays(days=(1, 14))),
            dict(returning=cfg.ReturnPolicy(30, 48, 2)),
        ]
        for change in invalid:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    cfg.apply(store, replace(initial, **change))
                self.assertIs(store.scheduler, live)
                self.assertEqual(self.rows("app_setting"), rows)
                self.assertFalse(store._db.in_transaction)

    def test_failure_writing_return_policy_rolls_back_scheduler_and_course(self):
        h = self.h
        initial = replace(cfg.current(h.store), maximum_interval=5)
        cfg.apply(h.store, initial)
        live, rows = h.store.scheduler, self.rows("app_setting")
        h.store._db.execute("""
            CREATE TEMP TRIGGER reject_return AFTER UPDATE ON app_setting
            WHEN NEW.key='retention_schedule_policy_v1'
            BEGIN SELECT RAISE(ABORT, 'synthetic return policy fault'); END
        """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic return policy fault"):
            cfg.apply(h.store, replace(initial, maximum_interval=1, learn=(3, 8),
                                      course=cfg.CourseDays(21, (3, 7, 14), 0),
                                      returning=cfg.ReturnPolicy(10, 8, 2)))
        self.assertFalse(h.store._db.in_transaction)
        self.assertIs(h.store.scheduler, live)
        self.assertEqual(self.rows("app_setting"), rows)
        h.restart()
        self.assertEqual(cfg.current(h.store), initial)
        self.assertEqual(interval(self.kana("test-rollback", suite.EASY, h.now), h.now), timedelta(days=5))
