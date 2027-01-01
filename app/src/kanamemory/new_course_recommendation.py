"""A bounded look ahead for one grammar lesson in the current core stage."""
from __future__ import annotations

from .study_lines import GRAMMAR, entry_line, open_section

SECTION_WINDOW = 6
MAX_PROBES = 8
MIN_READY = 3
MAX_OPTIONAL_WORDS = 2
MAX_OPTIONAL_PROBES = 6


def background_recall(learning, source, title, missing):
    """Offer only the missing sides of a taught word. Do not expose a pending answer."""
    from .retention_session import reservation

    if not source or source.get("family") != "word" or not source.get("revision"):
        return ()
    cid = source["id"]
    item = learning.get_item(cid)
    if (not item or item.get("family") != "word" or item.get("revision") != source["revision"]
            or item.get("personal_revision") or item.get("personal_reading") or item.get("ai_generated")
            or not item.get("units") or learning.queries.pending_abilities(cid)
            or any(unit["suspended"] or reservation(learning.store, unit["unit_id"]) for unit in item["units"])):
        return ()
    if not item.get("title") or item["title"] not in title:
        return ()
    ready = {unit["ability"] for unit in item["units"] if unit["instruction_ready"]}
    fields = (("读音", "reading", "reading"), ("词义", "understanding", "meaning"))
    return tuple((label, value) for label, ability, field in fields
                 if label in missing and ability in ready and isinstance(value := item.get(field), str)
                 and value.strip() and value == source.get(field) and value not in title)


def near_frontier(overview):
    """New grammar entries from a short window before the next stage or a sound/kana barrier."""
    next_section = overview.get("next_section")
    if next_section is None:
        return
    for stage in overview.get("stages", ()):
        sections = [section for unit in stage["units"] for section in unit["sections"]]
        for i, section in enumerate(sections):
            if section["id"] == next_section["id"]:
                break
        else:
            continue
        probes = 0
        for section in sections[i:i + SECTION_WINDOW]:
            if not open_section(section):
                continue
            new = [entry for entry in section["entries"] if entry.get("state") == "new"]
            if any(entry.get("kind") == "kana" for entry in new) or section.get("line") is None:
                return
            for entry in new:
                if entry_line(entry) == GRAMMAR:
                    yield entry
                    probes += 1
                    if probes == MAX_PROBES:
                        return
        return
