"""Pure presentation builders for read-only question bank & learning records browsing."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, tzinfo
from typing import Any

from ..content_availability import AVAILABLE, state_text
from .model import (
    ABILITY_LABELS,
    ALL_KINDS,
    COURSE_STATUS_CHOICES,
    HISTORY_PAGE_SIZE,
    HISTORY_SOURCE_CHOICES,
    INPUT_MODE_LABELS,
    KANA_STATUS_CHOICES,
    LESSONS_PAGE_SIZE,
    QUESTIONS_PAGE_SIZE,
    RATING_LABELS,
    READ_ONLY_BANK_NOTICE,
    READ_ONLY_RECORDS_NOTICE,
    RECORDS_PAGE_SIZE,
    STAGE_LABELS,
    QuestionBankDetailModel,
    QuestionBankItemModel,
    QuestionBankLessonRow,
    QuestionBankLessonsModel,
    QuestionBankQuestionRow,
    RecordsBrowseAbilityDetail,
    RecordsBrowseCourseRow,
    RecordsBrowseHistoryRow,
    RecordsBrowseItemDetailModel,
    RecordsBrowseKanaCard,
    RecordsBrowseKanaDetailModel,
    RecordsBrowseKanaRow,
    RecordsBrowseModel,
)


def domain_label(item: Mapping[str, Any]) -> str:
    if item.get("domain") == "pronunciation":
        return "读音规则"
    if item.get("domain") == "expression":
        return "常用表达"
    return "单词" if item.get("family") == "word" else "语法"


def format_local_time(iso_value: str | None, tz: tzinfo | None) -> str:
    if not iso_value:
        return ""
    try:
        return datetime.fromisoformat(iso_value).astimezone(tz).strftime("%m月%d日 %H:%M")
    except (TypeError, ValueError):
        return str(iso_value)


def _compact_one_line(text: object, limit: int = 44) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _pagination_range(total: int, offset: int, limit: int) -> str | None:
    if total <= limit:
        return None
    start = offset + 1
    end = min(offset + limit, total)
    return f"第 {start}–{end} 项 / 共 {total} 项"


def build_lessons_model(
    entries: Sequence[Mapping[str, Any]],
    *,
    total: int,
    family: str,
    query: str,
    selected_kind: str,
    kind_choices: Sequence[str],
    offset: int,
    limit: int = LESSONS_PAGE_SIZE,
    matched_ids: Sequence[str] = (),
) -> QuestionBankLessonsModel:
    rows: list[QuestionBankLessonRow] = []
    for entry in entries:
        title = str(entry["title"])
        dom = str(entry["domain_label"])
        q_count = int(entry["question_count"])
        breakdown = str(entry.get("kind_summary") or "")
        subtitle = f"{dom} · 共 {q_count} 题" + (f"（{breakdown}）" if breakdown else "")
        button_text = f"{title}\n{subtitle}"
        study_len = len(title) if entry.get("study_title") else 0
        rows.append(
            QuestionBankLessonRow(
                content_id=str(entry["id"]),
                title=title,
                subtitle=subtitle,
                button_text=button_text,
                study_title_length=study_len,
                question_count=q_count,
            )
        )
    count_line = f"共匹配 {total} 课（点击任意课程查看只读题库）"
    empty_text = "没有符合条件的课程。" if not rows else None
    return QuestionBankLessonsModel(
        notice=READ_ONLY_BANK_NOTICE,
        family=family,
        query=query,
        selected_kind=selected_kind,
        kind_choices=tuple(kind_choices),
        count_line=count_line,
        rows=tuple(rows),
        empty_text=empty_text,
        offset=offset,
        has_previous=offset > 0,
        has_next=offset + limit < total,
        previous_offset=max(0, offset - limit),
        next_offset=offset + limit,
        range_text=_pagination_range(total, offset, limit),
        matched_ids=tuple(matched_ids),
    )


def build_item_questions_model(
    item: Mapping[str, Any],
    page_entries: Sequence[Mapping[str, Any]],
    *,
    total: int,
    all_active_count: int,
    query: str,
    selected_kind: str,
    kind_choices: Sequence[str],
    offset: int,
    limit: int = QUESTIONS_PAGE_SIZE,
    lesson_position_line: str | None = None,
    previous_content_id: str | None = None,
    next_content_id: str | None = None,
) -> QuestionBankItemModel:
    rows: list[QuestionBankQuestionRow] = []
    for entry in page_entries:
        idx = int(entry["list_index"])
        kind_label = str(entry["kind_label"])
        prompt_preview = _compact_one_line(entry.get("prompt_preview") or entry.get("audio_text") or "（无题干）", 38)
        cue_preview = _compact_one_line(entry.get("cue_preview") or "", 34)
        header = f"#{idx + 1} · {kind_label}"
        lines = [header, prompt_preview]
        if cue_preview:
            lines.append(cue_preview)
        rows.append(
            QuestionBankQuestionRow(
                index=idx,
                kind=str(entry["kind"]),
                variant=int(entry["variant"]),
                button_text="\n".join(lines),
                study_prefix_length=0,
            )
        )
    summary = (
        f"本课共 {all_active_count} 道现行题（跳过已退役模板）"
        if total == all_active_count
        else f"筛选命中 {total} / {all_active_count} 道现行题"
    )
    subtitle = domain_label(item) + (f" · {item['meaning']}" if item.get("meaning") else "")
    return QuestionBankItemModel(
        notice=READ_ONLY_BANK_NOTICE,
        content_id=str(item["id"]),
        item_title=str(item.get("title") or item["id"]),
        item_subtitle=subtitle,
        query=query,
        selected_kind=selected_kind,
        kind_choices=tuple(kind_choices or (ALL_KINDS,)),
        summary_line=summary,
        rows=tuple(rows),
        empty_text="没有符合条件的题目。" if not rows else None,
        offset=offset,
        has_previous=offset > 0,
        has_next=offset + limit < total,
        previous_offset=max(0, offset - limit),
        next_offset=offset + limit,
        range_text=_pagination_range(total, offset, limit),
        lesson_position_line=lesson_position_line,
        previous_content_id=previous_content_id,
        next_content_id=next_content_id,
    )


def build_question_detail_model(
    item: Mapping[str, Any],
    detail: Mapping[str, Any],
    *,
    index: int,
    total: int,
) -> QuestionBankDetailModel:
    mode_label = INPUT_MODE_LABELS.get(str(detail.get("input_mode", "")), str(detail.get("input_mode", "")))
    ability_label = ABILITY_LABELS.get(str(detail.get("ability", "")), str(detail.get("ability", "")))
    strict_label = "严格判分" if detail.get("strict") else "宽松/非严格"
    sha_short = str(detail.get("sha") or "")[:12]
    meta_parts = [str(detail.get("kind_label") or detail.get("kind", "")), mode_label, ability_label, strict_label]
    if sha_short:
        meta_parts.append(f"sha:{sha_short}")
    raw_task = str(detail.get("raw_task") or "").strip()
    cue_text = str(detail.get("cue_text") or "").strip()
    raw_task_note = f"原始任务文案：{raw_task}" if raw_task and raw_task != cue_text else None
    hint_text = str(detail.get("hint_text") or "").strip() or None
    hint_folded_note = "（答题页默认折叠在「中文提示」后）" if hint_text and detail.get("fold_hint") else None

    return QuestionBankDetailModel(
        notice=READ_ONLY_BANK_NOTICE,
        content_id=str(item["id"]),
        item_title=str(item.get("title") or item["id"]),
        position_line=f"第 {index + 1} / {total} 题",
        meta_line=" · ".join(p for p in meta_parts if p),
        prompt_text=str(detail.get("prompt_text") or "（听力题：见试听）"),
        prompt_role=str(detail.get("prompt_role") or "study"),
        audio_text=str(detail.get("audio_text") or "") or None,
        cue_text=cue_text,
        raw_task_note=raw_task_note,
        hint_text=hint_text,
        hint_folded_note=hint_folded_note,
        gloss_lines=tuple(str(g) for g in (detail.get("gloss_lines") or ())),
        choices=tuple(str(c) for c in (detail.get("choices") or ())),
        answer_text=str(detail.get("answer_text") or ""),
        accepted_lines=tuple(str(a) for a in (detail.get("accepted_lines") or ())),
        known_wrong_lines=tuple(str(k) for k in (detail.get("known_wrong_lines") or ())),
        feedback_text=str(detail.get("feedback_text") or "").strip() or None,
        option_notes_text=str(detail.get("option_notes_text") or "").strip() or None,
        has_previous=index > 0,
        has_next=index + 1 < total,
        previous_index=max(0, index - 1),
        next_index=min(max(0, total - 1), index + 1),
    )


def build_records_browse_model(
    *,
    summary_line: str,
    kana_summary_line: str,
    active_tab: str,
    query: str,
    status_filter: str,
    total: int,
    offset: int,
    course_entries: Sequence[Mapping[str, Any]] = (),
    kana_entries: Sequence[Mapping[str, Any]] = (),
    history_entries: Sequence[Mapping[str, Any]] = (),
    tz: tzinfo | None = None,
    matched_course_ids: Sequence[str] = (),
    matched_kana_ids: Sequence[str] = (),
) -> RecordsBrowseModel:
    if active_tab == "course":
        choices = COURSE_STATUS_CHOICES
        limit = RECORDS_PAGE_SIZE
    elif active_tab == "kana":
        choices = KANA_STATUS_CHOICES
        limit = RECORDS_PAGE_SIZE
    else:
        choices = HISTORY_SOURCE_CHOICES
        limit = HISTORY_PAGE_SIZE

    c_rows: list[RecordsBrowseCourseRow] = []
    for item in course_entries:
        dom = domain_label(item)
        stage = STAGE_LABELS.get(str(item.get("stage", "")), str(item.get("stage", "")))
        avail = item.get("availability", AVAILABLE)
        subtitle = f"{dom} · {stage}" + ("" if avail == AVAILABLE else " · " + state_text(avail))
        summary = str(item.get("ability_summary") or "")
        btn = f"{item['title']}\n{subtitle}" + (f"\n{summary}" if summary else "")
        c_rows.append(
            RecordsBrowseCourseRow(
                content_id=str(item["id"]),
                title=str(item["title"]),
                subtitle=subtitle,
                summary_line=summary,
                button_text=btn,
            )
        )

    k_rows: list[RecordsBrowseKanaRow] = []
    for entry in kana_entries:
        btn = f"{entry['title']} · {entry['subtitle']}\n{entry['summary_line']}"
        k_rows.append(
            RecordsBrowseKanaRow(
                content_id=str(entry["content_id"]),
                title=str(entry["title"]),
                subtitle=str(entry["subtitle"]),
                summary_line=str(entry["summary_line"]),
                button_text=btn,
            )
        )

    h_rows: list[RecordsBrowseHistoryRow] = []
    for ev in history_entries:
        h_rows.append(
            RecordsBrowseHistoryRow(
                source_label=str(ev["source_label"]),
                title=str(ev["title"]),
                detail_line=str(ev["detail_line"]),
                time_line=format_local_time(ev.get("at_utc"), tz),
            )
        )

    has_rows = bool(c_rows or k_rows or h_rows)
    empty_map = {
        "course": "还没有符合条件的课程学习记录。",
        "kana": "还没有符合条件的假名记录。",
        "history": "还没有符合条件的最近作答记录。",
    }
    count_label = {"course": "课程记录", "kana": "假名卡片", "history": "作答记录"}.get(active_tab, "记录")
    return RecordsBrowseModel(
        notice=READ_ONLY_RECORDS_NOTICE,
        summary_line=summary_line,
        kana_summary_line=kana_summary_line,
        active_tab=active_tab,
        query=query,
        status_filter=status_filter,
        filter_choices=choices,
        count_line=f"共 {total} 条{count_label}",
        course_rows=tuple(c_rows),
        kana_rows=tuple(k_rows),
        history_rows=tuple(h_rows),
        empty_text=None if has_rows else empty_map.get(active_tab, "暂无记录。"),
        offset=offset,
        has_previous=offset > 0,
        has_next=offset + limit < total,
        previous_offset=max(0, offset - limit),
        next_offset=offset + limit,
        range_text=_pagination_range(total, offset, limit),
        matched_course_ids=tuple(matched_course_ids),
        matched_kana_ids=tuple(matched_kana_ids),
    )


def build_records_item_detail_model(
    item: Mapping[str, Any],
    *,
    tz: tzinfo | None,
    has_question_bank: bool,
    position_line: str | None = None,
    previous_content_id: str | None = None,
    next_content_id: str | None = None,
) -> RecordsBrowseItemDetailModel:
    dom = domain_label(item)
    stage = STAGE_LABELS.get(str(item.get("stage", "")), str(item.get("stage", "")))
    availability = item.get("availability", AVAILABLE)
    subtitle = f"{dom} · {stage}" + ("" if availability == AVAILABLE else " · " + state_text(availability))
    dep = item.get("dependency_status") or {}
    prereq_line = "前置状态：待前置知识完成" if dep.get("blocked") else "前置状态：已满足"
    unavailable_note = (
        "学习记录、草稿和复习时间均保留；该库恢复可用前不出题。" if availability != AVAILABLE else None
    )
    abilities: list[RecordsBrowseAbilityDetail] = []
    for unit in item.get("units") or ():
        ab_label = ABILITY_LABELS.get(str(unit.get("ability", "")), str(unit.get("ability", "")))
        status = str(unit.get("status_text") or "")
        review_count = int(unit.get("review_count") or 0)
        stats_parts = [f"已复习 {review_count} 次"]
        if unit.get("suspended"):
            stats_parts.append("已暂停")
        schedule_line = None
        if unit.get("practice_due_at_utc") and not unit.get("awaiting_rating"):
            prefix = "原待练：" if unit.get("suspended") else "待练："
            schedule_line = prefix + format_local_time(unit["practice_due_at_utc"], tz)
        elif unit.get("due_at_utc"):
            schedule_line = "下次复习：" + format_local_time(unit["due_at_utc"], tz)
        latest_line = None
        ev = unit.get("latest_rating")
        if isinstance(ev, Mapping) and ev.get("rating") is not None:
            latest_line = (
                "最近评分："
                + RATING_LABELS.get(int(ev["rating"]), str(ev["rating"]))
                + " · "
                + format_local_time(ev.get("occurred_at_utc"), tz)
            )
        abilities.append(
            RecordsBrowseAbilityDetail(
                title_line=f"{ab_label} · {status}",
                stats_line=" · ".join(stats_parts),
                schedule_line=schedule_line,
                latest_rating_line=latest_line,
            )
        )
    return RecordsBrowseItemDetailModel(
        notice=READ_ONLY_RECORDS_NOTICE,
        content_id=str(item["id"]),
        title=str(item.get("title") or item["id"]),
        subtitle=subtitle,
        prerequisite_line=prereq_line,
        unavailable_note=unavailable_note,
        abilities=tuple(abilities),
        has_question_bank=has_question_bank,
        position_line=position_line,
        previous_content_id=previous_content_id,
        next_content_id=next_content_id,
    )


def build_records_kana_detail_model(
    detail: Mapping[str, Any],
    *,
    tz: tzinfo | None,
    skill_titles: Mapping[str, str] = (),
    position_line: str | None = None,
    previous_content_id: str | None = None,
    next_content_id: str | None = None,
) -> RecordsBrowseKanaDetailModel:
    titles = dict(skill_titles) if isinstance(skill_titles, Mapping) else {}
    state_label = str(detail.get("state_label") or "")
    if not state_label:
        if detail.get("suspended"):
            state_label = "已暂停"
        elif detail.get("state") == "buried" or detail.get("buried"):
            state_label = "今日暂缓"
        else:
            state_label = "正常学习"
    status_line = "状态：" + state_label + (" · 已到期" if detail.get("due") else "")
    cards: list[RecordsBrowseKanaCard] = []
    for card in detail.get("cards") or ():
        skill_name = titles.get(str(card.get("skill", "")), str(card.get("skill", "")))
        script_name = "片假名" if card.get("script") == "katakana" else "平假名"
        header = f"{skill_name} · {script_name}"
        due_txt = format_local_time(card.get("due_at_utc"), tz) if card.get("due_at_utc") else "暂未安排"
        card_state = str(card.get("state_label") or card.get("state") or "")
        due_line = (f"{card_state} · " if card_state else "") + f"下次复习：{due_txt}"
        reps = int(card.get("review_count", card.get("reps", 0)))
        succ = int(card.get("success_count", 0))
        fail = int(card.get("failure_count", card.get("lapses", 0)))
        assisted = int(card.get("assisted_count", 0))
        counts_line = f"复习 {reps} 次 · 无提示通过 {succ} 次 · 需重学 {fail} 次 · 提示 {assisted} 次"
        cards.append(RecordsBrowseKanaCard(header=header, due_line=due_line, counts_line=counts_line))
    history_lines: list[str] = []
    for ev in (detail.get("history") or ())[:15]:
        rating = RATING_LABELS.get(int(ev["rating"]), str(ev.get("rating", ""))) if ev.get("rating") is not None else ""
        when = format_local_time(ev.get("occurred_at_utc"), tz)
        skill = titles.get(str(ev.get("skill", "")), str(ev.get("skill", "")))
        suffix = " · 使用提示" if ev.get("assisted") else ""
        history_lines.append(" · ".join(part for part in (when, skill, rating) if part) + suffix)
    return RecordsBrowseKanaDetailModel(
        notice=READ_ONLY_RECORDS_NOTICE,
        content_id=str(detail.get("content_id") or detail.get("id") or ""),
        title=str(detail.get("title") or detail.get("hiragana") or detail.get("content_id") or ""),
        subtitle=str(detail.get("subtitle") or detail.get("romaji") or ""),
        status_line=status_line,
        cards=tuple(cards),
        history_lines=tuple(history_lines),
        position_line=position_line,
        previous_content_id=previous_content_id,
        next_content_id=next_content_id,
    )
