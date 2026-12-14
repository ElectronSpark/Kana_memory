"""Pure widget builders for the 学习库 browse & search page (Design 13 C4, S7.7b)."""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u
from kanamemory.typography import configure_study_ranges

from ..model import ALL_LIBRARIES, LearningLibraryPageModel


@dataclass
class LearningLibraryHandles:
    children: tuple[Any, ...]
    query_control: Any
    category_control: Any
    owner_control: Any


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
) -> LearningLibraryHandles:
    def tab_btn(caption: str, tab_family: str) -> Any:
        return u.button(
            caption,
            lambda _w, tf=tab_family: on_select_tab(tf),
            flex=1,
            compact=True,
            selected=model.family == tab_family,
        )

    children: list[Any] = [
        u.row(u.button("假名", on_open_kana, flex=1, compact=True), tab_btn("单词", "word")),
        u.row(tab_btn("语法", "grammar"), tab_btn("读音规则", "pronunciation")),
    ]
    query_input = u.toga.TextInput(
        value=model.query,
        placeholder="搜索形式、读法、罗马音或中文",
        style=u.Pack(margin_bottom=6),
    )
    category_picker = u.selection(items=list(model.categories), value=model.category, style=u.Pack(margin_bottom=8))
    owner_picker = (
        u.selection(items=list(model.library_names), value=model.library, style=u.Pack(margin_bottom=8))
        if model.multiple_libraries
        else None
    )

    def trigger_filter(widget: Any = None) -> None:
        on_filter(
            query_input.value or "",
            category_picker.value,
            owner_picker.value if owner_picker is not None else ALL_LIBRARIES,
        )

    category_picker.on_change = trigger_filter
    query_input.on_confirm = trigger_filter
    if owner_picker is not None:
        owner_picker.on_change = trigger_filter

    # Android EditText keeps a large intrinsic minimum width.
    children.extend(
        [
            query_input,
            u.button("搜索", trigger_filter, compact=True),
            category_picker,
            *([owner_picker] if owner_picker is not None else []),
        ]
    )
    if model.show_all_words_button:
        children.append(u.button("查找全部词库", on_open_words))
    if on_open_kanji_catalog is not None:
        children.append(u.button("汉字详解", on_open_kanji_catalog, compact=True))
    children.append(u.button("例句库", on_open_examples, compact=True))
    if on_open_reader is not None:
        if on_listen_saved is not None:
            children.append(u.row(u.button("本地阅读与摘录", on_open_reader, compact=True, flex=1),
                                  u.button("先听上次原稿", on_listen_saved, compact=True, flex=1)))
        else:
            children.append(u.button("本地阅读与摘录", on_open_reader, compact=True))
    if on_open_question_bank is not None:
        children.append(u.button("学习题库（只读）", on_open_question_bank, compact=True))
    if on_open_records_browse is not None:
        children.append(u.button("学习记录浏览（只读）", on_open_records_browse, compact=True))
    children.append(u.button("AI 学习助手", on_open_ai, compact=True))

    count_line = u.label(model.count_line, size=13, color=u.MUTED)
    children.append(count_line)

    for other in model.other_tab_counts:
        children.append(
            u.button(
                other.label,
                lambda _w, fam=other.family: on_open_other_tab(fam),
                compact=True,
            )
        )

    if model.next_item is not None:
        nxt = model.next_item
        next_btn = u.button("学习下一项", lambda _w, item=nxt: on_enroll_next(deepcopy(item)), primary=True)
        next_btn._feedback_fragment = model.page_feedback_fragment
        children.append(next_btn)
    else:
        count_line._feedback_fragment = model.page_feedback_fragment

    for row in model.entries:
        entry = u.button(
            row.button_text,
            lambda _w, item=row.item: on_open_detail(deepcopy(item)),
            multiline=True,
        )
        entry._feedback_fragment = row.feedback_fragment
        if row.study_title_length > 0:
            configure_study_ranges(entry, [(0, row.study_title_length)])
        children.append(entry)

    if model.has_previous:
        prev_off = model.previous_offset
        children.append(u.button("上一页", lambda _w, off=prev_off: on_page_move(off)))
    if model.has_next:
        next_off = model.next_offset
        children.append(u.button("下一页", lambda _w, off=next_off: on_page_move(off)))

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
