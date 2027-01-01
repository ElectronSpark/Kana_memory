"""Scheduler explanations with invented lessons, real dispatch and isolated SQLite."""
from dataclasses import replace
from datetime import timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import test_breadth_recovery as recovery
import test_kana_rating as kana
from kanamemory import app_clock, continue_runtime as routing, course_answer_runtime as answering
from kanamemory import course_runtime, kana_practice_runtime as practice, scheduler_explain as explain
from kanamemory.course_line.answer_model import AnswerSession
from kanamemory.next_step.model import CourseItem, KanaItem
from kanamemory.practice_availability import QueueAvailability


class ReasonTests(unittest.TestCase):
    def setUp(self):
        self.store = SimpleNamespace(zone=timezone(timedelta(hours=8)))
        self.other = SimpleNamespace(zone=timezone.utc)
        self.question = {"id": "private-id", "answer": "not for display", "prompt": "secret",
                         "audio_text": "private audio"}
        self.head = dict(type="question", question=self.question, dispatch_priority=(3, 123))
        self.heads = (QueueAvailability(waiting_count=1, next_due_utc="2026-01-31T17:20:24+00:00"),
                      None, (), self.head, None, (3, 123), None)

    def test_changed_head_and_input_drop_preview(self):
        note = explain.Trace("share").explain(self.store, CourseItem(), self.heads, None)
        actual = explain.attach(self.head, note)
        self.assertNotIn("_schedule_explanation", self.head)
        self.assertIn("比重", explain.question_reason(actual, self.question))
        for delta in [dict(question={"id": "new"}), dict(draft={"answer": "text"}), dict(type="instruction"),
                      dict(dispatch_priority=(1, 0)), dict(result={"correct": False})]:
            new = dict(self.head, **delta)
            self.assertIs(explain.attach(new, note), new)
            self.assertFalse(explain.question_reason(dict(actual, **delta), self.question))
        self.assertFalse(explain.question_reason(actual, {"id": "new"}))
        self.assertFalse(explain.last_summary(self.store))

    def test_schedule_projection_never_probes_or_quotes_content(self):
        note = explain.Trace("scope").explain(self.store, CourseItem(), self.heads, None)
        current = explain.attach(self.head, note)
        explain.course_opened(self.store, current, self.question)
        text = explain.last_summary(self.store)
        self.assertIn("范围", text)
        self.assertIn("2026-02-01 01:20:24", text)
        self.assertEqual(explain.last_summary(self.other), "")
        for raw in [*self.question.values(), "dispatch_priority"]:
            self.assertNotIn(raw, text + repr(note) + repr(self.store))

    def test_only_the_final_selected_head_can_explain_a_setting(self):
        for code, copy in [("spaced", "间隔更长"), ("familiar", "较熟的旧题"),
                           ("urgent", "最早到期"), ("old_limit", "连续复习旧题")]:
            with self.subTest(code=code):
                winner = dict(self.head, scheduler_reason=code)
                step = CourseItem(selected_current=winner)
                note = explain.Trace("share").explain(self.store, step, self.heads, None)
                self.assertIn(copy, note.text)
                self.assertIs(explain.attach(self.head, note), self.head)
                winner["draft"] = {"answer": "not for display"}
                self.assertNotIn(copy, explain.Trace("share").explain(self.store, step, self.heads, None).text)
        raw = "untrusted prompt"
        untrusted = dict(self.head, scheduler_reason=raw)
        note = explain.Trace("share").explain(self.store, CourseItem(selected_current=untrusted), self.heads, None)
        self.assertNotIn(raw, note.text)
        self.assertIn("比重", note.text)

    def test_no_due_invented_for_an_observation_or_paused_retry(self):
        result = dict(question_id="id", scheduled=False, due_at_utc="2000-01-01T00:01:02Z",
                      retry_not_before_utc="2026-12-01T02:30:00Z")
        explain.rated(self.store, result, course_id="other")
        self.assertEqual(explain.last_summary(self.store), "")
        explain.rated(self.store, result, course_id="id")
        text = explain.last_summary(self.store)
        self.assertIn("没有更新", text)
        self.assertIn("10:30:00", text)
        self.assertNotIn("2000", text)
        explain.rated(self.store, dict(result, scheduled=True, retry_pause=True), course_id="id")
        second = explain.last_summary(self.store)
        self.assertIn("暂缓", second)
        self.assertIn("2000", second)
        self.assertNotIn("10:30:00", second)
        explain.rated(self.store, dict(result, already_recorded=True), course_id="id")
        self.assertEqual(explain.last_summary(self.store), second)
        for invalid in ["not a date", "2000-01-01T00:01:02", None]:
            explain.rated(self.store, dict(result, scheduled=True, due_at_utc=invalid), course_id="id")
            self.assertNotIn("2000", explain.last_summary(self.store))

    def test_exception_and_redirect_do_not_leave_handoff(self):
        app = SimpleNamespace(store=self.store, continue_learning=Mock(side_effect=RuntimeError))
        note = explain.Trace("share").explain(self.store, CourseItem(), self.heads, None)
        with self.assertRaises(RuntimeError):
            routing.perform(app, CourseItem(explanation=note))
        self.assertIsNone(explain.take(app))
        self.assertEqual(explain.last_summary(self.store), "")
        with explain.presenting(app, note):
            self.assertIs(explain.take(app), note)
            self.assertIsNone(explain.take(app))


