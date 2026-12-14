"""Pure presentation builders for ability-level learning records (Design 13 S7.6b)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, tzinfo
from typing import Any

from ..content_availability import AVAILABLE, state_text
from .model import (
    ABILITY_LABELS,
    RATING_LABELS,
    STAGE_LABELS,
    ArchivedAttemptModel,
    RecordAbilityRowModel,
    RecordItemModel,
    RecordsPageModel,
    RecordsPaginationModel,
)


def format_local_timestamp(iso_value: str, tz: tzinfo | None) -> str:
    return datetime.fromisoformat(iso_value).astimezone(tz).strftime("%m月%d日 %H:%M:%S")


def build_records_page_model(
    snapshot: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
    *,
    tz: tzinfo | None,
) -> RecordsPageModel:
    summary_line = f"已加入 {snapshot['total']} 项 · 已练 {snapshot['reviewed']} 项 · 现在可练 {snapshot['due']} 项"
    obs_models: list[ArchivedAttemptModel] = []
    for entry in observations:
        question = entry["question"]
        title = question.get("prompt") or question.get("title") or entry["content_id"]
        obs_models.append(
            ArchivedAttemptModel(
                title=str(title),
                answered_text=entry["answered_text"],
                at_text=format_local_timestamp(entry["at"], tz),
            )
        )
    if not snapshot["items"]:
        return RecordsPageModel(
            summary_line=summary_line,
            observations=tuple(obs_models),
            items=(),
            empty_text="还没有加入课程学习。",
            pagination=None,
        )

    item_models: list[RecordItemModel] = []
    for item in snapshot["items"]:
        domain_text = (
            "读音规则"
            if item.get("domain") == "pronunciation"
            else "单词"
            if item["family"] == "word"
            else "语法"
        )
        availability = item["availability"]
        subtitle = (
            domain_text
            + " · "
            + STAGE_LABELS[item["stage"]]
            + ("" if availability == AVAILABLE else " · " + state_text(availability))
        )
        unavailable_note = (
            "学习记录、草稿和复习时间均保留；该库恢复可用前不出题。" if availability != AVAILABLE else None
        )
        unit_models: list[RecordAbilityRowModel] = []
        for unit in item["units"]:
            label = ABILITY_LABELS[unit["ability"]]
            status = (
                state_text(availability)
                if availability != AVAILABLE
                else "已暂停"
                if unit["suspended"]
                else "检查掌握中"
                if unit.get("reserved")
                else "题型未启用"
                if unit["has_pending"] and not unit["question_enabled"]
                else "免键入中，已保留"
                if unit.get("paused_text")
                else "待前置"
                if unit["prerequisite_blocked"]
                else "待评分"
                if unit["awaiting_rating"]
                else "现在可练"
                if unit["due"]
                else "待介绍"
                if unit["has_pending"] and item["stage"] == "intro"
                else "引导中"
                if unit["has_pending"] and item["stage"] == "guide"
                else "待练"
                if unit["has_pending"]
                else "暂未安排"
                if unit["review_count"]
                else "未练"
            )
            pause = not bool(unit["suspended"])
            schedule_line = None
            if unit["practice_due_at_utc"] and not unit["awaiting_rating"]:
                prefix = "原待练：" if unit["suspended"] else "待练："
                schedule_line = prefix + format_local_timestamp(unit["practice_due_at_utc"], tz)
            elif unit["due_at_utc"] and not unit["has_pending"]:
                schedule_line = "复习时间：" + format_local_timestamp(unit["due_at_utc"], tz)
            latest_rating_line = None
            if unit["latest_rating"]:
                event = unit["latest_rating"]
                latest_rating_line = (
                    "最近："
                    + RATING_LABELS[event["rating"]]
                    + " · "
                    + format_local_timestamp(event["occurred_at_utc"], tz)
                )
            unit_models.append(
                RecordAbilityRowModel(
                    content_id=item["id"],
                    ability=unit["ability"],
                    title_line=label + " · " + status,
                    pause_action=pause,
                    action_label="暂停" if pause else "恢复",
                    schedule_line=schedule_line,
                    latest_rating_line=latest_rating_line,
                )
            )
        item_models.append(
            RecordItemModel(
                content_id=item["id"],
                title=item.get("title", item["id"]),
                subtitle=subtitle,
                unavailable_note=unavailable_note,
                units=tuple(unit_models),
            )
        )

    pagination = None
    if snapshot["total"] > snapshot["limit"]:
        start = snapshot["offset"] + 1
        end = min(snapshot["offset"] + snapshot["limit"], snapshot["total"])
        pagination = RecordsPaginationModel(
            range_text=f"{start}–{end} / {snapshot['total']} 项",
            has_previous=bool(snapshot["has_previous"]),
            has_next=bool(snapshot["has_next"]),
            previous_offset=snapshot["offset"] - snapshot["limit"],
            next_offset=snapshot["offset"] + snapshot["limit"],
        )

    return RecordsPageModel(
        summary_line=summary_line,
        observations=tuple(obs_models),
        items=tuple(item_models),
        empty_text=None,
        pagination=pagination,
    )
