"""Validate persisted rounds without consulting or changing the installed course."""
from ..verb_drill import paired
from .bank import Bank, Options, decode

KEY = "auxiliary_drill_v1"


def empty():
    return paired.empty(Options())


def totals(counts):
    return paired.totals(counts, Options)


def _check_card(c, r):
    if c.source != "split":
        return
    for value in (r["draft"], r["entered"]):
        word, tags = decode(value)
        if word and word not in c.roots():
            raise ValueError
    if len(r["results"]) > r["pos"] and r["results"][-1] != "unknown" and not (word and tags):
        raise ValueError


def validate(state):
    paired.validate(state, Bank, _check_card)
