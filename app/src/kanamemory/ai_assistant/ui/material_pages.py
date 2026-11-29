"""Pure C4 widget builders for material workflow screens (Design 13 S7.5b).

Holds no reference to app, store, or services: accepts only frozen display
models, prebuilt slot widgets, and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    MaterialRevisionPageModel,
    MaterialSourceCopiesPageModel,
    MaterialTaskPageModel,
    MaterialTasksPageModel,
    MaterialUsagePageModel,
    MaterialVerificationPageModel,
)


@dataclass(frozen=True)
class MaterialUsageWidgets:
    children: tuple[Any, ...]
    source_switch: Any
    controls: dict[str, dict[str, Any]]


@dataclass(frozen=True)
class MaterialSourceCopiesWidgets:
    children: tuple[Any, ...]
    controls: dict[tuple[str, str], Any]


def build_material_usage_page(
    model: MaterialUsagePageModel,
    *,
    on_disable: Callable[[Any], Any],
    on_enable: Callable[[Any], Any],
    on_source_copies: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> MaterialUsageWidgets:
    source = u.switch("整份来源", value=True)
    controls: dict[str, dict[str, Any]] = {group: {} for group in ("items", "examples", "references")}
    intro = u.label("停止使用不会删除原材料或学习记录。其他有效来源仍可使用。", size=14)
    intro._feedback_fragment = {
        "kind": "material_usage",
        "proposal_id": model.proposal_id,
        "generation": model.generation,
    }
    children: list[Any] = [intro, source]

    for row in model.rows:
        control = u.switch(row.label, value=False)

        def select_part(widget, **kwargs):
            if widget.value:
                source.value = False

        control.on_change = select_part
        controls[row.group][row.item_id] = control
        children.append(control)

    def select_source(widget, **kwargs):
        if widget.value:
            for group_controls in controls.values():
                for ctrl in group_controls.values():
                    ctrl.value = False

    source.on_change = select_source
    if model.has_unmanaged_kept_examples:
        children.append(u.label("部分旧例句缺少来源归属记录，其例句库副本会保留。", size=12, color=u.MUTED))
    children.extend(
        [
            u.button("停止使用所选", on_disable),
            u.button("恢复使用所选", on_enable),
            u.button("管理例句库副本", on_source_copies, compact=True),
            u.button("返回材料", on_back),
        ]
    )
    return MaterialUsageWidgets(children=tuple(children), source_switch=source, controls=controls)


def build_material_source_copies_page(
    model: MaterialSourceCopiesPageModel,
    *,
    on_open_proposal: Callable[[str], Any],
    on_decide: Callable[[bool], Any],
    on_prev: Callable[[], Any],
    on_next: Callable[[], Any],
    on_back: Callable[[], Any],
) -> MaterialSourceCopiesWidgets:
    intro = u.label("只决定副本今后如何使用，不判断内容是否正确。随包与词库中的同句不受影响。", size=14)
    intro._feedback_fragment = deepcopy(model.feedback_fragment)
    children: list[Any] = [intro]
    controls: dict[tuple[str, str], Any] = {}
    for row in model.rows:
        control = u.switch(row.switch_label, value=False)
        controls[(row.group, row.item_id)] = control
        card: list[Any] = [control, u.label(row.status_text, size=13, color=u.MUTED)]
        for owner in row.owners:
            card.append(u.button(owner.label, lambda _w, pid=owner.proposal_id: on_open_proposal(pid), compact=True))
        children.append(
            u.col(*card, padding=8, margin_bottom=6, background_color=u.ENTRY_BACKGROUNDS[len(children) % 3])
        )
    if model.rows:
        children.append(u.label("“随来源使用”会在列出的来源全部停用后隐藏该副本；“独立保留”则继续显示。", size=13))
        children.extend(
            [
                u.button("独立保留所选副本", lambda _w: on_decide(True)),
                u.button("所选副本随来源使用", lambda _w: on_decide(False)),
            ]
        )
    else:
        children.append(u.label("没有需要处理的个人副本。", size=14))
    if model.offset:
        children.append(u.button("上一页", lambda _w: on_prev()))
    if model.offset + 12 < model.total_candidates:
        children.append(u.button("下一页", lambda _w: on_next()))
    children.append(u.button("返回使用设置", lambda _w: on_back()))
    return MaterialSourceCopiesWidgets(children=tuple(children), controls=controls)


def build_material_revision_page(
    model: MaterialRevisionPageModel,
    *,
    on_view_child: Callable[[str], Any],
    on_start_revision: Callable[[list[str]], Any],
    on_back: Callable[[], Any],
) -> tuple[Any, ...]:
    intro = u.label("只针对选定分歧修订一次，原材料保留。", size=14)
    intro._feedback_fragment = deepcopy(model.feedback_fragment)
    children: list[Any] = [intro]
    if model.has_record:
        for change in model.changes:
            children.append(
                u.col(
                    u.label(change.heading, bold=True),
                    u.label(change.note, size=14),
                    u.label(change.before_text, size=13, color=u.MUTED),
                    u.label(change.suggested_text, size=15),
                    padding=8,
                    margin_bottom=6,
                    background_color=u.ENTRY_BACKGROUNDS[len(children) % 3],
                )
            )
        if model.child_id:
            child_id = model.child_id
            children.append(u.button("查看修订稿", lambda _w: on_view_child(child_id), primary=True))
        elif model.has_response:
            children.append(u.label("本次没有得到可用修订，原材料仍可保留。", size=14))
        else:
            children.append(u.label("这次修订调用已记录；请在材料任务中查看状态。", size=14))
    else:
        controls: dict[str, Any] = {}
        for conflict in model.conflicts:
            control = u.toga.Switch(conflict.value_text, value=conflict.checked, style=u.Pack(margin_bottom=4))
            controls[conflict.claim_id] = control
            children.append(u.col(control, u.label(conflict.note, size=13), padding=6))
        if model.truncated_conflicts:
            children.append(u.label("还有其他待核字段；本次仅处理所选分歧。", size=13))
        if controls:
            children.append(
                u.button(
                    "生成一次修订稿",
                    lambda _w: on_start_revision([cid for cid, ctrl in controls.items() if ctrl.value]),
                    primary=True,
                )
            )
        else:
            children.append(u.label("没有可修订的具体分歧。", size=14))
    children.append(u.button("返回原材料", lambda _w: on_back()))
    return tuple(children)


def build_material_tasks_page(
    model: MaterialTasksPageModel,
    *,
    on_new_analyze: Callable[[], Any],
    on_open_task: Callable[[str], Any],
    on_prev: Callable[[], Any],
    on_next: Callable[[], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.button("解析日文", lambda _w: on_new_analyze())]
    for item in model.items:
        children.append(
            u.button(item.label, lambda _w, job_id=item.job_id: on_open_task(job_id), multiline=True)
        )
    if model.offset:
        children.append(u.button("上一页", lambda _w: on_prev()))
    if model.offset + 12 < model.total_jobs:
        children.append(u.button("下一页", lambda _w: on_next()))
    if not model.total_jobs:
        children.append(u.label("暂无材料任务。"))
    return tuple(children)


def build_material_task_page(
    model: MaterialTaskPageModel,
    *,
    study_action_widgets: Sequence[Any],
    on_open_proposal: Callable[[str], Any],
    on_open_usage: Callable[[str], Any],
    on_open_references: Callable[[], Any],
    on_check_locally: Callable[[], Any],
    on_open_verification: Callable[[], Any],
    on_start_review: Callable[[], Any],
    on_open_revision: Callable[[str], Any],
    on_refresh: Callable[[], Any],
    on_cancel: Callable[[], Any],
    on_back_to_list: Callable[[Any], Any],
) -> tuple[Any, ...]:
    heading = u.label(model.status_heading, size=18, bold=True)
    heading._feedback_fragment = deepcopy(model.feedback_fragment)
    children: list[Any] = [heading]
    if model.budget_line:
        children.append(u.label(model.budget_line, size=13, color=u.MUTED))
    if model.proposal_id:
        pid = model.proposal_id
        if model.proposal_summary:
            children.extend(
                [
                    u.label(model.proposal_summary),
                    u.label("保留材料不会自动加入学习或调整复习。", size=13, color=u.MUTED),
                    u.button("查看材料", lambda _w: on_open_proposal(pid), primary=True),
                    u.button("使用设置", lambda _w: on_open_usage(pid), compact=True),
                    u.button("参考核据", lambda _w: on_open_references(), compact=True),
                ]
            )
        if not model.has_report:
            children.append(u.button("核对本地资料", lambda _w: on_check_locally()))
        else:
            children.extend(study_action_widgets)
            children.extend(
                [
                    u.label(model.report_summary or "", size=14),
                    u.button("核验详情", lambda _w: on_open_verification(), compact=True),
                ]
            )
            if model.can_start_review:
                children.extend(
                    [
                        u.button("AI 复核待核内容", lambda _w: on_start_review()),
                        u.label("仅发送本批原文及相关资料；复核意见不会直接改变学习进度。", size=12, color=u.MUTED),
                    ]
                )
            if model.has_revision:
                children.append(u.button("查看修订记录", lambda _w: on_open_revision(model.identity)))
            elif model.can_start_revision:
                children.append(u.button("修订分歧字段", lambda _w: on_open_revision(model.identity)))
            if model.revision_of:
                parent_id = model.revision_of
                children.append(u.button("对照原材料", lambda _w: on_open_revision(parent_id)))
    elif model.is_transport_unknown:
        children.append(u.label("结果尚未收到，未自动重发。原文和已使用的调用记录已保留。", size=14))
    if model.is_running:
        children.append(u.button("刷新", lambda _w: on_refresh()))
        children.append(u.button("取消本次调用", lambda _w: on_cancel(), compact=True))
    children.append(u.button("返回材料任务", on_back_to_list))
    return tuple(children)


def build_material_verification_page(
    model: MaterialVerificationPageModel,
    *,
    on_prev: Callable[[], Any],
    on_next: Callable[[], Any],
    on_back: Callable[[], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.label("模型意见作为核查线索，不等于已证实正确。", size=13, color=u.MUTED)]
    for row in model.rows:
        parts = [u.label(row.heading, bold=True, size=15)]
        if row.model_note:
            parts.append(u.label(row.model_note, size=13))
        children.append(
            u.col(*parts, padding=8, margin_bottom=6, background_color=u.ENTRY_BACKGROUNDS[len(children) % 3])
        )
    if model.offset:
        children.append(u.button("上一页", lambda _w: on_prev()))
    if model.offset + 12 < model.total_claims:
        children.append(u.button("下一页", lambda _w: on_next()))
    children.append(u.button("返回材料任务", lambda _w: on_back()))
    return tuple(children)
