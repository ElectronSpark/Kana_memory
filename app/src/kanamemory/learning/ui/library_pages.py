"""Pure widget builders for the 学习库 browse & search page (Design 13 C4, S7.7b)."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u
from kanamemory.typography import configure_list_heading, configure_study_ranges

from ..model import ALL_LIBRARIES, LearningLibraryPageModel


@dataclass
class _LibraryValue:
    value: str


@dataclass
class LearningLibraryHandles:
    children: tuple[Any, ...]
    query_control: Any
    category_control: Any
    owner_control: Any


def _action(text, handler, **style):
    return u.button(text, handler, compact=True, dense=True, multiline=True, height=46, margin_bottom=2, **style)


def _pairs(actions, *, stacked):
    """Keep paired controls together, with full width for long captions at large type."""
    if stacked:
        return list(actions)
    return [u.row(*actions[i:i + 2]) for i in range(0, len(actions), 2)]


def build_learning_library_page(
    model: LearningLibraryPageModel,
    *,
    on_open_kana: Callable[[Any], Any],
    on_select_tab: Callable[[str], Any],
    on_filter: Callable[[str, str, str], Any],
    on_open_words: Callable[[Any], Any],
    on_open_examples: Callable[[Any], Any],
    on_open_ai: Callable[[Any], Any],
    on_open_other_tab: Callable[[str], Any],
    on_enroll_next: Callable[[dict[str, Any]], Any],
    on_open_detail: Callable[[dict[str, Any]], Any],
    on_page_move: Callable[[int], Any],
    on_open_question_bank: Callable[[Any], Any] | None = None,
    on_open_records_browse: Callable[[Any], Any] | None = None,
    on_open_kanji_catalog: Callable[[Any], Any] | None = None,
    on_open_reader: Callable[[Any], Any] | None = None,
    on_listen_saved: Callable[[Any], Any] | None = None,
    native_only: bool = False,
) -> LearningLibraryHandles:
    if native_only:
        # The Kotlin page owns editing and filters. The library runtime only
        # needs their values and a unique owner for the listening shortcut.
        return LearningLibraryHandles(
            (), _LibraryValue(model.query), _LibraryValue(model.category),
            _LibraryValue(model.library) if model.multiple_libraries else None,
        )
    narrow = u.narrow_controls()

    def tab_btn(caption: str, tab_family: str) -> Any:
        def select(_widget):
            u.dismiss_keyboard(query_input)
            on_select_tab(tab_family)

        return _action(caption, select,
                       flex=1.5 if not narrow and tab_family == "pronunciation" else 1,
                       selected=model.family == tab_family)

    tabs = [_action("假名", on_open_kana, flex=1), tab_btn("单词", "word"),
            tab_btn("语法", "grammar"), tab_btn("读音规则", "pronunciation")]
    children = _pairs(tabs, stacked=False) if narrow else [u.row(*tabs)]
    # Android EditText has a large intrinsic minimum width. Give it its own line.
    query_input = u.toga.TextInput(
        value=model.query,
        placeholder="日文、读音、罗马音或中文",
        style=u.Pack(margin_top=4, margin_bottom=2),
    )
    category_picker = u.selection(items=list(model.categories), value=model.category, style=u.Pack(margin_bottom=8))
    owner_picker = (
        u.selection(items=list(model.library_names), value=model.library, style=u.Pack(margin_bottom=8))
        if model.multiple_libraries
        else None
    )

    def trigger_filter(widget: Any = None) -> None:
        u.dismiss_keyboard(query_input)
        on_filter(query_input.value or "", category_picker.value,
                  owner_picker.value if owner_picker is not None else ALL_LIBRARIES)

    def change_scope(widget: Any = None) -> None:
        # Reattaching an Android spinner may report its initial selection.
        if (category_picker.value != model.category
                or owner_picker is not None and owner_picker.value != model.library):
            trigger_filter()

    category_picker.on_change = change_scope
    query_input.on_confirm = trigger_filter
    if owner_picker is not None:
        owner_picker.on_change = change_scope

    filters = [value for value, default in ((model.category, "全部主题"), (model.library, ALL_LIBRARIES))
               if value != default]
    filtered = bool(model.query.strip() or filters)
    drawer = u.col()
    opened = None

    def tools():
        groups = [
            ("查阅", [("查找全部词库", on_open_words if model.show_all_words_button else None),
                    ("汉字详解", on_open_kanji_catalog), ("例句库", on_open_examples),
                    ("AI 学习助手", on_open_ai)]),
            ("阅读与听力", [("本地阅读与摘录", on_open_reader),
                       ("先听上次原稿", on_listen_saved if on_open_reader else None)]),
            ("学习数据", [("学习题库（只读）", on_open_question_bank),
                      ("学习记录浏览（只读）", on_open_records_browse)]),
        ]
        rows = []
        for heading, actions in groups:
            buttons = [_action(caption, handler, background_color=u.WHITE, **({} if narrow else {"flex": 1}))
                       for caption, handler in actions if handler is not None]
            if buttons:
                rows.append(u.label(heading, size=13, color=u.MUTED, bold=True, margin_top=6, margin_bottom=2))
                rows.extend(_pairs(buttons, stacked=narrow))
        return rows

    def toggle(name):
        nonlocal opened
        u.dismiss_keyboard(query_input)
        opened = None if opened == name else name
        tools_btn.text = "收起" if opened == "tools" else "工具"
        filter_btn.text = "收起" if opened == "filters" else "筛选"
        rows = []
        if opened == "filters":
            rows = [u.label("主题", size=13, color=u.MUTED, margin_top=6, margin_bottom=0), category_picker]
            if owner_picker is not None:
                rows.extend([u.label("所属库", size=13, color=u.MUTED, margin_bottom=0), owner_picker])
        elif opened == "tools":
            rows = tools()
        u.sync_children(drawer, rows)

    def reset(_widget):
        u.dismiss_keyboard(query_input)
        on_filter("", "全部主题", ALL_LIBRARIES)

    tools_btn = _action("工具", lambda _w: toggle("tools"), flex=1)
    filter_btn = _action("筛选", lambda _w: toggle("filters"), selected=bool(filters), flex=1)
    actions = [tools_btn, filter_btn]
    if filtered:
        actions.append(_action("重置", reset, flex=1))
    actions.append(_action("搜索", trigger_filter, flex=1 if narrow else 1.4, primary=True))
    children.extend([query_input, u.row(*actions), drawer])
    if filters:
        children.append(u.label(" · ".join(filters), color=u.GREEN, size=13, margin_top=4, margin_bottom=2))

    count_line = u.label(model.count_line, size=13, color=u.MUTED, margin_top=9, margin_bottom=6,
                         **({"flex": 1} if model.next_item is not None and not narrow else {}))
    if model.next_item is not None:
        nxt = model.next_item
        next_btn = _action("学习下一项", lambda _w: on_enroll_next(deepcopy(nxt)), background_color=u.WHITE,
                           font_weight="bold", **({} if narrow else {"width": 110}))
        next_btn._feedback_fragment = model.page_feedback_fragment
        if narrow:
            children.extend([count_line, next_btn])
        else:
            children.append(u.row(count_line, next_btn, align_items="center", margin_top=4, margin_bottom=4))
    else:
        count_line._feedback_fragment = model.page_feedback_fragment
        children.append(count_line)

    if not model.entries and not model.unavailable_rows:
        message = "没有匹配的课程，试试其他关键词或重置筛选。" if filtered else "这个分类暂无可用课程。"
        children.append(u.label(message, color=u.MUTED, margin_top=8))
    if model.other_tab_counts:
        links = [_action(other.label, lambda _w, fam=other.family: on_open_other_tab(fam),
                         **({} if narrow else {"flex": 1})) for other in model.other_tab_counts]
        children.extend(_pairs(links, stacked=narrow))

    for row in model.entries:
        entry = u.button(
            row.button_text,
            lambda _w, item=row.item: on_open_detail(deepcopy(item)),
            multiline=True, start_aligned=True, background_color=u.WHITE, color=u.MUTED,
            font_size=14, height=72, margin_bottom=3,
        )
        entry._feedback_fragment = row.feedback_fragment
        if row.study_title_length > 0:
            configure_study_ranges(entry, [(0, row.study_title_length)])
        configure_list_heading(entry, row.item["title"], color=u.INK)
        children.append(entry)

    pager = []
    if model.has_previous:
        prev_off = model.previous_offset
        pager.append(_action("上一页", lambda _w: on_page_move(prev_off), flex=1))
    if model.has_next:
        next_off = model.next_offset
        pager.append(_action("下一页", lambda _w: on_page_move(next_off), flex=1))
    if pager:
        start = model.page_feedback_fragment["offset"]
        span = str(start + 1) if len(model.entries) == 1 else f"{start + 1}–{start + len(model.entries)}"
        position = f"{span} / {len(model.matched_ids)}"
        pager.insert(int(model.has_previous), u.label(position, size=13, color=u.MUTED, margin_bottom=0,
                                                     margin_left=10, margin_right=10))
        children.append(u.row(*pager, align_items="center", margin_top=5, margin_bottom=6))

    if model.unavailable_heading:
        children.append(u.label(model.unavailable_heading, size=13, bold=True))
        for unavail in model.unavailable_rows:
            entry = u.label(unavail.text, size=13, color=u.MUTED)
            entry._feedback_fragment = unavail.feedback_fragment
            children.append(entry)

    return LearningLibraryHandles(
        children=tuple(children),
        query_control=query_input,
        category_control=category_picker,
        owner_control=owner_picker,
    )
