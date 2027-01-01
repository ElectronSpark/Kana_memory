"""Local overrides of individual bank exercises. Never write to the catalogue."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from .material_workflow import digest, dump

PREFIX = "question_delta_v1:"
FIELDS = {"prompt": "题干", "task": "指令", "answer": "标准答案", "accepted_answers": "其他可接受答案",
          "choices": "选项或词块", "feedback": "解析"}
SCORING = {"answer", "accepted_answers", "choices"}


def slot(question):
    return question["target_id"], question["kind"], question["variant"]


def key(question):
    return PREFIX + digest(slot(question))


def baseline(question):
    """Bind the actual task, independently of queue id, shuffle and dispatch labels."""
    from .personal_question import scope
    return scope({k: v for k, v in question.items() if not k.startswith("bridge_")})


def eligible(question):
    return (type(question.get("variant")) is int and question["variant"] >= 0
            and not any(question.get(k) for k in ("guided", "bridge_key", "ai_generated", "personal_rubric",
                                                 "tutor_practice", "material_qualification", "assessment_blocked_reason")))


def fields(question):
    if question.get("kind") == "vocab_sentence_reading_choice":
        # Still allow hiding this exact slot. An edited task would no longer
        # be a reviewed sentence and could not be restored from its source.
        return ()
    if question.get("multi_cloze") or question.get("pitch_practice") or question.get("prosody_cue"):
        return ("task", "feedback")
    mode = question["input_mode"]
    return tuple(k for k in FIELDS if (k != "choices" or mode in {"choice", "reorder"})
                 and (k != "accepted_answers" or mode == "text")
                 and (k != "prompt" or not question.get("requires_audio")))


def validate(name, row):
    required = {"target_id", "kind", "variant", "base_sha256", "disabled", "changes"}
    if (not isinstance(row, dict) or set(row) != required
            or not all(isinstance(row[f], str) and 0 < len(row[f]) <= 1024 for f in ("target_id", "kind"))
            or type(row["variant"]) is not int or not 0 <= row["variant"] < 1_000_000
            or not isinstance(row["base_sha256"], str) or not re.fullmatch("[a-f0-9]{64}", row["base_sha256"])
            or type(row["disabled"]) is not bool or not isinstance(row["changes"], dict)
            or not row["disabled"] and not row["changes"] or name != key(row)):
        raise ValueError("单题修改的标识或状态无效。")
    for field, value in row["changes"].items():
        if field in ("choices", "accepted_answers"):
            valid = (isinstance(value, list) and 1 <= len(value) <= 64
                     and all(isinstance(v, str) and v.strip() and len(v) <= 2000 for v in value))
        else:
            valid = field in FIELDS and isinstance(value, str) and value.strip() and len(value) <= 4000
        if not valid or "\x00" in str(value):
            raise ValueError("单题修改包含无效字段或过长的内容。")
    return row


def for_store(store):
    """One indexed range per planning pass. No state on shared content objects."""
    read = getattr(getattr(store, "queries", None), "question_deltas", None)
    result = {}
    if callable(read):
        for name, raw in read(PREFIX):
            row = validate(name, json.loads(raw))
            cid, kind, variant = slot(row)
            result.setdefault(cid, {})[kind, variant] = row
    return result


def for_pass(store, facts=None):
    index = getattr(facts, "_question_deltas", None)
    if index is None:
        index = for_store(store)
        if facts is not None:
            facts._question_deltas = index
    return index


def for_practice(original, index):
    """Shared by scheduled reviews and extra practice. None means skip this slot."""
    if not index or not eligible(original):
        return original
    cid, kind, variant = slot(original)
    row = index.get(cid, {}).get((kind, variant))
    if not row or not matches(original, row):
        return original
    return None if row["disabled"] else project(original, row)


def disabled_slots(learning, item, templates=None, facts=None, *, index=None):
    from .learning_questions import build_learning_question, practice_templates
    if index is None:
        index = for_pass(getattr(learning, "store", None), facts)
    disabled = set()
    for (kind, variant), row in index.get(item["id"], {}).items():
        if not row["disabled"]:
            continue
        if templates is None:
            templates = practice_templates(item)
        if templates is not None and variant >= len(templates.get(kind, ())):
            continue
        try:
            original = build_learning_question(item, kind, variant=variant, templates=templates)
        except (ValueError, KeyError, TypeError):
            continue  # Removed or no longer addressable.
        if matches(original, row):
            disabled.add((kind, variant))
    return disabled


def matches(question, row):
    return (eligible(question) and slot(question) == slot(row)
            and baseline(question) == row["base_sha256"])


def project(original, row):
    """Make an independent snapshot. A disabled row remains visible in the bank."""
    if not row or not matches(original, row) or not row["changes"]:
        return original
    from . import personal_question
    from .assessment_contract import for_question
    from .learning_questions import validate_practice
    changes = row["changes"]
    allowed = set(fields(original))
    if "answer" in allowed:
        allowed.add("accepted_answers")
    if changes.keys() - allowed:
        raise ValueError("这类题的结构化答案不能单独修改。")
    q = {**original, **deepcopy(changes)}
    if "prompt" in changes and original.get("practice"):
        # Preserve the exact marked word or blank after surrounding text moves.
        q["practice"] = deepcopy(original["practice"])
        text, before = q["prompt"], original["prompt"]
        shift = text.index(before) if before and text.count(before) == 1 else 0
        for span in q["practice"]["target_spans"]:
            quote = span["quote"]
            start = span["start"] + shift
            if text[start:start+len(quote)] != quote:
                if text.count(quote) != 1:
                    raise ValueError("请保留原题的标记词或空位，确保能唯一定位。")
                start = text.index(quote)
            span.update(start=start, end=start + len(quote))
    if changes.keys() & SCORING:
        personal_question.parse(dump(personal_question.bundle(q)), q)
        q["options"] = list(q["choices"])
        q.pop("option_notes", None)
        q.pop("order_translation", None)
    if "prompt" in changes:
        if q["kind"] == "vocab_reading":
            from .learning_questions import _reading_normal
            if _reading_normal(q["prompt"]) in {_reading_normal(a) for a in q["accepted_answers"]}:
                raise ValueError("读法题的题干不能直接给出答案。")
        validate_practice(q, target_id=q["target_id"])
        q.update(spans=[], optional_audio_text="",
                 support=dict(q.get("support") or {}, prompt=q["prompt"], segments=[],
                              reading_safe=False, accent_safe=False, audio_safe=False))
    q["local_edit"] = {"base_sha256": row["base_sha256"], "fields": sorted(changes)}
    q["assessment_contract"] = for_question(q)
    return q


def prepare(original, values, disabled):
    """Diff the entire desired state against the installed base, never against the last edit."""
    if not eligible(original) or values.keys() - set(fields(original)):
        raise ValueError("此题或字段不支持个人修改。")
    desired = deepcopy(values)
    if "accepted_answers" in desired or "answer" in desired and desired["answer"] != original["answer"]:
        answer = desired.get("answer", original["answer"])
        others = desired.get("accepted_answers", [])
        if not isinstance(answer, str) or not isinstance(others, list) or not all(isinstance(s, str) for s in others):
            raise ValueError("请检查标准答案与可接受答案。")
        desired["accepted_answers"] = [answer, *(s for s in others if s != answer)]
    changes = {k: v for k, v in desired.items() if v != original.get(k)}
    if not changes and disabled is False:
        return None
    cid, kind, variant = slot(original)
    row = validate(key(original), dict(target_id=cid, kind=kind, variant=variant, base_sha256=baseline(original),
                                       disabled=disabled, changes=changes))
    project(original, row)
    return row


def export_delta(store):
    """UTF-8 JSON, deterministic order, no attempts, settings, paths or source snapshots."""
    rows = [row for group in for_store(store).values() for row in group.values()]
    payload = {"format": "kanamemory.question-delta", "version": 1, "questions": sorted(rows, key=slot)}
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
