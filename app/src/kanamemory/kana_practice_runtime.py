"""Kana practice runtime bridge on the app side.

Holds:
- ``app._kana_session``: frozen ``KanaSession`` (replaced on every update so
  ``BackStack`` retains per-page snapshots).
- ``app._kana_attempts``: mutable ``AttemptFacts`` (session-scoped assisted /
  answered keys that never roll back with ``BackStack``).
- ``app._kana_runtime``: mutable ``KanaRuntimeState`` (re-entrancy guard,
  checkpoint deduplication mark, live draft debouncer — never rolled back).

This module imports neither Toga nor ui_components nor app.
"""
from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import replace

from .kana_practice.evidence import AttemptEvidence, AttemptFacts, AttemptKey
from .kana_practice.model import (
    PRACTICE_PAGES,
    CheckpointResult,
    KanaRuntimeState,
    KanaSession,
    KanaStep,
    ReconcileResult,
    SessionDoneSummary,
)
from .kana_practice.session import KanaPracticeSession
from .practice_preferences import enabled_preference_kinds


# --- Session, evidence, attempts & runtime accessors ------------------------------------------------------

def kana_session(app) -> KanaSession:
    """The frozen kana session snapshot on the app (empty before the first session)."""
    session = getattr(app, "_kana_session", None)
    return session if isinstance(session, KanaSession) else KanaSession()


def set_session(app, session: KanaSession) -> KanaSession:
    app._kana_session = session
    return session


def replace_session(app, **changes) -> KanaSession:
    if "word_romaji_parts" in changes and changes["word_romaji_parts"] is not None:
        changes["word_romaji_parts"] = tuple(changes["word_romaji_parts"])
    return set_session(app, replace(kana_session(app), **changes))


def kana_evidence(app) -> AttemptEvidence:
    return kana_session(app).evidence


def set_evidence(app, evidence: AttemptEvidence) -> AttemptEvidence:
    set_session(app, replace(kana_session(app), evidence=evidence))
    return evidence


def replace_evidence(app, **changes) -> AttemptEvidence:
    return set_evidence(app, replace(kana_evidence(app), **changes))


def kana_attempts(app) -> AttemptFacts:
    """Session-scoped assisted/answered attempt facts (never rolled back by BackStack)."""
    attempts = getattr(app, "_kana_attempts", None)
    if not isinstance(attempts, AttemptFacts):
        attempts = AttemptFacts()
        app._kana_attempts = attempts
    return attempts


def peek_runtime(app) -> KanaRuntimeState | None:
    """Return existing runtime state without mutating an uninitialised object."""
    runtime = getattr(app, "_kana_runtime", None)
    return runtime if isinstance(runtime, KanaRuntimeState) else None


def kana_runtime(app) -> KanaRuntimeState:
    """Runtime-scoped restoring flag, checkpoint dedup mark, and draft debouncer."""
    runtime = getattr(app, "_kana_runtime", None)
    if not isinstance(runtime, KanaRuntimeState):
        runtime = KanaRuntimeState()
        app._kana_runtime = runtime
    return runtime


def attempt_key(app) -> AttemptKey:
    return kana_session(app).attempt_key


def binding_attempt_key(bindings) -> AttemptKey:
    """Extract (session_id, question_index) from a retained PageState.bindings dict."""
    session = bindings.get("_kana_session")
    if isinstance(session, KanaSession):
        return session.attempt_key
    return (bindings.get("session_id"), bindings.get("question_index"))


# --- Session lifecycle resets & draft mutators ------------------------------------------------------------

def reset_attempts(app) -> None:
    """Clear session-scoped assisted and answered facts."""
    kana_attempts(app).clear()


def init_startup_state(app) -> None:
    """Initialise fresh startup state for kana practice."""
    set_session(app, KanaSession(questions=[]))
    reset_attempts(app)
    runtime = kana_runtime(app)
    runtime.restoring_practice = False
    runtime.checkpoint_saved_mark = None


