"""Index all interpretations before applying practice filters. No suffix guessing."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from random import Random

from ..predicate_drill.forms import TERMS, Term, bind
from ..verb_drill import paired
from ..verb_drill.bank import MEDIA as MEDIA, Bank as VerbBank
from ..verb_drill.forms import Form, Verb, normalize
from ..verb_drill.lexicon import installed, paradigms
from .forms import PREDICATES, TAGS, TARGETS, TOPICS, VERBS, chains, interpretations, labels

DIRECTIONS = {"build": "构形", "split": "拆解", "mixed": "双向"}
COUNTS = paired.COUNTS


class Options(paired.Options):
    topics = TOPICS
    directions = DIRECTIONS


def encode(word, tags):
    return word + "|" + ".".join(k for k in TAGS if k in tags)


def decode(value):
    if not value:
        return "", ()
    word, sep, tags = value.partition("|")
    parts = tuple(tags.split(".")) if tags else ()
    if not sep or len(parts) != len(set(parts)) or any(k not in TAGS for k in parts):
        raise ValueError("无法识别拆解。")
    return word, parts


@dataclass(frozen=True, slots=True)
class Solution:
    item: Verb | Term
    tags: tuple
    form: Form

    @property
    def code(self):
        return encode(self.item.word, self.tags)

    @property
    def description(self):
        return self.item.word + " ＋ " + labels(self.tags)


@dataclass(frozen=True, slots=True)
class Card(paired.WholeCard):
    key: str
    source: str
    script: str
    target: str
    given: Form
    solutions: tuple[Solution, ...]
    other_topics: tuple[str, ...] = ()

    @property
    def shared(self):
        return self.source == "split" and len(self.solutions) > 1

    @property
    def label(self):
        if self.source == "split":
            return "选原形和变化 · 任一拆法"
        return labels(self.solutions[0].tags, TARGETS)

    @property
    def slots(self):
        return tuple(dict.fromkeys(s.form.kana for s in self.solutions))

    @property
    def answer(self):
        first = self.solutions[0]
        return first.code if self.source == "split" else first.form.kana

    @property
    def reason(self):
        first = self.solutions[0]
        return f"{first.item.word} → {first.form.written}"

    def match(self, value):
        if self.source == "split":
            try:
                code = encode(*decode(value))
            except ValueError:
                return None
            return next((s for s in self.solutions if code == s.code), None)
        value = normalize(value).replace(" ", "")
        return next((s for s in self.solutions if value in (s.form.written, s.form.kana)), None)

    def grade(self, value):
        return "correct" if self.match(value) else "wrong"

    def roots(self):
        # Stable alternatives across redraw, retry and process restart.
        roots = list(dict.fromkeys(s.item.word for s in self.solutions))
        pool = VERBS if isinstance(self.item, Verb) else PREDICATES
        rng = Random(self.key)
        candidates = sorted(pool.difference(roots))
        rng.shuffle(candidates)
        candidates.sort(key=lambda w: w[-1] != self.item.word[-1])
        roots.extend(candidates[:max(0, 3 - len(roots))])
        rng.shuffle(roots)
        return tuple(roots)


def _build_card(group, script):
    row = group[0]
    item = row.item
    cue = item.kana if script == "audio" else item.word
    key = f"build|{script}|{cue}|" + ".".join(row.tags)
    solutions = tuple(Solution(c.item, c.tags, f) for c in group for f in c.forms)
    given = Form("", "", item.kana, "", item.word)
    return Card(key, "build", script, row.topic, given, solutions)


def _split_cards(rows, script):
    index = defaultdict(dict)
    topics = defaultdict(dict)
    for row in rows:
        for f in row.forms:
            cue = f.kana if script == "audio" else f.written + "|" + f.kana
            topics[cue][row.topic] = None
            for tags in interpretations(row, f):
                index[cue].setdefault((row.item, tags), Solution(row.item, tags, f))
    for cue, answers in index.items():
        solutions = tuple(answers.values())
        first, *rest = topics[cue]
        yield Card(f"split|{script}|{cue}", "split", script, first, solutions[0].form, solutions, tuple(rest))


@lru_cache(maxsize=1)
def catalogue():
    """Pure reviewed vocabulary. Even an uninstalled peer can disambiguate a sound."""
    verbs = tuple(v for v in paradigms() if v.word in VERBS)
    terms = tuple(t for t in TERMS if t.word in PREDICATES)
    rows = tuple(c for item in (*verbs, *terms) for c in chains(item))
    spoken = defaultdict(list)
    for c in rows:
        spoken[c.item.kana, c.tags].append(c)
    sounds = VerbBank(()).sounds
    cards = [_build_card((row,), "ruby") for row in rows]
    for (kana, _), group in spoken.items():
        if isinstance(group[0].item, Verb) and sounds[kana] - {c.item for c in group}:
            continue
        if len({frozenset(f.kana for f in c.forms) for c in group}) == 1:
            cards.append(_build_card(group, "audio"))
    for script in ("ruby", "audio"):
        cards.extend(_split_cards(rows, script))
    return tuple(cards)


def installed_bank():
    from .._vocabulary_catalog import WORD_LESSONS
    return Bank((*installed(), *bind(WORD_LESSONS)))


class Bank(paired.Bank):
    catalogue = staticmethod(catalogue)
    options_type = Options
