"""Pure constants, presentation models, and runtime state for learning records (Design 13 S7.6b)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ABILITY_LABELS = {
    "understanding": "理解",
    "reading": "读法",
    "use": "提取与使用",
    "listening": "听辨理解",
    "application": "应用",
}
RATING_LABELS = {1: "再学一次", 2: "有些困难", 3: "记住了", 4: "很轻松"}
STAGE_LABELS = {
    "intro": "初次学习",
    "guide": "引导练习",
    "bridge": "待独立练习",
    "check": "学习中",
    "done": "已加入复习",
}
PAGE_SIZE = 12


@dataclass(frozen=True)
class ArchivedAttemptModel:
    title: str
    answered_text: str
    at_text: str


@dataclass(frozen=True)
class RecordAbilityRowModel:
    content_id: str
    ability: str
    title_line: str
    pause_action: bool
    action_label: str
    schedule_line: str | None
    latest_rating_line: str | None


@dataclass(frozen=True)
class RecordItemModel:
    content_id: str
    title: str
    subtitle: str
    unavailable_note: str | None
    units: tuple[RecordAbilityRowModel, ...]


@dataclass(frozen=True)
class RecordsPaginationModel:
    range_text: str
    has_previous: bool
    has_next: bool
    previous_offset: int
    next_offset: int


@dataclass(frozen=True)
class RecordsPageModel:
    summary_line: str
    observations: tuple[ArchivedAttemptModel, ...]
    items: tuple[RecordItemModel, ...]
    empty_text: str | None
    pagination: RecordsPaginationModel | None


@dataclass
class RecordsState:
    panel: Any = None
    offset: int = 0
