"""Bounded rounds stored as a single independent app_setting; no scheduler calls."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from secrets import token_hex

from . import mastery
from .bank import Options
from .cue import visible_category
from .forms import NEGATIVE, ORIGINAL, POLITE, Verb
from ..spelling_input import MODES

KEY = "verb_drill_v1"
FIELDS = {"options", "round", "counts"}
RESULTS = {"correct", "wrong", "unknown", "stem", "skip"}
REVISION = 2


def defaults():
    return Options(blank="auto", hints=True)


def empty():
    return {"options": asdict(defaults()), "round": None, "counts": {}}


def validate(s, option_type=Options, *, retry_last=False):
    """Check backup structure without loading the device's current teaching pack."""
    try:
        if not isinstance(s, dict) or set(s) != FIELDS or not isinstance(s["counts"], dict):
            raise ValueError
        option_type(**s["options"])
        if len(s["counts"]) > 10000 or any(
                len(k) > 140 or type(n) is not int or n < 0 for k, n in s["counts"].items()):
            raise ValueError
        r = s["round"]
        if r is None:
            return
        opts = option_type(**r["options"])
        if r["version"] == 1 and not ORIGINAL.issuperset(opts.sources + opts.targets):
            raise ValueError
        if "retry_misses" in r and r["retry_misses"] is not True:
            raise ValueError
        if set(r) - {"retry_misses"} != {"id", "version", "options", "keys", "pos", "results", "draft", "mode",
                      "script", "heard", "hint", "replays", "text", "entered"}:
            raise ValueError
        keys, pos, results = r["keys"], r["pos"], r["results"]
        if (not isinstance(keys, list) or not 1 <= len(keys) <= opts.count
                or any(not isinstance(k, str) or not 1 <= len(k) <= 128 for k in keys)
                or len(keys) - int(retry_last) != len(set(keys)) or type(pos) is not int or not 0 <= pos <= len(keys)
                or not isinstance(results, list) or not pos <= len(results) <= min(len(keys), pos+1)
                or not all(x in RESULTS for x in results)
                or type(r["version"]) is not int or not isinstance(r["id"], str) or len(r["id"]) != 16
                or any(type(r[k]) is not bool for k in ("heard", "text", "hint"))
                or type(r["replays"]) is not int or r["replays"] < 0
                or r["mode"] not in MODES or r["script"] not in ("hiragana", "katakana")
                or any(not isinstance(r[k], str) or len(r[k]) > 10000 for k in ("entered", "draft"))):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ValueError("活用练习记录无效。") from None


def choices(pool, count, rng, plan=None):
    """Balance goals and media first, then rotate rules, avoiding recent words."""
    buckets = {}
    for card in pool:
        buckets.setdefault((mastery.skill(card), card.script), []).append(card)
    sizes = {key: len(items) for key, items in buckets.items()}
    for items in buckets.values():
        rng.shuffle(items)
        if plan:
            items.sort(key=plan.cooldown, reverse=True)
    picked, seen, used, covered = [], set(), Counter(), set()
    while buckets and len(picked) < count:
        candidates = []
        for key, items in list(buckets.items()):
            while items and signature(items[-1]) in seen:
                items.pop()
            if not items:
                del buckets[key]
                continue
            if used[items[-1].item]:
                alt = next((i for i in reversed(range(len(items))) if not used[items[i].item]
                            and signature(items[i]) not in seen), None)
                if alt is not None:
                    items[-1], items[alt] = items[alt], items[-1]
            c = items[-1]
            group = getattr(c.item, "group", "")
            core = group in ("godan", "ichidan") and group not in covered and (
                getattr(c, "section", "verb") == "verb" and getattr(c, "card", c).source in ("base", "masu"))
            rank = plan.priority(c, len(picked)) if plan else (0, 0)
            candidates.append(((bool(picked and c.item == picked[-1].item),
                                not core, used[c.target], used[c.script], bool(used[c.item]),
                                used[key[0]], rank, plan.cooldown(c) if plan else 0,
                                rng.random() / min(3, sizes[key]), used[c.item]), key))
        if not candidates:
            break
        key = min(candidates)[1]
        card = buckets[key].pop()
        picked.append(card)
        seen.add(signature(card))
        covered.add(getattr(card.item, "group", ""))
        used.update((card.target, card.script, key[0], card.item))
    return picked


def directed_signature(c):
    return c.item, c.source, c.target


def signature(c):
    """Collapse reversible drills only during selection. Evidence stays directional."""
    if isinstance(c.item, Verb) and c.item.kind in ("godan", "ichidan"):
        card = getattr(c, "card", c)
        a, b = sorted((card.source, card.target))
        if ((a in POLITE and b in POLITE) or (a in NEGATIVE and b in NEGATIVE)
                or (a, b) in (("base", "masu"), ("ta", "te"))):
            return c.item, a, b
    return directed_signature(c)


