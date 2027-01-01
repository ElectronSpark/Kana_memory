"""Group by the cue that is actually shown or spoken, including the requested side."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from ..verb_drill import paired
from ..verb_drill.bank import MEDIA
from ..verb_drill.forms import Form
from .forms import TOPICS, bind, readings

KEY = "compound_drill_v1"
DIRECTIONS = {"read": "看词读音", "join": "合读", "restore": "还原", "mixed": "混合出题"}
# Hearing the whole word alone could invite another analysis (e.g. 括弧 vs 格好)
# or conceal the orthographic distinction between じ/ぢ and ず/づ.
_TEXT_RESTORE = frozenset(("かっこ", "かっこう", "きって", "はなぢ", "みかづき"))


class Options(paired.Options):
    topics = TOPICS
    directions = DIRECTIONS

    @property
    def available_media(self):
        return {"text": "文字"} if self.direction == "read" else MEDIA

    def __post_init__(self):
        super().__post_init__()
        if self.direction == "read":
            object.__setattr__(self, "medium", "text")


@dataclass(frozen=True, slots=True)
class Card(paired.TransformCard):
    side: str = ""

    @property
    def label(self):
        if self.source == "restore":
            return "还原前项 · 假名" if self.side == "left" else "还原后项 · 假名"
        return "整词假名" if self.source == "read" else "合读 · 整词假名"

    @property
    def audio_prompt(self):
        return self.given.kana.replace("＋", "、")

    @property
    def reason(self):
        return (self.prompt or self.given.kana) + " · " + self.label + " → " + "／".join(self.slots)

    def steps(self, row):
        kana = row.kana
        if self.source == "restore":
            kana = row.before[0 if self.side == "left" else 1]
        return self.given, Form("", "", kana, "", kana)

    def spellings(self, row):
        # Copying the kanji would not demonstrate knowledge of the reading.
        yield self.steps(row)[-1].kana


def _prompts(row):
    yield "read", ""
    if row.parts:
        yield "join", ""
        for index in row.changes() or (1,):
            yield "restore", ("left", "right")[index]


def build_cards(rows):
    groups = defaultdict(list)
    for row in rows:
        for source, side in _prompts(row):
            cue = row.cue(source)
            groups[source, "ruby", side, cue.written, cue.kana].append(row)
            if source != "read" and not (source == "restore" and cue.kana in _TEXT_RESTORE):
                groups[source, "audio", side, "", cue.kana].append(row)
    for key, group in groups.items():
        source, script, side = key[:3]
        topics = tuple(dict.fromkeys(p.topic for p in group))
        yield Card("|".join(key), source, script, topics[0], group[0].cue(source), tuple(group), topics[1:], side)


@lru_cache(maxsize=1)
def catalogue():
    return tuple(build_cards(readings()))


class Bank(paired.Bank):
    catalogue = staticmethod(catalogue)
    options_type = Options


def installed_bank():
    from .._vocabulary_catalog import WORD_LESSONS
    from ..pronunciation_curriculum import pronunciation_items
    return Bank(bind(WORD_LESSONS, pronunciation_items()))


def empty():
    return paired.empty(Options())


def validate(state):
    paired.validate(state, Bank, paired.check_answer)
