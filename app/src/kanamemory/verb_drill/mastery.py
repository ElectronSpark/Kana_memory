"""Shared drill evidence with study days, independent of course cards and free text."""
from dataclasses import asdict, dataclass, replace

from ..spelling_input import KEYBOARD, MODES
from .cue import visible_category

KEY = "forms_evidence_v1"
RECENT = 36
INTERVALS = (1, 3, 7, 14, 30)
SOUND_CHANGES = {"te", "ta", "tara", "tari", "iru", "shimau", "oku", "miru", "iku", "kuru", "aru"}


def family(card):
    c = getattr(card, "card", card)
    if c.shared:
        return "shared"
    row = getattr(c.item, "family", c.rule)
    if row == "exception":
        return c.item.word
    if c.source in ("build", "split") and hasattr(c.solutions[0], "tags"):
        return row + "." + ".".join(c.solutions[0].tags)
    if c.target in SOUND_CHANGES and getattr(c.item, "kind", "") == "godan":
        for group in ("むぶぬ", "うつる"):
            if row in group:
                return group
    return row


def skill(card, section="verb"):
    c = getattr(card, "card", card)
    return "|".join((getattr(card, "section", section), c.source, c.target, family(card),
                     "audio" if c.script == "audio" else "text"))


def word(card):
    item = card.item
    if hasattr(item, "unit"):
        return f"{item.unit}.{item.value}"
    return str(getattr(item, "kana", item))[:128]


def independent_input(card, r):
    return (r["mode"] == KEYBOARD and not r["hint"] and not r["text"] and r["replays"] <= 1
            and not card.shared and getattr(card, "card", card).source != "split"
            and not getattr(card, "connector_choices", ()))


@dataclass(frozen=True)
class Evidence:
    day: int = 0
    attempts: int = 0
    helped: int = 0
    independent: int = 0
    repeats: int = 0
    errors: int = 0
    last_error: str = ""
    last: str = ""
    proof: str = ""
    proof_day: int = 0
    transfers: int = 0
    mode: str = KEYBOARD
    category: bool = False
    hint: bool = False
    fallback: bool = False
    replays: int = 0

    def due(self, day):
        return self.proof_day and day >= self.proof_day + INTERVALS[min(self.transfers, len(INTERVALS)-1)]

    def update(self, card, day, r):
        outcome = r["results"][-1]
        item = word(card)
        row = replace(self, day=day, attempts=self.attempts+1, last=item,
                      repeats=self.repeats + int(item == self.last), mode=r["mode"],
                      category=visible_category(card), hint=r["hint"], fallback=r["text"], replays=r["replays"])
        if row.fallback:
            # Seeing a transcript cannot confirm or disprove listening skill.
            return replace(row, helped=self.helped+int(outcome == "correct"))
        if outcome != "correct":
            return replace(row, errors=self.errors+1, last_error=outcome, proof="", proof_day=0, transfers=0)
        # The required class disambiguates the prompt. It is not an answer hint.
        if not independent_input(card, r):
            return replace(row, helped=self.helped+1,
                           errors=self.errors if row.hint else max(0, self.errors-1))
        transfer = self.proof_day and day > self.proof_day and item != self.proof
        return replace(row, independent=self.independent+1, errors=0, proof=item, proof_day=day,
                       transfers=self.transfers + int(transfer))


def empty():
    return {"rules": {}, "recent": []}


def validate(data):
    try:
        if (not isinstance(data, dict) or set(data) != {"rules", "recent"}
                or not isinstance(data["recent"], list) or len(data["recent"]) > RECENT
                or any(not isinstance(w, str) or len(w) > 128 for w in data["recent"])
                or not isinstance(data["rules"], dict) or len(data["rules"]) > 20000):
            raise ValueError
        schema = vars(Evidence())
        for key, values in data["rules"].items():
            parts = key.split("|")
            if (len(key) > 240 or len(parts) != 5 or parts[-1] not in ("text", "audio")
                    or not isinstance(values, dict) or values.keys() != schema.keys()
                    or any(type(v) is not type(schema[k]) or type(v) is int and v < 0
                           or isinstance(v, str) and len(v) > 128 for k, v in values.items())):
                raise ValueError
            e = Evidence(**values)
            if (not e.day or e.mode not in MODES or e.last_error not in ("", "stem", "wrong", "unknown")
                    or e.independent + e.helped + e.errors > e.attempts or e.transfers > e.independent
                    or bool(e.proof_day) != bool(e.proof) or e.errors and e.proof_day):
                raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ValueError("专项规则记录无效。") from None


class Plan:
    def __init__(self, data, section, day, breadth=False):
        self.data, self.section, self.day, self.breadth = data, section, day, breadth
        self.recent = set(data["recent"])
        self.rules = {k: Evidence(**v) for k, v in data["rules"].items()}

    def evidence(self, card):
        return self.rules.get(skill(card, self.section))

    def record(self, card, r):
        if r["results"][-1] == "skip":
            return self.data
        updated = (self.evidence(card) or Evidence()).update(card, self.day, r)
        return {"rules": {**self.data["rules"], skill(card, self.section): asdict(updated)},
                "recent": [*self.data["recent"], word(card)][-RECENT:]}

    def priority(self, card, position):
        # Reserve alternating opportunities for new directions and reviews.
        e = self.evidence(card)
        explore = position % 2 == int(not self.breadth)
        if not e:
            return (0 if explore else 2, 0)
        if e.errors:
            return (1 if explore else 0, e.day)
        if e.due(self.day) or (not e.proof_day and self.day > e.day):
            return (2 if explore else 1, e.day)
        return (3 if not e.proof_day else 4, e.day)

    def cooldown(self, card):
        e = self.evidence(card)
        w = word(card)
        return (int(w in self.recent) + int(bool(e and w in (e.proof, e.last))))
