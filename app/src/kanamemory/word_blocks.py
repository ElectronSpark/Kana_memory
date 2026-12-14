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
            or practice.get("task_family") != "translation_wordbank"
            or practice.get("schema_version") != 1 or practice.get("reviewed") is not True):
        return None
    choices = question.get("choices")
    if not isinstance(choices, list) or not 2 <= len(choices) <= 12:
        return None

    def compact(value):
        return re.sub(r"\s+", "", normalize("NFKC", value)) if isinstance(value, str) else ""

    blocks = tuple(compact(value) for value in choices)
    canonical, entered = compact(question.get("answer")), compact(answer)
    accepted = [compact(value) for value in question.get("accepted_answers", ())]
    if (not canonical or not entered or entered in [canonical, *accepted]
            or any(not block for block in blocks) or len(set(blocks)) != len(blocks)
            or len(entered) > 4000 or sum(map(len, blocks)) > 4000):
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


def proposed_blocks(choices, draft, index=None):
    """Return a detached draft, or None for a repeated/empty edit.

    Duplicate text is legal: choices are distinguished by position. Persist the
    proposal before replacing the active draft; a failed save leaves it retryable.
    """
    used = list(draft.get("used", []))
    if index is None:
        if not used:
            return None
        used.pop()
    else:
        if type(index) is not int or not 0 <= index < len(choices):
            raise ValueError("Invalid word-block position")
        if index in used:
            return None
        used.append(index)
    parts = [choices[i] for i in used]
    return {**deepcopy(draft), "used": used, "parts": parts, "answer": "".join(parts)}


_REORDER_BLANK = re.compile(r"＿{2,}|_{2,}")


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


def reorder_blanks_left(question, used) -> int | None:
    """Count unfilled public slots, without inspecting an answer or assuming all tasks use every chip.

    An old draft can include the already printed chip. Its position, never
    the spelling, distinguishes it from a second movable copy. Leave older
    response-only drafts and unrelated reorder layouts to their own grader.
    """
    cue = reorder_cue_index(question)
    if cue is None or not isinstance(used, (tuple, list)):
        return None
    size = len(question["choices"])
    if any(type(i) is not int or not 0 <= i < size for i in used) or len(set(used)) != len(used):
        return None
    return size - 1 - len(set(used) - {cue})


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
    if used is not None and used and used[0] == cue_idx and placed:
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
