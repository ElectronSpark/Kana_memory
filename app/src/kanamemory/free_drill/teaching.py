"""Decide which forms need an explicit model, separately from card generation."""
from ..auxiliary_drill.forms import TAGS


def recall(group):
    if group.section == "number":
        return group.variant not in {"time", "hours", "sheet", "machine"}
    if group.section == "honorific":
        return group.target in {"respect", "humble", "formal", "benefit"}
    return group.section == "compound" or group.variant in {"exception", "honorific"}


def memory_line(ticket):
    c = ticket.card
    readings = c.item.readings if ticket.section == "number" else (c.answer,)
    return c.given.written + "　→　" + " ／ ".join(readings)


PARTS = {
    "cause": "先变使役形，词尾用せる或させる",
    "passive": "先变被动形，词尾用れる或られる",
    "can": "先变可能形，する要换成できる",
    "want": "取ます前的部分接たい，之后按い形容词变化",
    "neg": "动词用ない形，い形容词用くない，名词和な形容词可用じゃない",
    "past": "动词用た形，い形容词用かった，名词和な形容词用だった",
    "guess": "普通形后接だろう，名词和な形容词句末的だ要去掉",
    "polite": "动词改用ます系，形容词和名词用です系",
}


def layer_hint(tags):
    last = tags[-1]
    if last == "passive" and "cause" in tags:
        return "把使役形末尾的る换成られる，得到使役被动形"
    if last == "neg" and "want" in tags:
        return "たい按い形容词变化，い换成くない，得到たくない"
    if last == "neg" and len(tags) > 1:
        return "派生动词按一段变化，去る接ない"
    if last == "past":
        if "neg" in tags:
            return "把ない末尾的い换成かった，得到なかった"
        if "want" in tags:
            return "たい按い形容词变化，过去用たかった"
        if len(tags) > 1:
            return "派生动词去る接た"
    if last == "polite":
        if "guess" in tags:
            return "把だろう换成でしょう，保留前面的词形"
        if "want" in tags:
            return "愿望形可在末尾加です，保留肯否和时态"
        if len(tags) > 1:
            return "保留肯否和时态，动词改用ます系，形容词和名词用です系"
    return PARTS[last]


def layers(group):
    tags = group.variant.split(".")
    lead = "先完成" + "、".join(TAGS[t] for t in tags[:-1]) + "。" if len(tags) > 1 else ""
    return lead + layer_hint(tags) + "。"


def focus(group, ticket):
    """Keep a missed ending or a lexical exception separate from its neighbours."""
    if recall(group):
        return ticket.given.written
    if group.endings:
        if group.section != "verb":
            return ticket.card.target
        if group.variant == "irregular":
            return ticket.item.kind
        return ticket.item.kana[-1]
    return ticket.card.target
