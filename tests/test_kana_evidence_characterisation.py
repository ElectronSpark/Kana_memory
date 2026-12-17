"""Kana practice timing & anti-leak evidence pinned as it works today (design 13, S6.1 A1).

Every timing, playback-gate, reveal/lookup-assistance, back-from-feedback taint,
feedback-editor timer pause, exposure propagation, checkpoint/resume timing
preservation, reset clearing and feedback-context capture invariant is verified
through tests/support/kana_support.py before S6.1 moves those 10 attributes out
of KanaMemory into kana_practice.evidence.AttemptEvidence.

Public: synthetic questions and temporary stores only.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import app as app_module
from kanamemory.app import KanaMemory
from kanamemory.domain import Question, StudyStore
from kanamemory.feedback_context import capture_feedback_context
from kanamemory.feedback_lifecycle import FeedbackLifecycleMixin
from kanamemory.navigation import BackStack, PageState
from support import kana_support as ks
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, text_of


def _kana_q(cid="kana-shi", kind="kana_choice", *, answer="shi", prompt="", options=("shi", "ki", "i"),
            audio_text="し", symbol="し", romaji="shi"):
    return Question(
        cid, kind, "hiragana", prompt, answer, options=list(options), audio_text=audio_text,
        metadata={"kana_symbol": symbol, "romaji": romaji, "meaning_hint": "poem", "content_version": "test"},
    )


def _word_q(cid="word-1", kind="word_kana", *, answer="あさ", options=("あ", "さ", "き")):
    return Question(
        cid, kind, "hiragana", "", answer, options=list(options), audio_text=answer,
        metadata={"kana_symbol": answer, "romaji": "asa", "meaning_hint": "morning",
                  "word_table": "partial", "content_version": "test"},
    )


def _wire_practice(app, store=None):
    """Attach real KanaMemory practice methods needed for timing/evidence characterisation."""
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
    ):
        fn = getattr(KanaMemory, name)
        setattr(app, name, MethodType(getattr(fn, "__wrapped__", fn), app))
    app.show_question = MethodType(KanaMemory.show_question.__wrapped__, app)
    app.check_answer = MethodType(KanaMemory.check_answer.__wrapped__, app)
    app._go_back_navigate = MethodType(KanaMemory._go_back_navigate, app)
    app.show_home = Mock()
    app.repo.kana_list.return_value = [{"id": "kana-shi", "hiragana": "し", "katakana": "シ",
                                        "romaji": "shi", "category": "basic"}]
    app.repo.get_kana.return_value = {"id": "kana-shi", "hiragana": "し", "katakana": "シ",
                                      "romaji": "shi", "category": "basic"}
    app.repo.get_word.return_value = None
    app.platform.play = AsyncMock(return_value=None)
    app.platform.stop = Mock()
    app.platform.set_back_enabled = Mock()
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
    return app


def test_show_question_initialises_timing_audio_gate_and_revealed_from_assisted(question_app, monkeypatch):
    app = _wire_practice(question_app)
    app.store.load_session_progress.return_value = None
    app.store.get_session_questions.return_value = []
    app.store.save_session_progress = Mock()
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 100.5)

    # Visual question: audio_ok True, timing fresh, not revealed.
    ks.set_questions(app, [_kana_q(kind="kana_choice")])
    ks.set_question_index(app, 0)
    app.show_question()
    assert ks.question_started(app) == 100.5
    assert ks.answer_submitted_at(app) is None
    assert ks.answer_duration_ms(app) == 0
    assert ks.question_audio_ok(app) is True
    assert ks.answer_revealed(app) is False
    assert ks.answered_text(app) is None

    # Listening question already marked assisted: audio_ok False, revealed True.
    ks.assisted_attempts(app).add(("session", 0))
    ks.set_questions(app, [_word_q(kind="word_kana")])
    app.show_question()
    assert ks.question_audio_ok(app) is False
    assert ks.answer_revealed(app) is True


def test_play_question_audio_gates_only_matching_token_and_serial(question_app):
    app = _wire_practice(question_app)
    ks.set_questions(app, [_word_q(kind="word_kana")])
    ks.set_question(app, ks.questions(app)[0])
    ks.set_question_audio_ok(app, False)
    app._checkpoint = Mock()

    # Matching token/question/serial marks audio ok and checkpoints.
    asyncio.run(app.play_question_audio())
    assert ks.question_audio_ok(app) is True
    assert app._checkpoint.call_count == 1

    # Stale serial after play starts must NOT set question_audio_ok.
    ks.set_question_audio_ok(app, False)
    app._checkpoint.reset_mock()

    async def bump_serial(text):
        app._audio_serial += 1

    app.platform.play = AsyncMock(side_effect=bump_serial)
    asyncio.run(app.play_question_audio())
    assert ks.question_audio_ok(app) is False
    assert app._checkpoint.call_count == 0


def test_reveal_answer_requires_audio_then_marks_assisted_and_answered(question_app, monkeypatch):
    app = _wire_practice(question_app)
    ks.set_questions(app, [_word_q(kind="word_kana")])
    ks.set_question(app, ks.questions(app)[0])
    app.page = "word_question"
    app._checkpoint = Mock()
    ks.set_question_audio_ok(app, False)
    ks.set_answer_revealed(app, False)

    app.reveal_answer()
    assert app.alert.called and app.page == "word_question"
    assert ks.answer_revealed(app) is False

    app.alert.reset_mock()
    ks.set_question_audio_ok(app, True)
    ks.set_question_started(app, 50.0)
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 52.5)
    app.reveal_answer()
    assert app.page == "feedback"
    assert ks.answer_revealed(app) is True
    assert ks.answer_correct(app) is False
    assert ks.answered_text(app) == ""
    assert ks.answer_submitted_at(app) is not None
    assert ks.answer_duration_ms(app) == 2500
    assert ("session", 0) in ks.assisted_attempts(app)
    assert ("session", 0) in ks.answered_attempts(app)


def test_check_answer_freezes_submission_timing_once_and_sets_feedback_audio(question_app, monkeypatch):
    app = _wire_practice(question_app)
    ks.set_questions(app, [_kana_q(kind="kana_choice")])
    ks.set_question(app, ks.questions(app)[0])
    app.page = "question"
    app._checkpoint = Mock()
    ks.set_question_audio_ok(app, True)
    ks.set_answer_revealed(app, False)
    ks.set_question_started(app, 10.0)
    ks.set_answer_submitted_at(app, None)
    ks.set_answer_duration_ms(app, 0)
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 13.75)

    app.check_answer("shi")
    assert app.page == "feedback"
    assert ks.answer_correct(app) is True
    assert ks.answered_text(app) == "shi"
    first_ts = ks.answer_submitted_at(app)
    assert first_ts is not None
    assert ks.answer_duration_ms(app) == 3750
    assert ks.feedback_audio_text(app) == "シ"
    assert ("session", 0) in ks.answered_attempts(app)
    assert ("session", 0) not in ks.assisted_attempts(app)

    # Re-entering check_answer with an already frozen timestamp preserves the original timing.
    app.page = "question"
    monkeypatch.setattr(app_module.time, "monotonic", lambda: 99.0)
    app.check_answer("shi")
    assert ks.answer_submitted_at(app) == first_ts
    assert ks.answer_duration_ms(app) == 3750


def test_lookup_assisted_taints_only_unanswered_question(question_app):
    app = _wire_practice(question_app)
    ks.set_questions(app, [_kana_q()])
    ks.set_question(app, ks.questions(app)[0])
    app.question_notice = View(text="")
    app.page = "question"
    app._checkpoint = Mock()
    ks.set_answer_revealed(app, False)

    app._mark_lookup_assisted()
    assert ("session", 0) in ks.assisted_attempts(app)
    assert ks.answer_revealed(app) is True
    assert "再学一次" in app.question_notice.text

    # Already answered attempt is never tainted by a post-answer lookup.
    ks.set_assisted_attempts(app, set())
    ks.set_answer_revealed(app, False)
    ks.answered_attempts(app).add(("session", 0))
    app.question_notice.text = ""
    app._mark_lookup_assisted()
    assert ("session", 0) not in ks.assisted_attempts(app)
    assert ks.answer_revealed(app) is False


def test_go_back_from_feedback_to_question_marks_assisted_and_clears_answered(question_app, monkeypatch):
    app = _wire_practice(question_app)
    monkeypatch.setattr(app_module, "FOCUSED_PAGES", frozenset())
    q = _kana_q()
    ks.set_questions(app, [q])
    ks.set_question(app, q)
    app.question_notice = View(text="")
    app.page = "feedback"
    app._checkpoint = Mock()
    app.store.is_content_available.return_value = True
    ks.set_answer_revealed(app, False)
    ks.answered_attempts(app).add(("session", 0))
    app.back_stack = BackStack()
    app.back_stack.pages.append(PageState(
        name="question", title="1/1", content=View(), key=("show_question", None), scroll=None, position=(0, 0),
        bindings={},
    ))

    app._go_back_navigate()
    assert app.page == "question"
    assert ("session", 0) in ks.assisted_attempts(app)
    assert ("session", 0) not in ks.answered_attempts(app)
    assert ks.answer_revealed(app) is True
    assert "再学一次" in app.question_notice.text


def test_feedback_lifecycle_pauses_and_resumes_question_timer(question_app, monkeypatch):
    app = _wire_practice(question_app)
    app.page = "question"
    ks.set_question(app, _kana_q())
    app._checkpoint = Mock(return_value=True)
    app._capture_page = Mock(return_value=PageState(
        name="question", title="t", content=View(), key=("q", None), scroll=None, position=(0, 0), bindings={},
    ))
    app.render_feedback_editor = Mock()
    app.platform.capture_feedback_screenshot = Mock(return_value=b"png")
    app._feedback_return_stack = []
    app._feedback_events = []
    app.source_map = {}
    app.main_window = SimpleNamespace(size=SimpleNamespace(width=440, height=820))
    app.root = View()
    app.begin_page_feedback = MethodType(FeedbackLifecycleMixin.begin_page_feedback, app)
    app._restore_feedback_page = MethodType(FeedbackLifecycleMixin._restore_feedback_page, app)
    app.return_from_feedback = MethodType(FeedbackLifecycleMixin.return_from_feedback, app)

    ks.set_question_started(app, 100.0)
    now = [110.0]
    monkeypatch.setattr("kanamemory.feedback_lifecycle.time.monotonic", lambda: now[0])
    app.begin_page_feedback()
    now[0] = 125.0  # 15 seconds spent inside feedback editor
    app.return_from_feedback()
    assert ks.question_started(app) == pytest.approx(115.0)


def test_save_rating_enforces_revealed_again_and_passes_frozen_timing(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire_practice(question_app, store=store)
        q = _kana_q(kind="kana_choice")
        sid = store.start_session([q])
        ks.set_session_id(app, sid)
        ks.set_questions(app, store.get_session_questions(sid))
        ks.set_question_index(app, 0)
        ks.set_question(app, ks.questions(app)[0])
        app.page = "feedback"
        ks.set_question_audio_ok(app, True)
        ks.set_answer_revealed(app, True)
        ks.set_answer_correct(app, False)
        ks.set_answered_text(app, "shi")
        frozen = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc).isoformat()
        ks.set_answer_submitted_at(app, frozen)
        ks.set_answer_duration_ms(app, 4200)

        # Revealed answer refuses rating != 1.
        app.save_rating(3)
        assert app.alert.called and ks.question_index(app) == 0

        # Rating 1 commits with the frozen timing and advances.
        app.alert.reset_mock()
        app.show_question = Mock()
        app.save_rating(1)
        assert not app.alert.called and ks.question_index(app) == 1
        row = store._db.execute("SELECT duration_ms, assisted, occurred_at_utc FROM review_event").fetchone()
        assert (row["duration_ms"], row["assisted"], row["occurred_at_utc"]) == (4200, 1, frozen)


def test_resume_practice_restores_frozen_feedback_timing_and_assisted_state(tmp_path, question_app):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app = _wire_practice(question_app, store=store)
        q = _kana_q(kind="kana_choice")
        sid = store.start_session([q])
        frozen = datetime(2026, 11, 28, 10, 30, tzinfo=timezone.utc).isoformat()
        store.save_session_progress(sid, 0, 0, [0], {
            "page": "feedback", "feedback_pending": True, "answer_revealed": True,
            "answered_text": "shi", "question_audio_ok": True,
            "submitted_at_utc": frozen, "answer_duration_ms": 1850, "answer_correct": False,
        })
        app.resume_practice()
        assert app.page == "feedback"
        assert ks.answer_submitted_at(app) == frozen
        assert ks.answer_duration_ms(app) == 1850
        assert ks.answer_revealed(app) is True
        assert ks.answer_correct(app) is False
        assert ("session", 0) not in ks.assisted_attempts(app)
        assert (sid, 0) in ks.assisted_attempts(app)


def test_route_kana_cold_reopen_keeps_choices_then_resumes_rating_once(tmp_path, question_app):
    from kanamemory import kana_practice_runtime, practice_round
    from kanamemory.practice_archive import archive_previous_rounds, archived_session

    path = tmp_path / "learner"
    app = _wire_practice(question_app)
    q = _kana_q()
    q.metadata["study_path_entry"] = "kana:kana-shi:hiragana"
    original_choices = q.options.copy()
    with StudyStore(path, time_zone="UTC") as store:
        app.store = store
        sid = store.start_session([q])
        store.save_session_progress(sid, 0, state={"page": "question"})

    with StudyStore(path, time_zone="UTC", upgrade_defaults=True) as store:
        app.store = store
        kana_practice_runtime.init_startup_state(app)
        assert archive_previous_rounds(store, keep_route_kana=True)["native"] == 0
        practice_round.enable(store)
        practice_round.begin(store)
        app.page = "home"
        app.resume_practice()
        assert app.page == "question"
        assert ks.question(app).options == original_choices
        app.check_answer(q.answer)
        assert app.page == "feedback"
        submitted = store.load_session_progress()["state"]
        assert submitted["feedback_pending"] and submitted["answered_text"] == q.answer
        assert archived_session(store, sid) is None
        assert not store._db.execute("SELECT 1 FROM review_event").fetchall()

    with StudyStore(path, time_zone="UTC", upgrade_defaults=True) as store:
        app.store = store
        kana_practice_runtime.init_startup_state(app)
        assert archive_previous_rounds(store, keep_route_kana=True)["native"] == 0
        practice_round.enable(store)
        practice_round.begin(store)
        app.page = "home"
        app.resume_practice()
        assert app.page == "feedback" and ks.question(app).options == original_choices
        assert ks.answer_submitted_at(app) == submitted["submitted_at_utc"]
        assert ks.answer_duration_ms(app) == submitted["answer_duration_ms"]
        assert not store._db.execute("SELECT 1 FROM session_answer").fetchall()
        app.show_question = Mock()
        app.save_rating(3)
        app.save_rating(3)
        assert store._db.execute("SELECT count(*) FROM review_event").fetchone()[0] == 1
        assert store._db.execute("SELECT count(*) FROM session_answer").fetchone()[0] == 1
        assert store.load_session_progress() is None


def test_feedback_context_captures_evidence_fields_unchanged(question_app):
    app = _wire_practice(question_app)
    ks.set_questions(app, [_kana_q()])
    ks.set_question(app, ks.questions(app)[0])
    app.page = "feedback"
    app.root = View()
    app.source_map = {}
    app.store.get_setting = Mock(return_value=None)
    app.store._db = None
    ks.set_answer_revealed(app, True)
    ks.set_answered_text(app, "ki")
    ks.set_answer_correct(app, False)
    ks.set_question_audio_ok(app, True)
    ks.assisted_attempts(app).add(("session", 0))
    ks.answered_attempts(app).add(("session", 0))

    ctx = capture_feedback_context(app)
    practice = ctx["practice"]
    assert practice["draft"]["answer_revealed"] is True
    assert practice["draft"]["answered_text"] == "ki"
    assert practice["draft"]["answer_correct"] is False
    assert practice["draft"]["question_audio_ok"] is True
    assert practice["assisted_attempts"] is True
    assert practice["answered_attempts"] is True
    assert text_of(app.root) == ""
