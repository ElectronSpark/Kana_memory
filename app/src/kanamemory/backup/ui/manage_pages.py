"""Pure page builders for Learning Records Management (scoped ZIP export & progress-preserving cleanup)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import CleanupConfirmModel, RecordManagerPageModel


@dataclass
class RecordManagerHandles:
    children: tuple[Any, ...]
    export_preset_picker: Any
    export_custom_box: Any
    export_custom_widgets: tuple[Any, ...]
    export_start_input: Any
    export_end_input: Any
    export_progress_box: Any
    export_include_progress: Any
    export_hint_label: Any
    cleanup_preset_picker: Any
    cleanup_custom_box: Any
    cleanup_custom_widgets: tuple[Any, ...]
    cleanup_cutoff_input: Any
    cleanup_archived_switch: Any
    cleanup_evidence_switch: Any
    cleanup_course_switch: Any
    cleanup_kana_switch: Any
    diagnostics_switch: Any
    unscored_switch: Any
    tutor_logs_switch: Any
    cleanup_preview_label: Any
    cleanup_button: Any


def build_record_manager_page(
    model: RecordManagerPageModel,
    *,
    heading_builder: Callable[[str], Any],
    note_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    on_export_change: Callable[..., Any],
    on_export_scoped: Callable[..., Any],
    on_cleanup_change: Callable[..., Any],
    on_cleanup_run: Callable[..., Any],
    on_export_full: Callable[..., Any],
    on_import_backup: Callable[..., Any],
    on_export_previous: Callable[..., Any],
    on_convert_legacy: Callable[..., Any],
) -> RecordManagerHandles:
    ov = model.overview
    overview_card = entry_card_builder(
        u.label(ov.db_size_text, size=17, bold=True, color=u.GREEN),
        u.label(ov.progress_summary, size=13),
        u.label(ov.course_summary, size=13),
        u.label(ov.history_summary, size=12, color=u.MUTED),
        u.label(ov.date_span_text, size=12, color=u.MUTED),
        u.label(ov.cleanable_hint, size=12, color=u.MUTED),
        index=0,
    )

    export_preset_picker = u.selection(
        items=list(model.export_preset_labels),
        value=model.export_default_label,
        on_change=on_export_change,
    )
    export_start_input = u.toga.TextInput(
        value=ov.default_start_date,
        placeholder="开始日期，如 2026-12-01",
        on_change=on_export_change,
        style=u.Pack(margin_bottom=6),
    )
    export_end_input = u.toga.TextInput(
        value=ov.default_end_date,
        placeholder="结束日期，如 2026-12-06",
        on_change=on_export_change,
        style=u.Pack(margin_bottom=6),
    )
    export_custom_widgets = (
        u.label("开始日期（YYYY-MM-DD）", size=12, color=u.MUTED),
        export_start_input,
        u.label("结束日期（YYYY-MM-DD）", size=12, color=u.MUTED),
        export_end_input,
    )
    export_custom_box = u.col()
    export_include_progress = u.switch(
        "附带当前学习进度快照",
        value=True,
        on_change=on_export_change,
    )
    export_progress_box = u.col(export_include_progress)
    export_hint_label = u.label(model.initial_export_hint, size=12, color=u.MUTED)

    cleanup_preset_picker = u.selection(
        items=list(model.cleanup_preset_labels),
        value=model.cleanup_default_label,
        on_change=on_cleanup_change,
    )
    cleanup_cutoff_input = u.toga.TextInput(
        value=ov.default_cutoff_date,
        placeholder="截止日期，如 2026-11-30",
        on_change=on_cleanup_change,
        style=u.Pack(margin_bottom=6),
    )
    cleanup_custom_widgets = (
        u.label("清理此日期之前的历史（不含当日，YYYY-MM-DD）", size=12, color=u.MUTED),
        cleanup_cutoff_input,
    )
    cleanup_custom_box = u.col()
    cleanup_archived_switch = u.switch(
        "归档与已完成的专项练习记录",
        value=True,
        on_change=on_cleanup_change,
    )
    cleanup_evidence_switch = u.switch(
        "历史学习证据明细与冗余题干快照",
        value=True,
        on_change=on_cleanup_change,
    )
    cleanup_course_switch = u.switch(
        "已合并的旧课程作答历史（保留总次数与锚点）",
        value=True,
        on_change=on_cleanup_change,
    )
    cleanup_kana_switch = u.switch(
        "旧练习队列（未到达的题目与空旧会话）",
        value=True,
        on_change=on_cleanup_change,
    )
    diagnostics_switch = u.switch("已完成旧诊断", value=True, on_change=on_cleanup_change)
    unscored_switch = u.switch("未计分练习尝试（听写及其他）", value=True, on_change=on_cleanup_change)
    tutor_logs_switch = u.switch("助教应用日志", value=True, on_change=on_cleanup_change)
    cleanup_preview_label = u.label(model.initial_cleanup_preview, size=13)
    cleanup_button = u.button("清理所选历史记录", on_cleanup_run, color="#A62A37")
    cleanup_button.enabled = model.initial_can_clean

    children = (
        heading_builder("当前学习记录概况"),
        overview_card,
        note_builder(
            "学习进度（记忆曲线、复习间隔、解锁状态、待练题目与个人设置）会始终完整保留。"
            "导出与备份统一采用包含多个 JSON 文件的 ZIP 格式，同时兼容导入旧版单 JSON 备份。"
        ),
        heading_builder("按范围导出学习记录（ZIP）"),
        u.label("导出范围", bold=True),
        export_preset_picker,
        export_custom_box,
        export_progress_box,
        export_hint_label,
        u.button("导出所选范围（ZIP）", on_export_scoped, primary=True),
        heading_builder("清理历史记录（保留全部学习进度）"),
        note_builder(
            "只精简长期累积的历史细节以减小空间与备份体积；清理前会自动在本机保存恢复前 ZIP 备份。"
        ),
        u.label("保留与清理范围", bold=True),
        cleanup_preset_picker,
        cleanup_custom_box,
        u.label("要清理的历史类别", bold=True),
        cleanup_archived_switch,
        cleanup_evidence_switch,
        cleanup_course_switch,
        cleanup_kana_switch,
        diagnostics_switch,
        unscored_switch,
        tutor_logs_switch,
        cleanup_preview_label,
        cleanup_button,
        heading_builder("完整备份与恢复"),
        u.button("导出完整学习备份（ZIP）", on_export_full),
        u.button("从文件恢复（支持 ZIP / 旧 JSON）", on_import_backup),
        u.button("导出上一次操作前备份", on_export_previous),
        u.button("转换旧版学习记录", on_convert_legacy),
    )
    return RecordManagerHandles(
        children=children,
        export_preset_picker=export_preset_picker,
        export_custom_box=export_custom_box,
        export_custom_widgets=export_custom_widgets,
        export_start_input=export_start_input,
        export_end_input=export_end_input,
        export_progress_box=export_progress_box,
        export_include_progress=export_include_progress,
        export_hint_label=export_hint_label,
        cleanup_preset_picker=cleanup_preset_picker,
        cleanup_custom_box=cleanup_custom_box,
        cleanup_custom_widgets=cleanup_custom_widgets,
        cleanup_cutoff_input=cleanup_cutoff_input,
        cleanup_archived_switch=cleanup_archived_switch,
        cleanup_evidence_switch=cleanup_evidence_switch,
        cleanup_course_switch=cleanup_course_switch,
        cleanup_kana_switch=cleanup_kana_switch,
        diagnostics_switch=diagnostics_switch,
        unscored_switch=unscored_switch,
        tutor_logs_switch=tutor_logs_switch,
        cleanup_preview_label=cleanup_preview_label,
        cleanup_button=cleanup_button,
    )


def sync_export_controls(
    handles: RecordManagerHandles,
    *,
    show_custom: bool,
    show_progress_toggle: bool,
    hint_text: str,
) -> None:
    u.sync_children(handles.export_custom_box, handles.export_custom_widgets if show_custom else ())
    u.sync_children(
        handles.export_progress_box,
        (handles.export_include_progress,) if show_progress_toggle else (),
    )
    handles.export_hint_label.text = hint_text


def sync_cleanup_controls(
    handles: RecordManagerHandles,
    *,
    show_custom: bool,
    preview_text: str,
    can_clean: bool,
) -> None:
    u.sync_children(handles.cleanup_custom_box, handles.cleanup_custom_widgets if show_custom else ())
    handles.cleanup_preview_label.text = preview_text
    handles.cleanup_button.enabled = bool(can_clean)


def build_cleanup_confirm_dialog(model: CleanupConfirmModel) -> Any:
    return u.toga.ConfirmDialog(model.title, model.body)
