"""Kana and word practice: a prompt that must be heard starts once when it is shown.

Public test: synthetic kana records and one synthetic word, no course content.
"""
import asyncio
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from support.app_fixtures import setup_app, question_app
from support.answer_option_ui_support import preview_app, render, RECORDS, WORD
from support.fake_ui import descendants
from kanamemory.app import KanaMemory
from kanamemory.domain import Question
from support import kana_support as _ks


def word(index=0, reading=WORD["reading"]):
    return Question(WORD["id"], "word_kana", "hiragana", "", reading, options=list(reading), audio_text=reading,
                    metadata={"romaji": "kana", "meaning_hint": "假名", "content_version": "test"})


def run_loop(app):
    """Callbacks queued with call_soon run when the test says so; tasks run at once."""
    app.callbacks = []
    app.loop = SimpleNamespace(call_soon=app.callbacks.append, create_task=lambda task: asyncio.run(task))
    app.play_question_audio = MethodType(KanaMemory.play_question_audio, app)
    app.platform.play = AsyncMock()
    return app


def drain(app):
    while app.callbacks:
        app.callbacks.pop(0)()


def show(app, *questions, index=0):
    _ks.set_questions(app, list(questions))
    _ks.set_question_index(app, index)
    app.show_question()


def button(app, caption):
    return next(v for v in descendants(app.body) if v.text == caption and v.on_press)


def replay_button(app):
    # The non-Android renderer uses the same speaker icon as other prompts.
    [play] = [v for v in descendants(app.body) if v.text == "🔊" and v.on_press]
    return play


def listening_deck(app, *, kana=False, mode="choice", count=1):
    from kanamemory.arrangement.model import Credit, DeckAnswerMode, DeckItem, DeckTexts, StateRef, PracticeEffect
    from kanamemory.arrangement.services.practice_deck import PracticeDeck

    app.speak_text = Mock()
    refs = [StateRef.kana(str(i), "kana_choice", "hiragana") if kana else StateRef.course(str(i), "listening")
            for i in range(count)]
    questions, exposure, sitting, credit = Mock(), Mock(), Mock(), Mock()
    questions.scheduled.return_value = True
    questions.judge.return_value = (True, "")
    questions.mode.return_value = DeckAnswerMode.CHOICE if mode == "choice" else DeckAnswerMode.SELF_CHECK
    questions.texts.return_value = DeckTexts("原始题面", options=("苹果", "梨"), answer="苹果", audio_text="りんご")
    credit.classify.return_value = Credit.PRACTICE
    sitting.record.return_value = PracticeEffect.NONE
    deck = PracticeDeck([DeckItem(ref, {"audio_text": "りんご"}) for ref in refs], questions=questions,
                        exposure=exposure, sitting=sitting, credit=credit)
    assert KanaMemory.show_practice_deck(app, deck)
    return deck, exposure, sitting


def deck_texts(app):
    return [v.text for v in descendants(app.body) if v.text]


def test_required_deck_audio_retries_without_recording_a_miss(preview_app):
    app = run_loop(preview_app)
    app.platform.play.side_effect = [ValueError("no voice"), None]
    deck, exposure, sitting = listening_deck(app)
    skip = button(app, "跳过听力")
    assert not {"原始题面", "苹果", "梨", "不会，看答案"} & set(deck_texts(app))
    drain(app)
    assert "播放未完成，可重试或跳过听力。" in deck_texts(app)
    assert "苹果" not in deck_texts(app)
    replay = replay_button(app)
    replay.on_press(replay)
    assert {"苹果", "梨", "不会，看答案"} <= set(deck_texts(app))
    skip.on_press(skip)
    assert deck.skipped_audio == 0
    exposure.record.assert_not_called()
    sitting.record.assert_not_called()
    choice = button(app, "苹果")
    choice.on_press(choice)
    choice.on_press(choice)
    replay.on_press(replay)
    assert app.platform.play.await_count == 2
    assert deck.correct == 1 and not deck.pending
    exposure.record.assert_called_once()
    assert exposure.record.call_args.kwargs["audio_played"] is True
    sitting.record.assert_called_once()


def test_deck_playback_receipt_is_local_to_one_serving_and_survives_a_failed_replay(preview_app):
    from datetime import datetime, timezone

    app = run_loop(preview_app)
    deck, exposure, _ = listening_deck(app, count=2)
    first = deck.current
    app.platform.play.side_effect = [None, ValueError("voice lost")]
    drain(app)
    replay = replay_button(app)
    replay.on_press(replay)
    with pytest.raises(ValueError):
        deck.skip_unheard(first)
    choice = button(app, "苹果")
    choice.on_press(choice)
    assert exposure.record.call_args.kwargs["audio_played"] is True
    now = datetime.now(timezone.utc)
    second = deck.next(now)
    assert first is not second
    deck.note_playback(first)
    deck.answer("苹果", now)
    assert "audio_played" not in exposure.record.call_args.kwargs


