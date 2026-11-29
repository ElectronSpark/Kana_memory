"""Pure widget builders for Settings -> 内容库 & precheck views (Design 13 C4, S7.6b)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import LibrariesPageModel, PrecheckPageModel, RestartNoticeModel, StyledLine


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
        children.append(
            entry_card_builder(
                u.label("还没有内容库", size=18, bold=True),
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


def build_info_dialog(title: str, body: str) -> Any:
    return u.toga.InfoDialog(title, body)


def build_confirm_dialog(title: str, body: str) -> Any:
    return u.toga.ConfirmDialog(title, body)