def clear_session(app, *, reset_facts: bool = True) -> KanaSession:
    """Clear active queue/session position (e.g. delete learning data, backup restore, end early batch)."""
    session = replace_session(
        app,
        session_id=None,
        questions=[],
        question=None,
        question_index=0,
        session_right=0,
    )
    if reset_facts:
        reset_attempts(app)
    return session


def start_new_session(
    app,
    *,
    session_id,
    questions,
    script: str,
    research_enabled: bool,
    use_full_keyboard: bool,
) -> KanaSession:
    """Install a newly started practice or word-drill session."""
    session = replace_session(
        app,
        session_id=session_id,
        questions=questions,
        question_index=0,
        session_right=0,
        script=script,
        research_enabled=research_enabled,
        use_full_keyboard=use_full_keyboard,
    )
    reset_attempts(app)
    return session


def hold_early_batch(app, session_id) -> KanaSession:
    """Hold a newly created early batch on the app so old checkpoints cannot overwrite it."""
    questions = app.store.get_session_questions(session_id)
    session = replace_session(
        app,
        session_id=session_id,
        questions=questions,
        question_index=0,
        session_right=0,
    )
    reset_attempts(app)
    return session


def forget_early_batch(app, session_id) -> bool:
    """Clear the app's held queue when an ended early batch is still the one in memory."""
    if session_id is None or kana_session(app).session_id != session_id:
        return False
    replace_session(app, questions=[], session_id=None, question_index=0, session_right=0)
    return True


def append_word_romaji_part(app, part: str) -> tuple[str, ...]:
    parts = (*kana_session(app).word_romaji_parts, part)
    replace_session(app, word_romaji_parts=parts)
    return parts


def pop_word_romaji_part(app) -> tuple[str, ...]:
    parts = kana_session(app).word_romaji_parts[:-1]
    replace_session(app, word_romaji_parts=parts)
    return parts


def set_word_romaji_units(app, plan, parts=(), *, unit_mode: bool = True) -> KanaSession:
    return replace_session(app, word_romaji_plan=plan, word_romaji_parts=tuple(parts), word_romaji_unit_mode=unit_mode)


def set_word_conversion(app, *, source: str, convention: str, used: bool) -> KanaSession:
    return replace_session(
        app,
        word_conversion_source=source,
        word_conversion_convention=convention,
        word_used_conversion=bool(used),
    )


def mark_word_conversion_used(app, affected_keys: Iterable[AttemptKey]) -> bool:
    if attempt_key(app) in set(affected_keys):
        replace_session(app, word_used_conversion=True)
        return True
    return False


# --- Attempt facts & evidence transitions ----------------------------------------------------------

def load_assisted(
    app,
    session_id,
    indices: Iterable[int],
    *,
    revealed_index: int | None = None,
    clear_answered: bool = False,
) -> None:
    kana_attempts(app).load_assisted(
        session_id, indices, revealed_index=revealed_index, clear_answered=clear_answered,
    )


def session_assisted(app, session_id=None) -> list[int]:
    sid = kana_session(app).session_id if session_id is None else session_id
    return kana_attempts(app).session_assisted(sid)


def session_assisted_set(app, session_id=None) -> frozenset[int]:
    sid = kana_session(app).session_id if session_id is None else session_id
    return kana_attempts(app).session_assisted_set(sid)


def begin_question_evidence(
    app,
    key: AttemptKey,
    *,
    audio_ok: bool,
    started_at: float | None = None,
) -> AttemptEvidence:
    revealed = kana_attempts(app).is_assisted(key)
    from .scheduler_explain import kana_opened
    kana_opened(app, kana_session(app))
    started = time.monotonic() if started_at is None else started_at
    return set_evidence(app, kana_evidence(app).for_question(
        revealed=revealed, audio_ok=audio_ok, started_at=started,
    ))