def test_skip_unheard_advances_without_exposure_and_ignores_old_autoplay(preview_app):
    app = run_loop(preview_app)
    deck, exposure, sitting = listening_deck(app, count=2)
    skip = button(app, "跳过听力")
    skip.on_press(skip)
    skip.on_press(skip)
    assert deck.served == 2 and deck.skipped_audio == 1
    assert "苹果" not in deck_texts(app)
    skip = button(app, "跳过听力")
    skip.on_press(skip)
    drain(app)
    assert "练习 0 题 · 答对 0 题 · 跳过听力 2 题" in deck_texts(app)
    app.platform.play.assert_not_awaited()
    assert not deck.pending
    exposure.record.assert_not_called()
    sitting.record.assert_not_called()


def test_optional_kana_audio_does_not_hide_the_choices(preview_app):
    app = run_loop(preview_app)
    deck, _, _ = listening_deck(app, kana=True)
    assert "苹果" in deck_texts(app) and "跳过听力" not in deck_texts(app)
    with pytest.raises(ValueError):
        deck.skip_unheard(deck.current)
    drain(app)


def test_deck_manual_play_supersedes_pending_autoplay_and_self_check_waits(preview_app):
    app = run_loop(preview_app)
    deck, exposure, sitting = listening_deck(app, mode="self")
    assert "原始题面" not in deck_texts(app)
    replay = replay_button(app)
    replay.on_press(replay)
    drain(app)
    app.platform.play.assert_awaited_once_with("りんご")
    assert "跳过听力" not in deck_texts(app)
    assert not deck.skipped_audio
    exposure.record.assert_not_called()
    sitting.record.assert_not_called()


def test_failed_manual_wake_does_not_unlock_deck_or_let_autoplay_replace_it(preview_app):
    app = run_loop(preview_app)
    deck, exposure, sitting = listening_deck(app)
    tasks = []
    app.loop.create_task = tasks.append

    def reject(_callback):
        raise RuntimeError("cannot wake")

    app.loop.call_soon = reject
    replay = replay_button(app)
    replay.on_press(replay)
    app.loop.call_soon = app.callbacks.append
    drain(app)
    asyncio.run(tasks.pop())
    app.platform.play.assert_not_awaited()
    assert "播放未完成，可重试或跳过听力。" in deck_texts(app)
    assert "苹果" not in deck_texts(app)
    retry = replay_button(app)
    retry.on_press(retry)
    assert app.callbacks
    drain(app)
    asyncio.run(tasks.pop())
    app.platform.play.assert_awaited_once_with("りんご")
    assert "苹果" in deck_texts(app) and not deck.skipped_audio
    exposure.record.assert_not_called()
    sitting.record.assert_not_called()


def test_deck_result_arriving_after_background_does_not_unlock(preview_app, monkeypatch):
    app = run_loop(preview_app)
    app.activity_visibility = Mock()
    monkeypatch.setattr(KanaMemory, "flush_drafts", Mock(return_value=True))

    async def background(_text):
        KanaMemory._visibility_changed(app, False)

    app.platform.play = background
    _, exposure, _ = listening_deck(app)
    drain(app)
    assert "苹果" not in deck_texts(app)
    exposure.record.assert_not_called()


@pytest.mark.parametrize("queued", [False, True])
def test_word_playback_interrupted_by_background_cannot_mark_heard(preview_app, monkeypatch, queued):
    app = run_loop(preview_app)
    app.activity_visibility = Mock()
    show(app, word())
    flush = Mock(return_value=True)
    monkeypatch.setattr(KanaMemory, "flush_drafts", flush)
    app.platform.stop = Mock(side_effect=RuntimeError("unavailable"))

    def interrupt():
        KanaMemory._visibility_changed(app, False)
        KanaMemory._visibility_changed(app, True)

    if queued:
        interrupt()
    else:
        async def playing(_text):
            interrupt()

        app.platform.play.side_effect = playing
    drain(app)
    assert app.platform.play.await_count == (0 if queued else 1)
    assert not _ks.question_audio_ok(app)
    flush.assert_called_once_with(app)
    app.platform.stop.assert_called_once_with()
    app.platform.play.side_effect = None
    asyncio.run(button(app, "播放词语").on_press(None))
    assert _ks.question_audio_ok(app)
    interrupt()
    assert _ks.question_audio_ok(app)


