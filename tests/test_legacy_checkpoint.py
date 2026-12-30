"""Synthetic legacy SQLite sessions only."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, contextmanager

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import record_schema, session_questions


QUESTIONS = [
    {"id": "q2", "kind": "kana_choice", "ability": "reading"},
    {"id": "q1", "kind": "romaji_kana", "ability": "recognition"},
]
STAMP = "2026-01-01T00:00:00+00:00"


def legacy(db, index=1, right=0, assisted="[0]", state='{"answer_revealed":false}'):
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("CREATE TABLE study_session " + record_schema.SESSION_DEFINITION)
    db.execute("ALTER TABLE study_session ADD COLUMN question_snapshot_json TEXT")
    db.execute("INSERT INTO study_session VALUES(?,?,?,?,?,?)",
               ("s", STAMP, "UTC", "seed", "v", json.dumps(QUESTIONS)))
    db.execute(next(sql for sql in record_schema.BASE_DDL if " session_checkpoint (" in sql))
    db.execute("INSERT INTO session_checkpoint VALUES(?,?,?,?,?,?)",
               ("s", STAMP, index, right, assisted, state))
    db.commit()


@contextmanager
def replace_function(name, replacement):
    original = getattr(record_schema, name)
    try:
        setattr(record_schema, name, replacement)
        yield
    finally:
        setattr(record_schema, name, original)


class LegacyCheckpointTests(unittest.TestCase):
    def assert_original(self, db, before):
        self.assertFalse(db.in_transaction)
        self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone(), (1,))
        self.assertEqual(list(db.iterdump()), before)

    def test_bad_checkpoint_rolls_back(self):
        for changes in (dict(index=2), dict(index=0.5), dict(index=-1),
                        dict(right=2), dict(right=0.5), dict(assisted="[true]"),
                        dict(assisted="[2]"), dict(assisted="[0.0]")):
            with self.subTest(**changes), closing(sqlite3.connect(":memory:")) as db:
                legacy(db, **changes)
                before = list(db.iterdump())
                with self.assertRaises(ValueError):
                    record_schema.ensure_current(db)
                self.assert_original(db, before)

    def test_copy_failure_preserves_original(self):
        with closing(sqlite3.connect(":memory:")) as db:
            legacy(db)
            before = list(db.iterdump())
            def unavailable(db, directory):
                raise OSError

            with replace_function("_recovery_copy", unavailable):
                with self.assertRaises(OSError):
                    record_schema.ensure_current(db)
            self.assert_original(db, before)

    def test_retry_after_interruption_and_reopen(self):
        def interrupted(raw):
            yield json.dumps(json.loads(raw)[0])
            raise InterruptedError

        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as folder:
            path = Path(folder) / "synthetic.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                legacy(db)
                before = list(db.iterdump())
                with replace_function("iter_legacy_questions", interrupted):
                    with self.assertRaises(InterruptedError):
                        record_schema.ensure_current(db)
                self.assert_original(db, before)
            with closing(sqlite3.connect(path)) as db:
                result = record_schema.ensure_current(db)
                self.assertTrue(result["converted"])
                with closing(sqlite3.connect(result["recovery_path"])) as copy:
                    self.assertEqual(list(copy.iterdump()), before)
            with closing(sqlite3.connect(path)) as db:
                self.assertFalse(record_schema.ensure_current(db)["converted"])
                self.assertEqual(list(session_questions.iter_rows(db, "s")), QUESTIONS)
                checkpoint = db.execute("SELECT * FROM session_checkpoint").fetchall()
                self.assertEqual(checkpoint, [("s", STAMP, 1, 0, "[0]", '{"answer_revealed":false}')])
                self.assertEqual(list(session_questions.iter_rows(db, "s", checkpoint[0][2])),
                                 QUESTIONS[1:])


if __name__ == "__main__":
    unittest.main()
