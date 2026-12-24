"""Pure C4 widget builders for AI question preview & standalone practice screens (Design 13 S7.5b).

Holds no reference to app, store, or services: accepts only frozen display
models, prebuilt slot widgets, and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from kanamemory.answer_feedback import build_answer_feedback
from kanamemory.answer_result_ui import entered_answer_row
from kanamemory.question_instruction_ui import instruction_widgets, question_answer_space
import kanamemory.ui_components as u

from ..model import (
    AIFeedbackPageModel,
    AIPracticeDonePageModel,
    AIQuestionPageModel,
    AIQuestionPreviewPageModel,
)


@dataclass(frozen=True)
class AIQuestionWidgets:
    children: tuple[Any, ...]
    status_label: Any


def build_ai_question_preview_page(
    model: AIQuestionPreviewPageModel,
    *,
    on_accept: Callable[[Any], Any],
    on_discard: Callable[[Any], Any],
) -> tuple[Any, ...]:
    heading = u.label(f"已生成 {model.question_count} 题", size=20, bold=True)
    # The full candidate is maintenance evidence only; the visible preview
    # intentionally avoids solutions or question text before retrieval.
    heading._feedback_fragment = deepcopy(model.feedback_fragment)
    return (
        heading,
        u.label("开始后追加到已有 AI 练习，未完成题目和草稿会保留。", size=13, color=u.MUTED),
        u.button("开始练习", on_accept, primary=True),
        u.button("舍弃这一批", on_discard),
    )


def build_ai_practice_done_page(
    model: AIPracticeDonePageModel,
    *,
    on_generate_more: Callable[[Any], Any],
    on_leave: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.label(model.message),
        u.button("再生成一组", on_generate_more, primary=True),
        u.button("回到今日", on_leave),
    )


def build_ai_question_page(
    model: AIQuestionPageModel,
    *,
    prompt_block: Any,
    typed_controls: Sequence[Any],
    on_reveal: Callable[[], Any],
    on_tutor: Callable[[], Any],
    on_play_prompt: Callable[[], Any],
    on_submit_choice: Callable[[str], Any],
    on_submit_typed: Callable[[], Any],
) -> AIQuestionWidgets:
    # Give the action real row width. An empty flex filler can consume the
    # whole Android row while an intrinsic-width compact button collapses.
    actions: list[Any] = [
        u.button("显示答案", lambda _w: on_reveal(), compact=True, font_size=12, flex=1),
        u.button("问 AI", lambda _w: on_tutor(), compact=True, font_size=12, flex=1),
    ]
    if model.has_prompt_audio:
        actions.append(u.speaker_button(lambda _w: on_play_prompt(), "朗读题干"))

    prompt_block._feedback_fragment.update(
        {
            "kind": "ai_question",
            "question": deepcopy(model.question),
            "question_id": model.question_id,
            "draft": deepcopy(model.draft),
        }
    )
    children: list[Any] = [prompt_block]
    children.extend(instruction_widgets(u, model.question))
    children.append(u.row(*actions))
    if model.is_choice_mode:
        options = []
        for choice in model.choices:
            options.append(
                u.button(
                    choice.label,
                    lambda _w, answer=choice.label: on_submit_choice(answer),
                    multiline=True,
                    text_role=choice.text_role,
                )
            )
        u.choice_bank(options)
        children.extend(u.answer_space(*options))
        children.extend(options)
    else:
        submit = u.mark_native_answer(u.button("提交", lambda _w: on_submit_typed(), primary=True), advance="submit")
        children.extend(question_answer_space(u, model.question, submit))
        children.extend(typed_controls)
        children.append(submit)
    status_label = u.label("", size=12, color=u.MUTED)
    children.append(status_label)
    return AIQuestionWidgets(children=tuple(children), status_label=status_label)


def build_ai_feedback_page(
    model: AIFeedbackPageModel,
    *,
    answer_block: Any,
    order_translation_widgets: Sequence[Any],
    on_play_answer: Callable[[Any], Any],
    on_tutor: Callable[[], Any],
    on_detail: Callable[[], Any],
    on_finish: Callable[[], Any],
) -> tuple[Any, ...]:
    answer_block._feedback_fragment = {
        "kind": "ai_answer_result",
        "question": deepcopy(model.question),
        "result": deepcopy(model.result),
    }
    first = (
        u.row(answer_block, u.speaker_button(on_play_answer, "朗读答案对应的日语"))
        if model.has_answer_audio
        else answer_block
    )
    children: list[Any] = [build_answer_feedback(model.result), first]
    if model.entered_answer_text is not None:
        children.append(entered_answer_row(u, model.entered_answer_text, text_role=model.answer_text_role))
    if model.explanation_text is not None:
        children.append(u.label(model.explanation_text, size=15))
    children.extend(order_translation_widgets)
    actions: list[Any] = [u.button("问 AI", lambda _w: on_tutor(), compact=True, flex=1)]
    if model.has_detail_target:
        actions.append(u.button("详细", lambda _w: on_detail(), compact=True, flex=1))
    children.extend(u.practice_footer(u.row(*actions), u.button("下一题", lambda _w: on_finish(), primary=True)))
    return tuple(children)


def make_exit_confirm_dialog() -> Any:
    return u.toga.ConfirmDialog("返回首页？", "练习和已输入的答案已保存，可以稍后继续。")
