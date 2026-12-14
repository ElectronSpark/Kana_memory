"""JSON and rich-presentation serializers for the KanaMemory Web adapter.

All helpers reuse existing pure display modules (furigana, pitch, lesson
diagrams, prosody cues, kana links) and never leak raw host filesystem paths.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from datetime import date, datetime
from enum import Enum
import json
from pathlib import Path
from typing import Any

from ..furigana_ui import _annotation_text
from ..lesson_diagram_scene import build_scene, svg_for_scene
from ..pitch_display import clean_pitch_preferences, pitch_display_variants
from ..prosody_cue import cue_layout
from ..question_presentation import question_presentation, response_instruction, response_operation
from ..question_readings import instruction_label


def to_jsonable(value: Any) -> Any:
    """Convert domain/service objects to deterministic JSON-serializable data."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return value.name
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_jsonable(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [to_jsonable(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True))
    return str(value)


def json_dumps(value: Any) -> str:
    return json.dumps(to_jsonable(value), ensure_ascii=False, separators=(",", ":"))


def _public_target_spans(prompt, presentation):
    if not isinstance(prompt, str):
        return []
    spans = []
    for span in presentation["target_spans"]:
        start, end, quote = span["start"], span["end"], span["quote"]
        if 0 <= start < end <= len(prompt) and quote == prompt[start:end]:
            spans.append({"start": start, "end": end, "quote": prompt[start:end]})
    return spans


def web_question_instruction(question, known, prompt):
    """Project the shared cue and quote explicitly marked, visible prompt text for Web."""
    presentation = question_presentation(question)
    spans = _public_target_spans(prompt, presentation)
    focus = None
    if presentation["target_spans"] and response_operation(question, presentation) == "word_reading":
        quotes = []
        for span in spans:
            quote = span["quote"]
            positions = [i for i in range(len(prompt)) if prompt.startswith(quote, i)]
            position = f"第{positions.index(span['start']) + 1}处" if len(positions) > 1 else ""
            quotes.append(f"{position}「{quote}」")
        focus = "、".join(quotes)
    text, role = response_instruction(question, presentation, reading_focus=focus)
    if text and known is not None and text == presentation["instruction"]:
        text = instruction_label(question, text, known) or text
    return text, role, spans, presentation["folded_hint"], bool(presentation["fold_hint"])


def serialize_furigana_segments(segments: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...] | None) -> list[dict[str, Any]]:
    """Serialize furigana spans into flat cells preserving readings and accent numbers."""
    if not segments:
        return []
    result: list[dict[str, Any]] = []
    for span in segments:
        if not isinstance(span, Mapping):
            continue
        surface = str(span.get("surface") or "")
        annotation = _annotation_text(span)
        entry: dict[str, Any] = {"surface": surface}
        if annotation:
            entry["annotation"] = annotation
        if span.get("reading"):
            entry["reading"] = str(span["reading"])
        if span.get("accent_number") is not None:
            entry["accent_number"] = to_jsonable(span["accent_number"])
        result.append(entry)
    return result


def serialize_pitch_block(record: Mapping[str, Any] | None, preferences: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Serialize pitch accent display data matching mobile's pitch_display contract."""
    settings = clean_pitch_preferences(preferences)
    if not any(settings.values()):
        return None
    variants = pitch_display_variants(record)
    if not variants:
        return {"settings": settings, "available": False, "variants": [], "fallback": "音高资料未收录"}
    serialized_variants = []
    for variant in variants:
        serialized_variants.append({
            "reading": variant.get("reading", ""),
            "position": variant.get("position"),
            "morae": list(variant.get("morae") or ()),
            "levels": list(variant.get("levels") or ()),
            "qualifier": variant.get("qualifier") or "",
            "display_source_form": variant.get("display_source_form") or "",
        })
    return {"settings": settings, "available": True, "variants": serialized_variants, "fallback": ""}


def serialize_lesson_diagram(diagram: Mapping[str, Any] | None, *, width: int = 360, font_scale: float = 1.0) -> dict[str, Any] | None:
    """Render a structured lesson diagram into standalone accessible SVG."""
    if not isinstance(diagram, Mapping):
        return None
    try:
        scene = build_scene(diagram, width=max(240, min(720, int(width))), font_scale=max(1.0, min(2.0, float(font_scale))))
        return {
            "kind": scene.get("kind", ""),
            "width": scene.get("width", width),
            "height": scene.get("height", 120),
            "description": scene.get("description", ""),
            "svg": svg_for_scene(scene),
        }
    except Exception:  # noqa: BLE001 - malformed optional diagram must not break lesson display
        return None


def serialize_prosody_cue(cue: Mapping[str, Any] | None, prompt: str, *, width: int = 320, scale: float = 1.0) -> dict[str, Any] | None:
    """Compute speech-contour coordinates using prosody_cue.cue_layout."""
    if not isinstance(cue, Mapping) or not prompt:
        return None
    try:
        layout = cue_layout(dict(cue), prompt, width=max(160, min(680, int(width))), scale=max(0.8, min(2.0, float(scale))))
        return to_jsonable(layout)
    except Exception:  # noqa: BLE001
        return None


def serialize_kana_links(text: str, kana_links: Any) -> list[dict[str, Any]]:
    """Split text into plain and clickable kana link runs using KanaLinkIndex."""
    raw = str(text or "")
    if not raw or kana_links is None:
        return [{"text": raw}] if raw else []
    try:
        spans = kana_links.spans(raw)
    except Exception:  # noqa: BLE001
        return [{"text": raw}]
    if not spans:
        return [{"text": raw}]
    runs: list[dict[str, Any]] = []
    cursor = 0
    for start, end, kana_id in spans:
        if start > cursor:
            runs.append({"text": raw[cursor:start]})
        runs.append({"text": raw[start:end], "kana_id": kana_id})
        cursor = end
    if cursor < len(raw):
        runs.append({"text": raw[cursor:]})
    return runs
