"""Test helpers for feedback runtime & page-binding inspection (Design 13 S7.6a)."""
from __future__ import annotations

from typing import Any

from kanamemory import feedback_runtime


def editor(app: Any) -> dict[str, Any] | None:
    return feedback_runtime.editor(app)


def detail(app: Any) -> dict[str, Any] | None:
    return feedback_runtime.detail(app)


def manager_state(app: Any) -> dict[str, Any] | None:
    return feedback_runtime.manager_state(app)


def manager_controls(app: Any) -> dict[str, Any]:
    return feedback_runtime.manager_controls(app)


def peek_page(app: Any):
    return feedback_runtime.peek_page(app)


def selected(app: Any) -> set[str]:
    return feedback_runtime.selected_ids(app)


def peek_selected(app: Any) -> set[str]:
    return feedback_runtime.peek_selected_ids(app)


def set_selected(app: Any, ids: set[str]) -> None:
    chosen = feedback_runtime.selected_ids(app)
    chosen.clear()
    chosen.update(ids)


def selection_label(app: Any) -> Any:
    return feedback_runtime.selection_label(app)


def bulk_buttons(app: Any) -> list[Any]:
    return feedback_runtime.bulk_buttons(app)


def page_switches(app: Any) -> list[tuple[str, Any]]:
    return feedback_runtime.page_switches(app)


def export_controls(app: Any) -> dict[str, Any] | None:
    return feedback_runtime.export_controls(app)


def export_status(app: Any) -> Any:
    return feedback_runtime.export_status(app)


def export_actions(app: Any) -> Any:
    return feedback_runtime.export_actions(app)


def export_defaults(app: Any) -> dict[str, Any]:
    return feedback_runtime.export_defaults(app)


def export_pending(app: Any) -> bool:
    return feedback_runtime.export_pending(app)


def set_export_pending(app: Any, value: bool) -> None:
    feedback_runtime.set_export_pending(app, value)


def export_job(app: Any) -> Any:
    return feedback_runtime.export_job(app)


def export_state(app: Any) -> dict[str, Any]:
    return feedback_runtime.export_state(app)


def delete_pending(app: Any) -> bool:
    return feedback_runtime.delete_pending(app)


def set_delete_pending(app: Any, value: bool) -> None:
    feedback_runtime.set_delete_pending(app, value)


def analysis_view(app: Any) -> dict[str, Any] | None:
    return feedback_runtime.analysis_view(app)


def analysis_consents(app: Any) -> set[str]:
    return feedback_runtime.analysis_consents(app)


def set_analysis_consents(app: Any, consents: set[str]) -> None:
    rt = feedback_runtime.runtime(app)
    rt.analysis_consents.clear()
    rt.analysis_consents.update(consents)


def batch_view(app: Any) -> dict[str, Any] | None:
    return feedback_runtime.batch_view(app)


def batch_running(app: Any) -> bool:
    return feedback_runtime.batch_running(app)


def set_batch_running(app: Any, value: bool) -> None:
    feedback_runtime.set_batch_running(app, value)


def batch_consents(app: Any) -> set[str]:
    return feedback_runtime.batch_consents(app)
