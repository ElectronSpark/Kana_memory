"""State and step decisions of the active kana practice session.

KanaSession is frozen and replaced on every update so a retained page on
BackStack keeps the exact snapshot of its own moment.

KanaRuntimeState is mutable and lives outside BackStack: re-entrancy guards,
checkpoint deduplication marks, and live draft debouncers must never roll back
when navigating back to an earlier page.

KanaStep is the typed decision returned by KanaPracticeSession.prepare_open.

Pure module: stdlib and kana_practice.evidence only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from .evidence import AttemptEvidence

PRACTICE_PAGES = frozenset({
    "question", "word_question", "ink_question", "feedback",
    "session_done", "session_wait", "dependency_wait",
})
WAIT_PAGES = frozenset({"session_wait", "dependency_wait"})


@dataclass(frozen=True)
class KanaSession:
    """Immutable per-page snapshot of the active kana practice session."""

    session_id: str | None = None
    questions: Any = ()
    question_index: int = 0
    session_right: int = 0
    question: Any = None
    script: str = "hiragana"
    research_enabled: bool = False
    use_full_keyboard: bool = False
    word_answer: str = ""
    word_input_mode: str = ""
    romaji_answer: str = ""
    word_romaji_parts: tuple[str, ...] = ()
    word_romaji_plan: dict | None = None
    word_romaji_unit_mode: bool = False
    word_conversion_source: str = ""
    word_conversion_convention: str = "reading"
    word_used_conversion: bool = False
    review_wait_until: datetime | None = None
    review_wait_checked: bool = False
    evidence: AttemptEvidence = field(default_factory=AttemptEvidence)

    @property
    def attempt_key(self) -> tuple[object, object]:
        return (self.session_id, self.question_index)


@dataclass
class KanaRuntimeState:
    """Mutable runtime-scoped kana practice state that never rolls back with BackStack."""

    restoring_practice: bool = False
    checkpoint_saved_mark: Any = None
    kana_draft_state: Any = None
    text_input_draft: Any = None


@dataclass(frozen=True)
class ReviewWaitPageBinding:
    """Widget handles captured in BackStack PAGE_BINDINGS for session_wait."""

    status_label: Any
    wait_button: Any


@dataclass(frozen=True)
class WordRomajiPageBinding:
    """Widget handles captured in BackStack PAGE_BINDINGS for reverse word-romaji questions."""

    choices: Any
    position: Any
    current: Any
    parts_label: Any
    answer_label: Any
    delete_button: Any
    submit_button: Any


@dataclass(frozen=True)
class KanaQuestionPageBinding:
    """Shared question-page control handles captured in BackStack PAGE_BINDINGS."""

    question_notice: Any = None
    romaji_input: Any = None
    word_answer_label: Any = None


@dataclass(frozen=True)
class InkPageBinding:
    """Handwriting canvas page handles & geometry captured in INK_BINDINGS."""

    free_ink: bool
    strokes: list[Any]
    ink_width: int
    ink_height: int
    view_width: float
    view_height: float
    canvas: Any
    result_box: Any
    status_label: Any
    recognize_button: Any
    model_panel: Any


@dataclass
class InkRuntimeState:
    """Mutable handwriting runtime state that never rolls back with BackStack."""

    busy: bool = False
    revision: int = 0
    active_stroke: Any = None
    paint_handle: Any = None
    event_offset: int = 0
    renderer: Any = None


class KanaStepKind(Enum):
    """What show_question should present or delegate next."""

    ABORTED = "aborted"
    REDIRECT_STUDY_PATH = "redirect_study_path"
    SESSION_DONE = "session_done"
    CONTENT_BLOCKED = "content_blocked"
    SETTINGS_BLOCKED = "settings_blocked"
    DEPENDENCY_BLOCKED = "dependency_blocked"
    KANA_INTRO = "kana_intro"
    KANA_INTRO_WAIT = "kana_intro_wait"
    REVIEW_WAIT = "review_wait"
    RESUME_PARKED_WORD = "resume_parked_word"
    SHOW_QUESTION = "show_question"


@dataclass(frozen=True)
class KanaStep:
    """Typed outcome of preparing the active kana queue for display."""

    kind: KanaStepKind
    lane: str = "main"
    question: Any = None
    ready_count: int = 0
    question_index: int = 0
    total_count: int = 0
    is_word_romaji_drill: bool = False
    session_id: str | None = None
    receipt_id: Any = None
    blocked_prerequisites: tuple[str, ...] = ()
    dependency_reasons: tuple[tuple[str, str], ...] = ()
    due: datetime | None = None
    waiting_count: int = 0
    alert_message: str | None = None


@dataclass(frozen=True)
class SessionDoneSummary:
    """Counts summarised when a kana or word-romaji queue completes."""

    lane: str
    answered: int
    item_count: int
    session_right: int
    skipped: int = 0
    practised: int = 0


@dataclass(frozen=True)
class ReconcileResult:
    """Outcome of reconciling pending queue kinds with active preferences."""

    status: str  # "ok" | "refused" | "error"
    pending: Any = None
    changed: bool = False
    message: str | None = None
    error: Exception | None = None


@dataclass(frozen=True)
class CheckpointResult:
    """Outcome of saving or deduplicating a kana practice checkpoint."""

    ok: bool = True
    wrote: bool = False
    error: Exception | None = None
