"""Pure widget builders for material study, references and share inbox (design 13 C4, S7.3).

Holds no reference to app, store or services: accepts only frozen models and
callbacks, and builds Toga widgets through ``kanamemory.ui_components``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    REFERENCE_STATES,
    AdmissionPageModel,
    CandidateFactsModel,
    EnrollmentActionModel,
    EnrollmentPageModel,
    LessonRevisionModel,
    MaterialActionsModel,
    ReferenceClaimFormModel,
    ReferenceSourceFormModel,
    ReferencesPageModel,
    SelectionPageModel,
    SensesPageModel,
    ShareInboxModel,
    StudyLessonModel,
)


# --- Share inbox -----------------------------------------------------------------------------------------

def build_share_notice_button(count: int, on_open: Callable[[Any], Any]):
    return u.button(f"收到 {count} 份分享文本", on_open, multiline=True)


def build_share_inbox_page(
    model: ShareInboxModel,
    *,
    on_open: Callable[[str], Any],
    on_discard: Callable[[str], Any],
    on_page: Callable[[int], Any],
    on_refresh: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> list[Any]:
    children: list[Any] = []
    if model.sync_error:
        children.append(u.label("部分系统分享尚未取回，可稍后刷新；已有内容仍在。", size=13, color=u.MUTED))
    if not model.items:
        children.append(u.label("从其他 App 分享日文纯文本到这里，再选择要解析的部分。", size=15))
    for item in model.items:
        children.append(
            u.col(
                u.label(item.preview, size=17, text_role="study"),
                u.row(
                    u.button(item.action_label, lambda w, sid=item.identity: on_open(sid), flex=1),
                    u.button("舍弃草稿", lambda w, sid=item.identity: on_discard(sid), compact=True),
                ),
                margin_bottom=12,
                padding=10,
                background_color=u.ENTRY_BACKGROUNDS[0],
            )
        )
    if model.has_prev:
        children.append(u.button("上一页", lambda w: on_page(max(0, model.offset - 12))))
    if model.has_next:
        children.append(u.button("下一页", lambda w: on_page(model.offset + 12)))
    children.extend([
        u.button("刷新", on_refresh, compact=True),
        u.button("返回 AI 中心", on_back),
    ])
    return children


# --- Selection, actions, candidate facts, admission, study & enrollment ----------------------------------

def build_selection_page(
    model: SelectionPageModel,
    *,
    on_apply_selected: Callable[[], Any],
    on_apply_full: Callable[[], Any],
) -> tuple[list[Any], list[tuple[Any, int, int]], Any]:
    rows: list[Any] = []
    controls: list[tuple[Any, int, int]] = []
    for paragraph in model.paragraphs:
        check = u.toga.Switch("", value=paragraph.checked)
        controls.append((check, paragraph.start, paragraph.end))
        rows.append(u.row(check, u.label(paragraph.text, size=17, flex=1, text_role="study")))
    status = u.label("", size=12, color=u.MUTED)
    widgets = [
        *rows,
        status,
        u.button("使用所选段落", lambda w: on_apply_selected(), primary=True),
        u.button("使用全文", lambda w: on_apply_full(), compact=True),
    ]
    return widgets, controls, status


def build_enrollment_action_widgets(
    model: EnrollmentActionModel,
    *,
    on_enroll: Callable[[], Any],
    on_retain: Callable[[str], Any],
    on_admission: Callable[[], Any],
) -> list[Any]:
    if model.kind == "enroll":
        return [u.button("加入学习计划", lambda w: on_enroll(), compact=True)]
    if model.kind == "retain":
        proposal_id = model.proposal_id or ""
        return [u.button("选择保留材料", lambda w, pid=proposal_id: on_retain(pid), compact=True)]
    if model.kind == "admission":
        return [u.button("加入已核能力", lambda w: on_admission(), compact=True)]
    return [
        u.label(
            "可先检查和查看已核说明；正式加入前还需补齐相应能力的教案与已核例句。",
            size=13,
            color=u.MUTED,
        )
    ]


def build_material_actions_widgets(
    model: MaterialActionsModel,
    *,
    enrollment_widgets: list[Any],
    on_senses: Callable[[], Any],
    on_pretest: Callable[[], Any],
    on_study: Callable[[], Any],
    on_extend: Callable[[], Any],
    on_pretest_added: Callable[[], Any],
) -> list[Any]:
    sense_actions = [u.button("选择对应词义", lambda w: on_senses())] if model.show_sense_button else []
    if not model.has_study_or_check:
        return sense_actions
    children: list[Any] = [
        *sense_actions,
        u.label(f"可检查 {model.check_count} 项相关内容", size=14),
        u.button(model.check_label, lambda w: on_pretest()),
    ]
    if model.has_targets:
        children.extend([
            u.button(model.study_label, lambda w: on_study()),
            *enrollment_widgets,
        ])
        if model.extension_count:
            children.append(
                u.button(f"追加新核实内容（{model.extension_count} 项）", lambda w: on_extend())
            )
    if model.extra_check_count:
        children.append(
            u.button(f"只检查新增内容（{model.extra_check_count} 项）", lambda w: on_pretest_added())
        )
    return children


def build_candidate_facts_page(
    model: CandidateFactsModel,
    *,
    on_speak: Callable[[], Any],
    on_back: Callable[[], Any],
) -> list[Any]:
    children: list[Any] = [
        u.label(model.title, size=24, text_role="study"),
        u.label(model.meaning, size=17),
    ]
    if model.reading:
        children.append(
            u.row(
                u.label(model.reading, size=18, text_role="study"),
                u.speaker_button(lambda w: on_speak()),
            )
        )
    children.append(u.button("回到材料", lambda w: on_back(), compact=True))
    return children


def build_admission_page(
    model: AdmissionPageModel,
    *,
    on_toggle: Callable[[Any], Any],
    on_confirm: Callable[[], Any],
    on_cancel: Callable[[], Any],
) -> tuple[list[Any], dict[str, dict[str, Any]], Any, Any]:
    controls: dict[str, dict[str, Any]] = {}
    rows: list[Any] = []
    status = u.label("", size=14, color=u.MUTED)
    for item in model.items:
        choices: dict[str, Any] = {}
        for option in item.abilities:
            control = u.switch(option.label, value=True)
            control.on_change = on_toggle
            choices[option.ability] = control
        controls[item.candidate_id] = choices
        rows.append(
            u.col(
                u.label(item.title, size=21, bold=True, text_role="study"),
                u.label(item.meaning, size=16),
                *choices.values(),
                *([u.label(item.waiting_text, size=12, color=u.MUTED)] if item.waiting_text else []),
            )
        )
    confirm_button = u.button("加入并继续学习", lambda w: on_confirm(), primary=True)
    widgets = [
        u.label("使用已核实的课程教案学习所选能力。", size=15),
        *rows,
        status,
        confirm_button,
        u.button("暂不加入", lambda w: on_cancel()),
    ]
    return widgets, controls, status, confirm_button


def build_lesson_revision_page(
    model: LessonRevisionModel,
    *,
    on_refresh: Callable[[], Any],
    on_later: Callable[[], Any],
) -> list[Any]:
    return [
        u.label(model.title, size=22, bold=True, text_role="study"),
        u.button("使用已核实的新讲解", lambda w: on_refresh(), primary=True),
        u.button("稍后继续", lambda w: on_later(), compact=True),
    ]


def build_study_done_page(
    *,
    enrollment_widgets: list[Any],
    on_pretest: Callable[[], Any],
    on_back: Callable[[], Any],
) -> list[Any]:
    return [
        u.button("检查相关内容", lambda w: on_pretest(), primary=True),
        *enrollment_widgets,
        u.button("回到材料", lambda w: on_back()),
    ]


def build_study_lesson_page(
    model: StudyLessonModel,
    *,
    lesson_widget: Any = None,
    on_speak: Callable[[str], Any],
    on_advance: Callable[[], Any],
    on_later: Callable[[], Any],
) -> list[Any]:
    caption = u.label(model.progress_text, size=13, color=u.MUTED)
    caption._feedback_fragment = dict(model.feedback_fragment)
    if model.dictionary_only:
        lesson = u.col(
            u.label(model.title, size=24, bold=True, text_role="study"),
            *(
                [
                    u.row(
                        u.label(model.reading, size=18, flex=1, text_role="study"),
                        u.speaker_button(lambda w, text=model.reading: on_speak(text)),
                    )
                ]
                if model.reading
                else []
            ),
            u.label(model.meaning, size=17),
            *(
                [u.label("这是所列词典义项；原句中的具体用法另行核验。", size=12, color=u.MUTED)]
                if model.show_dictionary_note
                else []
            ),
        )
    else:
        lesson = lesson_widget
    return [
        caption,
        lesson,
        u.button("继续", lambda w: on_advance(), primary=True),
        u.button("稍后继续", lambda w: on_later(), compact=True),
    ]


def build_enrollment_page(
    model: EnrollmentPageModel,
    *,
    on_confirm: Callable[[], Any],
    on_cancel: Callable[[], Any],
) -> tuple[list[Any], dict[str, dict[str, Any]], Any]:
    controls: dict[str, dict[str, Any]] = {}
    rows: list[Any] = []
    for item in model.items:
        choices: dict[str, Any] = {}
        for option in item.abilities:
            control = u.switch(option.label, value=option.checked)
            control.enabled = option.enabled
            choices[option.ability] = control
        controls[item.target_id] = choices
        rows.append(
            u.col(
                u.label(item.title, size=19, bold=True, text_role=item.text_role),
                *choices.values(),
            )
        )
    status = u.label("", size=13, color=u.MUTED)
    widgets = [
        u.label(model.message, size=16),
        *rows,
        status,
        u.button(model.confirm_label, lambda w: on_confirm(), primary=True),
        u.button("暂不加入", lambda w: on_cancel()),
    ]
    return widgets, controls, status


# --- Senses & secondary reference workspace --------------------------------------------------------------

def build_senses_page(
    model: SensesPageModel,
    *,
    on_choose: Callable[[int, str], Any],
    on_cancel: Callable[[], Any],
) -> tuple[list[Any], Any]:
    children: list[Any] = []
    status = u.label("", size=13, color=u.MUTED)
    for group in model.groups:
        children.append(u.label(group.title, size=22, bold=True, text_role="study"))
        children.append(u.label(group.meaning, size=16))
        for option in group.options:
            children.append(
                u.button(
                    option.caption,
                    lambda w, idx=group.row_index, sid=option.source_id: on_choose(idx, sid),
                    multiline=True,
                )
            )
        if not group.options:
            children.append(u.label("原义项依据已变化，暂保留待核。", size=14, color=u.MUTED))
    children.extend([
        status,
        u.button("暂不选择", lambda w: on_cancel(), compact=True),
    ])
    return children, status


def build_references_page(
    model: ReferencesPageModel,
    *,
    on_senses: Callable[[], Any],
    on_add_source: Callable[[], Any],
    on_open_claim: Callable[[str], Any],
    on_page: Callable[[int], Any],
    on_back: Callable[[], Any],
) -> list[Any]:
    children: list[Any] = []
    if model.show_sense_button:
        children.append(u.button("选择对应词义", lambda w: on_senses()))
    children.extend([
        u.button("添加参考摘录", lambda w: on_add_source()),
        u.label(model.source_count_text, size=13, color=u.MUTED),
    ])
    for row in model.rows:
        children.append(
            u.button(row.caption, lambda w, cid=row.claim_id: on_open_claim(cid), multiline=True)
        )
    if model.has_prev:
        children.append(u.button("上一页", lambda w: on_page(max(0, model.offset - 12))))
    if model.has_next:
        children.append(u.button("下一页", lambda w: on_page(model.offset + 12)))
    children.append(u.button("回到材料", lambda w: on_back()))
    return children


@dataclass(frozen=True)
class ReferenceSourceControls:
    label: Any
    locator: Any
    body: Any
    note: Any


def build_reference_source_page(
    model: ReferenceSourceFormModel,
    *,
    on_change: Callable[[Any], Any],
    on_save: Callable[[], Any],
    on_save_draft: Callable[[], Any],
    on_back: Callable[[], Any],
) -> tuple[list[Any], ReferenceSourceControls]:
    label = u.toga.TextInput(placeholder="词典、书名或参考资料名称", value=model.label)
    locator = u.toga.TextInput(placeholder="网址，或版本与页码", value=model.locator)
    body = u.toga.MultilineTextInput(
        placeholder="粘贴可核对的原文摘录",
        value=model.text,
        style=u.Pack(height=220),
    )
    note = u.label("", size=13, color=u.MUTED)
    for control in (label, locator, body):
        control.on_change = on_change
    widgets = [
        label,
        locator,
        body,
        u.label(
            "参考与学习原文分开。尚未发送的 AI 复核会使用这些摘录；已完成的意见保留原版本。",
            size=12,
            color=u.MUTED,
        ),
        note,
        u.button("保存参考", lambda w: on_save(), primary=True),
        u.button("保存草稿", lambda w: on_save_draft(), compact=True),
        u.button("返回", lambda w: on_back()),
    ]
    return widgets, ReferenceSourceControls(label=label, locator=locator, body=body, note=note)


@dataclass(frozen=True)
class ReferenceClaimControls:
    source: Any
    reference_text: Any
    excerpt: Any
    state: Any
    reason: Any
    notes: dict[str, Any]
    comparison: Any
    note: Any


def build_reference_claim_page(
    model: ReferenceClaimFormModel,
    *,
    on_change: Callable[[Any], Any],
    on_save: Callable[[], Any],
    on_back: Callable[[], Any],
) -> tuple[list[Any], ReferenceClaimControls]:
    labels = list(model.source_labels)
    source = u.selection(items=labels, value=labels[model.initial_source_index + 1])
    reference_text = u.label(model.initial_reference_text, size=13)
    excerpt = u.toga.MultilineTextInput(
        placeholder="粘贴所选参考中支持或反对本字段的连续原文",
        value=model.initial_excerpt,
        style=u.Pack(height=110),
    )
    state = u.selection(items=list(REFERENCE_STATES), value=model.initial_state_label)
    reason = u.toga.MultilineTextInput(
        placeholder="说明具体依据与适用范围",
        value=model.initial_reason,
        style=u.Pack(height=80),
    )
    comparison = u.toga.MultilineTextInput(
        placeholder="与独立复核是否相符；有分歧时说明如何依据参考解决",
        value=model.initial_comparison,
        style=u.Pack(height=80),
    )

    def source_changed(widget=None):
        index = labels.index(source.value) - 1
        reference_text.text = model.source_texts[index] if index >= 0 else ""
        on_change(widget)

    source.on_change = source_changed

    children: list[Any] = [
        u.label(model.facet_label, bold=True),
        u.label(model.claim_value_text, size=14),
        source,
        reference_text,
        excerpt,
        state,
        reason,
    ]
    notes: dict[str, Any] = {}
    for field in model.check_fields:
        control = u.toga.TextInput(placeholder=field.label, value=field.value)
        notes[field.key] = control
        children.extend([u.label(field.label, size=12, color=u.MUTED), control])
    if model.model_note:
        children.append(u.label(model.model_note, size=13))
    children.append(comparison)
    note = u.label(model.stale_draft_notice or "", size=13)
    children.append(note)

    for control in (excerpt, state, reason, comparison, *notes.values()):
        control.on_change = on_change

    children.extend([
        u.button("保存本项核据", lambda w: on_save(), primary=True),
        u.button("返回", lambda w: on_back()),
    ])
    return children, ReferenceClaimControls(
        source=source,
        reference_text=reference_text,
        excerpt=excerpt,
        state=state,
        reason=reason,
        notes=notes,
        comparison=comparison,
        note=note,
    )
