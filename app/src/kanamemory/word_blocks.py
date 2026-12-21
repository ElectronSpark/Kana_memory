"""Pure position-based word-block editing; callers own persistence and UI."""
from copy import deepcopy
from functools import lru_cache
import re
from unicodedata import east_asian_width, normalize


SENTENCE_END_ERROR = "sentence_end_before_remaining_blocks"


def structure_diagnostic(question, answer):
    """Diagnose a closed single-sentence arrangement, without scoring a unit.

    Only a misplaced complete sentence-ending block is currently established.
    Other orders may be legitimate Japanese and remain undecided. This reads
    immutable choices/answers, never a possibly stale on-screen block order.
    The caller owns current material eligibility and whether help was used.
    """
    practice = question.get("practice", {})
    if (question.get("input_mode") != "reorder" or not isinstance(practice, dict)
            or question.get("personal_rubric") or question.get("assessment_blocked_reason")
            or question.get("prompt_visible") is False or any(question.get(key) for key in
                ("audio_only", "audio_text", "has_hidden_transcript", "requires_audio"))
            or practice.get("schema_version") != 1 or practice.get("reviewed") is not True):
        return None
    fixed = reorder_cue_index(question)
    if practice.get("task_family") != "translation_wordbank":
        if (question.get("kind") != "grammar_reorder" or practice.get("scaffold") != "cued"
                or practice.get("task_family") not in {"sentence_reconstruction", "grammar_sentence_reorder",
                                                       "sentence_reorder"}
                or (fixed is None and not requires_all_blocks(question))):
            return None
    choices = question.get("choices")
    if not isinstance(choices, list) or not 2 <= len(choices) <= 12:
        return None

    def compact(value):
        return re.sub(r"\s+", "", normalize("NFKC", value)) if isinstance(value, str) else ""

    blocks = tuple(compact(value) for value in choices)
    canonical, entered = compact(question.get("answer")), compact(answer)
    accepted = [compact(value) for field in ("accepted_answers", "retired_ambiguous_answers")
                for value in question.get(field, ())]
    if (not canonical or not entered or entered in [canonical, *accepted]
            or any(not block for block in blocks) or len(set(blocks)) != len(blocks)
            or len(entered) > 4000 or sum(map(len, blocks)) > 4000):
        return None
    if fixed is not None:
        # New controls omit the printed block. Legacy answers may already include it.
        first = blocks[fixed]
        if not canonical.startswith(first):
            return None
        if len(entered) + len(first) == sum(map(len, blocks)):
            entered = first + entered
        if not entered.startswith(first) or entered in [canonical, *accepted]:
            return None
    # Quotes, dialogue, multiple sentences and explicit afterthought notation
    # do not support this narrowly written-sentence conclusion.
    if any(char in "「」『』（）()[]【】〈〉《》\"“”‘’…‥—.:：!?！？" for char in "".join(blocks)):
        return None
    if sum(block.count("。") for block in blocks) != 1:
        return None
    ending = next(i for i, block in enumerate(blocks) if "。" in block)
    if len(blocks[ending]) < 2 or not blocks[ending].endswith("。") or not canonical.endswith("。"):
        return None

    def unique_order(text):
        if len(text) != sum(map(len, blocks)):
            return None
        full = (1 << len(blocks)) - 1

        @lru_cache(maxsize=None)
        def visit(position, used):
            if used == full:
                return ((),) if position == len(text) else ()
            matches = []
            for i, block in enumerate(blocks):
                if not used & (1 << i) and text.startswith(block, position):
                    matches.extend((i, *tail) for tail in visit(position + len(block), used | (1 << i)))
                    if len(matches) > 1:
                        return tuple(matches[:2])
            return tuple(matches)

        orders = visit(0, 0)
        return orders[0] if len(orders) == 1 else None

    expected_order, actual_order = unique_order(canonical), unique_order(entered)
    if expected_order is None or actual_order is None or expected_order[-1] != ending:
        return None
    if actual_order[-1] != ending:
        return SENTENCE_END_ERROR
    return None


def can_undo_block(used, fixed):
    """An old draft containing just the printed prefix has no visible edit to undo."""
    return bool(used) and (len(used) != 1 or used[0] != fixed)


