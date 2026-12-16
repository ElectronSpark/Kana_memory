"""Pure widget builders for AI tutoring screens (design 13 C4, S7.4).

Holds no reference to app, store or services: accepts only frozen display
models, prebuilt slot widgets, and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from kanamemory.answer_feedback import build_answer_feedback
from kanamemory.typography import configure_study_ranges
import kanamemory.ui_components as u

from ..model import (
    TutorBackgroundGlossModel,
    TutorCenterModel,
    TutorChatModel,
    TutorFeedbackModel,
    TutorLoadingModel,
    TutorMessageModel,
    TutorProfileModel,
    TutorReorderModel,
    TutorWaitModel,
)


def build_center_page(
    model: TutorCenterModel,
    *,
    on_continue: Callable[[Any], Any],
    on_ask: Callable[[], Any],
    on_resume_chat: Callable[[], Any],
    on_profile: Callable[[Any], Any],
    on_settings: Callable[[Any], Any],
) -> list[Any]:
    return [
        u.label("结合已学内容和刚才的作答，选择下一步练习。", size=14, color=u.MUTED),
        u.button(model.primary_caption, on_continue, primary=True),
        u.button("问 AI", lambda w: on_ask()),
        *(
            [u.button("继续上次提问", lambda w: on_resume_chat())]
            if model.show_resume_chat
            else []
        ),
        u.button("当前学习画像", on_profile, compact=True),
        u.label("补充训练会小幅影响相关项目的复习间隔。", size=12, color=u.MUTED),
        u.button("AI 服务", on_settings, compact=True),
    ]


def build_wait_page(
    model: TutorWaitModel,
    *,
    on_continue: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> list[Any]:
    return [
        u.label(model.message, size=15),
        u.button("检查并继续", on_continue, primary=True),
        u.button("返回 AI 助手", on_back),
    ]


def build_empty_wait_page(*, on_back: Callable[[Any], Any]) -> list[Any]:
    return [
        u.label("先完成一些独立学习，或调整练习题型后继续。", size=15),
        u.button("返回 AI 助手", on_back, primary=True),
    ]


def build_background_gloss_label(model: TutorBackgroundGlossModel):
    note = u.label(model.text, size=13, color=u.MUTED)
    configure_study_ranges(note, list(model.study_ranges))
    return note


def build_reorder_controls(
    model: TutorReorderModel,
    *,
    on_add_part: Callable[[int], Any],
    on_delete_part: Callable[[], Any],
    on_submit: Callable[[str], Any],
) -> list[Any]:
    widgets: list[Any] = [
        u.label(model.composed_text, size=20, text_role="study" if model.has_used or model.remaining is not None else "ui")
    ]
    for option in model.options:
        button = u.button(
            option.caption,
            lambda w, idx=option.index: on_add_part(idx),
            multiline=True,
            text_role="study",
        )
        button.enabled = option.enabled
        widgets.append(button)
    undo = u.button("撤回末项", lambda w: on_delete_part(), compact=True)
    undo.enabled = model.has_used
    caption = f"提交（还差 {model.remaining} 块）" if model.remaining else "提交"
    if model.undo_notice:
        caption = model.undo_notice
    allowed = not model.remaining and not model.undo_notice
    submit = u.button(caption, lambda w: on_submit(model.submit_text) if allowed else None, primary=True)
    submit.enabled = allowed
    widgets.extend([undo, submit])
    return widgets


def build_unavailable_input_controls(
    *,
    on_skip: Callable[[], Any],
    on_settings: Callable[[Any], Any],
) -> list[Any]:
    return [
        u.label("这道旧题需要额外的日文输入。可换题，草稿保留且不计错。", size=13, color=u.MUTED),
        u.button("换一道题", lambda w: on_skip(), primary=True),
        u.button("作答设置", on_settings, compact=True),
    ]


def build_feedback_page(
    model: TutorFeedbackModel,
    *,
    answer_widget: Any,
    near_miss_widget: Any,
    on_play_answer: Callable[[Any], Any],
    on_ask: Callable[[], Any],
    on_detail: Callable[[], Any],
    on_finish: Callable[[], Any],
) -> list[Any]:
    children: list[Any] = [
        build_answer_feedback(model.result),
        u.row(answer_widget, u.speaker_button(on_play_answer, "朗读答案对应的日语"))
        if model.has_answer_audio
        else answer_widget,
    ]
    if model.wrong_answer_line:
        children.append(u.label(model.wrong_answer_line, size=12, color=u.MUTED))
    if model.practice_hint and near_miss_widget is None and not model.known_wrong_text:
        children.append(u.label(model.practice_hint, size=13, color=u.MUTED))
    if model.known_wrong_text:
        children.append(u.label(model.known_wrong_text, size=15))
    if near_miss_widget is not None:
        children.append(near_miss_widget)
    if model.explanation_text:
        children.append(u.label(model.explanation_text, size=15))
    actions: list[Any] = [u.button("问 AI", lambda w: on_ask(), compact=True, flex=1)]
    if model.has_detail_item:
        actions.append(u.button("详细", lambda w: on_detail(), compact=True, flex=1))
    children.extend(u.practice_footer(u.row(*actions), u.button("下一题", lambda w: on_finish(), primary=True)))
    return children


def build_message_nodes(messages: tuple[TutorMessageModel, ...]) -> list[Any]:
    nodes: list[Any] = []
    for message in messages:
        node = u.label(
            message.text,
            size=15 if message.is_assistant else 13,
            color=u.INK if message.is_assistant else u.MUTED,
        )
        node._feedback_fragment = deepcopy(message.feedback_fragment)
        nodes.append(node)
    return nodes


@dataclass(frozen=True)
class TutorChatControls:
    chat_input: Any
    chat_status: Any
    suggestions_box: Any
    history_box: Any
    history_toggle: Any


def build_chat_page(
    model: TutorChatModel,
    *,
    on_change: Callable[[Any], Any],
    on_send: Callable[[Any], Any],
    on_diagnostic: Callable[[Any], Any],
    on_continue_after: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
    on_toggle_history: Callable[[Any], Any],
) -> tuple[list[Any], TutorChatControls]:
    chat_input = u.toga.MultilineTextInput(
        value=model.initial_draft,
        placeholder="例如：为什么这里不能用另一个选项？",
        on_change=on_change,
        style=u.Pack(height=96, margin_bottom=8),
    )
    history = build_message_nodes(model.latest_messages)
    if not history and model.empty_history_hint:
        history.append(u.label(model.empty_history_hint, size=14, color=u.MUTED))
    chat_status = u.label(model.initial_status, size=12, color=u.MUTED)
    children: list[Any] = [
        chat_input,
        u.button("发送", on_send, primary=not model.finished),
        chat_status,
    ]
    if model.show_diagnostic_button:
        children.append(u.button("检查掌握情况", on_diagnostic, compact=True))
    children.extend(history)
    suggestions_box = u.col()
    children.append(suggestions_box)
    if model.finished:
        children.append(u.button("继续练习", on_continue_after, primary=True))
    else:
        children.append(u.button(model.back_caption, on_back, compact=True))
    history_box = u.col()
    history_toggle = None
    if model.has_previous_history:
        history_toggle = u.button("之前的对话", on_toggle_history, compact=True, multiline=True)
        children.extend([history_toggle, history_box])
    return children, TutorChatControls(
        chat_input=chat_input,
        chat_status=chat_status,
        suggestions_box=suggestions_box,
        history_box=history_box,
        history_toggle=history_toggle,
    )


def build_review_panel(summary, *, prompt, answer, focus_caption, on_focus, on_ask):
    """A voluntary recall of an already answered question has no grading callback."""
    children = [u.label(summary, size=14), u.button("填入问题 · 请 AI 分析", on_ask, compact=True)]
    if focus_caption:
        children.extend([
            u.label("从下一轮起，同组到期题会参考近期表现排序。其他反复出错的题也会适当前移，不增加题量。",
                    size=12, color=u.MUTED),
            u.button(focus_caption, on_focus, compact=True, multiline=True),
        ])
    if answer:
        recall = u.col()
        def reveal(widget):
            recall.clear()
            recall.add(u.label(answer, size=19, text_role="study"))
        def test(widget):
            recall.clear()
            recall.add(u.label(prompt or "回想刚才这道题的答案。", size=18,
                               text_role="study" if prompt else "ui"),
                       u.button("核对参考答案", reveal, compact=True))
        children.extend([u.button("原题自测 · 不计分", test, compact=True), recall])
    return children


def build_suggestion_button(text: str, on_use: Callable[[str], Any]):
    return u.button(text, lambda w, value=text: on_use(value), compact=True, multiline=True)


def build_loading_page(
    model: TutorLoadingModel,
    *,
    on_cancel: Callable[[Any], Any],
    on_local: Callable[[Any], Any],
) -> tuple[list[Any], Any]:
    loading_status = u.label(model.status_text, size=15)
    children: list[Any] = [loading_status, u.button("取消", on_cancel, compact=True)]
    if model.show_local_button:
        children.append(u.button("先做本地题", on_local, primary=True))
    return children, loading_status


def build_profile_page(
    model: TutorProfileModel,
    *,
    on_correct_note: Callable[[str, str], Any],
    on_retract_evidence: Callable[[str], Any],
    on_back: Callable[[Any], Any],
) -> list[Any]:
    children: list[Any] = [
        u.label("画像只用于辅导；可以纠正其中不符合当前情况的描述。", size=13, color=u.MUTED)
    ]
    for note in model.notes:
        field = u.toga.MultilineTextInput(
            value=note.text,
            style=u.Pack(height=max(96, round(80 * u.font_scale())), margin_bottom=4),
        )
        field._feedback_fragment = deepcopy(note.feedback_fragment)
        children.extend([
            u.label(note.source_label, size=12, color=u.MUTED),
            field,
            u.row(
                u.button(
                    "保存纠正",
                    lambda w, cid=note.claim_id, editor=field: on_correct_note(cid, editor.value),
                    compact=True,
                    flex=1,
                    multiline=True,
                ),
                u.button(
                    "移除",
                    lambda w, cid=note.claim_id: on_correct_note(cid, ""),
                    compact=True,
                    flex=1,
                    multiline=True,
                ),
            ),
        ])
    if not model.notes:
        children.append(u.label("目前没有长期描述。", size=14))
    for target in model.targets:
        children.append(u.label(target.header, size=15))
        for pattern in target.patterns:
            node = u.col(
                u.label(pattern.title, size=14),
                u.label(pattern.subtitle, size=12, color=u.MUTED),
            )
            node._feedback_fragment = deepcopy(pattern.feedback_fragment)
            children.append(node)
        for event in target.events:
            node = u.label(event.text, size=13)
            node._feedback_fragment = deepcopy(event.feedback_fragment)
            children.extend([
                node,
                u.button(
                    "这条错误记录不适用",
                    lambda w, eid=event.event_id: on_retract_evidence(eid),
                    compact=True,
                ),
            ])
    children.append(u.button("返回练习", on_back))
    return children
