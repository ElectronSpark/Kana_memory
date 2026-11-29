"""Test accessor for the kana practice session's state and seams (design 13, S6).

Tests reach kana practice timing/anti-leak evidence, session position, drafts
and grading seams through these functions instead of reading or writing private
attributes on the app object. When S6 moves each group of attributes into
kana_practice / kana_practice_runtime, only this module's internals change.
"""
from __future__ import annotations

from kanamemory import kana_practice_runtime as _rt

_MISSING = object()


# --- S6.1: timing and anti-leak evidence ------------------------------------------------------------------

def init_evidence(app, *, question_started=_MISSING, answer_submitted_at=_MISSING,
                  answer_duration_ms=_MISSING, assisted_attempts=_MISSING,
                  answered_attempts=_MISSING, answer_revealed=_MISSING,
                  question_audio_ok=_MISSING, answered_text=_MISSING,
                  answer_correct=_MISSING, feedback_audio_text=_MISSING):
    """Initialise kana practice timing & anti-leak evidence on a fake/fixture app."""
    changes = {}
    if question_started is not _MISSING:
        changes["question_started"] = question_started
    if answer_submitted_at is not _MISSING:
        changes["submitted_at"] = answer_submitted_at
    if answer_duration_ms is not _MISSING:
        changes["duration_ms"] = answer_duration_ms
    if answer_revealed is not _MISSING:
        changes["answer_revealed"] = answer_revealed
    if question_audio_ok is not _MISSING:
        changes["question_audio_ok"] = question_audio_ok
    if answered_text is not _MISSING:
        changes["answered_text"] = answered_text
    if answer_correct is not _MISSING:
        changes["answer_correct"] = answer_correct
    if feedback_audio_text is not _MISSING:
        changes["feedback_audio_text"] = feedback_audio_text
    if changes:
        _rt.replace_evidence(app, **changes)
    if assisted_attempts is not _MISSING:
        _rt.kana_attempts(app).assisted = set(assisted_attempts)
    if answered_attempts is not _MISSING:
        _rt.kana_attempts(app).answered = set(answered_attempts)
    return app


def question_started(app):
    return _rt.kana_evidence(app).question_started


def set_question_started(app, value):
    _rt.replace_evidence(app, question_started=value)


def answer_submitted_at(app):
    return _rt.kana_evidence(app).submitted_at


def set_answer_submitted_at(app, value):
    _rt.replace_evidence(app, submitted_at=value)


def answer_duration_ms(app):
    return _rt.kana_evidence(app).duration_ms


def set_answer_duration_ms(app, value):
    _rt.replace_evidence(app, duration_ms=value)


def assisted_attempts(app):
    return _rt.kana_attempts(app).assisted


def set_assisted_attempts(app, value):
    _rt.kana_attempts(app).assisted = set(value)


def answered_attempts(app):
    return _rt.kana_attempts(app).answered


def set_answered_attempts(app, value):
    _rt.kana_attempts(app).answered = set(value)


def answer_revealed(app):
    return _rt.kana_evidence(app).answer_revealed


def set_answer_revealed(app, value):
    _rt.replace_evidence(app, answer_revealed=value)


def question_audio_ok(app):
    return _rt.kana_evidence(app).question_audio_ok


def set_question_audio_ok(app, value):
    _rt.replace_evidence(app, question_audio_ok=value)


def answered_text(app):
    return _rt.kana_evidence(app).answered_text


def set_answered_text(app, value):
    _rt.replace_evidence(app, answered_text=value)


def answer_correct(app):
    return bool(_rt.kana_evidence(app).answer_correct)


def set_answer_correct(app, value):
    _rt.replace_evidence(app, answer_correct=value)


def feedback_audio_text(app):
    return _rt.kana_evidence(app).feedback_audio_text


def set_feedback_audio_text(app, value):
    _rt.replace_evidence(app, feedback_audio_text=value)


