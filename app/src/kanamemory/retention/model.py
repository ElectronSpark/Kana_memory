"""Pure state, page-binding and display models for retention checks & diagnostics."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

DIAGNOSTIC_PAGES = frozenset({
    "diagnostic_scope",
    "diagnostic_question",
    "diagnostic_feedback",
    "diagnostic_wait",
    "diagnostic_done",
    "diagnostic_dialogue",
})
RUNNING_PAGES = frozenset({
    "diagnostic_question",
    "diagnostic_feedback",
    "diagnostic_dialogue",
})
PURPOSE_LABELS = {
    "只检查，不改复习间隔": "check_only",
    "用有效作答调整复习": "check_and_adjust",
}
BUDGET_LABELS = {
    "快速 · 6 项 / 5 分钟": "quick",
    "深入 · 12 项 / 10 分钟": "deep",
}
SCOPE_BUSY_STATUS = "数据库正忙，范围草稿暂未保存；继续操作时会自动重试。"


@dataclass(frozen=True)
class RetentionPageBinding:
    """Page-bound retention contexts snapshotted on BackStack (replaces scattered app attrs)."""

    retention_context: dict | None = None
    diagnostic_scope: dict | None = None
    diagnostic_context: dict | None = None
    diagnostic_dialogue: dict | None = None


@dataclass
class RetentionRuntimeState:
    """Runtime-scoped retention state that never rolls back with BackStack."""

    retention_episode_id: str | None = None
    diagnostic_timer: Any = None
    visit_retry: Any = None
    diagnostic_tick_at: float | None = None
    diagnostic_background: bool = False
    diagnostic_pause_at: float | None = None
    scope_draft: Any = None
    dialogue_draft: Any = None
    returning_verdict: tuple | None = None


class CenterMode(str, Enum):
    ACTIVE_DIAGNOSTIC = "active_diagnostic"
    ACTIVE_CHECK = "active_check"
    IDLE = "idle"


@dataclass(frozen=True)
class ScopeFormSummary:
    form_id: str
    title: str


@dataclass(frozen=True)
class RetentionCenterModel:
    mode: CenterMode
    active_id: str | None = None
    active_remaining: int = 0
    show_reentry: bool = False
    latest_diagnostic_id: str | None = None
    latest_check_id: str | None = None
    saved_ai_plan_id: str | None = None
    recent_forms: tuple[ScopeFormSummary, ...] = ()


@dataclass(frozen=True)
class CheckDoneItem:
    content_id: str
    button_label: str


@dataclass(frozen=True)
class CheckDoneModel:
    summary_text: str
    items: tuple[CheckDoneItem, ...] = ()


@dataclass(frozen=True)
class CheckResultModel:
    feedback_result: dict
    audio_text: str
    entered_wrong_text: str | None
    asked: str | None
    known_wrong_note: str | None
    explanation: str | None
    option_notes: str | None
    footer_note: str
    answer_text_role: str | None
    prompt_text_role: str | None


@dataclass(frozen=True)
class DiagnosticWaitModel:
    message: str
    has_retired: bool


@dataclass(frozen=True)
class DiagnosticResultModel:
    viewed_result: dict
    audio_text: str
    entered_wrong_text: str | None
    asked: str | None
    known_wrong_note: str | None
    explanation: str | None
    option_notes: str | None
    footer_note: str
    formal_correct: bool
    answer_text_role: str | None
    prompt_text_role: str | None
    practice_hint: str | None = None


@dataclass(frozen=True)
class DiagnosticSummaryRow:
    content_id: str
    caption: str
    evidence_entry_id: str | None = None


@dataclass(frozen=True)
class DiagnosticSummaryModel:
    heading: str
    adjusted_note: str
    rows: tuple[DiagnosticSummaryRow, ...] = ()
    unavailable_note: str | None = None
    continue_original_count: int = 0
    material_id: str | None = None
    has_material_teaching: bool = False


@dataclass(frozen=True)
class ScopeGroupView:
    title: str
    mark: str
    expanded: bool
    selected_count: int
    total_count: int
    visible_items: tuple[dict, ...] = field(default_factory=tuple)
    next_offset: int | None = None
    next_page_label: str | None = None
