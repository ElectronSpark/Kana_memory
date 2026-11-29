"""Outer thin runtime binding for AI assistant authoring, workflow & practice (Design 13 S7.5b).

Holds no Toga, ``ui_components``, or ``app`` imports. All ``peek_*`` helpers are
strictly read-only so back navigation, background readiness checks, or test
introspection never cause lazy attribute writes.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

from .ai_assistant.model import AIAssistantPageBinding, AIAssistantRuntimeState
from .ai_assistant.service import AIAssistantAppService

_RUNTIME_ATTR = "_ai_runtime"
_PAGE_ATTR = "_ai_page"


def peek_runtime(app: Any) -> AIAssistantRuntimeState | None:
    value = getattr(app, _RUNTIME_ATTR, None)
    return value if isinstance(value, AIAssistantRuntimeState) else None


def runtime(app: Any) -> AIAssistantRuntimeState:
    value = peek_runtime(app)
    if value is None:
        value = AIAssistantRuntimeState()
        setattr(app, _RUNTIME_ATTR, value)
    return value


def peek_page(app: Any) -> AIAssistantPageBinding | None:
    value = getattr(app, _PAGE_ATTR, None)
    return value if isinstance(value, AIAssistantPageBinding) else None


def set_page(app: Any, binding: AIAssistantPageBinding) -> AIAssistantPageBinding:
    setattr(app, _PAGE_ATTR, binding)
    return binding


def service(app: Any) -> AIAssistantAppService:
    return AIAssistantAppService(getattr(app, "store", None), getattr(app, "learning_store", None))


# --- Page-binding accessors (with bare-SimpleNamespace fallback for isolated tests) --------------

def _page_or_legacy(app: Any, field: str, legacy: str, default: Any = None) -> Any:
    page = peek_page(app)
    if page is not None:
        value = getattr(page, field, None)
        if value is not None:
            return value
    return getattr(app, legacy, default)


def bind_form_page(
    app: Any,
    *,
    context: dict[str, Any] | None,
    fields: dict[str, Any] | None,
    status: Any,
    generate_button: Any,
    cancel_button: Any,
    connection_slot: Any,
    source_scope_label: Any,
) -> AIAssistantPageBinding:
    return set_page(
        app,
        replace(
            peek_page(app) or AIAssistantPageBinding(),
            form_context=context,
            form_fields=fields,
            form_status=status,
            generate_button=generate_button,
            cancel_button=cancel_button,
            connection_slot=connection_slot,
            source_scope_label=source_scope_label,
        ),
    )


def bind_target_picker(app: Any, query_input: Any) -> AIAssistantPageBinding:
    return set_page(app, replace(peek_page(app) or AIAssistantPageBinding(), target_query=query_input))


def bind_material_task(app: Any, task_id: str) -> AIAssistantPageBinding:
    return set_page(app, replace(peek_page(app) or AIAssistantPageBinding(), material_task_id=task_id))


def bind_proposal_page(app: Any, proposal_id: str, review_controls: dict[str, dict[str, Any]]) -> AIAssistantPageBinding:
    return set_page(
        app,
        replace(
            peek_page(app) or AIAssistantPageBinding(),
            proposal_id=proposal_id,
            review_controls=review_controls,
        ),
    )


def bind_question_preview(app: Any, preview: dict[str, Any]) -> AIAssistantPageBinding:
    return set_page(app, replace(peek_page(app) or AIAssistantPageBinding(), question_preview=preview))


def bind_practice_question(
    app: Any,
    *,
    current: dict[str, Any],
    answer_input: Any = None,
    question_status: Any = None,
) -> AIAssistantPageBinding:
    return set_page(
        app,
        replace(
            peek_page(app) or AIAssistantPageBinding(),
            current=current,
            answer_input=answer_input,
            question_status=question_status,
        ),
    )


def form_context(app: Any) -> dict[str, Any] | None:
    return _page_or_legacy(app, "form_context", "_ai_form_context")


def form_fields(app: Any) -> dict[str, Any]:
    return _page_or_legacy(app, "form_fields", "_ai_form_fields") or {}


def form_status(app: Any) -> Any:
    return _page_or_legacy(app, "form_status", "_ai_form_status")


def generate_button(app: Any) -> Any:
    return _page_or_legacy(app, "generate_button", "_ai_generate_button")


def cancel_button(app: Any) -> Any:
    return _page_or_legacy(app, "cancel_button", "_ai_cancel_button")


def connection_slot(app: Any) -> Any:
    return _page_or_legacy(app, "connection_slot", "_ai_connection_slot")


def source_scope_label(app: Any) -> Any:
    return _page_or_legacy(app, "source_scope_label", "_ai_source_scope_label")


def proposal_id(app: Any) -> str | None:
    return _page_or_legacy(app, "proposal_id", "_ai_proposal_id")


def review_controls(app: Any) -> dict[str, dict[str, Any]]:
    return _page_or_legacy(app, "review_controls", "_ai_review_controls") or {}


def material_task_id(app: Any) -> str | None:
    return _page_or_legacy(app, "material_task_id", "_material_task_id")


def current(app: Any) -> dict[str, Any] | None:
    return _page_or_legacy(app, "current", "_ai_current")


def current_question_id(app: Any) -> str | None:
    row = current(app)
    return None if not isinstance(row, dict) else row.get("id")


def answer_input(app: Any) -> Any:
    return _page_or_legacy(app, "answer_input", "_ai_answer_input")


def question_status(app: Any) -> Any:
    return _page_or_legacy(app, "question_status", "_ai_question_status")


# --- Runtime async state accessors --------------------------------------------------------------

def request_operation(app: Any) -> Any:
    rt = peek_runtime(app)
    if rt is not None and rt.request_operation is not None:
        return rt.request_operation
    return getattr(app, "_ai_request_operation", None)


def has_active_request(app: Any) -> bool:
    return request_operation(app) is not None


def set_request_operation(app: Any, operation: Any) -> None:
    runtime(app).request_operation = operation
    if hasattr(app, "_ai_request_operation"):
        app._ai_request_operation = operation


def material_run(app: Any) -> dict[str, Any] | None:
    rt = peek_runtime(app)
    if rt is not None and rt.material_run is not None:
        return rt.material_run
    return getattr(app, "_ai_material_run", None)


def set_material_run(app: Any, run: dict[str, Any] | None) -> None:
    runtime(app).material_run = run
    if hasattr(app, "_ai_material_run"):
        app._ai_material_run = run


def request_task(app: Any) -> Any:
    rt = peek_runtime(app)
    if rt is not None and rt.request_task is not None:
        return rt.request_task
    return getattr(app, "_ai_request_task", None)


def set_request_task(app: Any, task: Any) -> None:
    runtime(app).request_task = task


def clear_request_if_matching(app: Any, operation: Any) -> bool:
    if request_operation(app) is not operation:
        return False
    set_request_operation(app, None)
    set_material_run(app, None)
    return True


def form_selection_marker(app: Any) -> tuple[str, str | None] | None:
    rt = peek_runtime(app)
    return None if rt is None else rt.form_selection_marker


def set_form_selection_marker(app: Any, marker: tuple[str, str | None] | None) -> None:
    runtime(app).form_selection_marker = marker


# --- Draft debouncers (stored inside runtime state, not on app) ---------------------------------

def peek_debouncer(app: Any, kind: str) -> Any:
    rt = peek_runtime(app)
    if rt is None:
        return None
    return rt.form_draft if kind == "form" else rt.answer_draft


def ensure_debouncer(app: Any, kind: str, on_due: Callable[[], Any]) -> Any:
    existing = peek_debouncer(app, kind)
    if existing is not None:
        return existing
    loop = getattr(app, "loop", None)
    if loop is None or not callable(getattr(loop, "call_later", None)):
        return None
    from .draft_debounce import DraftDebouncer, loop_scheduler

    draft = DraftDebouncer(loop_scheduler(loop), on_due)
    rt = runtime(app)
    if kind == "form":
        rt.form_draft = draft
    else:
        rt.answer_draft = draft
    return draft


# --- App navigation / exit helpers --------------------------------------------------------------

def leave_confirmation_active(app: Any) -> bool:
    return bool(getattr(app, "_leave_confirmation_active", False))


def set_leave_confirmation_active(app: Any, active: bool) -> None:
    app._leave_confirmation_active = bool(active)


def leave_ai_practice_home(app: Any) -> None:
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


def restore_ai_form_on_back(app: Any) -> None:
    app.refresh_ai_form_connection()
    app._set_ai_form_busy(has_active_request(app))


def restore_material_task_on_back(app: Any) -> None:
    task_id = material_task_id(app)
    if task_id is not None:
        app.show_material_task(task_id)


def restore_ai_proposal_on_back(app: Any) -> None:
    pid = proposal_id(app)
    if pid is not None:
        app._render_ai_proposal(pid)
