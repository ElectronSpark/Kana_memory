"""Synthetic listening reorder submissions with overlapping block text."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.bridge_tasks import grade


class BridgeReorderTests(unittest.TestCase):
    question = dict(input_mode="reorder", choices=["A", "AA", "AAA", "B"],
                    accepted_answers=["AAAAAAB", "BAAAAAA"], feedback="review")

    def check_result(self, answer, status, correct, scorable):
        result = grade(self.question, answer)
        self.assertEqual(result["status"], status)
        self.assertIs(result["correct"], correct)
        self.assertIs(result["scorable"], scorable)

    def test_same_text_cannot_hide_substituted_or_split_blocks(self):
        for answer in (["AA", "AA", "AA", "B"], ("B", "AAA", "A", "A", "A"),
                       ["AAAAAA", "B"], ["A", [], "AAA", "B"]):
            with self.subTest(answer=answer):
                self.check_result(answer, "invalid", None, False)

    def test_approved_orders_and_joined_clients(self):
        for answer in (["A", "AA", "AAA", "B"], ("B", "A", "AA", "AAA"),
                       "AAAAAAB", "BAAAAAA"):
            with self.subTest(answer=answer):
                self.check_result(answer, "correct", True, True)

    def test_joined_answer_must_preserve_blocks_with_shared_prefixes(self):
        self.question = dict(self.question, choices=["A", "AB", "C"],
                             accepted_answers=["ABCA"])
        # ABCA needs AB first. ACBA has the same letters but splits AB.
        for answer, status, correct, scorable in (
                ("ABCA", "correct", True, True),
                ("AABC", "incorrect", False, True),
                ("ACBA", "invalid", None, False)):
            with self.subTest(answer=answer):
                self.check_result(answer, status, correct, scorable)

    def test_repeated_blocks_must_match_the_given_counts(self):
        self.question = dict(self.question, choices=["A", "A", "AA", "B"],
                             accepted_answers=["AAAAB"])
        self.check_result(["A", "AA", "A", "B"], "correct", True, True)
        self.check_result(["AA", "AA", "B"], "invalid", None, False)

    def test_unapproved_order_is_scorable_and_empty_is_unscored(self):
        self.check_result(["A", "B", "AAA", "AA"], "incorrect", False, True)
        self.check_result([], "empty", None, False)
        self.check_result("AAAB", "invalid", None, False)


if __name__ == "__main__":
    unittest.main()
