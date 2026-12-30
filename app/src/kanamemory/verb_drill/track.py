"""Per-lesson reading and practice. A single setting commits each answer with its credit."""
from dataclasses import asdict
import re

from . import session, tutorial
from .bank import Options
from .forms import LABELS

KEY = "verb_track_v1"
GOAL = 5


def empty():
    return {"current": "base", "lessons": {}}


def entry(progress, key):
    return progress["lessons"].get(key) or {
        "edition": "", "section": 0, "read": False, "words": [], "practice": session.empty()}


def put(progress, key, item):
    return {"current": key, "lessons": {**progress["lessons"], key: item}}


def reading(item, lesson):
    """A changed lesson only reopens its reading, never the exercises."""
    if not lesson:
        return item
    edition = tutorial.fingerprint(lesson)
    if item["edition"] != edition or item["section"] >= len(lesson["sections"]):
        return dict(item, edition=edition, section=0, read=False)
    return item


def options(key, prefs):
    return Options(medium=prefs.medium, script=prefs.script, blank="whole", count=GOAL,
                   sources=("masu",) if key == "base" else ("base",), targets=(key,), hints=True)


def start(item, key, prefs, bank, rng, mode, plan=None):
    opts = options(key, prefs)
    pool = list(bank.cards(opts))
    fresh = [c for c in pool if c.verb.record_key not in item["words"]]
    cards = session.choices(fresh if len({c.verb for c in fresh}) >= GOAL else pool, GOAL, rng, plan)
    state = session.start(dict(item["practice"], options=asdict(opts)), cards, mode, opts)
    return state, {c.key: c for c in pool}


def record(item, state, index):
    previous = item["practice"]["round"]
    current = state["round"]
    words = item["words"]
    if (previous and current and current["id"] == previous["id"]
            and len(current["results"]) == len(previous["results"]) + 1
            and current["results"][-1] == "correct" and not previous["hint"] and not previous["text"]):
        verb = index[previous["keys"][previous["pos"]]].verb.record_key
        if verb not in words and len(words) < GOAL:
            words = [*words, verb]
    return dict(item, practice=state, words=words)


def status(progress, lessons):
    read = practised = 0
    for key in LABELS:
        item = entry(progress, key)
        if key in lessons and reading(item, lessons[key])["read"]:
            read += 1
        practised += len(item["words"]) == GOAL
    return read, practised


def validate(progress):
    try:
        if (not isinstance(progress, dict) or set(progress) != {"current", "lessons"}
                or progress["current"] not in LABELS or not isinstance(progress["lessons"], dict)
                or not progress["lessons"].keys() <= LABELS.keys()):
            raise ValueError
        for key, item in progress["lessons"].items():
            if not isinstance(item, dict) or set(item) != {"edition", "section", "read", "words", "practice"}:
                raise ValueError
            words = item["words"]
            if (not isinstance(words, list) or len(words) > GOAL or len(set(words)) != len(words)
                    or any(not re.fullmatch(r"[一-龯々ぁ-ゖー]{1,32}", w) for w in words)
                    or type(item["section"]) is not int or not 0 <= item["section"] < tutorial.MAX_SECTIONS
                    or type(item["read"]) is not bool or not isinstance(item["edition"], str)
                    or not re.fullmatch(r"(?:[a-f0-9]{64})?", item["edition"])
                    or (not item["edition"] and (item["section"] or item["read"]))):
                raise ValueError
            state = item["practice"]
            session.validate(state)
            r = state["round"]
            if r:
                opts = Options(**r["options"])
                if (opts != options(key, opts) or opts != Options(**state["options"])
                        or r["version"] != session.REVISION):
                    raise ValueError
                scripts = {opts.script, "audio"} if opts.medium == "mixed" else {
                    "audio" if opts.medium == "audio" else opts.script}
                for saved in r["keys"]:
                    verb, source, target, script, blank = saved.split("|")
                    if not verb or source != opts.sources[0] or target != key or script not in scripts or blank != "whole":
                        raise ValueError
    except (IndexError, KeyError, TypeError, ValueError):
        raise ValueError("动词活用支线记录无效。") from None
