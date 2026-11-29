"""Pure data models for AI assistant authoring, workflow, and practice (Design 13 S7.5b)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

AI_PRACTICE_PAGES = {
    "ai_question",
    "ai_feedback",
    "ai_practice_done",
    "retention_question",
    "retention_feedback",
    "retention_done",
    "retention_wait",
}
AI_DRAFT_BUSY_STATUS = "数据库正忙，草稿暂未保存；继续输入或操作时会自动重试。"
GENERATION_ERROR_CODES = frozenset(
    {
        "busy",
        "credentials",
        "device",
        "incomplete",
        "invalid_request",
        "model",
        "network",
        "quota",
        "refusal",
        "response_format",
        "response_size",
        "sensitive_input",
    }
)


# --- Page & runtime state holders ---------------------------------------------------------------

@dataclass(frozen=True)
class AIAssistantPageBinding:
    """Page-scoped handles retained on BackStack via ``PAGE_BINDINGS``."""

    form_context: dict[str, Any] | None = None
    form_fields: dict[str, Any] | None = None
    form_status: Any = None
    generate_button: Any = None
    cancel_button: Any = None
    connection_slot: Any = None
    source_scope_label: Any = None
    target_query: Any = None
    proposal_id: str | None = None
    review_controls: dict[str, dict[str, Any]] | None = None
    material_task_id: str | None = None
    question_preview: dict[str, Any] | None = None
    current: dict[str, Any] | None = None
    answer_input: Any = None
    question_status: Any = None


@dataclass
class AIAssistantRuntimeState:
    """Live runtime handles and async task state (not on BackStack)."""

    request_operation: Any = None
    material_run: dict[str, Any] | None = None
    request_task: Any = None
    form_selection_marker: tuple[str, str | None] | None = None
    form_draft: Any = None
    answer_draft: Any = None


# --- Material workflow display models -----------------------------------------------------------

@dataclass(frozen=True)
class MaterialUsageItemRow:
    group: str
    item_id: str
    label: str


@dataclass(frozen=True)
class MaterialUsagePageModel:
    proposal_id: str
    generation: int
    rows: tuple[MaterialUsageItemRow, ...]
    has_unmanaged_kept_examples: bool


@dataclass(frozen=True)
class SourceCopyOwnerButton:
    label: str
    proposal_id: str


@dataclass(frozen=True)
class SourceCopyRowModel:
    group: str
    item_id: str
    switch_label: str
    status_text: str
    owners: tuple[SourceCopyOwnerButton, ...]


@dataclass(frozen=True)
class MaterialSourceCopiesPageModel:
    proposal_id: str
    offset: int
    total_candidates: int
    rows: tuple[SourceCopyRowModel, ...]
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class RevisionChangeCardModel:
    heading: str
    note: str
    before_text: str
    suggested_text: str


@dataclass(frozen=True)
class RevisionConflictRowModel:
    claim_id: str
    value_text: str
    checked: bool
    note: str


@dataclass(frozen=True)
class MaterialRevisionPageModel:
    identity: str
    feedback_fragment: dict[str, Any]
    has_record: bool
    changes: tuple[RevisionChangeCardModel, ...]
    child_id: str | None
    has_response: bool
    conflicts: tuple[RevisionConflictRowModel, ...]
    truncated_conflicts: bool


@dataclass(frozen=True)
class MaterialTaskListItemModel:
    job_id: str
    label: str


@dataclass(frozen=True)
class MaterialTasksPageModel:
    offset: int
    total_jobs: int
    items: tuple[MaterialTaskListItemModel, ...]


@dataclass(frozen=True)
class MaterialTaskPageModel:
    identity: str
    status_heading: str
    feedback_fragment: dict[str, Any]
    budget_line: str | None
    proposal_id: str | None
    proposal_summary: str | None
    has_report: bool
    report_summary: str | None
    can_start_review: bool
    has_revision: bool
    can_start_revision: bool
    revision_of: str | None
    is_transport_unknown: bool
    is_running: bool


@dataclass(frozen=True)
class VerificationClaimRowModel:
    heading: str
    model_note: str | None


@dataclass(frozen=True)
class MaterialVerificationPageModel:
    identity: str
    offset: int
    total_claims: int
    rows: tuple[VerificationClaimRowModel, ...]


# --- Authoring, hub, inbox, proposal & candidate display models ---------------------------------

@dataclass(frozen=True)
class AICenterPageModel:
    show_shared_button: bool
    shared_button_label: str
    has_jobs: bool
    remaining_questions: int
    has_preview: bool
    has_unfinished_input: bool
    pending_proposals_count: int


@dataclass(frozen=True)
class AITargetRowModel:
    item_id: str
    label: str


@dataclass(frozen=True)
class AITargetPickerPageModel:
    query: str
    offset: int
    total_items: int
    rows: tuple[AITargetRowModel, ...]


@dataclass(frozen=True)
class AIFormPageModel:
    mode: str
    screen_title: str
    target_title: str | None
    target_text_role: str
    available_targets_count: int | None
    source_text: str
    count_value: str
    count_placeholder: str
    count_label: str
    topic_value: str
    generate_label: str


@dataclass(frozen=True)
class AIInboxRowModel:
    proposal_id: str
    label: str


@dataclass(frozen=True)
class AIInboxPageModel:
    show_all: bool
    offset: int
    total_proposals: int
    rows: tuple[AIInboxRowModel, ...]


@dataclass(frozen=True)
class RetainedTargetActionModel:
    kind: str  # "label" | "enroll" | "more_examples" | "view"
    text: str
    item_id: str | None = None
    primary: bool = False
    compact: bool = False
    size: int = 13


@dataclass(frozen=True)
class ProposalItemCardModel:
    item_id: str
    title: str
    text_role: str
    summary: str
    status_text: str
    is_pending: bool
    retained_actions: tuple[RetainedTargetActionModel, ...]


@dataclass(frozen=True)
class ProposalRelatedTargetModel:
    item_id: str
    title: str
    text_role: str
    retained_actions: tuple[RetainedTargetActionModel, ...]


@dataclass(frozen=True)
class ProposalRefModel:
    ref_id: str
    header: str
    explanation: str | None
    state: str  # "pending" | "kept" | "discarded"
    switch_label: str | None
    switch_default: bool
    kept_status_text: str | None


@dataclass(frozen=True)
class ProposalExampleCardModel:
    example_id: str
    status_text: str
    is_pending: bool
    related_ref_ids: tuple[str, ...]
    refs: tuple[ProposalRefModel, ...]


@dataclass(frozen=True)
class AIProposalPageModel:
    proposal_id: str
    feedback_fragment: dict[str, Any]
    items: tuple[ProposalItemCardModel, ...]
    related_targets: tuple[ProposalRelatedTargetModel, ...]
    examples: tuple[ProposalExampleCardModel, ...]
    activate_ref_ids: tuple[str, ...]


@dataclass(frozen=True)
class CandidateQuestionCardModel:
    task: str
    prompt: str
    choices_line: str | None
    answer_line: str
    feedback: str
    alternatives_line: str | None
    known_wrong_line: str | None
    strict: bool
    index: int


@dataclass(frozen=True)
class CandidateKindSectionModel:
    kind_label: str
    cards: tuple[CandidateQuestionCardModel, ...]


@dataclass(frozen=True)
class AICandidatePageModel:
    title: str
    text_role: str
    reading: str | None
    feedback_fragment: dict[str, Any]
    prerequisite: str | None
    depends_on_line: str | None
    sections: tuple[CandidateKindSectionModel, ...]


# --- Practice & preview display models ----------------------------------------------------------

@dataclass(frozen=True)
class AIQuestionPreviewPageModel:
    question_count: int
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class AIPracticeDonePageModel:
    message: str


@dataclass(frozen=True)
class AIQuestionChoiceModel:
    label: str
    text_role: str


@dataclass(frozen=True)
class AIQuestionPageModel:
    question_id: str
    question: dict[str, Any]
    draft: dict[str, Any]
    has_prompt_audio: bool
    is_choice_mode: bool
    choices: tuple[AIQuestionChoiceModel, ...]


@dataclass(frozen=True)
class AIFeedbackPageModel:
    question_id: str
    question: dict[str, Any]
    result: dict[str, Any]
    has_answer_audio: bool
    entered_answer_text: str | None
    answer_text_role: str
    explanation_text: str | None
    has_detail_target: bool
