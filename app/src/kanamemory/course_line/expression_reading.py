"""A voluntary kana check using the expression just assembled, without exposing a future dialogue."""
from __future__ import annotations

from hashlib import sha256
import re

from ..assessment_policy import assessment_decision
from ..learning_content import get_learning_item
from ..learning_practice_policy import practice_metadata_view
from ..learning_questions import (build_learning_question, grade_learning_answer, practice_templates,
                                  retired_practice_variants)
from ..question_kinds.grammar_audio_meaning import eligible
from .answer_display import LocalChoice


def _check(question, title, source_id):
    meta = practice_metadata_view(question)
    if (not meta or meta.get("reviewed") is not True or meta["task_family"] != "reading_recognition"
            or meta["scaffold"] != "recognition" or question.get("input_mode") != "choice"
            or question.get("audio_text") or question.get("prompt_visible") is False
            or question.get("task") != f"句中「{title}」正确的假名读音是什么？"
            or [span["quote"] for span in meta["target_spans"]] != [title]):
        return None
    choices = question.get("choices")
    if (not isinstance(choices, list) or not 2 <= len(choices) <= 4
            or not all(isinstance(v, str) and re.fullmatch("[ぁ-ゖァ-ヺー]{1,24}", v) for v in choices)
            or len(set(choices)) != len(choices)):
        return None
    right = question["answer"]
    if right not in choices or any(grade_learning_answer(question, v)["correct"] != (v == right) for v in choices):
        return None
    # Reopening a pending result should not shuffle the controls.
    options = tuple(sorted(choices, key=lambda v: sha256(f"{source_id}/{v}".encode()).digest()))
    return LocalChoice("选读音", title, right, options, f"{title}（{right}）")


def after_reorder(store, source):
    """Only reuse an unambiguous reading for this exact, still-active lesson and reorder variant."""
    cid = source.get("target_id")
    if (source.get("kind") != "grammar_reorder" or source.get("input_mode") != "reorder"
            or source.get("ai_generated") or source.get("family") != "grammar"
            or not isinstance(cid, str) or not cid.startswith("grammar:expression:")):
        return None
    item = get_learning_item(cid)
    if not eligible(item) or item.get("id") != cid or item.get("revision") != source.get("revision"):
        return None
    title, variant = item.get("title"), source.get("variant")
    if (not isinstance(title, str) or not re.search("[一-鿿]", title) or type(variant) is not int or variant < 0
            or not isinstance(source.get("answer"), str) or source["answer"].count(title) != 1):
        return None
    try:
        templates = practice_templates(item)
        retired = retired_practice_variants(item, templates)
        if (source["kind"], variant) in retired or variant >= len(templates.get(source["kind"], ())):
            return None
        built = build_learning_question(item, source["kind"], variant=variant, templates=templates)
        if (any(built.get(k) != source.get(k) for k in ("prompt", "answer", "task", "practice"))
                or sorted(built["choices"]) != sorted(source["choices"])):
            return None
        found = []
        for index, raw in enumerate(templates.get("grammar_meaning", ())):
            if (("grammar_meaning", index) in retired or not isinstance(raw.get("practice"), dict)
                    or raw["practice"].get("task_family") != "reading_recognition"):
                continue
            question = build_learning_question(item, "grammar_meaning", variant=index, templates=templates)
            if not assessment_decision(item, question, purpose="guided_practice", store=store)["assessment_eligible"]:
                continue
            check = _check(question, title, source["id"])
            if check:
                found.append(check)
        return found[0] if len({c.answer for c in found}) == 1 else None
    except (KeyError, ValueError, TypeError, IndexError):
        return None
