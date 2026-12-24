"""Pure widget builders for practice/settings hubs, learning settings, data & prompt settings (Design 13 C4, S7.7a)."""
from __future__ import annotations

from collections.abc import Callable, Mapping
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


def _last_exit_panel(selected, save):
    panel = u.col()
    tips = {
        "有事先停": "下次可从首页继续学习。",
        "想休息一下": "可以先休息，记录原因不会改变复习安排。",
        "看不懂怎么答": "下次遇到不熟悉的操作，可先展开「怎么答」。",
        "内容太难": "可以先回看讲解，再继续练习。",
        "输入不方便": "可在本页开启「课程练习免键入（试用）」。",
    }

    def draw(opened=False):
        panel.clear()

        def choose(widget, value):
            nonlocal selected
            if widget in panel.children and save(value):
                selected = value
                draw()

        def toggle(widget):
            if widget in panel.children:
                draw(not opened)

        caption = f"上次离开 · {selected}（可改）" if selected else "上次为什么离开学习？（可选）"
        panel.add(u.button("收起离开原因" if opened else caption, toggle, compact=True))
        if opened:
            panel.add(u.label("只保留本轮最近一次主动离开的选择。换轮后清空，不影响评分。", size=13, color=u.MUTED))
            for value in tips:
                panel.add(u.button(value, lambda w, v=value: choose(w, v), compact=True))
            if selected:
                panel.add(u.button("清除离开原因", lambda w: choose(w, None), compact=True))
        elif selected in tips:
            panel.add(u.label(tips[selected], size=13, color=u.MUTED))

    draw()
    return panel


