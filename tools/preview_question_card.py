"""Lightweight dev-environment mobile screen simulator for KanaMemory question cards.

Simulates how any question card (installed template, compact authoring entry,
compiled variants staging file, or raw question snapshot) renders on a target
mobile phone viewport across:
  - surfaces: ``course`` (learning_question / learning_feedback / detail) and
    ``deck`` (practice_deck question / result);
  - hypothetical answers: literal text/choice/romaji/kana, ``@correct``,
    ``@wrong``, ``@partial``, ``@reveal``, ``@assisted:<ans>``, ``@empty``,
    ``@self_right``, ``@self_wrong``;
  - expand/collapse states: ``hint`` (folded Chinese hint), ``rules`` (unmet
    early_rules), ``keypad`` (built-in kana keypad), ``self_check`` (deck
    self-check reveal), ``order_translation`` (detail order translation),
    plus ``--compare-expanded`` to emit both collapsed and expanded frames;
  - viewport & font scale: logical dp width/height (default 360x780) and
    system font scale (default 1.0; e.g. 1.3 for accessibility checks).

Outputs millisecond-fast text phone frames and structured layout/clarity JSON
by default, with optional lightweight Pillow PNG mockups (``--png-dir``).
Strictly read-only: never mutates learner databases or content files.
"""
from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "app" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Viewport presets in Android logical dp (width, height).
VIEWPORT_PRESETS: dict[str, tuple[int, int]] = {
    "compact": (320, 640),
    "phone": (360, 780),
    "s24": (384, 832),
    "large": (412, 915),
}

# App theme palette matching kanamemory/ui_theme.py & answer_feedback.py.
PALETTE = {
    "GREEN": "#1F6E43",
    "INK": "#1F2933",
    "MUTED": "#52606D",
    "PAPER": "#F8F8F4",
    "WHITE": "#FFFFFF",
    "NEUTRAL": "#EBF2ED",
    "SELECTED_TINT": "#DDF0E4",
    "HIGHLIGHT_BG": "#FFF3CD",
    "HIGHLIGHT_FG": "#8C3B00",
    "BORDER": "#D5DFD8",
    "ACCENT": "#A05212",
    "FOLD_LINE": "#C62828",
}

_POINT_TO_DP = 96.0 / 72.0
_HEADER_HEIGHT_DP = 64.0
_NAV_HEIGHT_DP = 58.0
_PAGE_PADDING_DP = 16.0
_TRAILING_PUNCT = "。？！?!. 　"
_EXPANDABLE_KEYS = frozenset({"hint", "rules", "keypad", "self_check", "order_translation", "option_notes"})


@dataclass
class ScreenNode:
    """One laid-out UI element inside a simulated mobile screen."""

    kind: str
    text: str = ""
    y_dp: float = 0.0
    height_dp: float = 0.0
    font_size: float = 14.0
    bold: bool = False
    color: str = PALETTE["INK"]
    bg_color: str = ""
    primary: bool = False
    compact: bool = False
    enabled: bool = True
    text_role: str = "ui"
    lines: int = 1
    wrapped_lines: list[str] = field(default_factory=list)
    above_fold: bool = True
    clipped_by_fold: bool = False
    expandable_id: str | None = None
    expanded: bool | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ClarityFlag:
    code: str
    severity: str  # "info" | "warn"
    message: str


@dataclass
class ScreenFrame:
    """One simulated phone screen (question, result, or detail)."""

    surface: str
    screen_kind: str  # "question" | "result" | "detail"
    scenario: str
    header_title: str
    viewport_dp: tuple[int, int]
    visible_height_dp: float
    font_scale: float
    known_mode: str
    expanded: list[str]
    question_id: str
    target_id: str
    kind: str
    input_mode: str
    nodes: list[ScreenNode]
    metrics: dict[str, Any]
    flags: list[ClarityFlag]
    grading: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "surface": self.surface,
            "screen_kind": self.screen_kind,
            "scenario": self.scenario,
            "header_title": self.header_title,
            "viewport_dp": list(self.viewport_dp),
            "visible_height_dp": round(self.visible_height_dp, 1),
            "font_scale": self.font_scale,
            "known_mode": self.known_mode,
            "expanded": list(self.expanded),
            "question_id": self.question_id,
            "target_id": self.target_id,
            "kind": self.kind,
            "input_mode": self.input_mode,
            "grading": self.grading,
            "metrics": self.metrics,
            "flags": [asdict(f) for f in self.flags],
            "nodes": [asdict(n) for n in self.nodes],
        }


# ------------------------------------------------------------------ Text & dp layout math


def char_units(ch: str) -> float:
    if ch == "\t":
        return 2.0
    if ch == "⓪" or unicodedata.east_asian_width(ch) in ("W", "F", "A"):
        return 1.0
    return 0.6


def text_dp_width(text: str, font_size: float, font_scale: float) -> float:
    units = sum(char_units(c) for c in text)
    return units * font_size * _POINT_TO_DP * font_scale


def wrap_dp_lines(text: str, available_dp: float, font_size: float, font_scale: float) -> list[str]:
    """Wrap text faithfully to logical Android dp width (matching furigana_ui.py glyph widths)."""
    if not text:
        return [""]
    avail = max(24.0, available_dp)
    out: list[str] = []
    for raw_para in str(text).split("\n"):
        if not raw_para:
            out.append("")
            continue
        buf: list[str] = []
        width = 0.0
        for ch in raw_para:
            cw = char_units(ch) * font_size * _POINT_TO_DP * font_scale
            if buf and width + cw > avail:
                if ch in "。、，．！？!?」』）】" and len(buf) > 1:
                    prev = buf.pop()
                    out.append("".join(buf))
                    buf = [prev, ch]
                    width = text_dp_width(prev + ch, font_size, font_scale)
                else:
                    out.append("".join(buf))
                    buf = [ch]
                    width = cw
            else:
                buf.append(ch)
                width += cw
        if buf:
            out.append("".join(buf))
    return out or [""]


def line_height_dp(font_size: float, font_scale: float) -> float:
    return font_size * _POINT_TO_DP * font_scale * 1.35


def button_height_dp(
    text: str,
    available_dp: float,
    *,
    font_size: float = 14.0,
    font_scale: float = 1.0,
    base_height: float = 46.0,
    compact: bool = False,
) -> tuple[float, list[str]]:
    pad_x = 12.0 if compact else 24.0
    wrapped = wrap_dp_lines(text, max(32.0, available_dp - pad_x), font_size, font_scale)
    min_h = max(base_height, 2.0 * font_size + 20.0) * font_scale
    text_h = len(wrapped) * line_height_dp(font_size, font_scale) + (14.0 if compact else 18.0) * font_scale
    return max(min_h, text_h), wrapped


# ------------------------------------------------------------------ Input loading & normalization


def _catalog_item(target_id: str | None) -> dict[str, Any] | None:
    if not target_id:
        return None
    from kanamemory import learning_content

    try:
        return learning_content.get_learning_item(target_id)
    except Exception:
        return None


def _default_input_mode(kind: str, raw: Mapping[str, Any]) -> str:
    if isinstance(raw.get("input_mode"), str) and raw["input_mode"]:
        return raw["input_mode"]
    if kind == "grammar_reorder" or "blocks" in raw:
        return "reorder"
    if raw.get("choices") or raw.get("options"):
        return "choice"
    return "text"


def _default_ability(kind: str, item: Mapping[str, Any] | None) -> str:
    from kanamemory.question_kinds import REGISTRY

    spec = REGISTRY.get(kind)
    if spec is not None and getattr(spec, "ability", None):
        return str(spec.ability)
    if item and isinstance(item.get("abilities"), Sequence) and item["abilities"]:
        return str(item["abilities"][0])
    if kind in {"grammar_meaning", "grammar_audio_meaning", "vocab_meaning", "vocab_audio_meaning",
                "vocab_audio_word", "reading_comprehension", "listening_comprehension", "pronunciation_rule"}:
        return "understanding"
    if kind in {"vocab_reading", "vocab_reading_choice", "vocab_orthography"}:
        return "reading"
    return "application" if kind.startswith("grammar_") or kind in {"targeted_correction", "controlled_sentence_production"} else "use"


