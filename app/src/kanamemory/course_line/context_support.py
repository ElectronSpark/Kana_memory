"""Application-layer builder for locally reviewed context glosses and unmet rule hints (Design 13 S7.7c)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .. import course_planning
from .. import learning_dependencies
from .. import question_support
from ..question_kinds.grammar_audio_meaning import shown_before_answer


@dataclass(frozen=True)
class ContextSupportData:
    context_hint: str | None
    gloss_text: str | None
    gloss_study_ranges: tuple[tuple[int, int], ...]
    rule_hints: tuple[dict[str, Any], ...]


def _drop_redundant_glosses(
    hints: list[dict[str, Any]],
    question: Mapping[str, Any],
    *,
    store: Any = None,
    known: Any = None,
    prompt_plan: Any = None,
) -> list[dict[str, Any]]:
    """Drop glosses that repeat ruby already shown on the prompt or repeat a sub-word of a longer gloss."""
    if not hints:
        return hints
    prompt = str(question.get("prompt") or "")
    # 1. Cognate glosses whose meaning fell back to their kana reading (e.g. 学生：がくせい) are redundant
    # whenever the prompt already shows ruby furigana over that word.
    has_reading_only = any(
        isinstance(h.get("reading"), str) and h.get("reading") and h.get("meaning") == h.get("reading")
        for h in hints
    )
    if has_reading_only and (prompt_plan is not None or store is not None):
        plan = prompt_plan
        if plan is None:
            prefs = question_support.clean_prompt_preferences(store.get_setting("prompt_display_v1", {}))
            plan = question_support.answering_prompt_support(question, prefs, known)
        if plan.get("furigana_visible"):
            ruby_ranges = [
                (seg["start"], seg["end"])
                for seg in plan.get("segments") or ()
                if seg.get("reading") and type(seg.get("start")) is int and type(seg.get("end")) is int
            ]
            ruby_surfaces = {
                seg.get("surface")
                for seg in plan.get("segments") or ()
                if seg.get("reading") and isinstance(seg.get("surface"), str)
            }
            filtered = []
            for h in hints:
                if isinstance(h.get("reading"), str) and h.get("reading") and h.get("meaning") == h.get("reading"):
                    start, end = h.get("start"), h.get("end")
                    covered = (
                        (type(start) is int and type(end) is int
                         and any(rs <= start and end <= re_ for rs, re_ in ruby_ranges))
                        or h.get("surface") in ruby_surfaces
                    )
                    if covered:
                        continue
                filtered.append(h)
            hints = filtered
    # 2. Sub-word glosses (e.g. 会社：公司) that appear in the prompt only inside an already-glossed compound
    # (e.g. 会社員：公司职员) add clutter without new information.
    surfaces = [str(h.get("surface") or "") for h in hints]
    kept = []
    for h in hints:
        surface = str(h.get("surface") or "")
        longer = [other for other in surfaces if len(other) > len(surface) and surface and surface in other]
        if longer and prompt:
            remainder = prompt
            for big in sorted(set(longer), key=len, reverse=True):
                remainder = remainder.replace(big, "")
            if surface not in remainder:
                continue
        kept.append(h)
    return kept


def build_context_support_data(
    store: Any,
    learning_store: Any,
    question: Mapping[str, Any],
    *,
    known: Any = None,
    probe: bool = False,
    prompt_plan: Any = None,
) -> ContextSupportData:
    """Resolve context hint, deduplicated word glosses with study ranges, and unmet rule hints."""
    display = question_support.learning_question_display(question)
    context_hint = (
        display["context_hint"]
        if display.get("context_hint") and shown_before_answer(question, display["context_hint"])
        else None
    )
    hints: list[dict[str, Any]] = []
    ready = None
    if display.get("background_glosses"):
        ready = learning_dependencies.independent_ready_ids(learning_store)
        hints = [hint for hint in display["background_glosses"] if hint.get("target_id") not in ready]
    if known is None:
        known = course_planning.known_ids(store.queries)
    requires = question_support.shared_requirements(question)
    unmet = question_support.unmet_requirement_glosses(question, known, requires=requires)
    if unmet:
        ready = learning_dependencies.independent_ready_ids(learning_store) if ready is None else ready
        spans = [
            (old["start"], old["end"])
            for old in hints
            if type(old.get("start")) is int and type(old.get("end")) is int
        ]
        unmet = [
            hint
            for hint in unmet
            if hint["target_id"] not in ready
            and not any(start < hint["end"] and hint["start"] < end for start, end in spans)
        ]
        hints = sorted([*hints, *unmet], key=lambda hint: hint.get("start", 0))
    if probe:
        hints = [hint for hint in hints if hint.get("target_id") != question.get("target_id")]
    hints = [hint for hint in hints if shown_before_answer(question, hint["surface"], hint["meaning"])]
    hints = _drop_redundant_glosses(hints, question, store=store, known=known, prompt_plan=prompt_plan)

    gloss_text = None
    ranges: list[tuple[int, int]] = []
    if hints:
        parts: list[str] = []
        offset = 0
        for surface, meaning in dict.fromkeys((hint["surface"], hint["meaning"]) for hint in hints):
            part = surface + "：" + meaning
            parts.append(part)
            ranges.append((offset, offset + len(surface)))
            offset += len(part) + 3
        gloss_text = " · ".join(parts)

    rule_hints = tuple(
        hint
        for hint in question_support.unmet_rule_hints(question, known, requires=requires)
        if shown_before_answer(question, hint.get("title"), *hint.get("lines", ()))
    )
    return ContextSupportData(
        context_hint=context_hint,
        gloss_text=gloss_text,
        gloss_study_ranges=tuple(ranges),
        rule_hints=rule_hints,
    )