def clear_blocked_evidence(app) -> AttemptEvidence:
    return set_evidence(app, kana_evidence(app).clear_blocked())


def mark_audio_played(app, value: bool = True) -> AttemptEvidence:
    return set_evidence(app, kana_evidence(app).with_audio_ok(value))


def mark_revealed(app, value: bool = True) -> AttemptEvidence:
    return set_evidence(app, kana_evidence(app).with_revealed(value))


def sync_revealed(app, key: AttemptKey) -> bool:
    ev = kana_evidence(app)
    revealed = bool(ev.answer_revealed) or kana_attempts(app).is_assisted(key)
    if revealed != ev.answer_revealed:
        set_evidence(app, ev.with_revealed(revealed))
    return revealed


def mark_lookup_assisted(app, key: AttemptKey) -> bool:
    attempts = kana_attempts(app)
    if attempts.is_answered(key):
        return False
    attempts.mark_assisted(key)
    mark_revealed(app, True)
    return True


def return_from_feedback(app, key: AttemptKey) -> None:
    kana_attempts(app).return_from_feedback(key)


def apply_exposure(app, keys: Iterable[AttemptKey], current_key: AttemptKey | None = None) -> None:
    key_set = set(keys)
    if key_set:
        kana_attempts(app).apply_exposure(key_set)
    cur = attempt_key(app) if current_key is None else current_key
    if cur in key_set:
        mark_revealed(app, True)


def freeze_submission(
    app,
    key: AttemptKey,
    *,
    answered_text: str,
    correct: bool,
    revealed: bool,
    now_monotonic: float | None = None,
    utc_now_fn=None,
) -> AttemptEvidence:
    ev = kana_evidence(app)
    submitted_at_utc = None
    mono = None
    if not ev.submitted_at:
        if utc_now_fn is None:
            from .domain import utc_now as utc_now_fn
        submitted_at_utc = utc_now_fn().isoformat()
        mono = time.monotonic() if now_monotonic is None else now_monotonic
    frozen = ev.freeze_submission(
        answered_text=answered_text,
        correct=correct,
        revealed=revealed,
        submitted_at_utc=submitted_at_utc,
        now_monotonic=mono,
    )
    set_evidence(app, frozen)
    kana_attempts(app).mark_answered(key, assisted=revealed)
    return frozen


def restore_feedback_evidence(
    app,
    *,
    audio_ok: bool,
    submitted_at: str | None,
    duration_ms: int,
) -> AttemptEvidence:
    return set_evidence(app, kana_evidence(app).restore_feedback(
        audio_ok=audio_ok, submitted_at=submitted_at, duration_ms=duration_ms,
    ))


def set_feedback_audio_text(app, text: str) -> AttemptEvidence:
    return set_evidence(app, kana_evidence(app).with_feedback_audio_text(text))


def restore_question_started(app, started: float | None) -> AttemptEvidence:
    return replace_evidence(app, question_started=started)


# --- Session service bridge ------------------------------------------------------------------------

def _regular_kinds(app) -> list[str]:
    return list(enabled_preference_kinds(getattr(app, "_practice_preferences", {})))


def session_service(app) -> KanaPracticeSession:
    return KanaPracticeSession(app.store, getattr(app, "repo", None))


def practice_lane(app) -> str:
    return session_service(app).lane()


def lazy_questions(app) -> bool:
    return session_service(app).lazy_questions()


def word_drill_kinds(app) -> tuple[str, ...]:
    return session_service(app).word_drill_kinds()


def queue_kinds(app, pending) -> list[str]:
    return session_service(app).queue_kinds(pending, regular_kinds=_regular_kinds(app))


def prepared_pending(app, prepared, *, lazy: bool | None = None):
    return session_service(app).prepared_pending(prepared, regular_kinds=_regular_kinds(app), lazy=lazy)


