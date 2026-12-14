"""A bounded look ahead for one grammar lesson in the current core stage."""
from __future__ import annotations

from .study_lines import GRAMMAR, entry_line, open_section

SECTION_WINDOW = 6
MAX_PROBES = 8
MIN_READY = 3
MAX_OPTIONAL_WORDS = 2
MAX_OPTIONAL_PROBES = 6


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
