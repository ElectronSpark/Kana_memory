"""A kana question answered after looking at the hint is never saved as remembered."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from kanamemory.domain import Question, StudyStore
from kanamemory.kana_practice.answering import Graded, KanaAnswering, Rated, RateRefused
from kanamemory.kana_practice.evidence import AttemptEvidence, AttemptFacts
from kanamemory.kana_practice.model import KanaSession

NOW = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)
OPTIONS = dict(preferences={}, handwriting_available=False, audio_available=False)


@pytest.fixture
def practice(tmp_path):
    kana = Question("test-ka", "kana_choice", "hiragana", "か", "ka", options=["ka", "ku"],
                    metadata={"content_version": "1"})
    with StudyStore(tmp_path, "UTC") as store:
        sid = store.start_session([kana, kana], now=NOW)
        questions = store.get_session_questions(sid)
        store.save_session_progress(sid, 0)
        session = KanaSession(session_id=sid, questions=questions, question=questions[0],
                              evidence=AttemptEvidence(question_started=5.0, question_audio_ok=True))
        yield SimpleNamespace(store=store, session=session, attempts=AttemptFacts(),
                              service=KanaAnswering(store, SimpleNamespace(get_kana=lambda cid: None)))


def grade(p, session):
    return p.service.grade(session, p.attempts, "ka", monotonic_fn=lambda: 7.0,
                           utc_now_fn=lambda: NOW + timedelta(seconds=2), **OPTIONS)


def rate(p, session, rating):
    return p.service.rate(session, p.attempts, rating, lazy=False,
                          utc_now_fn=lambda: NOW + timedelta(seconds=4), **OPTIONS)


def saved_credit(store, sid):
    answers = [row[0] for row in store._db.execute(
        "SELECT correct FROM session_answer WHERE session_id=? ORDER BY question_index", (sid,))]
    right, = store._db.execute("SELECT session_right FROM session_checkpoint WHERE session_id=?", (sid,)).fetchone()
    return answers, right


@pytest.mark.parametrize("shown", ["on_this_page", "remembered_for_the_question"])
def test_right_answer_after_the_hint_is_not_correct(practice, shown):
    p, session = practice, practice.session
    if shown == "on_this_page":
        session = replace(session, evidence=session.evidence.with_revealed())
    else:
        p.attempts.mark_assisted(session.attempt_key)
    answered, feedback = grade(p, session)
    assert isinstance(feedback, Graded)
    assert feedback.model.assisted and not feedback.model.correct
    assert [action.rating for action in feedback.model.actions if action.enabled] == [1]

    for rating in (2, 3, 4):
        assert isinstance(rate(p, answered, rating)[1], RateRefused)
    assert p.store.review_history() == []
    after, result = rate(p, answered, 1)
    assert isinstance(result, Rated) and after.session_right == 0
    event, = p.store.review_history()
    assert (event["rating"], event["outcome"], event["assisted"]) == (1, "incorrect", 1)
    assert saved_credit(p.store, session.session_id) == ([0], 0)


def test_the_same_answer_without_the_hint_is_correct(practice):
    answered, feedback = grade(practice, practice.session)
    assert feedback.model.correct and not feedback.model.assisted
    after, result = rate(practice, answered, 3)
    assert isinstance(result, Rated) and after.session_right == 1
    assert saved_credit(practice.store, practice.session.session_id) == ([1], 1)


@pytest.mark.parametrize("assisted,credit", [(True, 0), (False, 1)])
def test_the_store_gives_no_credit_even_when_told_the_answer_matched(practice, assisted, credit):
    store, sid = practice.store, practice.session.session_id
    store.record_review("test-ka", "kana_choice", "hiragana", 1, session_id=sid, question_index=0,
                        answered_text="ka", outcome="correct", assisted=assisted, now=NOW)
    assert saved_credit(store, sid) == ([credit], credit)
    event, = store.review_history()
    assert event["assisted"] == int(assisted)


def test_a_word_answered_after_the_hint_cannot_be_saved_as_correct(tmp_path):
    word = Question("word:test:aka", "word_kana", "hiragana", "红", "あか",
                    metadata={"content_version": "1", "kana_answer": "あか"})
    save = dict(question_index=0, answered_text="あか", assisted=True, kana_rows=[], now=NOW)
    with StudyStore(tmp_path, "UTC") as store:
        sid = store.start_session([word, word], now=NOW)
        store.save_session_progress(sid, 0)
        with pytest.raises(ValueError, match="does not match"):
            store.record_review(word.content_id, word.kind, word.script, None, session_id=sid, outcome="correct", **save)
        result = store.record_review(word.content_id, word.kind, word.script, None, session_id=sid,
                                     outcome="incorrect", **save)
        assert result["credited_correct"] is False
        row, = store._db.execute("SELECT assisted,correct FROM word_spelling_attempt")
        assert tuple(row) == (1, 0)
