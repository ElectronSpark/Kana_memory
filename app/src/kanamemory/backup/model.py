"""Presentation and runtime state models for backup/restore flows (Design 13 S7.6b)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BackupStageModel:
    title: str
    subtitle: str
    cancel_label: str
    cancelling_text: str


@dataclass(frozen=True)
class ReopenFailedModel:
    message: str
    exit_label: str


@dataclass(frozen=True)
class RestoreConfirmModel:
    title: str
    body: str


@dataclass
class BackupState:
    busy: bool = False
    job: Any = None
    closing: bool = False
    reopen_failed: bool = False
    cancel_requested: bool = False
    cancel_notice: Any = None
    restore_committed: bool = False
    request: bool = False
