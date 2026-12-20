"""Bounded rounds stored as a single independent app_setting; no scheduler calls."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from secrets import token_hex

from .bank import Options
from .forms import ORIGINAL
from ..spelling_input import MODES

KEY = "verb_drill_v1"
FIELDS = {"options", "round", "counts"}
RESULTS = {"correct", "wrong", "unknown", "stem", "skip"}
REVISION = 2


def empty():
    return {"options": asdict(Options()), "round": None, "counts": {}}


def validate(s, option_type=Options):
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
        if set(r) != {"id", "version", "options", "keys", "pos", "results", "draft", "mode",
                      "script", "heard", "hint", "replays", "text", "entered"}:
            raise ValueError
        keys, pos, results = r["keys"], r["pos"], r["results"]
        if (not isinstance(keys, list) or not 1 <= len(keys) <= opts.count
                or any(not isinstance(k, str) or not 1 <= len(k) <= 128 for k in keys)
                or len(keys) != len(set(keys)) or type(pos) is not int or not 0 <= pos <= len(keys)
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


def choices(pool, count, rng):
    """Cover rules before frequency; a text/audio pair counts only once."""
    buckets = {}
    for card in pool:
        buckets.setdefault((card.rule, card.script), []).append(card)
    for items in buckets.values():
        rng.shuffle(items)
    picked, seen, used = [], set(), Counter()
    while buckets and len(picked) < count:
        candidates = []
        for (rule, script), items in list(buckets.items()):
            while items and signature(items[-1]) in seen:
                items.pop()
            if not items:
                del buckets[rule, script]
                continue
            if picked and items[-1].verb == picked[-1].verb:
                alt = next((i for i, c in enumerate(items)
                            if c.verb != picked[-1].verb and signature(c) not in seen), None)
                if alt is not None:
                    items[-1], items[alt] = items[alt], items[-1]
            c = items[-1]
            candidates.append(((bool(picked and c.verb == picked[-1].verb),
                                used[c.target], used[c.script], used[c.rule],
                                used[c.verb], rng.random()), items))
        if not candidates:
            break
        card = min(candidates, key=lambda pair: pair[0])[1].pop()
        picked.append(card)
        seen.add(signature(card))
        used.update((card.target, card.script, card.rule, card.verb))
    return picked


def signature(c):
    return c.verb, c.source, c.target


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
        aid = "hint" if r["hint"] or card.hint or r["text"] else "normal"
        key = "|".join((card.source, card.rule, card.blank, cue, aid, r["mode"], outcome))
        counts = {**counts, key: counts.get(key, 0) + 1}
    if outcome in ("wrong", "unknown"):
        _repair(r, index, card)
    result = {**state, "round": r, "counts": counts}
    return advance(result) if skip else result


def _repair(r, index, card):
    """Bring a later match forward or trade a redundant rule for a fresh example."""
    keys = list(r["keys"])
    i = r["pos"]
    if i + 3 >= len(keys) or card.shared:
        return
    candidates = range(i + 3, min(i + 6, len(keys)))
    used = {signature(index[k]) for k in keys}
    targets = Counter(index[k].target for k in keys)
    sources = Counter(index[k].source for k in keys)
    for at in candidates:
        if index[keys[at]].rule == card.rule and index[keys[at]].verb != card.verb:
            return
    for at in candidates:
        neighbors = {index[keys[j]].verb for j in (at-1, at+1) if j < len(keys)}
        for j in range(at+1, len(keys)):
            other = index[keys[j]]
            if other.rule == card.rule and other.verb not in neighbors | {card.verb}:
                keys[at], keys[j] = keys[j], keys[at]
                r["keys"] = keys
                return
        old = index[keys[at]]
        if (old.script != card.script or (old.target != card.target and targets[old.target] < 2)
                or (old.source != card.source and sources[old.source] < 2)):
            continue
        for other in index.values():
            if (other.rule == card.rule and other.script == card.script and other.source == card.source
                    and other.verb not in neighbors | {card.verb} and signature(other) not in used):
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
    result["round"]["options"] = r["options"]
    result["round"]["version"] = r["version"]
    return result
