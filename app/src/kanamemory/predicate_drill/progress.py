"""Separate stores for free practice and guided lessons. No changes to FSRS or vocabulary."""
from dataclasses import asdict
import re

from ..spelling_input import KEYBOARD
from ..verb_drill import session, tutorial
from .bank import Options, required_role, source_for
from .forms import CHAPTERS, GROUPS, RULES, TERMS, targets, variants

BRANCHES = {"adjective": ("i", "na"), "noun": ("n",)}
GOAL = 5
PRACTISED, TYPED, HEARD = 1, 2, 4


def key_for(section, kind):
    prefix = "noun_predicate" if section == "noun" else "adjective"
    return f"{prefix}_{kind}_v1"


def lessons(section):
    valid = targets(BRANCHES[section])
    return {key: tuple(k for k, spec in RULES.items() if spec[0] == key and k in valid)
            for key in CHAPTERS if any(k in valid and spec[0] == key for k, spec in RULES.items())}


def empty(opts):
    return dict(session.empty(), options=asdict(opts))


def entry(progress, key, section):
    if key in progress["lessons"]:
        return progress["lessons"][key]
    return dict(edition="", section=0, read=False, credits={},
                practice=empty(Options(groups=BRANCHES[section], targets=lessons(section)[key], count=GOAL)))


def credit_key(card):
    return "|".join((card.verb.group, card.verb.kana, card.target))


def record(item, state, index):
    old, new = item["practice"]["round"], state["round"]
    credits = item["credits"]
    if (old and new and old["id"] == new["id"] and len(new["results"]) == len(old["results"]) + 1
            and new["results"][-1] == "correct" and not old["hint"] and not old["text"]):
        card = index[old["keys"][old["pos"]]]
        mask = PRACTISED
        # TYPED verifies production of the whole form within the assigned role.
        options = old["options"]
        if (new["mode"] == KEYBOARD and options.get("hints") is False
                and options.get("blank") == card.blank == "whole"
                and card.hint == required_role(card.verb, card.target)):
            mask |= TYPED
        if card.script == "audio" and old["heard"]:
            mask |= HEARD
        k = credit_key(card)
        credits = {**credits, k: credits.get(k, 0) | mask}
    return dict(item, practice=state, credits=credits)


def summary(item, required):
    groups = {g: set() for g in GROUPS}
    done = set()
    for key in item["credits"]:
        group, sound, target = key.split("|")
        groups[group].add(sound)
        done.add(target)
    total = sum(map(len, groups.values()))
    both = all(any(k in targets((g,)) for k in required) for g in ("i", "na")) and not groups["n"]
    enough = not both or min(len(groups["i"]), len(groups["na"])) >= 2
    return total, total >= GOAL and enough and done.issuperset(required)


def select(pool, count, rng, credits=(), plan=None):
    # Prefer missing directions and new sounds. A second spelling or another
    # presentation of the same sound cannot fill a short round.
    seen = {k.split("|")[1] for k in credits}
    learned = {k.split("|")[2] for k in credits}
    priority = [c for c in pool if c.target not in learned or c.verb.kana not in seen]
    ordered = session.choices(priority, count, rng, plan) if credits else []
    ordered.extend(session.choices(pool, min(len(pool), count * 3), rng, plan))
    used, selected = set(), []
    while ordered and len(selected) < count:
        valid = [c for c in ordered if session.signature(c) not in used and not (
            len(selected) >= 2 and c.blank != "whole" and selected[-1].answer == selected[-2].answer == c.answer)]
        if not valid:
            break
        picked = {c.verb.kana for c in selected}
        directions = {c.target for c in selected}
        card = min(valid, key=lambda c: (c.target in directions, c.target in learned,
                                         c.verb.kana in picked, c.verb.kana in seen,
                                         sum(p.verb.group == c.verb.group for p in selected)))
        used.add(session.signature(card))
        selected.append(card)
        ordered.remove(card)
    return selected


def validate_state(state, section, required=None):
    session.validate(state, Options)
    opts = Options(**state["options"])
    scopes = (BRANCHES[section], tuple(GROUPS))
    if section == "adjective":
        scopes += (("i",), ("na",))
    if opts.groups not in scopes:
        raise ValueError
    if required and (opts.groups != BRANCHES[section] or opts.targets != required or opts.sources != ("auto",)
                     or opts.count != GOAL or opts.blank != "whole" or opts.hints):
        raise ValueError
    r = state["round"]
    if not r:
        return
    saved = Options(**r["options"])
    if r["version"] != session.REVISION or saved.groups not in scopes or (required and saved != opts):
        raise ValueError
    scripts = {"mixed": {"audio", saved.script}, "audio": {"audio"}, "text": {saved.script}}[saved.medium]
    for row in r["keys"]:
        word, source, target, script, blank = row.split("|")
        if (script not in scripts or blank != saved.blank or target not in saved.targets
                or source != source_for(saved.sources[0], target)
                or not any(t.word == word and t.group in saved.groups and variants(t, source)
                           and variants(t, target) for t in TERMS)):
            raise ValueError


def validate(key, value):
    section = "noun" if key.startswith("noun_") else "adjective"
    try:
        if key == key_for(section, "drill"):
            return validate_state(value, section)
        required = lessons(section)
        if (not isinstance(value, dict) or set(value) != {"current", "lessons"} or value["current"] not in required
                or not isinstance(value["lessons"], dict) or not value["lessons"].keys() <= required.keys()):
            raise ValueError
        for chapter, item in value["lessons"].items():
            if (not isinstance(item, dict) or set(item) != {"edition", "section", "read", "credits", "practice"}
                    or type(item["read"]) is not bool or type(item["section"]) is not int
                    or not 0 <= item["section"] < tutorial.MAX_SECTIONS
                    or not re.fullmatch(r"(?:[a-f0-9]{64})?", item["edition"])
                    or not item["edition"] and (item["read"] or item["section"])
                    or not isinstance(item["credits"], dict)
                    or len(item["credits"]) > len(TERMS) * len(required[chapter])):
                raise ValueError
            for k, mask in item["credits"].items():
                group, sound, target = k.split("|")
                if (group not in BRANCHES[section] or target not in required[chapter]
                        or not any(t.group == group and t.kana == sound and variants(t, target) for t in TERMS)
                        or type(mask) is not int or mask not in (1, 3, 5, 7)):
                    raise ValueError
            validate_state(item["practice"], section, required[chapter])
    except (TypeError, ValueError, KeyError, AttributeError):
        raise ValueError("词形专项记录无效。") from None
