"""Romaji in the library searches (学习库, 例句库, 词库例句): the learner never needs a Japanese input method.

Each search keeps its own substring match over its fields and also matches the query against the
romaji of readings, with the dictionary search's normalisation and aliases (word_search:
normalize_search, romanization_aliases; no second romaji table): `sensei` finds 先生（せんせい）,
`koohii` and `kohi` find コーヒー. Substring, as for the other fields. A query without a Latin
letter is never compared with romaji, and kana searches fold script and width like the dictionary.
A lesson's title counts too: each run of two or more kana in it is compared as a reading is, so a
grammar lesson whose form is only in its title (「い形容词：かった／くなかった」) is found by `katta`.
The aliases are computed once per reading (romaji_of's cache), not once per row per query, and the
kana runs once per title (title_kana_runs' cache).
The 学习库's lesson match (LessonQuery) serves its open tab and its counts of the other tabs alike.
Pure: no Toga, no learner database.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from functools import lru_cache
import unicodedata

from .word_search import normalize_search, romanization_aliases

READING_FIELDS = ("reading", "accepted_readings", "alternative_readings")


@lru_cache(maxsize=65536)
def romaji_of(reading: str) -> str:
    """The romaji aliases of one reading, one per line (a needle never holds a line break)."""
    return "\n".join(sorted(romanization_aliases(reading))) if reading else ""


def romaji_needle(query) -> str:
    """The query as it is compared with romaji, or "" when it holds no Latin letter."""
    needle = normalize_search(str(query or ""))
    return needle if any("a" <= char <= "z" for char in needle) and "\n" not in needle else ""


# Fold only halfwidth kana and voice marks. Other symbols still split runs.
_TITLE_KANA = {i: unicodedata.normalize("NFKC", chr(i)) for i in range(0xFF66, 0xFFA0)}
_TITLE_KANA.update({0x309B: chr(0x3099), 0x309C: chr(0x309A)})


def _is_kana(char: str) -> bool:
    """Hiragana ぁ–ゖ, katakana ァ–ヺ, and the long-vowel mark, which belongs to a run (コーヒー)."""
    return "ぁ" <= char <= "ゖ" or "ァ" <= char <= "ヺ" or char == "ー"


@lru_cache(maxsize=65536)
def title_kana_runs(title: str) -> tuple[str, ...]:
    """Each run of two or more kana in a title, once, in order; a single kana between other characters is no run."""
    runs, current = [], []
    for char in unicodedata.normalize("NFC", (title or "").translate(_TITLE_KANA)) + " ":
        if _is_kana(char):
            current.append(char)
            continue
        if len(current) >= 2:
            runs.append("".join(current))
        current = []
    return tuple(dict.fromkeys(runs))


def readings_of(row: Mapping | None) -> list[str]:
    """The readings a romaji query is compared with: a lesson's or word's reading, its accepted and
    alternative readings, and the kana runs of its title (title_kana_runs), when the row has them."""
    found = []
    for field in READING_FIELDS:
        value = (row or {}).get(field)
        for text in ([value] if isinstance(value, str) else value if isinstance(value, (list, tuple)) else ()):
            if isinstance(text, str) and text and text not in found:
                found.append(text)
    title = (row or {}).get("title")
    if isinstance(title, str):
        found.extend(run for run in title_kana_runs(title) if run not in found)
    return found


_DOUBLES = dict(zip("āīūēō", ("aa", "ii", "uu", "ee", "oo")))


def _mixed_length_match(needle: str, aliases: str) -> bool:
    # A macron in a reading consumes its own character or its doubled spelling.
    # Only the marked alias can contribute. Never join two aliases or expand a short vowel.
    for marked in aliases.splitlines():
        if sum(c in _DOUBLES for c in marked) < 2:
            continue
        for start in range(len(marked)):
            pos = 0
            for index in range(start, len(marked)):
                char = marked[index]
                if needle[pos] == char:
                    pos += 1
                elif char in _DOUBLES and needle.startswith(_DOUBLES[char], pos):
                    pos += 2
                else:
                    break
                if pos == len(needle):
                    return True
    return False


def romaji_matches(needle: str, readings: Iterable[str]) -> bool:
    """True when ``needle`` (romaji_needle) is part of the romaji of one of ``readings``."""
    if not needle:
        return False
    mixed = any(c in needle for c in _DOUBLES) and any(v in needle for v in _DOUBLES.values())
    for reading in readings:
        if isinstance(reading, str) and reading:
            aliases = romaji_of(reading)
            if needle in aliases or (mixed and _mixed_length_match(needle, aliases)):
                return True
    return False


# The 学习库 tabs that list lessons (假名 has its own page), in the order of the tab buttons.
LIBRARY_TABS = {"word": "单词", "grammar": "语法", "pronunciation": "读音规则"}
LESSON_SEARCH_FIELDS = ("title", "reading", "meaning", "category")


def library_tab_of(item: Mapping) -> str | None:
    """The 学习库 tab that lists a lesson: 读音规则 for the pronunciation domain, else its family's tab."""
    if item.get("domain") == "pronunciation":
        return "pronunciation"
    family = item.get("family")
    return family if family in LIBRARY_TABS and family != "pronunciation" else None


def items_by_tab(items: Iterable[Mapping]) -> dict[str, list]:
    """``items`` split by library_tab_of, each tab in the given order; every tab is present."""
    tabs = {tab: [] for tab in LIBRARY_TABS}
    for item in items:
        tab = library_tab_of(item)
        if tab is not None:
            tabs[tab].append(item)
    return tabs


PICKER_FIELDS = ("title", "meaning", "reading")


class LessonQuery:
    """One 学习库 search: a substring of form, reading, Chinese meaning or topic, or of a reading's romaji.

    One rule for the open tab and for the counts of the other tabs (学习库).
    An empty query matches every lesson.
    """

    def __init__(self, query, *, fields=LESSON_SEARCH_FIELDS):
        self.text = str(query or "")
        self.fields = fields
        self.needle = normalize_search(self.text)
        self.romaji = romaji_needle(self.text)
        self.kana = bool(self.needle) and all(map(_is_kana, self.needle))

    def __bool__(self):
        return bool(self.needle)

    def matches(self, item: Mapping) -> bool:
        if not self.needle:
            return True
        if any(self.needle in normalize_search(str(item.get(key, ""))) for key in self.fields):
            return True
        if self.kana:
            return any(self.needle in normalize_search(r) for r in readings_of(item))
        if self.romaji:
            return romaji_matches(self.romaji, readings_of(item))
        return False
