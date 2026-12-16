"""Pure C4 widget builders for AI hub, form, inbox, proposal & candidate screens (Design 13 S7.5b).

Holds no reference to app, store, or services: accepts only frozen display
models, prebuilt slot widgets, and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from kanamemory.typography import configure_text_role
import kanamemory.ui_components as u

from ..model import (
    AICandidatePageModel,
    AICenterPageModel,
    AIFormPageModel,
    AIInboxPageModel,
    AIProposalPageModel,
    AITargetPickerPageModel,
    RetainedTargetActionModel,
)


@dataclass(frozen=True)
class AITargetPickerWidgets:
    children: tuple[Any, ...]
    query_input: Any


@dataclass(frozen=True)
class AIFormWidgets:
    children: tuple[Any, ...]
    fields: dict[str, Any]
    source_scope_label: Any
    status_label: Any
    generate_button: Any
    cancel_button: Any
    connection_slot: Any


@dataclass(frozen=True)
class AIProposalWidgets:
    children: tuple[Any, ...]
    review_controls: dict[str, dict[str, Any]]


def build_ai_center_page(
    model: AICenterPageModel,
    *,
    on_tutor: Callable[[Any], Any],
    on_shared_inbox: Callable[[Any], Any],
    on_material_tasks: Callable[[Any], Any],
    on_retention_check: Callable[[Any], Any],
    on_continue_practice: Callable[[Any], Any],
    on_question_preview: Callable[[Any], Any],
    on_resume_input: Callable[[Any], Any],
    on_form_questions: Callable[[Any], Any],
    on_target_picker: Callable[[Any], Any],
    on_form_analyze: Callable[[Any], Any],
    on_inbox: Callable[[Any], Any],
    on_service_settings: Callable[[Any], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.button("针对性练习", on_tutor, primary=True)]
    if model.show_shared_button:
        children.append(u.button(model.shared_button_label, on_shared_inbox))
    if model.has_jobs:
        children.append(u.button("材料任务", on_material_tasks))
    children.append(u.button("先测再决定", on_retention_check))
    if model.remaining_questions:
        children.append(
            u.button(f"继续 AI 练习（剩 {model.remaining_questions} 题）", on_continue_practice, primary=True)
        )
    if model.has_preview:
        children.append(u.button("上次生成的题目", on_question_preview))
    if model.has_unfinished_input:
        children.append(u.button("继续上次输入", on_resume_input))
    children.extend(
        [
            u.button("按已学内容出题", on_form_questions, primary=not model.remaining_questions),
            u.button("生成例句", on_target_picker),
            u.button("解析日文", on_form_analyze),
            u.button(f"待确认内容（{model.pending_proposals_count} 批）", on_inbox),
            u.label("新内容由你决定保留或舍弃，保留后可另行加入学习。", size=12, color=u.MUTED),
            u.button("AI 服务", on_service_settings, compact=True),
        ]
    )
    return tuple(children)


def build_ai_target_picker_page(
    model: AITargetPickerPageModel,
    *,
    on_search: Callable[[str], Any],
    on_choose_target: Callable[[str], Any],
    on_prev: Callable[[], Any],
    on_next: Callable[[], Any],
) -> AITargetPickerWidgets:
    query_input = u.toga.TextInput(
        value=model.query,
        placeholder="搜索假名、单词、语法、读音规则或罗马音",
        style=u.Pack(margin_bottom=8),
    )

    def handle_search(_widget):
        on_search(query_input.value or "")

    query_input.on_confirm = handle_search
    children: list[Any] = [query_input, u.button("搜索", handle_search, compact=True)]
    for row in model.rows:
        children.append(
            u.button(row.label, lambda _w, target=row.item_id: on_choose_target(target), multiline=True)
        )
    if model.offset:
        children.append(u.button("上一页", lambda _w: on_prev()))
    if model.offset + 12 < model.total_items:
        children.append(u.button("下一页", lambda _w: on_next()))
    return AITargetPickerWidgets(children=tuple(children), query_input=query_input)


def build_ai_form_page(
    model: AIFormPageModel,
    *,
    on_change: Callable[[Any], Any],
    on_import_file: Callable[[Any], Any],
    on_select_scope: Callable[[Any], Any],
    on_generate: Callable[[Any], Any],
    on_cancel: Callable[[Any], Any],
    on_read: Callable[[Any], Any] | None = None,
    on_clips: Callable[[Any], Any] | None = None,
) -> AIFormWidgets:
    fields: dict[str, Any] = {}
    children: list[Any] = []
    source_scope_label = None
    if model.target_title is not None:
        children.append(u.label(model.target_title, size=21, bold=True, text_role=model.target_text_role))
    if model.mode == "questions":
        notice = ("点生成后发送本项和最多 12 个熟词。预览后再决定是否加入加练。"
                  if model.target_title else f"当前可用 {model.available_targets_count or 0} 项已学内容")
        children.append(u.label(notice, size=14, color=u.MUTED))
        children.append(u.label("生成补充练习；本次作答暂不改变复习间隔。", size=12, color=u.MUTED))
    if model.mode == "analyze":
        source = configure_text_role(
            u.toga.MultilineTextInput(
                value=model.source_text,
                placeholder="粘贴日文例句或段落（最多 4000 字）",
                on_change=on_change,
                style=u.Pack(height=190, margin_bottom=8),
            ),
            "study",
        )
        fields["source_text"] = source
        source_scope_label = u.label("", size=12, color=u.MUTED)
        children.extend(
            [
                source,
                u.button("导入文本文件", on_import_file, compact=True),
                *([u.row(u.button("本地逐句读", on_read, flex=1, compact=True),
                         u.button("摘录复习", on_clips, flex=1, compact=True)) if on_clips
                   else u.button("本地逐句读", on_read, compact=True),
                   u.label("阅读和查词不发送给 AI。", size=12, color=u.MUTED)] if on_read else []),
                u.button("选择发送范围", on_select_scope, compact=True),
                source_scope_label,
                u.label("分句后建议相关学习项；已有内容会优先关联。", size=12, color=u.MUTED),
            ]
        )
    fields["count"] = u.toga.TextInput(
        value=model.count_value,
        placeholder=model.count_placeholder,
        on_change=on_change,
        style=u.Pack(margin_bottom=8),
    )
    fields["topic"] = u.toga.TextInput(
        value=model.topic_value,
        placeholder="可选：日常生活、旅行等",
        on_change=on_change,
        style=u.Pack(margin_bottom=8),
    )
    children.extend(
        [
            u.label(model.count_label, size=13),
            fields["count"],
            u.label("主题或侧重点（可不填）", size=13),
            fields["topic"],
        ]
    )
    status_label = u.label("", size=13, color=u.MUTED)
    generate_button = u.button(model.generate_label, on_generate, primary=True)
    cancel_button = u.button("取消生成", on_cancel, compact=True)
    cancel_button.enabled = False
    connection_slot = u.col()
    children.extend([generate_button, cancel_button, status_label, connection_slot])
    return AIFormWidgets(
        children=tuple(children),
        fields=fields,
        source_scope_label=source_scope_label,
        status_label=status_label,
        generate_button=generate_button,
        cancel_button=cancel_button,
        connection_slot=connection_slot,
    )


def populate_connection_slot(
    slot: Any,
    *,
    ready: bool,
    message: str | None,
    on_configure: Callable[[Any], Any],
) -> None:
    slot.clear()
    if not ready:
        slot.add(
            u.label(message or "请先连接 AI 服务。", size=13, color=u.MUTED),
            u.button("配置 AI 服务", on_configure),
        )


def build_ai_inbox_page(
    model: AIInboxPageModel,
    *,
    on_toggle_all: Callable[[], Any],
    on_open_proposal: Callable[[str], Any],
    on_prev: Callable[[], Any],
    on_next: Callable[[], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [
        u.button("只看待确认" if model.show_all else "查看全部记录", lambda _w: on_toggle_all(), compact=True)
    ]
    if not model.total_proposals:
        children.append(u.label("暂无待确认内容。" if not model.show_all else "暂无生成记录。"))
    for row in model.rows:
        children.append(
            u.button(row.label, lambda _w, pid=row.proposal_id: on_open_proposal(pid), multiline=True)
        )
    if model.offset:
        children.append(u.button("上一页", lambda _w: on_prev()))
    if model.offset + 12 < model.total_proposals:
        children.append(u.button("下一页", lambda _w: on_next()))
    return tuple(children)


def _render_retained_actions(
    actions: Sequence[RetainedTargetActionModel],
    *,
    on_enroll: Callable[[str], Any],
    on_more_examples: Callable[[str], Any],
    on_view_target: Callable[[str], Any],
) -> list[Any]:
    widgets: list[Any] = []
    for action in actions:
        if action.kind == "label":
            widgets.append(u.label(action.text, size=action.size, color=u.MUTED))
        elif action.kind == "enroll":
            target_id = action.item_id or ""
            widgets.append(u.button(action.text, lambda _w, cid=target_id: on_enroll(cid), primary=action.primary))
        elif action.kind == "more_examples":
            target_id = action.item_id or ""
            widgets.append(u.button(action.text, lambda _w, cid=target_id: on_more_examples(cid)))
        else:
            target_id = action.item_id or ""
            widgets.append(u.button(action.text, lambda _w, cid=target_id: on_view_target(cid), compact=action.compact))
    return widgets


def build_ai_proposal_page(
    model: AIProposalPageModel,
    *,
    example_header_widgets: Mapping[str, Sequence[Any]],
    ref_hint_widgets: Mapping[str, Sequence[Any]],
    is_active_controls: Callable[[dict[str, dict[str, Any]]], bool],
    on_usage: Callable[[], Any],
    on_candidate: Callable[[str], Any],
    on_enroll: Callable[[str], Any],
    on_more_examples: Callable[[str], Any],
    on_view_target: Callable[[str], Any],
    on_decide: Callable[[bool], Any],
    on_activate_refs: Callable[[list[str]], Any],
    on_back_inbox: Callable[[Any], Any],
) -> AIProposalWidgets:
    review_controls: dict[str, dict[str, Any]] = {"items": {}, "examples": {}, "references": {}}
    intro = u.label("选择要保留或舍弃的内容。保留不会自动加入学习计划。", size=13, color=u.MUTED)
    intro._feedback_fragment = deepcopy(model.feedback_fragment)
    children: list[Any] = [intro, u.button("使用设置", lambda _w: on_usage(), compact=True)]

    for item in model.items:
        card: list[Any] = [
            u.label(item.title, size=20, bold=True, text_role=item.text_role),
            u.label(item.summary, size=14),
            u.label(item.status_text, size=12, color=u.MUTED),
            u.button("讲解与配套题", lambda _w, cid=item.item_id: on_candidate(cid), compact=True),
        ]
        if item.is_pending:
            choice = u.switch("选择此学习项", value=True)
            review_controls["items"][item.item_id] = choice
            card.append(choice)
        if item.retained_actions:
            card.extend(
                _render_retained_actions(
                    item.retained_actions,
                    on_enroll=on_enroll,
                    on_more_examples=on_more_examples,
                    on_view_target=on_view_target,
                )
            )
        children.append(u.col(*card, padding=10, margin_bottom=10, background_color=u.ENTRY_BACKGROUNDS[0]))

    for related in model.related_targets:
        card = [u.label(related.title, size=20, bold=True, text_role=related.text_role)]
        card.extend(
            _render_retained_actions(
                related.retained_actions,
                on_enroll=on_enroll,
                on_more_examples=on_more_examples,
                on_view_target=on_view_target,
            )
        )
        children.append(u.col(*card, padding=10, margin_bottom=10, background_color=u.ENTRY_BACKGROUNDS[0]))

    for example in model.examples:
        card = list(example_header_widgets.get(example.example_id, ()))
        for ref in example.refs:
            card.append(u.label(ref.header, size=13, color=u.GREEN))
            card.extend(ref_hint_widgets.get(ref.ref_id, ()))
            if ref.explanation:
                card.append(u.label(ref.explanation, size=13))
            if ref.switch_label is not None:
                choice = u.switch(ref.switch_label, value=ref.switch_default)
                review_controls["references"][ref.ref_id] = choice
                card.append(choice)
            elif ref.kept_status_text is not None:
                card.append(u.label(ref.kept_status_text, size=12, color=u.MUTED))
        card.append(u.label(example.status_text, size=12, color=u.MUTED))
        if example.is_pending:
            choice = u.switch("选择此例句", value=True)
            review_controls["examples"][example.example_id] = choice

            def body_changed(widget, related=example.related_ref_ids, controls=review_controls, **kwargs):
                if not is_active_controls(controls) or widget.value:
                    return
                for rid in related:
                    if rid in controls["references"]:
                        controls["references"][rid].value = False

            choice.on_change = body_changed
            card.append(choice)
        children.append(u.col(*card, padding=10, margin_bottom=10, background_color=u.ENTRY_BACKGROUNDS[1]))

    if any(review_controls.values()):
        children.extend(
            [
                u.button("保留所选", lambda _w: on_decide(True), primary=True),
                u.button("舍弃所选", lambda _w: on_decide(False)),
            ]
        )
    if model.activate_ref_ids:
        ref_ids = list(model.activate_ref_ids)
        children.append(u.button(f"启用已核关联（{len(ref_ids)}）", lambda _w: on_activate_refs(ref_ids)))
    children.append(u.button("返回待确认内容", on_back_inbox))
    return AIProposalWidgets(children=tuple(children), review_controls=review_controls)


def build_ai_candidate_page(
    model: AICandidatePageModel,
    *,
    teaching_widget: Any,
    example_widgets: Sequence[Any],
    question_order_widgets: Mapping[tuple[int, int], Sequence[Any]],
) -> tuple[Any, ...]:
    title = u.label(model.title, size=22, bold=True, text_role=model.text_role)
    title._feedback_fragment = deepcopy(model.feedback_fragment)
    children: list[Any] = [title]
    if model.reading:
        children.append(u.label(model.reading, size=17, text_role="study"))
    children.append(teaching_widget)
    children.extend(example_widgets)
    if model.prerequisite:
        children.append(u.label(model.prerequisite, size=14))
    if model.depends_on_line:
        children.append(u.label(model.depends_on_line, size=13, color=u.MUTED))
    for section_idx, section in enumerate(model.sections):
        children.append(u.label(section.kind_label, size=17, bold=True))
        for card in section.cards:
            parts: list[Any] = [
                u.label(card.task, size=12, color=u.MUTED),
                u.label(card.prompt, size=18, text_role="study"),
            ]
            if card.choices_line:
                parts.append(u.label(card.choices_line, size=14))
            parts.extend(
                [
                    u.label(card.answer_line, size=15, color=u.GREEN),
                    u.label(card.feedback, size=14),
                ]
            )
            parts.extend(question_order_widgets.get((section_idx, card.index), ()))
            if card.alternatives_line:
                parts.append(u.label(card.alternatives_line, size=13))
            if card.known_wrong_line:
                parts.append(u.label(card.known_wrong_line, size=13))
            if card.strict:
                parts.append(u.label("此题按完整写法匹配。", size=12, color=u.MUTED))
            children.append(
                u.col(*parts, padding=10, margin_bottom=8, background_color=u.ENTRY_BACKGROUNDS[card.index % 3])
            )
    return tuple(children)
