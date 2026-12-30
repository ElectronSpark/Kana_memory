"""Synthetic session and receipt rows for history cleanup."""
import json
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.record_management import CleanupOptions, clean_history, preview_cleanup


class SessionCleanupTests(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE app_setting(key TEXT PRIMARY KEY, value_json TEXT);
            CREATE TABLE study_session(session_id TEXT PRIMARY KEY, started_at_utc TEXT);
            CREATE TABLE session_checkpoint(session_id TEXT);
            CREATE TABLE session_question(session_id TEXT, question_index INTEGER, snapshot_json TEXT);
            CREATE TABLE session_answer(session_id TEXT, question_index INTEGER);
            CREATE TABLE word_spelling_attempt(session_id TEXT, question_index INTEGER);
            CREATE TABLE review_event(session_id TEXT);
        """)
        self.clock = dict(now=datetime(2026, 6, 4, tzinfo=timezone.utc),
                          tz=timezone(timedelta(hours=9)))

    def session(self, sid, stamp, answered=False):
        with self.db as db:
            db.execute("INSERT INTO study_session VALUES (?, '2026-06-01T14:30:00Z')", (sid,))
            db.execute("INSERT INTO session_question VALUES (?, 0, '{}')", (sid,))
            if answered:
                db.execute("INSERT INTO session_answer VALUES (?, 0)", (sid,))
                db.execute("INSERT INTO session_question VALUES (?, 1, '{}')", (sid,))
            data = {"before": {"session_id": sid}, "archived_at_utc": stamp}
            db.execute("INSERT INTO app_setting VALUES (?, ?)",
                       ("practice_archive_v1:native:" + sid, json.dumps(data)))

    def options(self, archives=True):
        return CleanupOptions(preset="before_date", cutoff_date="2026-06-02",
                              archived_practice=archives, old_queue=True,
                              evidence_history=False, course_history=False)

    def snapshot(self):
        return list(self.db.iterdump())

    def test_local_midnight_protects_receipt_and_its_questions(self):
        for answered in (False, True):
            self.session(f"old{answered}", "2026-06-01T14:59:59Z", answered)
            self.session(f"keep{answered}", "2026-06-01T15:00:00Z", answered)
        before = self.snapshot()
        preview = preview_cleanup(self.db, self.options(), **self.clock)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(preview["counts"]["archived_receipts"], 2)
        result = clean_history(SimpleNamespace(), self.db, self.options(), **self.clock)
        self.assertEqual(result["counts"], preview["counts"])
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM app_setting ORDER BY key")],
                         ["practice_archive_v1:native:keepFalse", "practice_archive_v1:native:keepTrue"])
        rows = self.db.execute("SELECT session_id, question_index FROM session_question ORDER BY 1, 2")
        self.assertEqual(list(map(tuple, rows)),
                         [("keepFalse", 0), ("keepTrue", 0), ("keepTrue", 1), ("oldTrue", 0)])

    def test_queue_only_keeps_archive_dependencies(self):
        self.session("empty", "2026-06-01T14:59:59Z")
        self.session("partial", "2026-06-01T14:59:59Z", True)
        before = self.snapshot()
        result = clean_history(SimpleNamespace(), self.db, self.options(False), **self.clock)
        self.assertEqual(before, self.snapshot())
        self.assertFalse(result["cleaned"])

    def test_cancel_after_deletion_rolls_back(self):
        self.session("old", "2026-06-01T14:59:59Z")
        before = self.snapshot()

        def cancel():
            if not self.db.execute("SELECT 1 FROM app_setting").fetchone():
                raise RuntimeError("cancelled")

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            clean_history(SimpleNamespace(), self.db, self.options(), cancel_check=cancel, **self.clock)
        self.assertEqual(before, self.snapshot())

    def test_old_prefix_and_new_native_receipt_share_session(self):
        self.session("shared", "2026-06-01T15:00:01Z", True)
        prefix = {"session_id": "shared", "archived_at_utc": "2026-06-01T14:59:59Z"}
        with self.db:
            self.db.execute("INSERT INTO app_setting VALUES ('practice_archive_v1:prefix:shared', ?)",
                            (json.dumps(prefix),))
        clean_history(SimpleNamespace(), self.db, self.options(), **self.clock)
        self.assertEqual([r[0] for r in self.db.execute("SELECT key FROM app_setting")],
                         ["practice_archive_v1:native:shared"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM session_question").fetchone()[0], 2)

    def test_failed_session_delete_rolls_back_receipt_and_questions(self):
        self.session("old", "2026-06-01T14:59:59Z")
        self.db.execute("""CREATE TRIGGER fail BEFORE DELETE ON study_session
                           BEGIN SELECT RAISE(ABORT, 'failed delete'); END""")
        before = self.snapshot()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "failed delete"):
            clean_history(SimpleNamespace(), self.db, self.options(), **self.clock)
        self.assertEqual(before, self.snapshot())
