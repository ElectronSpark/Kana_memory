"""Pure presentation helpers and model builders for feedback views (Design 13 S7.6a)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence, Set
from copy import deepcopy
from datetime import datetime, timezone
import json
from typing import Any

from .model import (
    ANALYSIS_JOB_STATUS_TEXT,
    BATCH_STATES,
    CATEGORIES,
    EXPORT_FORMATS,
    FIELD_LABELS,
    FILTERS,
    KINDS,
    PAGE_SIZE,
    STATUSES,
    FeedbackAnalysisJobRowModel,
    FeedbackAnalysisReportModel,
    FeedbackBatchFragmentModel,
    FeedbackBatchJobRowModel,
    FeedbackBatchRecordModel,
    FeedbackDetailModel,
    FeedbackEditorModel,
    FeedbackFragmentItemModel,
    FeedbackManagerModel,
    FeedbackRecordRowModel,
)


def caption(mapping: Mapping[str, Any], value: Any, default: str) -> str:
    return next((label for label, key in mapping.items() if key == value), default)


def local_feedback_time(value: Any, zone: Any = None) -> str:
    """Show device-local time; legacy naive timestamps are interpreted as UTC."""
    try:
        stamp = datetime.fromisoformat(str(value))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone(zone).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(value or "")


def page_title(context: Mapping[str, Any]) -> str:
    page = context.get("page", {})
    return str(page.get("title") or page.get("name") or "当前页面") if isinstance(page, dict) else str(page)


def visible_tree(value: Any) -> Any:
    """Preview actual rendered content, never maintainer-only answer material."""
    if isinstance(value, dict):
        if value.get("visible") is False:
            return None
        return {
            key: visible_tree(child)
            for key, child in value.items()
            if key != "fragment_index" and not (isinstance(child, dict) and child.get("visible") is False)
        }
    if isinstance(value, list):
        return [result for child in value if (result := visible_tree(child)) is not None]
    return deepcopy(value)


def feedback_preview(context: Mapping[str, Any]) -> dict[str, Any]:
    """The full immutable context is exported, but not exposed during a quiz.

    content/practice/fragments may include expected answers needed by maintainers.
    Only public page content and capture metadata belong in an on-device preview.
    """
    return {
        key: visible_tree(context[key]) if key == "widget_tree" else deepcopy(context[key])
        for key in (
            "format",
            "version",
            "captured_at_utc",
            "page",
            "environment",
            "completeness",
            "widget_tree",
            "sha256",
        )
        if key in context
    }


def preview_json_text(context: Mapping[str, Any]) -> str:
    return json.dumps(feedback_preview(context), ensure_ascii=False, indent=2)


def selection_summary_text(selected_count: int, hidden_count: int) -> str:
    return f"已选 {selected_count} 条" + (f"（其中 {hidden_count} 条不在本页）" if hidden_count else "")


def build_editor_model(context: Mapping[str, Any], *, has_screenshot: bool) -> FeedbackEditorModel:
    return FeedbackEditorModel(
        page_title=page_title(context),
        incomplete_warning=context.get("completeness", {}).get("complete") is False,
        has_screenshot=bool(has_screenshot),
        preview_json=preview_json_text(context),
    )


def build_manager_model(
    records: Sequence[Mapping[str, Any]],
    *,
    total: int,
    status: str | None,
    query: str,
    offset: int,
    selected: Set[str],
    export_defaults: Mapping[str, Any],
    latest_batch_id: str | None,
) -> FeedbackManagerModel:
    rows: list[FeedbackRecordRowModel] = []
    for index, record in enumerate(records):
        identity = record["id"]
        note = str(record.get("note", ""))
        preview = note if len(note) <= 100 else note[:100] + "…"
        meta = (
            caption(STATUSES, record.get("status"), "待处理")
            + " · "
            + caption(CATEGORIES, record.get("category"), "其他")
            + " · "
            + local_feedback_time(record.get("created_at", ""))
        )
        archived = record["status"] == "archived"
        rows.append(
            FeedbackRecordRowModel(
                index=index,
                identity=identity,
                page_title=record.get("page_title") or record.get("page_name") or "页面反馈",
                preview=preview,
                meta_line=meta,
                is_archived=archived,
                archive_action="open" if archived else "archived",
                archive_label="取消归档" if archived else "归档",
                selected=identity in selected,
            )
        )
    return FeedbackManagerModel(
        query=query,
        status_caption=caption(FILTERS, status, "全部状态"),
        total_line=f"共 {total} 条",
        export_format_caption=caption(EXPORT_FORMATS, export_defaults.get("format", "zip"), "ZIP 文件（含截图）"),
        export_archive_default=bool(export_defaults.get("archive", True)),
        latest_batch_id=latest_batch_id,
        rows=tuple(rows),
        has_previous=bool(offset),
        has_next=offset + PAGE_SIZE < total,
        previous_offset=offset - PAGE_SIZE,
        next_offset=offset + PAGE_SIZE,
    )


def build_detail_model(record: Mapping[str, Any], *, export_defaults: Mapping[str, Any]) -> FeedbackDetailModel:
    context = record["context"]
    archived = record["status"] == "archived"
    return FeedbackDetailModel(
        identity=record["id"],
        page_title=page_title(context),
        note=record["note"],
        category_caption=caption(CATEGORIES, record["category"], "其他"),
        status_caption=caption(STATUSES, record["status"], "待处理"),
        is_archived=archived,
        archive_action="open" if archived else "archived",
        archive_label="取消归档" if archived else "归档",
        export_format_caption=caption(EXPORT_FORMATS, export_defaults.get("format", "zip"), "ZIP 文件（含截图）"),
        export_archive_default=bool(export_defaults.get("archive", True)),
        has_screenshot=bool(record.get("screenshot", {}).get("available")),
        preview_json=preview_json_text(context),
    )


def fragment_caption(binding: Mapping[str, Any], index: int) -> str:
    field_key = str(binding["field"]).split(".")[-1]
    return f"{KINDS[binding['resource_kind']]} {index + 1} · {FIELD_LABELS.get(field_key, '内容')}"


def build_fragment_items(
    pool: Sequence[Mapping[str, Any]],
    selected: Set[str],
    *,
    opened: bool,
) -> tuple[FeedbackFragmentItemModel, ...]:
    return tuple(
        FeedbackFragmentItemModel(
            binding_id=binding["id"],
            caption=fragment_caption(binding, index),
            selected=binding["id"] in selected,
            value=binding["value"],
            opened=opened,
        )
        for index, binding in enumerate(pool)
    )


def build_analysis_job_rows(
    jobs: Sequence[Mapping[str, Any]],
    *,
    current_flags: Sequence[bool],
) -> tuple[FeedbackAnalysisJobRowModel, ...]:
    rows: list[FeedbackAnalysisJobRowModel] = []
    for job, is_current in zip(jobs, current_flags):
        if job["status"] == "completed":
            label = "旧版反馈的核查报告" if not is_current else "核查报告已准备"
            result = job["response"]
            issues = tuple((issue["claim"], issue.get("suggestion") or "") for issue in result["issues"])
            report = FeedbackAnalysisReportModel(
                job=dict(job),
                button_label=label + " · 查看",
                summary=result["summary"],
                issues=issues,
                maintenance=result.get("maintenance") or "",
            )
            rows.append(FeedbackAnalysisJobRowModel(is_completed=True, report=report, status_text=""))
        else:
            rows.append(
                FeedbackAnalysisJobRowModel(
                    is_completed=False,
                    report=None,
                    status_text=ANALYSIS_JOB_STATUS_TEXT.get(job["status"], "检查已保存。"),
                )
            )
    return tuple(rows)


def build_batch_records(
    records: Sequence[Mapping[str, Any]],
    pools: Sequence[Sequence[Mapping[str, Any]]],
) -> tuple[FeedbackBatchRecordModel, ...]:
    built: list[FeedbackBatchRecordModel] = []
    for index, (record, pool) in enumerate(zip(records, pools)):
        fragments = tuple(
            FeedbackBatchFragmentModel(binding_id=binding["id"], caption=fragment_caption(binding, n))
            for n, binding in enumerate(pool)
        )
        built.append(
            FeedbackBatchRecordModel(
                index=index,
                record_id=record["id"],
                heading=f"反馈 {index + 1} · {record['note']}",
                fragments=fragments,
            )
        )
    return tuple(built)


def build_batch_job_rows(
    jobs: Sequence[Mapping[str, Any]],
    *,
    member_counts: Sequence[int],
    current_flags: Sequence[bool],
    present_ids: Sequence[str | None],
) -> tuple[FeedbackBatchJobRowModel, ...]:
    return tuple(
        FeedbackBatchJobRowModel(
            heading=f"核查组 {index + 1} · {count} 条反馈 · {BATCH_STATES[job['status']]}",
            stale_warning=not is_current,
            open_feedback_id=present_id,
        )
        for index, (job, count, is_current, present_id) in enumerate(
            zip(jobs, member_counts, current_flags, present_ids)
        )
    )


def analysis_consent_body(member_count: int, *, base_url: str, model_name: str) -> str:
    return (
        f"发送本组 {member_count} 条反馈说明、选定文字片段（可能含原题答案）及对应本地来源；"
        "不发送截图、轨迹、设备信息或学习历史。"
        f"\n服务：{base_url}\n模型：{model_name}。本次最多一次核查请求；结果不会自动修改内容。"
    )


def batch_consent_body(feedback_count: int, pending_count: int, *, base_url: str, model_name: str) -> str:
    return (
        f"发送 {feedback_count} 条反馈说明、选定片段（可能含答案）及对应本地来源；"
        "不发送截图、轨迹、设备信息或学习历史。"
        f"\n服务：{base_url}\n模型：{model_name}\n本次最多 {pending_count} 次诊断请求，逐组发送；"
        "后续复核、修订需另行点击。每组全流程最多3次模型请求。"
    )
