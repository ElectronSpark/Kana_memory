"""Pure data models and page binding snapshots for browse, cards, progress & settings (Design 13 S7.8b)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class KanaPageBinding:
    kana_filter: Any
    kana_grid: Any


@dataclass(frozen=True)
class WordsPageBinding:
    word_query: Any
    word_collection: Any
    word_results: Any
    word_page_label: Any
    word_offset: int
    current_words: list[dict[str, Any]]
    word_has_next: bool
    word_previous_button: Any
    word_next_button: Any
    word_help: Any


@dataclass(frozen=True)
class CardsPageBinding:
    card_query: Any
    card_state_picker: Any
    card_results: Any
    card_page_label: Any
    card_offset: int
    card_previous_button: Any
    card_next_button: Any


@dataclass(frozen=True)
class SettingsPageBinding:
    model_panel: Any
    settings_message: Any
    pitch_contour_switch: Any
    pitch_number_switch: Any


@dataclass
class AppViewsRuntimeState:
    """Mutable shell runtime state (not rolled back by BackStack)."""

    kana_render_tasks: set[Any] = field(default_factory=set)
    deleting_learning_data: bool = False
    pitch_views: list[Any] = field(default_factory=list)
    model_message: str = ""
    model_request: int = 0
    model_checking: bool = False
    model_downloading: bool = False
    service_message: str = "正在检查语音与手写服务…"


@dataclass(frozen=True)
class ModelControlsModel:
    status_text: str
    compact_ready: bool
    message: str
    show_download: bool
    download_text: str
    download_enabled: bool
    show_recheck: bool


@dataclass(frozen=True)
class ChineseVoiceEntry:
    language: str
    title: str
    detail: str


@dataclass(frozen=True)
class SettingsPageModel:
    service_message: str
    pitch_contour: bool
    pitch_number: bool
    chinese_voices: tuple[ChineseVoiceEntry, ...]
    version_footer: str


@dataclass(frozen=True)
class KanaBrowseModel:
    filter_choices: tuple[str, ...]
    large_table: bool
    guidance_lines: tuple[str, ...]


@dataclass(frozen=True)
class WordsBrowseModel:
    collection_choices: tuple[str, ...]
    help_note: str


@dataclass(frozen=True)
class CardsBrowseModel:
    state_choices: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class CardListEntryModel:
    content_id: str
    title: str
    subtitle: str
    summary_line: str


@dataclass(frozen=True)
class CardSkillRowModel:
    header: str
    due_line: str
    counts_line: str


@dataclass(frozen=True)
class CardSpellingRowModel:
    header: str
    counts_line: str
    status_line: str


@dataclass(frozen=True)
class CardIntervalRowModel:
    header: str
    skill_line: str
    due_shift_line: str


@dataclass(frozen=True)
class CardDetailModel:
    content_id: str
    kind: str
    title: str
    subtitle: str
    status_line: str
    suspended: bool
    buried: bool
    cards: tuple[CardSkillRowModel, ...]
    word_spelling_rows: tuple[CardSpellingRowModel, ...]
    word_interval_rows: tuple[CardIntervalRowModel, ...]
    history_lines: tuple[str, ...]


@dataclass(frozen=True)
class ProgressEventModel:
    title: str
    meta_line: str


@dataclass(frozen=True)
class ProgressPageModel:
    has_course_store: bool
    course_heading: str
    course_button_text: str
    kana_heading: str
    kana_lines: str
    kana_note: str
    recent_heading: str
    events: tuple[ProgressEventModel, ...]
    empty_text: str


@dataclass(frozen=True)
class NoticesPageModel:
    page_label: str
    body: str
    has_prev: bool
    has_next: bool
