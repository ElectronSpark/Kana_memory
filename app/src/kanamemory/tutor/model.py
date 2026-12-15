"""Pure data models and state holders for AI tutoring (design 13, S7.4)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


TUTOR_PAGES = {
    "tutor_center",
    "tutor_question",
    "tutor_feedback",
    "tutor_chat",
    "tutor_wait",
    "tutor_loading",
    "tutor_profile",
}
TUTOR_BUSY_STATUS = "数据库正忙，草稿暂未保存；继续输入或操作时会自动重试。"
TUTOR_CHAT_INVALID_STATUS = "这段草稿过长或包含不支持的字符，尚未保存；请缩短或整理后再离开。"


# --- Page-bound & runtime-scoped state holders -----------------------------------------------------------

@dataclass(frozen=True)
class TutorPageBinding:
    """Page-bound state snapshotted on BackStack under ``app._tutor_page``."""
    current: Any = None
    answer_input: Any = None
    answer_state: Any = None
    status: Any = None
    chat_origin: Any = None
    chat_input: Any = None
    chat_status: Any = None
    suggestions_box: Any = None
    history_box: Any = None
    history_expanded: bool = False
    history_previous_ids: Any = None
    history_toggle: Any = None
    loading_status: Any = None


@dataclass
class TutorRuntimeState:
    """Session/runtime state under ``app._tutor_runtime`` (never rolled back on Back)."""
    store_cache: Any = None
    busy: bool = False
    request_id: str | None = None
    request_intent: str | None = None
    request_task: Any = None
    suggestions_task: Any = None
    suggestions_cache: dict[Any, Any] = field(default_factory=dict)
    memory_notice: str = ""
    answer_draft: Any = None
    chat_draft: Any = None


# --- Pure display models ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class TutorCenterModel:
    primary_caption: str
    show_resume_chat: bool


@dataclass(frozen=True)
class TutorWaitModel:
    message: str


@dataclass(frozen=True)
class TutorBackgroundGlossModel:
    text: str
    study_ranges: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class TutorReorderOption:
    index: int
    caption: str
    enabled: bool


@dataclass(frozen=True)
class TutorReorderModel:
    composed_text: str
    has_used: bool
    options: tuple[TutorReorderOption, ...]
    submit_text: str
    remaining: int | None = None
    undo_notice: str = ""


@dataclass(frozen=True)
class TutorFeedbackModel:
    result: dict[str, Any]
    has_answer_audio: bool
    wrong_answer_line: str | None
    known_wrong_text: str | None
    explanation_text: str | None
    has_detail_item: bool
    practice_hint: str | None = None


@dataclass(frozen=True)
class TutorMessageModel:
    text: str
    is_assistant: bool
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class TutorChatModel:
    initial_draft: str
    initial_status: str
    finished: bool
    show_diagnostic_button: bool
    latest_messages: tuple[TutorMessageModel, ...]
    empty_history_hint: str | None
    back_caption: str
    has_previous_history: bool


@dataclass(frozen=True)
class TutorLoadingModel:
    title: str
    status_text: str
    show_local_button: bool


@dataclass(frozen=True)
class TutorProfileNoteModel:
    claim_id: str
    source_label: str
    text: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class TutorProfilePatternModel:
    title: str
    subtitle: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class TutorProfileEventModel:
    event_id: str
    text: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class TutorProfileTargetModel:
    header: str
    patterns: tuple[TutorProfilePatternModel, ...]
    events: tuple[TutorProfileEventModel, ...]


@dataclass(frozen=True)
class TutorProfileModel:
    notes: tuple[TutorProfileNoteModel, ...]
    targets: tuple[TutorProfileTargetModel, ...]
