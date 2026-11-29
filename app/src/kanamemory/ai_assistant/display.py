"""Pure presentation & view-model builders for AI assistant screens (Design 13 S7.5b)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from datetime import datetime
import json
from typing import Any

from ..library_search import readings_of, romaji_matches, romaji_needle
from .model import (
    AICandidatePageModel,
    AICenterPageModel,
    AIFeedbackPageModel,
    AIFormPageModel,
    AIInboxPageModel,
    AIInboxRowModel,
    AIPracticeDonePageModel,
    AIProposalPageModel,
    AIQuestionChoiceModel,
    AIQuestionPageModel,
    AIQuestionPreviewPageModel,
    AITargetPickerPageModel,
    AITargetRowModel,
    CandidateKindSectionModel,
    CandidateQuestionCardModel,
    GENERATION_ERROR_CODES,
    MaterialRevisionPageModel,
    MaterialSourceCopiesPageModel,
    MaterialTaskListItemModel,
    MaterialTaskPageModel,
    MaterialTasksPageModel,
    MaterialUsageItemRow,
    MaterialUsagePageModel,
    MaterialVerificationPageModel,
    ProposalExampleCardModel,
    ProposalItemCardModel,
    ProposalRefModel,
    ProposalRelatedTargetModel,
    RetainedTargetActionModel,
    RevisionChangeCardModel,
    RevisionConflictRowModel,
    SourceCopyOwnerButton,
    SourceCopyRowModel,
    VerificationClaimRowModel,
)

TASK_STATUS_LABELS = {
    "queued": "等待生成",
    "running": "正在生成",
    "awaiting_review": "材料待核验",
    "completed": "核验已记录",
    "failed": "任务未完成",
    "cancelled": "已取消",
    "transport_unknown": "上次请求结果不明",
}

VERIFICATION_FACET_LABELS = {
    "family": "类别",
    "domain": "领域",
    "title": "写法",
    "reading": "读法",
    "meaning": "词义",
    "instruction": "讲解",
    "depends_on": "前置内容",
    "question_templates": "配套题目",
    "accent": "调号",
    "text": "日文",
    "translation": "译文",
    "order_translation": "语序译文",
    "target_id": "关联学习项",
    "spans": "关联片段",
    "hint": "提示",
    "explanation": "关联说明",
}

VERIFICATION_STATE_LABELS = {
    "supported": "已有核据",
    "unknown": "待核",
    "needs_review": "仍需核实",
    "contradicted": "有冲突",
    "stale": "依据已变更",
}

PROPOSAL_STATUS_LABELS = {
    "pending": "待确认",
    "kept": "已保留",
    "discarded": "已舍弃",
}

FORM_TITLES = {
    "questions": "按已学内容出题",
    "examples": "生成例句",
    "analyze": "解析日文",
}


def material_field_text(value: Any) -> str:
    if isinstance(value, dict):
        return "\n".join(material_field_text(v) for v in value.values())
    if isinstance(value, list):
        return "\n".join(material_field_text(v) for v in value)
    return "待核" if value is None else str(value)


def material_task_status(job: Mapping[str, Any]) -> str:
    prefix = "文本解析" if job["request"]["mode"] == "analyze" else "生成例句"
    return prefix + " · " + TASK_STATUS_LABELS[job["status"]]


def format_budget_line(budget: Mapping[str, Any], spent: Mapping[str, Any]) -> str:
    suffix = "（含预留）" if spent["unknown"] else ""
    return (
        f"调用额度 {spent['tokens']:,}/{budget['limits']['tokens']:,} token · "
        f"费用估算 ${spent['microusd'] / 1000000:.3f}/${budget['limits']['microusd'] / 1000000:.2f}"
        + suffix
    )


def rank_analyze_catalog(
    items: Sequence[Mapping[str, Any]],
    source: str,
    enrolled_ids: set[str] | frozenset[str],
) -> list[dict[str, Any]]:
    def relevance(item: Mapping[str, Any]) -> tuple[int, bool, str]:
        match = max(
            (
                len(str(item[key]))
                for key in ("title", "reading", "hiragana", "katakana")
                if item.get(key) and str(item[key]) in source
            ),
            default=0,
        )
        return (-match, item["id"] not in enrolled_ids, item["id"])

    ordered = sorted(items, key=relevance)
    keys = ("id", "revision", "family", "title", "reading", "meaning", "reference_only")
    return [{key: item.get(key) for key in keys} for item in ordered[:100]]


def filter_target_items(items: Sequence[Mapping[str, Any]], query: str) -> list[Mapping[str, Any]]:
    stripped = query.strip()
    needle = stripped.casefold()
    romaji = romaji_needle(query)
    return [
        item
        for item in items
        if not stripped
        or needle in " ".join(str(item.get(key, "")) for key in ("title", "meaning", "reading")).casefold()
        or romaji_matches(romaji, readings_of(item))
    ]


def classify_generation_error(
    exc: BaseException,
    request: Mapping[str, Any],
    response: Any,
) -> tuple[dict[str, Any], str, bool]:
    validation_failure = isinstance(exc, (ValueError, TypeError))
    code = getattr(exc, "code", None)
    if not isinstance(code, str) or code not in GENERATION_ERROR_CODES:
        code = "validation_error" if validation_failure else "generation_error"
    evidence: dict[str, Any] = {"kind": "ai_generation_failure", "request": request, "error_code": code}
    if validation_failure:
        evidence["validation_error"] = str(exc)[:2000]
    if response is not None:
        evidence["response_candidate"] = response
    fallback = getattr(exc, "user_message", None) or (
        "生成内容未通过检查，请重试或调整输入。"
        if validation_failure
        else "生成未完成，请检查 AI 服务后重试。已有内容和练习保持不变。"
    )
    return evidence, fallback, validation_failure


def format_validation_detail_message(fallback: str, sanitized_fragment: Mapping[str, Any], *, is_validation: bool, has_response: bool) -> str:
    if is_validation and has_response:
        detail = sanitized_fragment.get("validation_error", "")
        if isinstance(detail, str) and detail:
            return "生成内容未通过检查：\n" + detail[:220]
    return fallback


def build_usage_page_model(
    proposal_id: str,
    proposal: Mapping[str, Any],
    state: Mapping[str, Any],
    *,
    is_allowed: Callable[[str, str], bool],
) -> MaterialUsagePageModel:
    objects = {
        "items": proposal["items"],
        **{group: proposal["example_pack"][group] for group in ("examples", "references")},
    }
    labels = {"items": "学习项", "examples": "例句", "references": "关联"}
    rows: list[MaterialUsageItemRow] = []
    for group, group_rows in objects.items():
        for row in group_rows:
            name = row.get("title") or row.get("text") or "／".join(s["quote"] for s in row.get("spans", []))
            active = is_allowed(group, row["id"])
            rows.append(
                MaterialUsageItemRow(
                    group=group,
                    item_id=row["id"],
                    label=labels[group] + " · " + name + ("  ✓" if active else "  −"),
                )
            )
    managed = state["managed"]["examples"]
    has_unmanaged = any(
        proposal["decisions"]["examples"][r["id"]] == "kept" and r["id"] not in managed
        for r in proposal["example_pack"]["examples"]
    )
    return MaterialUsagePageModel(
        proposal_id=proposal_id,
        generation=state["generation"],
        rows=tuple(rows),
        has_unmanaged_kept_examples=has_unmanaged,
    )


def build_source_copies_page_model(
    proposal_id: str,
    candidates: Sequence[Mapping[str, Any]],
    *,
    offset: int,
    known_proposals: Mapping[str, Mapping[str, Any]],
    is_owner_allowed: Callable[[Mapping[str, Any], str, str], bool],
    usage_sha256: str,
) -> MaterialSourceCopiesPageModel:
    shown = list(candidates[offset : offset + 12])
    rows: list[SourceCopyRowModel] = []
    for row in shown:
        obj = row["snapshot"]
        name = obj.get("text") or "／".join(s["quote"] for s in obj.get("spans", []))
        switch_label = ("正文 · " if row["group"] == "examples" else "关联 · ") + name
        status = (
            "尚未确定副本用法"
            if row["external"] is None
            else "独立保留副本"
            if row["external"]
            else "随来源使用"
        )
        owners: list[SourceCopyOwnerButton] = []
        for owner in row["owners"]:
            owner_proposal = known_proposals[owner["id"]]
            stamp = datetime.fromisoformat(owner_proposal["created_at_utc"]).astimezone().strftime("%m-%d %H:%M")
            owner_status = "仍在使用" if is_owner_allowed(owner_proposal, row["group"], row["id"]) else "已停止使用"
            owners.append(SourceCopyOwnerButton(label=f"{stamp} · {owner_status}", proposal_id=owner_proposal["id"]))
        rows.append(
            SourceCopyRowModel(
                group=row["group"],
                item_id=row["id"],
                switch_label=switch_label,
                status_text=status,
                owners=tuple(owners),
            )
        )
    fragment = {
        "kind": "material_source_copies",
        "proposal_id": proposal_id,
        "rows": shown,
        "usage_sha256": usage_sha256,
    }
    return MaterialSourceCopiesPageModel(
        proposal_id=proposal_id,
        offset=offset,
        total_candidates=len(candidates),
        rows=tuple(rows),
        feedback_fragment=fragment,
    )


def build_revision_page_model(
    identity: str,
    record: Mapping[str, Any] | None,
    conflicts: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]],
) -> MaterialRevisionPageModel:
    fragment = {
        "kind": "material_revision",
        "workflow_id": identity,
        "request_sha256": record["request_sha256"] if record else None,
        "child_id": record["child_id"] if record else None,
    }
    if record:
        issues = {row["claim_id"]: row for row in record["request"]["issues"]}
        changes: list[RevisionChangeCardModel] = []
        for change in (record["response"] or {}).get("changes", []):
            issue = issues[change["claim_id"]]
            heading = issue["context"].get("title") or issue["context"].get("text") or "关联内容"
            changes.append(
                RevisionChangeCardModel(
                    heading=heading,
                    note=change["note"],
                    before_text="原内容：" + material_field_text(issue["before"]),
                    suggested_text="建议：" + material_field_text(json.loads(change["value_json"])),
                )
            )
        return MaterialRevisionPageModel(
            identity=identity,
            feedback_fragment=fragment,
            has_record=True,
            changes=tuple(changes),
            child_id=record["child_id"],
            has_response=record["response"] is not None,
            conflicts=(),
            truncated_conflicts=False,
        )
    conflict_rows: list[RevisionConflictRowModel] = []
    truncated = False
    for index, (claim, finding) in enumerate(conflicts):
        if index >= 32:
            truncated = True
            break
        conflict_rows.append(
            RevisionConflictRowModel(
                claim_id=claim["id"],
                value_text=material_field_text(claim["value"]),
                checked=index < 8,
                note=finding["note"],
            )
        )
    return MaterialRevisionPageModel(
        identity=identity,
        feedback_fragment=fragment,
        has_record=False,
        changes=(),
        child_id=None,
        has_response=False,
        conflicts=tuple(conflict_rows),
        truncated_conflicts=truncated,
    )


def build_tasks_page_model(jobs: Sequence[Mapping[str, Any]], *, offset: int) -> MaterialTasksPageModel:
    items = tuple(
        MaterialTaskListItemModel(
            job_id=job["id"],
            label=datetime.fromisoformat(job["created_at"]).astimezone().strftime("%m-%d %H:%M")
            + " · "
            + material_task_status(job),
        )
        for job in jobs[offset : offset + 12]
    )
    return MaterialTasksPageModel(offset=offset, total_jobs=len(jobs), items=items)


def build_task_page_model(
    identity: str,
    job: Mapping[str, Any],
    *,
    budget_line: str | None,
    proposal: Mapping[str, Any] | None,
    report: Mapping[str, Any] | None,
    has_revision: bool,
    has_conflicts: bool,
) -> MaterialTaskPageModel:
    proposal_summary = (
        f"{len(proposal['items'])} 个学习项 · {len(proposal['example_pack']['examples'])} 条例句"
        if proposal
        else None
    )
    report_summary = None
    can_start_review = False
    if report is not None:
        supported = sum(row["status"] == "supported" for row in report["claims"])
        report_summary = f"{supported} 项已有核据 · {len(report['claims']) - supported} 项待核"
        can_start_review = bool(
            job["status"] == "awaiting_review"
            and not job.get("revision_of")
            and report["review_request"]["questions"]
        )
    can_start_revision = bool(
        report is not None and not has_revision and job["status"] == "completed" and has_conflicts and not job.get("revision_of")
    )
    fragment = {
        "kind": "material_workflow",
        "workflow_id": job["id"],
        "request_hash": job["request_hash"],
        "status": job["status"],
        "proposal_id": job["proposal_id"],
    }
    return MaterialTaskPageModel(
        identity=identity,
        status_heading=material_task_status(job),
        feedback_fragment=fragment,
        budget_line=budget_line,
        proposal_id=job["proposal_id"] if proposal else None,
        proposal_summary=proposal_summary,
        has_report=report is not None,
        report_summary=report_summary,
        can_start_review=can_start_review,
        has_revision=has_revision,
        can_start_revision=can_start_revision,
        revision_of=job.get("revision_of"),
        is_transport_unknown=job["status"] == "transport_unknown",
        is_running=job["status"] == "running",
    )


def build_verification_page_model(
    identity: str,
    claims: Sequence[Mapping[str, Any]],
    *,
    offset: int,
) -> MaterialVerificationPageModel:
    rows = tuple(
        VerificationClaimRowModel(
            heading=VERIFICATION_FACET_LABELS.get(claim["facet"], claim["facet"])
            + " · "
            + VERIFICATION_STATE_LABELS[claim["status"]],
            model_note=claim["model_note"] or None,
        )
        for claim in claims[offset : offset + 12]
    )
    return MaterialVerificationPageModel(identity=identity, offset=offset, total_claims=len(claims), rows=rows)


def build_center_page_model(
    *,
    shared_count: int,
    is_android: bool,
    has_jobs: bool,
    remaining_questions: int,
    has_preview: bool,
    has_unfinished_input: bool,
    pending_proposals_count: int,
) -> AICenterPageModel:
    return AICenterPageModel(
        show_shared_button=bool(shared_count or is_android),
        shared_button_label=f"分享文本（{shared_count} 份）" if shared_count else "分享文本",
        has_jobs=has_jobs,
        remaining_questions=remaining_questions,
        has_preview=has_preview,
        has_unfinished_input=has_unfinished_input,
        pending_proposals_count=pending_proposals_count,
    )


def build_target_picker_model(
    items: Sequence[Mapping[str, Any]],
    *,
    query: str,
    offset: int,
) -> AITargetPickerPageModel:
    filtered = filter_target_items(items, query)
    rows = tuple(
        AITargetRowModel(item_id=item["id"], label=item["title"] + " · " + item.get("meaning", ""))
        for item in filtered[offset : offset + 12]
    )
    return AITargetPickerPageModel(query=query, offset=offset, total_items=len(filtered), rows=rows)


def build_form_page_model(
    mode: str,
    *,
    target: Mapping[str, Any] | None,
    saved: Mapping[str, Any],
    available_targets_count: int | None,
) -> AIFormPageModel:
    if target and target.get("instruction_status") == "instruction_missing":
        minimum = target.get("minimum_examples", 10)
        retained_count = target.get("retained_body_example_count", target.get("retained_example_count", 0))
        default_count = str(max(1, min(10, minimum - retained_count)))
    else:
        default_count = "3"
    return AIFormPageModel(
        mode=mode,
        screen_title=FORM_TITLES[mode],
        target_title=target["title"] if target else None,
        target_text_role="study" if target and target["family"] == "word" else "ui",
        available_targets_count=available_targets_count,
        source_text=str(saved.get("source_text", "")),
        count_value=str(saved.get("count", default_count)),
        count_placeholder="1—8" if mode == "analyze" else "1—10",
        count_label="题数" if mode == "questions" else "例句数" if mode == "examples" else "最多建议的新学习项",
        topic_value=str(saved.get("topic", "")),
        generate_label="生成题目" if mode == "questions" else "生成例句" if mode == "examples" else "解析并建议",
    )


def build_inbox_page_model(
    proposals: Sequence[Mapping[str, Any]],
    *,
    show_all: bool,
    offset: int,
) -> AIInboxPageModel:
    rows = []
    for proposal in proposals[offset : offset + 12]:
        name = "文本解析" if proposal["mode"] == "text" else "生成例句"
        label = f"{name} · {len(proposal['items'])} 个学习项 · {len(proposal['example_pack']['examples'])} 条例句"
        rows.append(AIInboxRowModel(proposal_id=proposal["id"], label=label))
    return AIInboxPageModel(show_all=show_all, offset=offset, total_proposals=len(proposals), rows=tuple(rows))


def build_retained_target_actions(
    item_id: str,
    retained: Mapping[str, Any] | None,
    *,
    is_enrolled: bool,
    can_teach: bool,
) -> tuple[RetainedTargetActionModel, ...]:
    actions: list[RetainedTargetActionModel] = []
    if retained:
        count, minimum = retained["retained_example_count"], retained["minimum_examples"]
        if is_enrolled:
            actions.append(RetainedTargetActionModel(kind="label", text="已加入学习计划。", size=13))
        elif not retained["instruction_missing"]:
            if can_teach:
                actions.append(RetainedTargetActionModel(kind="enroll", text="加入学习计划", item_id=item_id, primary=True))
            else:
                actions.append(RetainedTargetActionModel(kind="label", text="例句已齐备，内容仍待核验。", size=13))
        else:
            body_count = retained.get("retained_body_example_count", count)
            pending_count = retained.get("pending_example_count", 0)
            text = f"已保留 {body_count} 条例句"
            if pending_count:
                text += f"；{pending_count} 条关联待核"
            actions.append(RetainedTargetActionModel(kind="label", text=text + "。", size=12))
            if body_count < minimum:
                actions.append(RetainedTargetActionModel(kind="more_examples", text="继续补充例句", item_id=item_id))
    actions.append(RetainedTargetActionModel(kind="view", text="查看学习项", item_id=item_id, compact=True))
    return tuple(actions)


def build_proposal_page_model(
    proposal_id: str,
    proposal: Mapping[str, Any],
    *,
    original_segments: Any,
    known: Mapping[str, Mapping[str, Any]],
    related_target_ids: Sequence[str],
    eligible_refs: set[str] | frozenset[str],
    active_refs: set[str] | frozenset[str],
    retained_actions_for: Callable[[str], tuple[RetainedTargetActionModel, ...]],
) -> AIProposalPageModel:
    fragment: dict[str, Any] = {"kind": "ai_proposal", "proposal": deepcopy(dict(proposal))}
    if original_segments is not None:
        fragment["original_segments"] = original_segments

    item_cards: list[ProposalItemCardModel] = []
    for item in proposal["items"]:
        state = proposal["decisions"]["items"].get(item["id"], "pending")
        item_cards.append(
            ProposalItemCardModel(
                item_id=item["id"],
                title=item["title"],
                text_role="study" if item["family"] == "word" else "ui",
                summary=item.get("meaning", item.get("instruction", {}).get("summary", "")),
                status_text=PROPOSAL_STATUS_LABELS[state],
                is_pending=state == "pending",
                retained_actions=retained_actions_for(item["id"]) if state == "kept" else (),
            )
        )

    related_cards: list[ProposalRelatedTargetModel] = []
    for identity in related_target_ids:
        item = known.get(identity)
        if item:
            related_cards.append(
                ProposalRelatedTargetModel(
                    item_id=identity,
                    title=item["title"],
                    text_role="study" if item["family"] in {"word", "kana"} else "ui",
                    retained_actions=retained_actions_for(identity),
                )
            )

    pack = proposal["example_pack"]
    activate: list[str] = []
    example_cards: list[ProposalExampleCardModel] = []
    for example in pack["examples"]:
        state = proposal["decisions"]["examples"].get(example["id"], "pending")
        refs = [ref for ref in pack["references"] if ref["example_id"] == example["id"]]
        ref_models: list[ProposalRefModel] = []
        for ref in refs:
            target = known.get(ref["target_id"], {})
            quote = "／".join(span["quote"] for span in ref["spans"])
            header = quote + " · " + target.get("title", "关联用法")
            ref_state = proposal["decisions"]["references"][ref["id"]]
            switch_label = None
            switch_default = False
            kept_status = None
            if ref_state == "pending" and state != "discarded":
                is_eligible = ref["id"] in eligible_refs
                switch_label = "保留此关联" + ("" if is_eligible else "（待核）")
                switch_default = is_eligible
            elif ref_state == "kept":
                kept_status = "关联已启用" if ref["id"] in active_refs else "关联已保留，尚未启用"
                if ref["id"] not in active_refs and ref["id"] in eligible_refs:
                    activate.append(ref["id"])
            ref_models.append(
                ProposalRefModel(
                    ref_id=ref["id"],
                    header=header,
                    explanation=ref.get("explanation") or None,
                    state=ref_state,
                    switch_label=switch_label,
                    switch_default=switch_default,
                    kept_status_text=kept_status,
                )
            )
        example_cards.append(
            ProposalExampleCardModel(
                example_id=example["id"],
                status_text=PROPOSAL_STATUS_LABELS[state],
                is_pending=state == "pending",
                related_ref_ids=tuple(ref["id"] for ref in refs),
                refs=tuple(ref_models),
            )
        )

    return AIProposalPageModel(
        proposal_id=proposal_id,
        feedback_fragment=fragment,
        items=tuple(item_cards),
        related_targets=tuple(related_cards),
        examples=tuple(example_cards),
        activate_ref_ids=tuple(activate),
    )


def build_candidate_page_model(
    proposal_id: str,
    item: Mapping[str, Any],
    *,
    known_titles: Mapping[str, str],
    kind_labels: Mapping[str, str],
) -> AICandidatePageModel:
    instruction = item["instruction"]
    depends_line = None
    if item.get("depends_on"):
        depends_line = "前置知识：" + "、".join(known_titles.get(cid, cid) for cid in item["depends_on"])
    sections: list[CandidateKindSectionModel] = []
    for kind, variants in item["question_templates"].items():
        cards: list[CandidateQuestionCardModel] = []
        for index, question in enumerate(variants):
            alternatives = [ans for ans in question.get("accepted_answers", []) if ans != question["answer"]]
            cards.append(
                CandidateQuestionCardModel(
                    task=question.get("task", ""),
                    prompt=question["prompt"],
                    choices_line=("选项：" + " ／ ".join(question["choices"])) if question.get("choices") else None,
                    answer_line="答案：" + question["answer"],
                    feedback=question["feedback"],
                    alternatives_line=("也接受：" + " ／ ".join(alternatives)) if alternatives else None,
                    known_wrong_line=("判为错误：" + " ／ ".join(question["known_wrong"])) if question.get("known_wrong") else None,
                    strict=bool(question.get("strict")),
                    index=index,
                )
            )
        sections.append(CandidateKindSectionModel(kind_label=kind_labels.get(kind, "配套题"), cards=tuple(cards)))
    return AICandidatePageModel(
        title=item["title"],
        text_role="study" if item["family"] == "word" else "ui",
        reading=item.get("reading") or None,
        feedback_fragment={"kind": "ai_candidate_lesson", "proposal_id": proposal_id, "item": deepcopy(dict(item))},
        prerequisite=("先了解：" + instruction["prerequisite"]) if instruction.get("prerequisite") else None,
        depends_on_line=depends_line,
        sections=tuple(sections),
    )


def build_question_preview_model(preview: Mapping[str, Any]) -> AIQuestionPreviewPageModel:
    return AIQuestionPreviewPageModel(
        question_count=len(preview["questions"]),
        feedback_fragment={"kind": "ai_question_candidates", "candidate": deepcopy(dict(preview))},
    )


def build_practice_done_model(counts: Mapping[str, Any]) -> AIPracticeDonePageModel:
    if counts["remaining"]:
        message = "其余题目暂不符合当前学习范围或题型设置。"
    elif counts.get("retired"):
        message = "内容修订涉及的未答题与草稿已保存，未计作完成。"
    else:
        message = "这一批已完成。"
    return AIPracticeDonePageModel(message=message)


def build_question_page_model(
    current: Mapping[str, Any],
    *,
    has_prompt_audio: bool,
    choice_text_role: str,
) -> AIQuestionPageModel:
    question = current["question"]
    is_choice = question.get("input_mode", "choice") == "choice"
    choices = tuple(
        AIQuestionChoiceModel(label=choice, text_role=choice_text_role)
        for choice in (question.get("choices", []) if is_choice else ())
    )
    return AIQuestionPageModel(
        question_id=current["id"],
        question=deepcopy(dict(question)),
        draft=deepcopy(dict(current.get("draft", {}))),
        has_prompt_audio=has_prompt_audio,
        is_choice_mode=is_choice,
        choices=choices,
    )


def build_feedback_page_model(
    question_id: str,
    question: Mapping[str, Any],
    result: Mapping[str, Any],
    *,
    has_answer_audio: bool,
    entered_answer_text: str | None,
    answer_text_role: str,
    explanation_text: str | None,
    has_detail_target: bool,
) -> AIFeedbackPageModel:
    return AIFeedbackPageModel(
        question_id=question_id,
        question=deepcopy(dict(question)),
        result=deepcopy(dict(result)),
        has_answer_audio=has_answer_audio,
        entered_answer_text=entered_answer_text,
        answer_text_role=answer_text_role,
        explanation_text=explanation_text,
        has_detail_target=has_detail_target,
    )
