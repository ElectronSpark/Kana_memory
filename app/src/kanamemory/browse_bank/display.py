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


def format_local_time(iso_value: str | None, tz: tzinfo | None, *, year: bool = False) -> str:
    if not iso_value:
        return ""
    try:
        return datetime.fromisoformat(iso_value).astimezone(tz).strftime("%Y年%m月%d日 %H:%M" if year else "%m月%d日 %H:%M")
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
        subtitle = f"{dom} · 题库收录 {q_count} 题" + (f"（{breakdown}）" if breakdown else "")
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
    count_line = f"共匹配 {total} 课"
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
        if entry.get("edit_note"):
            header += f" · {entry['edit_note']}"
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
        f"本课题库收录 {all_active_count} 题"
        if total == all_active_count
        else f"筛选命中 {total} / {all_active_count} 道题库题目"
    )
    subtitle = domain_label(item) + (f" · {item['meaning']}" if item.get("meaning") else "")
    empty = "本课暂无可浏览的题目。" if not all_active_count else "没有符合条件的题目。"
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
        empty_text=empty if not rows else None,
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
    if detail.get("personal_note"):
        meta_parts.append(str(detail["personal_note"]))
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
                kana_recall=item.get("kana_recall"),
                spelling_recall=item.get("spelling_recall"),
                meaning_recall=item.get("meaning_recall"),
                listening_recall=item.get("listening_recall"),
                recall_voice=item.get("recall_voice", ""),
                grammar_recall=item.get("grammar_recall"),
                voice_groups=item.get("voice_groups"),
                reading_hint=item.get("reading_hint"),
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
                time_line=format_local_time(ev.get("at_utc"), tz, year=True),
                response=ev.get("response", ""),
                final_choice=ev.get("final_choice", False),
                reply_recall=ev.get("reply_recall"),
                reply_alternate=ev.get("reply_alternate", ""),
                recall_voice=ev.get("recall_voice", ""),
                reply_note=ev.get("reply_note", ""),
                revisit_reply=ev.get("revisit_reply", False),
                reply_check=ev.get("reply_check"),
                filled_sentence=ev.get("filled_sentence", False),
                choice_comparison=ev.get("choice_comparison", ""),
                attempt_detail=ev.get("attempt_detail", ""),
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


def action_counts(actions):
    return " · ".join(f"{label} {hits}/{total}" for label, (hits, total) in actions.items())


def _reply_lines(counts):
    """Each pair is the later choice hits and attempts for one earlier reply category."""
    if not counts:
        return ()
    parts = []
    for key, label in (("accepted", "答到要点"), ("partial", "漏答"), ("wrong", "答错"),
                       ("indeterminate", "要点未确认"), ("unlisted", "未收录")):
        if key in counts:
            parts.append(f"{label} {counts[key][1]} 次")
    lines = ["选项出现前 · " + " · ".join(parts)]
    later_correct = sum(counts.get(key, (0, 0))[0] for key in ("partial", "wrong"))
    if later_correct:
        lines.append(f"有 {later_correct} 次短答漏答或答错，随后选择答对。")
    hit, total = counts.get("accepted", (0, 0))
    if hit < total:
        lines.append(f"有 {total - hit} 次短答答到要点，随后选错了。")
    if later_correct or hit < total:
        lines.append("短答和选择可能考查不同信息。")
    return tuple(lines)


