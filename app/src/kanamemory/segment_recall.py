"""Narrow a failed whole-expression recall to a reviewed gap without changing the grade."""
from __future__ import annotations

import json
import re

from .answer_policy.source import own_template_sha, question_row
from .assessment_policy import assessment_decision
from .learning_content import get_learning_item
from .learning_questions import build_learning_question, practice_templates, retired_practice_variants
from .question_presentation import reviewed_partial_completion_cue, reviewed_segment_parts, typed_gap_parts


def _contrast(task, target, entered):
    """Only one part can differ, and the exact shorter submission needs a reviewed note."""
    if task.get("requires_audio") or (task.get("practice") or {}).get("reviewed") is not True:
        return None
    pieces = reviewed_segment_parts(task)
    if not pieces or "".join(pieces) != target:
        return None
    before, answer, after = pieces
    if (len(entered) <= len(before) + len(after) or not entered.startswith(before)
            or not entered.endswith(after)):
        return None
    missed = entered.removeprefix(before).removesuffix(after)
    if missed in (target, answer) or missed in (task.get("accepted_answers") or ()):
        return None
    row = question_row(task)
    if not row or missed in (row.get("accepted") or ()):
        return None
    notes = {pair["feedback"] for pair in row.get("known_wrong", ())
             if pair.get("answer") == missed and pair.get("feedback")}
    if len(notes) != 1:
        return None
    # Do not show the dialogue of the future cloze, even as a hint.
    return notes.pop(), (reviewed_partial_completion_cue(task), before + "（　）" + after)


def _eligible(item, source, entered, templates):
    target = source.get("answer")
    return (source.get("kind") == "vocab_usage" and source.get("family") == "word"
            and not source.get("guided") and not source.get("ai_generated") and not item.get("ai_generated")
            and item.get("id") == source.get("target_id") and item.get("revision") == source.get("revision")
            and item.get("title") == item.get("reading") == target
            and all(isinstance(v, str) and re.fullmatch("[ぁ-ゖ]{1,40}", v) for v in (entered, target))
            and entered != target and typed_gap_parts(source) and target not in source["prompt"]
            and ("vocab_usage", source.get("variant")) not in retired_practice_variants(item, templates)
            and own_template_sha(source) is not None)


def preferred_segment(item, latest, candidates, read, templates):
    """A review can target a single missed segment. No learner text leaves this lookup."""
    event = latest.get("event_id")
    if (not isinstance(event, str) or not event or latest.get("outcome") != "incorrect"
            or latest.get("assisted") is not False or latest.get("correct") is not False
            or latest["question"].get("kind") != "vocab_usage"):
        return None
    receipt = read(item["id"], item["revision"], event)
    if not receipt:
        return None
    try:
        raw, entered = receipt
        source = json.loads(raw)
        if (not isinstance(source, dict) or source.get("id") != latest.get("question_id")
                or source.get("target_id") != item["id"] or source.get("revision") != item["revision"]
                or source.get("guided") or source.get("ai_generated")
                or any(source.get(k) != v for k, v in latest["question"].items())):
            return None
        if templates is None:
            templates = practice_templates(item)
        if not _eligible(item, source, entered, templates):
            return None
        matches = []
        for candidate in candidates:
            if (candidate["kind"] != "vocab_usage" or candidate["family"] != "partial_segment_completion"
                    or not candidate["cued_text"] or any(candidate.get(k) for k in
                    ("relaxed", "fallback", "stem_gloss", "early_rules"))):
                continue
            task = build_learning_question(item, "vocab_usage", variant=candidate["variant"], templates=templates)
            if _contrast(task, source["answer"], entered):
                matches.append(candidate["variant"])
        return matches[0] if len(matches) == 1 else None
    except (KeyError, ValueError, TypeError, IndexError):
        return None


