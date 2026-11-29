"""Shell runtime coordinator for feedback pages, export state, and analysis stores (Design 13 S7.6a)."""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from .feedback.model import FeedbackPageBinding, FeedbackRuntimeState
from .feedback_analysis import FeedbackAnalysisStore


def peek_page(app: Any) -> FeedbackPageBinding | None:
    return getattr(app, "_feedback_page", None)


def page(app: Any) -> FeedbackPageBinding:
    current = peek_page(app)
    if current is None:
        current = FeedbackPageBinding()
        app._feedback_page = current
    return current


def _update_page(app: Any, **changes: Any) -> FeedbackPageBinding:
    updated = replace(page(app), **changes)
    app._feedback_page = updated
    return updated


def peek_runtime(app: Any) -> FeedbackRuntimeState | None:
    return getattr(app, "_feedback_runtime", None)


def runtime(app: Any) -> FeedbackRuntimeState:
    current = peek_runtime(app)
    if current is None:
        defaults = getattr(app, "_feedback_export_defaults", None)
        export_state = getattr(app, "_feedback_export_state", None)
        current = FeedbackRuntimeState(
            delete_pending=bool(getattr(app, "_feedback_delete_pending", False)),
            export_defaults=dict(defaults) if isinstance(defaults, dict) else {"format": "zip", "archive": True},
            export_pending=bool(getattr(app, "_feedback_export_pending", False)),
            export_job=getattr(app, "_feedback_export_job", None),
            export_state=dict(export_state) if isinstance(export_state, dict) else {"stage": "idle", "timings_ms": {}},
            analysis_consents=set(getattr(app, "_feedback_analysis_consents", set())),
            batch_running=bool(getattr(app, "_feedback_batch_running", False)),
            batch_consents=set(getattr(app, "_feedback_batch_consents", set())),
        )
        app._feedback_runtime = current
    return current


# --- Page bindings (all updates use dataclasses.replace to keep sibling handles intact) ---


def editor(app: Any) -> dict[str, Any] | None:
    binding = peek_page(app)
    if binding is not None and binding.editor is not None:
        return binding.editor
    return getattr(app, "_report_editor", None)


def bind_editor(app: Any, state: dict[str, Any]) -> None:
    _update_page(app, editor=state)


def detail(app: Any) -> dict[str, Any] | None:
    binding = peek_page(app)
    if binding is not None and binding.detail is not None:
        return binding.detail
    return getattr(app, "_report_detail", None)


def bind_detail(
    app: Any,
    state: dict[str, Any],
    *,
    export_controls: dict[str, Any],
    export_status: Any,
    export_actions: Any,
) -> None:
    _update_page(
        app,
        detail=state,
        export_controls=export_controls,
        export_status=export_status,
        export_actions=export_actions,
    )


def selected_ids(app: Any) -> set[str]:
    binding = peek_page(app)
    if binding is not None and binding.selected is not None:
        return binding.selected
    legacy = getattr(app, "_feedback_selected", None)
    if isinstance(legacy, set):
        _update_page(app, selected=legacy)
        return legacy
    created: set[str] = set()
    _update_page(app, selected=created)
    return created


def peek_selected_ids(app: Any) -> set[str]:
    binding = peek_page(app)
    if binding is not None and binding.selected is not None:
        return binding.selected
    legacy = getattr(app, "_feedback_selected", None)
    return legacy if isinstance(legacy, set) else set()


def manager_state(app: Any) -> dict[str, Any] | None:
    binding = peek_page(app)
    if binding is not None and binding.manager_state is not None:
        return binding.manager_state
    return getattr(app, "_feedback_manager_state", None)


def manager_controls(app: Any) -> dict[str, Any]:
    binding = peek_page(app)
    if binding is not None and binding.manager_controls is not None:
        return binding.manager_controls
    return getattr(app, "_feedback_manager_controls", {}) or {}


def selection_label(app: Any) -> Any:
    binding = peek_page(app)
    if binding is not None and binding.selection_label is not None:
        return binding.selection_label
    return getattr(app, "_feedback_selection_label", None)


def bulk_buttons(app: Any) -> list[Any]:
    binding = peek_page(app)
    if binding is not None and binding.bulk_buttons is not None:
        return binding.bulk_buttons
    return getattr(app, "_feedback_bulk_buttons", []) or []


def page_switches(app: Any) -> list[tuple[str, Any]]:
    binding = peek_page(app)
    if binding is not None and binding.page_switches is not None:
        return binding.page_switches
    return getattr(app, "_feedback_page_switches", []) or []


def export_controls(app: Any) -> dict[str, Any] | None:
    binding = peek_page(app)
    if binding is not None and binding.export_controls is not None:
        return binding.export_controls
    return getattr(app, "_feedback_export_controls", None)


def export_status(app: Any) -> Any:
    binding = peek_page(app)
    if binding is not None and binding.export_status is not None:
        return binding.export_status
    return getattr(app, "_feedback_export_status", None)


def export_actions(app: Any) -> Any:
    binding = peek_page(app)
    if binding is not None and binding.export_actions is not None:
        return binding.export_actions
    return getattr(app, "_feedback_export_actions", None)


