"""Compete a real, restarted FSRS step with a later first ability check."""
from datetime import datetime, timedelta
import unittest

import test_breadth_recovery as recovery
from kanamemory.arrangement.sources.candidates import DispatchCandidates, LaneHead


class RevisitPriority(unittest.TestCase):
    def setUp(self):
        h = self.h = recovery.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.start("A", "B")
        first = h.grade("A", recovery.GOOD, notify=False)
        self.due = datetime.fromisoformat(first["due_at_utc"])
        self.goal = h.restart()
        h.learning.append_questions([recovery.question("A", 2), recovery.question("B")])
        self.peer = h.current("B", self.due)
        self.assertEqual(self.goal.revisits, {recovery.slot("A")})
        self.assertEqual(self.peer["question"]["id"], recovery.question("B")["id"])

    def next_revisit(self, seconds, tier, **options):
        h = self.h
        now = self.due + timedelta(seconds=seconds)
        peer = dict(self.peer, content=dict(self.peer["content"], stage="done"))
        source = DispatchCandidates(h.store, h.learning, pending=None, kana=None,
            course=LaneHead(peer, (tier, 0)), enabled_kinds=[recovery.KIND],
            kana_kinds=(), now=now, **options)
        self.assertTrue(source.review_candidates())
        return h.app.study_arrangement().dispatcher.round_revisit(source, self.goal.revisits)

    def test_first_check_of_another_ability_is_not_a_due_review(self):
        self.assertIsNone(self.next_revisit(-1, 4))
        for seconds in (0, 1):
            step = self.next_revisit(seconds, 4)
            self.assertIsNotNone(step)
            self.assertEqual(step["question"]["id"], recovery.question("A", 2)["id"])
        self.assertEqual(len(self.h.learning.history()), 1)

    def test_regular_review_buffers_only_until_short_step_is_ready(self):
        self.assertIsNone(self.next_revisit(-1, 3))
        self.assertEqual(self.next_revisit(0, 3)["question"]["id"], recovery.question("A", 2)["id"])

    def test_filters_still_apply_after_restart(self):
        self.assertIsNone(self.next_revisit(1, 4, scope_contents={"B"}))

    def test_skipping_teaching_does_not_suspend_an_earned_review(self):
        for skip in ({"A"}, {("A", "reading")}):
            self.assertIsNone(self.next_revisit(-1, 4, skipped=skip))
            self.assertEqual(self.next_revisit(0, 4, skipped=skip)["question"]["id"],
                             recovery.question("A", 2)["id"])
            self.assertIsNone(self.next_revisit(1, 4, skipped=skip, scope_contents={"B"}))