def _apply_reconcile_change(app) -> None:
    from . import ink_runtime as _ink_rt

    app.back_stack.discard(PRACTICE_PAGES)
    cancel = getattr(app, "_cancel_review_wait", None)
    if callable(cancel):
        cancel()
    app.platform.stop()
    _ink_rt.bump_revision(app)
    app._audio_serial = getattr(app, "_audio_serial", 0) + 1


def _report_reconcile_error(app, rec: ReconcileResult, error_message_fn) -> None:
    if rec.status == "refused":
        app.alert(rec.message)
    elif rec.status == "error":
        app.alert("题型设置暂未应用，原练习已保留：" + error_message_fn(rec.error))


def reconcile_practice_kinds(app, pending=None, *, lazy: bool | None = None, error_message_fn=str):
    """Reconcile pending queue kinds on the app; returns False on refusal/error else pending/revised."""
    session, rec = session_service(app).reconcile_kinds(
        kana_session(app),
        kana_attempts(app),
        pending,
        regular_kinds=_regular_kinds(app),
        lazy=lazy,
    )
    set_session(app, session)
    if rec.status != "ok":
        _report_reconcile_error(app, rec, error_message_fn)
        return False
    if rec.changed:
        _apply_reconcile_change(app)
    return rec.pending


def join_collecting_round(app, lazy: bool):
    pending, err = session_service(app).join_collecting_round(kana_session(app), lazy=lazy)
    if err is not None:
        app._checkpoint_failed(err)
        return None
    return pending


def checkpoint_mark(app, signature):
    return session_service(app).checkpoint_mark(signature)


def save_checkpoint(app, *, lazy: bool | None = None) -> CheckpointResult:
    from . import ink_runtime as _ink_rt

    ink_w, ink_h = _ink_rt.ink_dimensions(app)
    return session_service(app).save_checkpoint(
        kana_session(app),
        kana_attempts(app),
        kana_runtime(app),
        page=getattr(app, "page", None),
        strokes=_ink_rt.strokes(app),
        ink_width=ink_w,
        ink_height=ink_h,
        read_selection=getattr(word_answer_label(app), "spelling_position", None),
        lazy=lazy,
    )


def prepare_open(
    app,
    *,
    first_teaching: bool = False,
    first_teaching_targets=None,
    prepared=None,
    lazy: bool | None = None,
    study_path_available: bool = False,
    should_introduce_fn=None,
    error_message_fn=str,
) -> KanaStep:
    session, step = session_service(app).prepare_open(
        kana_session(app),
        kana_attempts(app),
        regular_kinds=_regular_kinds(app),
        audio_available=bool(app.platform.tts_ready),
        handwriting_available=getattr(app, "model_state", None) == "ready",
        study_path_available=study_path_available,
        has_learning_store=hasattr(app, "learning_store"),
        should_introduce_fn=should_introduce_fn,
        restoring=kana_runtime(app).restoring_practice,
        first_teaching=first_teaching,
        first_teaching_targets=first_teaching_targets,
        prepared=prepared,
        lazy=lazy,
        on_reconcile_change=lambda: _apply_reconcile_change(app),
        on_reconcile_error=lambda rec: _report_reconcile_error(app, rec, error_message_fn),
        on_collecting_error=lambda err: app._checkpoint_failed(err),
    )
    set_session(app, session)
    return step


def session_done_summary(app) -> SessionDoneSummary:
    return session_service(app).session_done_summary(kana_session(app))


def begin_resume(app, *, prepared=None, lazy: bool | None = None, error_message_fn=str):
    session, pending, active_prepared, aborted = session_service(app).begin_resume(
        kana_session(app),
        kana_attempts(app),
        regular_kinds=_regular_kinds(app),
        prepared=prepared,
        lazy=lazy,
        on_reconcile_change=lambda: _apply_reconcile_change(app),
        on_reconcile_error=lambda rec: _report_reconcile_error(app, rec, error_message_fn),
    )
    set_session(app, session)
    return pending, active_prepared, aborted


