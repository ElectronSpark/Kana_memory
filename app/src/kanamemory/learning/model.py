"""Pure constants, presentation models, and runtime state for learning views (Design 13 S7.7)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

LEARNING_PREFS = "learning_preferences_v1"
PROMPT_PREFS = "prompt_display_v1"
STUDY_ORIENTATION_TITLE = "学习方式"
READ_ONLY_LINE = "这一项只需了解，不出题。"
READ_ONLY_DONE = "知道了"
EXAM_COMMON_CATEGORY = "考试与常用补充"
EXAM_COMMON_TRACK = "exam-common-20261025"
ALL_LIBRARIES = "全部库"


@dataclass(frozen=True)
class KanaFamiliarityOption:
    level: str
    caption: str
    primary: bool


@dataclass(frozen=True)
class KanaFamiliarityPageModel:
    script_label: str
    prompt: str
    study_ranges: tuple[tuple[int, int], ...]
    audio_text: str | None
    options: tuple[KanaFamiliarityOption, ...]


@dataclass(frozen=True)
class KanaIntroExampleModel:
    heading_text: str
    speak_text: str
    speak_label: str
    meaning: str


@dataclass(frozen=True)
class KanaIntroPageModel:
    title: str
    symbol: str
    subtitle: str
    audio_label: str | None
    audio_text: str | None
    diagram: Any
    note: str | None
    example: KanaIntroExampleModel | None


@dataclass(frozen=True)
class KanaIntroWaitModel:
    due_text: str


@dataclass(frozen=True)
class KindGroupSwitchModel:
    title: str
    enabled: bool
    member_summary: str | None


@dataclass(frozen=True)
class BatchSizePickerModel:
    family: str
    heading: str
    items: tuple[str, ...]
    selected: str


@dataclass(frozen=True)
class LearningSettingsPageModel:
    groups: tuple[KindGroupSwitchModel, ...]
    system_japanese: bool
    word_picker: BatchSizePickerModel
    grammar_picker: BatchSizePickerModel
    orientation_title: str = STUDY_ORIENTATION_TITLE
    learning_steps_picker: BatchSizePickerModel | None = None
    group_course_operations: bool = False
    word_intake_picker: BatchSizePickerModel | None = None
    grammar_first: bool = False
    non_typing_only: bool = False
    operation_comparison: tuple[str, ...] = ()


@dataclass(frozen=True)
class PromptSettingsPageModel:
    furigana: bool
    number: bool


@dataclass(frozen=True)
class SettingsHubPageModel:
    version: str
    build_number: int


@dataclass(frozen=True)
class LearningPitchBinding:
    context: dict[str, Any] | None = None


@dataclass(frozen=True)
class LearningLibraryPageBinding:
    family: str = "grammar"
    query_control: Any = None
    category_control: Any = None
    owner_control: Any = None


@dataclass(frozen=True)
class NativeLibraryVisit:
    family: str
    offset: int
    query: str
    draft: str
    category: str
    library: str
    kana_filter: str | None = None


@dataclass(frozen=True)
class LibraryTabCountModel:
    family: str
    label: str


@dataclass(frozen=True)
class LibraryEntryRowModel:
    item: dict[str, Any]
    button_text: str
    study_title_length: int
    feedback_fragment: dict[str, Any]
    reading: str = ""
    meaning: str = ""
    displayed_status: str = ""
    library_label: str = ""


@dataclass(frozen=True)
class LibraryUnavailableRowModel:
    text: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class LearningLibraryPageModel:
    family: str
    query: str
    categories: tuple[str, ...]
    category: str
    library_names: tuple[str, ...]
    library: str
    multiple_libraries: bool
    show_all_words_button: bool
    count_line: str
    other_tab_counts: tuple[LibraryTabCountModel, ...]
    next_item: dict[str, Any] | None
    page_feedback_fragment: dict[str, Any]
    entries: tuple[LibraryEntryRowModel, ...]
    has_previous: bool
    has_next: bool
    previous_offset: int
    next_offset: int
    unavailable_heading: str | None
    unavailable_rows: tuple[LibraryUnavailableRowModel, ...]
    exposed_summary_items: tuple[dict[str, Any], ...]
    matched_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class LearningDetailPageModel:
    page_title: str
    item: dict[str, Any]
    title_role: str
    unverified_notice: str | None
    has_dependencies: bool
    verified_teaching: bool
    enrolled: bool
    action_label: str
    position_line: str | None = None
    previous_content_id: str | None = None
    next_content_id: str | None = None


@dataclass(frozen=True)
class LearningReferencesPageModel:
    item_title: str
    reference_lines: tuple[str, ...]
    extra_urls: tuple[str, ...]


@dataclass(frozen=True)
class LearningDependenciesPageModel:
    heading: str
    prerequisites: tuple[dict[str, Any], ...]
    unresolved: bool


@dataclass(frozen=True)
class WordSensePickerModel:
    form: str
    sense_items: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class UnverifiedReferenceModel:
    page: str
    title: str
    body: str
    preview_label: str
    return_label: str


@dataclass
class LearningViewState:
    kana_intro_question: Any = None
    detail_item: dict[str, Any] | None = None
    detail_browse_ids: tuple[str, ...] = ()
    group_switches: dict[str, Any] = field(default_factory=dict)
    system_input: Any = None
    word_size_picker: Any = None
    grammar_size_picker: Any = None
    learning_steps_picker: Any = None
    prompt_kana_switch: Any = None
    prompt_number_switch: Any = None
    native_library: NativeLibraryVisit | None = None
    native_library_store: Any = None
