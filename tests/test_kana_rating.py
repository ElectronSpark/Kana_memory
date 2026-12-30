"""Exercise kana submission and rating against an isolated SQLite store."""
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from threading import Barrier
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.domain import Question, StudyStore
from kanamemory.kana_practice.answering import Graded, GradeRefused, KanaAnswering, Rated, RateError, RateRefused
from kanamemory.kana_practice.evidence import AttemptEvidence, AttemptFacts
from kanamemory.kana_practice.model import KanaSession


class KanaRatingTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.store = StudyStore(self.root, "UTC")
        self.addCleanup(self.store.close)
        self.now = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
        self.service = KanaAnswering(self.store, SimpleNamespace(get_kana=lambda cid: None))
        self.attempts = AttemptFacts()
        self.options = dict(preferences={}, handwriting_available=False, audio_available=False,
                            utc_now_fn=lambda: self.now)
        question = Question("test-ka", "kana_choice", "hiragana", "か", "ka",
                            options=["ka", "ku"], metadata={"content_version": "1"})
        # Consecutive identical prompts must still require separate submissions.
        questions = [question, question]
        sid = self.store.start_session(questions, now=self.now)
        questions = self.store.get_session_questions(sid)
        self.session = KanaSession(session_id=sid, questions=questions, question=questions[0],
                                   evidence=AttemptEvidence(question_started=5.0, question_audio_ok=True))

    def grade(self, session, answer):
        self.now += timedelta(seconds=2)
        return self.service.grade(session, self.attempts, answer, monotonic_fn=lambda: 7.0, **self.options)

    def rate(self, session, rating):
        self.now += timedelta(seconds=3)
        return self.service.rate(session, self.attempts, rating, lazy=False, **self.options)

    def assert_refused_without_writes(self, session):
        before = self.store._db.total_changes
        after, outcome = self.rate(session, 3)
        self.assertIsInstance(outcome, RateRefused)
        self.assertEqual(after, session)
        self.assertEqual(self.store._db.total_changes, before)

    def test_unsubmitted_question_cannot_be_rated(self):
        self.assert_refused_without_writes(self.session)
        self.assertFalse(self.attempts.is_answered(self.session.attempt_key))
        self.assertEqual(self.store.review_history(), [])

    def test_second_answer_cannot_correct_first_miss(self):
        first, feedback = self.grade(self.session, "ku")
        self.assertIsInstance(feedback, Graded)
        self.assertFalse(feedback.model.correct)
        retry, feedback = self.grade(first, "ka")
        self.assertEqual(retry.evidence, first.evidence)
        self.assertIsInstance(feedback, Graded)
        self.assertEqual(feedback.model.answered_text, "ku")
        self.assertFalse(feedback.model.correct)
        self.assert_refused_without_writes(retry)
        advanced, result = self.rate(retry, 1)
        self.assertIsInstance(result, Rated)
        self.assertEqual(advanced.session_right, 0)
        event, = self.store.review_history()
        self.assertEqual((event["answered_text"], event["outcome"], event["duration_ms"]),
                         ("ku", "incorrect", 2000))

    def test_replacing_question_at_answered_position_preserves_first_miss(self):
        first, feedback = self.grade(self.session, "ku")
        self.assertIsInstance(feedback, Graded)
        self.assertFalse(feedback.model.correct)
        evidence = deepcopy(first.evidence)
        other = replace(first.question, content_id="test-ku", prompt="く", answer="ku")
        for replace_queue in (False, True):
            with self.subTest(replace_queue=replace_queue):
                queue = [other, *first.questions[1:]] if replace_queue else first.questions
                changed = replace(first, question=other, questions=queue)
                refused, outcome = self.grade(changed, "ku")
                self.assertIsInstance(outcome, GradeRefused)
                self.assertEqual(refused.evidence, evidence)

        retry, feedback = self.grade(self.session, "ka")
        self.assertIsInstance(feedback, Graded)
        self.assertEqual(retry.evidence, evidence)
        self.assertEqual(feedback.model.answered_text, "ku")
        self.assertFalse(feedback.model.correct)
        self.assertEqual(self.store.review_history(), [])
        _, result = self.rate(retry, 1)
        self.assertIsInstance(result, Rated)
        event, = self.store.review_history()
        self.assertEqual(self.store.review_history("test-ka"), [event])
        self.assertEqual((event["answered_text"], event["outcome"], event["occurred_at_utc"]),
                         ("ku", "incorrect", evidence.submitted_at))

    def test_interleaved_sessions_keep_each_first_answer_until_rated(self):
        other = replace(self.session.question, content_id="test-ku", prompt="く", answer="ku")
        sid = self.store.start_session([other], now=self.now)
        queue = self.store.get_session_questions(sid)
        second = replace(self.session, session_id=sid, questions=queue, question=queue[0])

        first, _ = self.grade(self.session, "ku")
        pending, _ = self.grade(second, "ku")
        retry, feedback = self.grade(self.session, "ka")
        self.assertEqual(retry.evidence, first.evidence)
        self.assertFalse(feedback.model.correct)
        self.assertEqual(feedback.model.answered_text, "ku")
        self.assert_refused_without_writes(retry)
        self.assertEqual(self.store.review_history(), [])

        _, result = self.rate(retry, 1)
        self.assertIsInstance(result, Rated)
        _, result = self.rate(pending, 3)
        self.assertIsInstance(result, Rated)
        miss, = self.store.review_history("test-ka")
        hit, = self.store.review_history("test-ku")
        self.assertEqual((miss["answered_text"], miss["outcome"]), ("ku", "incorrect"))
        self.assertEqual((hit["answered_text"], hit["outcome"]), ("ku", "correct"))

    def test_changed_rating_from_same_feedback_settles_once(self):
        answered, feedback = self.grade(self.session, "ka")
        self.assertIsInstance(feedback, Graded)
        advanced, result = self.rate(answered, 3)
        self.assertIsInstance(result, Rated)
        self.assertEqual((advanced.question_index, advanced.session_right), (1, 1))
        event, = self.store.review_history()
        self.assertEqual(event["rating"], 3)
        before = self.store._db.total_changes
        retry, outcome = self.rate(answered, 1)
        self.assertIsInstance(outcome, RateRefused)
        self.assertEqual(retry, answered)
        self.assertEqual(self.store._db.total_changes, before)
        self.assertEqual(self.store.review_history(), [event])

    def test_each_rating_schedules_from_submission(self):
        for rating, delay in enumerate((60, 330, 600, 8 * 86400), 1):
            with self.subTest(rating=rating):
                q = replace(self.session.question, content_id=f"test-ka-{rating}")
                sid = self.store.start_session([q], now=self.now)
                queue = self.store.get_session_questions(sid)
                current = replace(self.session, session_id=sid, questions=queue, question=queue[0])
                answered, feedback = self.grade(current, "ka")
                self.assertEqual([a.rating for a in feedback.model.actions], [1, 2, 3, 4])
                self.assertEqual(self.store.review_history(q.content_id), [])
                self.assertIsNone(self.store.get_scheduling_card(q.content_id, q.kind, q.script))
                expected = self.now + timedelta(seconds=delay)
                _, result = self.rate(answered, rating)
                self.assertIsInstance(result, Rated)
                event, = self.store.review_history(q.content_id)
                self.assertEqual(event["rating"], rating)
                card = self.store.get_scheduling_card(q.content_id, q.kind, q.script)
                self.assertEqual(datetime.fromisoformat(card["due_at_utc"]), expected)

    def test_reveal_allows_only_again(self):
        self.attempts.mark_assisted(self.session.attempt_key)
        answered, feedback = self.grade(self.session, "")
        self.assertEqual([a.rating for a in feedback.model.actions], [1])
        self.assert_refused_without_writes(answered)
        _, result = self.rate(answered, 1)
        self.assertIsInstance(result, Rated)
        event, = self.store.review_history()
        self.assertTrue(event["assisted"])
        self.assertEqual(event["rating"], 1)

    def test_suspended_and_withdrawn_question(self):
        answered, _ = self.grade(self.session, "ka")
        self.assert_refused_without_writes(replace(answered, question=None))
        self.store.set_content_control("test-ka", "suspend", now=self.now)
        self.assert_refused_without_writes(answered)
        self.assertEqual(self.store.review_history(), [])

    def test_failure_retry_and_reopen(self):
        answered, _ = self.grade(self.session, "ka")
        saved = deepcopy(self.attempts)
        with patch.object(self.store, "record_review", side_effect=OSError("test failure")):
            unchanged, result = self.rate(answered, 2)
        self.assertIsInstance(result, RateError)
        self.assertEqual(unchanged, answered)
        self.assertEqual(self.store.review_history(), [])
        _, result = self.rate(unchanged, 4)
        self.assertIsInstance(result, Rated)
        original = self.store.review_history()
        self.store.close()
        self.store = StudyStore(self.root, "UTC")
        self.addCleanup(self.store.close)
        self.service.store = self.store
        self.attempts = saved
        self.assert_refused_without_writes(answered)
        self.assertEqual(self.store.review_history(), original)

    def test_save_and_continue_is_only_for_word_practice(self):
        answered, _ = self.grade(self.session, "ka")
        _, rejected = self.rate(answered, None)
        self.assertIsInstance(rejected, RateRefused)
        q = Question("test-word", "word_meaning_kana", "hiragana", "red", "あか",
                     metadata={"content_version": "1"})
        sid = self.store.start_session([q], now=self.now)
        queue = self.store.get_session_questions(sid)
        current = replace(self.session, session_id=sid, questions=queue, question=queue[0])
        self.service.repo.kana_list = lambda: []
        self.assert_refused_without_writes(current)
        answered, feedback = self.grade(current, "あか")
        self.assertEqual([a.rating for a in feedback.model.actions], [None])
        advanced, result = self.rate(answered, None)
        self.assertIsInstance(result, Rated)
        self.assertEqual(advanced.question_index, 1)
        self.assertIsNone(result.result["due_at_utc"])
        self.assertEqual(self.store.review_history(), [])
        self.assert_refused_without_writes(answered)

    def test_feedback_restore_rebuilds_submission_from_saved_text(self):
        first, _ = self.grade(self.session, "ka")
        self.attempts.clear()
        restored = replace(self.session, evidence=self.session.evidence.restore_feedback(
            audio_ok=True, submitted_at=first.evidence.submitted_at, duration_ms=2000))
        self.assert_refused_without_writes(restored)
        answered, _ = self.grade(restored, first.evidence.answered_text)
        self.assertEqual(answered.evidence, first.evidence)
        _, result = self.rate(answered, 3)
        self.assertIsInstance(result, Rated)
        event, = self.store.review_history()
        self.assertEqual(event["occurred_at_utc"], first.evidence.submitted_at)

    def test_two_connections_race_for_same_feedback(self):
        answered, _ = self.grade(self.session, "ka")
        self.now += timedelta(seconds=1)
        ready = Barrier(2, timeout=10)

        def settle(rating):
            store = StudyStore(self.root, "UTC")
            try:
                service = KanaAnswering(store, self.service.repo)
                facts = deepcopy(self.attempts)
                ready.wait()
                return service.rate(answered, facts, rating, lazy=False, **self.options)[1]
            finally:
                store.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(settle, (2, 4)))
        self.assertCountEqual([type(result) for result in results], [Rated, RateRefused])
        event, = self.store.review_history()
        self.assertEqual(event["rating"], 2 if isinstance(results[0], Rated) else 4)
        card = self.store.get_scheduling_card("test-ka", "kana_choice", "hiragana")
        self.assertEqual(card["review_count"], 1)

    def test_advanced_position_rejects_previous_submission(self):
        answered, feedback = self.grade(self.session, "ka")
        self.assertIsInstance(feedback, Graded)
        advanced, result = self.rate(answered, 3)
        self.assertIsInstance(result, Rated)
        self.assert_refused_without_writes(advanced)
        self.assertEqual(len(self.store.review_history()), 1)


if __name__ == "__main__":
    unittest.main()
