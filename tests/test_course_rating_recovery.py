"""Course feedback recovery using synthetic questions and a temporary SQLite lock."""
import sqlite3
import sys
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.web import handlers_course as course


class CourseRatingRecovery(unittest.TestCase):
    def setUp(self):
        self.shell = MagicMock(page="learning_feedback", payload={"question_id": "q1"}, page_token=1)
        self.state = course._CourseState()
        self.state.session = course.AnswerSession(question={"id": "q1", "target_id": "unit"}, answer="A")
        actions = {}
        self.shell.register_action.side_effect = actions.__setitem__
        with patch.object(course, "_CourseState", return_value=self.state):
            course.register_course_handlers(self.shell)
        self.rate = actions["course.rate"]
        self.runtime = MagicMock()
        self.store = self.runtime.learning_store
        self.store.current.return_value = {"type": "wait"}
        self.runtime.store.load_session_progress.return_value = None
        for name in ("round_begin", "round_sealed", "_record_error"):
            self.enterContext(patch.object(course, name, return_value=True))

    def test_saved_rating_retries_navigation_even_if_session_has_changed(self):
        def fail_after_switch(*args, **kwargs):
            self.state.session = course.AnswerSession(question={"id": "q2", "target_id": "unit"})
            raise RuntimeError("view unavailable")

        self.shell.navigate.side_effect = fail_after_switch
        self.rate(self.runtime, {"rating": "hard"})
        self.assertIn("已保存", self.shell.toast.call_args.args[0])
        self.assertEqual(self.shell.payload["ratings"][0]["caption"], "继续")
        self.store.get_item.assert_not_called()
        self.shell.navigate.side_effect = None
        self.rate(self.runtime, {"rating": "easy"})
        self.assertEqual(self.shell.navigate.call_count, 2)
        self.store.finalize.assert_called_once_with("q1", 2, fair_new=True)
        self.shell.payload = {"question_id": "q2"}
        self.shell.page_token += 1
        self.rate(self.runtime, {"question_id": "q1", "rating": "again"})
        self.store.finalize.assert_called_once()
        self.rate(self.runtime, {"question_id": "q2", "rating": "good"})
        self.store.finalize.assert_called_with("q2", 3, fair_new=True)

    def test_late_navigation_failure_leaves_new_page_alone(self):
        def leave_page(*args, **kwargs):
            self.shell.page_token += 1
            self.shell.page = "home"
            self.shell.payload = {"title": "home"}
            raise RuntimeError("old page")

        self.shell.navigate.side_effect = leave_page
        self.rate(self.runtime, {"rating": "good"})
        self.rate(self.runtime, {"rating": "again"})
        self.shell.navigate.assert_called_once()
        self.shell.toast.assert_not_called()
        self.assertEqual(self.shell.payload, {"title": "home"})
        self.store.finalize.assert_called_once_with("q1", 3, fair_new=True)

    def test_write_error_preserves_feedback(self):
        self.store.finalize.side_effect = sqlite3.OperationalError("disk full")
        self.rate(self.runtime, {"rating": "hard"})
        self.assertIn("评分未保存", self.shell.toast.call_args.args[0])
        self.assertEqual(self.state.session.answer, "A")
        self.shell.navigate.assert_not_called()
        self.store.finalize.side_effect = None
        self.rate(self.runtime, {"rating": "hard"})
        self.shell.navigate.assert_called_once()

    def test_locked_write_keeps_answer_and_allows_retry(self):
        directory = self.enterContext(TemporaryDirectory(dir=Path(__file__).resolve().parent))
        path = Path(directory) / "lock.sqlite"
        db, blocker = [sqlite3.connect(path, timeout=0, isolation_level=None) for _ in range(2)]
        self.addCleanup(db.close)
        self.addCleanup(blocker.close)
        db.execute("CREATE TABLE ratings (qid TEXT, rating INTEGER)")
        db.execute("INSERT INTO ratings VALUES ('other', 1)")
        blocker.execute("BEGIN IMMEDIATE")
        self.store.finalize.side_effect = lambda qid, rating, **kw: db.execute(
            "INSERT INTO ratings VALUES (?, ?)", (qid, rating))
        self.rate(self.runtime, {"rating": "good"})
        self.assertIn("忙", self.shell.toast.call_args.args[0])
        self.assertEqual(self.state.session.answer, "A")
        self.shell.navigate.assert_not_called()
        blocker.rollback()
        self.rate(self.runtime, {"rating": "good"})
        self.shell.navigate.assert_called_once()
        self.assertEqual(db.execute("SELECT * FROM ratings ORDER BY qid").fetchall(),
                         [("other", 1), ("q1", 3)])
