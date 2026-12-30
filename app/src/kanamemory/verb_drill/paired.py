"""Shared filtering, counters and saved-round checks for bidirectional word exercises."""
from collections import defaultdict
from dataclasses import asdict, dataclass, replace

from ..spelling_input import MODES
from . import session
from .bank import MEDIA
from .forms import Form, normalize

COUNTS = (5, 10, 20)


@dataclass(frozen=True)
class Options:
    topic: str = "all"
    direction: str = "mixed"
    medium: str = "text"
    count: int = 10

    @property
    def available_directions(self):
        return self.directions

    @property
    def available_media(self):
        return MEDIA

    def __post_init__(self):
        if (self.topic not in ("all", *self.topics) or self.direction not in tuple(self.directions)
                or self.medium not in tuple(MEDIA) or type(self.count) is not int or self.count not in COUNTS):
            raise ValueError("专项练习设置无效。")


class WholeCard:
    blank = "whole"
    left = right = hint = ""
    allow_hint = False

    @property
    def item(self):
        return self.solutions[0].item

    @property
    def rule(self):
        return self.source + "." + self.target

    @property
    def prompt(self):
        return "" if self.script == "audio" else self.given.written


@dataclass(frozen=True, slots=True)
class TransformCard(WholeCard):
    key: str
    source: str
    script: str
    target: str
    given: Form
    solutions: tuple
    other_topics: tuple[str, ...] = ()

    @property
    def shared(self):
        return any(p.item != self.item for p in self.solutions)

    @property
    def audio_prompt(self):
        return self.given.kana

    def steps(self, pair):
        return pair.path if self.source == self.forward else pair.path[::-1]

    @property
    def slots(self):
        return tuple(dict.fromkeys(self.steps(p)[-1].kana for p in self.solutions))

    @property
    def answer(self):
        return self.slots[0]

    @property
    def reason(self):
        return self.given.kana + " → " + "／".join(self.slots)

    def spellings(self, pair):
        result = self.steps(pair)[-1]
        yield result.kana
        yield result.written

    def match(self, value):
        text = normalize(value).replace(" ", "")
        return next((p for p in self.solutions if text in self.spellings(p)), None)

    def grade(self, value):
        return "correct" if self.match(value) else "wrong"


def transformations(pairs, card_type, reverse, *, reverse_only=(), topic_cue=False):
    """Group by observable prompt. Keep the older contraction keys stable."""
    groups = defaultdict(list)
    for pair in pairs:
        for direction in (reverse, card_type.forward):
            if pair.topic in reverse_only and direction != reverse:
                continue
            cue = pair.path[-1] if direction == reverse else pair.path[0]
            scope = (pair.topic,) if topic_cue else ()
            for script in ("ruby", "audio"):
                surface = cue.written if script == "ruby" else ""
                groups[direction, script, surface, cue.kana, *scope].append(pair)
    for key, group in groups.items():
        direction, script = key[:2]
        cue = group[0].path[-1] if direction == reverse else group[0].path[0]
        topics = tuple(dict.fromkeys(p.topic for p in group))
        yield card_type("|".join(key), direction, script, topics[0], cue, tuple(group), topics[1:])


def check_answer(card, r):
    if len(r["results"]) > r["pos"] and r["results"][-1] == "correct" and not card.match(r["entered"]):
        raise ValueError


class Bank:
    """An installed item makes a cue playable. Filtering must not remove alternative answers."""
    def __init__(self, items=None):
        self.available = None if items is None else frozenset(items)

    def bound(self, solution):
        return solution.item in self.available

    def cards(self, o):
        for c in self.catalogue():
            if o.direction != "mixed" and c.source != o.direction:
                continue
            if o.medium != "mixed" and (c.script == "audio") != (o.medium == "audio"):
                continue
            if o.topic != "all" and c.target != o.topic:
                if o.topic not in c.other_topics:
                    continue
                c = replace(c, target=o.topic)
            if self.available is None or any(self.bound(s) for s in c.solutions):
                yield c

    def resume_index(self, r):
        return {c.key: c for c in self.cards(self.options_type(**r["options"]))}


def empty(options):
    return dict(session.empty(), options=asdict(options))


def totals(counts, options_type):
    result = {(topic, direction): [0, 0] for topic in options_type.topics
              for direction in options_type.directions if direction != "mixed"}
    for key, count in counts.items():
        direction, rule, blank, cue, aid, mode, outcome = key.split("|")
        name, topic = rule.split(".")
        if (name != direction or (topic, direction) not in result or blank != "whole" or mode not in MODES
                or (cue, aid) not in (("ruby", "normal"), ("audio", "normal"), ("text", "hint"))
                or outcome not in ("correct", "wrong", "unknown")):
            raise ValueError("专项统计无效。")
        if aid == "normal":
            row = result[topic, direction]
            row[0] += count if outcome == "correct" else 0
            row[1] += count
    return result


def validate(state, bank_type, check_card=None):
    """Do not require the current device to have the same installed content as a backup."""
    try:
        r = state["round"]
        if r is not None and r["version"] != session.REVISION:
            raise ValueError
        session.validate(state, bank_type.options_type)
        totals(state["counts"], bank_type.options_type)
        if r is None:
            return
        cards = session.resolve(r, bank_type().resume_index(r))
        if r["hint"] or len({session.signature(c) for c in cards}) != len(cards):
            raise ValueError
        if r["pos"] == len(cards):
            return
        c = cards[r["pos"]]
        if c.script != "audio" and (r["heard"] or r["text"] or r["replays"]):
            raise ValueError
        if check_card:
            check_card(c, r)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("专项练习记录无效。") from None
