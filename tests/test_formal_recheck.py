"""Synthetic revision decisions and enrollment, with no learner files."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.content_history import PREFIX, formal_recheck_targets


class FormalRecheckTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE app_setting(key TEXT PRIMARY KEY, value_json TEXT);
            CREATE TABLE learning_content(content_id TEXT, family TEXT);
            CREATE TABLE learning_unit(content_id TEXT, ability TEXT, suspended INTEGER);
            INSERT INTO learning_content VALUES ('w','word');
            INSERT INTO learning_unit VALUES ('w','reading',1), ('w','understanding',0);
        """)

    def add(self, locator="learning_event:a", ability="reading", verdict="invalid"):
        decision = {"content_event_id": "revision", "verdict": verdict,
                    "candidate": {"locator": locator, "target_id": "w", "ability": ability}}
        self.db.execute("INSERT INTO app_setting VALUES (?,?)", (PREFIX + locator, json.dumps(decision)))

    def targets(self):
        return formal_recheck_targets(self.db, "revision")

    def test_unrelated_active_unit_cannot_replace_suspended_or_missing_ability(self):
        self.add()
        self.add("learning_event:b", "listening", "ambiguous")
        self.assertEqual(self.targets(), [])
        self.db.execute("UPDATE learning_unit SET suspended=0 WHERE ability='reading'")
        self.assertEqual(self.targets(), ["w"])

    def test_invalid_identity_does_not_enable_recheck(self):
        self.add("learningXevent:a", "understanding")
        self.add("review_event:", "understanding")
        self.add("learning_event:b", None)
        self.assertEqual(self.targets(), [])

    def test_legacy_empty_ability_and_repeated_matches_are_read_only(self):
        self.add("review_event:a", "")
        self.assertEqual(self.targets(), ["w"])
        self.add("learning_event:b", "understanding", "ambiguous")
        before = self.db.total_changes
        self.assertEqual(self.targets(), ["w"])
        self.assertEqual(self.targets(), ["w"])
        self.assertEqual(formal_recheck_targets(self.db, "other"), [])
        self.assertEqual(self.db.total_changes, before)
