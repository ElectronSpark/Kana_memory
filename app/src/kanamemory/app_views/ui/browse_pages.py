"""Pure page builders for kana table browse, words browse & notices."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    KanaBrowseModel,
    KanaPageBinding,
    NoticesPageModel,
    WordsBrowseModel,
    WordsPageBinding,
)


@dataclass(frozen=True)
class KanaPageHandles:
    binding: KanaPageBinding
    children: tuple[Any, ...]
    scroll: bool


@dataclass(frozen=True)
class WordsPageHandles:
    binding: WordsPageBinding
    children: tuple[Any, ...]


def build_kana_page(
    model: KanaBrowseModel,
    *,
    on_filter_change: Callable[..., Any],
    on_open_catalog: Callable[..., Any],
) -> KanaPageHandles:
    kana_filter = u.selection(
        items=list(model.filter_choices),
        on_change=on_filter_change,
        style=u.Pack(margin_bottom=12),
    )
    kana_grid = u.col()
    table = (
        u.toga.ScrollContainer(content=kana_grid, horizontal=True, style=u.Pack(flex=1))
        if model.large_table
        else kana_grid
    )
    guidance = tuple(u.label(line, size=12, color=u.MUTED) for line in model.guidance_lines)
    binding = KanaPageBinding(kana_filter=kana_filter, kana_grid=kana_grid)
    children = (
        kana_filter,
        *guidance,
        u.button("历史字音资料目录", on_open_catalog),
        table,
    )
    return KanaPageHandles(binding=binding, children=children, scroll=not model.large_table)


def build_words_page(
    model: WordsBrowseModel,
    *,
    on_open_word_drill: Callable[..., Any],
    on_search: Callable[..., Any],
    on_toggle_help: Callable[..., Any],
    on_prev: Callable[..., Any],
    on_next: Callable[..., Any],
    on_open_kanji_catalog: Callable[..., Any] | None = None,
) -> WordsPageHandles:
    word_query = u.toga.TextInput(placeholder="汉字、假名、罗马音或释义", style=u.Pack(flex=1, margin_right=6))
    word_collection = u.selection(
        items=list(model.collection_choices),
        on_change=on_search,
        style=u.Pack(margin_bottom=8),
    )
    word_results = u.col()
    word_page_label = u.label("", color=u.MUTED, size=12)
    word_help = u.col()
    word_previous_button = u.button("上一页", on_prev, flex=1, margin_right=6)
    word_next_button = u.button("下一页", on_next, flex=1)

    binding = WordsPageBinding(
        word_query=word_query,
        word_collection=word_collection,
        word_results=word_results,
        word_page_label=word_page_label,
        word_offset=0,
        current_words=[],
        word_has_next=False,
        word_previous_button=word_previous_button,
        word_next_button=word_next_button,
        word_help=word_help,
        word_filter=(word_query.value or "", word_collection.value),
    )
    children = (
        u.button("单词拼写", on_open_word_drill, primary=True),
        *([u.button("汉字详解目录", on_open_kanji_catalog, compact=True)] if on_open_kanji_catalog is not None else []),
        u.row(word_query, u.button("搜索", on_search, width=68)),
        word_collection,
        u.button("搜索与资料说明", on_toggle_help),
        word_help,
        word_page_label,
        word_results,
        u.row(word_previous_button, word_next_button),
    )
    return WordsPageHandles(binding=binding, children=children)


def build_notices_page(
    model: NoticesPageModel,
    *,
    on_prev: Callable[..., Any],
    on_next: Callable[..., Any],
) -> tuple[Any, ...]:
    controls: list[Any] = []
    if model.has_prev:
        controls.append(u.button("上一页", on_prev))
    if model.has_next:
        controls.append(u.button("下一页", on_next))
    return (
        u.label(model.page_label),
        u.label(model.body, size=12),
        *controls,
    )
