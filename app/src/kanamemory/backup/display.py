"""Pure presentation text and model builders for backup/restore flows (Design 13 S7.6b)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .model import (
    BackupStageModel,
    CleanupConfirmModel,
    RecordManagerOverviewModel,
    RecordManagerPageModel,
    ReopenFailedModel,
    RestoreConfirmModel,
)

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
    return f"{prefix}-{stamp}.zip"


def converted_filename(stamp: str) -> str:
    return f"KanaMemory-records-converted-{stamp}.zip"


def scoped_export_filename(stamp: str, scope_tag: str) -> str:
    safe_tag = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(scope_tag or "range")).strip("_")
    safe_tag = safe_tag or "range"
    return f"KanaMemory-records-{safe_tag}-{stamp}.zip"


def convert_success_notice(summary: Mapping[str, Any]) -> str:
    return "已转换并导出。\n" + restore_summary(summary) + "\n当前学习记录未替换，原文件仍可保留。"


EXPORT_PRESET_ITEMS: tuple[tuple[str, str], ...] = (
    ("all", "全部记录（完整可恢复备份）"),
    ("1d", "最近 1 天（今天）"),
    ("3d", "最近 3 天"),
    ("7d", "最近 7 天"),
    ("30d", "最近 30 天"),
    ("progress_only", "仅当前学习进度（不含历史明细）"),
    ("custom", "自定义日期范围"),
)

CLEANUP_PRESET_ITEMS: tuple[tuple[str, str], ...] = (
    ("keep_7d", "保留最近 7 天，清理更早历史"),
    ("keep_30d", "保留最近 30 天，清理更早历史"),
    ("keep_3d", "保留最近 3 天，清理更早历史"),
    ("keep_1d", "保留最近 1 天，清理更早历史"),
    ("all_cleanable", "清理全部可清理历史（保留全部进度）"),
    ("before_date", "自定义：清理此日期之前"),
)

_EXPORT_LABEL_TO_CODE = {label: code for code, label in EXPORT_PRESET_ITEMS}
_EXPORT_CODE_TO_LABEL = {code: label for code, label in EXPORT_PRESET_ITEMS}
_CLEANUP_LABEL_TO_CODE = {label: code for code, label in CLEANUP_PRESET_ITEMS}
_CLEANUP_CODE_TO_LABEL = {code: label for code, label in CLEANUP_PRESET_ITEMS}


def export_preset_code(label: str | None) -> str:
    return _EXPORT_LABEL_TO_CODE.get(str(label or ""), "7d")


def cleanup_preset_code(label: str | None) -> str:
    return _CLEANUP_LABEL_TO_CODE.get(str(label or ""), "keep_7d")


def format_bytes(num_bytes: int | float) -> str:
    value = max(0.0, float(num_bytes or 0))
    if value < 1024:
        return f"{int(value)} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    if value < 1024 * 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB"
    return f"{value / (1024 * 1024 * 1024):.2f} GB"


def export_scope_hint(preset: str, *, include_progress: bool) -> str:
    if preset == "all":
        return "将导出完整的多 JSON ZIP 备份，可用于本机或跨设备恢复。"
    if preset == "progress_only":
        return "仅导出当前学习进度、复习安排与设置（多 JSON ZIP），体积最小；仅供查看与分析，不能直接覆盖恢复。"
    progress_part = "及当前学习进度快照" if include_progress else "（不含完整进度快照）"
    return f"将导出所选时间范围的学习历史{progress_part}（多 JSON ZIP）；仅供查看与分析，不能直接覆盖恢复。"


def _cleanup_parts(counts: Mapping[str, Any]) -> list[str]:
    parts: list[str] = []
    archived_receipts = int(counts.get("archived_receipts", 0))
    archived_q = int(counts.get("archived_practice_rows", 0))
    course_q = int(counts.get("course_questions_deleted", 0))
    total_q = archived_q + course_q
    if archived_receipts:
        parts.append(f"归档练习 {archived_receipts} 份")
    if total_q:
        parts.append(f"已完成旧题卷 {total_q} 题")
    exposure = int(counts.get("evidence_exposure_deleted", 0))
    snapshots = int(counts.get("evidence_snapshots_stripped", 0))
    if exposure:
        parts.append(f"非计分曝光证据 {exposure} 条")
    if snapshots:
        parts.append(f"精简旧证据题干快照 {snapshots} 条")
    course_ev = int(counts.get("course_events_deleted", 0))
    if course_ev:
        parts.append(f"合并旧课程历史 {course_ev} 条")
    tail_q = int(counts.get("kana_tail_questions", 0))
    empty_s = int(counts.get("kana_empty_sessions", 0))
    attempts = int(counts.get("practice_attempts_deleted", 0))
    diag = int(counts.get("diagnostics_deleted", 0))
    tutor_apps = int(counts.get("tutor_apps_deleted", 0))
    if tail_q:
        parts.append(f"旧练习未到达尾题 {tail_q} 题")
    if empty_s:
        parts.append(f"空旧会话 {empty_s} 个")
    if attempts:
        parts.append(f"旧听写尝试 {attempts} 条")
    if diag:
        parts.append(f"已完成旧诊断 {diag} 次")
    if tutor_apps:
        parts.append(f"旧助教应用日志 {tutor_apps} 条")
    return parts


def cleanup_preview_text(preview: Mapping[str, Any]) -> str:
    counts = preview.get("counts", {})
    est = preview.get("estimated_bytes", {})
    total_items = int(preview.get("total_items", 0))
    if total_items <= 0:
        return "当前条件下没有可清理的历史记录。"
    parts = _cleanup_parts(counts)
    detail = "、".join(parts) if parts else f"共 {total_items} 项历史记录"
    est_total = int(est.get("total", 0))
    return f"预计清理：{detail}。\n预计减少约 {format_bytes(est_total)} 历史数据（完成后自动压缩数据库）。"


def cleanup_confirm_model(preview: Mapping[str, Any]) -> CleanupConfirmModel:
    label = str(preview.get("label") or "所选历史范围")
    body = (
        f"范围：{label}\n"
        + cleanup_preview_text(preview)
        + "\n\n清理前会自动在本机保存一份 ZIP 备份；所有学习进度、复习间隔、解锁状态、待练题目与个人设置都会完整保留。"
    )
    return CleanupConfirmModel(title="确认清理学习历史", body=body)


def cleanup_result_notice(result: Mapping[str, Any]) -> str:
    if not result.get("cleaned"):
        return "所选范围内没有可清理的历史记录，数据未改动。"
    before_b = int(result.get("before_bytes", 0))
    after_b = int(result.get("after_bytes", 0))
    saved_b = max(0, before_b - after_b)
    parts = _cleanup_parts(result.get("counts", {}))
    detail = "、".join(parts) if parts else "已完成历史精简"
    return (
        f"历史记录已清理：{detail}。\n"
        f"数据库大小：{format_bytes(before_b)} → {format_bytes(after_b)}"
        + (f"（释放 {format_bytes(saved_b)}）" if saved_b > 0 else "")
        + "。\n全部学习进度已保留，清理前备份已保存在本机。"
    )


def scoped_export_notice(result: Mapping[str, Any]) -> str:
    size_text = format_bytes(int(result.get("bytes", 0)))
    if result.get("restorable"):
        return f"完整学习备份已导出（ZIP，{size_text}），可用于恢复。"
    label = str(result.get("scope_label") or "指定范围")
    summary = result.get("summary") or {}
    counts = summary.get("table_counts") or {}
    ev_c = int((counts.get("learning_event") or {}).get("exported", 0))
    rev_c = int((counts.get("review_event") or {}).get("exported", 0))
    q_c = int((counts.get("learning_question") or {}).get("exported", 0))
    return (
        f"已导出「{label}」学习记录（多 JSON ZIP，{size_text}）。\n"
        f"包含课程作答 {ev_c} 条、假名复习 {rev_c} 条、课程题卷 {q_c} 条。\n"
        "此导出仅供查看与分析，不会改动当前数据。"
    )


def record_manager_model(
    overview: Mapping[str, Any],
    initial_preview: Mapping[str, Any],
    *,
    default_start: str,
    default_end: str,
    default_cutoff: str,
) -> RecordManagerPageModel:
    compacted = int(overview.get("compacted_course_reviews", 0))
    compacted_suffix = f"（另含已精简历史 {compacted} 次）" if compacted > 0 else ""
    earliest = overview.get("earliest_local_date")
    latest = overview.get("latest_local_date")
    if earliest and latest:
        date_span = f"记录时间范围：{earliest} 至 {latest}"
    else:
        date_span = "记录时间范围：暂无历史作答记录"
    cleanable_bytes = int((overview.get("cleanable_all_bytes") or {}).get("total", 0))
    cleanable_hint = (
        f"当前全部可清理历史约占 {format_bytes(cleanable_bytes)}（清理不影响学习进度）。"
        if cleanable_bytes > 0
        else "当前存储已很精简，暂无明显可清理的历史明细。"
    )
    ov_model = RecordManagerOverviewModel(
        db_size_text=f"当前数据库占用：{format_bytes(int(overview.get('db_bytes', 0)))}",
        progress_summary=(
            f"假名记忆卡 {int(overview.get('cards', 0))} 张 · "
            f"假名复习 {int(overview.get('kana_reviews', 0))} 次 · "
            f"会话 {int(overview.get('sessions', 0))} 个"
        ),
        course_summary=(
            f"课程内容 {int(overview.get('course_items', 0))} 项（{int(overview.get('course_units', 0))} 项能力）· "
            f"课程作答 {int(overview.get('course_events', 0))} 次{compacted_suffix}"
        ),
        history_summary=(
            f"历史题卷 {int(overview.get('completed_course_questions', 0))} 题（待练 {int(overview.get('pending_course_questions', 0))} 题）· "
            f"学习证据 {int(overview.get('evidence_rows', 0))} 条 · "
            f"归档练习 {int(overview.get('archived_receipts', 0))} 份"
        ),
        date_span_text=date_span,
        cleanable_hint=cleanable_hint,
        default_start_date=default_start,
        default_end_date=default_end,
        default_cutoff_date=default_cutoff,
    )
    return RecordManagerPageModel(
        overview=ov_model,
        export_preset_labels=tuple(label for _, label in EXPORT_PRESET_ITEMS),
        export_default_label=_EXPORT_CODE_TO_LABEL["7d"],
        cleanup_preset_labels=tuple(label for _, label in CLEANUP_PRESET_ITEMS),
        cleanup_default_label=_CLEANUP_CODE_TO_LABEL["keep_7d"],
        initial_export_hint=export_scope_hint("7d", include_progress=True),
        initial_cleanup_preview=cleanup_preview_text(initial_preview),
        initial_can_clean=int(initial_preview.get("total_items", 0)) > 0,
    )
