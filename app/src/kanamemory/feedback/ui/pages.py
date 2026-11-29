"""Pure widget builders for feedback editor, list, detail, analysis, and batch views (Design 13 C4, S7.6a)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    CATEGORIES,
    EXPORT_FORMATS,
    FILTERS,
    STATUSES,
    FeedbackAnalysisJobRowModel,
    FeedbackAnalysisReportModel,
    FeedbackBatchJobRowModel,
    FeedbackBatchRecordModel,
    FeedbackDetailModel,
    FeedbackEditorModel,
    FeedbackFragmentItemModel,
    FeedbackManagerModel,
)


@dataclass
class ExportOptionsHandles:
    root: Any
    controls: dict[str, Any]
    status: Any
    actions: Any


@dataclass
class EditorHandles:
    children: tuple[Any, ...]
    note: Any
    category: Any
    message: Any


@dataclass
class ManagerHandles:
    children: tuple[Any, ...]
    manager_controls: dict[str, Any]
    selection_label: Any
    bulk_buttons: list[Any]
    page_switches: list[tuple[str, Any]]
    export_controls: dict[str, Any]
    export_status: Any
    export_actions: Any


@dataclass
class DetailHandles:
    children: tuple[Any, ...]
    note: Any
    category: Any
    status: Any
    message: Any
    export_controls: dict[str, Any]
    export_status: Any
    export_actions: Any


@dataclass
class AnalysisPageHandles:
    children: tuple[Any, ...]
    status: Any
    items: Any
    reports: Any


@dataclass
class BatchPageHandles:
    children: tuple[Any, ...]
    status: Any
    selection: Any
    jobs: Any
    archive: Any


def build_context_panel(preview_json: str, *, has_screenshot: bool) -> Any:
    body = u.col()
    opened = [False]

    def toggle(widget: Any = None, **kwargs: Any) -> None:
        opened[0] = not opened[0]
        body.clear()
        trigger.text = "收起捕获信息" if opened[0] else "查看捕获信息"
        if opened[0]:
            body.add(
                u.label(
                    "已附当前画面（PNG）。" if has_screenshot else "未附截图；已记录页面文字与状态。",
                    size=13,
                    color=u.MUTED,
                ),
                u.label("此处显示页面文字与捕获信息；供维护使用的完整上下文保存在导出包中。", size=13, color=u.MUTED),
                u.toga.MultilineTextInput(
                    value=preview_json,
                    readonly=True,
                    style=u.Pack(height=240, margin_bottom=8, font_size=12),
                ),
            )

    trigger = u.button("查看捕获信息", toggle, compact=True, font_size=12)
    return u.col(trigger, body)


def build_export_options_panel(
    format_caption: str,
    archive_default: bool,
    *,
    on_change: Callable[[dict[str, Any]], Any],
) -> ExportOptionsHandles:
    controls = {
        "format": u.selection(
            items=list(EXPORT_FORMATS),
            value=format_caption,
            style=u.Pack(margin_bottom=4),
        ),
        "archive": u.switch(
            "导出成功后归档",
            value=archive_default,
            style=u.Pack(margin_bottom=6),
        ),
    }

    def changed(widget: Any = None, **kwargs: Any) -> None:
        on_change(controls)

    for control in controls.values():
        control.on_change = changed
    status = u.label("", size=13, color=u.MUTED)
    actions = u.col()
    root = u.col(controls["format"], controls["archive"], status, actions)
    return ExportOptionsHandles(root=root, controls=controls, status=status, actions=actions)


def build_editor_page(
    model: FeedbackEditorModel,
    *,
    on_save: Callable[[Any], Any],
    on_save_analyze: Callable[[Any], Any],
    on_cancel: Callable[[Any], Any],
) -> EditorHandles:
    note = u.toga.MultilineTextInput(
        placeholder="哪里有问题，或者哪里没看懂？",
        style=u.Pack(height=170, margin_bottom=8, font_size=16),
    )
    category = u.selection(items=list(CATEGORIES), value="其他", style=u.Pack(margin_bottom=8))
    message = u.label("", size=13, color=u.MUTED)
    children: list[Any] = [
        u.label(model.page_title, size=18, bold=True),
        u.label("页面信息已附上，写下问题即可。", size=14, color=u.MUTED),
        note,
        category,
        message,
        u.button("保存并返回", on_save, primary=True),
        u.button("保存并让 AI 检查", on_save_analyze, compact=True),
        u.button("取消", on_cancel),
        build_context_panel(model.preview_json, has_screenshot=model.has_screenshot),
    ]
    if model.incomplete_warning:
        children.insert(2, u.label("部分页面信息未能捕获，缺失项已记入记录。", size=13, color=u.MUTED))
    return EditorHandles(children=tuple(children), note=note, category=category, message=message)


def build_manager_page(
    model: FeedbackManagerModel,
    *,
    on_apply_filter: Callable[[Any, Any], Any],
    on_select_page: Callable[[Any], Any],
    on_clear_selection: Callable[[Any], Any],
    on_export_selected: Callable[[Any], Any],
    on_export_filtered: Callable[[Any], Any],
    on_export_all: Callable[[Any], Any],
    on_open_batch: Callable[[Any], Any],
    on_resume_batch: Callable[[str], Any],
    on_bulk_status: Callable[[str], Any],
    on_bulk_delete: Callable[[Any], Any],
    on_export_options_changed: Callable[[dict[str, Any]], Any],
    on_toggle_record: Callable[[str, bool], Any],
    on_view_record: Callable[[str], Any],
    on_record_action: Callable[[str, str], Any],
    on_page_move: Callable[[int], Any],
) -> ManagerHandles:
    search = u.toga.TextInput(value=model.query, placeholder="搜索反馈文字或页面", style=u.Pack(margin_bottom=6))
    status_picker = u.selection(items=list(FILTERS), value=model.status_caption, style=u.Pack(margin_bottom=6))
    manager_controls = {"query": search, "status": status_picker}

    def apply(widget: Any = None, **kwargs: Any) -> None:
        on_apply_filter(status_picker.value, str(search.value or "").strip())

    search.on_confirm = apply
    selection_label = u.label("", size=13, color=u.MUTED)
    bulk = u.col()

    def toggle_bulk(widget: Any = None, **kwargs: Any) -> None:
        if bulk.children:
            bulk.clear()
        else:
            for text, status_code in (("标记已解决", "resolved"), ("归档已选", "archived"), ("重新打开已选", "open")):
                bulk.add(u.button(text, lambda _w, value=status_code: on_bulk_status(value)))
            bulk.add(u.button("删除已选", on_bulk_delete))

    export_selected = u.button("导出已选", on_export_selected, flex=1)
    analyze_selected = u.button("AI 检查已选", on_open_batch)
    bulk_button = u.button("批量操作", toggle_bulk, compact=True)
    bulk_buttons = [export_selected, bulk_button, analyze_selected]
    export_handles = build_export_options_panel(
        model.export_format_caption,
        model.export_archive_default,
        on_change=on_export_options_changed,
    )
    children: list[Any] = [
        u.label("反馈保存在本机。ZIP 保留截图；剪贴板包含完整文字上下文（含题目和答案）。", size=13, color=u.MUTED),
        search,
        status_picker,
        u.button("搜索／筛选", apply, compact=True),
        u.label(model.total_line, size=14),
        u.row(
            u.button("全选本页", on_select_page, flex=1),
            u.button("清空选择", on_clear_selection, flex=1),
        ),
        selection_label,
        export_handles.root,
        u.row(export_selected, u.button("导出筛选结果", on_export_filtered, flex=1)),
        u.button("导出全部记录（不受筛选限制）", on_export_all, compact=True),
        analyze_selected,
        bulk_button,
        bulk,
    ]
    if model.latest_batch_id:
        bid = model.latest_batch_id
        children.append(u.button("继续上次批量检查", lambda _w, batch_id=bid: on_resume_batch(batch_id), compact=True))

    page_switches: list[tuple[str, Any]] = []
    for row in model.rows:
        checkbox = u.switch("选择这条反馈", value=row.selected, style=u.Pack(margin_bottom=2))
        checkbox.on_change = lambda w, key=row.identity: on_toggle_record(key, bool(w.value))
        page_switches.append((row.identity, checkbox))
        children.append(
            u.col(
                checkbox,
                u.label(row.page_title, size=16, bold=True),
                u.label(row.preview, size=15),
                u.label(row.meta_line, size=12, color=u.MUTED),
                u.row(
                    u.button("查看", lambda _w, key=row.identity: on_view_record(key), compact=True, flex=1),
                    u.button(
                        row.archive_label,
                        lambda _w, key=row.identity, action=row.archive_action: on_record_action(key, action),
                        compact=True,
                        flex=1,
                    ),
                    u.button(
                        "删除",
                        lambda _w, key=row.identity: on_record_action(key, "delete"),
                        compact=True,
                        flex=1,
                    ),
                ),
                padding=10,
                margin_bottom=8,
                background_color=u.ENTRY_BACKGROUNDS[row.index % 3],
            )
        )
    if not model.rows:
        children.append(u.label("没有符合条件的反馈。", color=u.MUTED))
    if model.has_previous:
        prev_off = model.previous_offset
        children.append(u.button("上一页", lambda _w, off=prev_off: on_page_move(off)))
    if model.has_next:
        next_off = model.next_offset
        children.append(u.button("下一页", lambda _w, off=next_off: on_page_move(off)))

    return ManagerHandles(
        children=tuple(children),
        manager_controls=manager_controls,
        selection_label=selection_label,
        bulk_buttons=bulk_buttons,
        page_switches=page_switches,
        export_controls=export_handles.controls,
        export_status=export_handles.status,
        export_actions=export_handles.actions,
    )


def build_detail_page(
    model: FeedbackDetailModel,
    *,
    on_record_action: Callable[[str], Any],
    on_save: Callable[[Any], Any],
    on_open_analysis: Callable[[Any], Any],
    on_export_options_changed: Callable[[dict[str, Any]], Any],
    on_export_detail: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> DetailHandles:
    note = u.toga.MultilineTextInput(value=model.note, style=u.Pack(height=170, margin_bottom=8, font_size=16))
    category = u.selection(items=list(CATEGORIES), value=model.category_caption, style=u.Pack(margin_bottom=8))
    status = u.selection(items=list(STATUSES), value=model.status_caption, style=u.Pack(margin_bottom=8))
    message = u.label("", size=13, color=u.MUTED)
    export_handles = build_export_options_panel(
        model.export_format_caption,
        model.export_archive_default,
        on_change=on_export_options_changed,
    )
    children = (
        u.label(model.page_title, size=18, bold=True),
        u.row(
            u.button(
                model.archive_label,
                lambda _w, act=model.archive_action: on_record_action(act),
                compact=True,
                flex=1,
            ),
            u.button("删除", lambda _w: on_record_action("delete"), compact=True, flex=1),
        ),
        note,
        category,
        status,
        message,
        u.button("保存修改", on_save, primary=True),
        u.button("AI 检查", on_open_analysis, compact=True),
        export_handles.root,
        u.button("导出这一条", on_export_detail),
        u.button("返回列表", on_back),
        build_context_panel(model.preview_json, has_screenshot=model.has_screenshot),
    )
    return DetailHandles(
        children=children,
        note=note,
        category=category,
        status=status,
        message=message,
        export_controls=export_handles.controls,
        export_status=export_handles.status,
        export_actions=export_handles.actions,
    )


def add_cancel_prepare_button(actions: Any, *, on_cancel: Callable[[Any], Any]) -> None:
    actions.clear()
    actions.add(u.button("取消准备", on_cancel, compact=True))


def add_fallback_zip_button(actions: Any, *, on_zip: Callable[[Any], Any]) -> None:
    actions.clear()
    actions.add(u.button("改用 ZIP 导出", on_zip, compact=True))


def build_analysis_page(
    note_text: str,
    *,
    on_reveal: Callable[[Any], Any],
    on_run: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> AnalysisPageHandles:
    status = u.label("", size=12, color=u.MUTED)
    items = u.col()
    reports = u.col()
    children = (
        u.label(note_text, size=15),
        u.label("选择要检查的内容；不确定的建议会保留待核。", size=13, color=u.MUTED),
        u.button("查看内容片段（可能含答案）", on_reveal, compact=True),
        items,
        status,
        u.button("检查所选片段", on_run, primary=True),
        reports,
        u.button("返回反馈", on_back, compact=True),
    )
    return AnalysisPageHandles(children=children, status=status, items=items, reports=reports)


def render_analysis_fragments(
    container: Any,
    items: Sequence[FeedbackFragmentItemModel],
    *,
    on_toggle: Callable[[str, bool], Any],
) -> None:
    container.clear()
    if not items:
        container.add(u.label("没有完整且带明确来源的片段；只能整理问题，不能定位内容修改。", size=13, color=u.MUTED))
    for item in items:
        switch = u.switch(item.caption, value=item.selected)
        switch.on_change = lambda widget, key=item.binding_id, **kw: on_toggle(key, bool(widget.value))
        container.add(switch)
        if item.opened:
            container.add(u.label(item.value, size=14))


def populate_opened_report(
    box: Any,
    report: FeedbackAnalysisReportModel,
    *,
    on_mount_panels: Callable[[dict[str, Any], Any, Any], Any],
) -> None:
    box.clear()
    nodes: list[Any] = [
        u.label(report.summary, size=15),
        u.label("核查意见 · 尚未修改内容或复习记录", size=12, color=u.MUTED),
    ]
    for claim, suggestion in report.issues:
        nodes.append(u.label(claim, size=14))
        if suggestion:
            nodes.append(u.label("建议稿：" + suggestion, size=14))
    if report.maintenance:
        nodes.append(u.label(report.maintenance, size=14))
    nodes[0]._feedback_fragment = {"kind": "feedback_analysis_report", "job": deepcopy(report.job)}
    box.add(*nodes)
    on_mount_panels(report.job, box, u)


def render_analysis_reports(
    container: Any,
    rows: Sequence[FeedbackAnalysisJobRowModel],
    *,
    on_open_report: Callable[[FeedbackAnalysisReportModel, Any], Any],
) -> None:
    container.clear()
    for row in rows:
        if row.is_completed and row.report is not None:
            slot = u.col()
            rep = row.report
            container.add(
                u.button(
                    rep.button_label,
                    lambda _w=None, r=rep, box=slot: on_open_report(r, box),
                    compact=True,
                ),
                slot,
            )
        else:
            container.add(u.label(row.status_text, size=12, color=u.MUTED))


def build_batch_page(
    *,
    archive_default: bool,
    on_run: Callable[[Any], Any],
    on_pause: Callable[[Any], Any],
    on_refresh: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> BatchPageHandles:
    status = u.label("", size=12, color=u.MUTED)
    selection = u.col()
    jobs = u.col()
    archive = u.switch("报告完成后归档相应反馈", value=archive_default)
    children = (
        u.label("先选要检查的片段；涉及同一内容的反馈会合并。报告完成后仍需审阅。", size=13),
        selection,
        status,
        archive,
        u.button("继续批量检查", on_run, primary=True),
        u.button("停止后续请求", on_pause, compact=True),
        u.button("刷新进度", on_refresh, compact=True),
        jobs,
        u.button("返回反馈记录", on_back, compact=True),
    )
    return BatchPageHandles(children=children, status=status, selection=selection, jobs=jobs, archive=archive)


def render_batch_selection(
    container: Any,
    records: Sequence[FeedbackBatchRecordModel],
    *,
    on_toggle: Callable[[str, str, bool], Any],
    on_reveal: Callable[[str, Any], Any],
) -> None:
    for rec in records:
        row = u.col(u.label(rec.heading, size=14))
        for frag in rec.fragments:
            switch = u.switch(frag.caption, value=True)
            switch.on_change = lambda widget, rid=rec.record_id, bid=frag.binding_id, **kw: on_toggle(
                rid, bid, bool(widget.value)
            )
            row.add(switch)
        preview = u.col()
        row.add(
            u.button(
                "查看片段（可能含答案）",
                lambda _w=None, rid=rec.record_id, box=preview: on_reveal(rid, box),
                compact=True,
            ),
            preview,
        )
        container.add(row)


def render_batch_preview_values(box: Any, values: Sequence[str]) -> None:
    box.clear()
    for value in values:
        box.add(u.label(value, size=13))


def render_batch_jobs(
    container: Any,
    rows: Sequence[FeedbackBatchJobRowModel],
    *,
    on_open_group: Callable[[str], Any],
) -> None:
    container.clear()
    for row in rows:
        container.add(u.label(row.heading, size=13))
        if row.stale_warning:
            container.add(u.label("原反馈已变化；保留历史任务，需重新选择。", size=12, color=u.MUTED))
        if row.open_feedback_id:
            fid = row.open_feedback_id
            container.add(u.button("打开核查组", lambda _w, target=fid: on_open_group(target), compact=True))


def build_confirm_dialog(title: str, body: str) -> Any:
    return u.toga.ConfirmDialog(title, body)
