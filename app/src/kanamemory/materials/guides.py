"""Validate optional, lesson-bound reading aids. No personal drafts or scheduling."""
from __future__ import annotations

from .. import material_input
from .clips import reader_speech
from .model import ReaderLine, ReaderPage, ReadingGuide


def _text(value, limit=600):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any((ord(char) < 32 and char not in "\n\r\t") or 0xD800 <= ord(char) <= 0xDFFF for char in value)):
        raise ValueError("精读文字无效。")
    return value.strip()


def _labels(values):
    if not isinstance(values, list) or len(values) > 12:
        raise ValueError("精读条目无效。")
    return tuple(_text(v, 240) for v in values)


def passage(text, *, subtitles=False):
    spans = material_input.reader_passages(text, subtitles=subtitles)
    return tuple(ReaderLine(a, b, text[a:b], reader_speech(text[a:b]), material_input.reader_terms(text[a:b]),
                            material_input.reader_units(text[a:b]), timestamp) for a, b, timestamp in spans)


def guide_for(item, lookup):
    """Skip missing optional references. Never match an excerpt by title or by an alias."""
    data = item.get("reading_guide")
    if (not isinstance(data, dict) or data.get("lesson_id") != item["id"]
            or type(data.get("schema_version")) is not int or data["schema_version"] != 1):
        raise ValueError("精读条目与课程不匹配。")
    text = _text(data.get("text"), 1600)
    transfer = _text(data.get("transfer_retest_sentence"), 1600)
    if transfer == text:
        raise ValueError("换句练习需要另一段话。")
    main, new = passage(text), passage(transfer)
    if not main or not new or max(len(main), len(new)) > 24:
        raise ValueError("精读段落长度无效。")
    related = []
    for cid in dict.fromkeys(_labels(data.get("obstacle_content_ids"))):
        row = lookup(cid)
        if row and row.get("id") == cid and cid != item["id"]:
            related.append((_text(row.get("title")), _text(row.get("meaning"), 1600)))
    return ReadingGuide(
        item["id"], _text(item.get("title")), ReaderPage(main, 0), ReaderPage(new, 0),
        _text(data.get("reading"), 3200), _text(data.get("translation"), 2400),
        _text(data.get("main_clause")), _labels(data.get("modifiers")), _labels(data.get("omitted_elements")),
        tuple(related), _text(data.get("source_attribution")), _text(data.get("license")))


def available_guides():
    from ..learning_content import guided_reading_ids, learning_item_view
    guides = []
    for cid in guided_reading_ids():
        try:
            guides.append(guide_for(learning_item_view(cid), learning_item_view))
        except ValueError:
            # An invalid supplement must not block a different lesson or the user's own reader.
            continue
    return tuple(guides)
