"""Pure presentation text and model builders for backup/restore flows (Design 13 S7.6b)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import BackupStageModel, ReopenFailedModel, RestoreConfirmModel

BUSY_BLOCK_MESSAGE = "请等当前的生成、识别或其他操作结束后，再进行备份或恢复；当前操作和输入会保留。"
UNSAVED_CHECKPOINT_MESSAGE = "当前进度尚未保存，请稍后重试。"
STAGE_SUBTITLE = "记录较多时需要一些时间。"
CANCEL_BUTTON_LABEL = "取消"
CANCELLING_TEXT = "正在安全取消，请稍候…"
REOPEN_FAILED_COMMITTED_MESSAGE = "学习记录已恢复，但界面无法重新载入，请退出后重新打开应用。"
REOPEN_FAILED_DEFAULT_MESSAGE = "无法重新打开学习记录，请退出后重新打开应用。"
EXIT_APP_LABEL = "退出应用"
RESTORE_DIALOG_TITLE = "恢复学习备份"


def restore_summary(summary: Mapping[str, Any]) -> str:
    courses = summary.get("learning_content", 0)
    reviews = summary["reviews"] + summary.get("learning_reviews", 0)
    if courses:
        return f"假名记忆卡 {summary['cards']} 张\n课程内容 {courses} 项\n复习记录 {reviews} 次"
    return f"备份含 {summary['cards']} 张学习卡、{reviews} 次复习。"


def stage_model(title: str) -> BackupStageModel:
    return BackupStageModel(
        title=title,
        subtitle=STAGE_SUBTITLE,
        cancel_label=CANCEL_BUTTON_LABEL,
        cancelling_text=CANCELLING_TEXT,
    )


def reopen_failed_model(*, committed: bool) -> ReopenFailedModel:
    return ReopenFailedModel(
        message=REOPEN_FAILED_COMMITTED_MESSAGE if committed else REOPEN_FAILED_DEFAULT_MESSAGE,
        exit_label=EXIT_APP_LABEL,
    )


def restore_confirm_model(summary: Mapping[str, Any], *, converted: bool) -> RestoreConfirmModel:
    prefix = "旧格式已转换。\n" if converted else ""
    body = prefix + restore_summary(summary) + "\n恢复会替换当前学习记录和设置，并先在本机保留恢复前的备份。"
    return RestoreConfirmModel(title=RESTORE_DIALOG_TITLE, body=body)


def export_filename(stamp: str, *, previous: bool) -> str:
    prefix = "KanaMemory-before-restore" if previous else "KanaMemory-records"
    return f"{prefix}-{stamp}.json"


def converted_filename(stamp: str) -> str:
    return f"KanaMemory-records-converted-{stamp}.json"


def convert_success_notice(summary: Mapping[str, Any]) -> str:
    return "已转换并导出。\n" + restore_summary(summary) + "\n当前学习记录未替换，原文件仍可保留。"
