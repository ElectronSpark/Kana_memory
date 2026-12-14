"""Pure display, sampling, exposure and classification rules for retention checks (design 13, S7.1)."""
from __future__ import annotations

from copy import deepcopy

from ..answer_result_ui import asked_text, known_wrong_note, shown_answer, shown_explanation
from ..result_explanations import course_explanation, shown_course_explanation, shown_option_notes
from .model import (
    CenterMode,
    CheckDoneItem,
    CheckDoneModel,
    CheckResultModel,
    DiagnosticResultModel,
    DiagnosticSummaryModel,
    DiagnosticSummaryRow,
    DiagnosticWaitModel,
    RetentionCenterModel,
    ScopeFormSummary,
)


def result_view(result: dict) -> dict:
    """View of a diagnostic attempt result applying observed_judgement when eligible."""
    view = deepcopy(result)
    if result.get("assessment", {}).get("assessment_eligible"):
        view.update(result.get("observed_judgement", {}))
    return view


def sample_scope_recommendations(items: list[dict]) -> list[str]:
    """Alternate stronger and weaker old items across vocabulary and grammar.

    Transparent sampling, not an inferred new mastery score.
    """
    pools: list[list[dict]] = []
    for family in ("word", "grammar"):
        pool = sorted(
            (x for x in items if x["family"] == family),
            key=lambda x: (x["reviews"] > 0, x["stability"], x["content_id"]),
        )
        ordered: list[dict] = []
        while pool:
            ordered.append(pool.pop())
            if pool:
                ordered.append(pool.pop(0))
        pools.append(ordered)
    recommended: list[str] = []
    while any(pools):
        for pool in pools:
            if pool:
                recommended.append(pool.pop(0)["content_id"])
    return recommended


def group_scope_items(items: list[dict]) -> list[tuple[str, list[dict]]]:
    """Group scope items into 单词 / 语法 / 读音规则 preserving input order within each group."""
    groups: dict[str, list[dict]] = {"单词": [], "语法": [], "读音规则": []}
    for item in items:
        key = (
            "读音规则"
            if item.get("domain") == "pronunciation"
            else "单词"
            if item.get("family") == "word"
            else "语法"
        )
        groups[key].append(item)
    return [(title, rows) for title, rows in groups.items() if rows]


def scope_group_mark(selected_count: int, total_count: int) -> str:
    if selected_count == total_count:
        return "☑"
    return "◩" if selected_count else "☐"


def _has_kanji(text: str) -> bool:
    return any(
        "\u3400" <= c <= "\u9fff"
        or "\uf900" <= c <= "\ufaff"
        or "\U00020000" <= c <= "\U000323af"
        or c in "々〆〇"
        for c in text
    )


def visible_scope_exposures(items: list[dict]) -> set[tuple[str, str]]:
    """Return (content_id, ability) pairs exposed by showing scope titles."""
    exposed: set[tuple[str, str]] = set()
    for item in items:
        cid = item["content_id"]
        if item["family"] == "grammar":
            exposed.update((cid, ability) for ability in ("understanding", "application"))
        else:
            # Seeing a spelling reveals the written answer for use / orthography,
            # but not the meaning or an unseen reading.
            exposed.add((cid, "use"))
            if not _has_kanji(str(item["title"])):
                exposed.add((cid, "reading"))
    return exposed


def suggestion_exposures(ids: list[str], options: dict[str, dict]) -> set[tuple[str, str]]:
    """Return (content_id, ability) pairs exposed by displaying AI scope suggestion titles."""
    exposed: set[tuple[str, str]] = set()
    for cid in ids:
        option = options[cid]
        if option["family"] == "grammar":
            exposed.update((cid, a) for a in ("understanding", "application"))
        elif not any("\u3400" <= c <= "\u9fff" for c in option["title"]):
            exposed.add((cid, "reading"))
    return exposed


