"""Pure display/formatting helpers for material study, references and share inbox (design 13, S7.3)."""
from __future__ import annotations

import json

from .model import (
    ADMISSION_ABILITY_LABELS,
    ENROLLMENT_ABILITY_LABELS,
    REFERENCE_LABELS,
    REFERENCE_STATES,
    AdmissionAbilityOption,
    AdmissionItemModel,
    AdmissionPageModel,
    CandidateFactsModel,
    EnrollmentAbilityOption,
    EnrollmentActionModel,
    EnrollmentPageModel,
    EnrollmentTargetModel,
    MaterialActionsModel,
    ReferenceCheckField,
    ReferenceClaimFormModel,
    ReferenceClaimRow,
    ReferenceSourceFormModel,
    ReferencesPageModel,
    SelectionPageModel,
    SelectionParagraph,
    SenseCandidateGroup,
    SenseOptionItem,
    SensesPageModel,
    ShareInboxItem,
    ShareInboxModel,
    StudyLessonModel,
)


PAGE_SIZE = 12


def pending_share_count(rows) -> int:
    return sum(row["status"] == "pending" for row in rows)


def build_share_inbox_model(rows, *, offset: int = 0, sync_error: bool = False) -> ShareInboxModel:
    page_rows = rows[offset:offset + PAGE_SIZE]
    items = tuple(
        ShareInboxItem(
            identity=row["id"],
            preview=row["text"][:100],
            action_label="继续编辑" if row["status"] == "opened" else "编辑并解析",
        )
        for row in page_rows
    )
    return ShareInboxModel(
        sync_error=bool(sync_error),
        items=items,
        offset=offset,
        total=len(rows),
        has_prev=bool(offset),
        has_next=offset + PAGE_SIZE < len(rows),
    )


def selection_scope_caption(full_text: str, selection: dict, chosen_text: str) -> str:
    if chosen_text == full_text:
        return "发送全文"
    return f"只发送所选 {len(selection['spans'])} 段，共 {len(chosen_text)} 字"


def build_selection_page_model(text: str, paragraph_ranges, saved_spans) -> SelectionPageModel:
    paragraphs = tuple(
        SelectionParagraph(
            text=text[start:end],
            start=start,
            end=end,
            checked=any(span["start"] <= start and end <= span["end"] for span in saved_spans),
        )
        for start, end in paragraph_ranges
    )
    return SelectionPageModel(paragraphs=paragraphs)


def import_error_message(phase: str) -> str:
    if phase == "save":
        return "文本已读入，但保存未完成；当前输入已保留，请重试。"
    if phase == "decode":
        return "未能导入。请选择 UTF-8 文本，最多 4000 字、16,000 字节。"
    return "未能读取文件，请重试。"


def classify_enrollment_action(
    ready: dict,
    state: dict | None,
    *,
    proposal_id: str | None = None,
    has_admission_options: bool = False,
) -> EnrollmentActionModel:
    same_targets = state is None or set(ready["target_ids"]) <= set(state["target_ids"])
    if ready["ready"] and same_targets:
        return EnrollmentActionModel(kind="enroll")
    if any(row.get("reason") == "not_retained" for row in ready["blocked"]):
        return EnrollmentActionModel(kind="retain", proposal_id=proposal_id)
    if has_admission_options:
        return EnrollmentActionModel(kind="admission")
    return EnrollmentActionModel(kind="blocked")


def build_material_actions_model(
    *,
    has_sense_options: bool,
    has_targets: bool,
    check_count: int,
    has_state: bool,
    episode: dict | None,
    extension_count: int,
    extra_check_count: int,
) -> MaterialActionsModel:
    if not has_targets and not check_count:
        return MaterialActionsModel(
            show_sense_button=has_sense_options,
            has_study_or_check=False,
        )
    if episode and episode["status"] in {"completed", "stopped", "budget"}:
        check_label = "查看检查结果"
    elif episode:
        check_label = "继续材料检查"
    else:
        check_label = "先检查，再决定"
    return MaterialActionsModel(
        show_sense_button=has_sense_options,
        has_study_or_check=True,
        check_count=check_count,
        check_label=check_label,
        has_targets=has_targets,
        study_label="继续看讲解" if has_state else "先看讲解",
        extension_count=extension_count,
        extra_check_count=extra_check_count,
    )


def build_candidate_facts_model(item: dict) -> CandidateFactsModel:
    return CandidateFactsModel(
        title=item["title"],
        meaning=item["meaning"],
        reading=item["reading"] or "",
    )


