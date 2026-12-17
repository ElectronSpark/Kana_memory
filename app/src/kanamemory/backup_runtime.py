"""Shell runtime coordinator for exclusive backup/restore state (Design 13 S7.6b)."""
from __future__ import annotations

import asyncio
from typing import Any

from . import ai_assistant_runtime as _ai_rt
from . import app_views_runtime as _views_rt
from . import ink_runtime as _ink_rt
from . import practice_setup_runtime as _setup_rt
from .backup import display as _display
from .backup.model import BackupState
from .backup_activity import is_busy, peek_state
from .backup_worker import BackupCancelled
from .learning_store import LearningStore


def state(app: Any) -> BackupState:
    current = peek_state(app)
    if current is None:
        current = BackupState(
            busy=bool(getattr(app, "_backup_busy", False)),
            job=getattr(app, "_backup_job", None),
            closing=bool(getattr(app, "_backup_closing", False)),
            reopen_failed=bool(getattr(app, "_backup_reopen_failed", False)),
            cancel_requested=bool(getattr(app, "_backup_cancel_requested", False)),
            cancel_notice=getattr(app, "_backup_cancel_notice", None),
            restore_committed=bool(getattr(app, "_backup_restore_committed", False)),
            request=bool(getattr(app, "_backup_request", False)),
        )
        app._backup_state = current
    return current


def is_closing(app: Any) -> bool:
    current = peek_state(app)
    return bool((current.closing if current is not None else False) or getattr(app, "_backup_closing", False))


def set_closing(app: Any, value: bool) -> None:
    state(app).closing = bool(value)


def reopen_failed(app: Any) -> bool:
    current = peek_state(app)
    return bool(
        (current.reopen_failed if current is not None else False)
        or getattr(app, "_backup_reopen_failed", False)
    )


def restore_committed(app: Any) -> bool:
    current = peek_state(app)
    if current is not None:
        return bool(current.restore_committed)
    return bool(getattr(app, "_backup_restore_committed", False))


