"""Pure widget builders for kanji catalog, kanji detail & word dual-script supplement."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    KanjiCatalogPageModel,
    KanjiDetailPageModel,
    WordScriptSupplementModel,
)

WARNING_BG = "#FDF3E7"
WARNING_INK = "#8A4B08"


@dataclass(frozen=True)
class KanjiCatalogPageHandles:
    children: tuple[Any, ...]
    query_control: Any
    category_control: Any


def _entry_card(*children: Any, index: int = 0) -> Any:
    return u.col(
        *children,
        padding=12,
        margin_bottom=10,
        background_color=u.ENTRY_BACKGROUNDS[index % len(u.ENTRY_BACKGROUNDS)],
    )


def _heading(text: str) -> Any:
    return u.label(text, size=18, bold=True, margin_top=12)


def _note(text: str) -> Any:
    return u.col(
        u.label(text, size=12, color=u.MUTED, margin_bottom=0),
        padding=12,
        margin_bottom=12,
        background_color="#E5EEE8",
    )


def build_word_script_supplement_card(
    model: WordScriptSupplementModel,
    *,
    on_open_kanji: Callable[[str], Any],
) -> tuple[Any, ...]:
    """Dual-script (mainland simplified & traditional) replacement supplement card for kanji words."""
    same = (model.simplified_line == model.traditional_line
            and model.expanded_simplified_line == model.expanded_traditional_line)
    card_rows: list[Any] = [
        u.label("中国大陆简体与繁体替换" if same else "中国大陆简体替换", size=12, color=u.MUTED, bold=True, margin_bottom=2),
        u.label(model.simplified_line, size=20, bold=True, color=u.GREEN, margin_bottom=4),
    ]
    if model.expanded_simplified_line:
        card_rows.append(u.label(model.expanded_simplified_line, size=13, color=u.MUTED, margin_bottom=4))
    if not same:
        card_rows.extend([
            u.label("繁体替换", size=12, color=u.MUTED, bold=True, margin_top=4, margin_bottom=2),
            u.label(model.traditional_line, size=20, bold=True, color=u.INK, margin_bottom=4),
        ])
        if model.expanded_traditional_line:
            card_rows.append(u.label(model.expanded_traditional_line, size=13, color=u.MUTED, margin_bottom=4))
    if model.note_line:
        card_rows.append(u.label(model.note_line, size=13, color=u.INK, margin_top=4, margin_bottom=4))
    card_rows.append(u.label(model.disclaimer, size=12, color=u.MUTED, margin_top=4, margin_bottom=0))

    widgets: list[Any] = [
        _heading("汉字字形对照补充"),
        _entry_card(*card_rows, index=0),
    ]
    if model.kanji_characters:
        widgets.append(u.label("点击查看所含汉字详解：", size=12, color=u.MUTED, margin_bottom=4))
        chars = list(model.kanji_characters)
        for idx in range(0, len(chars), 2):
            pair = chars[idx:idx + 2]
            buttons = []
            for pos, ch in enumerate(pair):
                style = {"flex": 1, "margin_right": 6} if pos == 0 and len(pair) == 2 else {"flex": 1}
                buttons.append(
                    u.button(
                        f"汉字详解 · {ch}",
                        lambda _w, c=ch: on_open_kanji(c),
                        compact=True,
                        **style,
                    )
                )
            widgets.append(u.row(*buttons))
    return tuple(widgets)


def build_kanji_catalog_page(
    model: KanjiCatalogPageModel,
    *,
    on_select_scope: Callable[[str], Any],
    on_filter: Callable[[str, str], Any],
    on_open_kanji: Callable[[str], Any],
    on_page_move: Callable[[int], Any],
    on_toggle_notes: Callable[[bool], Any] | None = None,
) -> KanjiCatalogPageHandles:
    """Build the unified Kanji detail catalog page with scope tabs, search, category filter & paging."""
    label_to_key = dict(model.category_label_to_key)

    scope_buttons = []
    for pos, (scope_key, scope_label) in enumerate(model.scope_choices):
        style: dict[str, Any] = {"flex": 1}
        if pos + 1 < len(model.scope_choices):
            style["margin_right"] = 4
        scope_buttons.append(
            u.button(
                scope_label,
                lambda _w, key=scope_key: on_select_scope(key),
                compact=True,
                multiline=True,
                selected=(model.scope == scope_key),
                **style,
            )
        )

    from ...kanji_profiles import COMPONENT_QUERY
    by_word = model.query.startswith(COMPONENT_QUERY)
    query_input = u.toga.TextInput(
        value=model.query.removeprefix(COMPONENT_QUERY),
        placeholder="搜字形、读音或释义",
        style=u.Pack(margin_bottom=6),
    )
    category_picker = u.selection(
        items=list(model.category_choices),
        value=model.selected_category_label,
        style=u.Pack(margin_bottom=8),
    )

    def trigger_filter(_widget: Any = None) -> None:
        selected_key = label_to_key.get(str(category_picker.value or ""), model.category)
        text = query_input.value or ""
        on_filter(COMPONENT_QUERY + text if by_word else text, selected_key)

    def search(word):
        text = query_input.value or ""
        on_filter(COMPONENT_QUERY + text if word else text,
                  label_to_key.get(str(category_picker.value or ""), model.category))

    category_picker.on_change = trigger_filter
    query_input.on_confirm = trigger_filter

    children: list[Any] = [
        _note(
            "按汉字查看日语现行字形、简化前旧字体、中国大陆规范简体与繁体对照，并汇总学习包关联词语与历史方言字音。"
        ),
        u.row(*scope_buttons),
        query_input,
        u.row(u.button("搜索汉字", lambda w: search(False), selected=not by_word, compact=True, flex=1),
              u.button("按词查字", lambda w: search(True), selected=by_word, compact=True, flex=1)),
        category_picker,
        u.label(model.count_line, size=13, color=u.MUTED),
    ]
    if on_toggle_notes is not None and model.note_matches:
        caption = "收起说明中的匹配" if model.include_notes else f"搜索说明全文 · 另有 {model.note_matches} 字"
        children.append(u.button(caption, lambda _w: on_toggle_notes(not model.include_notes), compact=True))

    if not model.entries:
        children.append(u.label("未找到匹配的汉字，可尝试其他字形、读音或放宽筛选条件。", color=u.MUTED))
    else:
        for entry in model.entries:
            children.append(
                u.button(
                    entry.caption,
                    lambda _w, ch=entry.character: on_open_kanji(ch),
                    multiline=True,
                    start_aligned=True,
                )
            )

    if model.has_previous or model.has_next:
        prev_btn = u.button(
            "上一页",
            lambda _w, off=model.previous_offset: on_page_move(off),
            compact=True,
            flex=1,
            margin_right=6,
        )
        next_btn = u.button(
            "下一页",
            lambda _w, off=model.next_offset: on_page_move(off),
            compact=True,
            flex=1,
        )
        prev_btn.enabled = model.has_previous
        next_btn.enabled = model.has_next
        children.append(u.row(prev_btn, next_btn))

    return KanjiCatalogPageHandles(
        children=tuple(children),
        query_control=query_input,
        category_control=category_picker,
    )


def build_kanji_detail_sections(
    model: KanjiDetailPageModel,
    *,
    on_open_course_word: Callable[[str], Any],
    on_open_lexicon_word: Callable[[str], Any],
    on_move_character: Callable[[str], Any] | None = None,
) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
    """Return ``(top_widgets, bottom_widgets)`` for the unified kanji detail screen."""
    top: list[Any] = [
        u.label(model.character, size=48, bold=True, color=u.GREEN, text_role="study", margin_bottom=2),
    ]
    meta_parts = [p for p in (model.codepoint, model.scope_badge, model.category_badge) if p]
    if meta_parts:
        top.append(u.label(" · ".join(meta_parts), size=12, color=u.MUTED, margin_bottom=10))

    if model.has_profile:
        ortho_rows: list[Any] = [
            u.label("日语现行字形", size=12, color=u.MUTED, bold=True, margin_bottom=2),
            u.label(model.character, size=24, bold=True, color=u.GREEN, text_role="study", margin_bottom=6),
            u.label("日语简化前字形（旧字体）", size=12, color=u.MUTED, bold=True, margin_bottom=2),
            u.label(model.simplification_status_line, size=15, bold=True, margin_bottom=6),
            u.label("中国大陆规范简体", size=12, color=u.MUTED, bold=True, margin_bottom=2),
            u.label(model.mainland_simplified_line, size=15, bold=True, margin_bottom=6),
            u.label("传统繁体字形", size=12, color=u.MUTED, bold=True, margin_bottom=2),
            u.label(model.traditional_form_line, size=15, margin_bottom=4),
        ]
        if model.orthography_note:
            ortho_rows.append(u.label(model.orthography_note, size=13, color=u.MUTED, margin_top=4, margin_bottom=0))
        top.extend([_heading("字形与简化对照"), _entry_card(*ortho_rows, index=0)])

        if model.false_friend_warning:
            top.append(
                u.col(
                    u.label("字形易混提醒", size=13, bold=True, color=WARNING_INK, margin_bottom=4),
                    u.label(model.false_friend_warning, size=14, color=WARNING_INK, margin_bottom=0),
                    padding=12,
                    margin_bottom=10,
                    background_color=WARNING_BG,
                )
            )

        attr_rows: list[Any] = []
        if model.on_readings_line:
            attr_rows.append(u.label(model.on_readings_line, size=15, text_role="study", margin_bottom=4))
        if model.kun_readings_line:
            attr_rows.append(u.label(model.kun_readings_line, size=15, text_role="study", margin_bottom=4))
        if model.mandarin_pinyin_line:
            attr_rows.append(u.label(model.mandarin_pinyin_line, size=14, margin_bottom=4))
        if model.meanings_line:
            attr_rows.append(u.label(model.meanings_line, size=14, margin_bottom=4))
        if model.attributes_line:
            attr_rows.append(u.label(model.attributes_line, size=12, color=u.MUTED, margin_bottom=0))
        if attr_rows:
            top.extend([_heading("读音与属性"), _entry_card(*attr_rows, index=1)])

        if model.course_words:
            top.append(_heading(f"学习包关联词语（{len(model.course_words)}）"))
            for link in model.course_words:
                top.append(
                    u.button(
                        link.caption,
                        lambda _w, cid=link.target_id: on_open_course_word(cid),
                        compact=True,
                        multiline=True,
                        start_aligned=True,
                    )
                )

        if model.lexicon_words:
            count_text = (
                f"词典相关词语（展示 {len(model.lexicon_words)} / 共 {model.lexicon_word_count} 词）"
                if model.lexicon_word_count > len(model.lexicon_words)
                else f"词典相关词语（{len(model.lexicon_words)}）"
            )
            top.append(_heading(count_text))
            for link in model.lexicon_words:
                top.append(
                    u.button(
                        link.caption,
                        lambda _w, wid=link.target_id: on_open_lexicon_word(wid),
                        compact=True,
                        multiline=True,
                        start_aligned=True,
                    )
                )

        elif model.lexicon_word_count:
            top.append(u.label(
                f"词典相关词语（共 {model.lexicon_word_count} 词，暂无可用明细）", color=u.MUTED
            ))

    bottom: list[Any] = []
    if on_move_character is not None and (
        model.previous_character is not None or model.next_character is not None
    ):
        prev_btn = u.button(
            "上一字",
            lambda _w, ch=model.previous_character: on_move_character(ch) if ch is not None else None,
            compact=True,
            flex=1,
            margin_right=6,
        )
        next_btn = u.button(
            "下一字",
            lambda _w, ch=model.next_character: on_move_character(ch) if ch is not None else None,
            compact=True,
            flex=1,
        )
        prev_btn.enabled = model.previous_character is not None
        next_btn.enabled = model.next_character is not None
        if model.position_line:
            bottom.append(u.label(model.position_line, size=12, color=u.MUTED, margin_top=10))
        bottom.append(u.row(prev_btn, next_btn))

    return tuple(top), tuple(bottom)