def build_admission_page_model(options) -> AdmissionPageModel:
    items = []
    for option in options:
        item = option["item"]
        abilities = tuple(
            AdmissionAbilityOption(ability=ability, label=ADMISSION_ABILITY_LABELS[ability])
            for ability in option["abilities"]
        )
        if not abilities:
            continue
        chosen_abilities = {opt.ability for opt in abilities}
        waiting = [
            ADMISSION_ABILITY_LABELS[ability]
            for ability in item["abilities"]
            if ability in ADMISSION_ABILITY_LABELS and ability not in chosen_abilities
        ]
        items.append(
            AdmissionItemModel(
                candidate_id=option["candidate_id"],
                title=item["title"],
                meaning=item["meaning"],
                abilities=abilities,
                waiting_text=("、".join(waiting) + "暂不加入") if waiting else None,
            )
        )
    return AdmissionPageModel(items=tuple(items))


def format_admission_status(preview: dict) -> str:
    prerequisites = len(set(preview["to_enroll"]) - {edge["canonical_id"] for edge in preview["mappings"]})
    return ("会先学习所需前置内容。" if prerequisites else "") + "已有记录和复习时间保持不变。"


def build_study_lesson_model(identity: str, state: dict, row: dict) -> StudyLessonModel:
    item = row["item"]
    index = sum(entry["completed_at"] is not None for entry in state["lessons"]) + 1
    return StudyLessonModel(
        progress_text=f"{index}/{len(state['lessons'])}",
        feedback_fragment={
            "kind": "material_prelearn",
            "workflow_id": identity,
            "target_id": item["id"],
            "revision": item["revision"],
            "lesson_sha256": row["sha256"],
        },
        dictionary_only=bool(item.get("dictionary_only")),
        title=item["title"],
        reading=item.get("reading") or "",
        meaning=item.get("meaning") or "",
        show_dictionary_note=not bool(item.get("material_fact_scope")),
    )


def build_enrollment_page_model(preview: dict, targets_with_admitted) -> EnrollmentPageModel:
    added = len(preview["to_enroll"])
    prerequisites = len(set(preview["to_enroll"]) - set(preview["target_ids"]))
    if added:
        message = f"将加入 {added} 项" + (f"，其中 {prerequisites} 项是所需前置内容。" if prerequisites else "。")
    else:
        message = "相关内容已在学习计划中，原记录和到期时间保持不变。"

    items = []
    any_enabled = False
    for item, has_existing, admitted in targets_with_admitted:
        options = []
        for ability in item["abilities"]:
            enabled = ability not in admitted
            if enabled:
                any_enabled = True
            options.append(
                EnrollmentAbilityOption(
                    ability=ability,
                    label=ENROLLMENT_ABILITY_LABELS.get(ability, ability),
                    checked=not has_existing or ability in admitted,
                    enabled=enabled,
                )
            )
        items.append(
            EnrollmentTargetModel(
                target_id=item["id"],
                title=item["title"],
                text_role="study" if item["family"] == "word" else "ui",
                abilities=tuple(options),
            )
        )
    if not added and any_enabled:
        message = "选择要补充学习的能力。"
    return EnrollmentPageModel(
        message=message,
        items=tuple(items),
        confirm_label="加入并继续学习" if added else "确认并继续学习",
    )


def build_senses_page_model(rows) -> SensesPageModel:
    groups = []
    for row_index, row in enumerate(rows):
        candidate = row["candidate"]
        options = []
        for index, option in enumerate(row["options"], 1):
            item, source = option["item"], option["source"]
            selected = bool(row["selected"] and row["selected"]["source"] == source)
            extra = " / ".join(text for text in item.get("accepted_meanings", []) if text != item["meaning"])
            caption = f"{'✓ ' if selected else ''}{index}. {item['reading']} · {item['meaning']}"
            if extra:
                caption += "\n" + extra
            options.append(SenseOptionItem(source_id=source["id"], caption=caption))
        groups.append(
            SenseCandidateGroup(
                row_index=row_index,
                title=candidate["title"],
                meaning=candidate["meaning"],
                options=tuple(options),
            )
        )
    return SensesPageModel(groups=tuple(groups))


