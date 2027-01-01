"""Pure validation of annotation spans against their original question fields."""
from collections.abc import Mapping
import re

_KANJI = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々]")
_READING = re.compile(r"[ぁ-ゖー]{1,40}")
_MAX_IDS = 60


def _checked_spans(text, spans, id_count):
    if not isinstance(text, str) or not isinstance(spans, list):
        return None
    result, cursor = [], 0
    for span in spans:
        if not isinstance(span, (list, tuple)) or len(span) != 4:
            return None
        start, end, reading, ref = span
        if (type(start) is not int or type(end) is not int or type(ref) is not int
                or not cursor <= start < end <= len(text) or not -1 <= ref < id_count
                or not isinstance(reading, str) or not _READING.fullmatch(reading)
                or not _KANJI.search(text[start:end])):
            return None
        result.append((start, end, reading, ref))
        cursor = end
    return tuple(result)


def _checked(entry, raw):
    """The entry with tuple spans bound to their raw strings; None when any part breaks the format."""
    if not isinstance(entry, Mapping) or set(entry) - {"ids", "fields", "options"}:
        return None
    ids, fields, options = entry.get("ids", []), entry.get("fields", {}), entry.get("options", {})
    if (not isinstance(ids, list) or len(ids) > _MAX_IDS or any(not isinstance(cid, str) or not cid for cid in ids)
            or not isinstance(fields, Mapping) or not isinstance(options, Mapping)):
        return None
    result = {"ids": tuple(ids), "fields": {}, "options": {}}
    for name, spans in fields.items():
        text = raw.get(name) if isinstance(name, str) else None
        spans = _checked_spans(text, spans, len(ids))
        if spans is None:
            return None
        result["fields"][name] = (text, spans)
    for text, spans in options.items():
        spans = _checked_spans(text, spans, len(ids))
        if spans is None:
            return None
        result["options"][text] = spans
    return result


def binding_issues(entry, raw):
    """Diagnose a rejected reading record without returning any question or option text."""
    if _checked(entry, raw) is not None:
        return ()
    if not isinstance(entry, Mapping) or _checked({"ids": entry.get("ids", [])}, raw) is None:
        return ("entry",)
    count = len(entry.get("ids", []))
    fields, options = entry.get("fields", {}), entry.get("options", {})
    if not isinstance(fields, Mapping) or not isinstance(options, Mapping):
        return ("entry",)
    issues = [name if name in {"task", "prompt", "hint", "answer", "feedback"} else "field"
              for name, spans in fields.items() if _checked_spans(raw.get(name), spans, count) is None]
    if any(_checked_spans(text, spans, count) is None for text, spans in options.items()):
        issues.append("options")
    return tuple(issues) or ("entry",)
