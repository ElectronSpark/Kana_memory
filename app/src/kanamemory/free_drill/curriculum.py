"""Stable rule IDs. The old chapter and evidence keys remain independent."""
from dataclasses import dataclass

from ..number_drill.readings import UNITS as COUNTERS
from ..predicate_drill import forms as pred
from ..verb_drill import forms, route
from . import extensions


@dataclass(frozen=True)
class Group:
    unit: str
    title: str
    section: str
    target: str
    variant: str = ""
    endings: tuple = ()

    @property
    def key(self):
        return ".".join((self.section, self.target, self.variant))


# て and た always share a page. Teach each sound change before moving on.
SOUNDS = {"うつる": "っ＋て／た", "むぶぬ": "ん＋で／だ", "く": "いて／いた",
          "ぐ": "いで／いだ", "す": "して／した"}
VERBS = ("masu", "base", "masen", "mashita", "masendeshita", "nai", "nakatta",
         "te", "vol", "ba", "potential", "passive", "causative", "causative_passive",
         "imperative", "prohibition")
LIMITED = {"potential", "passive", "causative", "causative_passive", "imperative"}
SPECIAL = {"te": ("行く", "iku"), "nai": ("ある", "aru"), "nakatta": ("ある", "aru"),
           "imperative": ("くれる", "kureru")}


def verb_groups():
    for target in VERBS:
        label = "て形与た形" if target == "te" else forms.LABELS[target]
        unit = "动词 · " + label
        if target == "te":
            for kana, sound in SOUNDS.items():
                yield Group(unit, "五段 · " + "・".join(kana) + " → " + sound,
                            "verb", target, kana, tuple(kana))
        else:
            ends = tuple(k for k in forms.ROWS if k != "ぬ" or target not in LIMITED)
            yield Group(unit, "五段 · " + label, "verb", target, "godan", ends)
        yield Group(unit, "一段 · " + label, "verb", target, "ichidan")
        yield Group(unit, "特殊 · する与来る", "verb", target, "irregular", ("suru", "kuru"))
        if target in SPECIAL:
            word, variant = SPECIAL[target]
            yield Group(unit, "特例 · " + word, "verb", target, variant)


def predicate_groups():
    for kind, label in pred.GROUPS.items():
        section = "noun" if kind == "n" else "adjective"
        unit = "名词谓语" if kind == "n" else label
        for target, name in pred.targets((kind,)).items():
            if target != "base":
                yield Group(unit, name, section, target, kind)
            if kind == "i" and target == "past_neg":
                yield Group(unit, "特例 · いい与よい", section, "good", "いい",
                            ("neg", "past", "past_neg"))
        if kind != "i":
            for target, (name, _) in extensions.FORMAL.items():
                yield Group(unit, name, section, section + "_" + target)


def auxiliary_variants(topic):
    from ..auxiliary_drill.forms import TAGS
    prefixes = {"basic": ("",), "guess": ("guess", "can.guess"), "want": ("want",),
                "voice": ("can", "passive", "cause"), "layers": ("cause.passive", "cause.want")}
    for prefix in prefixes[topic]:
        for ending in ("", "neg", "past", "neg.past", "polite", "neg.polite", "past.polite", "neg.past.polite"):
            tags = set((prefix + "." + ending).split("."))
            order = [k for k in TAGS if k in tags]
            if order:
                yield ".".join(order), "＋".join(TAGS[k] for k in order)


# These are the reviewed paths on contraction Pair, not rules guessed from the answer.
SHIFTS = {
    "duty": {"nakya": "なければ → なきゃ", "nakucha": "なくては → なくちゃ"},
    "ending": {"explain": "の → ん", "negative": "では → じゃ"},
    "chain": {"explain": "の → ん", "nakya": "なければ → なきゃ", "nakucha": "なくては → なくちゃ",
              "double": "先缩短しまう，再省去い", "triple": "缩短しまう，再省去い，最后把の变成ん"},
    "rough": {"negative": "随意说法 · ない → ねえ", "vowel": "随意说法 · 元音合并",
              "finish": "てしまう／でしまう → ちまう／じまう"},
}


def further_groups():
    for step in route.POSITION:
        if step.chapter:
            continue
        if step.focus:
            if extensions.section(step.focus) != "verb":
                continue
            if step.focus.startswith("exception_"):
                for variant, label in (("honorific", "尊敬语"), ("exception", "問う・愛する・信ずる等")):
                    yield Group("动词 · 特殊词", label + " · " + extensions.LABELS[step.focus],
                                "verb", step.focus, variant)
            else:
                unit = "动词 · 补助动词" if step.focus in extensions.ASPECT else "动词 · 接续"
                yield Group(unit, step.title, "verb", step.focus)
        elif step.section == "number":
            for key, (topic, ending, name) in COUNTERS.items():
                if topic == step.topic:
                    yield Group("数字与助数词", name + (" · " + ending if ending else ""),
                                "number", topic, key)
        else:
            unit, _, name = step.title.partition(" · ")
            if step.section == "contraction" and step.topic in SHIFTS:
                for variant, title in SHIFTS[step.topic].items():
                    yield Group(unit, name + " · " + title, step.section, step.topic, variant)
            elif step.section == "auxiliary":
                for variant, title in auxiliary_variants(step.topic):
                    yield Group(unit + " · " + name, title, step.section, step.topic, variant)
            else:
                yield Group(unit, name, step.section, step.topic)


def units():
    by_unit = {}
    for g in (*verb_groups(), *predicate_groups(), *further_groups()):
        by_unit.setdefault(g.unit, []).append(g)
    return by_unit


UNITS = units()
GROUPS = {g.key: g for unit in UNITS.values() for g in unit}
# The regular inverse of ます is taught alongside the forward rule. Keep
# both old group IDs playable, including saved drafts and explicit reviews.
OPTIONAL = frozenset(("verb.base.godan", "verb.base.ichidan"))
ROUTE = tuple(key for key in GROUPS if key not in OPTIONAL)


def classify(section, card):
    """One playable direction per rule. Never infer a paradigm from spelling alone."""
    if card.shared or card.blank != "whole" or card.source in ("split", "restore"):
        return
    t, item = card.target, card.item
    variant = page = ""
    if section == "verb":
        if t in forms.LABELS:
            if t == "ta":
                t = "te"
            if t in SPECIAL and item.word == SPECIAL[t][0]:
                variant = SPECIAL[t][1]
            elif item.kind in ("suru", "kuru"):
                variant, page = "irregular", item.kind
            elif item.kind == "ichidan":
                variant = item.kind
            else:
                page = item.kana[-1]
                variant = next(k for k in SOUNDS if page in k) if t == "te" else "godan"
        elif t.startswith("exception_"):
            variant = item.kind
    elif section in ("adjective", "noun") and t in pred.LABELS:
        variant = item.family
        if variant == "いい":
            if t not in ("neg", "past", "past_neg", "join", "look", "adv", "ba"):
                return
            page, t = t, "good"
    elif section == "auxiliary":
        variant = ".".join(card.solutions[0].tags)
    elif section == "number":
        variant = item.unit
    elif section == "compound" and card.source != "read":
        return
    elif section == "contraction":
        if (card.source == "expand") != (t == "rough"):
            return
        if t in SHIFTS:
            variant = next(k for k, rule in SHIFTS[t].items() if card.solutions[0].rule == rule)
    key = ".".join((section, t, variant))
    if key in GROUPS:
        return key, page

