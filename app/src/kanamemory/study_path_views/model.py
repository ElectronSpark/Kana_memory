"""Pure data models for study path browse, detail, reference & notes views (Design 13 S7.6c)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StudyPathPageBinding:
    """Page-scoped handles retained on BackStack via ``PAGE_BINDINGS``."""

    unit: tuple[str, str] | None = None
    section_id: str | None = None
    reference_entry_id: str | None = None


@dataclass
class StudyPathViewRuntimeState:
    """Mutable view runtime flags (not on BackStack)."""

    notice: str | None = None
    adding: bool = False
    queue_recomputed: bool = False


@dataclass(frozen=True)
class QueueRecomputeModel:
    show_recompute_button: bool
    show_recomputed_notice: bool


@dataclass(frozen=True)
class OtherRouteNextModel:
    route_id: str
    section_id: str
    label: str


@dataclass(frozen=True)
class NextControlsModel:
    can_continue: bool
    next_section_id: str | None
    next_section_title: str | None
    next_section_location: str | None
    next_section_snapshot: dict[str, Any] | None
    all_added_message: str | None
    others: tuple[OtherRouteNextModel, ...]


@dataclass(frozen=True)
class RouteRowModel:
    route_id: str
    body_text: str
    available: bool
    can_view: bool
    can_activate: bool
    show_enable_switch: bool
    enabled: bool
    is_local: bool
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class RouteListModel:
    rows: tuple[RouteRowModel, ...]


@dataclass(frozen=True)
class StageRowModel:
    stage_id: str
    label: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class UnitRowModel:
    unit_id: str
    label: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class SectionRowModel:
    section_id: str
    label: str
    feedback_fragment: dict[str, Any]


@dataclass(frozen=True)
class SectionEntryRowModel:
    kind: str  # "reference" | "item"
    title: str
    status: str
    content_id: str | None
    text_role: str
    index: int
    feedback_fragment: dict[str, Any]
    entry_id: str | None = None


@dataclass(frozen=True)
class SectionPageModel:
    section_id: str
    title: str
    progress_line: str
    is_optional: bool
    external_prerequisite_lines: tuple[str, ...]
    reference_only: bool
    is_completed: bool
    following_section_id: str | None
    has_new_entries: bool
    entries: tuple[SectionEntryRowModel, ...]
    mark_read_label: str | None


@dataclass(frozen=True)
class ReferencePageModel:
    entry_id: str
    script_label: str
    symbol: str
    feedback_fragment: dict[str, Any]
    playable_audio_label: str | None
    playable_audio_text: str | None
    romaji: str | None
    diagram: Any
    notes: tuple[str, ...]


@dataclass(frozen=True)
class NotesLinkModel:
    title: str
    url: str
    summary: str