def resolve_restored_state(app, original_index: int, original_question, state: dict, *, lazy: bool | None = None) -> dict:
    return session_service(app).resolve_restored_state(
        kana_session(app), original_index, original_question, state, lazy=lazy,
    )


def replace_content_question(app, session_id: str, receipt_id) -> None:
    session_service(app).replace_content_question(session_id, receipt_id, regular_kinds=_regular_kinds(app))


def is_content_available(app, content_id: str) -> bool:
    return session_service(app).is_content_available(content_id)


def advance_after_review(app, *, count_right: bool, reload_questions: bool, lazy: bool = True) -> KanaSession:
    """Advance queue index (and optional right count / refreshed queue) after a committed review."""
    session = kana_session(app)
    session_right = session.session_right + (1 if count_right else 0)
    questions = session.questions
    if reload_questions:
        questions = (
            app.store.get_session_questions(session.session_id, lazy=True)
            if lazy
            else app.store.get_session_questions(session.session_id)
        )
    return replace_session(
        app,
        session_right=session_right,
        question_index=session.question_index + 1,
        questions=questions,
    )


def advance_after_practice_only(app) -> KanaSession:
    session = kana_session(app)
    return replace_session(app, question_index=session.question_index + 1)


# --- Answering & rating service bridge -------------------------------------------------------------

def answering_service(app):
    from .kana_practice.answering import KanaAnswering
    return KanaAnswering(app.store, app.repo)


def word_romaji_submission(app, answer: str) -> dict:
    from .kana_practice.answering import KanaAnswering
    return KanaAnswering.word_romaji_submission(kana_session(app), answer)


def word_spelling_plan(app, answer: str):
    return answering_service(app).word_spelling_plan(
        kana_session(app),
        answer,
        preferences=getattr(app, "_practice_preferences", {}),
        handwriting_available=getattr(app, "model_state", "") == "ready",
        audio_available=bool(getattr(app.platform, "tts_ready", False)),
    )


def feedback_audio(app, question) -> tuple[str, str]:
    text, caption = answering_service(app).feedback_audio(question)
    set_feedback_audio_text(app, text)
    return text, caption


def practice_only_effect(app, practice_factory):
    return answering_service(app).practice_only_effect(kana_session(app), practice_factory)


def go_on_after_practice(app, *, existing_practice):
    session, outcome = answering_service(app).go_on_after_practice(
        kana_session(app), kana_attempts(app), existing_practice=existing_practice,
    )
    set_session(app, session)
    return outcome


def grade_answer(app, answer: str, *, monotonic_fn):
    session, outcome = answering_service(app).grade(
        kana_session(app),
        kana_attempts(app),
        answer,
        preferences=getattr(app, "_practice_preferences", {}),
        handwriting_available=getattr(app, "model_state", "") == "ready",
        audio_available=bool(getattr(app.platform, "tts_ready", False)),
        monotonic_fn=monotonic_fn,
        practice_factory=None,
    )
    set_session(app, session)
    return outcome


def commit_rating(app, rating, *, lazy: bool, existing_practice=None):
    session, outcome = answering_service(app).rate(
        kana_session(app),
        kana_attempts(app),
        rating,
        preferences=getattr(app, "_practice_preferences", {}),
        handwriting_available=getattr(app, "model_state", "") == "ready",
        audio_available=bool(getattr(app.platform, "tts_ready", False)),
        lazy=lazy,
        existing_practice=existing_practice,
    )
    set_session(app, session)
    from .kana_practice.answering import Rated
    if isinstance(outcome, Rated):
        from .scheduler_explain import rated
        rated(app.store, outcome.result)
    return outcome


# --- Queue practice, review-wait / question / word-romaji widget bindings & text input draft ---


def queue_practice(app, *, existing: bool = False):
    """The kana queue's practice side (QueuePractice); ``existing``: only if this store's arrangement exists."""
    if existing:
        current = getattr(app, "_study_arrangement_value", None)
        return current.practice if current is not None and current.serves(app.store) else None
    from .study_path_runtime import StudyPathRuntimeMixin

    return StudyPathRuntimeMixin.study_arrangement(app).practice


