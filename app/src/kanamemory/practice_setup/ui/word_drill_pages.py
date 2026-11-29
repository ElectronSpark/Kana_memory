"""C4 pure page builder and in-place refresh for word_drill_setup (Design 13 S7.8a)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import WordDrillFormModel, WordDrillPageBinding, WordDrillRefreshModel


@dataclass(frozen=True)
class WordDrillPageHandles:
    binding: WordDrillPageBinding
    children: tuple[Any, ...]


def build_word_drill_setup_page(
    model: WordDrillFormModel,
    *,
    note_builder: Callable[[str], Any],
    on_start: Callable[..., Any],
    on_resume: Callable[..., Any],
) -> WordDrillPageHandles:
    count_input = u.toga.TextInput(
        value=model.count,
        placeholder="本组单词数",
        style=u.Pack(margin_bottom=8),
    )
    if model.is_android:
        count_input._impl.native.setInputType(2)

    direction_picker = u.selection(
        items=list(model.direction_items),
        value=model.direction,
        style=u.Pack(margin_bottom=8),
    )
    script_picker = u.selection(
        items=list(model.script_items),
        value=model.script,
        style=u.Pack(margin_bottom=8),
    )
    collection_picker = u.selection(
        items=list(model.collection_items),
        value=model.collection,
        style=u.Pack(margin_bottom=8),
    )
    keyboard_picker = u.selection(
        items=list(model.keyboard_items),
        value=model.keyboard,
        style=u.Pack(margin_bottom=8),
    )
    summary = u.label("", size=13, color=u.MUTED)
    start_button = u.button("开始拼写", on_start, primary=True)
    resume_button = u.button("继续单词拼写", on_resume, primary=True)
    resume_slot = u.col()
    keyboard_slot = u.col()

    binding = WordDrillPageBinding(
        direction_picker=direction_picker,
        keyboard_slot=keyboard_slot,
        count_input=count_input,
        script_picker=script_picker,
        collection_picker=collection_picker,
        keyboard_picker=keyboard_picker,
        start_button=start_button,
        resume_button=resume_button,
        summary=summary,
        resume_slot=resume_slot,
    )
    children = (
        resume_slot,
        note_builder(model.note),
        u.label("练习方向", bold=True),
        direction_picker,
        u.label("词汇范围", bold=True),
        collection_picker,
        u.label("假名字形", bold=True),
        script_picker,
        keyboard_slot,
        u.label("本组单词数", bold=True),
        count_input,
        summary,
        start_button,
        u.label(model.footer, size=12, color=u.MUTED),
    )
    return WordDrillPageHandles(binding=binding, children=children)


def apply_word_drill_refresh(binding: WordDrillPageBinding, model: WordDrillRefreshModel) -> None:
    if not model.show_keyboard:
        binding.keyboard_slot.clear()
    elif not binding.keyboard_slot.children:
        binding.keyboard_slot.add(u.label("假名键盘", bold=True), binding.keyboard_picker)
    binding.resume_slot.clear()
    if model.show_resume:
        binding.resume_button.text = model.resume_text
        binding.resume_slot.add(binding.resume_button)
    binding.start_button.text = model.start_text
    binding.summary.text = model.summary_text
    binding.start_button.enabled = model.start_enabled