def build_references_page_model(
    proposal: dict,
    latest: dict,
    sources,
    claim_rows,
    *,
    has_sense_options: bool,
    offset: int = 0,
) -> ReferencesPageModel:
    titles = {row["id"]: row["title"] for row in proposal["items"]}
    titles.update({row["id"]: row["text"] for row in proposal["example_pack"]["examples"]})
    marks = {"supported": "✓", "contradicted": "!", "pending": "○"}
    rendered = []
    for row in claim_rows[offset:offset + PAGE_SIZE]:
        old = latest.get(row["id"])
        status = old["status"] if old else "pending"
        name = titles.get(row["object_id"], "例句关联")[:40]
        facet = REFERENCE_LABELS.get(row["facet"], row["facet"])
        rendered.append(ReferenceClaimRow(claim_id=row["id"], caption=f"{marks[status]} {name} · {facet}"))
    return ReferencesPageModel(
        show_sense_button=has_sense_options,
        source_count_text=f"{len(sources)} 份参考 · 逐项核对后才用于学习",
        rows=tuple(rendered),
        offset=offset,
        has_prev=bool(offset),
        has_next=offset + PAGE_SIZE < len(claim_rows),
    )


def build_reference_source_form_model(old: dict) -> ReferenceSourceFormModel:
    return ReferenceSourceFormModel(
        label=old.get("label", ""),
        locator=old.get("locator", ""),
        text=old.get("text", ""),
    )


def build_reference_source_draft_payload(label: str, locator: str, text: str) -> dict[str, str]:
    return {
        "label": (label or "")[:400],
        "locator": (locator or "")[:1600],
        "text": (text or "")[:32000],
    }


def format_claim_value(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)


def _state_label_for(status_value: str | None) -> str:
    return next((k for k, v in REFERENCE_STATES.items() if v == status_value), "仍待核实")


def build_reference_claim_form_model(
    *,
    expected: dict,
    claim: dict,
    sources,
    old: dict | None,
    draft: dict,
    check_items: dict[str, str],
    model_note: str | None,
) -> ReferenceClaimFormModel:
    source_labels = ("请选择参考", *(f"{i + 1}. {row['label']}" for i, row in enumerate(sources)))
    source_texts = tuple(row["text"] for row in sources)

    source_index = -1
    excerpt = ""
    state_label = _state_label_for(old["status"] if old else "pending")
    reason = ""
    comparison = ""
    check_values = {key: (old["checks"][key] if old else "") for key in check_items}

    if old:
        reason = old["reason"]
        comparison = old["model_comparison"]
        if old["citations"]:
            citation = old["citations"][0]
            found = next((i for i, row in enumerate(sources) if row["id"] == citation["source_id"]), None)
            if found is not None:
                source_index = found
                excerpt = citation["quote"]

    if draft:
        found = next((i for i, row in enumerate(sources) if row["id"] == draft.get("source_id")), None)
        source_index = found if found is not None else -1
        excerpt = draft.get("excerpt", "")
        reason = draft.get("reason", "")
        comparison = draft.get("comparison", "")
        state_label = _state_label_for(draft.get("status"))
        for key in check_items:
            check_values[key] = draft.get("checks", {}).get(key, "")

    initial_reference_text = source_texts[source_index] if source_index >= 0 else ""
    stale_notice = (
        "核对记录已更新。已恢复未提交草稿，请重新核对后保存。"
        if draft and draft.get("expected") != expected
        else None
    )
    return ReferenceClaimFormModel(
        facet_label=REFERENCE_LABELS.get(claim["facet"], claim["facet"]),
        claim_value_text=format_claim_value(claim["value"]),
        source_labels=source_labels,
        source_texts=source_texts,
        initial_source_index=source_index,
        initial_reference_text=initial_reference_text,
        initial_excerpt=excerpt,
        initial_state_label=state_label,
        initial_reason=reason,
        initial_comparison=comparison,
        check_fields=tuple(
            ReferenceCheckField(key=key, label=label, value=check_values[key])
            for key, label in check_items.items()
        ),
        model_note=model_note or None,
        stale_draft_notice=stale_notice,
    )


def build_reference_claim_draft_payload(
    *,
    expected: dict,
    sources,
    source_index: int,
    excerpt: str,
    state_label: str,
    reason: str,
    comparison: str,
    check_values: dict[str, str],
) -> dict:
    return {
        "expected": expected,
        "source_id": sources[source_index]["id"] if source_index >= 0 else None,
        "excerpt": (excerpt or "")[:32000],
        "status": REFERENCE_STATES[state_label],
        "reason": (reason or "")[:4000],
        "comparison": (comparison or "")[:4000],
        "checks": {key: (val or "")[:4000] for key, val in check_values.items()},
    }


def build_claim_citations(sources, source_index: int, quote: str) -> list[dict]:
    quote = quote or ""
    if source_index < 0 or not quote:
        return []
    row = sources[source_index]
    start = row["text"].find(quote)
    return [{"source_id": row["id"], "start": start, "end": start + len(quote), "quote": quote}]
