"""Index the full answer set for each visible or audible cue before lesson filtering."""
from functools import lru_cache

from ..predicate_drill.forms import ALTERNATE_STEMS, bind
from ..verb_drill import paired
from ..verb_drill.lexicon import installed
from .forms import TOPICS, pairs

KEY = "contraction_drill_v1"
DIRECTIONS = {"shorten": "缩约", "expand": "还原", "mixed": "双向"}


class Options(paired.Options):
    topics = TOPICS
    directions = DIRECTIONS

    @property
    def available_directions(self):
        return {"expand": "只练还原"} if self.topic == "rough" else self.directions

    def __post_init__(self):
        super().__post_init__()
        if self.topic == "rough":
            object.__setattr__(self, "direction", "expand")


class Card(paired.TransformCard):
    forward = "shorten"

    @property
    def label(self):
        chain = self.target == "chain"
        if self.source == "shorten":
            task = "连续缩约" if chain else "缩成口语"
            if any(p.omitted for p in self.solutions):
                return task + " · 义务句尾可省"
            if self.target == "finish":
                return task + " · ちゃう／じゃう"
            return task + " · 礼貌度不变"
        if self.solutions[0].omitted:
            return ("全部还原" if chain else "还原") + " · 补全义务（普通体）"
        return "全部还原" if chain else "还原完整形"

    def spellings(self, pair):
        result = self.steps(pair)[-1]
        yield from super().spellings(pair)
        if self.source == "expand":
            yield from pair.aliases
        alt = ALTERNATE_STEMS.get(pair.item.word)
        if alt and result.written.startswith(pair.item.word):
            stem = pair.item.word.removesuffix("い") if pair.topic == "rough" else pair.item.word
            yield alt + result.written[len(stem):]
        if "だめ" in result.kana:
            yield result.written.replace("だめ", "駄目")
            yield result.kana.replace("だめ", "駄目")
        if pair.item.word == "うまい" and self.source == "expand":
            yield from ("美味い", "旨い", "巧い")


@lru_cache(maxsize=1)
def catalogue():
    return tuple(paired.transformations(pairs(), Card, "expand", reverse_only={"rough"}))


class Bank(paired.Bank):
    catalogue = staticmethod(catalogue)
    options_type = Options


def installed_bank():
    from .._vocabulary_catalog import WORD_LESSONS
    return Bank((*installed(), *bind(WORD_LESSONS)))


def empty():
    return paired.empty(Options())


def validate(state):
    paired.validate(state, Bank, paired.check_answer)