def _editable_order(choices, used, fixed):
    """Assign a legacy leading copy to the fixed chip on the next explicit edit.

    Never guess from text alone. If the fixed chip isn't in the draft, the
    identical first chip is a normal, movable choice in the first blank.
    """
    order = list(used)
    if (fixed is not None and fixed in order[1:] and type(order[0]) is int
            and 0 <= order[0] < len(choices) and choices[order[0]] == choices[fixed]):
        other = order.index(fixed, 1)
        order[0], order[other] = fixed, order[0]
    return order


def block_slots(choices, draft, fixed=None):
    """Return tray indices in visual order. Only interior gaps need extra draft data."""
    used = _editable_order(choices, draft.get("used", []), fixed)
    if fixed is not None and used[:1] == [fixed]:
        used = used[1:]
    size = len(choices) - int(fixed is not None)
    saved = draft.get("block_slots")
    # Compact positions stay authoritative for old drafts and other editors.
    if (isinstance(saved, list) and len(saved) == size
            and all(i is None or type(i) is int for i in saved)
            and [i for i in saved if i is not None] == used):
        return list(saved)
    return used + [None] * (size - len(used))


def proposed_blocks(choices, draft, index=None, *, fixed=None, action=None):
    """Edit by tray identity. Keep the compact grading payload in sentence order."""
    used = _editable_order(choices, draft.get("used", []), fixed)
    slots = block_slots(choices, draft, fixed)
    prefix = [fixed] if fixed is not None and used[:1] == [fixed] else []
    if action == "reset":
        if not can_undo_block(used, fixed):
            return None
        slots = []
    elif action == "return":
        if type(index) is not int or index == fixed or index not in slots:
            return None
        slots[slots.index(index)] = None
    elif action is not None:
        raise ValueError("Invalid word-block action")
    elif index is None:
        if not can_undo_block(used, fixed):
            return None
        slots[slots.index(used[-1])] = None
    else:
        if type(index) is not int or not 0 <= index < len(choices):
            raise ValueError("Invalid word-block position")
        if index == fixed or index in used or None not in slots:
            return None
        slots[slots.index(None)] = index
    placed = [i for i in slots if i is not None]
    used = prefix + placed
    parts = [choices[i] for i in used]
    result = {**deepcopy(draft), "used": used, "parts": parts, "answer": "".join(parts)}
    if slots[:len(placed)] != placed:
        result["block_slots"] = slots
    elif "block_slots" in draft:
        result["block_slots"] = []  # Explicitly clear old gaps in merge-based stores.
    return result


_REORDER_BLANK = re.compile(r"＿{2,}|_{2,}")


def slot_segments(question, slots, fixed):
    """Interleave answer positions with any punctuation printed between blanks."""
    pieces = _REORDER_BLANK.split(question["prompt"]) if fixed is not None else []
    for position in range(len(slots)):
        if pieces and pieces[position].strip():
            yield pieces[position].strip(), None
        yield "", position
    if pieces and pieces[-1].strip():
        yield pieces[-1].strip(), None


def reorder_labels(choices, labels=None):
    """Make separator chips visible, while keeping position and submitted text unchanged."""
    result = dict(labels or {})
    for part in choices:
        if isinstance(part, str) and part.isspace():
            result[part] = "〔换行〕" if "\n" in part or "\r" in part else "〔空格〕"
    return result


def reorder_cue_index(question) -> int | None:
    """Index in ``choices`` of the first block already printed in a cued reorder prompt, else None.

    Matches learning_questions.reorder_cue without mutating the question or changing grading:
    only when the text before the first blank is one of the blocks and there is one blank per
    remaining block. Duplicate block text hides only one occurrence (the first).
    """
    if not isinstance(question, dict) or question.get("input_mode") != "reorder":
        return None
    # Keep this pure editor independent of the presentation layer. A hidden
    # transcript must never determine which chip disappears from the tray.
    if question.get("prompt_visible") is False or any(
            question.get(key) for key in ("audio_only", "has_hidden_transcript", "audio_text")):
        return None
    prompt, choices = question.get("prompt"), question.get("choices")
    if not isinstance(prompt, str) or not isinstance(choices, (list, tuple)):
        return None
    blanks = _REORDER_BLANK.findall(prompt)
    head = _REORDER_BLANK.split(prompt, maxsplit=1)[0].strip() if blanks else ""
    if not head or len(blanks) != len(choices) - 1:
        return None
    for index, block in enumerate(choices):
        if block == head:
            return index
    return None