def normalize_card_input(
    raw: Mapping[str, Any],
    *,
    fields: Mapping[str, Any] | None = None,
    overlay: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Convert any KanaMemory card representation into (question_dict, preview_extras).

    Accepts:
      1. Compiled staging variant: ``{"key", "target_id", "kind", "template"}``
      2. Compact authoring entry (``build_question_batch.py``): ``{"target_id", "kind", "blocks"|...}``
      3. Direct App ``LearningQuestion`` snapshot
    """
    extras: dict[str, Any] = {
        "glosses": [],
        "needs": [],
        "overlay": dict(overlay) if isinstance(overlay, Mapping) else {},
        "source_key": str(raw.get("key") or raw.get("id") or "preview"),
    }
    if isinstance(raw.get("overlay"), Mapping):
        extras["overlay"] = {**extras["overlay"], **dict(raw["overlay"])}

    # Case 1: Compiled staging variant {"key", "target_id", "kind", "template"}
    if isinstance(raw.get("template"), Mapping):
        tpl = deepcopy(dict(raw["template"]))
        target_id = str(raw.get("target_id") or tpl.get("target_id") or "")
        kind = str(raw.get("kind") or tpl.get("kind") or "")
        item = _catalog_item(target_id)
        q = _build_question_from_template(tpl, target_id=target_id, kind=kind, item=item, key=extras["source_key"])
        side = fields.get(raw.get("key")) if isinstance(fields, Mapping) and raw.get("key") else None
        if isinstance(side, Mapping):
            extras["glosses"] = list(side.get("glosses") or [])
            extras["needs"] = list(side.get("needs") or [])
            if side.get("option_notes") and not q.get("option_notes"):
                q["option_notes"] = dict(side["option_notes"])
            if side.get("answer_display"):
                extras["answer_display"] = side["answer_display"]
            if side.get("answer_reading"):
                extras["answer_reading"] = side["answer_reading"]
        return q, extras

    # Case 2: Compact authoring entry (has blocks OR lacks input_mode + has build_question_batch fields)
    is_compact = (
        "blocks" in raw
        or (
            "input_mode" not in raw
            and "kind" in raw
            and ("prompt" in raw or "blocks" in raw)
            and ("answer" in raw or "blocks" in raw)
        )
    )
    if is_compact:
        entry = deepcopy(dict(raw))
        entry.setdefault("key", extras["source_key"])
        entry.setdefault("scenario", "preview")
        entry.setdefault("feedback", entry.get("answer") or "".join(entry.get("blocks") or ()))
        target_id = str(entry.get("target_id") or "preview:item")
        entry["target_id"] = target_id
        tpl = _compile_compact_entry(entry)
        item = _catalog_item(target_id)
        q = _build_question_from_template(
            tpl, target_id=target_id, kind=str(entry["kind"]), item=item, key=entry["key"]
        )
        if entry.get("glosses"):
            extras["glosses"] = list(entry["glosses"])
        if entry.get("needs"):
            extras["needs"] = list(entry["needs"])
        if entry.get("option_notes") and not q.get("option_notes"):
            q["option_notes"] = dict(entry["option_notes"])
        if entry.get("answer_display"):
            extras["answer_display"] = entry["answer_display"]
        if entry.get("answer_reading"):
            extras["answer_reading"] = entry["answer_reading"]
        return q, extras

    # Case 3: Direct App LearningQuestion snapshot
    q = deepcopy(dict(raw))
    target_id = str(q.get("target_id") or "preview:item")
    kind = str(q.get("kind") or "grammar_cloze")
    item = _catalog_item(target_id)
    q.setdefault("id", extras["source_key"])
    q.setdefault("target_id", target_id)
    q.setdefault("kind", kind)
    q.setdefault("input_mode", _default_input_mode(kind, q))
    q.setdefault("family", item.get("family", "grammar") if item else ("word" if kind.startswith("vocab_") else "grammar"))
    q.setdefault("domain", item.get("domain", q["family"]) if item else q["family"])
    q.setdefault("ability", _default_ability(kind, item))
    q.setdefault("prompt", "")
    q.setdefault("task", "")
    q.setdefault("answer", "")
    q.setdefault("choices", list(q.get("options") or []))
    q.setdefault("accepted_answers", [q["answer"]] if q.get("answer") else [])
    q.setdefault("feedback", q.get("answer", ""))
    q.setdefault("strict", q["input_mode"] == "choice")
    if q.get("glosses"):
        extras["glosses"] = list(q["glosses"])
    if q.get("needs"):
        extras["needs"] = list(q["needs"])
    return q, extras


def _compile_compact_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Compile a compact authoring entry using build_question_batch when applicable, else cleanly normalize."""
    import importlib

    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    bqb = importlib.import_module("build_question_batch")
    if entry.get("kind") in bqb.DEFAULT_FAMILY:
        return bqb.build_template(entry)
    # Fallback for kinds outside DEFAULT_FAMILY (e.g., pronunciation / audio / listening drafts).
    mode = _default_input_mode(str(entry["kind"]), entry)
    tpl: dict[str, Any] = {
        "prompt": entry.get("prompt", ""),
        "task": entry.get("task", ""),
        "answer": entry.get("answer", ""),
        "input_mode": mode,
        "choices": list(entry.get("choices") or []),
        "accepted_answers": list(dict.fromkeys([entry.get("answer", ""), *(entry.get("accepted") or [])])),
        "strict": entry.get("strict", mode == "choice"),
        "feedback": entry.get("feedback", ""),
    }
    if entry.get("hint"):
        tpl["hint"] = entry["hint"]
    if entry.get("option_notes"):
        tpl["option_notes"] = dict(entry["option_notes"])
    if entry.get("wrong"):
        tpl["known_wrong"] = list(entry["wrong"])
    if entry.get("audio_text"):
        tpl["audio_text"] = entry["audio_text"]
    return tpl


def _build_question_from_template(
    tpl: dict[str, Any],
    *,
    target_id: str,
    kind: str,
    item: Mapping[str, Any] | None,
    key: str,
) -> dict[str, Any]:
    mode = _default_input_mode(kind, tpl)
    family = (item.get("family") if item else None) or ("word" if kind.startswith("vocab_") else "grammar")
    domain = (item.get("domain") if item else None) or family
    ability = _default_ability(kind, item)
    q: dict[str, Any] = {
        "id": f"preview:{key}",
        "target_id": target_id,
        "family": family,
        "domain": domain,
        "ability": ability,
        "kind": kind,
        "input_mode": mode,
        "prompt": tpl.get("prompt", ""),
        "task": tpl.get("task", ""),
        "choices": list(tpl.get("choices") or []),
        "answer": tpl.get("answer", ""),
        "accepted_answers": list(tpl.get("accepted_answers") or ([tpl["answer"]] if tpl.get("answer") else [])),
        "feedback": tpl.get("feedback", ""),
        "strict": bool(tpl.get("strict", mode == "choice")),
        "safe": bool(tpl.get("safe", False)),
    }
    for optional in (
        "hint",
        "hint_policy",
        "option_notes",
        "known_wrong",
        "practice",
        "readings",
        "support",
        "audio_text",
        "audio_only",
        "prompt_visible",
        "has_hidden_transcript",
        "gloss",
        "text_roles",
        "multi_cloze",
        "word_bank",
        "order_translation",
    ):
        if optional in tpl:
            q[optional] = deepcopy(tpl[optional])
    return q


def load_installed_question(
    item_id: str,
    kind: str,
    *,
    variant: int | None = None,
    sha_prefix: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load an actual question built by the App from the installed teaching pack."""
    from kanamemory import learning_content, learning_questions

    item = learning_content.get_learning_item(item_id)
    if item is None:
        raise ValueError(f"Unknown learning item: {item_id!r}")
    templates = learning_questions.practice_templates(item).get(kind) or []
    picked_variant = 0 if variant is None else variant
    if sha_prefix:
        matched = None
        for idx, raw in enumerate(templates):
            fp = learning_questions.template_fingerprint(raw)
            if fp.startswith(sha_prefix):
                matched = idx
                break
        if matched is None:
            raise ValueError(f"No template sha matching {sha_prefix!r} in {item_id} / {kind}")
        picked_variant = matched
    q = learning_questions.build_learning_question(item, kind, variant=picked_variant)
    extras: dict[str, Any] = {
        "glosses": [],
        "needs": [],
        "overlay": {},
        "source_key": f"{item_id}:{kind}:{picked_variant}",
    }
    return q, extras


def load_input_cards(
    path: Path | None,
    *,
    raw_json: str | None = None,
    fields_path: Path | None = None,
    key: str | None = None,
    index: int | None = None,
    load_all: bool = False,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Load one or more card inputs from a JSON file or raw JSON string."""
    text = raw_json if raw_json is not None else path.read_text(encoding="utf-8-sig")
    data = json.loads(text)
    fields = json.loads(fields_path.read_text(encoding="utf-8-sig")) if fields_path else None

    entries: list[dict[str, Any]]
    if isinstance(data, list):
        entries = [e for e in data if isinstance(e, dict)]
    elif isinstance(data, dict) and isinstance(data.get("variants"), list):
        entries = [e for e in data["variants"] if isinstance(e, dict)]
    elif isinstance(data, dict):
        entries = [data]
    else:
        raise ValueError("Input JSON must be an object, a list of objects, or {'variants': [...]}")

    if key is not None:
        entries = [e for e in entries if e.get("key") == key or e.get("id") == key]
        if not entries:
            raise ValueError(f"No card found matching key={key!r}")
    elif index is not None:
        if not (0 <= index < len(entries)):
            raise ValueError(f"Card index {index} out of range (0..{len(entries) - 1})")
        entries = [entries[index]]
    elif not load_all and len(entries) > 1:
        entries = [entries[0]]

    return [normalize_card_input(e, fields=fields) for e in entries]


# ------------------------------------------------------------------ Known-ID resolution & helpers


_ROUTE_ORDER_CACHE: tuple[list[str], frozenset[str]] | None = None


def _route_order_and_kana() -> tuple[list[str], frozenset[str]]:
    """Return ``(course_ids_in_main_route_order, kana_entry_ids)`` from study_path_catalog (cached)."""
    global _ROUTE_ORDER_CACHE
    if _ROUTE_ORDER_CACHE is not None:
        return _ROUTE_ORDER_CACHE
    from kanamemory import learning_content
    from kanamemory.study_path_catalog import build_study_path, flatten_sections

    items = learning_content.learning_items()
    path = build_study_path([], items)
    order: list[str] = []
    seen: set[str] = set()
    kana_ids: set[str] = set()
    for section in flatten_sections(path):
        for entry in section.get("entries", section.get("items", ())):
            cid = entry.get("content_id") if isinstance(entry, Mapping) else entry
            if not isinstance(cid, str):
                continue
            if cid.startswith("kana:"):
                kana_ids.add(cid)
            elif cid not in seen:
                seen.add(cid)
                order.append(cid)
    _ROUTE_ORDER_CACHE = (order, frozenset(kana_ids))
    return _ROUTE_ORDER_CACHE


def resolve_known_ids(
    target_id: str,
    *,
    mode: str = "before",
    explicit: Sequence[str] = (),
) -> frozenset[str]:
    """Compute a realistic ``known_ids`` set without touching any learner database."""
    if explicit:
        return frozenset(explicit)
    if mode == "none":
        return frozenset()
    from kanamemory import learning_content

    all_ids = [item["id"] for item in learning_content.learning_items()]
    order, kana_ids = _route_order_and_kana()
    if mode == "all":
        return frozenset(all_ids) | kana_ids
    # mode == "before": everything strictly earlier on the main route plus kana & sound intro items.
    if target_id in order:
        pos = order.index(target_id)
        known = set(order[:pos]) | set(kana_ids)
        for item in learning_content.learning_items():
            if item.get("domain") == "pronunciation" and item["id"] not in order:
                known.add(item["id"])
        return frozenset(known)
    return frozenset()


def _prompt_segments_for_display(
    question: dict[str, Any],
    *,
    known_ids: frozenset[str],
    furigana: str = "unknown",
    pitch: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    """Return (segments, has_ruby) using the real question_support.prompt_support plan."""
    from kanamemory.question_support import prompt_support

    prefs = {
        "furigana": furigana != "off",
        "accent": bool(pitch),
        "furigana_mode": furigana,
    }
    try:
        plan = prompt_support(question, prefs, known_ids)
    except Exception:
        return [{"surface": str(question.get("prompt", ""))}], False
    segs = list(plan.get("segments") or [])
    has_ruby = bool(plan.get("furigana_visible") or plan.get("accent_visible")) and any(
        s.get("reading") or s.get("accent_number") is not None or s.get("accent_phrases") for s in segs
    )
    if not segs:
        segs = [{"surface": str(plan.get("prompt", question.get("prompt", "")))}]
    return segs, has_ruby


def _format_spans_inline(text: str, spans: Sequence[Mapping[str, Any]]) -> str:
    """Visually mark highlighted target spans in text frames as «span» without changing underlying text."""
    if not text or not spans:
        return text
    ordered = sorted(
        (s for s in spans if isinstance(s.get("start"), int) and isinstance(s.get("end"), int)
         and 0 <= s["start"] < s["end"] <= len(text)),
        key=lambda s: s["start"],
    )
    if not ordered:
        return text
    # Do not wrap the entire prompt (that's the default fallback span for production/reorder).
    if len(ordered) == 1 and ordered[0]["start"] == 0 and ordered[0]["end"] == len(text):
        return text
    parts: list[str] = []
    pos = 0
    for sp in ordered:
        if sp["start"] < pos:
            continue
        parts.append(text[pos : sp["start"]])
        parts.append(f"«{text[sp['start'] : sp['end']]}»")
        pos = sp["end"]
    parts.append(text[pos:])
    return "".join(parts)


def _requirements_reader(question: dict[str, Any], extras: Mapping[str, Any]):
    """Build a shared_requirements-compatible zero-arg reader merging authored ``needs``."""
    from kanamemory import question_support

    try:
        base_reader = question_support.shared_requirements(question)
    except Exception:
        base_reader = None
    extra_needs = frozenset(str(nid) for nid in (extras.get("needs") or ()) if isinstance(nid, str) and nid)

    def read():
        base = base_reader() if callable(base_reader) else None
        if not extra_needs:
            return base
        return frozenset(base or ()) | extra_needs

    return read


def _safe_input_placeholder(
    question: Mapping[str, Any],
    *,
    native: bool,
    romaji: bool = False,
    group: str | None = None,
) -> str:
    """Match answer_input_ui._input_placeholder without requiring toga on bare system Python."""
    try:
        from kanamemory.answer_input_ui import _input_placeholder

        return _input_placeholder(question, native=native, romaji=romaji, group=group)
    except ImportError:
        pass
    if isinstance(question, Mapping) and question.get("kind") == "targeted_correction":
        from kanamemory.question_kinds.grammar_production import correction_slot

        if correction_slot(question) is not None:
            if group == "罗马音":
                return "输入修正后的高亮部分或完整句子（罗马音）"
            if group == "ABC":
                return "用系统键盘输入修正后的高亮部分或完整句子"
            if native:
                return "用下方按键输入修正后的高亮部分或完整句子"
            return "输入修正后的高亮部分或完整句子（罗马音或假名）" if romaji else "输入修正后的高亮部分或完整句子"
        if group == "罗马音":
            return "输入修改后的完整句子（罗马音）"
        if group == "ABC":
            return "用系统键盘输入修改后的完整句子"
        if native:
            return "用下方按键输入修改后的完整句子"
        return "输入修改后的完整句子（罗马音或假名）" if romaji else "输入修改后的完整句子"
    if group == "罗马音":
        return "输入罗马音，例如 a・ka・sa"
    if group == "ABC":
        return "用系统键盘输入假名或汉字"
    if native:
        return "用下方按键作答"
    return "输入罗马音或假名，例如 a・ka・sa" if romaji else "输入答案"


def _merge_gloss_and_rules(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    *,
    known_ids: frozenset[str],
    probe: bool = False,
    furigana: str = "unknown",
) -> tuple[str | None, str | None, list[dict[str, Any]]]:
    """Resolve (context_hint, gloss_text, rule_hints) purely in memory."""
    from kanamemory import question_support
    from kanamemory.question_kinds.grammar_audio_meaning import shown_before_answer

    display = question_support.learning_question_display(question)
    context_hint = (
        display["context_hint"]
        if display.get("context_hint") and shown_before_answer(question, display["context_hint"])
        else None
    )
    hints: list[dict[str, Any]] = []
    for g in display.get("background_glosses") or ():
        if g.get("target_id") not in known_ids:
            hints.append(dict(g))
    for g in extras.get("glosses") or ():
        tid = g.get("lesson_id") or g.get("target_id")
        if tid and tid in known_ids:
            continue
        if g.get("surface") and g.get("meaning"):
            hints.append({"surface": g["surface"], "meaning": g["meaning"], "target_id": tid, "start": g.get("start", 0)})
    requires = _requirements_reader(question, extras)
    try:
        unmet = question_support.unmet_requirement_glosses(question, known_ids, requires=requires)
    except Exception:
        unmet = []
    for g in unmet or ():
        if g.get("target_id") not in known_ids:
            hints.append(dict(g))
    if probe:
        hints = [h for h in hints if h.get("target_id") != question.get("target_id")]
    hints = [h for h in hints if shown_before_answer(question, h.get("surface", ""), h.get("meaning", ""))]
    # Drop cognate reading-only glosses (e.g. 学生：がくせい) already shown by prompt ruby, and sub-word duplicates.
    if hints and furigana != "off" and any(
        isinstance(h.get("reading"), str) and h.get("reading") and h.get("meaning") == h.get("reading")
        for h in hints
    ):
        segs, has_ruby = _prompt_segments_for_display(question, known_ids=known_ids, furigana=furigana, pitch=False)
        if has_ruby:
            ruby_ranges = [
                (s["start"], s["end"]) for s in segs
                if s.get("reading") and type(s.get("start")) is int and type(s.get("end")) is int
            ]
            ruby_surfaces = {s.get("surface") for s in segs if s.get("reading") and isinstance(s.get("surface"), str)}
            hints = [
                h for h in hints
                if not (
                    isinstance(h.get("reading"), str) and h.get("reading") and h.get("meaning") == h.get("reading")
                    and (
                        (type(h.get("start")) is int and type(h.get("end")) is int
                         and any(rs <= h["start"] and h["end"] <= re_ for rs, re_ in ruby_ranges))
                        or h.get("surface") in ruby_surfaces
                    )
                )
            ]
    prompt_str = str(question.get("prompt") or "")
    if hints and prompt_str:
        surfaces = [str(h.get("surface") or "") for h in hints]
        filtered_hints: list[dict[str, Any]] = []
        for h in hints:
            surface = str(h.get("surface") or "")
            longer = [other for other in surfaces if len(other) > len(surface) and surface and surface in other]
            if longer:
                remainder = prompt_str
                for big in sorted(set(longer), key=len, reverse=True):
                    remainder = remainder.replace(big, "")
                if surface not in remainder:
                    continue
            filtered_hints.append(h)
        hints = filtered_hints
    gloss_text = None
    if hints:
        dedup = list(dict.fromkeys((h["surface"], h["meaning"]) for h in hints))
        gloss_text = " · ".join(f"{s}：{m}" for s, m in dedup)
    try:
        rule_hints = [
            h
            for h in (question_support.unmet_rule_hints(question, known_ids, requires=requires) or ())
            if shown_before_answer(question, h.get("title"), *h.get("lines", ()))
        ]
    except Exception:
        rule_hints = []
    return context_hint, gloss_text, rule_hints


def _norm_answer(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).strip().rstrip("。？！?!. 　")


def _effective_known_wrong_note(question: dict[str, Any], entered: str, extras: Mapping[str, Any]) -> str:
    """Resolve known_wrong explanation from inline preview overlay first, then installed answer_overlay."""
    from kanamemory.answer_policy import overlay as overlay_mod
    from kanamemory.answer_policy.source import known_wrong_feedback

    ov = extras.get("overlay")
    if isinstance(ov, Mapping) and ov:
        policy = overlay_mod.effective(question, ov, normal=_norm_answer)
        note = overlay_mod.row_feedback(policy, _norm_answer(entered), _norm_answer)
        if note:
            return note
    return known_wrong_feedback(question, entered)


_SPEAKER_PREFIX_RE = re.compile(r"^[ \t　]*[A-ZＡ-Ｚ][：:][ \t　]*")


def _clean_wrong_dialogue(raw: str, answer_canonical: str) -> str:
    """Strip A：/B： dialogue prefixes from a known_wrong fixture so it never triggers the romaji guard."""
    lines = [_SPEAKER_PREFIX_RE.sub("", ln).strip() for ln in str(raw).splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return str(raw)
    if len(lines) > 1 and "\n" not in answer_canonical:
        # Pick the line most similar to the single-line answer (usually the B line being corrected).
        best = max(lines, key=lambda ln: len(set(ln) & set(answer_canonical)))
        return best
    return "\n".join(lines)


def _pick_wrong_answer(
    question: dict[str, Any],
    choices: Sequence[str],
    answer_canonical: str,
    *,
    mode: str,
) -> str:
    """Choose a realistic wrong answer that never collides with accepted answers or triggers dialogue-prefix refusal."""
    from kanamemory.learning_questions import grade_learning_answer, reorder_cue

    if choices:
        if mode == "reorder":
            cue = reorder_cue(question)
            return next((c for c in choices if c != answer_canonical and c != cue), choices[0])
        return next((c for c in choices if c != answer_canonical), choices[0])
    if question.get("known_wrong"):
        cand = str(question["known_wrong"][0])
        if question.get("kind") == "targeted_correction":
            cleaned = _clean_wrong_dialogue(cand, answer_canonical)
            if cleaned:
                return cleaned
        return cand
    for fallback in ("ちがいます", "べつのこたえ", "わかりません", "みかん", "ねこ"):
        if _norm_answer(fallback) == _norm_answer(answer_canonical):
            continue
        try:
            if grade_learning_answer(question, fallback).get("status") != "correct":
                return fallback
        except Exception:
            return fallback
    return "べつのこたえ"


def _grade_hypothetical(
    question: dict[str, Any],
    spec: str,
    extras: Mapping[str, Any],
    *,
    system_japanese: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Grade one hypothetical answer specification using the real App grading pipeline."""
    from kanamemory.answer_input import reading_input_conversion
    from kanamemory.answer_policy import overlay as overlay_mod
    from kanamemory.learning_questions import grade_learning_answer

    mode = question.get("input_mode", "choice")
    choices = list(question.get("choices") or [])
    answer_canonical = str(question.get("answer", ""))
    revealed = False
    assisted = False
    label = spec

    if spec in {"@reveal", "reveal"}:
        revealed = True
        assisted = True
        entered = ""
        label = "显示答案 (revealed)"
    elif spec in {"@empty", "empty"}:
        entered = ""
        label = "空提交 (refused)"
    elif spec in {"@correct", "correct"}:
        entered = answer_canonical
        label = f"正确: {entered}"
    elif spec in {"@wrong", "wrong"}:
        entered = _pick_wrong_answer(question, choices, answer_canonical, mode=mode)
        label = f"错误: {entered}"
    elif spec in {"@partial", "partial"}:
        if question.get("kind") == "targeted_correction":
            entered = _extract_partial_correction(question)
        elif mode == "reorder" and len(choices) >= 2:
            entered = choices[1]
        else:
            entered = answer_canonical[: max(1, len(answer_canonical) // 2)]
        label = f"局部作答: {entered}"
    elif spec.startswith("@assisted:"):
        assisted = True
        entered = spec[len("@assisted:") :]
        if entered in {"@correct", "correct"}:
            entered = answer_canonical
        label = f"用提示后答: {entered}"
    elif spec in {"@self_right", "self_right"}:
        return "自查：答对了", {
            "status": "correct",
            "correct": True,
            "answered_text": answer_canonical,
            "outcome": "correct",
            "assisted": False,
            "revealed": False,
            "self_check": True,
        }
    elif spec in {"@self_wrong", "self_wrong"}:
        return "自查：还不会", {
            "status": "incorrect",
            "correct": False,
            "answered_text": "",
            "outcome": "incorrect",
            "assisted": False,
            "revealed": False,
            "self_check": True,
        }
    else:
        entered = spec

    # Convert romaji via App's real reading_input_conversion when appropriate.
    prepared = entered
    refusal: str | None = None
    if not revealed:
        if not str(entered).strip():
            refusal = "请先作答。"
        elif mode in {"text", "free_text", "sentence_production"} and not system_japanese:
            conv = reading_input_conversion(question, entered)
            if conv is not None:
                if conv.get("complete"):
                    prepared = str(conv["text"])
                else:
                    refusal = "请补全罗马音，或切换假名按键修改。"

    if refusal is not None:
        return label, {
            "status": "refused",
            "correct": None,
            "answered_text": entered,
            "outcome": "refused",
            "refusal": refusal,
            "assisted": assisted,
            "revealed": False,
        }

    # Apply inline preview overlay overrides (strict / accepted / known_wrong) using the real overlay module.
    eval_q = deepcopy(question)
    ov = extras.get("overlay")
    if isinstance(ov, Mapping) and ov:
        policy = overlay_mod.effective(eval_q, ov, normal=_norm_answer)
        eval_q = dict(overlay_mod.view(eval_q, policy))

    if not revealed:
        from kanamemory.learning_questions import correction_partial_refusal

        partial_refusal = correction_partial_refusal(eval_q, prepared)
        if partial_refusal:
            return label, {
                "status": "refused",
                "correct": None,
                "answered_text": prepared,
                "raw_input": entered,
                "outcome": "refused",
                "refusal": partial_refusal,
                "assisted": assisted,
                "revealed": False,
            }

    graded = grade_learning_answer(eval_q, prepared)
    outcome = "revealed" if revealed else graded["status"]
    correct = None if outcome == "unresolved" else (graded["status"] == "correct")
    result = {
        **graded,
        "answered_text": prepared,
        "raw_input": entered,
        "correct": correct,
        "outcome": outcome,
        "assisted": assisted,
        "revealed": revealed,
    }
    return label, result


def _extract_partial_correction(question: Mapping[str, Any]) -> str:
    """Derive the local corrected fragment when simulating partial input on targeted_correction."""
    from kanamemory.learning_questions import typed_answer_normal
    from kanamemory.question_kinds.grammar_production import correction_slot

    answer = str(question.get("answer", "")).rstrip(_TRAILING_PUNCT)
    normal = typed_answer_normal(question) if isinstance(question, dict) else None
    slot = correction_slot(question, normal=normal)
    if slot is not None:
        prefix, _wrong, suffix = slot
        if normal is not None:
            np, ns, na = normal(prefix), normal(suffix), normal(answer)
            right = len(na) - len(ns) if ns else len(na)
            if na.startswith(np) and na.endswith(ns) and right > len(np):
                return na[len(np) : right]
        if answer.startswith(prefix) and (not suffix or answer.endswith(suffix)):
            right = len(answer) - len(suffix) if suffix else len(answer)
            if right > len(prefix):
                return answer[len(prefix) : right]
    return answer[: max(1, len(answer) // 3)]


# ------------------------------------------------------------------ Layout builder


class _LayoutBuilder:
    """Accumulates ScreenNodes vertically with exact Android dp geometry."""

    def __init__(self, width_dp: int, height_dp: int, font_scale: float, *, show_nav: bool = False):
        self.width_dp = width_dp
        self.height_dp = height_dp
        self.font_scale = font_scale
        self.content_width_dp = max(120.0, float(width_dp) - 2.0 * _PAGE_PADDING_DP)
        self.visible_height_dp = max(160.0, float(height_dp) - _HEADER_HEIGHT_DP - (_NAV_HEIGHT_DP if show_nav else 0.0) - 2.0 * _PAGE_PADDING_DP)
        self.y_dp = 0.0
        self.nodes: list[ScreenNode] = []

    def _finish_node(self, node: ScreenNode, margin_bottom: float) -> ScreenNode:
        node.y_dp = round(self.y_dp, 1)
        node.height_dp = round(node.height_dp, 1)
        bottom = self.y_dp + node.height_dp
        node.above_fold = bottom <= self.visible_height_dp
        node.clipped_by_fold = self.y_dp < self.visible_height_dp < bottom
        self.nodes.append(node)
        self.y_dp = bottom + margin_bottom
        return node

    def add_label(
        self,
        kind: str,
        text: str,
        *,
        size: float = 14.0,
        color: str = PALETTE["INK"],
        bold: bool = False,
        text_role: str = "ui",
        margin_bottom: float = 8.0,
        bg_color: str = "",
        extra: dict[str, Any] | None = None,
    ) -> ScreenNode:
        wrapped = wrap_dp_lines(text, self.content_width_dp, size, self.font_scale)
        h = len(wrapped) * line_height_dp(size, self.font_scale) + (8.0 if bg_color else 0.0)
        return self._finish_node(
            ScreenNode(
                kind=kind,
                text=text,
                font_size=size,
                bold=bold,
                color=color,
                bg_color=bg_color,
                text_role=text_role,
                height_dp=h,
                lines=len(wrapped),
                wrapped_lines=wrapped,
                extra=extra or {},
            ),
            margin_bottom,
        )

    def add_ruby_block(
        self,
        kind: str,
        segments: Sequence[Mapping[str, Any]],
        *,
        size: float = 20.0,
        bold: bool = False,
        text_role: str = "study",
        prefix: str = "",
        speaker: bool = False,
        spans: Sequence[Mapping[str, Any]] = (),
        margin_bottom: float = 8.0,
    ) -> ScreenNode:
        from kanamemory.furigana_ui import _prompt_lines

        avail = self.content_width_dp - (58.0 * self.font_scale if speaker else 0.0)
        ann_size = max(11.0, size * 0.55)
        plain = "".join(str(s.get("surface", "")) for s in segments)
        display_plain = _format_spans_inline(plain, spans)
        has_ann_any = any(
            s.get("reading") or s.get("accent_number") is not None or s.get("accent_phrases")
            for s in segments
        )
        prefix_h = line_height_dp(14.0, self.font_scale) + 2.0 if prefix else 0.0
        if not has_ann_any and not spans:
            wrapped = wrap_dp_lines(plain, avail, size, self.font_scale)
            rendered_lines = ([prefix] if prefix else []) + wrapped
            total_h = prefix_h + len(wrapped) * line_height_dp(size, self.font_scale)
            ruby_lines: list[list[dict[str, Any]]] = []
        else:
            ruby_lines = _prompt_lines(list(segments), avail, size, self.font_scale)
            rendered_lines = [prefix] if prefix else []
            total_h = prefix_h
            for row in ruby_lines:
                has_ann = any(cell.get("annotation") for cell in row)
                if has_ann:
                    ann_parts = [f"{c['surface']}({c['annotation']})" if c.get("annotation") else c["surface"] for c in row]
                    rendered_lines.append("".join(ann_parts))
                    total_h += line_height_dp(ann_size, self.font_scale) + line_height_dp(size, self.font_scale) + 3.0
                else:
                    rendered_lines.append("".join(c["surface"] for c in row))
                    total_h += line_height_dp(size, self.font_scale) + 3.0
        if speaker:
            total_h = max(total_h, 52.0 * self.font_scale)
        return self._finish_node(
            ScreenNode(
                kind=kind,
                text=display_plain,
                font_size=size,
                bold=bold,
                color=PALETTE["INK"],
                text_role=text_role,
                height_dp=total_h,
                lines=len(rendered_lines),
                wrapped_lines=rendered_lines,
                extra={
                    "segments": [dict(s) for s in segments],
                    "ruby_lines": ruby_lines,
                    "speaker": speaker,
                    "prefix": prefix,
                    "spans": list(spans),
                    "plain_text": plain,
                },
            ),
            margin_bottom,
        )

    def add_button(
        self,
        kind: str,
        text: str,
        *,
        primary: bool = False,
        compact: bool = False,
        font_size: float = 14.0,
        enabled: bool = True,
        text_role: str = "ui",
        margin_bottom: float = 6.0,
        expandable_id: str | None = None,
        expanded: bool | None = None,
        extra: dict[str, Any] | None = None,
    ) -> ScreenNode:
        h, wrapped = button_height_dp(
            text, self.content_width_dp, font_size=font_size, font_scale=self.font_scale, compact=compact
        )
        return self._finish_node(
            ScreenNode(
                kind=kind,
                text=text,
                font_size=font_size,
                bold=primary,
                color=PALETTE["WHITE"] if primary else PALETTE["GREEN"],
                bg_color=PALETTE["GREEN"] if primary else PALETTE["NEUTRAL"],
                primary=primary,
                compact=compact,
                enabled=enabled,
                text_role=text_role,
                height_dp=h,
                lines=len(wrapped),
                wrapped_lines=wrapped,
                expandable_id=expandable_id,
                expanded=expanded,
                extra=extra or {},
            ),
            margin_bottom,
        )

    def add_button_row(
        self,
        kind: str,
        captions: Sequence[str],
        *,
        font_size: float = 12.0,
        compact: bool = True,
        primary_indices: frozenset[int] = frozenset(),
        margin_bottom: float = 6.0,
    ) -> ScreenNode:
        count = max(1, len(captions))
        gap = 6.0
        each_w = (self.content_width_dp - gap * (count - 1)) / count
        max_h = 0.0
        max_lines = 1
        item_meta: list[dict[str, Any]] = []
        for idx, cap in enumerate(captions):
            h, wrapped = button_height_dp(
                cap, each_w, font_size=font_size, font_scale=self.font_scale, compact=compact
            )
            max_h = max(max_h, h)
            max_lines = max(max_lines, len(wrapped))
            item_meta.append({"caption": cap, "lines": wrapped, "primary": idx in primary_indices})
        row_text = " | ".join(f"[{c}]" for c in captions)
        return self._finish_node(
            ScreenNode(
                kind=kind,
                text=row_text,
                font_size=font_size,
                color=PALETTE["GREEN"],
                bg_color=PALETTE["NEUTRAL"],
                compact=compact,
                height_dp=max_h,
                lines=max_lines,
                wrapped_lines=[row_text],
                extra={"buttons": item_meta, "cell_width_dp": round(each_w, 1)},
            ),
            margin_bottom,
        )

    def add_text_input(self, value: str, placeholder: str, *, readonly: bool = False) -> ScreenNode:
        shown = value if value else f"({placeholder})"
        wrapped = wrap_dp_lines(shown, self.content_width_dp - 16.0, 18.0, self.font_scale)
        h = max(48.0 * self.font_scale, len(wrapped) * line_height_dp(18.0, self.font_scale) + 16.0)
        return self._finish_node(
            ScreenNode(
                kind="text_input",
                text=value,
                font_size=18.0,
                color=PALETTE["INK"] if value else PALETTE["MUTED"],
                bg_color=PALETTE["WHITE"],
                text_role="study" if value else "ui",
                height_dp=h,
                lines=len(wrapped),
                wrapped_lines=wrapped,
                extra={"placeholder": placeholder, "readonly": readonly},
            ),
            8.0,
        )

    def add_keypad(self, *, group: str = "清音", expanded: bool = False) -> ScreenNode:
        tabs = ["清音", "浊音", "小字", "罗马音", "ABC"]
        if not expanded:
            hdr = f"[内置键盘：{group} ▸] {' | '.join(tabs)}"
            wrapped = wrap_dp_lines(hdr, self.content_width_dp - 24.0, 12.0, self.font_scale)
            h = max(40.0 * self.font_scale, len(wrapped) * line_height_dp(12.0, self.font_scale) + 16.0)
            return self._finish_node(
                ScreenNode(
                    kind="keypad",
                    text=f"[内置键盘：{group} ▸] ({' | '.join(tabs)})",
                    font_size=12.0,
                    color=PALETTE["MUTED"],
                    bg_color=PALETTE["NEUTRAL"],
                    height_dp=h,
                    lines=len(wrapped),
                    wrapped_lines=wrapped,
                    expandable_id="keypad",
                    expanded=False,
                    extra={"tabs": tabs, "group": group},
                ),
                8.0,
            )
        rows = (
            ["あ い う え お", "か き く け こ", "さ し す せ そ", "た ち つ て と", "な に ぬ ね の", "⌫ 清空"]
            if group != "罗马音"
            else ["[罗马音直输模式：例如 a・ka・sa → あかさ]"]
        )
        hdr = f"[内置键盘：{group} ▾] {' | '.join(tabs)}"
        hdr_wrapped = wrap_dp_lines(hdr, self.content_width_dp - 24.0, 13.0, self.font_scale)
        all_lines = [*hdr_wrapped, *rows]
        h = max(
            (42.0 + len(rows) * 42.0) * self.font_scale,
            len(all_lines) * line_height_dp(13.0, self.font_scale) + 20.0,
        )
        return self._finish_node(
            ScreenNode(
                kind="keypad",
                text="\n".join([hdr, *rows]),
                font_size=13.0,
                color=PALETTE["INK"],
                bg_color=PALETTE["NEUTRAL"],
                height_dp=h,
                lines=len(all_lines),
                wrapped_lines=all_lines,
                expandable_id="keypad",
                expanded=True,
                extra={"tabs": tabs, "group": group, "rows": rows},
            ),
            8.0,
        )

    def add_banner(self, symbol: str, caption: str, fg: str, bg: str, accessible: str) -> ScreenNode:
        h = max(48.0 * self.font_scale, line_height_dp(30.0, self.font_scale) + 8.0)
        label = f"{symbol} {caption}".strip() if caption else f"{symbol} {accessible}"
        return self._finish_node(
            ScreenNode(
                kind="answer_banner",
                text=label,
                font_size=18.0,
                bold=True,
                color=fg,
                bg_color=bg,
                height_dp=h,
                lines=1,
                wrapped_lines=[label],
                extra={"symbol": symbol, "caption": caption, "accessible": accessible},
            ),
            6.0,
        )


# ------------------------------------------------------------------ Screen simulators


def _compute_metrics_and_flags(
    builder: _LayoutBuilder,
    *,
    screen_kind: str,
    question: Mapping[str, Any],
    presentation: Mapping[str, Any] | None = None,
    grading: Mapping[str, Any] | None = None,
    expandable_meta: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[ClarityFlag]]:
    content_h = round(builder.y_dp, 1)
    vis_h = round(builder.visible_height_dp, 1)
    scroll_screens = round(content_h / vis_h, 2) if vis_h > 0 else 0.0
    above_count = sum(1 for n in builder.nodes if n.above_fold)
    prompt_lines = sum(n.lines for n in builder.nodes if n.kind in {"prompt_ruby", "prompt_text"})
    choice_nodes = [n for n in builder.nodes if n.kind in {"choice_button", "block_button"}]
    max_choice_lines = max((n.lines for n in choice_nodes), default=0)
    primary_nodes = [
        n for n in builder.nodes if n.primary or n.kind in {"choice_button", "rating_row"}
    ]
    primary_above = all(n.above_fold for n in primary_nodes[:1]) if primary_nodes else True
    all_primary_above = all(n.above_fold for n in primary_nodes) if primary_nodes else True

    flags: list[ClarityFlag] = []
    if not primary_above:
        flags.append(
            ClarityFlag(
                "primary_below_fold",
                "warn",
                f"核心操作按钮落在首屏底线 ({vis_h:.0f}dp) 之外，需滚动才能操作。",
            )
        )
    if scroll_screens > 1.8:
        flags.append(
            ClarityFlag(
                "long_scroll",
                "warn",
                f"页面总高 {content_h:.0f}dp（约 {scroll_screens:.2f} 屏），内容较长。",
            )
        )
    if prompt_lines >= 4:
        flags.append(
            ClarityFlag(
                "long_prompt",
                "warn",
                f"题干在当前屏幕宽度下折行达 {prompt_lines} 行，建议核查简洁度。",
            )
        )
    heavy_buttons = [n for n in choice_nodes if n.lines >= 3]
    if heavy_buttons:
        flags.append(
            ClarityFlag(
                "heavy_button_wrap",
                "warn",
                f"有 {len(heavy_buttons)} 个选项/词块按钮折行 ≥3 行（最长 {max_choice_lines} 行）。",
            )
        )
    if screen_kind == "question" and presentation is not None:
        instr = str(presentation.get("instruction") or "")
        if instr and len(instr) > 20 and not instr.startswith("改错 · "):
            flags.append(
                ClarityFlag(
                    "long_instruction",
                    "warn",
                    f"任务提示较长或未命中精简短提示（{len(instr)} 字）：{instr[:30]}",
                )
            )
        if question.get("kind") == "grammar_reorder" and not presentation.get("folded_hint"):
            from kanamemory.word_blocks import reorder_cue_index

            if reorder_cue_index(question) is not None:
                flags.append(
                    ClarityFlag(
                        "missing_reorder_hint",
                        "warn",
                        "首块预印排序题缺少可显示的中文句意提示（hint）。",
                    )
                )
        if presentation.get("fold_hint"):
            flags.append(
                ClarityFlag(
                    "folded_hint_present",
                    "info",
                    "中文提示默认折叠在「中文提示」按钮后，可用 --expand hint 对比展开效果。",
                )
            )
    if screen_kind == "result":
        opt_nodes = [n for n in builder.nodes if n.kind == "option_notes"]
        if opt_nodes and opt_nodes[0].height_dp > vis_h * 0.6:
            flags.append(
                ClarityFlag(
                    "dense_option_notes",
                    "warn",
                    f"逐项选项说明单块占高 {opt_nodes[0].height_dp:.0f}dp（超首屏 60%）。",
                )
            )
        if grading and question.get("kind") == "targeted_correction":
            if grading.get("outcome") == "unresolved":
                flags.append(
                    ClarityFlag(
                        "correction_ungraded",
                        "info",
                        "改错题本次作答未命中 accepted_answers 且 strict=False，界面显示「未评分」。",
                    )
                )
            elif (
                grading.get("correct") is False
                and not grading.get("revealed")
                and str(grading.get("answered_text", "")).strip()
                and len(str(grading.get("answered_text", ""))) < len(str(question.get("answer", ""))) * 0.7
            ):
                flags.append(
                    ClarityFlag(
                        "partial_correction_wrong",
                        "info",
                        "改错题仅输入局部片段且 strict=True，按现行规则判错。",
                    )
                )

    metrics = {
        "content_height_dp": content_h,
        "visible_height_dp": vis_h,
        "scroll_screens": scroll_screens,
        "scroll_required": content_h > vis_h,
        "above_fold_nodes": above_count,
        "total_nodes": len(builder.nodes),
        "primary_action_above_fold": primary_above,
        "all_primary_above_fold": all_primary_above,
        "prompt_lines": prompt_lines,
        "max_choice_lines": max_choice_lines,
        "total_lines": sum(n.lines for n in builder.nodes),
        "expandable_controls": expandable_meta,
    }
    return metrics, flags


def _presentation_with_overrides(
    question: Mapping[str, Any],
    extras: Mapping[str, Any],
    *,
    force_fold_hint: bool = False,
) -> dict[str, Any]:
    from kanamemory.question_presentation import question_presentation

    pres = dict(question_presentation(question))
    ov = extras.get("overlay")
    if (isinstance(ov, Mapping) and ov.get("fold") is True) or force_fold_hint:
        if pres.get("folded_hint"):
            pres["fold_hint"] = True
    return pres


def simulate_course_question(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    *,
    width_dp: int = 360,
    height_dp: int = 780,
    font_scale: float = 1.0,
    known_ids: frozenset[str] = frozenset(),
    known_mode: str = "before",
    expanded: frozenset[str] = frozenset(),
    probe: bool = False,
    force_fold_hint: bool = False,
    furigana: str = "unknown",
    pitch: bool = False,
    system_japanese: bool = False,
    draft_text: str = "",
    picked_blocks: Sequence[int] = (),
) -> ScreenFrame:
    """Simulate the App's course question page (learning_ui.show_learning_question)."""
    from kanamemory.answer_input import available, japanese_text, romaji_reading_input
    from kanamemory.learning_questions import KIND_LABELS
    from kanamemory.probe_rules import bare_view
    from kanamemory.question_presentation import prominent_instruction
    from kanamemory.question_readings import instruction_label, option_labels
    from kanamemory.question_support import learning_text_role, prompt_audio_text
    from kanamemory.word_blocks import reorder_cue_index, reorder_filled_prompt

    shown = bare_view(question) if probe else question
    pres = _presentation_with_overrides(shown, extras, force_fold_hint=force_fold_hint)
    cue_text = pres["instruction"]
    if cue_text and known_ids is not None:
        cue_text = instruction_label(shown, cue_text, known_ids) or cue_text
    hint_text = pres["folded_hint"]
    fold_hint = bool(pres["fold_hint"])
    mode = shown.get("input_mode", "choice")
    choices = list(shown.get("choices") or [])
    labels = option_labels(shown, known_ids) if mode in {"choice", "reorder"} and not probe else {}
    cue_idx = reorder_cue_index(shown) if mode == "reorder" else None
    used = [i for i in picked_blocks if 0 <= i < len(choices)]
    parts = [choices[i] for i in used]

    builder = _LayoutBuilder(width_dp, height_dp, font_scale, show_nav=False)
    expandable_meta: list[dict[str, Any]] = []

    # 1. Prompt / listening button
    if shown.get("audio_text"):
        builder.add_button("audio_button", "🔊 播放题目（自动播放一次）", compact=False)
    elif cue_idx is not None:
        filled = reorder_filled_prompt(shown, parts, labels=labels, used=used)
        builder.add_label("prompt_text", filled, size=20.0, text_role="study")
    else:
        segs, has_ruby = _prompt_segments_for_display(shown, known_ids=known_ids, furigana=furigana, pitch=pitch)
        prompt_role = learning_text_role(shown)
        if has_ruby:
            builder.add_ruby_block("prompt_ruby", segs, size=20.0, text_role=prompt_role, spans=pres.get("target_spans") or ())
        else:
            raw_prompt = str(shown.get("prompt", ""))
            t_spans = list(pres.get("target_spans") or ())
            prompt_disp = _format_spans_inline(raw_prompt, t_spans)
            builder.add_label(
                "prompt_text",
                prompt_disp,
                size=20.0,
                text_role=prompt_role,
                extra={"plain_text": raw_prompt, "spans": t_spans} if t_spans else None,
            )

    # 2. Task cue & Chinese hint (matching question_instruction_ui.instruction_layout)
    if cue_text:
        if prominent_instruction(cue_text):
            builder.add_label("instruction", cue_text, size=15.0, bold=True, color=PALETTE["INK"], text_role=pres["instruction_role"])
        else:
            builder.add_label("instruction", cue_text, size=13.0, color=PALETTE["MUTED"], text_role=pres["instruction_role"])
    if hint_text and not fold_hint:
        builder.add_label("hint_text", hint_text, size=13.0, color=PALETTE["MUTED"])
    elif hint_text and fold_hint:
        is_open = "hint" in expanded
        hint_h = len(wrap_dp_lines(hint_text, builder.content_width_dp, 13.0, font_scale)) * line_height_dp(13.0, font_scale) + 8.0
        expandable_meta.append({"id": "hint", "label": "中文提示", "expanded": is_open, "extra_height_dp": round(hint_h, 1)})
        builder.add_button(
            "hint_toggle",
            "收起提示 ▾" if is_open else "中文提示 ▸",
            compact=True,
            font_size=12.0,
            expandable_id="hint",
            expanded=is_open,
        )
        if is_open:
            builder.add_label("hint_text", hint_text, size=13.0, color=PALETTE["MUTED"])

    if prompt_audio_text(shown):
        builder.add_button("audio_button", "🔊 朗读题干", compact=True, font_size=12.0)

    # 3. Glosses & collapsible early_rules
    if shown.get("gloss"):
        builder.add_label("gloss_line", str(shown["gloss"]), size=12.0, color=PALETTE["MUTED"])
    ctx_hint, gloss_text, rule_hints = _merge_gloss_and_rules(
        shown, extras, known_ids=known_ids, probe=probe, furigana=furigana
    )
    if ctx_hint:
        builder.add_label("gloss_line", ctx_hint, size=13.0, color=PALETTE["MUTED"])
    if gloss_text:
        builder.add_label("gloss_line", gloss_text, size=13.0, color=PALETTE["MUTED"])
    if len(rule_hints) >= 3:
        is_open = "rules" in expanded
        r_extra_h = sum(
            line_height_dp(12.0, font_scale) + 4.0
            + sum(
                len(wrap_dp_lines(str(line), builder.content_width_dp, 13.0, font_scale)) * line_height_dp(13.0, font_scale) + 6.0
                for line in (rule.get("lines") or ())
            )
            for rule in rule_hints
        )
        title = f"还没学的规则（{len(rule_hints)} 项）"
        expandable_meta.append({"id": "rules", "label": title, "expanded": is_open, "extra_height_dp": round(r_extra_h, 1)})
        builder.add_button(
            "rule_toggle",
            title + (" ▾" if is_open else " ▸"),
            compact=True,
            font_size=12.0,
            expandable_id="rules",
            expanded=is_open,
        )
        if is_open:
            for rule in rule_hints:
                builder.add_label("rule_body", "• " + str(rule.get("title", "")), size=12.0, bold=True, color=PALETTE["MUTED"], margin_bottom=2.0)
                for line in (rule.get("lines") or ()):
                    builder.add_label("rule_body", str(line), size=13.0, color=PALETTE["MUTED"], margin_bottom=4.0)
    else:
        for r_idx, rule in enumerate(rule_hints):
            is_open = "rules" in expanded
            r_lines = list(rule.get("lines") or ())
            r_extra_h = sum(
                len(wrap_dp_lines(line, builder.content_width_dp, 13.0, font_scale)) * line_height_dp(13.0, font_scale) + 6.0
                for line in r_lines
            )
            title = "还没学的规则：" + str(rule.get("title", ""))
            expandable_meta.append({"id": f"rules:{r_idx}", "label": title, "expanded": is_open, "extra_height_dp": round(r_extra_h, 1)})
            builder.add_button(
                "rule_toggle",
                title + (" ▾" if is_open else " ▸"),
                compact=True,
                font_size=12.0,
                expandable_id="rules",
                expanded=is_open,
            )
            if is_open:
                for line in r_lines:
                    builder.add_label("rule_body", str(line), size=13.0, color=PALETTE["MUTED"], margin_bottom=4.0)

    # 4. Answer controls
    if mode == "choice":
        for choice in choices:
            builder.add_button("choice_button", labels.get(choice, choice), text_role=learning_text_role(shown, "choice"))
    elif mode == "reorder":
        if cue_idx is None:
            comp = "".join(labels.get(p, p) for p in parts) or "点击词块组成句子"
            builder.add_label("prompt_text", comp, size=20.0, text_role="study" if parts else "ui")
        for idx, choice in enumerate(choices):
            if idx == cue_idx:
                continue
            builder.add_button(
                "block_button",
                labels.get(choice, choice),
                enabled=idx not in used,
                text_role="study",
            )
        builder.add_button("button", "撤回末项", enabled=bool(used))
        builder.add_button("button", "提交", primary=True)
    elif mode == "multi_cloze":
        builder.add_label("instruction", "多空词库选择控件", size=13.0, color=PALETTE["MUTED"])
        for opt in (shown.get("word_bank") or choices):
            builder.add_button("choice_button", str(opt), text_role="study")
        builder.add_button("button", "提交", primary=True)
    else:
        native = japanese_text(shown) and not system_japanese
        romaji = romaji_reading_input(shown)
        group = "罗马音" if (native and romaji and not draft_text) else ("清音" if native else None)
        placeholder = _safe_input_placeholder(shown, native=native, romaji=romaji, group=group)
        builder.add_text_input(draft_text, placeholder, readonly=native)
        if native:
            kp_open = "keypad" in expanded
            kp_extra = (44.0 if group == "罗马音" else 252.0) * font_scale
            expandable_meta.append({"id": "keypad", "label": "内置键盘", "expanded": kp_open, "extra_height_dp": round(kp_extra, 1)})
            builder.add_keypad(group=group or "清音", expanded=kp_open)
        if available(shown, system_japanese=system_japanese):
            builder.add_button("button", "提交", primary=True)
        else:
            builder.add_label("status_line", "这道旧题需要额外的日文输入。可换题，草稿保留且不计错。", size=13.0, color=PALETTE["MUTED"])
            builder.add_button("button", "换一道题", primary=True)

    # 5. Bottom action row
    actions = ["还不会"] if probe else ["再看讲解", "问 AI", "显示答案"]
    builder.add_button_row("action_row", actions, font_size=12.0, compact=True)

    metrics, flags = _compute_metrics_and_flags(
        builder, screen_kind="question", question=shown, presentation=pres, expandable_meta=expandable_meta
    )
    header = KIND_LABELS.get(shown.get("kind", ""), "练习") + (" · 试探" if probe else "")
    return ScreenFrame(
        surface="course",
        screen_kind="question",
        scenario="作答页" + (" (展开)" if expanded else " (默认)"),
        header_title=header,
        viewport_dp=(width_dp, height_dp),
        visible_height_dp=builder.visible_height_dp,
        font_scale=font_scale,
        known_mode=known_mode,
        expanded=sorted(expanded),
        question_id=str(shown.get("id", "")),
        target_id=str(shown.get("target_id", "")),
        kind=str(shown.get("kind", "")),
        input_mode=str(mode),
        nodes=builder.nodes,
        metrics=metrics,
        flags=flags,
    )


def simulate_course_result(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    answer_spec: str,
    *,
    width_dp: int = 360,
    height_dp: int = 780,
    font_scale: float = 1.0,
    known_mode: str = "before",
    expanded: frozenset[str] = frozenset(),
    probe: bool = False,
    system_japanese: bool = False,
) -> ScreenFrame:
    """Simulate the App's course result page (course_line.ui.answer_pages.feedback_page)."""
    from kanamemory.answer_feedback import SIGNALS, feedback_state
    from kanamemory.answer_furigana import answer_cells
    from kanamemory.answer_policy.source import shown_near_miss
    from kanamemory.answer_result_ui import answer_text, asked_text, shown_answer, shown_explanation
    from kanamemory.course_line.answer_display import (
        PROBE_REDUCED_NOTE,
        RATINGS,
        SAVE_AND_CONTINUE,
        STRUCTURE_OTHER,
        STRUCTURE_WORD,
    )
    from kanamemory.question_support import course_answer_audio_text, learning_text_role
    from kanamemory.result_explanations import course_explanation, shown_course_explanation, shown_option_notes_parts
    from kanamemory.word_blocks import SENTENCE_END_ERROR, structure_diagnostic

    label, result = _grade_hypothetical(question, answer_spec, extras, system_japanese=system_japanese)
    builder = _LayoutBuilder(width_dp, height_dp, font_scale, show_nav=False)

    # Refused submission stays on question screen with status message!
    if result.get("outcome") == "refused":
        builder.add_label("status_line", f"提交被拦：{result['refusal']}", size=14.0, bold=True, color="#B3261E", bg_color="#FCE6E4")
        metrics, flags = _compute_metrics_and_flags(
            builder, screen_kind="result", question=question, grading=result, expandable_meta=[]
        )
        return ScreenFrame(
            surface="course",
            screen_kind="result",
            scenario=label,
            header_title="作答拦截提示",
            viewport_dp=(width_dp, height_dp),
            visible_height_dp=builder.visible_height_dp,
            font_scale=font_scale,
            known_mode=known_mode,
            expanded=sorted(expanded),
            question_id=str(question.get("id", "")),
            target_id=str(question.get("target_id", "")),
            kind=str(question.get("kind", "")),
            input_mode=str(question.get("input_mode", "choice")),
            nodes=builder.nodes,
            metrics=metrics,
            flags=flags,
            grading=result,
        )

    entered = str(result.get("answered_text") or "")
    correct = result.get("correct")
    assisted = bool(result.get("assisted"))
    rated = bool(correct is True and not assisted and result.get("outcome") == "correct")

    # Probe-reduced word result page (0.36.34 rule).
    if probe and rated and question.get("family") == "word":
        sym, fg, bg, acc, cap = SIGNALS["correct"]
        builder.add_banner(sym, cap, fg, bg, acc)
        builder.add_label("answer_text", answer_text(question), size=22.0, bold=True, text_role=learning_text_role(question, "answer"))
        builder.add_label("status_line", PROBE_REDUCED_NOTE, size=13.0, color=PALETTE["MUTED"])
        builder.add_button_row("rating_row", [r[0] for r in RATINGS[:2]], font_size=14.0, compact=False)
        builder.add_button_row("rating_row", [r[0] for r in RATINGS[2:]], font_size=14.0, compact=False)
        metrics, flags = _compute_metrics_and_flags(
            builder, screen_kind="result", question=question, grading=result, expandable_meta=[]
        )
        return ScreenFrame(
            surface="course",
            screen_kind="result",
            scenario=f"{label} (词课试探精简页)",
            header_title="作答结果",
            viewport_dp=(width_dp, height_dp),
            visible_height_dp=builder.visible_height_dp,
            font_scale=font_scale,
            known_mode=known_mode,
            expanded=sorted(expanded),
            question_id=str(question.get("id", "")),
            target_id=str(question.get("target_id", "")),
            kind=str(question.get("kind", "")),
            input_mode=str(question.get("input_mode", "choice")),
            nodes=builder.nodes,
            metrics=metrics,
            flags=flags,
            grading=result,
        )

    state = feedback_state(result)
    struct_err = (
        structure_diagnostic(question, entered)
        if result.get("outcome") == "unresolved" and not assisted and not result.get("revealed")
        else None
    )
    if struct_err == SENTENCE_END_ERROR and state == "ungraded":
        state = "incorrect"
    sym, fg, bg, acc, cap = SIGNALS[state]
    if struct_err == SENTENCE_END_ERROR:
        cap = "语序有误"
    elif not assisted and not result.get("revealed"):
        if state in {"incorrect", "ungraded"}:
            cap = {"spelling": "写法有误 · 读音相同", "reading": "读音不符", "mixed": "写法与读音有误"}.get(
                result.get("error_category"), cap
            )
        elif state == "correct":
            if result.get("accepted_alternative") or result.get("accepted_spelling"):
                cap = "允许的写法"
            elif result.get("accepted_homophone"):
                cap = "同音答案可接受"
    builder.add_banner(sym, cap, fg, bg, acc)

    # Answer furigana block + speaker
    audio_txt = course_answer_audio_text(question, lookup_item=_catalog_item)
    try:
        cells = answer_cells(question)
    except Exception:
        cells = ((answer_text(question), ""),)
    segs = [{"surface": c[0], **({"reading": c[1]} if len(c) > 1 and c[1] else {})} for c in cells]
    answer_role = learning_text_role(question, "answer")
    builder.add_ruby_block("answer_ruby", segs, size=20.0, bold=False, text_role=answer_role, speaker=bool(audio_txt))

    # Asked Japanese sentence when answer hides stimulus
    explanation = course_explanation(question)
    asked = asked_text(question, explanation)
    if asked:
        asked_role = (
            "study"
            if question.get("kind") in {"listening_comprehension", "vocab_audio_meaning"}
            else learning_text_role(question, "prompt")
        )
        builder.add_label("asked_line", asked, size=15.0, color=PALETTE["MUTED"], text_role=asked_role)

    # Entered answer & near-miss
    nm = (
        shown_near_miss(question, entered)
        if correct is False and entered and not assisted and not result.get("revealed")
        else None
    )
    if entered and not correct and entered != question.get("answer") and nm is None:
        builder.add_label("entered_row", f"我的回答：{shown_answer(question, entered)}", size=12.0, color=PALETTE["MUTED"], text_role=answer_role)

    # Known-wrong overlay feedback
    if correct is False and entered:
        kw_note = _effective_known_wrong_note(question, entered, extras)
        if kw_note:
            builder.add_label("known_wrong", shown_explanation(question, kw_note), size=14.0, color=PALETTE["INK"])

    if nm is not None:
        nm_text = f"我的回答：{nm.answer} → {nm.target}" + ("\n" + "\n".join(nm.lines) if nm.lines else "")
        builder.add_label("near_miss", nm_text, size=13.0, color=PALETTE["HIGHLIGHT_FG"], bg_color=PALETTE["HIGHLIGHT_BG"])

    shown_exp = shown_course_explanation(question, explanation)
    if shown_exp:
        builder.add_label("explanation", shown_exp, size=14.0, color=PALETTE["INK"])

    expandable_meta: list[dict[str, Any]] = []
    opt_notes, extra_opt_notes = shown_option_notes_parts(question, entered)
    if opt_notes:
        builder.add_label("option_notes", opt_notes, size=14.0, color=PALETTE["MUTED"])
    if extra_opt_notes:
        extra_count = len([ln for ln in extra_opt_notes.splitlines() if ln.strip()])
        is_open = "option_notes" in expanded
        extra_h = len(wrap_dp_lines(extra_opt_notes, builder.content_width_dp, 14.0, font_scale)) * line_height_dp(14.0, font_scale) + 8.0
        title = f"其他选项说明（{extra_count} 项）"
        expandable_meta.append({"id": "option_notes", "label": title, "expanded": is_open, "extra_height_dp": round(extra_h, 1)})
        builder.add_button(
            "option_notes_toggle",
            title + (" ▾" if is_open else " ▸"),
            compact=True,
            font_size=12.0,
            expandable_id="option_notes",
            expanded=is_open,
        )
        if is_open:
            builder.add_label("option_notes_extra", extra_opt_notes, size=14.0, color=PALETTE["MUTED"])

    builder.add_button_row("action_row", ["问 AI", "详细"], font_size=12.0, compact=True)

    if result.get("outcome") in {"unresolved", "device_failure", "invalid"}:
        unres = (
            (STRUCTURE_WORD if question.get("family") == "word" else STRUCTURE_OTHER)
            if struct_err
            else "本次不调整复习进度（答案不在已核验列表中）。"
        )
        builder.add_label("status_line", unres, size=13.0, color=PALETTE["MUTED"])

    if rated:
        builder.add_button_row("rating_row", [r[0] for r in RATINGS[:2]], font_size=14.0, compact=False)
        builder.add_button_row("rating_row", [r[0] for r in RATINGS[2:]], font_size=14.0, compact=False)
    else:
        builder.add_button("button", SAVE_AND_CONTINUE, primary=True)

    metrics, flags = _compute_metrics_and_flags(
        builder, screen_kind="result", question=question, grading=result, expandable_meta=expandable_meta
    )
    return ScreenFrame(
        surface="course",
        screen_kind="result",
        scenario=label,
        header_title="作答结果",
        viewport_dp=(width_dp, height_dp),
        visible_height_dp=builder.visible_height_dp,
        font_scale=font_scale,
        known_mode=known_mode,
        expanded=sorted(expanded),
        question_id=str(question.get("id", "")),
        target_id=str(question.get("target_id", "")),
        kind=str(question.get("kind", "")),
        input_mode=str(question.get("input_mode", "choice")),
        nodes=builder.nodes,
        metrics=metrics,
        flags=flags,
        grading=result,
    )


def simulate_course_detail(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    *,
    width_dp: int = 360,
    height_dp: int = 780,
    font_scale: float = 1.0,
    known_mode: str = "before",
    expanded: frozenset[str] = frozenset(),
) -> ScreenFrame:
    """Simulate the App's 详细 page (learning_feedback_detail) for a question."""
    from kanamemory import learning_content, question_support

    item = _catalog_item(str(question.get("target_id", "")))
    builder = _LayoutBuilder(width_dp, height_dp, font_scale, show_nav=False)
    expandable_meta: list[dict[str, Any]] = []
    title = item.get("title", question.get("target_id", "")) if item else str(question.get("target_id", ""))
    builder.add_label("section_heading", title, size=22.0, bold=True, color=PALETTE["INK"], text_role="study")

    if item is not None:
        if item.get("reading"):
            builder.add_label("explanation", f"读音：{item['reading']}", size=15.0, text_role="study")
        if item.get("meaning"):
            builder.add_label("explanation", f"释义：{item['meaning']}", size=15.0)
        instr = item.get("instruction") or {}
        if instr.get("summary"):
            builder.add_label("explanation", str(instr["summary"]), size=14.0)
        if instr.get("example"):
            builder.add_label("prompt_text", str(instr["example"]), size=18.0, text_role="study")
        if instr.get("translation"):
            builder.add_label("explanation", str(instr["translation"]), size=14.0, color=PALETTE["MUTED"])
        order_t = question.get("order_translation") or instr.get("order_translation")
        if isinstance(order_t, Mapping) and order_t:
            is_open = "order_translation" in expanded
            ot_text = str(order_t.get("literal") or order_t.get("text") or json.dumps(order_t, ensure_ascii=False))
            ot_h = len(wrap_dp_lines(ot_text, builder.content_width_dp, 13.0, font_scale)) * line_height_dp(13.0, font_scale) + 8.0
            expandable_meta.append({"id": "order_translation", "label": "语序参考译文", "expanded": is_open, "extra_height_dp": round(ot_h, 1)})
            builder.add_button(
                "hint_toggle",
                "收起语序参考译文 ▾" if is_open else "展开语序参考译文 ▸",
                compact=True,
                font_size=12.0,
                expandable_id="order_translation",
                expanded=is_open,
            )
            if is_open:
                builder.add_label("explanation", ot_text, size=13.0, color=PALETTE["MUTED"])
        prereqs = [pid for pid in (item.get("depends_on") or ()) if pid != item["id"]][:6]
        if prereqs:
            builder.add_label("section_heading", "本课前置知识", size=14.0, bold=True, color=PALETTE["MUTED"], margin_bottom=4.0)
            for pid in prereqs:
                rel = learning_content.get_learning_item(pid)
                cap = rel.get("title", pid) if rel else pid
                builder.add_button("button", cap, compact=True)
    else:
        builder.add_label("status_line", "（未匹配到目录课程，仅展示题内信息）", size=13.0, color=PALETTE["MUTED"])

    target_self = item["id"] if item else question.get("target_id")
    try:
        reqs = _requirements_reader(question, extras)() or ()
        req_ids = [cid for cid in sorted(reqs) if cid != target_self][:6]
    except Exception:
        req_ids = []
    if req_ids:
        builder.add_label("section_heading", "本题涉及的其他知识点", size=14.0, bold=True, color=PALETTE["MUTED"], margin_bottom=4.0)
        for rid in req_ids:
            rel = learning_content.get_learning_item(rid)
            cap = rel.get("title", rid) if rel else rid
            builder.add_button("button", cap, compact=True)

    builder.add_button("button", "返回结果", primary=True)
    metrics, flags = _compute_metrics_and_flags(
        builder, screen_kind="detail", question=question, expandable_meta=expandable_meta
    )
    return ScreenFrame(
        surface="course",
        screen_kind="detail",
        scenario="详细页" + (" (展开)" if expanded else ""),
        header_title="详细",
        viewport_dp=(width_dp, height_dp),
        visible_height_dp=builder.visible_height_dp,
        font_scale=font_scale,
        known_mode=known_mode,
        expanded=sorted(expanded),
        question_id=str(question.get("id", "")),
        target_id=str(question.get("target_id", "")),
        kind=str(question.get("kind", "")),
        input_mode=str(question.get("input_mode", "choice")),
        nodes=builder.nodes,
        metrics=metrics,
        flags=flags,
    )


def _deck_mode_for_question(question: Mapping[str, Any]) -> str:
    mode = question.get("input_mode", "choice")
    if mode == "choice":
        return "choice"
    if mode == "reorder" and question.get("choices"):
        return "reorder"
    return "self_check"


def simulate_deck_question(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    *,
    width_dp: int = 360,
    height_dp: int = 780,
    font_scale: float = 1.0,
    known_ids: frozenset[str] = frozenset(),
    known_mode: str = "before",
    expanded: frozenset[str] = frozenset(),
    force_fold_hint: bool = False,
    furigana: str = "unknown",
    pitch: bool = False,
    picked_blocks: Sequence[int] = (),
) -> ScreenFrame:
    """Simulate the App's practice_deck question page (arrangement/ui/practice_deck_page.py)."""
    from kanamemory.answer_furigana import answer_cells
    from kanamemory.answer_result_ui import answer_text
    from kanamemory.question_presentation import prominent_instruction
    from kanamemory.question_readings import instruction_label, option_labels
    from kanamemory.word_blocks import reorder_cue_index, reorder_filled_prompt

    pres = _presentation_with_overrides(question, extras, force_fold_hint=force_fold_hint)
    cue_text = pres["instruction"]
    if cue_text and known_ids is not None:
        cue_text = instruction_label(question, cue_text, known_ids) or cue_text
    hint_text = pres["folded_hint"]
    fold_hint = bool(pres["fold_hint"])
    deck_mode = _deck_mode_for_question(question)
    choices = list(question.get("choices") or [])
    labels = option_labels(question, known_ids) if deck_mode in {"choice", "reorder"} else {}
    cue_idx = reorder_cue_index(question) if deck_mode == "reorder" else None
    used = [i for i in picked_blocks if 0 <= i < len(choices)]
    parts = [choices[i] for i in used]

    builder = _LayoutBuilder(width_dp, height_dp, font_scale, show_nav=False)
    expandable_meta: list[dict[str, Any]] = []

    builder.add_label("badge", "第 1 / 4 题 · 巩固", size=12.0, color=PALETTE["MUTED"])
    if cue_text:
        if prominent_instruction(cue_text):
            builder.add_label("instruction", cue_text, size=15.0, bold=True, color=PALETTE["INK"], text_role=pres["instruction_role"])
        else:
            builder.add_label("instruction", cue_text, size=13.0, color=PALETTE["MUTED"], text_role=pres["instruction_role"])
    if hint_text and not fold_hint:
        builder.add_label("hint_text", hint_text, size=13.0, color=PALETTE["MUTED"])
    elif hint_text and fold_hint:
        is_open = "hint" in expanded
        hint_h = len(wrap_dp_lines(hint_text, builder.content_width_dp, 13.0, font_scale)) * line_height_dp(13.0, font_scale) + 8.0
        expandable_meta.append({"id": "hint", "label": "中文提示", "expanded": is_open, "extra_height_dp": round(hint_h, 1)})
        builder.add_button(
            "hint_toggle",
            "收起提示 ▾" if is_open else "中文提示 ▸",
            compact=True,
            font_size=12.0,
            expandable_id="hint",
            expanded=is_open,
        )
        if is_open:
            builder.add_label("hint_text", hint_text, size=13.0, color=PALETTE["MUTED"])

    # Prompt
    if cue_idx is not None:
        filled = reorder_filled_prompt(question, parts, labels=labels, used=used)
        builder.add_label("prompt_text", filled, size=20.0, text_role="study")
    elif not question.get("audio_text"):
        from kanamemory.question_support import learning_text_role

        segs, has_ruby = _prompt_segments_for_display(question, known_ids=known_ids, furigana=furigana, pitch=pitch)
        prompt_role = learning_text_role(question)
        if has_ruby:
            builder.add_ruby_block("prompt_ruby", segs, size=22.0, text_role=prompt_role, spans=pres.get("target_spans") or ())
        else:
            raw_prompt = str(question.get("prompt", ""))
            t_spans = list(pres.get("target_spans") or ())
            builder.add_label(
                "prompt_text",
                _format_spans_inline(raw_prompt, t_spans),
                size=22.0,
                text_role=prompt_role,
                extra={"plain_text": raw_prompt, "spans": t_spans} if t_spans else None,
            )

    if question.get("audio_text"):
        builder.add_button("audio_button", "🔊 播放题目（自动播放一次）")

    if deck_mode == "choice":
        for opt in choices:
            builder.add_button("choice_button", labels.get(opt, opt), text_role="study")
        builder.add_button("button", "不会，看答案")
    elif deck_mode == "reorder":
        if cue_idx is None:
            comp = "".join(labels.get(p, p) for p in parts) or "点击词块组成句子"
            builder.add_label("prompt_text", comp, size=20.0, text_role="study" if parts else "ui")
        for idx, opt in enumerate(choices):
            if idx == cue_idx:
                continue
            builder.add_button("block_button", labels.get(opt, opt), enabled=idx not in used, text_role="study")
        builder.add_button("button", "撤回末项", enabled=bool(used))
        builder.add_button("button", "提交", primary=True)
        builder.add_button("button", "不会，看答案")
    else:
        sc_open = "self_check" in expanded
        expandable_meta.append({"id": "self_check", "label": "显示答案（自查）", "expanded": sc_open, "extra_height_dp": round(156.0 * font_scale, 1)})
        if not sc_open:
            builder.add_button("button", "显示答案", primary=True, expandable_id="self_check", expanded=False)
        else:
            from kanamemory.question_support import learning_text_role

            try:
                cells = answer_cells(question)
            except Exception:
                cells = ((answer_text(question), ""),)
            segs = [{"surface": c[0], **({"reading": c[1]} if len(c) > 1 and c[1] else {})} for c in cells]
            builder.add_ruby_block("answer_ruby", segs, size=20.0, text_role=learning_text_role(question, "answer"), prefix="答案：")
            builder.add_button("button", "答对了", primary=True)
            builder.add_button("button", "还不会")

    builder.add_button("button", "先到这里")
    metrics, flags = _compute_metrics_and_flags(
        builder, screen_kind="question", question=question, presentation=pres, expandable_meta=expandable_meta
    )
    return ScreenFrame(
        surface="deck",
        screen_kind="question",
        scenario="巩固作答页" + (" (展开)" if expanded else " (默认)"),
        header_title="练习 · 巩固",
        viewport_dp=(width_dp, height_dp),
        visible_height_dp=builder.visible_height_dp,
        font_scale=font_scale,
        known_mode=known_mode,
        expanded=sorted(expanded),
        question_id=str(question.get("id", "")),
        target_id=str(question.get("target_id", "")),
        kind=str(question.get("kind", "")),
        input_mode=deck_mode,
        nodes=builder.nodes,
        metrics=metrics,
        flags=flags,
    )


def simulate_deck_result(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    answer_spec: str,
    *,
    width_dp: int = 360,
    height_dp: int = 780,
    font_scale: float = 1.0,
    known_mode: str = "before",
    expanded: frozenset[str] = frozenset(),
) -> ScreenFrame:
    """Simulate the App's practice_deck result page (deck_result_page, incl. B5 audio & B8 option_notes)."""
    from kanamemory.answer_furigana import answer_cells
    from kanamemory.answer_result_ui import answer_text
    from kanamemory.question_support import course_answer_audio_text, learning_text_role
    from kanamemory.result_explanations import course_explanation, shown_course_explanation, shown_option_notes

    label, result = _grade_hypothetical(question, answer_spec, extras)
    builder = _LayoutBuilder(width_dp, height_dp, font_scale, show_nav=False)
    correct = result.get("correct") is True and not result.get("revealed")
    verdict = "回答正确" if correct else ("已查看答案" if result.get("revealed") else "回答错误")
    builder.add_label("answer_banner", verdict, size=18.0, bold=True, color=PALETTE["GREEN"] if correct else PALETTE["INK"])
    if not correct:
        builder.add_label("status_line", "稍后再练一次", size=14.0, color=PALETTE["INK"])

    audio_txt = course_answer_audio_text(question, lookup_item=_catalog_item)
    try:
        cells = answer_cells(question)
    except Exception:
        cells = ((answer_text(question), ""),)
    segs = [{"surface": c[0], **({"reading": c[1]} if len(c) > 1 and c[1] else {})} for c in cells]
    builder.add_ruby_block(
        "answer_ruby",
        segs,
        size=18.0,
        text_role=learning_text_role(question, "answer"),
        prefix="答案：",
        speaker=bool(audio_txt),
    )
    if audio_txt:
        builder.add_label("badge", f"🔊 自动朗读：{audio_txt}", size=12.0, color=PALETTE["MUTED"])

    entered = str(result.get("answered_text") or "")
    exp_parts = []
    shown_exp = shown_course_explanation(question, course_explanation(question))
    if shown_exp:
        exp_parts.append(shown_exp)
    opt_notes = shown_option_notes(question, entered)
    if opt_notes:
        exp_parts.append(opt_notes)
    if exp_parts:
        builder.add_label("option_notes" if opt_notes and not shown_exp else "explanation", "\n\n".join(exp_parts), size=14.0, color=PALETTE["MUTED"])

    builder.add_button("button", "下一题", primary=True)
    builder.add_button("button", "先到这里")
    metrics, flags = _compute_metrics_and_flags(
        builder, screen_kind="result", question=question, grading=result, expandable_meta=[]
    )
    return ScreenFrame(
        surface="deck",
        screen_kind="result",
        scenario=f"巩固 · {label}",
        header_title="练习 · 巩固",
        viewport_dp=(width_dp, height_dp),
        visible_height_dp=builder.visible_height_dp,
        font_scale=font_scale,
        known_mode=known_mode,
        expanded=sorted(expanded),
        question_id=str(question.get("id", "")),
        target_id=str(question.get("target_id", "")),
        kind=str(question.get("kind", "")),
        input_mode=_deck_mode_for_question(question),
        nodes=builder.nodes,
        metrics=metrics,
        flags=flags,
        grading=result,
    )


def simulate_card_suite(
    question: dict[str, Any],
    extras: Mapping[str, Any],
    *,
    surface: str = "course",
    answers: Sequence[str] = ("@correct", "@wrong"),
    width_dp: int = 360,
    height_dp: int = 780,
    font_scale: float = 1.0,
    known_mode: str = "before",
    known_ids: frozenset[str] | None = None,
    expanded: frozenset[str] = frozenset(),
    compare_expanded: bool = False,
    include_detail: bool = False,
    probe: bool = False,
    force_fold_hint: bool = False,
    furigana: str = "unknown",
    pitch: bool = False,
    system_japanese: bool = False,
    draft_text: str = "",
    picked_blocks: Sequence[int] = (),
) -> list[ScreenFrame]:
    """Generate a full set of simulated mobile frames for one question card."""
    resolved_known = (
        known_ids if known_ids is not None else resolve_known_ids(str(question.get("target_id", "")), mode=known_mode)
    )
    surfaces = ["course", "deck"] if surface == "both" else [surface]
    frames: list[ScreenFrame] = []

    for surf in surfaces:
        if surf == "course":
            q_frame = simulate_course_question(
                question, extras, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                known_ids=resolved_known, known_mode=known_mode, expanded=expanded, probe=probe,
                force_fold_hint=force_fold_hint, furigana=furigana, pitch=pitch,
                system_japanese=system_japanese, draft_text=draft_text, picked_blocks=picked_blocks,
            )
            frames.append(q_frame)
            if compare_expanded and q_frame.metrics["expandable_controls"]:
                all_exp = frozenset(expanded | {"hint", "rules", "keypad"})
                if all_exp != expanded:
                    frames.append(
                        simulate_course_question(
                            question, extras, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                            known_ids=resolved_known, known_mode=known_mode, expanded=all_exp, probe=probe,
                            force_fold_hint=force_fold_hint, furigana=furigana, pitch=pitch,
                            system_japanese=system_japanese, draft_text=draft_text, picked_blocks=picked_blocks,
                        )
                    )
            for ans in answers:
                frames.append(
                    simulate_course_result(
                        question, extras, ans, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                        known_mode=known_mode, expanded=expanded, probe=probe, system_japanese=system_japanese,
                    )
                )
            if include_detail:
                d_frame = simulate_course_detail(
                    question, extras, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                    known_mode=known_mode, expanded=expanded,
                )
                frames.append(d_frame)
                if compare_expanded and d_frame.metrics["expandable_controls"]:
                    frames.append(
                        simulate_course_detail(
                            question, extras, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                            known_mode=known_mode, expanded=frozenset(expanded | {"order_translation"}),
                        )
                    )
        else:
            dq_frame = simulate_deck_question(
                question, extras, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                known_ids=resolved_known, known_mode=known_mode, expanded=expanded,
                force_fold_hint=force_fold_hint, furigana=furigana, pitch=pitch, picked_blocks=picked_blocks,
            )
            frames.append(dq_frame)
            if compare_expanded and dq_frame.metrics["expandable_controls"]:
                all_exp = frozenset(expanded | {"hint", "self_check"})
                if all_exp != expanded:
                    frames.append(
                        simulate_deck_question(
                            question, extras, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                            known_ids=resolved_known, known_mode=known_mode, expanded=all_exp,
                            force_fold_hint=force_fold_hint, furigana=furigana, pitch=pitch, picked_blocks=picked_blocks,
                        )
                    )
            for ans in answers:
                frames.append(
                    simulate_deck_result(
                        question, extras, ans, width_dp=width_dp, height_dp=height_dp, font_scale=font_scale,
                        known_mode=known_mode, expanded=expanded,
                    )
                )
    return frames


# ------------------------------------------------------------------ Text phone-frame renderer


def _display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def _pad_cell(text: str, inner_cols: int) -> str:
    w = _display_width(text)
    if w <= inner_cols:
        return text + " " * (inner_cols - w)
    out: list[str] = []
    used = 0
    for ch in text:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if used + cw > inner_cols - 1:
            out.append("…")
            used += 1
            break
        out.append(ch)
        used += cw
    return "".join(out) + " " * max(0, inner_cols - used)


def _wrap_terminal_cols(text: str, max_cols: int) -> list[str]:
    """Wrap text by terminal display columns (CJK=2, ASCII=1) without losing trailing badges."""
    if _display_width(text) <= max_cols:
        return [text]
    lines: list[str] = []
    buf: list[str] = []
    used = 0
    for ch in text:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if buf and used + cw > max_cols:
            lines.append("".join(buf))
            buf = [ch]
            used = cw
        else:
            buf.append(ch)
            used += cw
    if buf:
        lines.append("".join(buf))
    return lines or [""]


def render_text_frame(frame: ScreenFrame) -> str:
    """Render a crisp, agent-friendly ASCII/Unicode phone screen mockup with fold marker & metrics."""
    inner_cols = max(38, min(60, round(frame.viewport_dp[0] / 7.5)))
    top_title = f" {frame.surface}:{frame.screen_kind} | {frame.viewport_dp[0]}x{frame.viewport_dp[1]}dp @{frame.font_scale:.1f}x "
    lines: list[str] = []
    lines.append(f"=== [{frame.target_id} / {frame.kind}] {frame.scenario} ===")
    top_bar = "┌" + top_title[:inner_cols].center(inner_cols, "─") + "┐"
    lines.append(top_bar)
    hdr = f"←  {frame.header_title}"
    hdr_right = "[反馈]"
    gap = max(1, inner_cols - _display_width(hdr) - _display_width(hdr_right))
    lines.append("│" + _pad_cell(hdr + " " * gap + hdr_right, inner_cols) + "│")
    lines.append("├" + "─" * inner_cols + "┤")

    fold_drawn = False
    for node in frame.nodes:
        if not fold_drawn and not node.above_fold:
            fold_label = f" 首屏底线 ({frame.visible_height_dp:.0f}dp) "
            lines.append("├" + fold_label.center(inner_cols, "┄") + "┤")
            fold_drawn = True

        prefix = ""
        suffix = ""
        if node.kind == "answer_banner":
            prefix, suffix = "【", "】"
        elif node.kind in {"choice_button", "block_button", "button", "audio_button"}:
            if node.primary:
                prefix, suffix = "▶ [", "]"
            elif not node.enabled:
                prefix, suffix = "· (", ")"
            else:
                prefix, suffix = "[ ", " ]"
        elif node.kind in {"hint_toggle", "rule_toggle"}:
            prefix, suffix = "‹ ", " ›"
        elif node.kind == "text_input":
            prefix, suffix = "✎ ", ""
        elif node.kind == "section_heading":
            prefix = "## "

        if node.kind == "answer_ruby" and node.extra.get("speaker"):
            suffix = "  [🔊]"

        rendered_lines = node.wrapped_lines or [node.text]
        for idx, rline in enumerate(rendered_lines):
            body = (prefix if idx == 0 else "  ") + rline + (suffix if idx == len(rendered_lines) - 1 else "")
            for sub in _wrap_terminal_cols(body, inner_cols - 2):
                lines.append("│ " + _pad_cell(sub, inner_cols - 2) + " │")
        if node.kind in {"answer_banner", "prompt_ruby", "prompt_text", "answer_ruby"}:
            lines.append("│" + " " * inner_cols + "│")

    lines.append("└" + "─" * inner_cols + "┘")
    m = frame.metrics
    exp_str = ", ".join(
        f"{e['id']}={'开' if e['expanded'] else '关'}(+{e['extra_height_dp']:.0f}dp)"
        for e in m["expandable_controls"]
    ) or "无"
    lines.append(
        f"指标: 高 {m['content_height_dp']:.0f}/{m['visible_height_dp']:.0f}dp "
        f"({m['scroll_screens']:.2f}屏, 需滚动={'是' if m['scroll_required'] else '否'}), "
        f"主按钮在首屏={'是' if m['primary_action_above_fold'] else '否'}, "
        f"题干={m['prompt_lines']}行, 选项最长={m['max_choice_lines']}行, 可展开项=[{exp_str}]"
    )
    if frame.grading:
        g = frame.grading
        lines.append(
            f"判分: outcome={g.get('outcome')}, correct={g.get('correct')}, "
            f"answered={g.get('answered_text')!r}, assisted={g.get('assisted')}"
        )
    for flag in frame.flags:
        tag = "⚠" if flag.severity == "warn" else "ℹ"
        lines.append(f"  {tag} [{flag.code}] {flag.message}")
    return "\n".join(lines)


# ------------------------------------------------------------------ Optional Pillow PNG renderer


def _font_candidates(*, bold: bool = False, study: bool = False) -> list[str]:
    """Ordered fallback list of existing font files covering Japanese, Simplified Chinese, IPA and UI symbols."""
    primary = (
        [
            "C:/Windows/Fonts/meiryob.ttc" if bold else "C:/Windows/Fonts/meiryo.ttc",
            "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/msgothic.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
        ]
        if study
        else [
            "C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/meiryob.ttc" if bold else "C:/Windows/Fonts/meiryo.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/System/Library/Fonts/PingFang.ttc",
        ]
    )
    symbols_and_ipa = [
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/seguisym.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    ]
    seen: set[str] = set()
    found: list[str] = []
    for path in [*primary, *symbols_and_ipa]:
        if path not in seen and Path(path).is_file():
            seen.add(path)
            found.append(path)
    return found


def _find_font_path(*, bold: bool = False, study: bool = False) -> str | None:
    paths = _font_candidates(bold=bold, study=study)
    return paths[0] if paths else None


_PNG_SAFE_GLYPHS = str.maketrans({"✓": "√", "↪": "→", "🔊": "[读]", "⌫": "←"})
_PNG_FALLBACK_CHAR = {"▸": ">", "▾": "v", "▶": ">", "▼": "v"}


def _png_text(text: str) -> str:
    return text.translate(_PNG_SAFE_GLYPHS)


def _draw_speaker_icon(draw: Any, sx0: int, y0: int, sb: int, density: float) -> None:
    draw.rounded_rectangle([sx0, y0, sx0 + sb, y0 + sb], radius=int(8 * density), fill=PALETTE["NEUTRAL"], outline=PALETTE["BORDER"])
    cx, cy = sx0 + int(12 * density), y0 + sb // 2
    draw.rectangle([cx, cy - int(4 * density), cx + int(5 * density), cy + int(4 * density)], fill=PALETTE["GREEN"])
    draw.polygon(
        [
            (cx + int(5 * density), cy - int(4 * density)),
            (cx + int(12 * density), cy - int(9 * density)),
            (cx + int(12 * density), cy + int(9 * density)),
            (cx + int(5 * density), cy + int(4 * density)),
        ],
        fill=PALETTE["GREEN"],
    )
    draw.arc([cx + int(11 * density), cy - int(6 * density), cx + int(18 * density), cy + int(6 * density)], -60, 60, fill=PALETTE["GREEN"], width=max(2, int(1.5 * density)))
    draw.arc([cx + int(13 * density), cy - int(10 * density), cx + int(23 * density), cy + int(10 * density)], -60, 60, fill=PALETTE["GREEN"], width=max(2, int(1.5 * density)))


def render_png(frame: ScreenFrame, output_path: Path, *, density: float = 2.0) -> Path:
    """Render a lightweight mobile screen PNG mockup using Pillow (optional visual check)."""
    from PIL import Image, ImageDraw, ImageFont

    w_px = int(round(frame.viewport_dp[0] * density))
    content_h_dp = max(frame.visible_height_dp, frame.metrics["content_height_dp"] + 16.0)
    total_h_dp = _HEADER_HEIGHT_DP + _PAGE_PADDING_DP * 2 + content_h_dp
    h_px = int(round(total_h_dp * density))

    img = Image.new("RGB", (w_px, h_px), PALETTE["PAPER"])
    draw = ImageDraw.Draw(img)

    path_font_cache: dict[tuple[str, int], Any] = {}
    notdef_cache: dict[tuple[str, int], bytes] = {}
    glyph_ok_cache: dict[tuple[str, int, str], bool] = {}
    chain_cache: dict[tuple[bool, bool, int], list[tuple[str, Any]]] = {}

    def get_chain(size_pt: float, *, bold: bool = False, study: bool = False) -> list[tuple[str, Any]]:
        px = max(10, int(round(size_pt * _POINT_TO_DP * frame.font_scale * density * 0.86)))
        key = (bold, study, px)
        if key not in chain_cache:
            items: list[tuple[str, Any]] = []
            for fp in _font_candidates(bold=bold, study=study):
                fkey = (fp, px)
                if fkey not in path_font_cache:
                    try:
                        fobj = ImageFont.truetype(fp, px)
                        path_font_cache[fkey] = fobj
                        notdef_cache[fkey] = bytes(fobj.getmask("\u0378"))
                    except Exception:
                        continue
                items.append((fp, path_font_cache[fkey]))
            if not items:
                items.append(("<default>", ImageFont.load_default()))
            chain_cache[key] = items
        return chain_cache[key]

    def font_has_glyph(fp: str, fobj: Any, px: int, ch: str) -> bool:
        if fp == "<default>" or ch.isspace():
            return True
        gkey = (fp, px, ch)
        if gkey not in glyph_ok_cache:
            try:
                mask = fobj.getmask(ch)
                raw = bytes(mask)
                glyph_ok_cache[gkey] = bool(raw) and raw != notdef_cache.get((fp, px), b"")
            except Exception:
                glyph_ok_cache[gkey] = False
        return glyph_ok_cache[gkey]

    def draw_line(
        x: float,
        y: float,
        line: str,
        size_pt: float,
        *,
        fill: str,
        bold: bool = False,
        study: bool = False,
        accent_ranges: Sequence[tuple[int, int]] = (),
    ) -> None:
        if not line:
            return
        chain = get_chain(size_pt, bold=bold, study=study)
        px = max(10, int(round(size_pt * _POINT_TO_DP * frame.font_scale * density * 0.86)))
        cur_x = float(x)
        run_chars: list[str] = []
        run_font: Any = None
        run_color: str = fill

        def flush() -> None:
            nonlocal cur_x
            if run_chars and run_font is not None:
                chunk = "".join(run_chars)
                draw.text((cur_x, y), chunk, fill=run_color, font=run_font)
                cur_x += float(draw.textlength(chunk, font=run_font))
                run_chars.clear()

        for idx, ch in enumerate(line):
            is_accent = any(s <= idx < e for s, e in accent_ranges)
            ch_color = PALETTE["ACCENT"] if is_accent else fill
            chosen_font = None
            out_ch = ch
            for fp, fobj in chain:
                if font_has_glyph(fp, fobj, px, ch):
                    chosen_font = fobj
                    break
            if chosen_font is None:
                out_ch = _PNG_FALLBACK_CHAR.get(ch, ch)
                chosen_font = chain[0][1]
            if run_font is not chosen_font or run_color != ch_color:
                flush()
                run_font = chosen_font
                run_color = ch_color
            run_chars.append(out_ch)
        flush()

    def draw_multiline(
        x: float,
        y: float,
        lines: Sequence[str],
        size_pt: float,
        *,
        fill: str,
        bold: bool = False,
        study: bool = False,
        line_step_px: float | None = None,
        line_accents: Sequence[Sequence[tuple[int, int]]] = (),
    ) -> None:
        step = line_step_px if line_step_px is not None else line_height_dp(size_pt, frame.font_scale) * density
        for idx, ln in enumerate(lines):
            acc = line_accents[idx] if idx < len(line_accents) else ()
            draw_line(x, y + idx * step, _png_text(ln), size_pt, fill=fill, bold=bold, study=study, accent_ranges=acc)

    def _span_ranges(raw_spans: Sequence[Mapping[str, Any]] | None) -> list[tuple[int, int]]:
        return [
            (int(s["start"]), int(s["end"]))
            for s in (raw_spans or ())
            if isinstance(s, Mapping) and type(s.get("start")) is int and type(s.get("end")) is int and s["start"] < s["end"]
        ]

    # Header bar
    hdr_h = int(round(_HEADER_HEIGHT_DP * density))
    draw.rectangle([0, 0, w_px, hdr_h], fill=PALETTE["GREEN"])
    draw_line(16 * density, 20 * density, _png_text(f"←  {frame.header_title}"), 16, fill=PALETTE["WHITE"], bold=True)
    draw_line(w_px - 58 * density, 23 * density, "反馈", 12, fill=PALETTE["WHITE"])

    # Content nodes
    pad_x = int(round(_PAGE_PADDING_DP * density))
    base_y = hdr_h + int(round(_PAGE_PADDING_DP * density))
    content_w_px = w_px - 2 * pad_x

    for node in frame.nodes:
        y0 = base_y + int(round(node.y_dp * density))
        y1 = base_y + int(round((node.y_dp + node.height_dp) * density))
        study = node.text_role == "study"

        if node.kind in {"action_row", "rating_row"}:
            buttons = node.extra.get("buttons") or []
            if buttons:
                gap_px = int(round(6 * density))
                each_w = (content_w_px - gap_px * (len(buttons) - 1)) / len(buttons)
                for idx, btn in enumerate(buttons):
                    bx0 = int(round(pad_x + idx * (each_w + gap_px)))
                    bx1 = int(round(bx0 + each_w))
                    bg = PALETTE["GREEN"] if btn.get("primary") else PALETTE["NEUTRAL"]
                    fg = PALETTE["WHITE"] if btn.get("primary") else PALETTE["GREEN"]
                    draw.rounded_rectangle([bx0, y0, bx1, y1], radius=int(8 * density), fill=bg, outline=PALETTE["BORDER"])
                    draw_multiline(
                        bx0 + 8 * density,
                        y0 + 10 * density,
                        btn.get("lines") or [btn["caption"]],
                        node.font_size,
                        fill=fg,
                        bold=bool(btn.get("primary")),
                        study=False,
                    )
            continue

        if node.kind in {"prompt_ruby", "answer_ruby"}:
            cur_y = float(y0)
            prefix = node.extra.get("prefix") or ""
            if prefix:
                draw_line(pad_x, cur_y, _png_text(prefix), 13, fill=PALETTE["MUTED"], study=False)
                cur_y += (line_height_dp(14.0, frame.font_scale) + 2.0) * density
            if node.extra.get("ruby_lines"):
                ann_size = max(11.0, node.font_size * 0.55)
                ann_h_px = line_height_dp(ann_size, frame.font_scale) * density
                surf_h_px = line_height_dp(node.font_size, frame.font_scale) * density
                spans = _span_ranges(node.extra.get("spans"))
                plain = str(node.extra.get("plain_text") or "")
                cursor = 0
                for rrow in node.extra["ruby_lines"]:
                    has_ann = any(c.get("annotation") for c in rrow)
                    cx = float(pad_x)
                    for cell in rrow:
                        cell_w = float(cell["width"]) * density
                        surf = str(cell["surface"])
                        if spans and plain:
                            pos = plain.find(surf, cursor)
                            if pos >= 0:
                                cell_start, cell_end = pos, pos + len(surf)
                                cursor = cell_end
                            else:
                                cell_start, cell_end = cursor, cursor + len(surf)
                                cursor = cell_end
                            rel_accents = [
                                (max(0, s - cell_start), min(len(surf), e - cell_start))
                                for s, e in spans
                                if s < cell_end and cell_start < e
                            ]
                        else:
                            rel_accents = []
                        if has_ann and cell.get("annotation"):
                            ann_color = PALETTE["ACCENT"] if rel_accents else PALETTE["MUTED"]
                            draw_line(cx, cur_y, _png_text(str(cell["annotation"])), ann_size, fill=ann_color, study=study)
                        draw_line(
                            cx,
                            cur_y + (ann_h_px if has_ann else 0.0),
                            _png_text(surf),
                            node.font_size,
                            fill=PALETTE["INK"],
                            bold=node.bold,
                            study=study,
                            accent_ranges=rel_accents,
                        )
                        cx += cell_w
                    cur_y += (ann_h_px if has_ann else 0.0) + surf_h_px + 3.0 * density
            else:
                body_lines = list(node.wrapped_lines or [node.text])
                if prefix and body_lines and body_lines[0] == prefix:
                    body_lines = body_lines[1:]
                draw_multiline(pad_x, cur_y, body_lines, node.font_size, fill=PALETTE["INK"], bold=node.bold, study=study)
            if node.extra.get("speaker"):
                sb = int(round(46 * density))
                _draw_speaker_icon(draw, pad_x + content_w_px - sb, y0, sb, density)
            continue

        if node.bg_color:
            outline = PALETTE["BORDER"] if node.kind in {
                "text_input", "keypad", "choice_button", "block_button", "button",
                "hint_toggle", "rule_toggle", "option_notes_toggle",
            } else None
            fill = node.bg_color if node.enabled else "#ECEFF1"
            draw.rounded_rectangle([pad_x, y0, pad_x + content_w_px, y1], radius=int(8 * density), fill=fill, outline=outline)

        fg = node.color if node.enabled else PALETTE["MUTED"]
        text_x = pad_x + (12.0 * density if node.bg_color else 0.0)
        text_y = y0 + (8.0 * density if node.bg_color else 0.0)
        spans = _span_ranges(node.extra.get("spans"))
        plain_for_spans = node.extra.get("plain_text")
        if spans and isinstance(plain_for_spans, str):
            avail_dp = max(120.0, frame.viewport_dp[0] - 2.0 * _PAGE_PADDING_DP)
            draw_lines = wrap_dp_lines(plain_for_spans, avail_dp, node.font_size, frame.font_scale)
            acc_per_line: list[list[tuple[int, int]]] = []
            cur = 0
            for ln in draw_lines:
                pos = plain_for_spans.find(ln, cur)
                if pos >= 0:
                    ln_start, ln_end = pos, pos + len(ln)
                    cur = ln_end
                else:
                    ln_start, ln_end = cur, cur + len(ln)
                    cur = ln_end
                acc_per_line.append([
                    (max(0, s - ln_start), min(len(ln), e - ln_start))
                    for s, e in spans
                    if s < ln_end and ln_start < e
                ])
            draw_multiline(text_x, text_y, draw_lines, node.font_size, fill=fg, bold=node.bold, study=study, line_accents=acc_per_line)
        else:
            draw_multiline(text_x, text_y, node.wrapped_lines or [node.text], node.font_size, fill=fg, bold=node.bold, study=study)

    # Fold line (dashed red line at end of Screen 1)
    fold_y = base_y + int(round(frame.visible_height_dp * density))
    if fold_y < h_px - int(10 * density):
        dash = int(8 * density)
        for x in range(0, w_px, dash * 2):
            draw.line([(x, fold_y), (min(w_px, x + dash), fold_y)], fill=PALETTE["FOLD_LINE"], width=max(2, int(density)))
        draw_line(pad_x, fold_y - 18 * density, f"首屏底线 ({frame.visible_height_dp:.0f}dp)", 10, fill=PALETTE["FOLD_LINE"], bold=True)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path)
    return output_path


# ------------------------------------------------------------------ CLI


def _parse_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _safe_slug(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", text).strip("_")[:60] or "frame"


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Lightweight mobile screen preview simulator for KanaMemory question cards.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--input", type=Path, help="JSON file (compact authoring entry/batch, variants.json, or question snapshot).")
    src.add_argument("--stdin", action="store_true", help="Read card JSON from stdin.")
    src.add_argument("--item", help="Installed lesson target_id (use with --kind).")
    p.add_argument("--kind", help="Question kind when loading an installed --item.")
    p.add_argument("--variant", type=int, default=0, help="Template variant index for --item (default 0).")
    p.add_argument("--sha", help="Template sha256 prefix for --item (overrides --variant).")
    p.add_argument("--fields", type=Path, help="Optional fields.json companion for compiled variants.json.")
    p.add_argument("--key", help="Select one entry by key/id from a multi-entry JSON file.")
    p.add_argument("--index", type=int, help="Select one entry by 0-based index from a multi-entry JSON file.")
    p.add_argument("--all", action="store_true", help="Simulate all entries in a multi-entry JSON file.")

    p.add_argument("--surface", choices=("course", "deck", "both"), default="course", help="UI surface to simulate.")
    p.add_argument("--answers", default="@correct,@wrong", help="Comma-separated hypothetical answers (e.g. '@correct,@wrong,@reveal,にほんごを').")
    p.add_argument("--expand", default="", help="Comma-separated expandable items to open: hint,rules,keypad,self_check,order_translation,all.")
    p.add_argument("--compare-expanded", action="store_true", help="Emit both collapsed (default) and expanded frames when collapsible controls exist.")
    p.add_argument("--detail", action="store_true", help="Also simulate the 详细 (learning_feedback_detail) page.")
    p.add_argument("--probe", action="store_true", help="Simulate probe-first bare question and probe-reduced word result.")
    p.add_argument("--fold-hint", action="store_true", help="Force folded Chinese hint (simulates answer_overlay fold=True).")
    p.add_argument("--draft", default="", help="Prefill typed draft text on the question screen.")
    p.add_argument("--picked-blocks", default="", help="Comma-separated 0-based choice indices already clicked on reorder cards.")
    p.add_argument("--system-japanese", action="store_true", help="Simulate system Japanese keyboard enabled (no built-in kana keypad).")

    p.add_argument("--preset", choices=tuple(VIEWPORT_PRESETS), help="Phone viewport preset (compact/phone/s24/large).")
    p.add_argument("--width", type=int, help="Viewport logical width in dp (default 360).")
    p.add_argument("--height", type=int, help="Viewport logical height in dp (default 780).")
    p.add_argument("--font-scale", type=float, default=1.0, help="System font scale (default 1.0; try 1.3 for large text).")
    p.add_argument("--known-mode", choices=("before", "none", "all"), default="before", help="Simulated learner knowledge state.")
    p.add_argument("--known-ids", default="", help="Explicit comma-separated known lesson IDs.")
    p.add_argument("--furigana", choices=("unknown", "on", "off"), default="unknown", help="Prompt furigana preference.")
    p.add_argument("--pitch", action="store_true", help="Show pitch accent numbers on prompt.")

    p.add_argument("--format", choices=("text", "json", "both", "summary"), default="text", help="Output format (default text).")
    p.add_argument("--png-dir", type=Path, help="Optional directory to render lightweight Pillow PNG mockups for each frame.")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    preset_w, preset_h = VIEWPORT_PRESETS[args.preset] if args.preset else VIEWPORT_PRESETS["phone"]
    width_dp = args.width or preset_w
    height_dp = args.height or preset_h

    raw_exp = set(_parse_csv(args.expand))
    expanded = frozenset(_EXPANDABLE_KEYS if "all" in raw_exp else (raw_exp & _EXPANDABLE_KEYS))
    answers = _parse_csv(args.answers)
    picked = [int(x) for x in _parse_csv(args.picked_blocks)]
    explicit_known = _parse_csv(args.known_ids)

    if args.item:
        if not args.kind:
            raise SystemExit("--item requires --kind")
        cards = [load_installed_question(args.item, args.kind, variant=args.variant, sha_prefix=args.sha)]
    elif args.stdin:
        cards = load_input_cards(None, raw_json=sys.stdin.read(), fields_path=args.fields, key=args.key, index=args.index, load_all=args.all)
    else:
        cards = load_input_cards(args.input, fields_path=args.fields, key=args.key, index=args.index, load_all=args.all)

    all_frames: list[ScreenFrame] = []
    for question, extras in cards:
        known = frozenset(explicit_known) if explicit_known else None
        all_frames.extend(
            simulate_card_suite(
                question, extras, surface=args.surface, answers=answers, width_dp=width_dp, height_dp=height_dp,
                font_scale=args.font_scale, known_mode=args.known_mode, known_ids=known, expanded=expanded,
                compare_expanded=args.compare_expanded, include_detail=args.detail, probe=args.probe,
                force_fold_hint=args.fold_hint, furigana=args.furigana, pitch=args.pitch,
                system_japanese=args.system_japanese, draft_text=args.draft, picked_blocks=picked,
            )
        )

    png_paths: list[str] = []
    if args.png_dir is not None:
        for idx, frame in enumerate(all_frames, 1):
            fname = f"{idx:02d}_{_safe_slug(frame.target_id)}_{frame.surface}_{frame.screen_kind}_{_safe_slug(frame.scenario)}.png"
            out = render_png(frame, args.png_dir / fname)
            png_paths.append(str(out))

    if args.format in {"text", "both"}:
        for frame in all_frames:
            print(render_text_frame(frame))
            print()
    if args.format == "summary":
        for frame in all_frames:
            m = frame.metrics
            warns = [f.code for f in frame.flags if f.severity == "warn"]
            print(
                f"{frame.target_id} | {frame.kind} | {frame.surface}:{frame.screen_kind} | {frame.scenario} | "
                f"{m['content_height_dp']:.0f}dp ({m['scroll_screens']:.2f}x) | "
                f"cta_fold={'OK' if m['primary_action_above_fold'] else 'BELOW'} | warns={','.join(warns) or 'none'}"
            )
    if args.format in {"json", "both"}:
        payload = {"frames": [f.to_dict() for f in all_frames], **({"pngs": png_paths} if png_paths else {})}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif png_paths:
        print(f"Generated {len(png_paths)} PNG preview(s) in {args.png_dir}:")
        for p in png_paths:
            print(f"  - {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
