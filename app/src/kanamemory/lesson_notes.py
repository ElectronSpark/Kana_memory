"""Read-only corrections to the deduplicated supplementary notes of an exact core word."""
import re

from .card_quote_readings import QUOTE


_FIELDS = {"revision", "presentation_sha256", "original_sha256", "sections"}
# Fields added by LearningStore to a lesson view, never part of its authored text.
_STATE = {"stage", "introduction_id", "checkpoint", "exposure_group", "introduced_at_utc",
          "retrieval_at_utc", "units", "retired_abilities", "read_only", "enrolled_abilities",
          "instruction_scope"}
_INLINE_KANA = re.compile(r"[（(][^（）()]*[ぁ-ゖァ-ヺー]")


def _core_word(item, cid):
    from . import content_pack, learning_content
    from .content_library_rules import CORE_LIBRARY_ID

    if (item.get("content_id", cid) != cid or item.get("ai_generated") or item.get("dictionary_only")
            or item.get("imported") or item.get("personal_revision") or item.get("material_qualification")):
        return False
    catalogue = content_pack.effective_catalogue()
    if catalogue.extension_ids:
        if catalogue.library_of(cid) != CORE_LIBRARY_ID:
            return False
        for lib in catalogue.extension_ids:
            namespace = catalogue.payloads.get(lib, {}).get("structured_lessons_words", {})
            if cid in namespace.get("LESSONS", {}):
                return False
    # Do not accept aliases, local additions, or edits even outside the fingerprint fields.
    current = learning_content.learning_item_view(cid)
    return current is not None and {k: v for k, v in item.items() if k not in _STATE} == current


def _quotes(line):
    # Each quote is a key in notes.i.j. Freeze the entire line if a hand-written
    # reading occurs outside a quote, where changing the base could move its ruby.
    plain = QUOTE.sub("", line)
    if "「" in plain or "」" in plain or _INLINE_KANA.search(plain):
        return None
    return [(m[1], line.startswith(("（", "("), m.end())) for m in QUOTE.finditer(line)]


def _replacement(item, original, rows):
    if not isinstance(rows, list) or len(rows) != len(original):
        return None
    instruction = item.get("instruction") or {}
    seen = {str(instruction.get("summary") or item.get("meaning") or "").strip()}
    previous = {s.strip() for _, lines in original for s in lines}
    result = []
    for (label, lines), row in zip(original, rows):
        if (not isinstance(row, list) or len(row) != 2 or row[0] != label
                or not isinstance(row[1], list) or len(row[1]) != len(lines)):
            return None
        for before, after in zip(lines, row[1]):
            if not isinstance(after, str) or not after.strip() or after.strip() in seen:
                return None
            if after != before:
                quotes = _quotes(before)
                if quotes is None or quotes != _quotes(after) or after.strip() in previous:
                    return None
            seen.add(after.strip())
        result.append((label, list(row[1])))
    return result


def corrected_sections(item, original):
    """An optional plan entry applies as a unit or the page keeps its own notes."""
    cid = item.get("id")
    if (not original or item.get("family") != "word"
            or not isinstance(cid, str) or not cid.startswith("word:")):
        return original
    from .structured_lessons_words import LESSONS
    plan = LESSONS.get(cid)
    edit = plan.get("notes_errata") if isinstance(plan, dict) else None
    if not isinstance(edit, dict) or edit.keys() != _FIELDS:
        return original
    from .material_review import fingerprint, presentation_fingerprint
    if (not isinstance(edit["revision"], str) or not edit["revision"].strip()
            or edit["revision"] != item.get("revision") or not _core_word(item, cid)
            or edit["presentation_sha256"] != presentation_fingerprint(item)
            or edit["original_sha256"] != fingerprint(original)):
        return original
    return _replacement(item, original, edit["sections"]) or original
