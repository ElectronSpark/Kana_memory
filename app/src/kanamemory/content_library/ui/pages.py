"""Pure widget builders for Settings -> 内容库 & precheck views (Design 13 C4, S7.6b)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    SORT_MODE_OPTIONS,
    LibrariesPageModel,
    LibraryVersionsPageModel,
    PrecheckPageModel,
    RestartNoticeModel,
    StyledLine,
)


def _styled_label(line: StyledLine) -> Any:
    if line.muted:
        return u.label(line.text, size=line.size, color=u.MUTED)
    return u.label(line.text, size=line.size)


@dataclass
class LibrariesPageHandles:
    children: tuple[Any, ...]
    restart_slot: Any | None
    status_label: Any | None
    status_name_label: Any | None
    switches: dict[str, Any]


def render_restart_notice(
    slot: Any,
    model: RestartNoticeModel,
    *,
    note_builder: Callable[[str], Any],
    on_restart: Callable[[Any], Any],
) -> None:
    slot.clear()
    if model.can_restart:
        slot.add(note_builder(model.text), u.button(model.button_label, on_restart, primary=True))
    else:
        slot.add(note_builder(model.text))


def build_libraries_page(
    model: LibrariesPageModel,
    *,
    note_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    focus_widgets_by_row: Sequence[Sequence[Any]],
    on_back: Callable[[Any], Any],
    on_restart: Callable[[Any], Any],
    on_add: Callable[[Any], Any],
    on_toggle: Callable[[str, Any], Any],
    on_remove: Callable[[str], Any],
    on_manage_versions: Callable[[str], Any] | None = None,
    on_select_bundled: Callable[[Any], Any] | None = None,
) -> LibrariesPageHandles:
    children: list[Any] = []
    status_label = None
    status_name_label = None
    if model.status_block is not None:
        status_label = u.label(model.status_block.phase, size=15, bold=True)
        status_name_label = u.label(model.status_block.file_name, size=13)
        children.append(
            entry_card_builder(
                u.activity_indicator(margin_bottom=6),
                status_label,
                status_name_label,
                u.label(model.status_block.wait_note, size=12, color=u.MUTED),
            )
        )
    if model.error_text is not None:
        children.append(u.label(model.error_text, size=14))
        children.append(u.button("返回", on_back))
        return LibrariesPageHandles(
            children=tuple(children),
            restart_slot=None,
            status_label=status_label,
            status_name_label=status_name_label,
            switches={},
        )
    restart_slot = None
    if model.restart_notice is not None:
        restart_slot = u.col()
        render_restart_notice(restart_slot, model.restart_notice, note_builder=note_builder, on_restart=on_restart)
        children.append(restart_slot)
    if model.mismatch_note:
        children.append(note_builder(model.mismatch_note))
    if model.replaced_note:
        children.append(note_builder(model.replaced_note))
    add_buttons = [] if model.working else [u.button("添加内容库", on_add, primary=True)]
    if not model.has_imported:
        only_core = len(model.rows) == 1 and model.rows[0].core_note is not None
        children.append(
            entry_card_builder(
                u.label("尚未添加扩展库" if only_core else "还没有内容库", size=18, bold=True),
                u.label(model.empty_intro_text, size=13, color=u.MUTED),
                *add_buttons,
            )
        )
    else:
        children.extend(add_buttons)

    switches: dict[str, Any] = {}
    for row in model.rows:
        lines: list[Any] = [
            u.label(row.title, size=17, bold=True),
            u.label(row.meta_line, size=12, color=u.MUTED),
            *(_styled_label(item) for item in row.origin_lines),
            u.label(row.family_line, size=13),
        ]
        if row.route_count_line:
            lines.append(u.label(row.route_count_line, size=13))
        if row.ignored_count_line:
            lines.append(u.label(row.ignored_count_line, size=12, color=u.MUTED))
        for reason_line in row.ignored_reasons:
            lines.append(u.label(reason_line, size=12, color=u.MUTED))
        lines.append(u.label(row.stats_line, size=13))
        if row.version_count_line:
            lines.append(u.label(row.version_count_line, size=12, color=u.MUTED))
        if row.core_note:
            lines.append(u.label(row.core_note, size=12, color=u.MUTED))
        elif row.show_switch:
            switch = u.switch(
                "启用",
                value=row.enabled,
                on_change=lambda w, library_id=row.library_id: on_toggle(library_id, w),
            )
            switches[row.library_id] = switch
            lines.append(switch)
        if not model.working and row.index < len(focus_widgets_by_row):
            lines.extend(focus_widgets_by_row[row.index])
        action_row: list[Any] = []
        if row.show_versions_button and on_manage_versions is not None:
            action_row.append(
                u.button(
                    "版本管理",
                    lambda _w, library_id=row.library_id: on_manage_versions(library_id),
                    compact=True,
                    flex=1,
                )
            )
        if row.show_quick_bundled_button and on_select_bundled is not None:
            quick_btn = u.button(
                row.quick_bundled_label,
                lambda w: on_select_bundled(w),
                primary=row.quick_bundled_enabled,
                compact=True,
                multiline=True,
                flex=1,
            )
            quick_btn.enabled = row.quick_bundled_enabled
            action_row.append(quick_btn)
        if action_row:
            lines.append(u.row(*action_row))
        if row.show_remove:
            lines.append(
                u.button(
                    "移除",
                    lambda _w, library_id=row.library_id: on_remove(library_id),
                    compact=True,
                )
            )
        children.append(entry_card_builder(*lines, index=row.index))

    children.append(note_builder(model.footer_note))
    return LibrariesPageHandles(
        children=tuple(children),
        restart_slot=restart_slot,
        status_label=status_label,
        status_name_label=status_name_label,
        switches=switches,
    )


def build_precheck_page(
    model: PrecheckPageModel,
    *,
    heading_builder: Callable[[str], Any],
    note_builder: Callable[[str], Any],
    on_cancel: Callable[[Any], Any],
    on_install: Callable[[bool], Any],
    on_install_overrides: Callable[[Any], Any],
    on_trust_key: Callable[[Any], Any],
) -> tuple[Any, ...]:
    identity = [
        u.label(model.identity.title, size=20, bold=True),
        u.label(model.identity.subtitle, size=12, color=u.MUTED),
        u.label(model.identity.file_name_line, size=13),
    ]
    if model.refusal is not None:
        refusal_widgets = [
            heading_builder(model.refusal.heading),
            *(u.label(text, size=13) for text in model.refusal.sentences),
            *(_styled_label(item) for item in model.refusal.details),
            u.button("返回", lambda w, **kw: on_cancel(w)),
        ]
        return tuple([*identity, *refusal_widgets])

    children: list[Any] = [
        *identity,
        u.label(model.summary_family_line, size=13),
        u.label(model.signature_status_line, size=13),
    ]
    if model.blocking_line:
        children.append(u.label(model.blocking_line, size=13))
    if model.duplicate_warning:
        children.append(note_builder("重复版本提醒：" + model.duplicate_warning + "。"))
    accept_missing = model.install_accept_missing
    children.append(
        u.button(
            model.install_label,
            lambda _w, **kw: on_install(accept_missing),
            primary=model.install_primary,
            multiline=model.install_multiline,
        )
    )
    if model.override_button_label:
        children.append(
            u.button(
                model.override_button_label,
                lambda w, **kw: on_install_overrides(w),
                multiline=True,
            )
        )
    children.append(u.button("取消", lambda w, **kw: on_cancel(w)))
    for text in model.notes:
        children.append(note_builder(text))
    children.append(heading_builder("预检结果"))
    for count_line in model.precheck_counts:
        children.append(u.label(count_line, size=14))
    for route_line in model.route_lines:
        children.append(_styled_label(route_line))
    for missing_line in model.missing_required_lines:
        children.append(u.label(missing_line, size=12, color=u.MUTED))
    for warning_line in model.warning_lines:
        children.append(u.label(warning_line, size=12, color=u.MUTED))
    if model.origin_block is not None:
        children.append(heading_builder(model.origin_block.heading))
        for item in model.origin_block.lines:
            children.append(_styled_label(item))
        if model.origin_block.show_trust_button:
            children.append(
                u.button(
                    model.origin_block.trust_button_label,
                    lambda w, **kw: on_trust_key(w),
                    multiline=True,
                )
            )
    for section in model.difference_sections:
        if section.heading:
            children.append(heading_builder(section.heading))
        for item in section.lines:
            children.append(_styled_label(item))
        if section.note:
            children.append(note_builder(section.note))
    return tuple(children)


def build_versions_page(
    model: LibraryVersionsPageModel,
    *,
    heading_builder: Callable[[str], Any],
    note_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    on_back: Callable[[Any], Any],
    on_restart: Callable[[Any], Any],
    on_select_bundled: Callable[[Any], Any],
    on_change_sort: Callable[[str], Any],
    on_toggle_direction: Callable[[Any], Any],
    on_toggle_batch: Callable[[Any], Any],
    on_select_all: Callable[[Any], Any],
    on_select_inactive: Callable[[Any], Any],
    on_clear_selection: Callable[[Any], Any],
    on_toggle_item: Callable[[str], Any],
    on_select_version: Callable[[str], Any],
    on_delete_single: Callable[[str], Any],
    on_delete_batch: Callable[[Any], Any],
) -> tuple[tuple[Any, ...], Any | None]:
    children: list[Any] = []
    restart_slot = None
    if model.restart_notice is not None:
        restart_slot = u.col()
        render_restart_notice(restart_slot, model.restart_notice, note_builder=note_builder, on_restart=on_restart)
        children.append(restart_slot)
    children.append(u.label(model.subtitle, size=13, color=u.MUTED))
    if model.show_quick_bundled:
        quick_btn = u.button(
            model.quick_bundled_label,
            on_select_bundled,
            primary=model.quick_bundled_enabled,
            multiline=True,
        )
        quick_btn.enabled = model.quick_bundled_enabled
        children.append(quick_btn)

    sort_buttons = [
        u.button(
            label,
            lambda _w, mode=mode_key: on_change_sort(mode),
            selected=model.sort_mode == mode_key,
            compact=True,
            flex=1,
            multiline=True,
        )
        for mode_key, label in SORT_MODE_OPTIONS
    ]
    children.append(u.row(*sort_buttons))
    control_row: list[Any] = [
        u.button(model.sort_direction_label, on_toggle_direction, compact=True, flex=1),
    ]
    if model.has_deletable:
        control_row.append(
            u.button(
                "退出批量管理" if model.batch_mode else "批量管理",
                on_toggle_batch,
                selected=model.batch_mode,
                compact=True,
                flex=1,
            )
        )
    children.append(u.row(*control_row))

    if model.batch_mode:
        select_row: list[Any] = [
            u.button("全选可删", on_select_all, compact=True, flex=1),
        ]
        if model.has_inactive_deletable:
            select_row.append(u.button("仅选非当前", on_select_inactive, compact=True, flex=1))
        select_row.append(u.button("清空选择", on_clear_selection, compact=True, flex=1))
        children.append(u.row(*select_row))
        delete_btn = u.button(
            f"删除所选（{model.selected_count} 个版本）",
            on_delete_batch,
            primary=model.selected_count > 0,
            multiline=True,
        )
        delete_btn.enabled = model.selected_count > 0
        children.append(delete_btn)

    card_index = 0
    for group in model.groups:
        if group.heading:
            children.append(heading_builder(group.heading))
        for item in group.items:
            lines: list[Any] = [
                u.label(item.title_line, size=15, bold=True),
                *(_styled_label(line) for line in item.meta_lines),
            ]
            if item.non_deletable_note:
                lines.append(u.label(item.non_deletable_note, size=12, color=u.MUTED))
            if item.show_batch_toggle:
                toggle_btn = u.button(
                    "☑ 已选删除" if item.selected_for_delete else "☐ 选择删除",
                    lambda _w, key=item.version_key: on_toggle_item(key),
                    selected=item.selected_for_delete,
                    compact=True,
                )
                lines.append(toggle_btn)
            else:
                actions: list[Any] = []
                if item.show_select_button:
                    actions.append(
                        u.button(
                            "选择此版本",
                            lambda _w, key=item.version_key: on_select_version(key),
                            primary=True,
                            compact=True,
                            flex=1,
                        )
                    )
                if item.show_delete_button:
                    actions.append(
                        u.button(
                            "删除",
                            lambda _w, key=item.version_key: on_delete_single(key),
                            compact=True,
                            flex=1,
                        )
                    )
                if actions:
                    lines.append(u.row(*actions))
            children.append(entry_card_builder(*lines, index=card_index))
            card_index += 1

    children.append(note_builder(model.footer_note))
    children.append(u.button("返回内容库", on_back, compact=True))
    return tuple(children), restart_slot


def build_info_dialog(title: str, body: str) -> Any:
    return u.toga.InfoDialog(title, body)


def build_confirm_dialog(title: str, body: str) -> Any:
    return u.toga.ConfirmDialog(title, body)
