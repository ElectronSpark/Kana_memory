"""Test seam for AI assistant authoring, workflow, and practice (Design 13 S7.5b).

Reads page/runtime state through ``ai_assistant_runtime`` when active and falls
back to legacy attributes on minimal test doubles.
"""
from __future__ import annotations

try:
    from kanamemory import ai_assistant_runtime as _rt
except ImportError:  # Before S7.5b lands.
    _rt = None


def _page(app):
    return None if _rt is None else _rt.peek_page(app)


def _runtime(app):
    return None if _rt is None else _rt.peek_runtime(app)


def _page_attr(app, attr, legacy):
    page = _page(app)
    if page is not None:
        value = getattr(page, attr, None)
        if value is not None:
            return value
    return getattr(app, legacy, None)


def _runtime_attr(app, attr, legacy):
    rt = _runtime(app)
    if rt is not None:
        return getattr(rt, attr, None)
    return getattr(app, legacy, None)


def form_context(app):
    return _page_attr(app, "form_context", "_ai_form_context")


def form_fields(app):
    return _page_attr(app, "form_fields", "_ai_form_fields")


def form_status(app):
    return _page_attr(app, "form_status", "_ai_form_status")


def generate_button(app):
    return _page_attr(app, "generate_button", "_ai_generate_button")


def cancel_button(app):
    return _page_attr(app, "cancel_button", "_ai_cancel_button")


def connection_slot(app):
    return _page_attr(app, "connection_slot", "_ai_connection_slot")


def source_scope_label(app):
    return _page_attr(app, "source_scope_label", "_ai_source_scope_label")


def target_query(app):
    return _page_attr(app, "target_query", "_ai_target_query")


def proposal_id(app):
    return _page_attr(app, "proposal_id", "_ai_proposal_id")


def review_controls(app):
    return _page_attr(app, "review_controls", "_ai_review_controls")


def material_task_id(app):
    return _page_attr(app, "material_task_id", "_material_task_id")


def question_preview(app):
    return _page_attr(app, "question_preview", "_ai_question_preview")


def current(app):
    return _page_attr(app, "current", "_ai_current")


def answer_input(app):
    return _page_attr(app, "answer_input", "_ai_answer_input")


def question_status(app):
    return _page_attr(app, "question_status", "_ai_question_status")


def request_operation(app):
    return _runtime_attr(app, "request_operation", "_ai_request_operation")


def material_run(app):
    return _runtime_attr(app, "material_run", "_ai_material_run")


def request_task(app):
    return _runtime_attr(app, "request_task", "_ai_request_task")


def set_request_operation(app, operation):
    if _rt is not None:
        _rt.set_request_operation(app, operation)
    else:
        setattr(app, "_ai_request_operation", operation)


def set_material_run(app, run):
    if _rt is not None:
        _rt.set_material_run(app, run)
    else:
        setattr(app, "_ai_material_run", run)


def set_request_state(app, *, operation=None, run=None, task=None):
    set_request_operation(app, operation)
    set_material_run(app, run)
    if _rt is not None:
        _rt.set_request_task(app, task)
    else:
        setattr(app, "_ai_request_task", task)


def set_answer_input(app, control):
    if _rt is not None:
        page = _rt.peek_page(app)
        _rt.bind_practice_question(
            app,
            current=None if page is None else page.current,
            answer_input=control,
            question_status=None if page is None else page.question_status,
        )
    else:
        setattr(app, "_ai_answer_input", control)


def set_form_binding(
    app,
    *,
    context=None,
    fields=None,
    status=None,
    generate_button=None,
    cancel_button=None,
    connection_slot=None,
    source_scope_label=None,
):
    if _rt is not None:
        _rt.bind_form_page(
            app,
            context=context,
            fields=fields,
            status=status,
            generate_button=generate_button,
            cancel_button=cancel_button,
            connection_slot=connection_slot,
            source_scope_label=source_scope_label,
        )
    else:
        if context is not None:
            app._ai_form_context = context
        if fields is not None:
            app._ai_form_fields = fields
        if status is not None:
            app._ai_form_status = status
        if generate_button is not None:
            app._ai_generate_button = generate_button
        if cancel_button is not None:
            app._ai_cancel_button = cancel_button
        if connection_slot is not None:
            app._ai_connection_slot = connection_slot
        if source_scope_label is not None:
            app._ai_source_scope_label = source_scope_label
