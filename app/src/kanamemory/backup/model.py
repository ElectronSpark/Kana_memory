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


@dataclass(frozen=True)
class CleanupConfirmModel:
    title: str
    body: str


@dataclass(frozen=True)
class RecordManagerOverviewModel:
    db_size_text: str
    progress_summary: str
    course_summary: str
    history_summary: str
    date_span_text: str
    cleanable_hint: str
    default_start_date: str
    default_end_date: str
    default_cutoff_date: str


@dataclass(frozen=True)
class RecordManagerPageModel:
    overview: RecordManagerOverviewModel
    export_preset_labels: tuple[str, ...]
    export_default_label: str
    cleanup_preset_labels: tuple[str, ...]
    cleanup_default_label: str
    initial_export_hint: str
    initial_cleanup_preview: str
    initial_can_clean: bool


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