def reorder_undo_notice(question, used) -> str:
    """An old editor allowed the fixed first block to be selected in a later slot."""
    cue = reorder_cue_index(question)
    if cue is None or not isinstance(used, (tuple, list)) or cue not in used[1:]:
        return ""
    choices = question["choices"]
    if _editable_order(choices, used, cue)[0] == cue:
        # Identical chips may trade positions without changing the actual submission.
        return ""
    count = len(used) - used.index(cue, 1)
    return f"句首已固定，请撤回 {count} 块"


def requires_all_blocks(question) -> bool:
    """Recognise closed, reviewed banks with no printed first block.

    Do not infer this from the answer length. Other layouts may include spare
    choices, separators, or an alternative that uses only some of the blocks.
    """
    if isinstance(question, dict) and question.get("bridge_key") and question.get("input_mode") == "reorder":
        return True
    if (not isinstance(question, dict) or question.get("input_mode") != "reorder"
            or question.get("prompt_visible") is False or question.get("personal_rubric")
            or any(question.get(key) for key in ("audio_only", "has_hidden_transcript", "audio_text",
                                                  "requires_audio", "ai_generated"))):
        return False
    prompt, choices, meta = question.get("prompt"), question.get("choices"), question.get("practice")
    if (not isinstance(prompt, str) or not prompt.strip()
            or not isinstance(choices, (list, tuple)) or len(choices) < 2
            or not all(isinstance(c, str) and c.strip() for c in choices)
            or not isinstance(meta, dict) or meta.get("reviewed") is not True
            or meta.get("schema_version") != 1 or meta.get("scaffold") != "cued"):
        return False
    family, task = meta.get("task_family"), question.get("task")
    spans = meta.get("target_spans")
    whole_prompt = spans == [{"start": 0, "end": len(prompt), "quote": prompt}]
    blanks = _REORDER_BLANK.findall(prompt)
    if question.get("kind") == "vocab_usage":
        return whole_prompt and not blanks and family == "translation_wordbank" and not task
    if question.get("kind") != "grammar_reorder":
        return False
    sentence = family == "sentence_reconstruction"
    if sentence and whole_prompt and task == "排成一句话。" and re.fullmatch(r"例：[^\r\n_＿]+", prompt):
        return True
    if question.get("local_edit") or meta.get("coverage_scope") != "focused":
        return False
    if blanks:
        return (sentence and whole_prompt and task == "排成一句话。" and len(blanks) == len(choices)
                and not _REORDER_BLANK.sub("", prompt).strip())
    if family == "verb_group_order":
        return (whole_prompt and task == "按给定的变形归类。" and prompt == "五段 → 一段 → 不規則"
                and len(choices) == 3)
    if family == "form_reconstruction":
        return (whole_prompt and task == "依次点击词块，拼出句子。" and len(choices) == 3
                and bool(re.fullmatch(r"五段动词[一-龯ぁ-ゖ]+む去掉む，加んで。", prompt)))
    # In a translation the focus span covers a clause, not the entire prompt.
    if (not sentence or task != "按自然语序排成一句话。" or not isinstance(spans, list)
            or len(spans) != 1 or not isinstance(spans[0], dict)):
        return False
    start, end = spans[0].get("start"), spans[0].get("end")
    return (type(start) is int and type(end) is int and 0 <= start < end <= len(prompt)
            and prompt[start:end] == spans[0].get("quote") and prompt.endswith(("。", "？", "！"))
            and sum(c.endswith(("。", "？", "！")) for c in choices) == 1)


