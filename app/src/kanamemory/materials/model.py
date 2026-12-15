"""Pure data models and state holders for material study, references and share inbox (design 13, S7.3)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


BUSY_STATUS = "数据库正忙，尚未保存；当前选择仍在，请稍后再试。"

REFERENCE_LABELS = {
    "family": "类别",
    "domain": "领域",
    "title": "写法",
    "reading": "读法",
    "meaning": "词义",
    "instruction": "首次讲解",
    "depends_on": "前置",
    "question_templates": "配套题",
    "accent": "调号",
    "text": "日文",
    "translation": "译文",
    "order_translation": "语序译文",
    "target_id": "关联目标",
    "spans": "关联片段",
    "hint": "理解提示",
    "explanation": "关联说明",
}

REFERENCE_STATES = {
    "仍待核实": "pending",
    "所列参考支持本项": "supported",
    "所列参考与本项冲突": "contradicted",
}

REFERENCE_PAGES = frozenset({"material_reference_source", "material_reference_claim"})
REFERENCE_BUSY_STATUS = "数据库正忙，草稿暂未保存；继续输入或操作时会自动重试。"
REFERENCE_COMMIT_BUSY_STATUS = "数据库正忙，请稍后再试；已输入的内容仍在本页。"

ADMISSION_ABILITY_LABELS = {
    "understanding": "词义",
    "reading": "读音",
}

ENROLLMENT_ABILITY_LABELS = {
    "understanding": "理解",
    "reading": "读音",
    "use": "提取与使用",
    "listening": "听辨",
    "application": "应用",
}


# --- Page-bound & runtime-scoped state holders -----------------------------------------------------------

@dataclass(frozen=True)
class ReaderLine:
    start: int
    end: int
    text: str
    speech: str
    terms: tuple[str, ...]
    units: tuple[str, ...] = ()
    timestamp: str = ""


@dataclass(frozen=True)
class ReaderPage:
    lines: tuple[ReaderLine, ...]
    initial: int


@dataclass(frozen=True)
class ReadingGuide:
    lesson_id: str
    title: str
    passage: ReaderPage
    transfer: ReaderPage
    reading: str
    translation: str
    main_clause: str
    modifiers: tuple[str, ...]
    omissions: tuple[str, ...]
    related: tuple[tuple[str, str], ...]
    attribution: str
    license: str


@dataclass
class ReaderLookups:
    """One open reader. Count completed searches by line, never their terms or results."""
    counts: dict[int, int] = field(default_factory=dict)
    empty: int = 0

    def record(self, index: int, *, found: bool):
        self.counts[index] = self.counts.get(index, 0) + 1
        if not found:
            self.empty += 1

    def frequent(self):
        return sorted(self.counts, key=lambda i: (-self.counts[i], i))[:3]


@dataclass(frozen=True)
class ReaderFragment:
    quote: str
    marked: str
    masked: str = ""


@dataclass(frozen=True)
class ReaderSupport:
    hints: tuple[tuple[str, tuple[str, ...]], ...]
    reading: str
    translation: str
    order: str
    word_readings: tuple[tuple[str, str], ...] = ()
    locations: tuple[ReaderFragment | None, ...] = ()
    reading_locations: tuple[ReaderFragment, ...] = ()


@dataclass(frozen=True)
class ClipCard:
    item: Any
    due: bool
    speech: str
    source: int | None


@dataclass(frozen=True)
class ClipContext:
    sentence: str
    masked: str
    speech: str
    source: int | None


@dataclass(frozen=True)
class MaterialPageBinding:
    """Page-bound state snapshotted on BackStack under ``app._material_page``."""
    selection_context: Any = None
    study_id: str | None = None
    lesson_revision_owner: Any = None
    enrollment_context: Any = None
    ability_controls: Any = None
    admission_context: Any = None
    admission_controls: Any = None
    reference_owner: Any = None
    reference_save: Any = None
    reference_feedback: tuple[Any, str, Any, str | None] | None = None
    sense_owner: Any = None


@dataclass
class MaterialRuntimeState:
    """Session/runtime state under ``app._material_runtime`` (never rolled back on Back)."""
    file_busy: bool = False
    share_sync_error: bool = False
    reference_draft: Any = None


# --- Pure display models ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class ShareInboxItem:
    identity: str
    preview: str
    action_label: str


@dataclass(frozen=True)
class ShareInboxModel:
    sync_error: bool
    items: tuple[ShareInboxItem, ...]
    offset: int
    total: int
    has_prev: bool
    has_next: bool


@dataclass(frozen=True)
class SelectionParagraph:
    text: str
    start: int
    end: int
    checked: bool


@dataclass(frozen=True)
class SelectionPageModel:
    paragraphs: tuple[SelectionParagraph, ...]


@dataclass(frozen=True)
class EnrollmentActionModel:
    kind: str  # "enroll" | "retain" | "admission" | "blocked"
    proposal_id: str | None = None


@dataclass(frozen=True)
class MaterialActionsModel:
    show_sense_button: bool
    has_study_or_check: bool
    check_count: int = 0
    check_label: str = ""
    has_targets: bool = False
    study_label: str = ""
    extension_count: int = 0
    extra_check_count: int = 0


@dataclass(frozen=True)
class CandidateFactsModel:
    title: str
    meaning: str
    reading: str


@dataclass(frozen=True)
class AdmissionAbilityOption:
    ability: str
    label: str


@dataclass(frozen=True)
class AdmissionItemModel:
    candidate_id: str
    title: str
    meaning: str
    abilities: tuple[AdmissionAbilityOption, ...]
    waiting_text: str | None


@dataclass(frozen=True)
class AdmissionPageModel:
    items: tuple[AdmissionItemModel, ...]


@dataclass(frozen=True)
class LessonRevisionModel:
    title: str


@dataclass(frozen=True)
class StudyLessonModel:
    progress_text: str
    feedback_fragment: dict[str, Any]
    dictionary_only: bool
    title: str
    reading: str
    meaning: str
    show_dictionary_note: bool


@dataclass(frozen=True)
class EnrollmentAbilityOption:
    ability: str
    label: str
    checked: bool
    enabled: bool


@dataclass(frozen=True)
class EnrollmentTargetModel:
    target_id: str
    title: str
    text_role: str
    abilities: tuple[EnrollmentAbilityOption, ...]


@dataclass(frozen=True)
class EnrollmentPageModel:
    message: str
    items: tuple[EnrollmentTargetModel, ...]
    confirm_label: str


@dataclass(frozen=True)
class SenseOptionItem:
    source_id: str
    caption: str


@dataclass(frozen=True)
class SenseCandidateGroup:
    row_index: int
    title: str
    meaning: str
    options: tuple[SenseOptionItem, ...]


@dataclass(frozen=True)
class SensesPageModel:
    groups: tuple[SenseCandidateGroup, ...]


@dataclass(frozen=True)
class ReferenceClaimRow:
    claim_id: str
    caption: str


@dataclass(frozen=True)
class ReferencesPageModel:
    show_sense_button: bool
    source_count_text: str
    rows: tuple[ReferenceClaimRow, ...]
    offset: int
    has_prev: bool
    has_next: bool


@dataclass(frozen=True)
class ReferenceSourceFormModel:
    label: str
    locator: str
    text: str


@dataclass(frozen=True)
class ReferenceCheckField:
    key: str
    label: str
    value: str


@dataclass(frozen=True)
class ReferenceClaimFormModel:
    facet_label: str
    claim_value_text: str
    source_labels: tuple[str, ...]
    source_texts: tuple[str, ...]
    initial_source_index: int
    initial_reference_text: str
    initial_excerpt: str
    initial_state_label: str
    initial_reason: str
    initial_comparison: str
    check_fields: tuple[ReferenceCheckField, ...]
    model_note: str | None
    stale_draft_notice: str | None