# --- S6.2: session position, queue, checkpoint/resume, input drafts & wait state --------------------------

def init_session(
    app,
    *,
    session_id=_MISSING,
    questions=_MISSING,
    question_index=_MISSING,
    session_right=_MISSING,
    question=_MISSING,
    script=_MISSING,
    research_enabled=_MISSING,
    use_full_keyboard=_MISSING,
    restoring_practice=_MISSING,
    checkpoint_saved_mark=_MISSING,
    kana_draft_state=_MISSING,
    word_answer=_MISSING,
    romaji_answer=_MISSING,
    word_romaji_parts=_MISSING,
    word_romaji_plan=_MISSING,
    word_romaji_unit_mode=_MISSING,
    word_conversion_source=_MISSING,
    word_conversion_convention=_MISSING,
    word_used_conversion=_MISSING,
    review_wait_until=_MISSING,
    review_wait_checked=_MISSING,
):
    """Initialise kana practice session/draft/wait state on a fake/fixture app."""
    session_changes = {}
    for field, val in (
        ("session_id", session_id),
        ("questions", questions),
        ("question_index", question_index),
        ("session_right", session_right),
        ("question", question),
        ("script", script),
        ("research_enabled", research_enabled),
        ("use_full_keyboard", use_full_keyboard),
        ("word_answer", word_answer),
        ("romaji_answer", romaji_answer),
        ("word_romaji_parts", word_romaji_parts),
        ("word_romaji_plan", word_romaji_plan),
        ("word_romaji_unit_mode", word_romaji_unit_mode),
        ("word_conversion_source", word_conversion_source),
        ("word_conversion_convention", word_conversion_convention),
        ("word_used_conversion", word_used_conversion),
        ("review_wait_until", review_wait_until),
        ("review_wait_checked", review_wait_checked),
    ):
        if val is not _MISSING:
            session_changes[field] = val
    if session_changes:
        _rt.replace_session(app, **session_changes)
    if restoring_practice is not _MISSING:
        _rt.kana_runtime(app).restoring_practice = restoring_practice
    if checkpoint_saved_mark is not _MISSING:
        _rt.kana_runtime(app).checkpoint_saved_mark = checkpoint_saved_mark
    if kana_draft_state is not _MISSING:
        _rt.kana_runtime(app).kana_draft_state = kana_draft_state
    return app


def session_id(app):
    return _rt.kana_session(app).session_id


def set_session_id(app, value):
    _rt.replace_session(app, session_id=value)


def questions(app):
    qs = _rt.kana_session(app).questions
    return [] if qs == () else qs


def set_questions(app, value):
    _rt.replace_session(app, questions=value)


def question_index(app):
    return _rt.kana_session(app).question_index


def set_question_index(app, value):
    _rt.replace_session(app, question_index=value)


def session_right(app):
    return _rt.kana_session(app).session_right


def set_session_right(app, value):
    _rt.replace_session(app, session_right=value)


def question(app):
    return _rt.kana_session(app).question


def set_question(app, value):
    _rt.replace_session(app, question=value)


def script(app):
    return _rt.kana_session(app).script


def set_script(app, value):
    _rt.replace_session(app, script=value)


def research_enabled(app):
    return _rt.kana_session(app).research_enabled


def set_research_enabled(app, value):
    _rt.replace_session(app, research_enabled=value)


def use_full_keyboard(app):
    return _rt.kana_session(app).use_full_keyboard


def set_use_full_keyboard(app, value):
    _rt.replace_session(app, use_full_keyboard=value)


def restoring_practice(app):
    return _rt.kana_runtime(app).restoring_practice


def set_restoring_practice(app, value):
    _rt.kana_runtime(app).restoring_practice = value


def checkpoint_saved_mark(app):
    return _rt.kana_runtime(app).checkpoint_saved_mark


def set_checkpoint_saved_mark(app, value):
    _rt.kana_runtime(app).checkpoint_saved_mark = value


