"""Voluntary practice before a review. No scheduler changes or early grading."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from kanamemory.arrangement.model import DeckAnswerMode, DeckTexts, ExtraEntry, StateRef, StateView
from kanamemory.arrangement.services.extra_presenter import ExtraPresenter
from kanamemory.arrangement.services.extra_session import ExtraSession
from kanamemory.arrangement.services.practice import PracticeCredit
from kanamemory.arrangement.services.practice_deck import PracticeDeck

NOW = datetime(2031, 5, 1, tzinfo=timezone.utc)


def entry(ref, *, days=3, seconds=120):
    last = NOW - timedelta(days=days) if days is not None else None
    due = NOW + timedelta(seconds=seconds) if seconds is not None else None
    return ExtraEntry(ref, StateView(ref.key, last_rated=last, due=due), "card:1" if ref.script else "")


def session_for(entries):
    states, questions, exposure, sitting = Mock(), Mock(), Mock(), Mock()
    exposure.new_ungraded_id.side_effect = (f"practice:ungraded:{i}" for i in range(10))
    states.read.return_value = entries
    states.view.side_effect = lambda ref, now: next(e.view for e in entries if e.ref == ref)
    questions.build.return_value = dict(prompt="本", answer="书")
    questions.mode.return_value = DeckAnswerMode.CHOICE
    questions.texts.return_value = DeckTexts(prompt="本", answer="书")
    questions.judge.side_effect = lambda ref, q, answer: (answer == q["answer"], "")

    def build(items, run):
        return PracticeDeck(items, credit=PracticeCredit(states), sitting=run,
                            questions=questions, exposure=exposure)
    return ExtraSession(states, new_sitting=lambda: sitting, new_deck=build), exposure, sitting


def test_ungraded_pass_limits_to_four_distinct_items_and_does_not_repeat_misses():
    entries = [entry(StateRef.course(str(i), ability)) for i in range(6)
               for ability in ("understanding", "reading")]
    entries.append(entry(StateRef.kana("あ", "kana_choice", "hiragana"), seconds=60))
    session, exposure, sitting = session_for(entries)
    deck = session.ungraded_deck(NOW)
    seen = []
    while card := deck.next(NOW):
        seen.append(card.item.ref.content_id)
        assert card.item.exposure_only
        result = deck.answer("纸", NOW)
        assert ExtraPresenter.ungraded().result(result).result.verdict == "这次没答对"
    assert len(set(seen)) == len(seen) == 4 and seen[0] == "あ"
    assert exposure.record.call_count == 4
    ids = {call.kwargs["event_id"] for call in exposure.record.call_args_list}
    assert len(ids) == 4 and all(key.startswith("practice:ungraded:") for key in ids)
    assert not sitting.mock_calls and not session.active


@pytest.mark.parametrize("days,seconds", [(None, 20), (1, 0), (2, -1), (1, None), (-1, 500)])
def test_first_checks_due_reviews_and_missing_dates_stay_out(days, seconds):
    session, exposure, sitting = session_for([entry(StateRef.course("a", "reading"), days=days, seconds=seconds)])
    assert session.ungraded_deck(NOW) is None
    exposure.record.assert_not_called()
    assert not sitting.mock_calls


@pytest.mark.parametrize("days", [0, 1, 4])
def test_expiry_before_or_during_answer_never_consumes_a_formal_review(days):
    session, exposure, sitting = session_for([entry(StateRef.course("a", "reading"), days=days)])
    due = NOW + timedelta(seconds=120)
    assert session.ungraded_deck(NOW).next(due) is None
    deck = session.ungraded_deck(NOW)
    assert deck.next(NOW)
    result = deck.answer("书", due)
    assert result.effect is None and deck.correct == 1
    assert "未保存" in ExtraPresenter.ungraded().result(result).result.lines[0]
    exposure.record.assert_not_called()
    assert not sitting.mock_calls


def test_failed_exposure_write_retries_only_the_same_question():
    session, exposure, sitting = session_for([entry(StateRef.course("a", "reading"))])
    deck = session.ungraded_deck(NOW)
    current = deck.next(NOW)
    exposure.record.side_effect = [RuntimeError("busy"), None]
    with pytest.raises(RuntimeError):
        deck.answer("书", NOW)
    assert deck.next(NOW) is current
    assert deck.answer("书", NOW).correct and deck.correct == 1
    with pytest.raises(ValueError):
        deck.answer("书", NOW)
    assert exposure.record.call_count == 2 and not sitting.mock_calls
    assert len({call.kwargs["event_id"] for call in exposure.record.call_args_list}) == 1
