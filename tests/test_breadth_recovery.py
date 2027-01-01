"""Cold starts of the native breadth-first sitting, with synthetic lessons and real SQLite/FSRS."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from fsrs import State
from kanamemory import material_review, practice_round, study_goal
from kanamemory.arrangement.model import Orientation
from kanamemory.continue_runtime import begin_course_session
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore
from kanamemory.study_path_runtime import StudyPathRuntimeMixin


KIND = "vocab_meaning"
ABILITY = "understanding"
GOOD, EASY = 3, 4


def slot(cid):
    return cid, ABILITY


def question(cid, attempt=1):
    return dict(id=f"test-{cid}-{attempt}", target_id=cid, ability=ABILITY, kind=KIND,
                prompt=cid, answer="yes", choices=["yes", "no"], input_mode="choice")


class HeadlessApp(StudyPathRuntimeMixin):
    """Use the startup session and real dispatcher without mounting a native window."""
    _native_ui = object()

    def __init__(self, directory):
        self.store = StudyStore(directory, "UTC")
        try:
            self.learning_store = LearningStore(self.store)
            begin_course_session(self)
            arrangement = self.study_arrangement()
            if not arrangement.dispatcher.active():
                arrangement.choose_orientation(Orientation.BREADTH)
            study_goal.arm(self)
            practice_round.begin(self.store)
        except BaseException:
            self.store.close()
            raise

    def learning_preferences(self):
        return {"enabled": [KIND]}


class BreadthRecoveryTests(unittest.TestCase):
    def setUp(self):
        # The source-only build has no lesson pack. These invented IDs have no correction overlay.
        overlay = patch.object(material_review, "review_data", return_value={})
        overlay.start()
        self.addCleanup(overlay.stop)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.now = datetime.now(timezone.utc)
        self.app = None
        self.addCleanup(self.close)
        self.restart()

    def close(self):
        if self.app is not None:
            self.app.store.close()
            self.app = None

    def restart(self):
        # Drop the entire UI and connection. In particular, do not run the post-rating callback.
        self.close()
        self.app = HeadlessApp(self.directory)
        self.store = self.app.store
        self.learning = self.app.learning_store
        self.assertTrue(self.app.study_arrangement().dispatcher.active())
        return study_goal.current(self.store)

    def add(self, *ids):
        past = self.now - timedelta(hours=2)
        self.learning.enroll([dict(id=cid, family="word", abilities=[ABILITY], instruction={"name": cid})
                              for cid in ids], now=past)
        for cid in ids:
            self.learning.advance_instruction(cid, "bridge", now=past, skip_guide=True)
            self.learning.advance_instruction(cid, "check", now=past + timedelta(minutes=10))
        self.learning.append_questions([question(cid) for cid in ids], now=past + timedelta(minutes=20))

    def start(self, *ids):
        self.add(*ids)
        study_goal.open_card(self.app, question(ids[0]))
        goal = study_goal.current(self.store)
        self.assertEqual(goal.targets, {slot(cid) for cid in ids})
        self.assertEqual(goal.new_cards, (goal.targets, frozenset()))
        return goal

    def submit(self, cid):
        return self.learning.submit(question(cid)["id"], "yes", True, now=self.now)

    def grade(self, cid, rating=EASY, *, notify=True):
        self.submit(cid)
        event = self.learning.finalize(question(cid)["id"], rating, now=self.now)
        self.assertTrue(event["scheduled"])
        self.assertFalse(self.store._db.in_transaction)
        if notify:
            study_goal.rated(self.app, question(cid))
        return event

    def current(self, cid, when):
        return self.learning.current([KIND], now=when, only_contents={cid}, fair_new=True)

    def test_first_open_preserves_zero_answers_and_draft(self):
        goal = self.start("A", "B")
        self.learning.save_draft(question("A")["id"], {"answer": "y"})
        resumed = self.restart()
        self.assertIsNotNone(resumed)
        self.assertTrue(resumed.sitting_id)
        self.assertEqual(resumed.sitting_id, goal.sitting_id)
        self.assertEqual(resumed.totals(), (0, 2, 0))
        self.assertFalse(resumed.revisits)
        self.assertFalse(self.learning.history())
        self.assertEqual(self.current("A", self.now)["draft"]["answer"], "y")

    def test_first_submitted_answer_reopens_unrated_then_good_needs_revisit(self):
        self.start("A", "B")
        frozen = self.submit("A")
        self.restart()
        self.learning.append_questions([question("B")])
        head = self.current("A", self.now)
        self.assertEqual(head["result"], frozen)
        self.assertFalse(self.learning.history())
        study_goal.open_card(self.app, head["question"])
        event = self.learning.finalize(head["question"]["id"], GOOD, now=self.now)
        self.assertTrue(event["scheduled"])
        self.assertEqual(self.learning.get_unit(*slot("A"))["scheduler_state"]["state"], State.Learning.value)
        study_goal.rated(self.app, head["question"])
        resumed = self.restart()
        self.assertEqual(resumed.revisits, {slot("A")})
        self.assertEqual(resumed.totals(), (0, 2, 1))
        self.assertEqual([e["question_id"] for e in self.learning.history()], [question("A")["id"]])
        due = datetime.fromisoformat(event["due_at_utc"])
        self.learning.append_questions([question("A", 2), question("B")])
        self.assertEqual(self.current("A", due - timedelta(seconds=1))["type"], "waiting")
        self.assertEqual(self.current("A", due + timedelta(seconds=1))["question"]["id"], question("A", 2)["id"])

    def test_crash_between_finalize_and_rated_in_middle(self):
        self.start("A", "B", "C")
        self.grade("A")
        self.grade("B", GOOD, notify=False)
        resumed = self.restart()
        self.assertEqual(resumed.totals(), (1, 3, 2))
        self.assertEqual(resumed.completed, {slot("A")})
        self.assertEqual(resumed.revisits, {slot("B")})
        self.assertEqual(resumed.seen_order, [question(cid)["id"] for cid in ("A", "B")])
        self.assertEqual(len(self.learning.history()), 2)

    def test_crash_after_last_finalize_does_not_revive_old_sitting(self):
        self.start("A", "B")
        self.grade("A")
        self.grade("B", notify=False)
        self.assertIsNone(self.restart())
        self.assertEqual(len(self.learning.history()), 2)
        self.assertIsNone(practice_round.saved_sitting(self.store))
        self.add("C")
        study_goal.open_card(self.app, question("C"))
        new_goal = study_goal.current(self.store)
        self.assertEqual(new_goal.targets, {slot("C")})
        self.assertEqual(new_goal.new_cards, ({slot("C")}, frozenset()))
        self.assertEqual(new_goal.totals(), (0, 1, 0))

    def test_rollback_reverts_schedule_and_sitting_including_live_goal(self):
        self.start("A", "B", "C")
        self.grade("A")
        self.submit("B")
        before = practice_round.saved_sitting(self.store)
        original = self.learning._finalize_in_transaction
        staged = []

        def fail_after_writes(*args, **kwargs):
            original(*args, **kwargs)
            self.assertTrue(self.store._db.in_transaction)
            staged.append(practice_round.saved_sitting(self.store))
            raise RuntimeError("synthetic failure before commit")

        with patch.object(self.learning, "_finalize_in_transaction", side_effect=fail_after_writes):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure before commit"):
                self.learning.finalize(question("B")["id"], GOOD, now=self.now)
        self.assertEqual(study_goal.current(self.store).totals(), (1, 3, 1))
        self.assertEqual(practice_round.saved_sitting(self.store), before)
        self.assertEqual(self.restart().totals(), (1, 3, 1))
        self.assertEqual(len(self.learning.history()), 1)
        self.assertEqual(self.learning.get_unit(*slot("B"))["review_count"], 0)
        self.assertTrue(self.current("B", self.now)["result"])
        self.assertTrue(len(staged) == 1 and staged[0] and staged[0] != before,
                        "progress must be written inside the same transaction")

    def test_repeated_finalization_and_ui_notification_are_idempotent(self):
        self.start("A", "B")
        event = self.grade("A", GOOD)
        self.restart()
        previous = practice_round.saved_sitting(self.store)
        again = self.learning.finalize(question("A")["id"], EASY, now=self.now)
        self.assertEqual(again, event)
        for _ in range(2):
            study_goal.rated(self.app, question("A"))
        self.assertEqual(practice_round.saved_sitting(self.store), previous)
        resumed = self.restart()
        self.assertEqual(resumed.totals(), (0, 2, 1))
        self.assertEqual(resumed.revisits, {slot("A")})
        self.assertEqual(len(self.learning.history()), 1)
        self.assertEqual(self.learning.get_unit(*slot("A"))["review_count"], 1)

    def test_new_arrival_waits_for_next_sitting_after_repeated_startup(self):
        self.start("A", "B")
        self.grade("A", GOOD)
        resumed = self.restart()
        self.learning.append_questions([question("B")])
        self.add("C")
        study_goal.update_new_cards(self.app, resumed)
        self.assertIsNone(self.current("C", self.now))
        resumed = self.restart()
        self.assertEqual(resumed.targets, {slot("A"), slot("B")})
        self.assertEqual(resumed.new_cards, ({slot("A"), slot("B")}, {slot("C")}))
        self.assertEqual(resumed.revisits, {slot("A")})

    def home(self, due, resume=None):
        from kanamemory.arrangement.display import HomeRowsModel
        from kanamemory.arrangement.model import RouteFacts
        from kanamemory.home.display import compose
        from kanamemory.native_study_pages import home_page

        model = compose(rows=HomeRowsModel(breadth=True), focus=None, route=RouteFacts(),
                        no_new_content=True, route_id="main", route_title="主线", core=True,
                        has_work=False, ready=0, waiting=int(bool(due)), instruction=0,
                        blocked_content=0, blocked_material=0, blocked_input=0, blocked_kana=0,
                        next_section=None, others=(), orphans=0, libraries_page=False, word_count=0,
                        completed=0, total=0, added=0, partial=0, next_change_at=due, resume_label=resume)
        app = Mock(store=self.store, study_arrangement=self.app.study_arrangement)
        page = home_page(app, SimpleNamespace(native_model=model, native_checks=(), shared_count=0))
        page.actions["home.primary"]()
        app.continue_study_path.assert_called_once_with()
        return page

    def test_home_waiting_revisit_keeps_original_goal_after_two_groups_of_five(self):
        goal = self.start("A", "B")
        self.grade("A")
        due = datetime.fromisoformat(self.grade("B", GOOD)["due_at_utc"])
        for group in range(2):
            self.add(*(f"extra-{group}-{i}" for i in range(5)))
            study_goal.update_new_cards(self.app, goal)
            goal = self.restart()
            self.assertEqual(goal.totals(), (1, 2, 2))
            self.assertEqual(len(goal.new_cards[1]), 5 * (group + 1))
        saved = practice_round.saved_sitting(self.store)
        study_goal.disarm(self.app)
        page = self.home(due)
        self.assertEqual(page.body[0]["title"], "继续学习")
        self.assertEqual(page.dock[0]["text"], "继续学习")
        metrics = page.body[0]["children"][0]["children"]
        self.assertIn("本轮还剩 1 张 · 待回访 1 张", [m["text"] for m in metrics])
        self.assertTrue(any(m["text"].startswith("下次复习") for m in metrics))
        self.assertIsNone(study_goal.current(self.store))
        self.assertEqual(practice_round.saved_sitting(self.store), saved)

    def test_home_unrated_keeps_feedback_action_and_position(self):
        self.start("A")
        self.submit("A")
        goal = self.restart()
        page = self.home(None, "完成上次评价")
        self.assertEqual(page.dock[0]["text"], "完成上次评价")
        self.assertIn("本轮还剩 1 张", page.body[0]["children"][0]["children"][0]["text"])
        self.assertEqual(goal.totals(), (0, 1, 0))

    def test_ordinary_revisit_obeys_due_and_restarting_repeatedly_is_read_only(self):
        self.start("A", "B")
        event = self.grade("A", GOOD)
        due = datetime.fromisoformat(event["due_at_utc"])
        saved = practice_round.saved_sitting(self.store)
        for _ in range(2):
            resumed = self.restart()
            self.assertEqual(resumed.revisits, {slot("A")})
            self.learning.append_questions([question("A", 2), question("B")])
            self.assertEqual(self.current("A", due - timedelta(seconds=1))["type"], "waiting")
            for _ in range(2):
                head = self.current("A", due + timedelta(seconds=1))
                self.assertEqual(head["question"]["id"], question("A", 2)["id"])
            self.assertEqual(self.learning.history(), [event])
            self.assertEqual(practice_round.saved_sitting(self.store), saved)
        when = due + timedelta(seconds=1)
        self.learning.submit(head["question"]["id"], "yes", True, now=when)
        self.learning.finalize(head["question"]["id"], EASY, now=when)
        resumed = self.restart()
        self.assertEqual(resumed.totals(), (1, 2, 2))
        self.assertEqual(resumed.completed, {slot("A")})
        self.assertFalse(resumed.revisits)
        self.assertEqual(len(self.learning.history()), 2)

    def test_first_check_ties_keep_original_sequence_across_callback_and_restart(self):
        goal = self.start("A", "B", "Z", "R", "C")
        self.grade("A")
        self.grade("B", notify=False)
        before_callback = practice_round.saved_sitting(self.store)
        study_goal.rated(self.app, question("B"))
        self.assertEqual(practice_round.saved_sitting(self.store), before_callback)
        expected = goal.first_checks()
        self.assertEqual(expected, tuple(goal.first_units[slot(cid)] for cid in ("Z", "R", "C")))
        live = self.learning.current([KIND], now=self.now, first_checks=expected, fair_new=True)
        self.assertEqual(live["question"]["id"], question("Z")["id"])
        resumed = self.restart()
        self.learning.append_questions([question(cid) for cid in ("Z", "R", "C")])
        self.assertEqual(resumed.first_checks(), expected)
        next_head = self.learning.current([KIND], now=self.now, first_checks=resumed.first_checks(), fair_new=True)
        self.assertEqual(next_head["question"]["id"], live["question"]["id"])

    def test_clearing_progress_cannot_restore_a_removed_sitting(self):
        self.start("A", "B")
        self.grade("A")
        study_goal.disarm(self.app)
        self.store.clear_learning_data()
        resumed = self.restart()
        self.assertFalse(self.learning.history())
        self.assertIsNone(resumed)
        self.assertIsNone(practice_round.saved_sitting(self.store))
        self.add("C")
        self.assertEqual(self.current("C", self.now)["question"]["id"], question("C")["id"])

    def test_removing_last_pending_lesson_does_not_pin_old_targets(self):
        self.start("A", "B")
        self.grade("A")
        study_goal.disarm(self.app)
        self.remove_course("B")
        resumed = self.restart()
        self.assertIsNone(self.learning.get_unit(*slot("B")))
        self.assertEqual(len(self.learning.history()), 1)
        self.assertTrue(resumed is None or slot("B") not in resumed.targets)
        self.add("C")
        self.assertEqual(self.current("C", self.now)["question"]["id"], question("C")["id"])

    def test_rating_during_background_assembly_survives_restart(self):
        from concurrent.futures import Future
        from kanamemory.course_candidates import Candidates
        self.add("A", "B")
        # A is ready. An unpublished lesson keeps the native opening path asynchronous.
        practice_round.begin(self.store).candidates = Candidates(lessons={"B": Future()})
        study_goal.open_card(self.app, question("A"))
        event = self.grade("A", GOOD)
        self.restart()
        self.assertEqual(study_goal.opening_totals(self.store), (0, 1))
        self.learning.append_questions([question("A", 2), question("B")])
        head = self.current("B", self.now)
        self.assertIsNotNone(head)
        study_goal.open_card(self.app, head["question"])
        goal = study_goal.current(self.store)
        self.assertEqual(goal.totals(), (0, 2, 1))
        self.assertEqual(goal.revisits, {slot("A")})
        self.assertEqual(goal.new_cards, ({slot("A"), slot("B")}, frozenset()))
        due = datetime.fromisoformat(event["due_at_utc"])
        self.assertEqual(self.current("A", due + timedelta(seconds=1))["question"]["id"], question("A", 2)["id"])

    def test_live_variant_exchange_does_not_disable_the_next_atomic_checkpoint(self):
        from kanamemory.learning_replacement import LearningReplacementStore
        self.start("A", "B", "C")
        self.grade("A")
        replacements = LearningReplacementStore(self.learning)
        # Supply a synthetic retired template and a fresh variant. Keep the production
        # exchange, opportunity tracking, submission, grading and restart unmodified.
        with (patch("kanamemory.learning_questions.withdrawn_task", return_value=True),
              patch("kanamemory.learning_practice_policy.select_practice_plan",
                    return_value={"kind": KIND, "variant": 2}),
              patch("kanamemory.learning_questions.build_learning_question",
                    return_value=dict(question("B", 2), guided=False))):
            change = replacements.prepare_question(question("B")["id"], now=self.now, withdrawn=True)
            replacement = replacements.commit(change)["question"]
        self.learning.submit(replacement["id"], "yes", True, now=self.now)
        event = self.learning.finalize(replacement["id"], EASY, now=self.now)
        self.assertTrue(event["scheduled"])
        resumed = self.restart()
        self.assertEqual(resumed.completed, {slot("A"), slot("B")})
        self.assertEqual(resumed.seen_order, [question("A")["id"], replacement["id"]])

    def remove_course(self, cid):
        from types import SimpleNamespace
        no_routes = SimpleNamespace(entry_sections={}, route_set=lambda: SimpleNamespace(route_ids=lambda: ()))
        self.store.remove_study_path_entries(no_routes, [dict(id="entry-" + cid, kind="learning", content_id=cid)])

    def test_partial_removal_preserves_other_revisits_and_unrelated_ledger(self):
        self.start("A", "B", "C", "D")
        self.grade("A", GOOD)
        self.grade("B")
        self.grade("C")
        self.add("E", "F")
        study_goal.update_new_cards(self.app, study_goal.current(self.store))
        study_goal.disarm(self.app)
        self.remove_course("B")
        self.remove_course("E")
        resumed = self.restart()
        self.assertEqual(resumed.totals(), (1, 3, 2))
        self.assertEqual(resumed.seen_order, [question(cid)["id"] for cid in ("A", "C")])
        self.assertEqual(resumed.revisits, {slot("A")})
        self.assertEqual(resumed.completed, {slot("C")})
        self.assertEqual(resumed.new_cards, ({slot("A"), slot("C"), slot("D")}, {slot("F")}))
        self.assertNotIn(question("B")["id"], resumed.modes)
        self.assertNotIn(slot("B"), resumed.first_units)
        self.assertNotIn("B", resumed.recent)
        self.add("G")
        saved = practice_round.saved_sitting(self.store)
        self.remove_course("G")
        self.assertEqual(practice_round.saved_sitting(self.store), saved)

    def test_removal_and_reset_failure_roll_back_sitting_and_lessons(self):
        import sqlite3
        self.start("A", "B")
        self.grade("A")
        saved = practice_round.saved_sitting(self.store)
        self.store._db.execute("""CREATE TEMP TRIGGER keep_sitting BEFORE DELETE ON app_setting
            WHEN OLD.key='breadth.new_cards.v1' BEGIN SELECT RAISE(ABORT,'synthetic rollback'); END""")
        for attempt in (lambda: self.remove_course("B"), self.store.clear_learning_data):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "synthetic rollback"):
                attempt()
            self.assertFalse(self.store._db.in_transaction)
            self.assertEqual(practice_round.saved_sitting(self.store), saved)
            self.assertEqual(len(self.learning.history()), 1)
            self.assertIsNotNone(self.learning.get_unit(*slot("B")))
        self.assertEqual(self.restart().totals(), (1, 2, 1))

    def test_prune_opening_and_legacy_membership(self):
        self.add("A", "B", "C", "D")
        a = [question("A")["id"], list(slot("A"))]
        b = [question("B")["id"], list(slot("B"))]
        ledger = practice_round._NEW_LEDGER
        self.store.set_setting(ledger, {"opening": [a, b]})
        self.remove_course("A")
        self.assertEqual(self.store.get_setting(ledger), {"opening": [b]})
        self.remove_course("B")
        self.assertIsNone(self.store.get_setting(ledger))
        self.store.set_setting(ledger, {"members": [list(slot("C")), list(slot("D"))], "later": []})
        self.remove_course("C")
        self.assertEqual(self.store.get_setting(ledger), {"members": [list(slot("D"))], "later": []})



    def test_malformed_ledger_cannot_block_startup_or_suppress_eligible_cards(self):
        self.start("A", "B")
        self.grade("A")
        with self.store._db:
            self.store._db.execute("UPDATE app_setting SET value_json='{' WHERE key=?",
                                   (practice_round._NEW_LEDGER,))
        self.assertIsNone(self.restart())
        self.assertEqual(len(self.learning.history()), 1)
        self.learning.append_questions([question("B")])
        study_goal.open_card(self.app, question("B"))
        self.assertIn(slot("B"), study_goal.current(self.store).new_cards[0])
        self.assertIsNotNone(self.restart())

    def test_invalid_digest_does_not_carry_forward_membership(self):
        self.start("A", "B")
        saved = practice_round.saved_sitting(self.store)
        saved["sitting"]["digest"] = "not-the-original-digest"
        saved["members"] = [["stale", ABILITY]]
        self.store.set_setting(practice_round._NEW_LEDGER, saved)
        self.assertIsNone(self.restart())
        self.learning.append_questions([question("A"), question("B")])
        study_goal.open_card(self.app, question("A"))
        self.assertEqual(study_goal.current(self.store).new_cards, ({slot("A"), slot("B")}, set()))
        self.assertEqual(self.restart().targets, {slot("A"), slot("B")})

    def test_async_opening_retains_surviving_new_members_after_removal(self):
        from concurrent.futures import Future
        from kanamemory.course_candidates import Candidates
        self.add("A", "B", "C")
        practice_round.begin(self.store).candidates = Candidates(lessons={"C": Future()})
        for cid in ("A", "B"):
            study_goal.open_card(self.app, question(cid))
            self.grade(cid, GOOD)
        self.remove_course("A")
        self.restart()
        self.learning.append_questions([question("B", 2), question("C")])
        study_goal.open_card(self.app, question("C"))
        goal = study_goal.current(self.store)
        self.assertEqual(goal.revisits, {slot("B")})
        self.assertEqual(goal.new_cards, ({slot("B"), slot("C")}, set()))
        self.assertEqual(goal.totals(), (0, 2, 1))


    def test_async_submission_before_cold_start_is_still_a_first_check(self):
        from concurrent.futures import Future
        from kanamemory.course_candidates import Candidates
        self.add("A", "B")
        practice_round.begin(self.store).candidates = Candidates(lessons={"B": Future()})
        study_goal.open_card(self.app, question("A"))
        self.submit("A")
        self.restart()
        self.learning.append_questions([question("B")])
        head = self.current("A", self.now)
        self.assertTrue(head["result"])
        study_goal.open_card(self.app, head["question"])
        event = self.learning.finalize(question("A")["id"], GOOD, now=self.now)
        resumed = self.restart()
        self.assertEqual(resumed.new_cards, ({slot("A"), slot("B")}, set()))
        self.assertEqual(resumed.revisits, {slot("A")})
        self.assertEqual(resumed.totals(), (0, 2, 1))
        self.learning.append_questions([question("A", 2), question("B")])
        due = datetime.fromisoformat(event["due_at_utc"])
        self.assertEqual(self.current("A", due)["question"]["id"], question("A", 2)["id"])


    def test_invalid_async_opening_cannot_invent_an_unscheduled_target(self):
        self.add("A", "B")
        self.store.set_setting(practice_round._NEW_LEDGER, {
            "opening": [["not-committed", ["missing", ABILITY]]], "fresh": [["missing", ABILITY]]})
        self.restart()
        self.learning.append_questions([question("A"), question("B")])
        study_goal.open_card(self.app, question("A"))
        self.assertEqual(self.restart().targets, {slot("A"), slot("B")})

    def test_unseen_ability_cannot_mask_a_due_step_for_the_same_lesson(self):
        from kanamemory.arrangement.sources.candidates import DispatchCandidates, LaneHead
        past = self.now - timedelta(hours=2)
        kinds = [KIND, "vocab_reading"]
        self.app.learning_preferences = lambda: {"enabled": kinds}
        self.learning.enroll([dict(id="A", family="word", abilities=[ABILITY, "reading"],
                                   instruction={"name": "A"})], now=past)
        self.learning.advance_instruction("A", "bridge", now=past, skip_guide=True)
        self.learning.advance_instruction("A", "check", now=past + timedelta(minutes=10))
        peer = dict(question("A"), id="A-reading", kind=kinds[1], ability="reading")
        self.learning.append_questions([peer, question("A")], now=past + timedelta(minutes=20))
        study_goal.open_card(self.app, question("A"))
        event = self.grade("A", GOOD, notify=False)
        due = datetime.fromisoformat(event["due_at_utc"])
        goal = self.restart()
        self.assertEqual(goal.revisits, {slot("A")})
        self.assertIn(("A", "reading"), goal.targets)
        self.learning.append_questions([peer, question("A", 2)])
        for seconds in (-1, 0, 1):
            now = due + timedelta(seconds=seconds)
            with self.learning.read_operation(now=now) as read:
                def ordinary():
                    return self.learning.current(kinds, now=now, only_contents={"A"},
                                                 fair_new=True, projection=read)
                head = ordinary()
                self.assertEqual(head["question"]["id"], "A-reading")
                candidates = DispatchCandidates(self.store, self.learning, pending=None, kana=None,
                    course=LaneHead(head, head["dispatch_priority"]), enabled_kinds=kinds,
                    kana_kinds=(), now=now, projection=read)
                actual = self.app.study_arrangement().dispatcher.round_revisit(candidates, goal.revisits)
                if seconds < 0:
                    self.assertIsNone(actual)
                else:
                    self.assertEqual(actual["question"]["id"], question("A", 2)["id"])
                self.assertEqual(ordinary(), head)
                self.assertEqual(self.learning.history(), [event])


class LimitedBreadthRecoveryTests(BreadthRecoveryTests):
    """Exercise the same cold starts through the user-visible listen/read trial."""
    def setUp(self):
        super().setUp()
        from kanamemory.learning.service import LearningViewService
        LearningViewService(self.store, self.learning).set_listen_read(True)

    def test_legacy_membership_keeps_later_cards_separate_without_inventing_grades(self):
        self.store.set_setting(practice_round._NEW_LEDGER, {
            "members": [list(slot("A")), list(slot("B"))], "later": [list(slot("C"))]})
        self.assertIsNone(self.restart())
        self.add("A", "B", "C")
        study_goal.open_card(self.app, question("A"))
        resumed = self.restart()
        self.assertEqual(resumed.new_cards, ({slot("A"), slot("B")}, {slot("C")}))
        self.assertEqual(resumed.targets, {slot("A"), slot("B")})
        self.assertEqual(resumed.totals(), (0, 2, 0))
        self.assertFalse(self.learning.history())

    def test_cold_trial_compares_only_current_eligible_snapshots_without_writing(self):
        today = self.now
        self.now -= timedelta(days=90)
        self.start("A", "B")
        self.grade("A")
        self.grade("B", notify=False)
        self.now = today
        self.assertIsNone(self.restart())
        self.learning.append_questions([question(cid, 2) for cid in ("A", "B")])
        study_goal.open_card(self.app, question("A", 2))
        saved = practice_round.saved_sitting(self.store)
        history = self.learning.history()
        for attempt, heard in enumerate(("B", "A"), start=3):
            resumed = self.restart()
            self.learning.append_questions([dict(question(cid, attempt), requires_audio=(cid == heard))
                                            for cid in ("A", "B")])
            head = self.learning.current([KIND], now=today, fair_new=True)
            self.assertEqual(head["question"]["id"], question(heard, attempt)["id"])
            self.assertEqual(head["bridge_reason"], "unseen_listening")
            self.assertFalse(resumed.window.skipped)
            self.assertEqual(practice_round.saved_sitting(self.store), saved)
            self.assertEqual(self.learning.history(), history)

    def test_shadow_still_cannot_create_a_sitting_or_restore_an_existing_one(self):
        from kanamemory.bridge_dispatch import SETTING
        self.store.set_setting(SETTING, "shadow")
        goal = self.start("A", "B")
        self.assertEqual(goal.window.policy, "shadow")
        self.assertIsNone(practice_round.saved_sitting(self.store))
        old = dict(members=[list(key) for key in goal.targets], later=[],
                   sitting=study_goal._pack_goal(goal, goal.new_cards))
        self.store.set_setting(practice_round._NEW_LEDGER, old)
        self.assertIsNone(self.restart())
        self.assertEqual(practice_round.saved_sitting(self.store), old)

    def test_shadow_open_refresh_and_finish_preserve_a_real_sitting(self):
        from kanamemory.bridge_dispatch import SETTING
        goal = self.start("A", "B")
        self.grade("A", GOOD)
        self.add("C")
        study_goal.update_new_cards(self.app, goal)
        original = practice_round.saved_sitting(self.store)
        self.assertEqual(goal.revisits, {slot("A")})
        self.assertEqual(goal.new_cards[1], {slot("C")})
        self.store.set_setting(SETTING, "shadow")
        self.assertIsNone(self.restart())
        self.learning.append_questions([question("A", 2), question("B"), question("C")])
        study_goal.open_card(self.app, question("B"))
        preview = study_goal.current(self.store)
        self.assertEqual(preview.window.policy, "shadow")
        self.assertEqual(practice_round.saved_sitting(self.store), original)
        study_goal.update_new_cards(self.app, preview)
        self.assertEqual(practice_round.saved_sitting(self.store), original)
        self.app.screen = Mock()
        self.app.leave_learning = Mock()
        self.app._page_token = object()
        with patch("kanamemory.study_goal_ui.goal_rows", return_value=[]):
            study_goal._finish(self.app, preview.totals(), False)
        self.assertEqual(practice_round.saved_sitting(self.store), original)
        self.store.set_setting(SETTING, "off")
        restored = self.restart()
        self.assertEqual(restored.new_cards, goal.new_cards)
        self.assertEqual(restored.revisits, goal.revisits)
        self.assertEqual(restored.totals(), goal.totals())

    def test_normal_progress_survives_switches_but_trial_evidence_stays_in_memory(self):
        from kanamemory.learning.service import LearningViewService

        goal = self.start("A", "B")
        self.assertEqual(goal.window.policy, "limited")
        goal.window.skipped[slot("B")] = 2
        goal.window.evidence[slot("B")] = ["trial-only"]
        event = self.grade("A", GOOD, notify=False)
        saved = practice_round.saved_sitting(self.store)
        self.assertIsNotNone(saved)
        self.assertNotIn("trial-only", saved["sitting"]["data"])
        self.assertNotIn("skipped", saved["sitting"]["data"])
        LearningViewService(self.store, self.learning).set_listen_read(False)
        resumed = self.restart()
        self.assertIsNone(resumed.window)
        self.assertEqual(resumed.revisits, {slot("A")})
        LearningViewService(self.store, self.learning).set_listen_read(True)
        resumed = self.restart()
        self.assertEqual(resumed.window.policy, "limited")
        self.assertFalse(resumed.window.evidence or resumed.window.skipped)
        self.assertEqual(resumed.totals(), (0, 2, 1))
        self.assertEqual(practice_round.saved_sitting(self.store), saved)
        self.assertEqual(self.learning.history(), [event])

    def test_failed_commit_cannot_change_live_trial_or_spend_waits(self):
        goal = self.start("A", "B")
        goal.window.offered[slot("A")] = (slot("B"),)
        saved = practice_round.saved_sitting(self.store)
        self.submit("A")
        original = self.learning._finalize_in_transaction

        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("rollback")

        with patch.object(self.learning, "_finalize_in_transaction", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                self.learning.finalize(question("A")["id"], EASY, now=self.now)
        self.assertEqual(goal.window.offered, {slot("A"): (slot("B"),)})
        self.assertEqual(goal.window.skipped, {})
        self.assertEqual(practice_round.saved_sitting(self.store), saved)
        self.assertFalse(self.learning.history())
        self.learning.finalize(question("A")["id"], EASY, now=self.now)
        study_goal.rated(self.app, question("A"))
        self.assertEqual(goal.window.skipped, {slot("B"): 1})
        self.assertEqual(self.restart().totals(), (1, 2, 1))


if __name__ == "__main__":
    unittest.main()