def format_budget_line(entries: list[dict], *, cap: int, limit_ms: int, used_ms: int, purpose: str) -> str:
    answers = sum(r["result"] is not None for r in entries)
    seconds = max(0, (limit_ms - used_ms) // 1000)
    purpose_label = "只检查" if purpose == "check_only" else "允许调整复习"
    return f"{answers}/{cap} · {seconds // 60}:{seconds % 60:02d} · {purpose_label}"


def classify_diagnostic_target(rows: list[dict]) -> str:
    """Classify one scope target from its answered diagnostic entry rows."""
    if not rows:
        return "尚未检查"
    first = rows[0]
    result = result_view(first["result"])
    if not first["result"].get("assessment", {}).get("assessment_eligible"):
        return "暂不确定"
    if result.get("outcome") == "revealed":
        return "已看答案，掌握待确认"
    if result.get("correct") is None:
        return "暂不确定"
    if not first["result"]["assisted"] and result.get("correct") is True:
        if (first["result"].get("presentation") or {}).get("translation_opened") is True:
            return "看中文提示后完成"
        return "认识，产出待确认" if first["question"].get("input_mode", "choice") == "choice" else "能独立应用"
    if any(result_view(r["result"]).get("correct") is True for r in rows):
        return "帮助后完成"
    return "需要补学"


def build_center_model(
    *,
    active_diagnostic: dict | None,
    active_check: dict | None,
    activity: dict | None,
    latest_finished_diagnostic: dict | None,
    latest_completed_check: dict | None,
    saved_ai_plan: dict | None,
    recent_forms: list[dict],
) -> RetentionCenterModel:
    if active_diagnostic:
        return RetentionCenterModel(
            mode=CenterMode.ACTIVE_DIAGNOSTIC,
            active_id=active_diagnostic["id"],
        )
    if active_check:
        remaining = sum(not r["completed"] for r in active_check["entries"])
        return RetentionCenterModel(
            mode=CenterMode.ACTIVE_CHECK,
            active_id=active_check["id"],
            active_remaining=remaining,
        )
    act = activity or {}
    show_reentry = bool(act.get("cycle_id") and not act.get("dismissed"))
    forms = tuple(
        ScopeFormSummary(
            form_id=form["id"],
            title=(form["message"][:40] or "检查已加入内容") + f" · {len(form['selected'])} 项",
        )
        for form in recent_forms
    )
    return RetentionCenterModel(
        mode=CenterMode.IDLE,
        show_reentry=show_reentry,
        latest_diagnostic_id=latest_finished_diagnostic["id"] if latest_finished_diagnostic else None,
        latest_check_id=latest_completed_check["id"] if latest_completed_check else None,
        saved_ai_plan_id=(
            saved_ai_plan["id"]
            if saved_ai_plan and saved_ai_plan.get("status") != "applied"
            else None
        ),
        recent_forms=forms,
    )


def build_check_done_model(entries: list[dict], titles: dict[str, str]) -> CheckDoneModel:
    items: list[CheckDoneItem] = []
    for row in entries:
        cid = row["question"]["target_id"]
        title = titles.get(cid)
        if title is not None:
            items.append(CheckDoneItem(content_id=cid, button_label=title + " · 查看与加入"))
    return CheckDoneModel(
        summary_text="本次检查已保存，学习计划未改变。",
        items=tuple(items),
    )


def build_check_result_model(
    question: dict,
    result: dict,
    *,
    audio_text: str,
    answer_text_role: str | None,
    prompt_text_role: str | None,
) -> CheckResultModel:
    entered_wrong: str | None = None
    if result["answered_text"] and result["correct"] is not True and result["answered_text"] != question["answer"]:
        entered_wrong = shown_answer(question, result["answered_text"])
    explanation = course_explanation(question)
    asked = asked_text(question, explanation)
    note = known_wrong_note(question, result)
    shown_note = shown_explanation(question, note) if note else None
    shown_exp = shown_course_explanation(question, explanation)
    option_notes = shown_option_notes(question, result.get("answered_text"))
    footer = "本次只作检查，不调整复习。" if not result["assisted"] else "这次使用了帮助，只记录练习。"
    return CheckResultModel(
        feedback_result=result,
        audio_text=audio_text,
        entered_wrong_text=entered_wrong,
        asked=asked,
        known_wrong_note=shown_note,
        explanation=shown_exp,
        option_notes=option_notes,
        footer_note=footer,
        answer_text_role=answer_text_role,
        prompt_text_role=prompt_text_role,
    )


def build_diagnostic_wait_model(entries: list[dict]) -> DiagnosticWaitModel:
    retired = any(r.get("content_retirement") for r in entries)
    message = (
        "内容修订涉及的未答题已保留，尚未评分。可结束本轮后，按当前内容继续检查。"
        if retired
        else "剩余内容依据或题型暂不可用，题目和草稿已保留。"
    )
    return DiagnosticWaitModel(message=message, has_retired=retired)


def build_diagnostic_result_model(
    episode_value: dict,
    row: dict,
    *,
    audio_text: str,
    is_pitch: bool,
    pitch_entered_label: str | None,
    answer_text_role: str | None,
    prompt_text_role: str | None,
) -> DiagnosticResultModel:
    q = row["question"]
    result = row["result"]
    viewed = result_view(result)
    entered_wrong: str | None = None
    if viewed.get("correct") is not True and result["answered_text"] and result["answered_text"] != q["answer"]:
        entered_wrong = pitch_entered_label if is_pitch else shown_answer(q, result["answered_text"])
    explanation = course_explanation(q)
    asked = None if is_pitch else asked_text(q, explanation)
    note = known_wrong_note(q, result)
    shown_note = shown_explanation(q, note) if note else None
    shown_exp = shown_course_explanation(q, explanation)
    option_notes = shown_option_notes(q, result.get("answered_text"))
    formal = (
        result.get("assessment", {}).get("settlement_channel") == "formal"
        and episode_value["purpose"] == "check_and_adjust"
        and not row["credit_revoked"]
    )
    footer = (
        "这次是接受帮助后的练习。"
        if result["assisted"]
        else "按本次作答调整此项复习。"
        if formal
        else "检查已保存，复习间隔不变。"
    )
    if (result.get("presentation") or {}).get("translation_opened") is True:
        footer = "已展开中文提示。" + footer
    return DiagnosticResultModel(
        viewed_result=viewed,
        audio_text=audio_text,
        entered_wrong_text=entered_wrong,
        asked=asked,
        known_wrong_note=shown_note,
        explanation=shown_exp,
        option_notes=option_notes,
        footer_note=footer,
        formal_correct=bool(formal and viewed.get("correct") is True),
        answer_text_role=answer_text_role,
        prompt_text_role=prompt_text_role,
    )


def build_diagnostic_summary_model(
    episode_value: dict,
    titles: dict[str, str],
    *,
    material_id: str | None,
    has_material_teaching: bool,
) -> DiagnosticSummaryModel:
    covered = {r["question"]["target_id"] for r in episode_value["entries"] if r["result"] is not None}
    heading = f"本次检查了 {len(covered)}/{len(episode_value['scope_ids'])} 项"
    adjusted = sum(bool((r["settlement"] or {}).get("scheduled")) for r in episode_value["entries"])
    adjusted_note = f"已按有效首答调整 {adjusted} 项复习。" if adjusted else "复习间隔未改变。"
    rows: list[DiagnosticSummaryRow] = []
    for cid in episode_value["scope_ids"]:
        answered = [r for r in episode_value["entries"] if r["question"]["target_id"] == cid and r["result"] is not None]
        label = classify_diagnostic_target(answered)
        title = titles.get(cid) or "本次检查内容"
        rows.append(
            DiagnosticSummaryRow(
                content_id=cid,
                caption=f"{title} · {label}",
                last_entry_id=answered[-1]["id"] if answered else None,
            )
        )
    unavailable = sum(b["reason"] == "no_eligible_question" for b in episode_value["blocked"])
    unavailable_note = (
        f"有 {unavailable} 项这次没有可用的检查题，未计入本次检查。" if unavailable else None
    )
    continue_original_count = sum(b["reason"] == "continue_original" for b in episode_value["blocked"])
    return DiagnosticSummaryModel(
        heading=heading,
        adjusted_note=adjusted_note,
        rows=tuple(rows),
        unavailable_note=unavailable_note,
        continue_original_count=continue_original_count,
        material_id=material_id,
        has_material_teaching=has_material_teaching,
    )
