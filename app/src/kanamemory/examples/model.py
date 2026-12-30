"""Pure state, page-binding and display models for teaching & lexical examples."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

LEXICAL_STATES = {
    "全部": "all",
    "存疑": "uncertain",
    "已修正": "corrected",
    "未发现问题": "reviewed",
}
LEXICAL_STATUS_LABELS = {
    "reviewed": "未发现问题",
    "corrected": "已修正",
    "uncertain": "待核",
    "rejected": "已撤下",
    "confirmed": "已确认",
}


@dataclass(frozen=True)
class ExamplePageBinding:
    """Page-bound example view state and control refs snapshotted on BackStack."""

    detail_state: tuple | None = None
    item_examples_state: tuple | None = None
    library_state: tuple | None = None
    lexical_library_state: tuple | None = None
    editor_target: str | None = None
    editor_existing: dict | None = None
    editor_fields: dict | None = None
    editor_preview: Any = None
    target_query_control: Any = None
    library_query_control: Any = None
    lexical_query_control: Any = None
    lexical_state_control: Any = None
    json_input_control: Any = None
    import_preview_control: Any = None


@dataclass
class ExampleRuntimeState:
    """Session-scoped example service cache, prewarm flags and weak sentence views."""

    service: Any = None
    cache_key: Any = None
    targets_state: Any = None
    access_token: Any = None
    prewarm_running: bool = False
    prewarm_task: Any = None
    prewarm_error: str | None = None
    waiting_placeholders: list = field(default_factory=list)
    sentence_views: list = field(default_factory=list)


@dataclass(frozen=True)
class HintRowModel:
    caption: str
    fragment: dict


@dataclass(frozen=True)
class BackgroundHintModel:
    caption: str
    study_end: int
    fragment: dict


@dataclass(frozen=True)
class SentenceSourceItem:
    kind: str  # "pending" | "source"
    title: str
    note: str = ""
    url: str = ""


@dataclass(frozen=True)
class ExampleSourceEntry:
    kind: str  # "lexical_button" | "lexical_label" | "source"
    title: str
    key: str = ""
    url: str = ""


@dataclass(frozen=True)
class ExampleSourcesModel:
    sentence_items: tuple[SentenceSourceItem, ...] = ()
    entries: tuple[ExampleSourceEntry, ...] = ()
    provenance_snapshots: tuple[dict, ...] = ()
    shown_review_pair: tuple[str, str] = ("", "")
    is_local_only: bool = False


@dataclass(frozen=True)
class EditorFieldSpec:
    key: str
    caption: str
    value: str
    study_role: bool
    readonly: bool


@dataclass(frozen=True)
class EditorFormModel:
    title: str
    screen_title: str
    fields: tuple[EditorFieldSpec, ...] = ()
    is_existing: bool = False


@dataclass(frozen=True)
class EditorPreviewValidation:
    ok: bool
    error: str = ""
    starts: tuple[int, ...] = ()
    text: str = ""
    translation: str = ""
    focus: str = ""


@dataclass(frozen=True)
class TargetPickerItem:
    target_id: str
    title: str


@dataclass(frozen=True)
class TargetPickerPageModel:
    query: str
    items: tuple[TargetPickerItem, ...] = ()
    offset: int = 0
    has_prev: bool = False
    has_next: bool = False
    total: int | None = None


@dataclass(frozen=True)
class LexicalAssociationRow:
    caption: str
    study_end: int
    word_id: str


@dataclass(frozen=True)
class LexicalSourceCredit:
    credit_text: str | None = None
    links: tuple[tuple[str, str, str], ...] = ()  # (title, url, summary)


@dataclass(frozen=True)
class LexicalTranslationAudit:
    status_heading: str
    original_text: str
    corrected_text: str | None
    reason: str | None
    credit: LexicalSourceCredit


@dataclass(frozen=True)
class LexicalAssociationAudit:
    caption: str
    reading_pending_note: bool


@dataclass(frozen=True)
class LexicalSourcesModel:
    review_fragment: dict
    notes: str | None
    jp_status_heading: str
    original_jp: str
    jp_reason: str | None
    current_jp: str | None
    reviewed_zh_text: str
    reviewed_zh_source_jp: str
    order_translation_explicit: Any
    zh_reason: str | None
    translations: tuple[LexicalTranslationAudit, ...] = ()
    associations: tuple[LexicalAssociationAudit, ...] = ()
    source_credit: LexicalSourceCredit = field(default_factory=LexicalSourceCredit)
    ai_generated_note: bool = False
    verify_urls: tuple[str, ...] = ()


@dataclass(frozen=True)
class LexicalProvenanceModel:
    review_id: str
    fragment: dict
    original_jp: str
    original_credit: LexicalSourceCredit
    reviewed_jp: str | None
    translations: tuple[tuple[str, str, LexicalSourceCredit], ...] = ()
    chinese_translation: str | None = None
    show_review_rows: bool = False
    notes: str | None = None
    verify_urls: tuple[str, ...] = ()