def start(state, cards, mode, options=None):
    values = asdict(options) if options is not None else state["options"]
    if not cards:
        raise ValueError("没有可用题目")
    return {**state, "round": dict(id=token_hex(8), version=REVISION, options=values,
                                  keys=[c.key for c in cards], pos=0, results=[], draft="", entered="",
                                  mode=mode, script="hiragana", heard=False, hint=False, replays=0, text=False)}


def resolve(r, index):
    if r["version"] not in (1, REVISION) or any(k not in index for k in r["keys"]):
        raise ValueError("词形或题库已变化，请重新开始一组。")
    return [index[k] for k in r["keys"]]


def submit(state, index, value, *, reveal=False, skip=False):
    r = state["round"]
    i = r["pos"]
    if i >= len(r["keys"]) or len(r["results"]) != i:
        return state
    card = index[r["keys"][i]]
    if not skip and card.script == "audio" and not (r["heard"] or r["text"]):
        raise ValueError("请先播放原题")
    if not skip and not reveal and not value.strip():
        raise ValueError("请先填写，或点「不知道」")
    outcome = "skip" if skip else "unknown" if reveal else card.grade(value)
    r = {**r, "results": [*r["results"], outcome], "entered": value, "draft": ""}
    counts = state["counts"]
    if outcome != "skip":
        cue = "text" if r["text"] else card.script
        aid = "hint" if r["hint"] or visible_category(card) or r["text"] else "normal"
        key = "|".join((card.source, card.rule, card.blank, cue, aid, r["mode"], outcome))
        counts = {**counts, key: counts.get(key, 0) + 1}
    # Guided trials have a one-to-one correspondence with the lesson pages.
    if (outcome in ("wrong", "unknown", "stem") and not r["options"].get("guided")
            and not r.get("retry_misses")):
        _repair(r, index, card)
    result = {**state, "round": r, "counts": counts}
    return advance(result) if skip else result


def _repair(r, index, card):
    """Bring a later match forward or trade a redundant rule for a fresh example."""
    keys = list(r["keys"])
    i = r["pos"]
    if i + 3 >= len(keys) or card.shared:
        return
    section = getattr(card, "section", None)
    candidates = [j for j in range(i+3, len(keys))
                  if getattr(index[keys[j]], "section", None) == section][:3]
    if not candidates:
        return
    match = mastery.skill(card)

    def fits(c):
        return (c.item != card.item and not c.shared and c.script == card.script
                and mastery.skill(c) == match)

    if any(fits(index[keys[j]]) for j in candidates):
        return
    used = {signature(index[k]) for k in keys}
    targets = Counter(index[k].target for k in keys)
    sources = Counter(index[k].source for k in keys)
    for at in candidates:
        old = index[keys[at]]
        neighbors = {index[keys[j]].item for j in (at-1, at+1) if j < len(keys)}
        if old.script != card.script or old.shared:
            continue
        for j in range(at+1, len(keys)):
            other = index[keys[j]]
            if fits(other) and other.item not in neighbors:
                keys[at], keys[j] = keys[j], keys[at]
                r["keys"] = keys
                return
        if section is not None:
            # Mixed practice selects sections, not individual targets. Trade only
            # within the same section and direction and keep at least one contrast.
            if old.card.source != card.card.source:
                continue
            if (old.target != card.target and targets[old.target] == 1 and
                    len({index[k].target for k in keys if index[k].section == section}) <= 2):
                continue
        elif ((old.target != card.target and targets[old.target] < 2)
              or (old.source != card.source and sources[old.source] < 2)):
            continue
        for other in index.values():
            if fits(other) and other.item not in neighbors and signature(other) not in used:
                keys[at] = other.key
                r["keys"] = keys
                return


def advance(state):
    r = state["round"]
    if len(r["results"]) != r["pos"] + 1:
        return state
    return {**state, "round": dict(r, pos=r["pos"] + 1, draft="", entered="", heard=False,
                                  text=False, hint=False, replays=0)}


def retry(state, index):
    r = state["round"]
    missed = [index[k] for k, result in zip(r["keys"], r["results"])
              if result in {"wrong", "stem", "unknown"}]
    if not missed:
        return None
    result = start(state, missed, r["mode"])
    # Keep the selected mistakes fixed even after a persisted round is reopened.
    result["round"]["retry_misses"] = True
    result["round"]["options"] = r["options"]
    result["round"]["version"] = r["version"]
    return result