def test_listening_word_plays_once_with_the_buttons_text_and_records_audio_ok(preview_app):
    app = run_loop(preview_app)
    show(app, word())
    assert app.page == "word_question" and not _ks.question_audio_ok(app)
    app.platform.play.assert_not_awaited()  # Not before the page is drawn.
    drain(app)
    app.platform.play.assert_awaited_once_with("かな")
    assert _ks.question_audio_ok(app)
    app._checkpoint.assert_called()
    app.alert.assert_not_called()
    app.store.record_review.assert_not_called()
    # A repaint of the same question does not replay.
    KanaMemory.show_word_question(app, "repaint")
    drain(app)
    app.platform.play.assert_awaited_once()
    # The manual button stays and replays the same text.
    asyncio.run(button(app, "播放词语").on_press(None))
    assert [call.args for call in app.platform.play.await_args_list] == [("かな",), ("かな",)]


def test_repaint_after_a_fresh_render_resets_audio_ok_still_does_not_replay(preview_app):
    app = run_loop(preview_app)
    show(app, word())
    drain(app)
    show(app, word())  # show_question again (e.g. a settings change) resets audio_ok.
    drain(app)
    app.platform.play.assert_awaited_once()


def test_next_question_plays(preview_app):
    app = run_loop(preview_app)
    first, second = word(), word(reading="なか")
    show(app, first, second)
    drain(app)
    show(app, first, second, index=1)
    drain(app)
    assert [call.args for call in app.platform.play.await_args_list] == [("かな",), ("なか",)]


@pytest.mark.parametrize("kind", ["word_meaning_kana", "kana_choice", "kana_romaji", "romaji_kana", "romaji_kana_full"])
def test_visible_prompts_stay_silent(preview_app, kind):
    app = run_loop(preview_app)
    render(app, kind)
    drain(app)
    app.platform.play.assert_not_awaited()


def test_failed_start_is_quiet_and_leaves_the_question_as_a_failed_manual_play(preview_app):
    app = run_loop(preview_app)
    app.platform.play.side_effect = RuntimeError("No Japanese voice")
    show(app, word())
    drain(app)
    app.platform.play.assert_awaited_once()
    app.alert.assert_not_called()
    assert app.page == "word_question" and not _ks.question_audio_ok(app)
    KanaMemory.show_word_question(app, "repaint")
    drain(app)
    app.platform.play.assert_awaited_once()  # Not retried on a repaint.
    # The visible button still reports the usual error, and leaves the same state.
    asyncio.run(button(app, "播放词语").on_press(None))
    app.alert.assert_called_once_with("No Japanese voice")
    assert not _ks.question_audio_ok(app)


def test_leaving_before_the_start_drops_it_and_showing_again_plays(preview_app):
    app = run_loop(preview_app)
    show(app, word())
    app.screen("home", "今日")
    drain(app)
    app.platform.play.assert_not_awaited()
    show(app, word())
    drain(app)
    app.platform.play.assert_awaited_once_with("かな")


def test_answer_autoplay_still_plays_after_an_autoplayed_prompt(preview_app):
    app = run_loop(preview_app)
    show(app, word())
    drain(app)
    for kana in "かな":
        app.append_word_key(kana)
    button(app, "提交答案").on_press(None)
    drain(app)
    assert app.page == "feedback" and _ks.answer_correct(app)
    assert [call.args for call in app.platform.play.await_args_list] == [("かな",), ("かな",)]
    app.store.record_review.assert_not_called()


@pytest.mark.parametrize("kind,plays", [("kana_handwriting", True), ("romaji_handwriting", False)])
def test_ink_page_plays_only_the_heard_handwriting_kind(preview_app, kind, plays):
    app = run_loop(preview_app)
    record = RECORDS[0]
    _ks.set_question(app, Question(record["id"], kind, "hiragana", "", record["hiragana"], audio_text=record["hiragana"],
                            metadata={"kana_symbol": record["hiragana"], "romaji": record["romaji"], "content_version": "test"}))
    app.page = "ink_question"
    _ks.set_question_audio_ok(app, kind != "kana_handwriting")
    KanaMemory._autoplay_question_prompt(app)
    drain(app)
    if not plays:
        app.platform.play.assert_not_awaited()
        return
    automatic = app.platform.play.await_args
    assert _ks.question_audio_ok(app)
    app._page_token += 1
    KanaMemory._autoplay_question_prompt(app)
    drain(app)
    asyncio.run(app.play_question_audio(None))  # The 播放声音 button.
    assert app.platform.play.await_count == 2 and app.platform.play.await_args == automatic
