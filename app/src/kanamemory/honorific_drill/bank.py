"""Keep the honorific family visible. Never remove a solution just because its lesson is absent."""
from functools import lru_cache

from ..verb_drill import paired
from ..verb_drill.bank import Bank as VerbBank
from ..verb_drill.lexicon import installed
from .forms import TOPICS, pairs

KEY = "honorific_drill_v1"
DIRECTIONS = {"convert": "转敬语", "restore": "还原", "mixed": "双向"}


class Options(paired.Options):
    topics = TOPICS
    directions = DIRECTIONS


# Only complete, reviewed spelling substitutions. No general prefix stripping.
_SPELLINGS = {
    "ご存じ": ("ご存知", "御存じ", "御存知"), "おいで": ("お出で",),
    "おっしゃい": ("仰い",), "いただき": ("頂き", "戴き"), "ください": ("下さい",),
    "いたし": ("致し",), "お目にかかり": ("お目に掛かり",), "お目にかけ": ("お目に掛け",),
    "もら": ("貰",), "くれ": ("呉れ",), "あげ": ("上げ",),
}


class Card(paired.TransformCard):
    forward = "convert"

    @property
    def label(self):
        family = TOPICS[self.target]
        if self.source == "restore":
            return family + " → 普通体"
        if self.item.word == "知る" and self.target == "respect":
            return family + " · です系"
        return family + " · ます系"

    def spellings(self, pair):
        yield from super().spellings(pair)
        result = self.steps(pair)[-1]
        word = result.written
        if self.source == "restore" and pair.item.word == "いる":
            yield "居" + word[1:]
        for start, variants in _SPELLINGS.items():
            if word.startswith(start) or (pair.topic == "benefit" and start in ("いただき", "ください", "もら", "くれ")
                                          and start in word):
                for alt in variants:
                    yield word.replace(start, alt, 1)
        if (pair.topic == "suru" or word.startswith("お伺い")) and "いたし" in word:
            yield word.replace("いたし", "致し")
            yield "御" + word[1:].replace("いたし", "致し")
        if self.source == "convert" and (pair.topic in ("naru", "suru") or word.startswith(("ご覧", "お召し"))):
            yield "御" + word[1:]


@lru_cache(maxsize=1)
def catalogue():
    sounds = VerbBank(()).sounds
    result = []
    for c in paired.transformations(pairs(), Card, "restore", topic_cue=True):
        if c.script == "audio" and c.source == "convert" and c.target != "benefit":
            # A sound with an unmodelled peer cannot safely be used to test form selection.
            covered = {p.item.word for p in c.solutions}
            if "いる" in covered:
                covered.add("居る")
            # 要った also sounds like 行った／言った, but has no personal special-verb
            # counterpart. It still blocks the unrestricted ます conversion.
            if c.target in ("respect", "humble", "formal") and {"行く", "言う"} <= covered:
                covered.add("要る")
            if any(peer.word not in covered for peer in sounds[c.given.kana]):
                continue
        result.append(c)
    return tuple(result)


class Bank(paired.Bank):
    catalogue = staticmethod(catalogue)
    options_type = Options


def installed_bank():
    return Bank(installed())


def empty():
    return paired.empty(Options())


def validate(state):
    paired.validate(state, Bank, paired.check_answer)
