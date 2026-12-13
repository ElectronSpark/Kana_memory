"""Pure C4 widget builders for study path browse, detail, reference & notes screens (Design 13 S7.6c).

Holds no reference to app, store, or services: accepts only frozen display
models, prebuilt slot widgets, and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from typing import Any

from kanamemory.lesson_diagram_ui import diagram_widget
from kanamemory.typography import configure_study_ranges
import kanamemory.ui_components as u

from ..display import NOTES_LINKS, RECOMPUTED_NOTICE, RECOMPUTE_QUEUE_TEXT, ROUTE_DELETE_HINT
from ..model import (
    NextControlsModel,
    QueueRecomputeModel,
    ReferencePageModel,
    RouteListModel,
    SectionPageModel,
    SectionRowModel,
    StageRowModel,
    UnitRowModel,
)


def _with_fragment(widget: Any, fragment: dict[str, Any]) -> Any:
    widget._feedback_fragment = deepcopy(fragment)
    return widget


def build_queue_recompute_controls(
    model: QueueRecomputeModel,
    *,
    on_recompute: Callable[[Any], Any],
) -> list[Any]:
    controls: list[Any] = []
    if model.show_recompute_button:
        controls.append(u.button(RECOMPUTE_QUEUE_TEXT, on_recompute, multiline=True))
    if model.show_recomputed_notice:
        controls.append(u.label(RECOMPUTED_NOTICE, size=12, color=u.MUTED))
    return controls


def build_next_controls(
    model: NextControlsModel,
    *,
    on_continue: Callable[[Any], Any],
    on_add_section: Callable[[str], Any],
    on_add_other_section: Callable[[str, str], Any],
    on_open_add: Callable[[Any], Any] | None = None,
) -> list[Any]:
    children: list[Any] = []
    if model.can_continue:
        children.append(u.button("继续已加入的学习", on_continue, primary=True, multiline=True))
    if model.next_section_id is not None:
        children.append(u.label("接下来：" + (model.next_section_title or ""), size=17, bold=True, color=u.GREEN))
        if model.next_section_location:
            children.append(u.label(model.next_section_location, size=12, color=u.MUTED))
        section_id = model.next_section_id
        button = u.button(
            "学习下一小节",
            lambda _w: on_add_section(section_id),
            primary=not model.can_continue,
            multiline=True,
        )
        children.append(_with_fragment(button, model.next_section_snapshot or {}))
    else:
        children.append(u.label(model.all_added_message or "", size=15, color=u.MUTED))
        if not model.can_continue:
            children.append(u.button("继续已加入的学习", on_continue, primary=True, multiline=True))
        if model.others:
            children.append(u.label("其他路线的下一小节", size=15, bold=True))
        for other in model.others:
            children.append(
                u.button(
                    other.label,
                    lambda _w, sid=other.section_id, rid=other.route_id: on_add_other_section(sid, rid),
                    multiline=True,
                )
            )
    if on_open_add is not None:
        children.append(u.button("学习路线", on_open_add, compact=True))
    return children


def populate_delete_route_confirm(
    box: Any,
    *,
    on_confirm: Callable[[Any], Any],
) -> None:
    box.clear()
    box.add(
        u.label(ROUTE_DELETE_HINT, size=13, color=u.MUTED),
        u.row(
            u.button("确认删除路线", on_confirm, flex=1, compact=True, margin_right=8),
            u.button("取消", lambda _w: box.clear(), flex=1, compact=True),
        ),
    )


def build_route_list(
    model: RouteListModel,
    *,
    on_view: Callable[[str], Any],
    on_activate: Callable[[str], Any],
    on_toggle_enabled: Callable[[str, bool], Any],
    on_ask_delete: Callable[[str, Any], Any],
) -> list[Any]:
    if not model.rows:
        return []
    children: list[Any] = [
        u.label("同一进度，不同路线", size=17, bold=True, color=u.GREEN),
        u.label("各路线共用同一份学习记录；切换路线只改变浏览与下一小节的顺序。", size=12, color=u.MUTED),
    ]
    for row in model.rows:
        rid = row.route_id
        block: list[Any] = [u.label(row.body_text, size=14)]
        if row.available:
            actions: list[Any] = []
            if row.can_view:
                actions.append(
                    u.button("查看", lambda _w, r=rid: on_view(r), flex=1, compact=True, margin_right=8)
                )
            if row.can_activate:
                actions.append(
                    u.button("设为当前", lambda _w, r=rid: on_activate(r), flex=1, compact=True)
                )
            if actions:
                block.append(u.row(*actions))
            if row.show_enable_switch:
                toggle = u.switch("启用此路线", value=row.enabled)
                toggle.on_change = lambda widget, r=rid: on_toggle_enabled(r, bool(widget.value))
                block.append(toggle)
        if row.is_local:
            confirm = u.col()
            block.extend(
                [
                    u.button("删除路线", lambda _w, r=rid, c=confirm: on_ask_delete(r, c), compact=True),
                    confirm,
                ]
            )
        entry = u.col(*block, padding=8, margin_bottom=6, background_color=u.WHITE)
        children.append(_with_fragment(entry, row.feedback_fragment))
    return children


def build_route_header(
    *,
    notice: str | None,
    route_list_widgets: Sequence[Any],
    next_widgets: Sequence[Any] = (),
    focus_widgets: Sequence[Any],
    queue_widgets: Sequence[Any],
    can_continue: bool = False,
    on_continue: Callable[[Any], Any] | None = None,
) -> tuple[Any, ...]:
    children: list[Any] = [u.label(notice, size=15, bold=True, color=u.GREEN)] if notice else []
    children.extend(route_list_widgets)
    if next_widgets:
        children.extend(next_widgets)
    elif can_continue and on_continue is not None:
        children.append(u.button("继续已加入的学习", on_continue, primary=True, multiline=True))
    children.extend(focus_widgets)
    children.extend(queue_widgets)
    return tuple(children)


def build_route_footer(
    *,
    on_open_library: Callable[[Any], Any],
    on_open_notes: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.button("自由查阅学习库", on_open_library, compact=True),
        u.button("课程说明", on_open_notes, compact=True),
    )


def build_route_page(
    *,
    notice: str | None,
    route_list_widgets: Sequence[Any],
    next_widgets: Sequence[Any],
    focus_widgets: Sequence[Any],
    queue_widgets: Sequence[Any],
    stage_rows: Sequence[StageRowModel],
    on_open_stage: Callable[[str], Any],
    on_open_library: Callable[[Any], Any],
    on_open_notes: Callable[[Any], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.label(notice, size=15, bold=True, color=u.GREEN)] if notice else []
    children.extend(route_list_widgets)
    children.extend(next_widgets)
    children.extend(focus_widgets)
    children.extend(queue_widgets)
    for stage in stage_rows:
        entry = u.button(stage.label, lambda _w, sid=stage.stage_id: on_open_stage(sid), multiline=True)
        children.append(_with_fragment(entry, stage.feedback_fragment))
    children.append(u.button("自由查阅学习库", on_open_library, compact=True))
    children.append(u.button("课程说明", on_open_notes, compact=True))
    return tuple(children)


def build_stage_page(
    progress_line: str,
    *,
    line_progress_lines: Sequence[str] = (),
    focus_widgets: Sequence[Any],
    unit_rows: Sequence[UnitRowModel],
    on_open_unit: Callable[[str], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.label(progress_line, size=14, color=u.MUTED)]
    children.extend(u.label(line, size=13, color=u.INK) for line in line_progress_lines)
    children.extend(focus_widgets)
    for unit in unit_rows:
        entry = u.button(unit.label, lambda _w, uid=unit.unit_id: on_open_unit(uid), multiline=True)
        children.append(_with_fragment(entry, unit.feedback_fragment))
    return tuple(children)


def build_unit_page(
    progress_line: str,
    *,
    line_progress_lines: Sequence[str] = (),
    focus_widgets: Sequence[Any],
    has_remaining: bool,
    section_rows: Sequence[SectionRowModel],
    on_open_unit_add: Callable[[Any], Any],
    on_open_section: Callable[[str], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.label(progress_line, size=14, color=u.MUTED)]
    children.extend(u.label(line, size=13, color=u.INK) for line in line_progress_lines)
    children.extend(focus_widgets)
    if has_remaining:
        children.append(u.button("选择本单元内容", on_open_unit_add, primary=True, multiline=True))
    for section in section_rows:
        entry = u.button(section.label, lambda _w, sid=section.section_id: on_open_section(sid), multiline=True)
        children.append(_with_fragment(entry, section.feedback_fragment))
    return tuple(children)


def build_section_page(
    model: SectionPageModel,
    *,
    focus_widgets: Sequence[Any],
    on_continue: Callable[[Any], Any],
    on_add_following: Callable[[str], Any],
    on_open_section_add: Callable[[Any], Any],
    on_open_kana_detail: Callable[[str], Any],
    on_mark_read: Callable[[Any], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.label(model.progress_line, size=14, color=u.MUTED)]
    if model.is_optional:
        children.append(u.label("拓展小节，可按需加入。", size=13, color=u.MUTED))
    for line in model.external_prerequisite_lines:
        children.append(u.label(line, size=13, color=u.MUTED))
    children.extend(focus_widgets)
    if model.reference_only:
        children.append(u.label("只作阅读参考，不加入记忆卡。", size=13, color=u.MUTED))
        if model.is_completed:
            children.append(u.button("继续学习", on_continue, primary=True))
            if model.following_section_id:
                fid = model.following_section_id
                children.append(u.button("学习下一小节", lambda _w: on_add_following(fid)))
    elif model.has_new_entries:
        children.append(u.button("选择本节内容", on_open_section_add, primary=True))
    else:
        children.append(u.button("继续学习", on_continue, primary=True))

    for entry in model.entries:
        if entry.kind == "reference":
            cid = entry.content_id or ""
            item = u.button(
                entry.title + " · " + entry.status,
                lambda _w, content_id=cid: on_open_kana_detail(content_id),
                multiline=True,
            )
            configure_study_ranges(item, [(0, len(entry.title))])
            children.append(_with_fragment(item, entry.feedback_fragment))
        else:
            item = u.col(
                u.label(entry.title, size=17, text_role=entry.text_role),
                u.label(entry.status, size=12, color=u.MUTED),
                padding=10,
                margin_bottom=6,
                background_color=u.ENTRY_BACKGROUNDS[entry.index % len(u.ENTRY_BACKGROUNDS)],
            )
            children.append(_with_fragment(item, entry.feedback_fragment))

    if model.mark_read_label:
        children.append(
            u.button(model.mark_read_label, on_mark_read, primary=model.reference_only, multiline=True)
        )
    return tuple(children)


def build_reference_page(
    model: ReferencePageModel,
    *,
    on_play_audio: Callable[[str], Any],
    on_finish: Callable[[Any], Any],
) -> tuple[Any, ...]:
    hero = u.col(
        u.label(model.script_label, size=12, color=u.MUTED),
        u.label(model.symbol, size=42, bold=True, text_role="study"),
        padding=12,
        margin_bottom=8,
        background_color=u.WHITE,
    )
    children: list[Any] = [_with_fragment(hero, model.feedback_fragment)]
    if model.playable_audio_text is not None:
        audio_text = model.playable_audio_text
        children.append(
            u.row(
                u.label(model.playable_audio_label or "读音示范", size=16, flex=1),
                u.speaker_button(lambda _w: on_play_audio(audio_text), "播放读音示范"),
            )
        )
    elif model.romaji:
        children.append(u.label(model.romaji, size=18, color=u.GREEN))
    if model.diagram:
        children.append(diagram_widget(u, model.diagram))
    for note in model.notes:
        children.append(u.label(note, size=16))
    children.append(u.button("已了解，继续", on_finish, primary=True))
    return tuple(children)


def build_notes_page(
    *,
    on_open_url: Callable[[str, str, str], Any],
) -> tuple[Any, ...]:
    return (
        u.label("先会用，再逐步扩展", size=20, bold=True, color=u.GREEN),
        u.label("阶段组织整体进度，单元围绕相关表达，小节分配一次可以加入的内容。可以一天加入多节，也可以随时暂停。"),
        u.label("词汇与语法一起推进", size=17, bold=True),
        u.label(
            "相关词汇小节穿插在语法附近；共享例句把词义和用法联系起来。同一词义再次出现时沿用原学习记录。词典里可查的词不等于都已有正式教案。"
        ),
        u.label("词数不是语法的通关条件", size=17, bold=True),
        u.label(
            "初级内容建设参考约1500—2000词的教材规模，逐步补充完整教案；这不是已收录数量或考试官方要求。更高阶段按阅读、交流任务继续补词。"
        ),
        u.label("加入不等于掌握", size=17, bold=True),
        u.label("新内容先看介绍、跟着做，再独立练习。初学完成后，仍按各项原有的复习时间巩固。"),
        u.label("保留已有学习", size=17, bold=True),
        u.label(
            "加入小节只追加尚未加入的内容。已学记录、未完成题目、草稿和到期时间继续保留；必要的前置内容会先安排。"
        ),
        u.label("考试级别是组织参考", size=17, bold=True),
        u.label("路线结合常见课程顺序、使用场景与考试能力描述。考试名称不表示官方完整词表或语法表。"),
        u.label("编排参考", size=17, bold=True),
        *[
            u.button(
                link.title,
                lambda _w, url=link.url, title=link.title, summary=link.summary: on_open_url(url, title, summary),
                compact=True,
                multiline=True,
            )
            for link in NOTES_LINKS
        ],
    )