def kana_draft_state(app):
    return _rt.kana_runtime(app).kana_draft_state


def set_kana_draft_state(app, value):
    _rt.kana_runtime(app).kana_draft_state = value


def word_answer(app):
    return _rt.kana_session(app).word_answer


def set_word_answer(app, value):
    _rt.replace_session(app, word_answer=value)


def romaji_answer(app):
    return _rt.kana_session(app).romaji_answer


def set_romaji_answer(app, value):
    _rt.replace_session(app, romaji_answer=value)


def word_romaji_parts(app):
    return list(_rt.kana_session(app).word_romaji_parts)


def set_word_romaji_parts(app, value):
    _rt.replace_session(app, word_romaji_parts=tuple(value))


def word_romaji_plan(app):
    return _rt.kana_session(app).word_romaji_plan


def set_word_romaji_plan(app, value):
    _rt.replace_session(app, word_romaji_plan=value)


def word_romaji_unit_mode(app):
    return _rt.kana_session(app).word_romaji_unit_mode


def set_word_romaji_unit_mode(app, value):
    _rt.replace_session(app, word_romaji_unit_mode=value)


def word_conversion_source(app):
    return _rt.kana_session(app).word_conversion_source


def set_word_conversion_source(app, value):
    _rt.replace_session(app, word_conversion_source=value)


def word_conversion_convention(app):
    return _rt.kana_session(app).word_conversion_convention


def set_word_conversion_convention(app, value):
    _rt.replace_session(app, word_conversion_convention=value)


def word_used_conversion(app):
    return _rt.kana_session(app).word_used_conversion


def set_word_used_conversion(app, value):
    _rt.replace_session(app, word_used_conversion=value)


def review_wait_until(app):
    return _rt.kana_session(app).review_wait_until


def set_review_wait_until(app, value):
    _rt.replace_session(app, review_wait_until=value)


def review_wait_checked(app):
    return _rt.kana_session(app).review_wait_checked


def set_review_wait_checked(app, value):
    _rt.replace_session(app, review_wait_checked=value)


# --- S7.8c: question, review-wait, word-romaji widget bindings & text input draft -------------------------


def question_notice(app):
    return _rt.question_notice(app)


def set_question_notice(app, label):
    _rt.set_question_notice(app, label)


def romaji_input(app):
    return _rt.romaji_input(app)


def set_romaji_input(app, widget):
    _rt.set_romaji_input(app, widget)


def word_answer_label(app):
    return _rt.word_answer_label(app)


def set_word_answer_label(app, label):
    _rt.set_word_answer_label(app, label)


def review_wait_status(app):
    return _rt.review_wait_status_label(app)


def review_wait_button(app):
    return _rt.review_wait_button(app)


def bind_review_wait_page(app, status_label, wait_button):
    _rt.bind_review_wait_page(app, status_label, wait_button)


def word_romaji_page(app):
    return _rt.peek_word_romaji_page(app)


def word_romaji_answer_label(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.answer_label if binding is not None else getattr(app, "word_romaji_answer_label", None)


def word_romaji_parts_label(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.parts_label if binding is not None else getattr(app, "word_romaji_parts_label", None)


def word_romaji_choices(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.choices if binding is not None else getattr(app, "word_romaji_choices", None)


def word_romaji_position(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.position if binding is not None else getattr(app, "word_romaji_position", None)


def word_romaji_current(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.current if binding is not None else getattr(app, "word_romaji_current", None)


def word_romaji_delete(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.delete_button if binding is not None else getattr(app, "word_romaji_delete", None)


def word_romaji_submit(app):
    binding = _rt.peek_word_romaji_page(app)
    return binding.submit_button if binding is not None else getattr(app, "word_romaji_submit", None)


def text_input_draft(app):
    return _rt.peek_text_input_draft(app)


def set_text_input_draft(app, draft):
    _rt.set_text_input_draft(app, draft)
