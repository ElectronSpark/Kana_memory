"""Pure data models and binding snapshots for practice setup and word-drill setup (Design 13 S7.8a)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class WordDrillPageBinding:
    """Widget handles captured in BackStack PAGE_BINDINGS for word_drill_setup."""

    direction_picker: Any
    keyboard_slot: Any
    count_input: Any
    script_picker: Any
    collection_picker: Any
    keyboard_picker: Any
    start_button: Any
    resume_button: Any
    summary: Any
    resume_slot: Any


@dataclass(frozen=True)
class PracticeSetupPageBinding:
    """Widget handles and form context captured in BackStack PAGE_BINDINGS for practice_setup."""

    kind_picker: Any
    mixed_kind_switches: dict[str, Any]
    practice_kinds_slot: Any
    practice_mode_hint: Any
    rounds_input: Any
    schedule_picker: Any
    rounds_slot: Any
    schedule_hint: Any
    script_picker: Any
    word_table_picker: Any
    practice_word_collection_picker: Any
    research_switch: Any
    scope_switches: dict[str, Any]
    scope_inventory_labels: dict[str, Any]
    batch_picker: Any
    batch_hint: Any
    count_picker: Any
    custom_count_input: Any
    custom_count_slot: Any
    practice_scope_card: Any
    practice_scope_slot: Any
    practice_scope_hint: Any
    practice_description: Any
    practice_script_label: Any
    practice_script_hint: Any
    practice_word_card: Any
    practice_word_slot: Any
    practice_services: Any
    practice_start_button: Any
    practice_count_summary: Any
    practice_count_caption: Any
    practice_count_hint: Any
    practice_replace_slot: Any
    preferences: dict[str, Any]
    temporary: bool = False


@dataclass
class PracticeSetupRuntimeState:
    """Mutable shell runtime state (not rolled back by BackStack)."""

    starting: bool = False
    start_token: Any = None
    start_task: Any = None
    scope_inventory_cache: dict[str, Any] = field(default_factory=dict)
    word_drill_pool_cache: dict[tuple[Any, ...], Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WordDrillFormModel:
    count: str
    direction: str
    direction_items: tuple[str, ...]
    script: str
    script_items: tuple[str, ...]
    collection: str
    collection_items: tuple[str, ...]
    keyboard: str
    keyboard_items: tuple[str, ...]
    note: str
    footer: str
    is_android: bool = False


@dataclass(frozen=True)
class WordDrillRefreshModel:
    show_keyboard: bool
    show_resume: bool
    resume_text: str
    start_text: str
    summary_text: str
    start_enabled: bool


@dataclass(frozen=True)
class PracticeSetupFormModel:
    temporary: bool
    temporary_note: str
    kind: str
    kind_items: tuple[str, ...]
    mixed_kind_items: tuple[tuple[str, str, bool], ...]
    script: str
    script_items: tuple[str, ...]
    word_table: str
    word_table_items: tuple[str, ...]
    word_collection: str
    word_collection_items: tuple[str, ...]
    research: bool
    scope_items: tuple[tuple[str, bool], ...]
    count: str
    count_items: tuple[str, ...]
    batch: str
    batch_items: tuple[str, ...]
    custom_count: str
    rounds: str
    schedule: str
    schedule_items: tuple[str, ...]
    kana_depth_button: str
    is_android: bool = False


@dataclass(frozen=True)
class PracticeReplaceCardModel:
    title: str
    note: str
    resume_text: str
    replace_text: str


@dataclass(frozen=True)
class PracticeRefreshViewModel:
    schedule_hint: str
    show_rounds: bool
    show_custom_count: bool
    batch_hint: str
    start_text: str
    description: str
    show_single_kind_hint: bool
    script_label: str
    script_hint: str
    wanted_mixed_kinds: tuple[str, ...]
    count_caption: str
    count_hint: str
    scope_hint: str
    scope_inventory_texts: dict[str, str]
    show_scope: bool
    show_word: bool
    service_messages_before_audio: tuple[str, ...]
    needs_audio: bool
    audio_ready: bool
    needs_handwriting: bool
    service_messages_after_model: tuple[str, ...]
    count_summary: str
    start_enabled: bool