def preferred_kana_recovery(item, history, pool, read, templates):
    """Return to a missed reading once, when ordinary scheduling already calls for free recall."""
    from .learning_questions import grade_learning_answer, template_fingerprint
    from .question_support import entered_reading_utterance, is_single_reading_recall
    if (not callable(read) or len(history) < 3 or len(pool) < 2 or item.get("family") != "word"
            or item.get("ai_generated") or item.get("personal_revision") or item.get("personal_reading")):
        return None
    rows = history[-3:]
    miss = rows[0]
    if (miss["family"] != "kana_reading_recall" or miss["stage"] != 2
            or miss.get("outcome") != "incorrect" or miss.get("correct") is not False
            or any(row.get("role") != "primary" or row.get("scheduled") is not True
                   or row.get("assisted") is not False or row.get("retracted")
                   or row.get("translation_opened") or row["question"].get("guided") for row in rows)
            or any(row["stage"] >= 2 or row.get("outcome") != "correct"
                   or row.get("correct") is not True for row in rows[1:])):
        return None
    variant = miss["question"].get("variant")
    target = next((i for i, c in pool if c["kind"] == "vocab_recall" and c["variant"] == variant
                   and c["family"] == "kana_reading_recall" and c["fingerprint"] == miss["fingerprint"]
                   and not any(c.get(k) for k in ("fallback", "relaxed", "top_up", "stem_gloss", "early_rules"))), None)
    ids = [row.get("event_id") for row in rows]
    if (target is None or type(variant) is not int or variant < 0
            or not all(isinstance(e, str) and e for e in ids) or len(set(ids)) != 3):
        return None
    try:
        receipts = read(item["id"], item["revision"], ids)
        source = entered = None
        for row, event in zip(rows, ids):
            snapshot, given = receipts[event]
            q = json.loads(snapshot)
            if (not isinstance(q, dict) or not q.get("id") or q["id"] != row.get("question_id")
                    or q.get("guided") or q.get("ai_generated") or q.get("day0_practice")
                    or q.get("target_id") != item["id"] or q.get("revision") != item["revision"]
                    or q.get("ability") != "use" or q.get("family") != "word"
                    or any(q.get(k) != v for k, v in row["question"].items())):
                return None
            if row is miss:
                source, entered = q, given
        if (not source or not is_single_reading_recall(source) or source.get("selection_reason") == "kana_recovery"
                or source.get("answer") != item.get("reading") or not isinstance(entered, str)):
            return None
        table = templates if templates is not None else practice_templates(item)
        raw = table["vocab_recall"][variant]
        binding = source.get("practice_source")
        if not isinstance(binding, dict) or binding.get("template_sha256") != template_fingerprint(raw):
            return None
        judged = grade_learning_answer(source, entered)
        if judged.get("status") == "incorrect" and entered_reading_utterance(
                source, dict(judged, outcome="incorrect", answered_text=entered), standard=item["reading"]):
            return target
    except (KeyError, TypeError, ValueError, IndexError, OSError):
        return None
    return None


def segment_recall(store, source, entered):
    cid, target = source.get("target_id"), source.get("answer")
    if not isinstance(cid, str) or not cid.startswith("word:"):
        return None
    item = get_learning_item(cid)
    if not item or item.get("title") != target or item.get("reading") != target:
        return None
    try:
        templates = practice_templates(item)
        if not _eligible(item, source, entered, templates):
            return None
        pool = templates.get("vocab_usage", ())
        retired = retired_practice_variants(item, templates)
        matches = set()
        for index, raw in enumerate(pool):
            if (("vocab_usage", index) in retired or not isinstance(raw.get("practice"), dict)
                    or raw["practice"].get("task_family") != "partial_segment_completion"):
                continue
            task = build_learning_question(item, "vocab_usage", variant=index, templates=templates)
            if not assessment_decision(item, task, purpose="guided_practice", store=store)["assessment_eligible"]:
                continue
            if contrast := _contrast(task, target, entered):
                matches.add(contrast)
        return matches.pop() if len(matches) == 1 else None
    except (KeyError, TypeError, ValueError, IndexError):
        return None
