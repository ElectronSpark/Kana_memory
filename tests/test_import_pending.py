"""Import and reopen synthetic course feedback entirely in memory."""
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import content_library_rules as rules, practice_round, progress_backup
from kanamemory.backup.display import restore_confirm_model
from kanamemory.practice_archive import archive_previous_rounds, archived_question


class ImportPending(unittest.TestCase):
    def test_summary_distinguishes_feedback_from_queue(self):
        shown = dict(status="pending", draft_json='{"presented":true}', result_json=None)
        tables = {"session_checkpoint": [], "learning_question": [
            shown, dict(shown, status="completed", result_json="{}")
        ]}
        self.assertEqual(progress_backup._practice_summary(tables),
                         {"learning_pending": 1, "has_unfinished_session": False})
        tables["learning_question"].append(dict(shown, result_json='{"correct":true}'))
        summary = progress_backup._practice_summary(tables)
        self.assertEqual(summary, {"learning_pending": 2, "has_unfinished_session": True})
        body = restore_confirm_model(summary, converted=False, current={}).body
        for phrase in ("未完成练习：有", "不合并", "设置 → 内容库", "启用状态不变", "另装的模型"):
            self.assertIn(phrase, body)

    def test_selected_registry_is_only_a_hint(self):
        def registry(path, enabled):
            value = rules.default_registry()
            value["libraries"].append(dict(
                library_id="synthetic.ext", library_version="1", profile="extension",
                content_sha256="a" * 64, enabled=enabled, path=path, state="ready",
                installed_at_utc="2026-01-01T00:00:00+00:00",
                source=dict(kind="file", name="example", sha256="b" * 64, signature_status="unsigned"),
            ))
            value["priority"].append("synthetic.ext")
            return rules.validate_registry(value)

        selected = registry("source/ext", True)
        local = registry("receiver/ext", False)
        rows = [{"key": rules.REGISTRY_SETTING, "value_json": json.dumps(selected)},
                {"key": rules.RESTORED_HINT_SETTING, "value_json": json.dumps(rules.default_registry())},
                {"key": "synthetic", "value_json": "42"}]
        for device in (local, None):
            output = list(progress_backup._with_device_registry(rows, device))
            expected = {rules.RESTORED_HINT_SETTING: selected, "synthetic": 42}
            if device is not None:
                expected[rules.REGISTRY_SETTING] = local
            self.assertEqual(len(output), len(expected))
            self.assertEqual({r["key"]: json.loads(r["value_json"]) for r in output}, expected)

    def memory_store(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        return SimpleNamespace(_db=db)

    def test_unrated_answer_survives_import_and_reopen(self):
        previous = SimpleNamespace()
        practice_round.enable(previous)
        practice_round.begin(previous)
        imported = self.memory_store()
        db = imported._db
        db.executescript("""
            CREATE TABLE session_checkpoint(session_id);
            CREATE TABLE app_setting(key PRIMARY KEY, value_json);
            CREATE TABLE learning_event(question_id);
            CREATE TABLE learning_unit(unit_id PRIMARY KEY, content_id, ability);
            CREATE TABLE learning_question(
                question_id PRIMARY KEY, unit_id, kind, snapshot_json, status,
                draft_json, result_json, created_at_utc, not_before_utc, exposure_group
            );
        """)
        with db:
            for qid, result in (("unrated", '{"answered_text":"A","correct":true}'),
                                ("shown", None)):
                target = "synthetic-" + qid
                snapshot = dict(id=qid, target_id=target, ability="meaning", kind="choice")
                db.execute("INSERT INTO learning_unit VALUES (?, ?, 'meaning')", (qid, target))
                db.execute("""
                    INSERT INTO learning_question VALUES (
                        ?, ?, 'choice', ?, 'pending', '{"presented":true}', ?,
                        '2026-01-01T00:00:00+00:00', NULL, ''
                    )
                """, (qid, qid, json.dumps(snapshot), result))

        query = "SELECT * FROM learning_question WHERE question_id='unrated'"
        original = db.execute(query).fetchone()

        def assert_unrated(store):
            self.assertEqual(store._db.execute(query).fetchone(), original)
            self.assertIsNone(archived_question(store, "unrated"))
            self.assertEqual(store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0], 0)

        practice_round.restore_connection(previous, imported, imported=True)
        self.assertFalse(practice_round.active(imported))
        self.assertIsNotNone(archived_question(imported, "shown"))
        assert_unrated(imported)

        reopened = self.memory_store()
        db.backup(reopened._db)
        archive_previous_rounds(reopened, keep_route_kana=True, keep_course_progress=True,
                                checkpoint_dispatch=True)
        assert_unrated(reopened)