def _baseline_panel(saved, candidate, update, paired="", *, archived=False, extras=None, saved_text=None):
    panel = u.col()

    def draw(text, *, complete=False):
        panel.clear()
        if text:
            panel.add(u.label(text, size=14))
        if text or candidate:
            label = "清除已存对照" if text else "保存本轮关闭分组的对照"
            if complete:
                tip = "两组数据已保存，换轮后仍可查看。清除会同时移除两组。"
            elif text:
                tip = "分组数据尚未保存。" if paired else "下一轮开启分组后，回到这里看两轮对照。"
            else:
                tip = "保存后，下一轮只改分组开关，其他练习设置保持一致。"
            note = u.label(f"{tip}保存的数字及所选离开原因会随学习记录备份。", size=12, color=u.MUTED)
            timing = exit_reason = None
            if not complete and (not text or paired) and extras:
                has_timing, has_reason = extras.get(bool(text), (False, False))
                if has_timing:
                    timing = u.switch("同时保存可核对的用时", value=False)
                    panel.add(timing)
                if has_reason:
                    exit_reason = u.switch("同时保存所选离开原因", value=False)
                    panel.add(exit_reason)

            def choices():
                selected = {}
                if timing and timing.value:
                    selected["save_timing"] = True
                if exit_reason and exit_reason.value:
                    selected["save_exit"] = True
                return selected

            def save_pair(widget):
                if widget not in panel.children:
                    return
                if update(True, include_trial=True, **choices()):
                    draw(saved_text() if saved_text else paired, complete=True)
                else:
                    note.text = "未更改对照，请重新打开设置后再试。"

            def change(widget):
                if widget not in panel.children:
                    return
                if update(not text, **choices()):
                    draw("" if text else saved_text() if saved_text else candidate)
                else:
                    note.text = "未更改对照，请重新打开设置后再试。"

            panel.add(note)
            if text and paired and not complete:
                panel.add(u.button("保存分组结果与对照", save_pair, compact=True, multiline=True, height=48))
            panel.add(u.button(label, change, compact=True, multiline=True, height=48))
        else:
            panel.add(u.label("已清除对照。", size=13))

    draw(saved, complete=archived)
    return panel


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
    spelling_picker: tuple[str, Mapping[str, str]] | None = None,
    on_spelling_mode: Callable[[str], Any] | None = None,
    on_toggle_operation_groups: Callable[[bool], Any] | None = None,
    saved_baseline: str = "",
    candidate_baseline: str = "",
    paired_baseline: str = "",
    archived_baseline: bool = False,
    on_baseline: Callable[..., bool] | None = None,
    baseline_extras: Mapping[bool, tuple[bool, bool]] | None = None,
    baseline_saved_text: Callable[[], str] | None = None,
    on_change_word_intake: Callable[[str], Any] | None = None,
    short_intake: bool | None = None,
    on_short_intake: Callable[[bool], bool] | None = None,
    on_toggle_grammar_first: Callable[[bool], Any] | None = None,
    listen_read: bool = False,
    on_listen_read: Callable[[bool], Any] | None = None,
    on_toggle_non_typing: Callable[[bool], Any] | None = None,
    exit_reason: str | None = None,
    on_exit_reason: Callable[[str | None], bool] | None = None,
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
    if on_spelling_mode is not None and spelling_picker:
        current, modes = spelling_picker
        values = {label: key for key, label in modes.items()}
        picker = u.selection(items=list(values), value=modes[current])
        picker.on_change = lambda w: on_spelling_mode(values[w.value]) if w.value in values else None
        input_controls += (u.label("单词拼写与受控造句填空的默认输入方式", bold=True), picker)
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
        if model.operation_comparison or saved_baseline:
            details = u.col()
            baseline = (_baseline_panel(saved_baseline, candidate_baseline, on_baseline, paired_baseline,
                                        archived=archived_baseline, extras=baseline_extras,
                                        saved_text=baseline_saved_text)
                        if on_baseline and (saved_baseline or candidate_baseline) else None)
            caption = "本轮操作切换" if model.operation_comparison else "已存操作对照"

            def toggle_comparison(widget):
                if details.children:
                    details.clear()
                    widget.text = caption
                else:
                    details.add(*(u.label(line, size=14) for line in model.operation_comparison),
                                u.label("只看本轮连续完成的普通到期复习。从选择改为打字，算切换一次。"
                                        "续答不计，中断前后分开算。换轮后清空未保存的统计。题目难度可能不同。",
                                        size=12, color=u.MUTED))
                    if baseline is not None:
                        details.add(baseline)
                    widget.text = "收起本轮统计"

            operation_groups += (u.button(caption, toggle_comparison, compact=True), details)
    recommendation_controls = ()
    if on_toggle_grammar_first is not None:
        recommendation_controls = (
            u.switch("新学优先推荐语法（试用）", value=model.grammar_first,
                     on_change=lambda w: on_toggle_grammar_first(w.value is True)),
            u.label("优先推荐现在能练的语法。关闭后按原路线推荐，已选课程和复习比例保持不变。",
                    size=12, color=u.MUTED),
        )
    if on_listen_read is not None:
        recommendation_controls += (
            u.switch("听读调度（试用）", value=listen_read, on_change=lambda w: on_listen_read(w.value is True)),
            u.label("下轮起分散同词练习，优先检查薄弱方向。保留原复习日期和进度。", size=12, color=u.MUTED),
        )
    intake_controls = ()
    if model.word_intake_picker is not None and on_change_word_intake is not None:
        picker = model.word_intake_picker
        intake_controls = (
            u.label(picker.heading, bold=True),
            u.selection(items=list(picker.items), value=picker.selected,
                        on_change=lambda w: on_change_word_intake(w.value)),
            u.label("按过去 7 天里实际学习的题量调整同时初学的新词数。到期复习多时会少开新词，不限制每天学几个。",
                    size=12, color=u.MUTED),
        )
        if short_intake is not None and on_short_intake is not None:
            local = u.col()

            def show_override(enabled):
                def change(w):
                    if w in local.children and on_short_intake(enabled):
                        show_override(not enabled)

                local.clear()
                if enabled:
                    local.add(u.label("本轮用「时间紧」，尽量只让约 2 个新词同时处于初学阶段。"
                                      "下一轮恢复上方设置。", size=13, color=u.MUTED))
                local.add(u.button("本轮恢复上方设置" if enabled else "仅本轮用「时间紧」", change, compact=True))

            show_override(short_intake)
            intake_controls = (*intake_controls, local)
    children = (
        heading_builder("学习题型"),
        *input_controls,
        *controls,
        system_input,
        *operation_groups,
        *((_last_exit_panel(exit_reason, on_exit_reason),) if on_exit_reason else ()),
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


def interaction_controls(*, dual_choices, verdict_touch, on_change):
    """Render preferences without binding the device or a learning session to the view."""
    def option(name, title, initial):
        return u.switch(title, value=initial, on_change=lambda widget: on_change(name, bool(widget.value)))

    return (
        u.label("单手作答", size=17, bold=True),
        option("dual_choices", "四选一使用双列", dual_choices),
        u.label("默认竖排。更改后，重新打开同一道四选一也会用新布局。其他单选始终竖排。", size=13, color=u.MUTED),
        option("verdict_touch", "答对、答错时提供触感", verdict_touch),
        u.label("Android 11 及以上跟随系统触感设置。提示、未评分和返回结果页时不振动。", size=13, color=u.MUTED),
    )
