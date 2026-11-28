"""Kana grading, feedback/status pages and 16-arg record_review assembly (design 13, S6.3 A1).

Pinned on pre-S6.3 app.py through tests/support/kana_support.py before S6.3 moves
grading, feedback/status display models, C4 pages and rating assembly into
kana_practice.display / answering / ui.

Public: synthetic questions and temporary stores only.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

from kanamemory import app as app_module
from kanamemory.app import KanaMemory
from kanamemory.domain import Question, StudyStore
from kanamemory.navigation import BackStack
from support import kana_support as ks
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants, text_of


def buttons(app):
    return {v.text: v for v in descendants(app.body) if getattr(v, "on_press", None)}


def _kana_q(cid="kana-shi", kind="kana_choice", *, answer="shi", symbol="し", romaji="shi",
            options=("shi", "ki", "i"), metadata_extra=None):
    meta = {"kana_symbol": symbol, "romaji": romaji, "meaning_hint": "poem", "content_version": "test"}
    if metadata_extra:
        meta.update(metadata_extra)
    return Question(cid, kind, "hiragana", "", answer, options=list(options), audio_text=symbol, metadata=meta)


def _word_q(cid="word-asa", kind="word_kana", *, answer="あさ", romaji="asa",
            options=("あ", "さ", "き"), metadata_extra=None):
    meta = {"kana_symbol": answer, "romaji": romaji, "meaning_hint": "morning",
            "word_table": "partial", "content_version": "test"}
    if metadata_extra:
        meta.update(metadata_extra)
    return Question(cid, kind, "hiragana", "", answer, options=list(options), audio_text=answer, metadata=meta)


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
        "_set_queue_kind_policy", "_open_practice_deck",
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
        "research": False, "scopes": ("清音",),
        "mixed_kinds": ["kana_choice", "kana_romaji", "romaji_kana", "word_kana"],
    }
    return app


def test_kana_feedback_labels_correct_wrong_correction_and_revealed(question_app, monkeypatch):
    app = _wire(question_app)
    app._checkpoint = Mock()
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 100.0)

    # Correct normal kana -> 4 rating buttons
    q = _kana_q()
    ks.set_questions(app, [q])
    ks.set_question(app, q)
    ks.set_question_started(app, 98.0)
    ks.set_question_audio_ok(app, True)
    ks.set_answer_revealed(app, False)
    ks.set_answer_submitted_at(app, None)
    app.page = "question"
    app.check_answer("shi")
    assert app.page == "feedback" and app.title == "作答结果"
    assert {"再学一次", "有些困难", "记住了", "很轻松"} <= set(buttons(app))

    # Wrong kana -> only 再学一次
    ks.set_answer_submitted_at(app, None)
    app.page = "question"
    app.check_answer("ki")
    assert "再学一次" in buttons(app)
    assert "记住了" not in buttons(app)

    # Correct spelling correction -> 已改对，稍后再复习
    q_corr = _kana_q(metadata_extra={"spelling_correction_of": "word-asa"})
    ks.set_questions(app, [q_corr])
    ks.set_question(app, q_corr)
    ks.set_answer_submitted_at(app, None)
    ks.set_answer_revealed(app, False)
    app.page = "question"
    app.check_answer("shi")
    assert "已改对，稍后再复习" in buttons(app)
    assert "记住了" not in buttons(app)


def test_word_feedback_notes_and_save_button(question_app, monkeypatch):
    app = _wire(question_app)
    app._checkpoint = Mock()
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 100.0)

    # Conversion-assisted word -> conversion note + 保存并继续
    q = _word_q()
    ks.set_questions(app, [q])
    ks.set_question(app, q)
    ks.set_question_started(app, 99.0)
    ks.set_question_audio_ok(app, True)
    ks.set_answer_revealed(app, False)
    ks.set_word_used_conversion(app, True)
    ks.set_answer_submitted_at(app, None)
    app.page = "word_question"
    app.check_answer("あさ")
    assert app.page == "feedback" and app.title == "拼写反馈"
    assert "转换辅助 · 本题不调整假名间隔" in text_of(app.body)
    assert "保存并继续" in buttons(app)
    assert "再学一次" not in buttons(app)

    # Revealed word -> revealed note
    ks.set_word_used_conversion(app, False)
    ks.set_answer_revealed(app, True)
    ks.set_answer_submitted_at(app, None)
    app.page = "word_question"
    app.check_answer("")
    assert "本次不计入假名掌握记录。" in text_of(app.body)


def test_save_rating_records_16_args_and_handles_word_and_kana(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire(question_app, store=store)
        q1 = _kana_q(kind="kana_choice")
        q2 = _word_q(kind="word_kana")
        sid = store.start_session([q1, q2])
        qs = store.get_session_questions(sid)
        ks.set_session_id(app, sid)
        ks.set_questions(app, qs)
        ks.set_question_index(app, 0)
        ks.set_session_right(app, 0)
        ks.set_question(app, qs[0])
        ks.set_question_audio_ok(app, True)
        ks.set_answer_revealed(app, False)
        ks.set_answer_correct(app, True)
        ks.set_answered_text(app, "shi")
        frozen = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc).isoformat()
        ks.set_answer_submitted_at(app, frozen)
        ks.set_answer_duration_ms(app, 2100)
        app.page = "feedback"
        app.show_question = Mock()

        app.save_rating(3)
        assert not app.alert.called
        assert ks.question_index(app) == 1
        assert ks.session_right(app) == 1
        history = store.review_history(limit=5, include_states=False)
        assert len(history) == 1
        ev = history[0]
        assert (ev["content_id"], ev["skill"], ev["rating"], ev["outcome"],
                ev["assisted"], ev["duration_ms"], ev["occurred_at_utc"]) == (
            "kana-shi", "kana_choice", 3, "correct", False, 2100, frozen
        )

        # Word practice rating (rating normalized to None)
        ks.set_question(app, qs[1])
        ks.set_question_audio_ok(app, True)
        ks.set_answer_revealed(app, False)
        ks.set_answer_correct(app, True)
        ks.set_answered_text(app, "あさ")
        ks.set_answer_submitted_at(app, frozen)
        ks.set_answer_duration_ms(app, 3200)
        app.page = "feedback"
        app.save_rating(4)
        assert not app.alert.called
        assert ks.question_index(app) == 2
        assert ks.session_right(app) == 2


def test_save_rating_database_locked_keeps_position_and_alerts(tmp_path, question_app, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire(question_app, store=store)
        q = _kana_q(kind="kana_choice")
        sid = store.start_session([q])
        qs = store.get_session_questions(sid)
        ks.set_session_id(app, sid)
        ks.set_questions(app, qs)
        ks.set_question_index(app, 0)
        ks.set_question(app, qs[0])
        ks.set_question_audio_ok(app, True)
        ks.set_answer_revealed(app, False)
        ks.set_answer_correct(app, True)
        ks.set_answered_text(app, "shi")
        ks.set_answer_submitted_at(app, datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc).isoformat())
        app.page = "feedback"

        import sqlite3
        monkeypatch.setattr(store, "record_review", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        app.save_rating(3)
        assert app.alert.called and "数据库正忙" in app.alert.call_args.args[0]
        assert ks.question_index(app) == 0


def test_status_pages_done_word_drill_and_blocked(tmp_path, question_app, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        store.practice_lane = "word_romaji"
        app = _wire(question_app, store=store)
        ks.set_session_id(app, None)
        ks.set_questions(app, [_word_q()])
        ks.set_question_index(app, 1)
        ks.set_session_right(app, 1)
        app.show_question()
        assert app.page == "session_done" and app.title == "本组单词完成"
        assert "完成 1 词 · 答对 1 词" in text_of(app.body)
        assert "再练一组单词" in buttons(app)
