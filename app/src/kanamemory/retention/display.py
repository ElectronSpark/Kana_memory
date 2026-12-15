"""Pure display, sampling, exposure and classification rules for retention checks (design 13, S7.1)."""
from __future__ import annotations

from copy import deepcopy

from ..answer_result_ui import asked_text, cloze_practice_hint, known_wrong_note, shown_answer, shown_explanation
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


def _correct_task_label(question, cue):
    """Name the action completed on this first attempt, without inferring broader mastery."""
    mode = question.get("input_mode", question.get("response"))
    if mode == "choice":
        return "认识，产出待确认"
    if mode == "reorder":
        return "已给句首，重排答对" if cue else "重排答对"
    if mode == "multi_cloze":
        return "多空选填答对"
    if mode == "pitch_identify":
        return "拍数和调号选对"
    if mode == "pitch_fill":
        return "标音高答对"
    if mode in ("text", "typing", "free_text"):
        if cue is None:
            return "输入答对"
        if cue:
            return "带线索输入答对"
        return "独立输入答对"
    return "本题答对"


def _followup(rows, *, correct):
    """A later result can qualify the first only for the same target and ability."""
    first = rows[0]["question"]
    for row in rows[1:]:
        saved = row["result"]
        if (saved.get("assessment", {}).get("assessment_eligible") is not True
                or any(row["question"].get(key) != first.get(key) for key in ("target_id", "ability"))):
            continue
        later = result_view(saved)
        if (later.get("correct") is correct and not later.get("revealed")
                and later.get("outcome") in (None, "correct" if correct else "incorrect")):
            return row
    return None


def _diagnostic_conclusion(rows, cue_for):
    """Return the summary and the exact entry a learner can ask about."""
    rows = [row for row in rows if row.get("result") is not None]
    if not rows:
        return "尚未检查", None
    first = rows[0]
    entry = first.get("id")
    saved, question = first["result"], first["question"]
    if saved.get("assessment", {}).get("assessment_eligible") is not True:
        return "暂不确定", entry
    result = result_view(saved)
    if result.get("outcome") == "revealed" or result.get("revealed"):
        return "已看答案，掌握待确认", entry
    if type(result.get("correct")) is not bool:
        if result.get("primary_correct") is True and cloze_practice_hint(question, result):
            return "目标空答对，其他空待核对", entry
        return "暂不确定", entry
    if result.get("outcome") not in (None, "correct" if result["correct"] else "incorrect"):
        return "暂不确定", entry
    if result["correct"]:
        if question.get("guided"):
            return "跟练完成", entry
        if saved.get("assisted") is True:
            return "帮助后完成", entry
        if (saved.get("presentation") or {}).get("translation_opened") is True:
            return "看中文提示后完成", entry
        if follow := _followup(rows, correct=False):
            return "首答正确，再练未答对", follow.get("id")
        if saved.get("assisted") is not False:
            return "本题答对", entry
        return _correct_task_label(question, cue_for(question) if cue_for else None), entry
    if follow := _followup(rows, correct=True):
        later = follow["result"]
        if later.get("assisted") or follow["question"].get("guided"):
            return "帮助后完成", follow.get("id")
        if (later.get("presentation") or {}).get("translation_opened") is True:
            return "看中文提示后完成", follow.get("id")
        return "首答未对，随后答对", follow.get("id")
    return "需要补学", entry


def classify_diagnostic_target(rows: list[dict], *, cue_for=None) -> str:
    """Classify one scope target from its answered diagnostic entry rows."""
    return _diagnostic_conclusion(rows, cue_for)[0]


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
        and result.get("outcome") in ("correct", "incorrect", "revealed")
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
        formal_correct=bool(formal and not result["assisted"] and result["outcome"] == "correct"
                            and viewed.get("correct") is True),
        practice_hint=(cloze_practice_hint(q, viewed)
                       if result.get("assessment", {}).get("assessment_eligible") is True else None),
        answer_text_role=answer_text_role,
        prompt_text_role=prompt_text_role,
    )


def build_diagnostic_summary_model(
    episode_value: dict,
    titles: dict[str, str],
    *,
    material_id: str | None,
    has_material_teaching: bool,
    cue_for=None,
) -> DiagnosticSummaryModel:
    covered = {r["question"]["target_id"] for r in episode_value["entries"] if r["result"] is not None}
    heading = f"本次检查了 {len(covered)}/{len(episode_value['scope_ids'])} 项"
    adjusted = sum(bool((r["settlement"] or {}).get("scheduled")) for r in episode_value["entries"])
    adjusted_note = f"已按有效首答调整 {adjusted} 项复习。" if adjusted else "复习间隔未改变。"
    rows: list[DiagnosticSummaryRow] = []
    for cid in episode_value["scope_ids"]:
        answered = [r for r in episode_value["entries"] if r["question"]["target_id"] == cid and r["result"] is not None]
        label, entry_id = _diagnostic_conclusion(answered, cue_for)
        title = titles.get(cid) or "本次检查内容"
        rows.append(
            DiagnosticSummaryRow(
                content_id=cid,
                caption=f"{title} · {label}",
                evidence_entry_id=entry_id,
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