def peek_text_input_draft(app):
    rt = peek_runtime(app)
    if rt is not None and rt.text_input_draft is not None:
        return rt.text_input_draft
    return getattr(app, "_text_input_draft", None)


def set_text_input_draft(app, draft) -> None:
    kana_runtime(app).text_input_draft = draft


def peek_review_wait_page(app):
    from .kana_practice.model import ReviewWaitPageBinding

    binding = getattr(app, "_review_wait_page", None)
    return binding if isinstance(binding, ReviewWaitPageBinding) else None


def bind_review_wait_page(app, status_label, wait_button) -> None:
    from .kana_practice.model import ReviewWaitPageBinding

    app._review_wait_page = ReviewWaitPageBinding(status_label=status_label, wait_button=wait_button)


def review_wait_status_label(app):
    binding = peek_review_wait_page(app)
    if binding is not None:
        return binding.status_label
    return getattr(app, "_review_wait_status", None)


def review_wait_button(app):
    binding = peek_review_wait_page(app)
    if binding is not None:
        return binding.wait_button
    return getattr(app, "_review_wait_button", None)


def peek_word_romaji_page(app):
    from .kana_practice.model import WordRomajiPageBinding

    binding = getattr(app, "_word_romaji_page", None)
    return binding if isinstance(binding, WordRomajiPageBinding) else None


def bind_word_romaji_page(
    app,
    *,
    choices,
    position,
    current,
    parts_label,
    answer_label,
    delete_button,
    submit_button,
):
    from .kana_practice.model import WordRomajiPageBinding

    binding = WordRomajiPageBinding(
        choices=choices,
        position=position,
        current=current,
        parts_label=parts_label,
        answer_label=answer_label,
        delete_button=delete_button,
        submit_button=submit_button,
    )
    app._word_romaji_page = binding
    return binding


def peek_question_page(app):
    from .kana_practice.model import KanaQuestionPageBinding

    binding = getattr(app, "_kana_question_page", None)
    return binding if isinstance(binding, KanaQuestionPageBinding) else None


def _update_question_page(app, **fields):
    from .kana_practice.model import KanaQuestionPageBinding

    current = peek_question_page(app) or KanaQuestionPageBinding()
    updated = replace(current, **fields)
    app._kana_question_page = updated
    return updated


def bind_question_page(app, *, question_notice=None, romaji_input=None, word_answer_label=None):
    from .kana_practice.model import KanaQuestionPageBinding

    binding = KanaQuestionPageBinding(
        question_notice=question_notice,
        romaji_input=romaji_input,
        word_answer_label=word_answer_label,
    )
    app._kana_question_page = binding
    return binding


def set_question_notice(app, label) -> None:
    _update_question_page(app, question_notice=label)


def question_notice(app):
    binding = peek_question_page(app)
    if binding is not None and binding.question_notice is not None:
        return binding.question_notice
    return getattr(app, "question_notice", None)


def set_question_notice_text(app, text: str) -> None:
    label = question_notice(app)
    if label is not None:
        label.text = text


def set_romaji_input(app, widget) -> None:
    _update_question_page(app, romaji_input=widget)


def romaji_input(app):
    binding = peek_question_page(app)
    if binding is not None and binding.romaji_input is not None:
        return binding.romaji_input
    return getattr(app, "romaji_input", None)


def set_word_answer_label(app, label) -> None:
    _update_question_page(app, word_answer_label=label)


def word_answer_label(app):
    binding = peek_question_page(app)
    if binding is not None and binding.word_answer_label is not None:
        return binding.word_answer_label
    return getattr(app, "word_answer_label", None)


def set_word_answer_text(app, text: str) -> None:
    label = word_answer_label(app)
    if label is not None:
        label.text = text
