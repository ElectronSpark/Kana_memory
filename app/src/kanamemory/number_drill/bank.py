"""Bidirectional cards and validated, local progress for number practice."""
from dataclasses import asdict, dataclass
from unicodedata import normalize as unicode_normalize

from ..spelling_input import MODES
from ..verb_drill import session
from ..verb_drill.forms import Form, normalize
from .readings import GROUPS, UNITS, Quantity, quantities

KEY = "number_drill_v1"
DIRECTIONS = {"read": "看数写假名", "hear": "听音填数", "mixed": "双向"}
COUNTS = (5, 10, 20, 30)


@dataclass(frozen=True)
class Options:
    groups: tuple = tuple(GROUPS)
    direction: str = "mixed"
    count: int = 10

    def __post_init__(self):
        if (not isinstance(self.groups, (tuple, list)) or not 0 < len(self.groups) <= len(GROUPS)
                or any(not isinstance(g, str) or g not in GROUPS for g in self.groups)
                or len(set(self.groups)) != len(self.groups) or not isinstance(self.direction, str)
                or self.direction not in DIRECTIONS or type(self.count) is not int or self.count not in COUNTS):
            raise ValueError("数字专项设置无效。")
        object.__setattr__(self, "groups", tuple(self.groups))


@dataclass(frozen=True)
class Card:
    item: Quantity
    script: str
    variant: int = 0
    source = "quantity"
    blank = "whole"
    hint = left = right = ""
    shared = False
    allow_hint = False

    @property
    def key(self):
        return f"{self.rule}|{self.item.value}|{self.script}|{self.variant}"

    @property
    def rule(self):
        return self.item.unit

    @property
    def target(self):
        return self.item.group

    @property
    def given(self):
        return Form("", "", self.item.readings[self.variant], "", self.item.written)

    @property
    def prompt(self):
        return self.item.written if self.script != "audio" else ""

    @property
    def label(self):
        _, unit, kind = UNITS[self.rule]
        if self.script != "audio":
            return kind + " · 写假名"
        if self.rule == "time":
            return "时刻 · 填时和分"
        if self.rule == "native":
            return kind + " · 填数字"
        return kind + (" · " + unit if unit else "") + " · 填数字"

    @property
    def slots(self):
        return (str(self.item.value),) if self.script == "audio" else self.item.readings

    @property
    def answer(self):
        return self.slots[0]

    @property
    def reason(self):
        return UNITS[self.rule][2] + " · " + self.item.written + " → " + self.given.kana

    def grade(self, text):
        if self.script == "audio":
            value = unicode_normalize("NFKC", text).strip()
            if not value.isascii() or not value.isdecimal() or len(value) > self.width:
                return "wrong"
            return "correct" if int(value) == self.item.value else "wrong"
        return "correct" if normalize(text).replace(" ", "") in self.item.readings else "wrong"

    @property
    def width(self):
        # Bound by the whole category, never by the hidden answer.
        return 4 if self.rule == "time" else 5 if self.rule == "number" else 2

    def can_submit_digits(self, value):
        if self.rule != "time":
            return bool(value)
        return (len(value) in (3, 4) and value.isascii() and value.isdecimal()
                and 1 <= int(value[:-2]) <= 12 and int(value[-2:]) < 60)


class Bank:
    def __init__(self):
        self.items = tuple(quantities())

    def cards(self, options):
        for item in self.items:
            if item.group not in options.groups:
                continue
            if options.direction != "hear":
                yield Card(item, "plain")
            if options.direction != "read":
                for i in range(len(item.readings)):
                    yield Card(item, "audio", i)

    def resume_index(self, saved):
        return {c.key: c for c in self.cards(Options(**saved["options"]))}


def empty():
    return dict(session.empty(), options=asdict(Options()))


def unit_results(counts):
    """Keep fallback listening with visible kana separate from unaided answers."""
    # Independent correct answers, submitted answers and reveals.
    result = {unit: [0, 0, 0] for unit in UNITS}
    for key, n in counts.items():
        source, unit, blank, cue, aid, mode, outcome = key.split("|")
        if (source != "quantity" or unit not in UNITS or blank != "whole" or mode not in MODES
                or (cue, aid) not in (("plain", "normal"), ("audio", "normal"), ("text", "hint"))
                or outcome not in ("correct", "wrong", "unknown")):
            raise ValueError("无效的数字练习统计。")
        if aid == "normal":
            row = result[unit]
            row[0] += n if outcome == "correct" else 0
            row[2 if outcome == "unknown" else 1] += n
    return result


def group_results(units):
    result = {group: [0, 0, 0] for group in GROUPS}
    for unit, values in units.items():
        row = result[UNITS[unit][0]]
        for i, value in enumerate(values):
            row[i] += value
    return result


def totals(counts):
    """Compatibility: historical total includes independent reveals."""
    result = {group: [correct, answered + viewed]
              for group, (correct, answered, viewed) in group_results(unit_results(counts)).items()}
    return result


def validate(state):
    try:
        r = state["round"]
        if r is not None and r["version"] != session.REVISION:
            raise ValueError
        session.validate(state, Options)
        totals(state["counts"])
        if r is None:
            return
        cards = session.resolve(r, Bank().resume_index(r))
        if len({c.item for c in cards}) != len(cards) or r["hint"]:
            raise ValueError
        if r["pos"] == len(cards):
            return
        current = cards[r["pos"]]
        if current.script == "audio":
            for s in (r["draft"], r["entered"]):
                if s and (not s.isascii() or not s.isdecimal() or len(s) > current.width):
                    raise ValueError
        elif r["heard"] or r["text"] or r["replays"]:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("数字专项记录无效。") from None
