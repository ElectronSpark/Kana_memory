"""Pure widget and dialog builders for backup stages (Design 13 C4, S7.6b)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import BackupStageModel, ReopenFailedModel, RestoreConfirmModel


@dataclass
class BusyViewHandles:
    root: Any
    notice: Any
    cancel_button: Any


def build_busy_view(
    model: BackupStageModel,
    *,
    on_cancel: Callable[[Any], Any],
) -> BusyViewHandles:
    notice = u.label(model.title, size=20)
    cancel = u.button(model.cancel_label, lambda w, **kw: on_cancel(w))
    root = u.col(notice, u.label(model.subtitle, size=14), cancel, padding=24)
    return BusyViewHandles(root=root, notice=notice, cancel_button=cancel)


def mark_cancelling(handles: BusyViewHandles, text: str) -> None:
    handles.notice.text = text
    handles.cancel_button.enabled = False


def build_reopen_failed_view(
    model: ReopenFailedModel,
    *,
    on_exit: Callable[[Any], Any],
) -> Any:
    return u.col(
        u.label(model.message),
        u.button(model.exit_label, lambda w, **kw: on_exit(w)),
        padding=24,
    )


def build_restore_confirm_dialog(model: RestoreConfirmModel) -> Any:
    return u.toga.ConfirmDialog(model.title, model.body)
