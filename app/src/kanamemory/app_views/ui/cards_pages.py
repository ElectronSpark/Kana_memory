"""Pure page builders for cards list, card detail & progress."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    CardDetailModel,
    CardListEntryModel,
    CardsBrowseModel,
    CardsPageBinding,
    ProgressPageModel,
)


@dataclass(frozen=True)
class CardsPageHandles:
    binding: CardsPageBinding
    children: tuple[Any, ...]


def build_cards_page(
    model: CardsBrowseModel,
    *,
    note_builder: Callable[[str], Any],
    on_prev: Callable[..., Any],
    on_next: Callable[..., Any],
) -> CardsPageHandles:
    card_query = u.toga.TextInput(placeholder="搜索假名或罗马音", style=u.Pack(margin_bottom=8))
    card_state_picker = u.selection(items=list(model.state_choices), style=u.Pack(margin_bottom=8))
    from ...card_management import WEAK_SOURCES
    weak_picker = u.selection(items=list(WEAK_SOURCES), style=u.Pack(margin_bottom=8))
    card_results = u.col()
    card_page_label = u.label("", size=12, color=u.MUTED)
    card_previous_button = u.button("上一页", on_prev, flex=1)
    card_next_button = u.button("下一页", on_next, flex=1)
    binding = CardsPageBinding(
        card_query=card_query,
        card_state_picker=card_state_picker,
        card_results=card_results,
        weak_picker=weak_picker,
        card_page_label=card_page_label,
        card_offset=0,
        card_previous_button=card_previous_button,
        card_next_button=card_next_button,
    )
    children = (
        note_builder(model.note),
        card_query,
        card_state_picker,
        weak_picker,
        card_page_label,
        card_results,
        u.row(card_previous_button, card_next_button),
    )
    return CardsPageHandles(binding=binding, children=children)


def apply_cards_refresh(
    binding: CardsPageBinding,
    entries: Sequence[CardListEntryModel],
    *,
    total: int,
    offset: int,
    has_next: bool,
    entry_card_builder: Callable[..., Any],
    on_open_detail: Callable[[str], Any],
    on_reset=None,
    on_relax=None,
    on_undo=None,
) -> None:
    binding.card_results.clear()
    if on_undo:
        binding.card_results.add(u.button("撤销上次清除", on_undo))
    for index, entry in enumerate(entries):
        binding.card_results.add(
            entry_card_builder(
                u.label(entry.title, size=23, bold=True),
                u.label(entry.subtitle, size=13, color=u.MUTED),
                u.label(entry.summary_line, size=12),
                u.button("记录与管理", lambda w, ident=entry.content_id, **kw: on_open_detail(ident)),
                index=index,
            )
        )
    if not entries:
        conditions = []
        query = (binding.card_query.value or "").strip()
        if query:
            conditions.append(f"搜索「{query}」")
        for picker in (binding.card_state_picker, binding.weak_picker):
            if picker is not None and picker.value and picker.value != picker.items[0]:
                conditions.append(str(picker.value))
        if conditions:
            binding.card_results.add(u.label("没有符合条件的内容 · " + " · ".join(conditions)))
            if on_relax:
                for field, label, control in (
                    ("query", "搜索词", binding.card_query),
                    ("status", "学习状态", binding.card_state_picker),
                    ("weakness", "薄弱来源", binding.weak_picker),
                ):
                    if control is None:
                        continue
                    active = query if field == "query" else control.value and control.value != control.items[0]
                    if active:
                        binding.card_results.add(u.button(
                            f"只清除{label}", lambda w, key=field, **kw: on_relax(key)))
            if on_reset:
                binding.card_results.add(u.button("清除筛选，查看全部", on_reset))
        else:
            binding.card_results.add(u.label("本页暂无卡片。" if total else "卡片库为空。"))
    binding.card_page_label.text = f"共 {total} 项 · 第 {offset // 20 + 1} 页"
    binding.card_previous_button.enabled = offset > 0
    binding.card_next_button.enabled = has_next


def build_card_detail_page(
    model: CardDetailModel,
    *,
    note_builder: Callable[[str], Any],
    heading_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    on_change_status: Callable[[str], Any],
    on_open_content: Callable[[], Any],
) -> tuple[Any, ...]:
    controls = [
        u.button(
            "恢复练习" if model.suspended else "暂停此内容",
            lambda w, **kw: on_change_status("resume" if model.suspended else "suspend"),
        )
    ]
    if not model.suspended:
        controls.append(
            u.button(
                "取消今日暂缓" if model.buried else "今天暂缓",
                lambda w, **kw: on_change_status("unbury" if model.buried else "bury"),
            )
        )
    children: list[Any] = [
        u.label(model.title, size=32, bold=True, color=u.GREEN),
        u.label(model.subtitle),
        u.label(model.status_line, bold=True),
        note_builder(
            "暂停后需手动恢复；今日暂缓在本地次日自动结束。两者均保留记忆记录，并作用于本条内容的所有题型和字形。"
        ),
        *controls,
        u.button("内容详细", lambda w, **kw: on_open_content()),
        heading_builder("各题型的记忆记录"),
    ]
    # Keep the original full history below the cards. Expand one card at a time.
    panels = []

    eligible = [i for i, card in enumerate(model.cards) if card.recent_lines is not None]
    selected = []
    comparison = None

    def close_comparison(*args, **kwargs):
        selected.clear()
        if comparison is not None:
            u.sync_children(comparison, [])

    def compare(widget, **kwargs):
        for other in panels:
            u.sync_children(other, [])

        def pick(index):
            def change(widget, **kwargs):
                if index in selected:
                    selected.remove(index)
                elif len(selected) < 2:
                    selected.append(index)
                else:
                    selected[1] = index
                compare(widget)
            return change

        views = [u.label("选择两张分卡。再点已选项可取消，选第三张会替换第二张。")]
        for i in eligible:
            tag = f"已选 {selected.index(i)+1} · " if i in selected else ""
            views.append(u.button(tag + model.cards[i].header, pick(i)))
        if len(selected) == 2:
            for slot, i in enumerate(selected, 1):
                card = model.cards[i]
                lines = card.recent_lines
                views.append(u.label(f"{slot} · {card.header} · 最近 {len(model.history_lines)} 条中 {len(lines)} 条",
                                     bold=True))
                views.extend(u.label(line, size=12, color=u.MUTED) for line in lines)
                if not lines:
                    views.append(u.label("最近评分窗口中没有本卡记录。", size=13))
        views.append(u.button("退出对照", close_comparison))
        u.sync_children(comparison, views)

    if len(eligible) >= 2:
        comparison = u.toga.Box(style=u.Pack(direction=u.COLUMN))
        children.extend((u.button("对照两张分卡", compare), comparison))

    def detail(card):
        lines = card.recent_lines
        if lines is None:
            return ()
        panel = u.toga.Box(style=u.Pack(direction=u.COLUMN))
        panels.append(panel)

        def show(widget, **kwargs):
            close_comparison()
            for other in panels:
                u.sync_children(other, [])
            views = [u.label(line, size=12, color=u.MUTED) for line in lines]
            if not views:
                views.append(u.label("最近评分窗口中没有本卡记录。", size=13))
            views.append(u.button("返回全部记录", lambda w, **kw: u.sync_children(panel, [])))
            u.sync_children(panel, views)

        return u.button(f"查看本卡轨迹 · 最近 {len(model.history_lines)} 条中 {len(lines)} 条", show), panel

    for index, card in enumerate(model.cards):
        children.append(
            entry_card_builder(
                u.label(card.header, bold=True),
                u.label(card.due_line, size=13),
                u.label(card.counts_line, size=12, color=u.MUTED),
                *detail(card),
                index=index,
            )
        )
    children.append(note_builder("没有记录的题型或字形尚未测试；某一题型答对不会自动清除其他题型的遗忘记录。"))
    if model.word_spelling_rows:
        children.append(heading_builder("词中的假名拼写"))
        for index, row in enumerate(model.word_spelling_rows):
            children.append(
                entry_card_builder(
                    u.label(row.header, bold=True),
                    u.label(row.counts_line, size=13),
                    u.label(row.status_line, size=12, color=u.MUTED),
                    index=index,
                )
            )
        children.append(
            note_builder(
                "罗马音拼单词也会轻调已学假名的识读复习间隔；已到期的题、短期学习步骤和听写手写安排保留。"
            )
        )
    if model.spelling_history:
        children.append(heading_builder("词中拼写 · 最近八次"))
        children.extend(u.label(line, size=14) for line in model.spelling_history)
    if model.word_interval_rows:
        children.append(heading_builder("词中拼写调整"))
        for index, row in enumerate(model.word_interval_rows):
            children.append(
                entry_card_builder(
                    u.label(row.header, bold=True),
                    u.label(row.skill_line, size=12, color=u.MUTED),
                    u.label(row.due_shift_line, size=13),
                    index=index,
                )
            )
    if model.history_lines or model.history_summary:
        children.append(heading_builder("最近作答"))
        if model.history_summary:
            children.append(u.label(model.history_summary, size=13))
        for line in model.history_lines:
            children.append(u.label(line, size=12, color=u.MUTED))
    return tuple(children)


def build_progress_page(
    model: ProgressPageModel,
    *,
    progress_rows: Sequence[Any],
    heading_builder: Callable[[str], Any],
    note_builder: Callable[[str], Any],
    event_row_builder: Callable[[str, str], Any],
    on_open_course_records: Callable[..., Any],
    on_open_cards: Callable[..., Any],
    on_open_records_browse: Callable[..., Any] | None = None,
    on_manage_records: Callable[..., Any] | None = None,
    course_checks: Sequence[tuple[str, int, str]] = (),
    on_reading_week: Callable[[], tuple[Sequence[str], tuple[str, int] | None] | None] | None = None,
    on_integrity_check: Callable[[], Sequence[str] | None] | None = None,
    on_open_check: Callable[[str], Any] | None = None,
    native_parts: dict | None = None,
) -> tuple[Any, ...]:
    children: list[Any] = []
    if model.has_course_store:
        children.extend(progress_rows)
        children.append(heading_builder(model.course_heading))
        children.append(u.button(model.course_button_text, on_open_course_records))
    if course_checks and on_open_check is not None:
        for start in range(0, len(course_checks), 2):
            children.append(u.row(*(u.button(f"{name} · {count} {unit}", lambda _w, key=name: on_open_check(key),
                                             flex=1, compact=True, multiline=True)
                                    for name, count, unit in course_checks[start:start + 2])))
    if on_reading_week is not None:
        detail = u.col()

        def toggle_week(widget):
            if detail.children:
                detail.clear()
                widget.text = "读音次日回看 · 近 7 天"
            elif summary := on_reading_week():
                lines, shortcut = summary
                detail.add(*(u.label(line, size=14) for line in lines))
                if shortcut and on_open_check is not None:
                    name, count = shortcut
                    detail.add(u.button(f"{name} · {count} 词", lambda _w: on_open_check(name), compact=True))
                widget.text = "收起读音回看"

        children.extend([u.button("读音次日回看 · 近 7 天", toggle_week, compact=True), detail])
    if on_integrity_check is not None:
        integrity = u.col()

        def toggle_integrity(widget):
            if integrity.children:
                integrity.clear()
                widget.text = "检查学习记录"
            elif lines := on_integrity_check():
                integrity.add(*(u.label(line, size=14) for line in lines))
                widget.text = "收起记录检查"

        children.extend([u.button("检查学习记录", toggle_integrity, compact=True), integrity])
    if on_open_records_browse is not None:
        children.append(u.button("学习记录浏览（只读）", on_open_records_browse))
    if on_manage_records is not None:
        children.append(u.button("管理学习记录（范围导出 / 清理历史）", on_manage_records))
    if native_parts is not None:
        native_parts["course"] = tuple(children[len(progress_rows):])
    kana_start = len(children)
    children.extend(
        [
            heading_builder(model.kana_heading),
            u.label(model.kana_lines, size=18, bold=True),
            note_builder(model.kana_note),
            u.button("管理记忆卡片", on_open_cards),
            heading_builder(model.recent_heading),
        ]
    )
    for event in model.events:
        children.append(event_row_builder(event.title, event.meta_line))
    if not model.events:
        children.append(u.label(model.empty_text))
    if native_parts is not None:
        native_parts["kana"] = tuple(children[kana_start:])
    return tuple(children)
