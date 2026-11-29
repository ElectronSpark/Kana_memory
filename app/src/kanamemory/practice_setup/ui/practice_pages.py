"""C4 pure page builder and in-place refresh for practice_setup (Design 13 S7.8a)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    PracticeRefreshViewModel,
    PracticeReplaceCardModel,
    PracticeSetupFormModel,
    PracticeSetupPageBinding,
)


@dataclass(frozen=True)
class PracticeSetupPageHandles:
    binding: PracticeSetupPageBinding
    children: tuple[Any, ...]


def build_practice_setup_page(
    model: PracticeSetupFormModel,
    *,
    preferences: dict[str, Any],
    note_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    on_start: Callable[..., Any],
    on_orientation: Callable[..., Any],
) -> PracticeSetupPageHandles:
    kind_picker = u.selection(
        items=list(model.kind_items),
        value=model.kind,
        style=u.Pack(margin_bottom=8),
    )
    mixed_kind_switches = {
        kind: u.switch(title, value=enabled, style=u.Pack(margin_bottom=6))
        for kind, title, enabled in model.mixed_kind_items
    }
    practice_kinds_slot = u.col()
    practice_mode_hint = u.col()
    script_picker = u.selection(
        items=list(model.script_items),
        value=model.script,
        style=u.Pack(margin_bottom=8),
    )
    word_table_picker = u.selection(
        items=list(model.word_table_items),
        value=model.word_table,
        style=u.Pack(margin_bottom=8),
    )
    practice_word_collection_picker = u.selection(
        items=list(model.word_collection_items),
        value=model.word_collection,
        style=u.Pack(margin_bottom=8),
    )
    research_switch = u.switch("使用待审核词汇", value=model.research, style=u.Pack(margin_bottom=0))
    scope_switches = {
        title: u.switch(title, value=enabled, style=u.Pack(margin_bottom=6))
        for title, enabled in model.scope_items
    }
    count_picker = u.selection(
        items=list(model.count_items),
        value=model.count,
        style=u.Pack(margin_bottom=8),
    )
    batch_picker = u.selection(
        items=list(model.batch_items),
        value=model.batch,
        style=u.Pack(margin_bottom=8),
    )
    batch_hint = u.label("", size=12, color=u.MUTED)
    custom_count_input = u.toga.TextInput(
        value=model.custom_count,
        placeholder="输入本批数量",
        style=u.Pack(margin_bottom=8),
    )
    rounds_input = u.toga.TextInput(
        value=model.rounds,
        placeholder="每种题型练习几轮",
        style=u.Pack(margin_bottom=8),
    )
    schedule_picker = u.selection(
        items=list(model.schedule_items),
        value=model.schedule,
        style=u.Pack(margin_bottom=8),
    )
    schedule_hint = u.label("", size=12, color=u.MUTED)
    rounds_slot = u.col()
    custom_count_slot = u.col()
    if model.is_android:
        custom_count_input._impl.native.setInputType(2)
        rounds_input._impl.native.setInputType(2)

    practice_scope_hint = u.label("", size=12, color=u.MUTED, margin_bottom=0)
    scope_inventory_labels = {
        title: u.label("", size=12, color=u.MUTED, margin_bottom=0)
        for title, _ in model.scope_items
    }
    scope_rows = [
        u.col(
            scope_switches[title],
            scope_inventory_labels[title],
            padding=8,
            margin_bottom=6,
            background_color=u.ENTRY_BACKGROUNDS[index % len(u.ENTRY_BACKGROUNDS)],
        )
        for index, (title, _) in enumerate(model.scope_items)
    ]
    practice_scope_card = entry_card_builder(
        u.label("3 · 假名范围（可多选）", size=15, bold=True),
        *scope_rows,
        u.label(
            "按当前字形统计作答记录；两种字形同时选时，同一假名只计一项。已加入的内容不会重复抽取。",
            size=12,
            color=u.MUTED,
        ),
        practice_scope_hint,
        index=2,
    )
    practice_scope_slot = u.col()
    practice_description = u.label("", size=12, color=u.MUTED, margin_bottom=0)
    practice_script_label = u.label("", size=15, bold=True)
    practice_script_hint = u.label("", size=12, color=u.MUTED, margin_bottom=0)
    practice_word_card = entry_card_builder(
        u.label("3 · 词汇组与作答范围", size=15, bold=True),
        practice_word_collection_picker,
        u.label("答题时提供的假名", size=13, bold=True),
        word_table_picker,
        u.label("部分：答案所需假名与干扰项。\n完整：从整张假名表中查找。", size=12, color=u.MUTED),
        u.label(
            "默认使用基础读音核对清单（AI 辅助核对）。\n开启下方选项可扩展到其他待审核词汇。",
            size=12,
            color=u.MUTED,
        ),
        research_switch,
        index=2,
    )
    practice_word_slot = u.col()
    practice_services = u.col()
    practice_start_button = u.button("开始练习", on_start, primary=True)
    practice_replace_slot = u.col()
    practice_count_summary = u.label("", size=13, color=u.GREEN, bold=True)
    practice_count_caption = u.label("本批记忆个数", size=13, bold=True)
    practice_count_hint = u.label(
        "记忆个数按不同假名计算，题目可以更多；每日不限新增。",
        size=12,
        color=u.MUTED,
        margin_bottom=0,
    )

    binding = PracticeSetupPageBinding(
        kind_picker=kind_picker,
        mixed_kind_switches=mixed_kind_switches,
        practice_kinds_slot=practice_kinds_slot,
        practice_mode_hint=practice_mode_hint,
        rounds_input=rounds_input,
        schedule_picker=schedule_picker,
        rounds_slot=rounds_slot,
        schedule_hint=schedule_hint,
        script_picker=script_picker,
        word_table_picker=word_table_picker,
        practice_word_collection_picker=practice_word_collection_picker,
        research_switch=research_switch,
        scope_switches=scope_switches,
        scope_inventory_labels=scope_inventory_labels,
        batch_picker=batch_picker,
        batch_hint=batch_hint,
        count_picker=count_picker,
        custom_count_input=custom_count_input,
        custom_count_slot=custom_count_slot,
        practice_scope_card=practice_scope_card,
        practice_scope_slot=practice_scope_slot,
        practice_scope_hint=practice_scope_hint,
        practice_description=practice_description,
        practice_script_label=practice_script_label,
        practice_script_hint=practice_script_hint,
        practice_word_card=practice_word_card,
        practice_word_slot=practice_word_slot,
        practice_services=practice_services,
        practice_start_button=practice_start_button,
        practice_count_summary=practice_count_summary,
        practice_count_caption=practice_count_caption,
        practice_count_hint=practice_count_hint,
        practice_replace_slot=practice_replace_slot,
        preferences=preferences,
        temporary=model.temporary,
    )
    children = (
        practice_start_button,
        practice_replace_slot,
        practice_count_summary,
        practice_services,
        *([note_builder(model.temporary_note)] if model.temporary else []),
        entry_card_builder(
            u.label("1 · 练习方式", size=15, bold=True),
            kind_picker,
            practice_description,
            practice_mode_hint,
            practice_kinds_slot,
            *(
                []
                if model.temporary
                else [u.button(model.kana_depth_button, on_orientation, compact=True)]
            ),
        ),
        entry_card_builder(practice_script_label, script_picker, practice_script_hint, index=1),
        practice_scope_slot,
        practice_word_slot,
        entry_card_builder(
            u.label("4 · 本批内容与数量", size=15, bold=True),
            schedule_picker,
            schedule_hint,
            batch_picker,
            batch_hint,
            practice_count_caption,
            count_picker,
            custom_count_slot,
            rounds_slot,
            practice_count_hint,
            index=0,
        ),
    )
    return PracticeSetupPageHandles(binding=binding, children=children)


def build_practice_replace_card(
    model: PracticeReplaceCardModel,
    *,
    note_builder: Callable[[str], Any],
    entry_card_builder: Callable[..., Any],
    on_resume: Callable[..., Any],
    on_replace: Callable[..., Any],
) -> Any:
    return entry_card_builder(
        u.label(model.title, bold=True),
        note_builder(model.note),
        u.button(model.resume_text, on_resume),
        u.button(model.replace_text, on_replace),
    )


def apply_practice_refresh(
    binding: PracticeSetupPageBinding,
    model: PracticeRefreshViewModel,
    *,
    on_enable_mixed: Callable[..., Any],
    on_open_settings: Callable[..., Any],
    model_controls_builder: Callable[..., Any],
) -> None:
    binding.schedule_hint.text = u.wrapped(model.schedule_hint)
    if not model.show_rounds:
        binding.rounds_slot.clear()
    elif not binding.rounds_slot.children:
        binding.rounds_slot.add(u.label("每种题型重复轮数", size=13, bold=True), binding.rounds_input)
    if model.show_custom_count and not binding.custom_count_slot.children:
        binding.custom_count_slot.add(binding.custom_count_input)
    elif not model.show_custom_count and binding.custom_count_slot.children:
        binding.custom_count_slot.clear()

    binding.batch_hint.text = u.wrapped(model.batch_hint)
    binding.practice_start_button.text = model.start_text
    binding.practice_description.text = u.wrapped(model.description)
    binding.practice_mode_hint.clear()
    if model.show_single_kind_hint:
        binding.practice_mode_hint.add(
            u.label("当前仅启用 1 种题型，整批会使用同一种提问方式。", size=12, color=u.MUTED),
            u.button("启用综合题型", on_enable_mixed),
        )
    binding.practice_script_label.text = model.script_label
    binding.practice_script_hint.text = u.wrapped(model.script_hint)

    wanted_controls = [binding.mixed_kind_switches[item] for item in model.wanted_mixed_kinds]
    if list(binding.practice_kinds_slot.children) != wanted_controls:
        binding.practice_kinds_slot.clear()
        binding.practice_kinds_slot.add(*wanted_controls)

    binding.practice_count_caption.text = model.count_caption
    binding.practice_count_hint.text = u.wrapped(model.count_hint)
    binding.practice_scope_hint.text = u.wrapped(model.scope_hint)
    for title, text in model.scope_inventory_texts.items():
        binding.scope_inventory_labels[title].text = u.wrapped(text)

    if model.show_scope and not binding.practice_scope_slot.children:
        binding.practice_scope_slot.add(binding.practice_scope_card)
    elif not model.show_scope and binding.practice_scope_slot.children:
        binding.practice_scope_slot.clear()

    if model.show_word and not binding.practice_word_slot.children:
        binding.practice_word_slot.add(binding.practice_word_card)
    elif not model.show_word and binding.practice_word_slot.children:
        binding.practice_word_slot.clear()

    services: list[Any] = [u.label(text, size=12, color=u.MUTED) for text in model.service_messages_before_audio]
    if model.needs_audio:
        services.append(u.label("日语声音：" + ("已就绪" if model.audio_ready else "未就绪"), size=12, color=u.MUTED))
        if not model.audio_ready:
            services.append(u.button("准备日语声音", on_open_settings))
    if model.needs_handwriting:
        services.append(model_controls_builder(compact=True))
    services.extend(u.label(text, size=12, color=u.MUTED) for text in model.service_messages_after_model)

    binding.practice_count_summary.text = (
        model.count_summary if model.count_summary.startswith("题量暂无法计算：") else u.wrapped(model.count_summary)
    )
    binding.practice_services.clear()
    binding.practice_services.add(*services)
    binding.practice_start_button.enabled = model.start_enabled
