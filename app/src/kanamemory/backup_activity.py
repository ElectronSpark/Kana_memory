"""Read the backup barrier without loading the backup or page coordinators."""
from __future__ import annotations

from typing import Any

from .backup.model import BackupState


def peek_state(app: Any) -> BackupState | None:
    return getattr(app, "_backup_state", None)


def is_busy(app: Any) -> bool:
    current = peek_state(app)
    return bool((current is not None and current.busy) or getattr(app, "_backup_busy", False))
