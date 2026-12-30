"""Synthetic first-check evidence for breadth prerequisites."""
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.learning_dependencies import TaughtRule
from kanamemory.study_queries import StudyQueries


class PrerequisiteWithdrawalTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE learning_content(content_id);
            CREATE TABLE learning_unit(unit_id, content_id, ability);
            INSERT INTO learning_unit VALUES ('u', 'a', 'reading'), ('v', 'b', 'reading');
            CREATE TABLE learning_event(event_id, unit_id, role, outcome, assisted, rating, result_json);
            INSERT INTO learning_event VALUES ('one', 'u', 'unresolved', 'unresolved', 0, NULL, '{}');
        """)
        self.queries = StudyQueries(self.db)
        learning = SimpleNamespace(store=object(), queries=self.queries)
        self.rule = TaughtRule(learning)
        self.rule._read = lambda: True

    def test_wrong_first_rating_can_release_without_independent_credit(self):
        self.db.execute("DELETE FROM learning_event")
        self.assertFalse(self.rule.met(dict(id="a", stage="check")))
        self.db.execute("INSERT INTO learning_event VALUES ('rated', 'u', 'primary', 'incorrect', 0, 1, '{}')")
        self.assertTrue(self.rule.met(dict(id="a", stage="done")))
        self.assertEqual(list(self.queries.independent_prerequisite_rows()), [])

    def test_withdrawal_removes_only_attempt_and_does_not_grant_success(self):
        item = dict(id="a", stage="check")
        self.assertTrue(self.rule.met(item))  # Legacy database without the ledger.
        self.db.executescript("""
            CREATE TABLE evidence_meta(key, value);
            CREATE TABLE learning_evidence(event_id TEXT PRIMARY KEY, retracted INTEGER);
            INSERT INTO learning_evidence VALUES ('course:one', 0);
        """)
        self.assertTrue(self.rule.met(item))
        self.assertEqual(list(self.queries.independent_prerequisite_rows()), [])
        self.db.execute("UPDATE learning_evidence SET retracted=1")
        self.assertFalse(self.rule.met(item))
        self.assertFalse(self.rule.met(dict(item, stage="bridge")))
        self.db.execute("INSERT INTO learning_event VALUES ('two', 'v', 'unresolved', 'unresolved', 0, NULL, '{}')")
        self.assertFalse(self.rule.met(item))
        self.db.execute("INSERT INTO learning_event VALUES ('three', 'u', 'unresolved', 'unresolved', 0, NULL, '{}')")
        self.assertTrue(self.rule.met(item))  # Older attempt without a matching ledger row.


if __name__ == "__main__":
    unittest.main()
