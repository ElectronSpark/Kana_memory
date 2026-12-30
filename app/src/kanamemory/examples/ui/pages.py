"""Pure page and block builders for shared & lexical example views.

Receives only immutable display models, pre-built widget blocks and callbacks;
never imports app, store or any service.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy

import kanamemory.typography as typography
import kanamemory.ui_components as u

from ..model import (
    BackgroundHintModel,
    ExampleSourcesModel,
    HintRowModel,
    LexicalProvenanceModel,
    LexicalSourceCredit,
    LexicalSourcesModel,
    SentenceSourceItem,
    TargetPickerPageModel,
)


def build_hint_widgets(models: list[HintRowModel]) -> list:
    widgets = []
    for item in models:
        widget = u.label(item.caption, size=13, color=u.MUTED)
        widget._feedback_fragment = deepcopy(item.fragment)
        widgets.append(widget)
    return widgets


def build_background_hint_widgets(models: list[BackgroundHintModel]) -> list:
    widgets = []
    for item in models:
        label = u.label(item.caption, size=12, color=u.MUTED, wrap=False)
        typography.configure_study_ranges(label, [(0, item.study_end)])
        label._feedback_fragment = deepcopy(item.fragment)
        widgets.append(label)
    return widgets


def build_sentence_source_widgets(items: tuple[SentenceSourceItem, ...]) -> list:
    rows = []
    for item in items:
        if item.kind == "pending":
            rows.append(u.label(item.title, size=14, bold=True))
            rows.append(u.label(item.note, size=13, color=u.MUTED))
        else:
            rows.append(u.label(item.title, size=14))
            if item.note:
                rows.append(u.label(item.note, size=13, color=u.MUTED))
            if item.url:
                rows.append(u.label(item.url, size=12, color=u.MUTED))
    return rows


def build_lexical_source_credit_widgets(
    credit: LexicalSourceCredit,
    *,
    on_open_url: Callable[[str, str, str], None],
) -> list:
    children = []
    if credit.credit_text:
        children.append(u.label(credit.credit_text, size=12, color=u.MUTED))
    for title, url, summary in credit.links:
        children.append(
            u.button(
                title,
                lambda w, address=url, caption=title, text=summary: on_open_url(address, caption, text),
                compact=True,
            )
        )
    return children


def build_example_sources_page(
    model: ExampleSourcesModel,
    *,
    review_rows: list,
    provenance_builder: Callable[[dict, tuple[str, str]], list],
    on_open_lexical_sources: Callable[[str], None],
) -> list:
    children = [
        u.label("例句资料", size=18),
        *build_sentence_source_widgets(model.sentence_items),
        *review_rows,
    ]
    for entry in model.entries:
        if entry.kind == "lexical_button":
            children.append(
                u.button(
                    entry.title,
                    lambda w, eid=entry.key: on_open_lexical_sources(eid),
                    compact=True,
                )
            )
        elif entry.kind == "lexical_label":
            children.append(u.label(entry.title, size=13, color=u.MUTED))
        else:
            children.append(u.label(entry.title))
            if entry.url:
                children.append(u.label(entry.url, size=12, color=u.MUTED))
    for snapshot in model.provenance_snapshots:
        children.extend(provenance_builder(snapshot, model.shown_review_pair))
    if model.is_local_only:
        children.append(u.label("本机添加的例句。"))
    return children


def build_lexical_sources_page(
    model: LexicalSourcesModel,
    *,
    sentence_source_widgets: list,
    natural_label,
    natural_review_rows: list,
    order_rows: list,
    on_open_url: Callable[[str, str, str], None],
) -> list:
    children = [
        u.label("审校与来源", size=19, bold=True),
        *sentence_source_widgets,
        u.label("模型逐句语义审校，未代替母语编辑认证。存疑关联不会加入课程例句。", size=13, color=u.MUTED),
    ]
    children[0]._feedback_fragment = deepcopy(model.review_fragment)
    if model.notes:
        children.append(u.label(model.notes, size=14))
    children.extend([
        u.label(model.jp_status_heading, bold=True),
        u.label(model.original_jp, text_role="study", size=17),
    ])
    if model.jp_reason:
        children.append(u.label(model.jp_reason, size=14))
    if model.current_jp:
        children.extend([
            u.label("本版日语", size=13),
            u.label(model.current_jp, text_role="study", size=17),
        ])
    children.append(natural_label)
    children.extend(natural_review_rows)
    children.extend(order_rows)
    if model.zh_reason:
        children.append(u.label("中文译文待核：" + model.zh_reason, size=14, color=u.MUTED))
    for tr in model.translations:
        children.extend([
            u.label(tr.status_heading, size=13, bold=True),
            u.label(tr.original_text, size=15),
        ])
        if tr.corrected_text:
            children.append(u.label(tr.corrected_text, size=15))
        if tr.reason:
            children.append(u.label(tr.reason, size=14, color=u.MUTED))
        children.extend(build_lexical_source_credit_widgets(tr.credit, on_open_url=on_open_url))
    for assoc in model.associations:
        children.append(u.label(assoc.caption, size=14))
        if assoc.reading_pending_note:
            children.append(u.label("具体读法未定，暂不接入课程例句。", size=13, color=u.MUTED))
    children.extend(build_lexical_source_credit_widgets(model.source_credit, on_open_url=on_open_url))
    if model.ai_generated_note:
        children.append(u.label("原例句由模型编写；本版保留原始文本与审校记录。", size=13, color=u.MUTED))
    for url in model.verify_urls:
        children.append(
            u.button(
                "核对资料",
                lambda w, address=url: on_open_url(address, "核对资料", "例句审校依据"),
                compact=True,
            )
        )
    return children


def build_lexical_provenance_widgets(
    model: LexicalProvenanceModel,
    *,
    natural_label,
    natural_review_rows: list,
    order_rows: list,
    on_open_url: Callable[[str, str, str], None],
) -> list:
    children = [
        u.label("词库例句来源 · " + model.review_id, size=15, bold=True),
        u.label("原始日语", size=13),
        u.label(model.original_jp, text_role="study", size=17),
    ]
    children[0]._feedback_fragment = deepcopy(model.fragment)
    children.extend(build_lexical_source_credit_widgets(model.original_credit, on_open_url=on_open_url))
    if model.reviewed_jp:
        children.extend([
            u.label("审校后日语", size=13),
            u.label(model.reviewed_jp, text_role="study", size=17),
        ])
    for heading, text, credit in model.translations:
        children.extend([u.label(heading, size=13), u.label(text, size=15)])
        children.extend(build_lexical_source_credit_widgets(credit, on_open_url=on_open_url))
    if model.chinese_translation:
        if natural_label is not None:
            children.append(natural_label)
            if model.show_review_rows:
                children.extend(natural_review_rows)
            children.extend(order_rows)
        else:
            children.append(u.label("审校后中文：" + model.chinese_translation, size=15))
    if model.notes:
        children.append(u.label(model.notes, size=14))
    for url in model.verify_urls:
        children.append(
            u.button(
                "核对资料",
                lambda w, address=url: on_open_url(address, "核对资料", "例句审校依据"),
                compact=True,
            )
        )
    return children


def build_target_picker_page(
    model: TargetPickerPageModel,
    *,
    query_input,
    on_search: Callable[..., None],
    on_pick_target: Callable[[str], None],
    on_prev: Callable[..., None],
    on_next: Callable[..., None],
) -> list:
    children = [query_input, u.button("搜索", on_search, compact=True)]
    if model.total is not None:
        caption = f"可选 {model.total} 项"
        if model.items:
            caption += f" · 当前第 {model.offset + 1} 至 {model.offset + len(model.items)} 项"
        children.append(u.label(caption, size=13))
    for item in model.items:
        children.append(
            u.button(
                item.title,
                lambda w, target=item.target_id: on_pick_target(target),
                multiline=True,
            )
        )
    if model.has_prev:
        children.append(u.button("上一页", on_prev))
    if model.has_next:
        children.append(u.button("下一页", on_next))
    return children
