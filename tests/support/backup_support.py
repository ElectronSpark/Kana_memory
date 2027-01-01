"""Test helpers for backup runtime state inspection and setup (Design 13 S7.6b)."""
from __future__ import annotations

from typing import Any

from kanamemory import backup_runtime


def state(app: Any):
    return backup_runtime.state(app)


def is_busy(app: Any) -> bool:
    return backup_runtime.is_busy(app)


def is_closing(app: Any) -> bool:
    return backup_runtime.is_closing(app)


def reopen_failed(app: Any) -> bool:
    return backup_runtime.reopen_failed(app)


def restore_committed(app: Any) -> bool:
    return backup_runtime.restore_committed(app)


def current_job(app: Any) -> Any:
    return backup_runtime.current_job(app)


def cancel_requested(app: Any) -> bool:
    return backup_runtime.cancel_requested(app)


def cancel_notice(app: Any) -> Any:
    return backup_runtime.cancel_notice(app)


def has_active_request(app: Any) -> bool:
    return backup_runtime.has_active_request(app)


def set_busy(app: Any, busy: bool, *, job: Any = None) -> None:
    st = backup_runtime.state(app)
    st.busy = bool(busy)
    if job is not None or not busy:
        st.job = job


def set_request_active(app: Any, active: bool) -> None:
    backup_runtime.state(app).request = bool(active)


def set_restore_committed(app: Any, committed: bool) -> None:
    backup_runtime.state(app).restore_committed = bool(committed)