def _answer_lines(stats):
    if not stats:
        return ()

    def reflection(stage):
        notes = []
        if report := stats.get(f"{stage}_report"):
            notes.append(f"自评「{report}」")
        if stats.get(f"{stage}_again"):
            notes.append("选了再学一次")
        return "（" + "，".join(notes) + "）" if notes else ""

    # Built-in task cues and help actively requested during a question are separate.
    unaided = "未另用提示" if stats.get("built_in_cues") or stats.get("unspecified_text") else "无提示"
    no_attempts = "还没有独立作答记录" if stats.get("built_in_cues") else "还没有无提示作答"
    counts = [f"{unaided}答对 {stats['correct']}/{stats['independent']} 次"
              if stats["independent"] else no_attempts]
    if stats.get("uncertain"):
        counts.append(f"其中 {stats['uncertain']} 次自评猜对或不确定")
    if stats.get("guided"):
        counts.append(f"跟练 {stats['guided']} 次")
    if stats["hints"]:
        counts.append(f"用提示 {stats['hints']} 次")
    if stats.get("translations"):
        counts.append(f"展开中文提示后答对 {stats['translated_correct']}/{stats['translations']} 次")
    if stats["reveals"]:
        counts.append(f"看答案 {stats['reveals']} 次")
    lines = [" · ".join(counts)]
    if stats.get("actions"):
        lines.append(action_counts(stats["actions"]))
    if count := stats.get("unspecified_text"):
        lines.append(f"有 {count} 次输入无法确认题面给了哪些线索。保留原成绩，不计入独立输入统计。")
    lines.extend(_reply_lines(stats.get("reply_choices")))
    if stats.get("partial"):
        return ("仅统计保留的有效作答", *lines)
    if ((attempts := stats.get("free_attempts")) and not stats.get("unknown_action")
            and (stats.get("unspecified_text") or stats.get("built_in_cues") or len(stats.get("actions", {})) > 1)
            and not (stats.get("written_attempts") and stats.get("chosen_before_writing"))):
        first = stats.get("free_first")
        cost = f"第 {first} 次写对" if first else "还没有写对"
        if stats.get("free_again"):
            cost += "（当时选了再学一次）"
        lines.append(f"可确认的独立输入 · 答对 {stats.get('free_correct', 0)}/{attempts} 次 · {cost}")
    judgments = [f"{stats[key]} 次{description}" for key, description in (
        ("same_verdict", "判断相同、理由不同"), ("other_verdict", "判断不同"),
    ) if stats.get(key)]
    if judgments:
        lines.append("用法题错选与本题答案对照 · " + " · ".join(judgments))
    change = {
        "same_choice": "最近两次都选了同一个错误答案。",
        "same_written": "最近两次写的读音相同，和题目要求的读音不同。",
        "same_recall": "最近两次写的读音相同，和本课读音不同。",
        "different_misses": "最近两次都没答对，两次答案不同。",
        "after_miss": "上一次没答对，这次无提示答对了。",
        "after_supported": "上一次借助了提示或选项，这次无提示答对了。",
        "after_unsure": "上一次自评猜对或不确定，这次无提示答对了。",
        "after_revealed": "上一次查看了答案，这次无提示答对了。",
    }.get(stats.get("recent_change"))
    if change:
        operation = stats.get("change_operation")
        lines.append(f"{operation} · {change}" if operation else change)
    if not stats.get("unknown_action"):
        if (choices := stats.get("chosen_before_writing")) and (attempts := stats.get("written_attempts")):
            if stats.get("written_success"):
                lines.append(f"本词读音 · 第 {attempts} 次独立输入时写对，此前选对过 {choices} 次")
            else:
                lines.append(f"本词读音 · 选对过 {choices} 次，独立输入 {attempts} 次还没写对")
        if stats.get("reading_switches"):
            lines.append("写对读音后 · 同词无提示答对 · " + action_counts(stats["reading_switches"]))
        if stats.get("reading_return"):
            lines.append("句中和单词都写对后 · 跨日" + action_counts(stats["reading_return"]))
        for action, counts in stats.get("word_context", {}).items():
            if "换句" in counts:
                lines.append(f"{action}答对后 · 同词形无提示答对 · " + action_counts(counts))
                delayed = stats.get("delayed_word_context", {}).get(action)
                if delayed:
                    lines.append(f"其中跨日换句 · {action}答对 · " + action_counts(delayed))
    if not stats.get("unknown_action") and stats.get("text_followup"):
        gap, result = stats["text_followup"]
        when = "当天" if gap == 0 else "次日" if gap == 1 else f"{gap} 天后"
        lines.append(f"带线索写对后 · {when}首道独立输入题 · {result}")
        if stats.get("text_example") == "same":
            lines.append("两题用的是同一句例句。")
        elif stats.get("text_example") == "changed":
            lines.append("这次换了例句，之前也可能见过。")
    if not stats.get("unknown_action") and stats.get("text_pending"):
        lines.append("带线索写对后，还没做独立输入题。下次可先在心里想好再写。")
    if stats.get("kana_recovery") and not stats.get("unknown_action"):
        lines.append("上次整词读音回访 · " + stats["kana_recovery"])
    if stats.get("kana_followup") and not stats.get("unknown_action"):
        days, result = stats["kana_followup"]
        when = "次日" if days == 1 else f"{days} 天后"
        lines.append(f"首次独立写对本课读音后 · {when}首道假名回忆 · {result}")
        if stats.get("kana_revisit"):
            gap, later = stats["kana_revisit"]
            when = "次日" if gap == 1 else f"{gap} 天后"
            lines.append(f"再做假名回忆 · {when}首题 · {later}")
    if stats.get("meaning_followup") and not stats.get("unknown_action"):
        days, label, result = stats["meaning_followup"]
        when = "次日" if days == 1 else f"{days} 天后"
        lines.append(f"{stats['meaning_anchor'][1]}独立答对后 · {when}首道{label} · {result}")
        if stats.get("meaning_revisit"):
            gap, later = stats["meaning_revisit"]
            when = "次日" if gap == 1 else f"{gap} 天后"
            lines.append(f"再做{label} · {when}首题 · {later}")
    if stats["after_reveal"] and stats.get("recent_change") != "after_revealed":
        lines.append({
            "pending": ("最近看答案后，还没在不另用提示的情况下再答" if stats.get("built_in_cues")
                        else "最近看答案后，还没无提示再答"),
            "correct": f"最近看答案后，首次{unaided}作答正确" + reflection("after_reveal"),
            "incorrect": f"最近看答案后，首次{unaided}作答未答对",
        }[stats["after_reveal"]])
    if stats["first_correct"]:
        followup = {
            "correct": f"次日首题{unaided}答对" + reflection("next"),
            "incorrect": f"次日首题{unaided}未答对",
            "guided": "次日首题为跟练",
            "assisted": "次日首题用过提示或答案",
            "missed": "次日没有复测记录",
            "pending": "待次日复测",
        }[stats["next_result"]]
        lines.append(f"第 {stats['first_correct']} 题首次{unaided}答对{reflection('first')} · {followup}")
    elif stats["independent"]:
        lines.append("还没有在不另用提示的情况下答对" if stats.get("built_in_cues") else "还没有无提示答对")
    return tuple(lines)


