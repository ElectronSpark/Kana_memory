"""Round boundaries using synthetic material, persisted events and the real scheduler."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import test_breadth_recovery as recovery
from kanamemory import app_clock, practice_round, study_goal


class MixedSittingTests(unittest.TestCase):
    def setUp(self):
        self.clock = app_clock.FrozenClock(datetime(2026, 1, 15, 12, tzinfo=timezone.utc))
        self.enterContext(app_clock.using_clock(self.clock))
        self.h = h = recovery.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.now = self.clock.utc_now()

    def prepare_old(self, offset):
        h = self.h
        h.add("OLD")
        h.grade("OLD", notify=False)
        q = recovery.question("OLD", 2)
        h.learning.append_questions([q], now=h.now)
        due = h.learning.scheduled_question_due(h.learning.get_unit(*recovery.slot("OLD")), q, h.now)
        if isinstance(due, str):
            due = datetime.fromisoformat(due)
        self.clock.set(due + timedelta(seconds=offset))
        h.now = self.clock.utc_now()
        h.restart()
        if not h.learning.get_question(q["id"]):
            h.learning.append_questions([q], now=h.now)
        return q

    def test_buffers_do_not_advance_new_goal(self):
        old = self.prepare_old(10)
        h = self.h
        h.add("NEW")
        study_goal.open_card(h.app, old)
        goal = study_goal.current(h.store)
        self.assertEqual(len(goal.targets), 2)
        self.assertEqual(goal.objectives, {recovery.slot("NEW")})
        h.learning.submit(old["id"], "yes", True, now=h.now)
        h.learning.finalize(old["id"], recovery.EASY, now=h.now)
        study_goal.rated(h.app, old)
        self.assertEqual(goal.totals(), (0, 1, 1))
        self.assertEqual(h.restart().totals(), (0, 1, 1))

    def test_due_during_new_work_auto_enters_review_once_and_keeps_later(self):
        old = self.prepare_old(-60)
        h = self.h
        goal = h.start("NEW")
        h.add("LATER")
        study_goal.update_new_cards(h.app, goal)
        later = frozenset({recovery.slot("LATER")})
        self.assertEqual(goal.new_cards[1], later)
        self.clock.advance(65)
        h.now = self.clock.utc_now()
        h.app.alert, h.app.continue_study_path = Mock(), Mock()
        h.grade("NEW")
        self.assertTrue(goal.done)
        study_goal.close(h.app, goal)
        h.app.alert.assert_called_once()
        h.app.continue_study_path.assert_called_once_with(_checkpoint_saved=True)
        review = study_goal.current(h.store)
        self.assertTrue(review.review_only)
        self.assertEqual(review.targets, {recovery.slot("OLD")})
        self.assertEqual(h.learning.current([recovery.KIND], now=h.now)["question"]["id"], old["id"])
        self.assertEqual(review.new_cards, (frozenset(), later))
        self.assertEqual(h.restart().new_cards, review.new_cards)

    def test_pure_review(self):
        old = self.prepare_old(10)
        study_goal.open_card(self.h.app, old)
        self.assertTrue(study_goal.current(self.h.store).review_only)
        self.assertEqual(self.h.restart().totals(), (0, 1, 0))

    def test_cold_handoff_without_initial_old_can_resume_newly_due_review_once(self):
        h = self.h
        old = self.prepare_old(-60)
        goal = h.start("NEW")
        h.add("LATER")
        study_goal.update_new_cards(h.app,goal)
        self.clock.advance(65)
        h.now = self.clock.utc_now()
        h.grade("NEW",notify=False)
        record = practice_round.saved_sitting(h.store)
        self.assertIsNotNone(record)
        self.assertIsNone(study_goal._restore_goal(h.app))
        self.assertEqual(record,practice_round.saved_sitting(h.store))
        def regenerate(app):
            if not app.learning_store.get_question(old["id"]):
                app.learning_store.append_questions([old],now=h.now)
        alert = Mock()
        with patch.object(recovery.HeadlessApp,'_queue_missing_learning_questions',regenerate,create=True), \
                patch.object(recovery.HeadlessApp,'alert',alert,create=True):
            review=h.restart()
            self.assertTrue(review.review_only)
            self.assertEqual(review.targets,{recovery.slot("OLD")})
            self.assertEqual(review.new_cards[1],{recovery.slot("LATER")})
            self.assertEqual(h.learning.current([recovery.KIND],now=h.now)["question"]["id"],old["id"])
            self.assertEqual(h.restart().sitting_id,review.sitting_id)
            alert.assert_called_once()

    def test_cold_handoff_only_paused_does_not_strand_sitting(self):
        h = self.h
        self.prepare_old(10)
        h.add("NEW")
        study_goal.open_card(h.app,recovery.question("NEW"))
        h.learning.set_suspended(*recovery.slot("OLD"),True)
        h.grade("NEW",notify=False)
        self.assert_cold_completion_once()
        self.assertIsNone(practice_round.saved_sitting(h.store))
        self.assertTrue(h.learning.get_unit(*recovery.slot('OLD'))['suspended'])
        self.assertEqual(h.learning.get_unit(*recovery.slot("NEW"))['review_count'],1)

    def assert_cold_completion_once(self):
        h=self.h
        saved=practice_round.saved_sitting(h.store)
        self.assertIsNotNone(saved)
        alert=Mock()
        with patch.object(recovery.HeadlessApp,'alert',alert,create=True):
            self.assertIsNone(study_goal._restore_goal(h.app))
            self.assertEqual(saved,practice_round.saved_sitting(h.store))
            alert.assert_not_called()
            self.assertIsNone(h.restart())
            alert.assert_called_once()
            text=alert.call_args.args[0]
            self.assertIn("新卡已全部达标",text)
            self.assertIn("1/1",text)
            self.assertIn("暂无可接续的复习",text)
            self.assertNotIn("已恢复独立复习",text)
            self.assertIsNone(practice_round.saved_sitting(h.store))
            self.assertIsNone(h.restart())
            alert.assert_called_once()

    def test_cold_handoff_no_original_reviews_confirms_exactly_once(self):
        h = self.h
        h.start("NEW")
        h.grade("NEW",notify=False)
        self.assert_cold_completion_once()
        self.assertEqual(len(h.learning.history()),1)

    def test_cold_handoff_rechecks_suspension_and_new_due_buffer(self):
        h = self.h
        now = h.now
        h.now = now - timedelta(days=120)
        h.add("PAUSE")
        h.grade("PAUSE",notify=False)
        h.now = now
        due = self.prepare_old(-60)
        h.learning.append_questions([recovery.question("PAUSE",2)],now=h.now)
        h.add("NEW")
        study_goal.open_card(h.app,recovery.question("NEW"))
        goal = study_goal.current(h.store)
        self.assertEqual(goal.targets,{recovery.slot("PAUSE"),recovery.slot("NEW")})
        h.learning.set_suspended(*recovery.slot("PAUSE"),True)
        self.clock.advance(65)
        h.now = self.clock.utc_now()
        h.grade("NEW", notify=False)
        def regenerate(app):
            for cid in ("PAUSE","OLD"):
                q=recovery.question(cid,2)
                if not app.learning_store.get_question(q['id']):
                    app.learning_store.append_questions([q],now=h.now)
        with patch.object(recovery.HeadlessApp,'_queue_missing_learning_questions',regenerate,create=True):
            review=h.restart()
            regenerate(h.app)
            self.assertEqual(review.targets,{recovery.slot('OLD')})
            self.assertTrue(review.review_only)
            chosen=h.learning.current([recovery.KIND],now=h.now)
            self.assertEqual(chosen['question']['id'],due['id'])
            self.assertEqual(h.restart().targets,review.targets)

    def test_last_new_rating_committed_before_ui_callback(self):
        self.prepare_old(10)
        h = self.h
        h.add("NEW")
        study_goal.open_card(h.app, recovery.question("NEW"))
        h.grade("NEW", notify=False)
        review = h.restart()
        self.assertTrue(review.review_only)
        self.assertEqual(review.targets, {recovery.slot("OLD")})
        self.assertEqual(review.totals(), (0, 1, 0))
        with patch.object(h.store, "set_setting", wraps=h.store.set_setting) as save:
            study_goal.arm(h.app)
            self.assertFalse(any(call.args[0] == practice_round._NEW_LEDGER for call in save.call_args_list))

    def test_legacy_mixed_checkpoint_with_all_new_finished(self):
        h = self.h
        g = h.start("A", "B")
        g.first_units.pop(recovery.slot("B"))
        g.completed.add(recovery.slot("A"))
        record = practice_round.saved_sitting(h.store)
        record["sitting"] = study_goal._pack_goal(g, g.new_cards)
        h.store.set_setting(practice_round._NEW_LEDGER, record)
        for _ in range(2):
            review = h.restart()
            self.assertTrue(review.review_only)
            self.assertEqual(review.targets, {recovery.slot("B")})
            self.assertTrue(study_goal._matches_checkpoint(practice_round.saved_sitting(h.store), review))

    def test_audio_failure_is_not_a_completion_even_on_first_card(self):
        h = self.h
        q = dict(recovery.question("A"), audio_text="synthetic", requires_audio=True)
        with patch.object(recovery, "question", return_value=q):
            h.add("A")
        study_goal.open_card(h.app, q)
        h.learning.submit(q["id"], "yes", True, now=h.now)
        event = h.learning.finalize(q["id"], 3, now=h.now)
        self.assertFalse(event["scheduled"])
        self.assertTrue(study_goal.failed_audio(h.store, q))
        self.assertFalse(study_goal.rated(h.app, q))
        self.assertEqual(h.learning.get_unit(*recovery.slot("A"))["review_count"], 0)
        with patch.object(study_goal, "pause") as pause:
            self.assertTrue(study_goal.drained(h.app))
            pause.assert_called_once()
        self.assertEqual(h.restart().totals(), (0, 1, 0))
        retry = dict(q, id="audio-retry")
        h.learning.append_questions([retry], now=h.now)
        self.assertNotEqual((h.current("A", h.now) or {}).get("type"), "question")
        self.assertEqual(h.current("A", h.now + timedelta(minutes=5))["question"]["id"], retry["id"])

    def test_deferred_buffer_survives_handoff_without_bypassing_spacing(self):
        old = self.prepare_old(10)
        h = self.h
        h.add("NEW")
        study_goal.open_card(h.app, recovery.question("NEW"))
        goal = study_goal.current(h.store)
        self.assertIn(recovery.slot("OLD"), goal.targets)
        with h.store._db:
            h.learning._mark_feedback_exposed("OLD", h.now)
        h.app.alert, h.app.continue_study_path = Mock(), Mock()
        h.grade("NEW")
        review = study_goal.current(h.store)
        self.assertTrue(review.review_only)
        self.assertEqual(review.targets, {recovery.slot("OLD")})
        self.assertNotEqual((h.current("OLD", h.now) or {}).get("type"), "question")
        self.assertEqual(h.current("OLD", h.now + timedelta(minutes=2))["question"]["id"], old["id"])

    def test_suspended_buffer_cannot_promote_itself_to_review(self):
        self.prepare_old(10)
        h = self.h
        h.add("NEW")
        study_goal.open_card(h.app, recovery.question("NEW"))
        self.assertEqual(len(study_goal.current(h.store).targets), 2)
        h.learning.set_suspended("OLD", recovery.ABILITY, True)
        with patch.object(study_goal, "_finish") as finish:
            h.grade("NEW")
            finish.assert_called_once()
        self.assertIsNone(study_goal.current(h.store))

    def test_ready_short_step_still_respects_suspension_and_exposure(self):
        h = self.h
        h.start("A", "B")
        first = h.grade("A", recovery.GOOD, notify=False)
        due = datetime.fromisoformat(first["due_at_utc"])
        restored = h.restart()
        h.learning.append_questions([recovery.question("A", 2), recovery.question("B")])
        def step(now):
            return h.learning.current([recovery.KIND], now=now, only_contents={"A"},
                                      revisit_slots=restored.revisits, fair_new=True) or {}
        with h.store._db:
            h.learning._mark_feedback_exposed("A", due)
        self.assertNotEqual(step(due).get("type"), "question")
        self.assertEqual(step(due + timedelta(minutes=2)).get("type"), "question")
        h.learning.set_suspended("A", recovery.ABILITY, True)
        self.assertNotEqual(step(due + timedelta(minutes=2)).get("type"), "question")
