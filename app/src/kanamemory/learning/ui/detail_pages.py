"""Pure widget builders for learning detail, references, dependencies, sense picker & opt-in (Design 13 C4, S7.7b)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    LearningDependenciesPageModel,
    LearningDetailPageModel,
    LearningReferencesPageModel,
    UnverifiedReferenceModel,
    WordSensePickerModel,
)


def build_detail_page(
    model: LearningDetailPageModel,
    *,
    feedback_nodes: Sequence[Any],
    reading_widgets: Sequence[Any],
    origin_widgets: Sequence[Any],
    teaching_widget: Any,
    example_widget: Any,
    pitch_widget: Any | None,
    audio_widget: Any | None,
    original_notes_widget: Any,
    personal_note_widgets: Sequence[Any],
    on_generate_examples: Callable[[Any], Any],
    on_open_dependencies: Callable[[Any], Any],
    on_enroll: Callable[[Any], Any],
    on_open_diagnostic: Callable[[Any], Any],
    on_open_references: Callable[[Any], Any],
    on_open_question_bank: Callable[[Any], Any] | None = None,
    on_open_records: Callable[[Any], Any] | None = None,
    on_move_item: Callable[[str], Any] | None = None,
    kanji_supplement_widgets: Sequence[Any] = (),
) -> tuple[Any, ...]:
    title = model.item["title"]
    # The Android word heading already draws both the written form and its reading.
    covered = reading_widgets and (
        getattr(reading_widgets[0], "_lesson_headword", None) == title
        or (model.item.get("reading") == title and not model.item.get("personal_reading"))
    )
    children: list[Any] = []
    if not covered or feedback_nodes:
        children.append(u.label(title, size=25, bold=True, color=u.GREEN, text_role=model.title_role))
    children.extend([
        *feedback_nodes,
        *reading_widgets,
        *origin_widgets,
        teaching_widget,
        *kanji_supplement_widgets,
        example_widget,
    ])
    if model.unverified_notice is not None:
        children.insert(0, u.label(model.unverified_notice, size=13, color=u.MUTED))
    children.append(u.button("生成例句", on_generate_examples, compact=True))
    if pitch_widget is not None:
        children.append(pitch_widget)
    if audio_widget is not None:
        children.append(audio_widget)
    children.append(original_notes_widget)
    children.extend(personal_note_widgets)
    if model.has_dependencies:
        children.append(u.button("前置知识", on_open_dependencies, compact=True))
    if model.verified_teaching:
        children.append(u.button(model.action_label, on_enroll, primary=True))
    if model.enrolled:
        children.append(u.button("检查掌握情况", on_open_diagnostic, compact=True))
        if on_open_records is not None:
            children.append(u.button("本课学习记录", on_open_records, compact=True))
    if on_open_question_bank is not None:
        children.append(u.button("查看本课题库", on_open_question_bank, compact=True))
    children.append(u.button("资料", on_open_references, compact=True))
    if on_move_item is not None and (
        model.previous_content_id is not None or model.next_content_id is not None
    ):
        prev_btn = u.button(
            "上一项",
            lambda _w, cid=model.previous_content_id: on_move_item(cid) if cid is not None else None,
            compact=True,
            flex=1,
            margin_right=6,
        )
        next_btn = u.button(
            "下一项",
            lambda _w, cid=model.next_content_id: on_move_item(cid) if cid is not None else None,
            compact=True,
            flex=1,
        )
        prev_btn.enabled = model.previous_content_id is not None
        next_btn.enabled = model.next_content_id is not None
        if model.position_line:
            children.append(u.label(model.position_line, size=12, color=u.MUTED))
        children.append(u.row(prev_btn, next_btn))
    return tuple(children)


def build_references_page(
    model: LearningReferencesPageModel,
    *,
    review_sections: Sequence[tuple[str, Sequence[Any]]],
) -> tuple[Any, ...]:
    review_rows: list[Any] = []
    for text, rows in review_sections:
        review_rows.append(u.label(text, size=15, text_role="study"))
        review_rows.extend(rows)
    return (
        u.label(model.item_title, bold=True),
        *review_rows,
        *(u.label(line) for line in model.reference_lines),
        *(u.label(url, size=12, color=u.MUTED) for url in model.extra_urls),
        u.label("本地教材与词典资料。调号只用于匹配读法的词段，不代表整句语调。", color=u.MUTED),
    )


def build_dependencies_page(
    model: LearningDependenciesPageModel,
    *,
    on_open_prerequisite: Callable[[dict[str, Any]], Any],
    on_start: Callable[[Any], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [u.label(model.heading, size=17)]
    for prerequisite in model.prerequisites:
        children.append(
            u.button(
                prerequisite["title"],
                lambda _w, value=prerequisite: on_open_prerequisite(value),
                multiline=True,
            )
        )
    if model.unresolved:
        children.append(u.label("这项旧内容的前置材料不完整，暂不能开始；其他课程可正常学习。", color=u.MUTED))
    else:
        children.append(u.button("按顺序开始", on_start, primary=True))
    return tuple(children)


def build_pronunciation_opt_in_page(
    *,
    on_enable: Callable[[Any], Any],
    on_settings: Callable[[Any], Any],
    on_leave: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.label("开启后可学习本课；原有题型选择和未完成练习会保留。"),
        u.button("开启读音规则并学习", on_enable, primary=True),
        u.button("题型设置", on_settings),
        u.button("稍后再学", on_leave),
    )


def build_word_sense_picker_page(
    model: WordSensePickerModel,
    *,
    on_open_sense: Callable[[dict[str, Any]], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [
        u.label(model.form, size=24, bold=True, text_role="study"),
        u.label("选择本次学习的词义", size=16),
    ]
    for sense_item in model.sense_items:
        children.append(
            u.button(
                sense_item["meaning"],
                lambda _w, value=sense_item: on_open_sense(value),
                multiline=True,
            )
        )
    return tuple(children)


def build_feedback_related_rows(
    question_items: Sequence[Mapping[str, Any]],
    prerequisite_items: Sequence[Mapping[str, Any]],
    *,
    caption_fn: Callable[[Mapping[str, Any]], str],
    on_open: Callable[[dict[str, Any]], Any],
) -> list[Any]:
    """Clickable read-only knowledge-point links shown under 详细 for an answered question."""
    rows: list[Any] = []
    for heading, group in (
        ("本题涉及的其他知识点", question_items),
        ("本课前置知识", prerequisite_items),
    ):
        if not group:
            continue
        rows.append(u.label(heading, size=14, bold=True, color=u.MUTED, margin_top=10, margin_bottom=4))
        for entry in group:
            item_dict = dict(entry)
            rows.append(
                u.button(
                    caption_fn(item_dict),
                    lambda _w, target=item_dict: on_open(target),
                    compact=True,
                    multiline=True,
                )
            )
    return rows


def build_unverified_reference_page(
    model: UnverifiedReferenceModel,
    *,
    on_preview: Callable[[Any], Any],
    on_return: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.label(model.body, size=15),
        u.button(model.preview_label, on_preview),
        u.button(model.return_label, on_return, primary=True),
    )