def bind_manager(
    app: Any,
    *,
    state: dict[str, Any],
    selected: set[str],
    manager_controls: dict[str, Any],
    selection_label: Any,
    bulk_buttons: list[Any],
    page_switches: list[tuple[str, Any]],
    export_controls: dict[str, Any],
    export_status: Any,
    export_actions: Any,
) -> None:
    _update_page(
        app,
        manager_state=state,
        selected=selected,
        manager_controls=manager_controls,
        selection_label=selection_label,
        bulk_buttons=bulk_buttons,
        page_switches=page_switches,
        export_controls=export_controls,
        export_status=export_status,
        export_actions=export_actions,
    )


def analysis_view(app: Any) -> dict[str, Any] | None:
    binding = peek_page(app)
    if binding is not None and binding.analysis_view is not None:
        return binding.analysis_view
    return getattr(app, "_feedback_analysis_view", None)


def bind_analysis_view(app: Any, view: dict[str, Any]) -> None:
    _update_page(app, analysis_view=view)


def batch_view(app: Any) -> dict[str, Any] | None:
    binding = peek_page(app)
    if binding is not None and binding.batch_view is not None:
        return binding.batch_view
    return getattr(app, "_feedback_batch_view", None)


def bind_batch_view(app: Any, view: dict[str, Any]) -> None:
    _update_page(app, batch_view=view)


# --- Runtime session state (not rolled back with BackStack) ---


def delete_pending(app: Any) -> bool:
    rt = peek_runtime(app)
    return bool((rt.delete_pending if rt is not None else False) or getattr(app, "_feedback_delete_pending", False))


def set_delete_pending(app: Any, value: bool) -> None:
    runtime(app).delete_pending = bool(value)
    if hasattr(app, "_feedback_delete_pending"):
        app._feedback_delete_pending = bool(value)


def export_defaults(app: Any) -> dict[str, Any]:
    rt = peek_runtime(app)
    if rt is not None:
        return dict(rt.export_defaults)
    legacy = getattr(app, "_feedback_export_defaults", None)
    return dict(legacy) if isinstance(legacy, dict) else {"format": "zip", "archive": True}


def set_export_defaults(app: Any, value: dict[str, Any]) -> None:
    runtime(app).export_defaults = dict(value)


def export_pending(app: Any) -> bool:
    rt = peek_runtime(app)
    return bool((rt.export_pending if rt is not None else False) or getattr(app, "_feedback_export_pending", False))


def set_export_pending(app: Any, value: bool) -> None:
    runtime(app).export_pending = bool(value)
    if hasattr(app, "_feedback_export_pending"):
        app._feedback_export_pending = bool(value)


def export_job(app: Any) -> Any:
    rt = peek_runtime(app)
    if rt is not None and rt.export_job is not None:
        return rt.export_job
    return getattr(app, "_feedback_export_job", None)


def set_export_job(app: Any, job: Any) -> None:
    runtime(app).export_job = job


def export_state(app: Any) -> dict[str, Any]:
    rt = peek_runtime(app)
    if rt is not None:
        return rt.export_state
    legacy = getattr(app, "_feedback_export_state", None)
    return legacy if isinstance(legacy, dict) else {"stage": "idle", "timings_ms": {}}


def set_export_state(app: Any, state: dict[str, Any]) -> None:
    runtime(app).export_state = state


def analysis_consents(app: Any) -> set[str]:
    rt = peek_runtime(app)
    result = set(rt.analysis_consents) if rt is not None else set()
    legacy = getattr(app, "_feedback_analysis_consents", None)
    if legacy:
        result.update(legacy)
    return result


def add_analysis_consent(app: Any, consent: str) -> None:
    runtime(app).analysis_consents.add(consent)


def batch_running(app: Any) -> bool:
    rt = peek_runtime(app)
    return bool((rt.batch_running if rt is not None else False) or getattr(app, "_feedback_batch_running", False))


def set_batch_running(app: Any, value: bool) -> None:
    runtime(app).batch_running = bool(value)
    if hasattr(app, "_feedback_batch_running"):
        app._feedback_batch_running = bool(value)


def batch_consents(app: Any) -> set[str]:
    rt = peek_runtime(app)
    result = set(rt.batch_consents) if rt is not None else set()
    legacy = getattr(app, "_feedback_batch_consents", None)
    if legacy:
        result.update(legacy)
    return result


def add_batch_consent(app: Any, consent: str) -> None:
    runtime(app).batch_consents.add(consent)


# --- Store-touching boundaries (kept out of control-creating UI modules) ---


def create_export_job(app: Any, identities: list[str] | None, export_format: str) -> Any:
    from .feedback_export_worker import FeedbackExportJob

    return FeedbackExportJob(
        app.feedback_store().path,
        getattr(app.store, "data_dir", None),
        getattr(app.store, "zone", None),
        identities,
        export_format,
    )


def analysis_store(app: Any) -> FeedbackAnalysisStore:
    return FeedbackAnalysisStore(
        app.store,
        app.feedback_store(),
        learning=app.learning_store,
        repo=app.repo,
        examples=app.example_store(),
    )


def sync_personal_notes(app: Any) -> None:
    from .personal_content_notes import PersonalContentNoteStore

    PersonalContentNoteStore(app.store).sync(app.feedback_store())


def sync_compensation(app: Any) -> None:
    from .personal_content_compensation import sync

    sync(app.store, app.feedback_store())
