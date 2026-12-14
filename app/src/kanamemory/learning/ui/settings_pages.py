"""Pure widget builders for practice/settings hubs, learning settings, data & prompt settings (Design 13 C4, S7.7a)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    LearningSettingsPageModel,
    PromptSettingsPageModel,
    SettingsHubPageModel,
)


@dataclass
class LearningSettingsHandles:
    children: tuple[Any, ...]
    group_switches: dict[str, Any]
    system_input: Any
    word_size_picker: Any
    grammar_size_picker: Any
    learning_steps_picker: Any = None


@dataclass
class PromptSettingsHandles:
    children: tuple[Any, ...]
    kana_switch: Any
    number_switch: Any


def build_practice_hub_page(
    *,
    on_kana_setup: Callable[[Any], Any],
    on_word_drill: Callable[[Any], Any],
    on_romaji_tool: Callable[[Any], Any],
    on_continue_learning: Callable[[Any], Any],
    on_ai_center: Callable[[Any], Any],
    on_learning_settings: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.button("假名专项", on_kana_setup, primary=True),
        u.button("单词拼写", on_word_drill),
        u.button("罗马音转假名", on_romaji_tool),
        u.button("课程学习", on_continue_learning),
        u.button("AI 练习与语料", on_ai_center),
        u.button("题型与学习安排", on_learning_settings),
    )


def build_learning_settings_page(
    model: LearningSettingsPageModel,
    *,
    heading_builder: Callable[[str], Any],
    on_change_kinds: Callable[[Any], Any],
    on_toggle_system_input: Callable[[bool], Any],
    on_change_batch_sizes: Callable[[Any], Any],
    on_continue: Callable[[Any], Any],
    on_add_content: Callable[[Any], Any],
    on_kana_setup: Callable[[Any], Any],
    on_orientation: Callable[[Any], Any],
    on_change_learning_steps: Callable[[Any], Any] | None = None,
    on_toggle_operation_groups: Callable[[bool], Any] | None = None,
    on_change_word_intake: Callable[[str], Any] | None = None,
    on_toggle_grammar_first: Callable[[bool], Any] | None = None,
    on_toggle_non_typing: Callable[[bool], Any] | None = None,
) -> LearningSettingsHandles:
    group_switches: dict[str, Any] = {}
    controls: list[Any] = []
    for group in model.groups:
        control = u.switch(group.title, value=group.enabled, on_change=on_change_kinds)
        group_switches[group.title] = control
        controls.append(control)
        if group.member_summary:
            controls.append(u.label(group.member_summary, size=13, color=u.MUTED))

    input_controls = ()
    if on_toggle_non_typing is not None:
        input_controls = (
            u.switch("课程练习免键入（试用）", value=model.non_typing_only,
                     on_change=lambda w: on_toggle_non_typing(w.value)),
            u.label("主线课程保留点选和重排。需要键入的待答题和草稿会暂存，关闭后可以继续。"
                    "不影响假名专项。", size=12, color=u.MUTED),
        )
    system_input = u.switch(
        "使用系统日文键盘（可选）",
        value=model.system_japanese,
        on_change=lambda w: on_toggle_system_input(w.value is True),
    )
    word_picker = u.selection(
        items=list(model.word_picker.items),
        value=model.word_picker.selected,
        on_change=on_change_batch_sizes,
    )
    grammar_picker = u.selection(
        items=list(model.grammar_picker.items),
        value=model.grammar_picker.selected,
        on_change=on_change_batch_sizes,
    )
    steps_picker = None
    steps_controls: list[Any] = []
    if model.learning_steps_picker is not None and on_change_learning_steps is not None:
        steps_picker = u.selection(
            items=list(model.learning_steps_picker.items),
            value=model.learning_steps_picker.selected,
            on_change=on_change_learning_steps,
        )
        steps_controls = [
            u.label(model.learning_steps_picker.heading, bold=True),
            steps_picker,
            u.label(
                "新内容在当天通过普通评分题按以上步骤巩固，毕业后自动转入 FSRS 长期复习；已熟练内容点「很简单」即可直接毕业。",
                size=12,
                color=u.MUTED,
            ),
        ]
    operation_groups = ()
    if on_toggle_operation_groups is not None:
        operation_groups = (
            u.switch("相同操作连续练习（试用）", value=model.group_course_operations,
                     on_change=lambda w: on_toggle_operation_groups(w.value)),
            u.label("主线有多道相近的普通到期复习时，会尽量用相同操作练不同内容。", size=12, color=u.MUTED),
        )
        if model.operation_comparison:
            details = u.col()

            def toggle_comparison(widget):
                if details.children:
                    details.clear()
                    widget.text = "本轮操作切换"
                else:
                    details.add(*(u.label(line, size=14) for line in model.operation_comparison),
                                u.label("只看本轮连续完成的普通到期复习。从选择改为打字，算切换一次。"
                                        "续答不计，中断前后分开算，换轮后清空。题目难度可能不同。", size=12, color=u.MUTED))
                    widget.text = "收起本轮统计"

            operation_groups += (u.button("本轮操作切换", toggle_comparison, compact=True), details)
    recommendation_controls = ()
    if on_toggle_grammar_first is not None:
        recommendation_controls = (
            u.switch("新学优先推荐语法（试用）", value=model.grammar_first,
                     on_change=lambda w: on_toggle_grammar_first(w.value is True)),
            u.label("优先推荐现在能练的语法。关闭后按原路线推荐，已选课程和复习比例保持不变。",
                    size=12, color=u.MUTED),
        )
    intake_controls = ()
    if model.word_intake_picker is not None and on_change_word_intake is not None:
        picker = model.word_intake_picker
        intake_controls = (
            u.label(picker.heading, bold=True),
            u.selection(items=list(picker.items), value=picker.selected,
                        on_change=lambda w: on_change_word_intake(w.value)),
            u.label("在继续学习里分次引入新词，到期复习多时少开新词。只想复习可选「加练已学内容」。",
                    size=12, color=u.MUTED),
        )
    children = (
        heading_builder("学习题型"),
        *input_controls,
        *controls,
        system_input,
        *operation_groups,
        *recommendation_controls,
        *intake_controls,
        u.label(model.word_picker.heading, bold=True),
        word_picker,
        u.label(model.grammar_picker.heading, bold=True),
        grammar_picker,
        *steps_controls,
        u.button("继续学习", on_continue, primary=True),
        u.button("加入新内容", on_add_content),
        u.button("假名练习设置", on_kana_setup),
        u.button(model.orientation_title, on_orientation),
    )
    return LearningSettingsHandles(
        children=children,
        group_switches=group_switches,
        system_input=system_input,
        word_size_picker=word_picker,
        grammar_size_picker=grammar_picker,
        learning_steps_picker=steps_picker,
    )


def build_settings_hub_page(
    model: SettingsHubPageModel,
    *,
    on_learning_settings: Callable[[Any], Any],
    on_prompt_settings: Callable[[Any], Any],
    on_voice_settings: Callable[[Any], Any],
    on_learning_data: Callable[[Any], Any],
    on_content_libraries: Callable[[Any], Any],
    on_feedback_manager: Callable[[Any], Any],
    on_ai_service: Callable[[Any], Any],
    on_notices: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.button("练习方式", on_learning_settings),
        u.button("显示", on_prompt_settings),
        u.button("语音与手写", on_voice_settings),
        u.button("学习数据", on_learning_data),
        u.button("内容库", on_content_libraries),
        u.button("反馈记录", on_feedback_manager),
        u.button("AI 服务", on_ai_service),
        u.button("关于与资料", on_notices),
        u.label("本地学习可离线使用。", size=12, color=u.MUTED),
        u.label(f"版本 {model.version}（build {model.build_number}）", size=12, color=u.MUTED),
    )


def build_learning_data_page(
    *,
    on_learning_records: Callable[[Any], Any],
    on_progress: Callable[[Any], Any],
    on_export_backup: Callable[[Any], Any],
    on_import_backup: Callable[[Any], Any],
    on_convert_legacy: Callable[[Any], Any],
    on_export_previous: Callable[[Any], Any],
    on_delete_data: Callable[[Any], Any],
    on_manage_records: Callable[[Any], Any] | None = None,
) -> tuple[Any, ...]:
    items: list[Any] = []
    if on_manage_records is not None:
        items.append(u.button("管理学习记录（范围导出 / 清理历史）", on_manage_records, primary=True))
    items.extend(
        [
            u.button("课程学习记录", on_learning_records),
            u.button("假名学习记录", on_progress),
            u.button("导出学习备份", on_export_backup),
            u.button("从文件恢复", on_import_backup),
            u.button("转换旧版学习记录", on_convert_legacy),
            u.button("导出恢复前备份", on_export_previous),
            u.button("删除学习数据", on_delete_data, color="#A62A37"),
        ]
    )
    return tuple(items)


def build_prompt_settings_page(
    model: PromptSettingsPageModel,
    *,
    on_change: Callable[[Any], Any],
    on_open_pitch_settings: Callable[[Any], Any],
) -> PromptSettingsHandles:
    kana_switch = u.switch("日文假名注音", value=model.furigana, on_change=on_change)
    number_switch = u.switch("日文数字调号", value=model.number, on_change=on_change)
    children = (
        kana_switch,
        number_switch,
        u.label("用于例句和安全题干；读音题自动隐藏。", size=12, color=u.MUTED),
        u.button("词条音高线与调号", on_open_pitch_settings),
    )
    return PromptSettingsHandles(children=children, kana_switch=kana_switch, number_switch=number_switch)
