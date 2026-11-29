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


def build_context_support_data(
    store: Any,
    learning_store: Any,
    question: Mapping[str, Any],
    *,
    known: Any = None,
    probe: bool = False,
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
