"""Course text handoff. The field owns editing, the session owns raw text.

Queue snapshots are private copies. Only the current question may substitute
live state on flush, to preserve subsequent audio and help acknowledgements.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy

from . import course_answer_runtime as answers
from . import diagnostic_events
from .draft_debounce import persist_with_lock_notice
from .draft_notice_runtime import notices


def save_input(app, field, *, labels: Mapping[str, str], notice: Callable[[bool], None]):
    """Accept the mounted field only. Without an event loop the write is synchronous."""
    if app.page != "learning_question" or field is None or field is not answers.input_control(app):
        return
    session = answers.answer_session(app)
    # Inline kana can be shorter than the active spelling (e.g. nn → ん).
    composer = getattr(field, "inline_kana", None)
    session.state["answer"] = composer.source if composer is not None else field.value
    if getattr(field, "kana_script", None) == "katakana":
        session.state["kana_script"] = "katakana"
    if getattr(field, "spelling_mode", None):
        session.state["spelling_mode"] = field.spelling_mode
        if field.spelling_mode == "tap":
            session.state["spelling_candidates_seen"] = True
    key = session.question["id"]
    draft = answers.draft_debouncer(app, app.flush_learning_draft)
    if draft is None:
        return _persist(app, key, session.state, notice)
    if draft.accept(key, deepcopy(session.state)):
        notices(app).labels[key] = labels.get(session.question.get("kind"), "课程题")
        if getattr(answers.status_label(app), "_course_draft_line", None):
            notice(True)


def flush(app, *, notice: Callable[[bool], None]):
    """Drain in order. False blocks grading and leaves the failed item queued."""
    draft = answers.peek_draft_debouncer(app)
    if draft is None:
        return None
    result = None
    while (pending := draft.flush_now()) is not None:
        question_id, snapshot = pending
        session = answers.answer_session(app)
        if app.page == "learning_question" and (session.question or {}).get("id") == question_id:
            snapshot = session.state
        result = _persist(app, question_id, snapshot, notice)
        if result is False:
            break
    refresh = getattr(app, "_refresh_course_banner", None)
    if callable(refresh):
        refresh()
    return result


def _persist(app, question_id, state, notice):
    saved = persist_with_lock_notice(
        lambda: answers.service(app).save_draft(question_id, state),
        record=lambda exc: diagnostic_events.record_error("learning_draft", "save", exc),
        debouncer=answers.peek_draft_debouncer(app), key=question_id, value=deepcopy(state),
        notice=lambda: notice(True))
    if saved is not False:
        notices(app).labels.pop(question_id, None)
        notice(False)
    return saved