def current_job(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.job is not None:
        return current.job
    return getattr(app, "_backup_job", None)


def cancel_requested(app: Any) -> bool:
    current = peek_state(app)
    if current is not None:
        return bool(current.cancel_requested)
    return bool(getattr(app, "_backup_cancel_requested", False))


def cancel_notice(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.cancel_notice is not None:
        return current.cancel_notice
    return getattr(app, "_backup_cancel_notice", None)


def has_active_request(app: Any) -> bool:
    current = peek_state(app)
    return bool((current.request if current is not None else False) or getattr(app, "_backup_request", False))


def try_begin_request(app: Any, *, reset_committed: bool = False) -> bool:
    if has_active_request(app):
        return False
    current = state(app)
    current.request = True
    if reset_committed:
        current.restore_committed = False
        if hasattr(app, "_backup_restore_committed"):
            app._backup_restore_committed = False
    return True


def end_request(app: Any) -> None:
    state(app).request = False
    if hasattr(app, "_backup_request"):
        app._backup_request = False


def other_app_work() -> bool:
    from .example_runtime import is_readonly_prewarm_task

    current = asyncio.current_task()
    for task in asyncio.all_tasks():
        if task is current or task.done() or is_readonly_prewarm_task(task):
            continue
        awaited = task.get_coro()
        seen = set()
        while awaited is not None and id(awaited) not in seen:
            seen.add(id(awaited))
            frame = getattr(awaited, "cr_frame", None) or getattr(awaited, "gi_frame", None)
            if frame is not None and str(frame.f_globals.get("__name__", "")).startswith("kanamemory."):
                return True
            awaited = getattr(awaited, "cr_await", None) or getattr(awaited, "gi_yieldfrom", None)
    return False


def check_ready(app: Any) -> None:
    if is_closing(app):
        raise BackupCancelled()
    if (
        any(
            getattr(app, name, False)
            for name in ("_ink_busy", "_starting_practice", "_model_checking", "_model_downloading")
        )
        or _setup_rt.is_starting(app)
        or _views_rt.is_model_busy(app)
        or _views_rt.is_deleting_learning_data(app)
        or _ink_rt.is_busy(app)
        or _ai_rt.has_active_request(app)
        or other_app_work()
    ):
        raise RuntimeError(_display.BUSY_BLOCK_MESSAGE)


def request_cancel(app: Any, *, expected_job: Any = None) -> bool:
    """Request cancellation without releasing the worker's write barrier."""
    job = current_job(app)
    if (
        not is_busy(app)
        or reopen_failed(app)
        or job is None
        or (expected_job is not None and job is not expected_job)
    ):
        return False
    current = state(app)
    if not current.cancel_requested:
        job.cancel()
        current.cancel_requested = True
        update = cancel_notice(app)
        if update is not None:
            update()
    return True


def store_snapshot_params(app: Any) -> tuple[Any, Any, Any, Any]:
    old = app.store
    return old, old.data_dir, None if old._device_local else old.zone, old.practice_lane


def begin_stage(app: Any, job: Any, cancel_notice_cb: Any, content: Any, *, native=None) -> Any:
    current = state(app)
    bridge = getattr(app, "_native_ui", None)
    retained = bridge.capture() if bridge is not None else None
    app._page_token += 1
    current.busy = True
    current.job = job
    current.cancel_requested = False
    current.cancel_notice = cancel_notice_cb
    current.restore_committed = False
    if native is not None and retained is not None:
        bridge.show(native)
        return retained
    if bridge is not None:
        bridge.show(None)
    app.main_window.content = content
    return retained


def record_stage_exit(app: Any, *, committed: bool) -> None:
    current = state(app)
    current.cancel_notice = None
    current.cancel_requested = False
    current.restore_committed = committed


def reopen_stores(old: Any, data_dir: Any, zone: Any, lane: Any, *, study_store_cls: Any, imported: bool) -> tuple[Any, LearningStore]:
    reopened = None
    try:
        reopened = study_store_cls(data_dir, time_zone=zone)
        reopened.practice_lane = lane
        learning = LearningStore(reopened)
        from .practice_round import restore_connection

        restore_connection(old, reopened, imported=imported)
        return reopened, learning
    except Exception:
        if reopened is not None:
            reopened.close()
        raise


def fail_reopen(app: Any, content: Any) -> None:
    current = state(app)
    current.reopen_failed = True
    current.job = None
    if (bridge := getattr(app, "_native_ui", None)) is not None:
        bridge.show(None)
    app.main_window.content = content


def install_reopened_stores(app: Any, reopened: Any, learning: Any) -> None:
    app.store, app.learning_store = reopened, learning
    app._study_path_service_key = None
    app._study_path_service_value = None


def finish_stage(app: Any, previous_content: Any, retained: Any, *, restored: bool = False) -> None:
    current = state(app)
    current.busy = False
    current.job = None
    app._page_token += 1
    if restored:
        # Rebuild the app root before returning it to the window. The old page
        # and its native actions may still refer to data replaced by the import.
        return
    if app.main_window.content is not previous_content:
        app.main_window.content = previous_content
    bridge = getattr(app, "_native_ui", None)
    if not restored and retained is not None and bridge is not None:
        bridge.show(retained.source, retained=retained)


def refresh_restored_app(app: Any, previous_content: Any) -> None:
    from .kana_practice_runtime import clear_session

    clear_session(app)
    app.back_stack.pages.clear()
    app._practice_preferences = app._clean_preferences(app.store.get_setting("practice_preferences", {}))
    try:
        arrangement = getattr(app, "study_arrangement", None)
        if callable(arrangement):
            arrangement().reconcile_scopes()
    except Exception as error:
        from .diagnostic_events import record_error
        record_error("arrangement_scopes", "reconcile", error)
    app.show_home()
    app.back_stack.pages.clear()
    app.main_window.content = previous_content


def record_management_overview(app: Any) -> dict[str, Any]:
    return app.store.record_management_overview()


def preview_record_cleanup(app: Any, options: Any) -> dict[str, Any]:
    return app.store.preview_record_cleanup(options)