class LiveDispatchTests(unittest.TestCase):
    def setUp(self):
        from datetime import datetime
        h = self.h = recovery.BreadthRecoveryTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.start("A", "B")
        due = h.grade("A", recovery.GOOD, notify=False)["due_at_utc"]
        self.now = datetime.fromisoformat(due)
        self.enterContext(app_clock.using_clock(app_clock.FrozenClock(self.now)))
        h.restart()
        h.learning.append_questions([recovery.question("A", 2), recovery.question("B")])
        self.app = h.app
        self.app.route_intro_batch = lambda *_: False
        self.app._queue_missing_learning_questions = lambda: None
        self.app.continue_learning = self.land
        self.peer = h.current("B", self.now)
        self.avail = QueueAvailability(waiting_count=1, next_due_utc=(self.now + timedelta(minutes=5)).isoformat())

    def dispatch(self):
        heads = self.avail, None, frozenset(), self.peer, None, (4, 0), None
        return routing.decide(self.app, None, None, self.now, None, None, None, scope=None, heads=heads)

    def land(self, **options):
        course = course_runtime.decide_course(self.app, restart_finished=False,
            selected_current=options.get("_selected_current"), selection=options.get("_selection"))
        self.current = course.current
        self.assertTrue(answering.open_question(self.app, self.current))

    def test_revisit_supersedes_peer_and_replacement_drops_explanation(self):
        step = self.dispatch()
        self.assertEqual(step.selected_current["question"]["id"], recovery.question("A", 2)["id"])
        self.assertEqual(explain.last_summary(self.app.store), "")
        self.assertTrue(routing.perform(self.app, step))
        text = explain.last_summary(self.app.store)
        self.assertIn("短间隔回访", text)
        self.assertIn("稍后再排", text)
        self.assertIn("假名练习还没到时间", text)
        self.assertNotIn("test-A-2", text)
        with patch.object(self.h.learning, "get_question", return_value=None), \
                patch.object(self.h.learning, "current", return_value=self.peer):
            routing.perform(self.app, step)
            self.assertEqual(self.current["question"]["id"], self.peer["question"]["id"])
            self.assertNotIn("_schedule_explanation", self.current)
            self.assertEqual(explain.last_summary(self.app.store), "")

    def test_native_optional_panel_is_lazy_private_read_only_and_guarded(self):
        from kanamemory import learning_ui
        routing.perform(self.app, self.dispatch())
        q = self.current["question"]
        children, active = [], [False]
        ui = Mock()
        ui.button.side_effect = lambda text, press, **kw: SimpleNamespace(text=text, press=press)
        ui.label.side_effect = lambda text, **kw: text
        body = ui.col.return_value
        body.children = []
        body.add.side_effect = body.children.append
        body.clear.side_effect = body.children.clear
        before = self.h.store._db.total_changes
        with patch.object(learning_ui, "u", ui):
            learning_ui.LearningUIMixin._append_practice_reason(
                self.app, children, self.current, q, answering.service(self.app), lambda: active[0])
            toggle = next(child for child in children if getattr(child, "text", "") == "为什么练这题")
            self.assertFalse(body.children)
            toggle.press(toggle)
            self.assertFalse(body.children)
            active[0] = True
            toggle.press(toggle)
            shown = "\n".join(body.children)
            self.assertIn("短间隔回访", shown)
            self.assertNotIn("yes", shown)
            self.assertNotIn(q["id"], shown)
            toggle.press(toggle)
            self.assertFalse(body.children)
        self.assertEqual(self.h.store._db.total_changes, before)

    def test_real_rating_uses_committed_due_and_does_not_survive_restart(self):
        routing.perform(self.app, self.dispatch())
        q = self.current["question"]
        self.h.learning.submit(q["id"], "yes", True, now=self.now)
        history = len(self.h.learning.history())
        answering.service(self.app).rate(AnswerSession(question=q), "good")
        expected = self.h.learning.get_unit(*recovery.slot("A"))["due_at_utc"]
        self.assertEqual(len(self.h.learning.history()), history + 1)
        before = self.h.store._db.total_changes
        text = explain.last_summary(self.h.store)
        self.assertIn(expected[:19].replace("T", " "), text)
        self.assertIn("最近选题", text)
        self.assertEqual(self.h.store._db.total_changes, before)
        self.h.restart()
        self.assertEqual(explain.last_summary(self.h.store), "")
        self.assertEqual(self.h.learning.get_unit(*recovery.slot("A"))["due_at_utc"], expected)


