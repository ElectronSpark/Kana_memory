"""Thin outer runtime bridge for AI tutoring (design 13, S7.4).

Holds:
- ``app._tutor_page``: frozen ``TutorPageBinding`` snapshotted on ``BackStack``.
- ``app._tutor_runtime``: mutable ``TutorRuntimeState`` (store cache, request
  lifecycle, suggestion cache/task, memory notice, draft debouncers — never
  rolled back on Back).

Imports neither Toga nor ui_components nor app. Read-only ``peek_*`` helpers
never mutate an uninitialised object.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace

from . import course_answer_runtime
from .course_answer_runtime import answer_session
from .tutor.model import TutorPageBinding, TutorRuntimeState
from .tutor.service import TutorAppService


# --- Shared WP1 page draft debouncer helper (re-exported by tutor_ui for ai_ui) -------------------------

def page_draft_debouncer(app, attribute, on_due):
    """The page's DraftDebouncer (WP1 pattern), or None without an event loop.

    None means "persist synchronously", as before debouncing existed.
    """
    draft = getattr(app, attribute, None)
    if draft is None:
        loop = getattr(app, "loop", None)
        if loop is None or not callable(getattr(loop, "call_later", None)):
            return None
        from .draft_debounce import DraftDebouncer, loop_scheduler

        draft = DraftDebouncer(loop_scheduler(loop), on_due)
        setattr(app, attribute, draft)
    return draft


# --- Page-bound snapshot accessors -----------------------------------------------------------------------

def peek_page_binding(app) -> TutorPageBinding | None:
    binding = getattr(app, "_tutor_page", None)
    return binding if isinstance(binding, TutorPageBinding) else None


def page_binding(app) -> TutorPageBinding:
    binding = peek_page_binding(app)
    return binding if binding is not None else TutorPageBinding()


def _replace_page(app, **changes) -> TutorPageBinding:
    updated = replace(page_binding(app), **changes)
    app._tutor_page = updated
    return updated


def current(app):
    binding = peek_page_binding(app)
    return binding.current if binding is not None else None


def set_current(app, value) -> None:
    _replace_page(app, current=value)


def answer_input(app):
    binding = peek_page_binding(app)
    return binding.answer_input if binding is not None else None


def set_answer_input(app, value) -> None:
    _replace_page(app, answer_input=value)


def answer_state(app):
    binding = peek_page_binding(app)
    return binding.answer_state if binding is not None else None


def set_answer_state(app, value) -> None:
    _replace_page(app, answer_state=value)


def status(app):
    binding = peek_page_binding(app)
    return binding.status if binding is not None else None


def set_status(app, value) -> None:
    _replace_page(app, status=value)


def chat_origin(app):
    binding = peek_page_binding(app)
    return binding.chat_origin if binding is not None else None


def chat_input(app):
    binding = peek_page_binding(app)
    return binding.chat_input if binding is not None else None


def chat_status(app):
    binding = peek_page_binding(app)
    return binding.chat_status if binding is not None else None


def suggestions_box(app):
    binding = peek_page_binding(app)
    return binding.suggestions_box if binding is not None else None


def history_box(app):
    binding = peek_page_binding(app)
    return binding.history_box if binding is not None else None


def history_expanded(app) -> bool:
    binding = peek_page_binding(app)
    return bool(binding.history_expanded) if binding is not None else False


def set_history_expanded(app, value: bool) -> None:
    _replace_page(app, history_expanded=bool(value))


def history_previous_ids(app):
    binding = peek_page_binding(app)
    return binding.history_previous_ids if binding is not None else None


def history_toggle(app):
    binding = peek_page_binding(app)
    return binding.history_toggle if binding is not None else None


def set_chat_page_state(
    app,
    *,
    origin,
    chat_input_widget,
    chat_status_widget,
    suggestions_box_widget,
    history_box_widget,
    history_previous_ids_set,
    history_toggle_widget,
) -> None:
    _replace_page(
        app,
        chat_origin=origin,
        chat_input=chat_input_widget,
        chat_status=chat_status_widget,
        suggestions_box=suggestions_box_widget,
        history_expanded=False,
        history_previous_ids=history_previous_ids_set,
        history_box=history_box_widget,
        history_toggle=history_toggle_widget,
    )


def loading_status(app):
    binding = peek_page_binding(app)
    return binding.loading_status if binding is not None else None


def set_loading_status(app, value) -> None:
    _replace_page(app, loading_status=value)


# --- Runtime-scoped state accessors ----------------------------------------------------------------------

def peek_runtime(app) -> TutorRuntimeState | None:
    rt = getattr(app, "_tutor_runtime", None)
    return rt if isinstance(rt, TutorRuntimeState) else None


def runtime(app) -> TutorRuntimeState:
    rt = peek_runtime(app)
    if rt is None:
        rt = TutorRuntimeState()
        app._tutor_runtime = rt
    return rt


def tutor_store(app):
    from .tutor_store import AITutorStore

    rt = runtime(app)
    cached = rt.store_cache
    if cached is None or cached.store is not app.store:
        cached = rt.store_cache = AITutorStore(app.store)
    return cached


def busy(app) -> bool:
    rt = peek_runtime(app)
    return bool(rt.busy) if rt is not None else False


def set_busy(app, value: bool) -> None:
    runtime(app).busy = bool(value)


def request_id(app) -> str | None:
    rt = peek_runtime(app)
    return rt.request_id if rt is not None else None


def set_request_id(app, value: str | None) -> None:
    runtime(app).request_id = value


def request_intent(app) -> str | None:
    rt = peek_runtime(app)
    return rt.request_intent if rt is not None else None


def begin_request_state(app, *, req_id: str, intent: str, loading_status_widget) -> None:
    rt = runtime(app)
    rt.busy = True
    rt.request_id = req_id
    rt.request_intent = intent
    set_loading_status(app, loading_status_widget)


def set_request_task(app, task) -> None:
    runtime(app).request_task = task


def release_busy_if_matching(app, req_id: str) -> None:
    rt = peek_runtime(app)
    if rt is not None and rt.request_id == req_id:
        rt.busy = False


def clear_request_for_cancel(app) -> tuple[str | None, object, str | None]:
    """Cancel state transition without mutating bare objects when nothing is active."""
    rt = peek_runtime(app)
    if rt is None:
        return None, None, None
    req_id = rt.request_id
    task = rt.request_task
    intent = rt.request_intent
    rt.request_id = None
    rt.busy = False
    return req_id, task, intent


def replace_suggestions_task(app, task) -> None:
    rt = runtime(app)
    rt.suggestions_task = task


def cancel_suggestions_task(app) -> None:
    rt = peek_runtime(app)
    if rt is not None and rt.suggestions_task is not None and not rt.suggestions_task.done():
        rt.suggestions_task.cancel()


def get_cached_suggestions(app, key):
    rt = peek_runtime(app)
    return rt.suggestions_cache.get(key) if rt is not None else None


def put_cached_suggestions(app, key, suggestions) -> None:
    rt = runtime(app)
    rt.suggestions_cache[key] = suggestions
    if len(rt.suggestions_cache) > 16:
        rt.suggestions_cache = dict(list(rt.suggestions_cache.items())[-16:])


def memory_notice(app) -> str:
    rt = peek_runtime(app)
    return rt.memory_notice if rt is not None else ""


def set_memory_notice(app, text: str) -> None:
    runtime(app).memory_notice = text


def peek_answer_draft(app):
    rt = peek_runtime(app)
    return rt.answer_draft if rt is not None else None


def ensure_answer_draft_debouncer(app, on_due):
    existing = peek_answer_draft(app)
    if existing is not None:
        return existing
    loop = getattr(app, "loop", None)
    if loop is None or not callable(getattr(loop, "call_later", None)):
        return None
    from .draft_debounce import DraftDebouncer, loop_scheduler

    draft = DraftDebouncer(loop_scheduler(loop), on_due, preserve_targets=True)
    runtime(app).answer_draft = draft
    return draft


def queue_answer_draft(app, row_id, state, on_due):
    """Without timers, write now but still retain a failed write for the next flush."""
    draft = ensure_answer_draft_debouncer(app, on_due)
    if draft is None:
        from .draft_debounce import DraftDebouncer
        draft = DraftDebouncer(lambda delay, callback: None, on_due, preserve_targets=True)
        runtime(app).answer_draft = draft
    draft.accept(row_id, deepcopy(state))
    if not callable(getattr(getattr(app, "loop", None), "call_later", None)):
        return on_due()


def peek_chat_draft(app):
    rt = peek_runtime(app)
    return rt.chat_draft if rt is not None else None


def ensure_chat_draft_debouncer(app, on_due):
    existing = peek_chat_draft(app)
    if existing is not None:
        return existing
    loop = getattr(app, "loop", None)
    if loop is None or not callable(getattr(loop, "call_later", None)):
        return None
    from .draft_debounce import DraftDebouncer, loop_scheduler

    draft = DraftDebouncer(loop_scheduler(loop), on_due)
    runtime(app).chat_draft = draft
    return draft


# --- Cross-lane & app coordination helpers ---------------------------------------------------------------

def current_question_ids(app) -> dict[str, str | None]:
    from . import ai_assistant_runtime as _ai_rt

    return {
        "learning": (answer_session(app).question or {}).get("id"),
        "ai": _ai_rt.current_question_id(app),
        "tutor": (current(app) or {}).get("id"),
    }


def sync_course_draft(app, question_id: str, draft: dict) -> None:
    if (answer_session(app).question or {}).get("id") == question_id:
        course_answer_runtime.set_draft(app, deepcopy(draft))


def leave_confirmation_active(app) -> bool:
    return bool(getattr(app, "_leave_confirmation_active", False))


def set_leave_confirmation_active(app, value: bool) -> None:
    app._leave_confirmation_active = bool(value)


def leave_home(app) -> None:
    app.platform.stop()
    app.back_stack.pages.clear()
    app._practice_context = False
    app._view_key = None
    app._returning_home = True
    try:
        app.show_home()
    finally:
        app._returning_home = False
    app.back_stack.pages.clear()


def service(app) -> TutorAppService:
    return TutorAppService(
        getattr(app, "store", None),
        getattr(app, "learning_store", None),
        tutor_store_getter=getattr(app, "tutor_store", None),
        ai_practice_store_getter=getattr(app, "ai_practice_store", None),
    )