def reorder_blanks_left(question, used) -> int | None:
    """Count unfilled public slots, without inspecting an answer or assuming all tasks use every chip.

    An old draft can include the already printed chip. Its position, never
    the spelling, distinguishes it from a second movable copy. Leave older
    response-only drafts and unrelated reorder layouts to their own grader.
    """
    cue = reorder_cue_index(question)
    if not isinstance(used, (tuple, list)) or (cue is None and not requires_all_blocks(question)):
        return None
    size = len(question["choices"])
    if any(type(i) is not int or not 0 <= i < size for i in used) or len(set(used)) != len(used):
        return None
    return size - len(used) if cue is None else size - 1 - len(set(used) - {cue})


def reorder_submit_notice(question, used, *, compact=False):
    """Use the same position check for the button and a late submit event."""
    notice = reorder_undo_notice(question, used)
    if notice:
        return notice
    remaining = reorder_blanks_left(question, used)
    if not remaining:
        return ""
    return f"还差 {remaining} 块" if compact else f"提交（还差 {remaining} 块）"


def reorder_filled_prompt(question, parts, *, labels=None, used=None) -> str:
    """Prompt with chosen reorder blocks filled left-to-right into blank slots, or "" when non-cued.

    Display only. Old drafts that already started by selecting the cued first block do not
    duplicate that cue into the first blank slot; undo and draft restore stay consistent.
    """
    cue_idx = reorder_cue_index(question)
    if cue_idx is None:
        return ""
    prompt = question["prompt"]
    choices = question["choices"]
    cue = choices[cue_idx]
    label_map = labels if isinstance(labels, dict) else {}
    blanks = list(_REORDER_BLANK.finditer(prompt))
    placed = list(parts or ())
    if reorder_undo_notice(question, used):
        # Filling the new slots would silently duplicate the cue and clip the last block.
        return "原草稿 · " + "".join(label_map.get(part, part) for part in placed)
    if used is not None and cue_idx in used and placed and placed[0] == cue:
        placed = placed[1:]
    elif used is None and len(placed) > len(blanks) and placed[0] == cue:
        placed = placed[1:]
    pieces = []
    prefix = prompt[:blanks[0].start()]
    shown_cue = label_map.get(cue, cue)
    if shown_cue != cue and cue in prefix:
        prefix = prefix.replace(cue, shown_cue, 1)
    pieces.append(prefix)
    pos = blanks[0].start()
    for slot_index, match in enumerate(blanks):
        pieces.append(prompt[pos:match.start()])
        if slot_index < len(placed):
            part = placed[slot_index]
            pieces.append(label_map.get(part, part))
        else:
            pieces.append(match.group())
        pos = match.end()
    pieces.append(prompt[pos:])
    if len(placed) > len(blanks):
        extra = " ".join(label_map.get(part, part) for part in placed[len(blanks):])
        pieces.append(" " + extra)
    return "".join(pieces)


def _finite_positive(value: object) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and value == value and value not in (float("inf"), float("-inf")) and value > 0)


def block_chip_width(caption, *, font_scale: float = 1.0, font_size: float = 14.0) -> float:
    """Estimated minimum button width (dp) for one reorder word-block chip."""
    scale = float(font_scale) if _finite_positive(font_scale) else 1.0
    units = sum(1.0 if east_asian_width(c) in "WFA" else 0.6 for c in str(caption or ""))
    return max(56.0, units * font_size * (96 / 72) * max(1.0, scale) + 32.0)


def pack_block_rows(captions, *, available_width: float = 328.0, font_scale: float = 1.0,
                    font_size: float = 14.0, gap: float = 6.0) -> list[list[tuple[int, float]]]:
    """Pack reorder word-block chips into wrapped horizontal rows without changing their order.

    Returns ``[[(index, estimated_width), ...], ...]`` so callers can render multiple shuffled chips
    per row instead of one full-width button per line.
    """
    avail = float(available_width) if _finite_positive(available_width) and available_width >= 80 else 328.0
    rows: list[list[tuple[int, float]]] = []
    current: list[tuple[int, float]] = []
    used = 0.0
    for idx, caption in enumerate(captions):
        width = min(avail, block_chip_width(caption, font_scale=font_scale, font_size=font_size))
        added = width if not current else gap + width
        if current and used + added > avail:
            rows.append(current)
            current = [(idx, width)]
            used = width
        else:
            current.append((idx, width))
            used += added
    if current:
        rows.append(current)
    return rows
