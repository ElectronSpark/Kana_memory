"""C4 pure page builders for retention center, check-only and diagnostic status/result pages.

Receives only immutable display models, pre-built widget blocks and callbacks;
never imports app, store or any service.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import kanamemory.answer_feedback as answer_feedback
import kanamemory.answer_result_ui as answer_result_ui
import kanamemory.ui_components as u

from ..model import (
    CenterMode,
    CheckDoneModel,
    CheckResultModel,
    DiagnosticResultModel,
    DiagnosticSummaryModel,
    DiagnosticWaitModel,
    RetentionCenterModel,
)


@dataclass(frozen=True)
class CenterCallbacks:
    on_continue_diagnostic: Callable[[str], None]
    on_continue_check: Callable[[str], None]
    on_open_scope: Callable[..., None]
    on_reentry_scope: Callable[[], None]
    on_dismiss_reentry: Callable[[], None]
    on_start_check: Callable[[str], None]
    on_restore_ai_plan: Callable[[str], None]
    on_open_scope_form: Callable[[str], None]
    on_open_settings: Callable[..., None]


def build_center_page(model: RetentionCenterModel, cb: CenterCallbacks) -> list:
    if model.mode is CenterMode.ACTIVE_DIAGNOSTIC and model.active_id:
        children = [
            u.button(
                "继续掌握检查",
                lambda w, eid=model.active_id: cb.on_continue_diagnostic(eid),
                primary=True,
            )
        ]
    elif model.mode is CenterMode.ACTIVE_CHECK and model.active_id:
        children = [
            u.label("检查已学内容，或先试做新内容再决定是否加入。", size=14),
            u.button(
                f"继续检查（剩 {model.active_remaining} 项）",
                lambda w, eid=model.active_id: cb.on_continue_check(eid),
                primary=True,
            ),
        ]
    else:
        if model.show_reentry:
            children = [
                u.label("隔了一段时间，可以先用几题找回节奏，也可直接继续原来的学习。", size=14),
                u.button("由浅到深检查", lambda w: cb.on_reentry_scope(), primary=True),
                u.button("继续原计划", lambda w: cb.on_dismiss_reentry(), compact=True),
            ]
        else:
            children = [u.label("检查已学内容，或先试做新内容再决定是否加入。", size=14)]
        if model.latest_diagnostic_id:
            children.append(
                u.button(
                    "上次掌握检查结果",
                    lambda w, eid=model.latest_diagnostic_id: cb.on_continue_diagnostic(eid),
                )
            )
        if model.latest_check_id:
            children.append(
                u.button(
                    "上次检查结果",
                    lambda w, eid=model.latest_check_id: cb.on_continue_check(eid),
                )
            )
        children.extend([
            u.button("试做 3 项新单词", lambda w: cb.on_start_check("word"), primary=True),
            u.button("试做 3 项新语法", lambda w: cb.on_start_check("grammar")),
        ])
        children.insert(0, u.button("检查已学内容", cb.on_open_scope, primary=True))
        if model.saved_ai_plan_id:
            children.append(
                u.button(
                    "上次 AI 检查建议",
                    lambda w, pid=model.saved_ai_plan_id: cb.on_restore_ai_plan(pid),
                    compact=True,
                )
            )
        if model.recent_forms:
            children.append(u.label("尚未开始的范围选择", size=13, color=u.MUTED))
            for form in model.recent_forms:
                children.append(
                    u.button(
                        form.title,
                        lambda w, fid=form.form_id: cb.on_open_scope_form(fid),
                        compact=True,
                    )
                )
    children.append(u.button("练习设置", cb.on_open_settings, compact=True))
    return children


def build_check_done_page(
    model: CheckDoneModel,
    *,
    on_open_detail: Callable[[str], None],
    on_retry: Callable[..., None],
    on_home: Callable[..., None],
) -> list:
    children = [u.label(model.summary_text, size=15)]
    for item in model.items:
        children.append(
            u.button(
                item.button_label,
                lambda w, cid=item.content_id: on_open_detail(cid),
                multiline=True,
            )
        )
    children.extend([
        u.button("再试一组", on_retry, primary=True),
        u.button("回到今日", on_home),
    ])
    return children


def build_check_wait_page(
    *,
    on_settings: Callable[..., None],
    on_back: Callable[..., None],
) -> list:
    return [
        u.label("剩余内容或题型暂不可用，原题和草稿会保留。"),
        u.button("练习设置", on_settings),
        u.button("返回", on_back),
    ]


def build_check_result_page(
    model: CheckResultModel,
    *,
    answer_widget,
    near_widget,
    on_speak: Callable[..., None] | None,
    on_advance: Callable[..., None],
) -> list:
    answer_row = (
        u.row(answer_widget, u.speaker_button(on_speak))
        if model.audio_text and on_speak is not None
        else answer_widget
    )
    children = [answer_feedback.build_answer_feedback(model.feedback_result), answer_row]
    if model.entered_wrong_text and near_widget is None:
        children.append(
            answer_result_ui.entered_answer_row(u, model.entered_wrong_text, text_role=model.answer_text_role)
        )
    if model.asked:
        children.append(u.label(model.asked, size=15, color=u.MUTED, text_role=model.prompt_text_role))
    if model.known_wrong_note:
        children.append(u.label(model.known_wrong_note, size=15))
    if near_widget is not None:
        children.append(near_widget)
    if model.explanation:
        children.append(u.label(model.explanation, size=15))
    if model.option_notes:
        children.append(u.label(model.option_notes, size=14, color=u.MUTED))
    children.append(u.label(model.footer_note, size=12, color=u.MUTED))
    children.append(u.button("继续", on_advance, primary=True))
    return children


def build_diagnostic_wait_page(
    model: DiagnosticWaitModel,
    *,
    on_replace: Callable[..., None],
    on_settings: Callable[..., None],
    on_pause: Callable[..., None],
    on_finish: Callable[..., None],
) -> list:
    children = [u.label(model.message)]
    if model.has_retired:
        children.append(u.button("替换待核题并继续", on_replace, primary=True))
    children.extend([
        u.button("题型设置", on_settings),
        u.button("暂停", on_pause),
        u.button("结束本轮", on_finish),
    ])
    return children


def build_diagnostic_replace_error_page(
    message: str,
    *,
    on_back: Callable[..., None],
    on_settings: Callable[..., None],
    on_finish: Callable[..., None],
) -> list:
    return [
        u.label(message),
        u.button("返回检查", on_back),
        u.button("题型设置", on_settings),
        u.button("结束本轮", on_finish),
    ]


@dataclass(frozen=True)
class DiagnosticResultCallbacks:
    on_play_answer: Callable[..., None] | None
    on_detail: Callable[..., None]
    on_advance: Callable[[int | None], None]
    on_pause: Callable[..., None]


def build_diagnostic_result_page(
    model: DiagnosticResultModel,
    *,
    budget_widget,
    permission_widget,
    answer_widget,
    near_widget,
    help_widget,
    mid_widgets: list,
    status_widget,
    cb: DiagnosticResultCallbacks,
) -> list:
    answer_row = (
        u.row(answer_widget, u.speaker_button(cb.on_play_answer))
        if model.audio_text and cb.on_play_answer is not None
        else answer_widget
    )
    children = [
        budget_widget,
        permission_widget,
        answer_feedback.build_answer_feedback(model.viewed_result),
        answer_row,
    ]
    if model.practice_hint and near_widget is None and not model.known_wrong_note:
        children.append(u.label(model.practice_hint, size=13, color=u.MUTED))
    if model.entered_wrong_text and near_widget is None:
        children.append(
            answer_result_ui.entered_answer_row(u, model.entered_wrong_text, text_role=model.answer_text_role)
        )
    if model.asked:
        children.append(u.label(model.asked, size=15, color=u.MUTED, text_role=model.prompt_text_role))
    if model.known_wrong_note:
        children.append(u.label(model.known_wrong_note, size=15))
    if near_widget is not None:
        children.append(near_widget)
    if model.explanation:
        children.append(u.label(model.explanation, size=15))
    if model.option_notes:
        children.append(u.label(model.option_notes, size=14, color=u.MUTED))
    children.append(u.label(model.footer_note, size=12, color=u.MUTED))
    children.append(u.row(u.button("详细", cb.on_detail, compact=True), help_widget))
    if model.formal_correct:
        children.append(
            u.row(
                *[
                    u.button(label, lambda w, n=number: cb.on_advance(n), compact=True, flex=1)
                    for number, label in ((1, "再学"), (2, "困难"), (3, "记住了"), (4, "轻松"))
                ]
            )
        )
    else:
        children.append(u.button("继续", lambda w: cb.on_advance(None), primary=True))
    children.extend(mid_widgets)
    children.extend([status_widget, u.button("暂停检查", cb.on_pause, compact=True)])
    return children


@dataclass(frozen=True)
class DiagnosticSummaryCallbacks:
    on_open_dialogue: Callable[[str], None]
    on_continue_learning: Callable[..., None]
    on_open_material_task: Callable[[str], None]
    on_open_material_study: Callable[[str], None]
    on_open_center: Callable[..., None]
    on_home: Callable[..., None]


def build_diagnostic_summary_page(model: DiagnosticSummaryModel, cb: DiagnosticSummaryCallbacks) -> list:
    children = [
        u.label(model.heading, size=19, bold=True),
        u.label(model.adjusted_note, size=13, color=u.MUTED),
    ]
    for row in model.rows:
        # Beside the button the label flexes and the button has a fixed width (native9/native10).
        target_label = u.label(row.caption, size=15, **({"flex": 1} if row.evidence_entry_id else {}))
        if row.evidence_entry_id:
            children.append(
                u.row(
                    target_label,
                    u.button(
                        "问 AI",
                        lambda w, entry=row.evidence_entry_id: cb.on_open_dialogue(entry),
                        compact=True,
                        width=72,
                        font_size=12,
                    ),
                )
            )
        else:
            children.append(target_label)
    if model.unavailable_note:
        children.append(u.label(model.unavailable_note, size=13, color=u.MUTED))
    for _ in range(model.continue_original_count):
        children.append(u.button("继续原来已开始的题", cb.on_continue_learning, multiline=True))
    if model.material_id:
        children.append(
            u.button(
                "回到这批材料",
                lambda w, mid=model.material_id: cb.on_open_material_task(mid),
                primary=True,
            )
        )
        if model.has_material_teaching:
            children.append(
                u.button(
                    "看相关讲解",
                    lambda w, mid=model.material_id: cb.on_open_material_study(mid),
                )
            )
        children.append(u.button("回到今日", cb.on_home))
    else:
        children.extend([
            u.button("继续原练习", cb.on_continue_learning, primary=True),
            u.button("检查其他内容", cb.on_open_center),
            u.button("回到今日", cb.on_home),
        ])
    return children
