"""Kana practice session position, queue, checkpoint/resume, drafts and wait state (design 13, S6.2 A1).

Pinned on pre-S6.2 app.py through tests/support/kana_support.py before S6.2 moves
those 21 attributes and session/checkpoint/resume store logic into
kana_practice.model.KanaSession + kana_practice.session.KanaPracticeSession.

Public: synthetic questions and temporary stores only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory.app import KanaMemory
from kanamemory.domain import Question, StudyStore
from kanamemory.feedback_context import capture_feedback_context
from kanamemory.navigation import BackStack
from kanamemory.romaji_input_ui import restore_word_converter, word_converter
from kanamemory import ui_components as u
from support import kana_support as ks
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, text_of


def _kana_q(cid="kana-shi", kind="kana_romaji", *, answer="shi", symbol="し", romaji="shi",
            script="hiragana", options=()):
    return Question(
        cid, kind, script, "", answer, options=list(options), audio_text=symbol,
        metadata={"kana_symbol": symbol, "romaji": romaji, "meaning_hint": "poem", "content_version": "test"},
    )


def _word_q(cid="word-asa", kind="word_kana", *, answer="あさ", romaji="asa",
            options=("あ", "さ", "き"), script="hiragana"):
    return Question(
        cid, kind, script, "", answer, options=list(options), audio_text=answer,
        metadata={"kana_symbol": answer, "romaji": romaji, "meaning_hint": "morning",
                  "word_table": "partial", "content_version": "test"},
    )


def _word_romaji_q(cid="word-asa", *, kana="あさ", romaji="asa"):
    return Question(
        cid, "word_romaji", "hiragana", "", romaji, options=[romaji, "aka"], audio_text=kana,
        metadata={"kana_answer": kana, "romaji": romaji, "meaning_hint": "morning",
                  "word_romaji_drill": True, "content_version": "test"},
    )


def _wire(app, store=None):
    if store is not None:
        app.store = store
    for name in (
        "_attempt_key", "_mark_lookup_assisted", "_checkpoint", "_checkpoint_mark",
        "_checkpoint_failed", "_clear_busy_notice", "_lazy_practice_questions",
        "_session_assisted", "_word_romaji_submission", "_word_spelling_plan",
        "_practice_only_rows", "_go_on_after_practice", "_dispatch_after_answer",
        "_queue_kinds", "_reconcile_practice_kinds", "_prepared_pending",
        "_join_collecting_round", "_cancel_review_wait", "_autoplay_question_prompt",
        "_kana_draft", "_kana_draft_key", "_keystroke_checkpoint", "flush_kana_draft",
        "flush_drafts", "save_material_reference_draft", "_apply_text_input",
        "play_question_audio", "reveal_answer", "practice_answer_heading",
        "resume_practice", "save_rating", "_sync_back_handler", "_update_chrome",
        "show_word_question", "show_reverse_word_question", "_refresh_word_romaji_units",
        "choose_word_romaji_unit", "delete_word_romaji_unit", "submit_word_romaji",
        "change_romaji_answer", "append_word_key", "delete_word_key",
        "continue_spaced_practice", "_tick_review_wait", "replace_content_question",
        "show_practice_setup", "show_word_drill_setup", "show_practice_hub",
        "show_progress", "_open_practice_deck",
    ):
        fn = getattr(KanaMemory, name)
        setattr(app, name, MethodType(getattr(fn, "__wrapped__", fn), app))
    app.show_question = MethodType(KanaMemory.show_question.__wrapped__, app)
    app.check_answer = MethodType(KanaMemory.check_answer.__wrapped__, app)
    app.show_home = Mock()
    app.show_practice_setup = Mock()
    app.show_word_drill_setup = Mock()
    app.show_practice_hub = Mock()
    app.show_progress = Mock()
    app._open_practice_deck = Mock(return_value=False)
    app.repo.kana_list.return_value = [
        {"id": "kana-shi", "hiragana": "し", "katakana": "シ", "romaji": "shi", "category": "basic"},
        {"id": "kana-a", "hiragana": "あ", "katakana": "ア", "romaji": "a", "category": "basic"},
        {"id": "kana-sa", "hiragana": "さ", "katakana": "サ", "romaji": "sa", "category": "basic"},
    ]
    app.repo.get_kana.side_effect = lambda cid: {
        "kana-shi": {"id": "kana-shi", "hiragana": "し", "katakana": "シ", "romaji": "shi", "category": "basic"},
        "kana-a": {"id": "kana-a", "hiragana": "あ", "katakana": "ア", "romaji": "a", "category": "basic"},
        "kana-sa": {"id": "kana-sa", "hiragana": "さ", "katakana": "サ", "romaji": "sa", "category": "basic"},
    }.get(cid)
    app.repo.get_word.return_value = None
    app.platform.play = AsyncMock(return_value=None)
    app.platform.stop = Mock()
    app.platform.set_back_enabled = Mock()
    app.platform.tts_ready = True
    app.model_state = "ready"
    app._audio_serial = 0
    app._ink_revision = 0
    app._paint_handle = None
    app._active_stroke = None
    app._review_wait_handle = None
    app._navigating = False
    app._view_key = None
    app.title_label = View(text="")
    app.header_back_slot = View()
    app.header_back_button = View(text="‹")
    app.content_slot = View()
    app._page_scroll = None
    app.practice_preview_slot = View()
    app.back_stack = BackStack()
    app.main_window = SimpleNamespace(size=SimpleNamespace(width=440, height=820))
    app._practice_preferences = {
        "kind": "综合自适应练习", "script": "平假名", "word_table": "部分假名（较容易）",
        "research": False, "mixed_kinds": ["kana_choice", "kana_romaji", "romaji_kana", "word_kana", "word_romaji"],
    }
    return app


def test_show_question_upgrades_frozen_snapshot_and_sets_session_fields(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire(question_app, store=store)
        q = _kana_q(kind="kana_romaji", script="katakana", symbol="シ", romaji="shi")
        q.metadata["practice_config"] = {"include_research": True, "word_table": "full"}
        sid = store.start_session([q])
        ks.set_session_id(app, sid)
        ks.set_questions(app, [q])
        ks.set_question_index(app, 0)
        ks.set_session_right(app, 0)

        app.show_question()
        assert app.page == "question"
        assert ks.question(app).content_id == "kana-shi"
        assert ks.script(app) == "katakana"
        assert ks.research_enabled(app) is True
        assert ks.use_full_keyboard(app) is True
        assert ks.romaji_answer(app) == ""


def test_show_question_blocked_wait_and_done_states(tmp_path, question_app, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire(question_app, store=store)
        q = _kana_q(kind="kana_romaji")
        sid = store.start_session([q])
        store.save_session_progress(sid, 0, 0, [], {})
        ks.set_session_id(app, sid)
        ks.set_questions(app, store.get_session_questions(sid))
        ks.set_question_index(app, 0)
        ks.set_session_right(app, 0)

        pending = store.load_session_progress()
        # settings_blocked -> session_wait
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: {**pending, "settings_blocked": True})
        app.show_question()
        assert app.page == "session_wait"
        assert "暂停" in app.title

        # dependency_blocked -> dependency_wait
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: {
            **pending, "dependency_blocked": True, "blocked_prerequisites": ["kana:kana-a:hiragana"],
        })
        app.show_question()
        assert app.page == "dependency_wait"
        assert "あ" in text_of(app.body)

        # waiting_until_utc -> session_wait with _review_wait_until and _review_wait_checked=False
        due = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: {
            **pending, "waiting_until_utc": due,
        })
        app.show_question()
        assert app.page == "session_wait"
        assert ks.review_wait_until(app) is not None
        assert ks.review_wait_checked(app) is False

        # Completed queue -> session_done
        monkeypatch.setattr(store, "prepare_next_question", lambda *a, **kw: None)
        app.show_question()
        assert app.page == "session_done"
        assert ks.question_index(app) == 1


def test_checkpoint_saves_drafts_deduplicates_and_merges_away_assisted(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire(question_app, store=store)
        q = _kana_q(kind="kana_romaji")
        sid = store.start_session([q])
        ks.set_session_id(app, sid)
        ks.set_questions(app, store.get_session_questions(sid))
        ks.set_question_index(app, 0)
        ks.set_session_right(app, 0)
        app.show_question()

        ks.set_romaji_answer(app, "sh")
        app._checkpoint()
        saved = store.load_session_progress()
        assert saved["state"]["romaji_answer"] == "sh"
        assert ks.checkpoint_saved_mark(app) is not None

        # Identical second checkpoint skips DB write via dedup mark
        rev_before = store.read_revision()
        app._checkpoint()
        assert store.read_revision() == rev_before

        # Away page merges new assisted indices without overwriting draft
        app.page = "home"
        ks.assisted_attempts(app).add((sid, 0))
        app._checkpoint()
        after_away = store.load_session_progress()
        assert after_away["assisted_indices"] == [0]
        assert after_away["state"]["romaji_answer"] == "sh"

        # Completed queue clears checkpoint
        app.page = "session_done"
        ks.set_question_index(app, 1)
        app._checkpoint()
        assert store.load_session_progress() is None


def test_resume_practice_restores_draft_and_audio_preservation(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire(question_app, store=store)
        q = _word_q(kind="word_kana")
        sid = store.start_session([q])
        store.save_session_progress(sid, 0, 0, [], {
            "page": "word_question", "word_answer": "あ", "question_audio_ok": True,
            "use_full_keyboard": True, "word_conversion_source": "sa",
            "word_conversion_convention": "reading", "word_used_conversion": True,
        })

        # Normal reopen: draft & conversion restored, audio gate stays False (fresh playback required)
        app.resume_practice(preserve_audio=False)
        assert app.page == "word_question"
        assert ks.session_id(app) == sid
        assert ks.word_answer(app) == "あ"
        assert ks.word_conversion_source(app) == "sa"
        assert ks.word_used_conversion(app) is True
        assert ks.question_audio_ok(app) is False
        assert ks.restoring_practice(app) is False

        # Re-save with question_audio_ok=True and resume with preserve_audio=True (append path)
        store.save_session_progress(sid, 0, 0, [], {
            "page": "word_question", "word_answer": "あ", "question_audio_ok": True,
            "use_full_keyboard": True,
        })
        app.resume_practice(preserve_audio=True)
        assert ks.question_audio_ok(app) is True


def test_word_romaji_unit_selection_delete_and_submit(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        store.practice_lane = "word_romaji"
        app = _wire(question_app, store=store)
        q = _word_romaji_q()
        sid = store.start_session([q])
        ks.set_session_id(app, sid)
        ks.set_questions(app, store.get_session_questions(sid))
        ks.set_question_index(app, 0)
        ks.set_session_right(app, 0)
        app.show_question()

        assert ks.word_romaji_unit_mode(app) is True
        assert ks.word_romaji_parts(app) == []
        plan = ks.word_romaji_plan(app)
        assert plan and len(plan["units"]) == 2

        cur_q = ks.question(app)
        app.choose_word_romaji_unit(plan["units"][0]["answer"], cur_q, 0)
        assert ks.word_romaji_parts(app) == [plan["units"][0]["answer"]]
        app.delete_word_romaji_unit()
        assert ks.word_romaji_parts(app) == []

        for idx, unit in enumerate(plan["units"]):
            app.choose_word_romaji_unit(unit["answer"], cur_q, idx)
        app.submit_word_romaji()
        assert app.page == "feedback"
        assert ks.answer_correct(app) is True


def test_word_converter_apply_rollback_and_restore(question_app):
    app = _wire(question_app)
    q = _word_q(kind="word_kana")
    ks.set_question(app, q)
    ks.set_word_answer(app, "")
    app.word_answer_label = View(text="＿")
    app.page = "word_question"
    app._checkpoint = Mock(return_value=True)

    word_converter(app, u, q)
    assert ks.word_conversion_source(app) == ""
    assert ks.word_conversion_convention(app) == "reading"
    assert ks.word_used_conversion(app) is False

    composer = app._word_converter
    composer.source_input.value = "asa"
    composer.change()
    assert ks.word_conversion_source(app) == "asa"
    assert ks.word_used_conversion(app) is True

    # Apply failure rolls back word_answer and word_conversion_source
    app._checkpoint.return_value = False
    composer.commit_value()
    assert ks.word_answer(app) == ""
    assert ks.word_conversion_source(app) == "asa"

    # Successful apply commits word_answer and clears source
    app._checkpoint.return_value = True
    composer.commit_value()
    assert ks.word_answer(app) == "あさ"
    assert ks.word_conversion_source(app) == ""

    # Restore rehydrates conversion draft and exposed flag
    restore_word_converter(app, {
        "word_conversion_source": "ka", "word_conversion_convention": "keyboard",
        "word_used_conversion": False,
    })
    assert ks.word_conversion_source(app) == "ka"
    assert ks.word_conversion_convention(app) == "keyboard"
    assert ks.word_used_conversion(app) is True


def test_feedback_context_captures_session_position_and_drafts_unchanged(question_app):
    app = _wire(question_app)
    q = _kana_q(kind="kana_romaji")
    ks.set_session_id(app, "sess-42")
    ks.set_questions(app, [q])
    ks.set_question_index(app, 0)
    ks.set_session_right(app, 3)
    ks.set_question(app, q)
    ks.set_script(app, "hiragana")
    ks.set_use_full_keyboard(app, True)
    ks.set_romaji_answer(app, "sh")
    app.page = "question"
    app.root = View()
    app.source_map = {}
    app.store.get_setting = Mock(return_value=None)
    app.store._db = None

    ctx = capture_feedback_context(app)
    p = ctx["practice"]
    assert p["session_id"] == "sess-42"
    assert p["question_index"] == 0
    assert p["session_right"] == 3
    assert p["script"] == "hiragana"
    assert p["use_full_keyboard"] is True
    assert p["queue_length"] == 1
    assert p["draft"]["romaji_answer"] == "sh"
