"""Answer sets are keyed by the visible suffix task and the presented word or sound."""
from collections import defaultdict
from functools import lru_cache

from ..predicate_drill.forms import ALTERNATE_STEMS, Term
from ..verb_drill import paired
from ..verb_drill.bank import Bank as VerbBank
from ..verb_drill.forms import Verb, inflect
from .forms import TOPICS, pairs
from .senses import bind

KEY = "derivation_drill_v1"
DIRECTIONS = {"derive": "构词", "restore": "还原", "mixed": "双向"}

# These are alternative spellings of the requested suffix, not alternative readings.
_ENDINGS = {"easy": ("やすい", "易い"), "hard": ("にくい", "難い"),
            "ease": ("やすさ", "易さ"), "difficulty": ("にくさ", "難さ"),
            "zurai": ("づらい", "辛い"), "kata": ("方", "かた")}


class Options(paired.Options):
    topics = TOPICS
    directions = DIRECTIONS


def _spellings(item, form):
    word = form.written
    if isinstance(item, Term) and item.word in ALTERNATE_STEMS:
        source = item.word[:-1] if item.group == "i" else item.word
        if word.startswith(source):
            yield ALTERNATE_STEMS[item.word] + word[len(source):]
    if item.word == "分かる":
        for stem in ("分", "解"):
            yield word.replace("分か", stem, 1)


class Card(paired.TransformCard):
    forward = "derive"

    @property
    def label(self):
        if self.source == "derive":
            return TOPICS[self.target]
        if isinstance(self.item, Verb):
            part = "动词原形"
        else:
            part = {"i": "い形容词", "na": "な形词干", "n": "名词"}[self.item.group]
        return TOPICS[self.target] + " → " + part

    def spellings(self, pair):
        yield from super().spellings(pair)
        result = self.steps(pair)[-1]
        yield from _spellings(pair.item, result)
        if self.source != "derive":
            return
        if pair.topic in _ENDINGS:
            old, new = _ENDINGS[pair.topic]
            for text in (result.written, result.kana, *_spellings(pair.item, result)):
                yield text[:-len(old)] + new
            if pair.topic == "kata" and pair.item.kind == "suru":
                yield result.written[:-2] + "し方"
                yield result.written[:-2] + "しかた"
        if pair.topic == "mi" and pair.item.word in {"辛い", "甘い"}:
            yield result.written[:-1] + "味"


@lru_cache(maxsize=1)
def catalogue():
    verbs = VerbBank(())
    stems = defaultdict(set)
    for verb, forms in verbs.forms.items():
        stems[forms["masu"][0].kana[:-2]].add(verb)
    cards = []
    for c in paired.transformations(pairs(), Card, "restore", topic_cue=True):
        if c.script == "audio" and isinstance(c.item, Verb):
            covered = {p.item for p in c.solutions}
            if c.source == "derive":
                peers = verbs.sounds[c.given.kana]
            else:
                # Different dictionary forms can share a stem (置く／起きる).
                peers = stems[inflect(c.item, "masu").kana[:-2]]
            if peers - covered:
                continue
        cards.append(c)
    return tuple(cards)


class Bank(paired.Bank):
    catalogue = staticmethod(catalogue)
    options_type = Options

    def bound(self, solution):
        return (solution.item, solution.topic) in self.available


def installed_bank():
    from .._vocabulary_catalog import WORD_LESSONS
    return Bank(bind(pairs(), WORD_LESSONS))


def empty():
    return paired.empty(Options())


def validate(state):
    paired.validate(state, Bank, paired.check_answer)
