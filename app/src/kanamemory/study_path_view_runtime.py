"""Outer thin runtime binding for study path browse/detail/reference views (Design 13 S7.6c).

Holds no Toga, ``ui_components``, or ``app`` imports. All ``peek_*`` helpers are
strictly read-only so back navigation or test introspection never causes lazy
attribute writes.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from .study_path_views.model import StudyPathPageBinding, StudyPathViewRuntimeState
from .study_path_views.service import StudyPathViewService

_PAGE_ATTR = "_study_path_page"
_RUNTIME_ATTR = "_study_path_runtime"


def peek_page(app: Any) -> StudyPathPageBinding | None:
    value = getattr(app, _PAGE_ATTR, None)
    return value if isinstance(value, StudyPathPageBinding) else None


def set_page(app: Any, binding: StudyPathPageBinding) -> StudyPathPageBinding:
    setattr(app, _PAGE_ATTR, binding)
    return binding


def peek_runtime(app: Any) -> StudyPathViewRuntimeState | None:
    value = getattr(app, _RUNTIME_ATTR, None)
    return value if isinstance(value, StudyPathViewRuntimeState) else None


def runtime(app: Any) -> StudyPathViewRuntimeState:
    value = peek_runtime(app)
    if value is None:
        value = StudyPathViewRuntimeState()
        setattr(app, _RUNTIME_ATTR, value)
    return value


def service(app: Any) -> StudyPathViewService:
    return StudyPathViewService(getattr(app, "store", None), getattr(app, "repo", None))


def bind_unit(app: Any, stage_id: str, unit_id: str) -> StudyPathPageBinding:
    return set_page(app, replace(peek_page(app) or StudyPathPageBinding(), unit=(stage_id, unit_id)))


def bind_section(app: Any, section_id: str) -> StudyPathPageBinding:
    return set_page(app, replace(peek_page(app) or StudyPathPageBinding(), section_id=section_id))


def bind_reference(app: Any, entry_id: str | None) -> StudyPathPageBinding:
    return set_page(app, replace(peek_page(app) or StudyPathPageBinding(), reference_entry_id=entry_id))


def current_unit(app: Any) -> tuple[str, str] | None:
    page = peek_page(app)
    if page is not None and page.unit is not None:
        return page.unit
    return getattr(app, "_study_path_unit", None)


def current_section_id(app: Any) -> str | None:
    page = peek_page(app)
    if page is not None and page.section_id is not None:
        return page.section_id
    return getattr(app, "_study_path_section_id", None)


def current_reference_entry_id(app: Any) -> str | None:
    page = peek_page(app)
    if page is not None:
        return page.reference_entry_id
    return getattr(app, "_study_reference_entry_id", None)


def set_notice(app: Any, text: str | None) -> None:
    runtime(app).notice = text


def take_notice(app: Any) -> str | None:
    rt = peek_runtime(app)
    if rt is None:
        return None
    notice, rt.notice = rt.notice, None
    return notice


def is_adding(app: Any) -> bool:
    rt = peek_runtime(app)
    if rt is not None:
        return bool(rt.adding)
    return bool(getattr(app, "_study_path_adding", False))


def set_adding(app: Any, active: bool) -> None:
    runtime(app).adding = bool(active)


def mark_queue_recomputed(app: Any) -> None:
    runtime(app).queue_recomputed = True


def consume_queue_recomputed(app: Any) -> bool:
    rt = peek_runtime(app)
    if rt is None or not rt.queue_recomputed:
        return False
    rt.queue_recomputed = False
    return True


def is_confirming_leave(app: Any) -> bool:
    return bool(getattr(app, "_leave_confirmation_active", False))


def request_removal_confirm(app: Any, *, dialog_builder, on_confirmed) -> bool:
    """Guard and schedule one async confirmation dialog without mutating app attrs inside page modules."""
    if is_confirming_leave(app):
        return False
    app._leave_confirmation_active = True
    token = getattr(app, "_page_token", None)

    async def confirm():
        try:
            confirmed = await app.main_window.dialog(dialog_builder())
            if confirmed and token == getattr(app, "_page_token", None):
                on_confirmed()
        finally:
            app._leave_confirmation_active = False

    app.loop.create_task(confirm())
    return True
