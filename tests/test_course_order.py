"""Synthetic course candidates, independent of lesson packs and device state."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import study_goal
from kanamemory.practice_round import _NEW_LEDGER


def row(cid):
    return dict(content_id=cid, ability="reading", question_id="q-" + cid,
                result_json=None, draft_json=None, instruction_ready=True)


class CourseOrderTests(unittest.TestCase):
    def test_day0_selection_rechecked_after_queue_preparation(self):
        from kanamemory.arrangement.model import Orientation
        from kanamemory.arrangement.settings import ORIENTATION_KEY, orientation_value
        from kanamemory.course_runtime import Ask, Teach, decide_course

        for mode in Orientation:
            for change in ("prerequisite", "blocked", "disabled", "unavailable", "typing",
                           "missing", "superseded", "answered", "valid"):
                with self.subTest(mode=mode, change=change):
                    settings = {ORIENTATION_KEY: orientation_value(mode)}
                    q = dict(id="q-new", target_id="new", kind="choice", status="pending",
                             day0_practice=True, draft={})
                    selected = dict(type="question", content={"id": "new"}, question=q,
                                    day0_practice=True, draft={}, result=None)
                    fresh = dict(q, draft={"answer": "partial"})
                    if change == "typing":
                        fresh["input_mode"] = "text"
                    elif change == "superseded":
                        fresh["status"] = "superseded"
                    elif change == "answered":
                        fresh["result"] = {"correct": True}
                    fallback = dict(type="instruction", content={"id": "other"})
                    store = SimpleNamespace(
                        ensure_prerequisites=lambda: None,
                        get_question=lambda qid, **kwargs: None if change == "missing" else fresh,
                        non_typing_only=lambda: change == "typing",
                        availability=lambda: SimpleNamespace(
                            unavailable_ids={"new"} if change == "unavailable" else set()),
                        content_question_blocked=lambda item, question: change == "blocked",
                        prerequisite_status=lambda cid, scope=None: {"blocked": change == "prerequisite"},
                        current=Mock(return_value=fallback))
                    app = SimpleNamespace(
                        store=SimpleNamespace(get_setting=settings.get), learning_store=store,
                        learning_preferences=lambda: {"enabled": ["other" if change == "disabled" else "choice"]},
                        _queue_missing_learning_questions=lambda: None, route_intro_batch=lambda *_: False)
                    step = decide_course(app, restart_finished=False, selected_current=selected,
                                         projection=object())
                    if change == "valid":
                        self.assertIsInstance(step, Ask)
                        self.assertEqual(step.current["draft"], fresh["draft"])
                        store.current.assert_not_called()
                    else:
                        self.assertEqual(step, Teach(fallback["content"]))
                        store.current.assert_called_once()
                        self.assertIsNone(store.current.call_args.kwargs.get("projection"))

    def setUp(self):
        self.rows = [row("old"), row("new")]
        self.first = ("new", "reading")
        self.goal = study_goal.Goal(
            frozenset({("old", "reading"), self.first}),
            modes={"q-old": "choice", "q-new": "text"},
            first_units={self.first: "unit-new"}, last="choice", streak=3)

    def test_due_at_opening_preserves_explicit_choice(self):
        for tier in (2, 3):
            priorities = (None, (tier, 100))
            self.assertTrue(study_goal.opening_review({}, *priorities))
            self.assertTrue(study_goal.opening_review(None, *reversed(priorities)))
            self.assertFalse(study_goal.opening_review({}, *priorities, intent={"selected_entry_id": None}))
        self.assertFalse(study_goal.opening_review({}, None, (4, 100)))

    def test_weak_review_wins_before_operation_change(self):
        for weak in ("old", "new"):
            def rank(r):
                focus = "weak" if r["content_id"] == weak else "recovering"
                return study_goal.review_rank(90, 100, focus)

            ranked = self.goal.order(self.rows, lambda r: 3, review_rank=rank)
            chosen = next(iter(ranked))
            head = dict(question={"id": chosen["question_id"]}, dispatch_priority=(3, 90))
            self.assertEqual(study_goal.review_selection(head, False), ("q-" + weak, "depth_review"))
            self.assertEqual(study_goal.review_selection(head, True), ("q-" + weak, "breadth_review"))

    def test_first_check_cannot_displace_protected_or_pending_review(self):
        self.goal.seen.update(["a", "b"])
        new = dict(type="question", question=dict(id="q-new", target_id="new", ability="reading"))
        old = dict(type="question", question=dict(id="q-old", target_id="old", ability="reading"))
        calls = []

        def probe(enabled, **kwargs):
            calls.append(kwargs["first_checks"])
            return new

        app = SimpleNamespace(store=SimpleNamespace(_study_goal=self.goal),
                              learning_preferences=lambda: {"enabled": ["choice"]},
                              learning_store=SimpleNamespace(current=probe))

        def peer(head):
            return study_goal.check_peer(app, head, None, None, ())

        for flags in (dict(bridge_reason="wait"), dict(word_focus="weak"), dict(backlog_review=True)):
            self.assertIsNone(peer(dict(old, **flags)))
        self.goal.revisits.add(("old", "reading"))
        self.assertIsNone(peer(old))
        self.assertFalse(calls)
        self.goal.revisits.clear()
        self.assertEqual(peer(old)["question"]["id"], "q-new")
        self.assertEqual(calls, [("unit-new",)])

    def test_resume_boundary_stays_first(self):
        self.rows[0]["draft_json"] = '{"answer":"partial"}'
        ordered = self.goal.order(self.rows, lambda r: 3, review_rank=lambda r: (0, 0))
        self.assertEqual(list(ordered), self.rows)

    def test_revisit_survives_checkpoint_and_duplicate_answer(self):
        q = dict(id="q-new", target_id="new", ability="reading")
        self.goal.complete(q, pending_step=True)
        cards = ({self.first}, set())
        record = dict(sitting=study_goal._pack_goal(self.goal, cards), members=[self.first], later=[])
        store = SimpleNamespace(get_setting={_NEW_LEDGER: record}.get)
        app = SimpleNamespace(store=store, study_arrangement=lambda: SimpleNamespace(
            dispatcher=SimpleNamespace(active=lambda: True)))
        restored = study_goal._restore_goal(app)
        restored.complete(q)
        self.assertEqual(len(restored.targets), 2)  # One new objective and one review buffer.
        self.assertEqual(restored.totals(), (0, 1, 1))
        self.assertEqual(restored.revisits, {self.first})
        restored.complete(dict(q, id="q-retry"))
        self.assertEqual(restored.totals(), (1, 1, 2))
        self.assertTrue(restored.done)
        self.assertFalse(restored.revisits)


class OperationGroupTests(unittest.TestCase):
    def setUp(self):
        from kanamemory.course_operation_group import CourseOperationGroup, Review
        self.group = CourseOperationGroup()
        self.head = Review("q-B", "B", "word_reading", "word", 100)
        self.peers = [Review("q-" + cid, cid, "choice", "word", 100) for cid in "ACDE"]

    def finish(self, candidate, anchor):
        self.group.show(candidate, anchor.question_id)
        self.group.complete(candidate.question_id)

    def test_three_choices_return_to_displaced_head_before_a_fourth(self):
        first, *alternatives = self.peers
        self.finish(first, first)
        for candidate in alternatives[:2]:
            preference = self.group.prefer(self.head, None)
            self.assertTrue(preference.comparable(candidate) and preference.accepts(candidate))
            self.finish(candidate, self.head)
        self.assertIsNone(self.group.prefer(self.head, None))
        self.assertEqual(self.group.deferred, {"q-B": 2})

    def test_deferral_budget_survives_interruptions_without_counting_resume_twice(self):
        from kanamemory.course_operation_group import Review
        for first, candidate in zip(self.peers[::2], self.peers[1::2]):
            self.finish(first, first)
            self.assertIsNotNone(self.group.prefer(self.head, None))
            self.group.show(candidate, self.head.question_id)
            self.group.interrupt(keep_pending=True)
            self.assertEqual(self.group.prefer(self.head, None).resume, candidate)
            self.finish(candidate, self.head)
            self.group.interrupt()
        last = Review("q-F", "F", "choice", "word", 100)
        self.finish(last, last)
        self.assertEqual(self.group.deferred, {"q-B": 2})
        self.assertIsNone(self.group.prefer(self.head, None))

    def test_natural_same_operation_does_not_move_or_block_an_only_choice(self):
        for candidate in self.peers:
            self.assertIsNone(self.group.prefer(candidate, None))
            self.finish(candidate, candidate)
        self.assertFalse(self.group.deferred)

    def test_higher_priority_interrupts_an_active_preference(self):
        from kanamemory.course_operation_group import review
        self.finish(self.peers[0], self.peers[0])
        self.assertIsNotNone(self.group.prefer(self.head, None))
        urgent = dict(type="question", dispatch_priority=(2, 100), content={},
                      question={"id": "q-urgent"})
        self.assertIsNone(self.group.prefer(review(urgent), None))
        self.assertIsNone(self.group.prefer(self.head, None))
        self.assertFalse(self.group.deferred)