def _prerequisite_line(status):
    """Do not mistake permission to continue for an independent success."""
    if status.get("blocked"):
        return "前置状态：待前置知识完成"
    if status.get("missing"):
        if status.get("waived"):
            return "已自行确认前置知识，可以继续。未计作独立答对。"
        if status.get("grandfathered"):
            return "保留原有学习进度，可以继续。仍有前置课待确认。"
    taught = [d["title"] for d in status.get("dependencies", ()) if d.get("status") == "taught" and d.get("title")]
    if taught:
        names = "、".join(taught[:2]) + (f"等 {len(taught)} 门" if len(taught) > 2 else "")
        return f"广度优先 · {names}已学过，可以继续。独立答对留待复习。"
    return "前置状态：已满足"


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
    prereq_line = _prerequisite_line(dep)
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
                + format_local_time(ev.get("occurred_at_utc"), tz, year=True)
            )
        abilities.append(
            RecordsBrowseAbilityDetail(
                title_line=f"{ab_label} · {status}",
                stats_line=" · ".join(stats_parts),
                schedule_line=schedule_line,
                latest_rating_line=latest_line,
                answer_lines=_answer_lines(unit.get("answer_progress")),
            )
        )
    return RecordsBrowseItemDetailModel(
        notice=READ_ONLY_RECORDS_NOTICE,
        content_id=str(item["id"]),
        title=str(item.get("title") or item["id"]),
        subtitle=subtitle,
        prerequisite_line=prereq_line,
        progress_lines=item.get("progress_lines", ()),
        rule_review=item.get("rule_review", ()),
        rule_example=item.get("rule_example"),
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
        when = format_local_time(ev.get("occurred_at_utc"), tz, year=True)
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