class KanaDispatchTests(unittest.TestCase):
    def test_exact_slot_variant_and_rating(self):
        h = kana.KanaRatingTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        session, q = h.session, h.session.question
        app = SimpleNamespace(store=h.store, repo=h.service.repo, platform=SimpleNamespace(tts_ready=False),
                              _kana_session=session, _kana_attempts=h.attempts)
        heads = (QueueAvailability(1), None, (), {"type": "prerequisite"}, (3, 0), None,
                 dict(session_id=session.session_id, question_index=0, question=q, dispatch_priority=(3, 0)))
        note = explain.Trace("share").explain(h.store, KanaItem(), heads, None)
        for changed in [replace(session, question_index=1), replace(session, session_id="elsewhere"),
                        replace(session, question=replace(q, answer="other"))]:
            with explain.presenting(app, note):
                explain.kana_opened(app, changed)
            self.assertEqual(explain.last_summary(h.store), "")
        with explain.presenting(app, note):
            practice.begin_question_evidence(app, session.attempt_key, audio_ok=True, started_at=5.0)
        self.assertIn("前置学习", explain.last_summary(h.store))
        app._kana_session, _ = h.grade(app._kana_session, "ka")
        with app_clock.using_clock(app_clock.FrozenClock(h.now + timedelta(seconds=5))):
            result = practice.commit_rating(app, 3, lazy=False)
        self.assertIsInstance(result, kana.Rated)
        text = explain.last_summary(h.store)
        self.assertIn(result.result["due_at_utc"][:19].replace("T", " "), text)
        self.assertNotIn("test-ka", text)
        self.assertEqual(len(h.store.review_history()), 1)


if __name__ == "__main__":
    unittest.main()
