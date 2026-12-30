"""Guided and review rounds are independent of free rounds and old chapter drafts."""
from dataclasses import dataclass

from ..verb_drill import mastery, session
from . import bank, rule_bank, teaching
from .curriculum import GROUPS, ROUTE, SOUNDS, classify

KEY = "forms_course_v1"


def empty():
    return {"done": [], "learn": None, "last": None, "review": None}


def previous(plan):
    """Project old evidence only when it identifies the entire group, never one partial row."""
    seen = {}
    for key, evidence in plan.rules.items():
        section, source, target, family, _ = key.split("|")
        if not evidence.attempts or family == "shared":
            continue
        if section == "verb" and source != ("masu" if target == "base" else "base"):
            continue
        if section in ("adjective", "noun") and source not in ("pol", "plain"):
            continue
        token = (section, target, family)
        seen[token] = max(seen.get(token, 0), evidence.day)
    completed = {}
    for group in GROUPS.values():
        if group.section == "verb" and group.variant in ("irregular", "godan", "ichidan", "aru", "iku"):
            families = group.endings or (group.variant,)
            if group.target == "imperative" and group.variant == "ichidan":
                continue  # The old key cannot distinguish くれる.
        elif group.section in ("adjective", "noun") and group.variant in ("i", "na", "n"):
            families = (group.variant,)
        elif group.section == "number":
            families = (group.variant,)
        else:
            continue
        targets = ("te", "ta") if group.target == "te" else (group.target,)
        days = [seen.get((group.section, t, f)) for t in targets for f in families]
        if all(days):
            completed[group.key] = max(days)
    return dict(empty(), done=sorted(completed, key=completed.get))


def next_key(data):
    if data["learn"]:
        return data["learn"]["groups"][0]
    completed = set(data["done"])
    return next((k for k in ROUTE if k not in completed), None)


@dataclass(frozen=True)
class Options:
    count: int
    guided: bool

    def __post_init__(self):
        if self.guided is not True or type(self.count) is not int or not 1 <= self.count <= len(GROUPS):
            raise ValueError("规则练习设置无效")


def prepare(groups, learn, mode, rng, plan, marks=None):
    if learn:
        examples, trials, fresh = rule_bank.lesson(GROUPS[groups[0]], rng, plan)
        cards = trials + fresh
    else:
        examples = []
        cards = rule_bank.review(groups, rng, plan, marks)
    opts = {"count": len(cards), "guided": True}
    practice = session.start(dict(session.empty(), options=opts), cards, mode)
    bundle = {"groups": list(groups), "examples": [c.key if c else "" for c in examples],
              "practice": practice}
    return bundle, {c.key: c for c in [*cards, *examples] if c}


def restore(bundle, complete=False):
    r = bundle["practice"]["round"]
    keys = r["keys"] + list(filter(None, bundle["examples"]))
    index = rule_bank.resolve(keys, bundle["groups"], complete)
    if r["pos"] < len(r["keys"]):
        bank.check_current(index[r["keys"][r["pos"]]], r)
    return index


def trial_keys(group, r, index):
    """Canonical page order is independent of the order chosen for trying the words."""
    if not group.endings:
        return r["keys"][:1]
    by_ending = {}
    for key in r["keys"][:len(group.endings)]:
        ticket = index[key]
        match = classify(ticket.section, ticket.card)
        if not match or match[0] != group.key or match[1] in by_ending:
            raise ValueError("试做题和规则页不匹配。")
        by_ending[match[1]] = key
    if set(by_ending) != set(group.endings):
        raise ValueError("本组试做未覆盖全部词尾。")
    return [by_ending[ending] for ending in group.endings]


def stage(bundle):
    """Older rounds have only a cursor. A draft or pending result always wins."""
    r = bundle["practice"]["round"]
    pos, count = r["pos"], len(bundle["examples"])
    if (not count or pos > count or len(r["results"]) > pos or r["draft"] or r["hint"]
            or bundle.get("view") == "question"):
        return "question"
    if pos == count:
        return "question" if count == 1 else "complete"
    if pos or bundle.get("view") == "example":
        return "example"
    return "overview"


def progress(bundle):
    r = bundle["practice"]["round"]
    count = len(bundle["examples"])
    pos = r["pos"]
    if pos < count:
        return "试做", pos, count
    return "合练", pos - count, len(r["keys"]) - count


def can_jump(bundle):
    """Skip only parallel kana trials, never a distinct irregular verb or an open answer."""
    group = GROUPS[bundle["groups"][0]]
    n = len(bundle["examples"])
    r = bundle["practice"]["round"]
    return (group.section == "verb" and (group.variant == "godan" or group.variant in SOUNDS) and n > 1
            and r["pos"] < n < len(r["keys"]) and stage(bundle) in ("overview", "example"))


def jump_to_mix(bundle, index):
    if not can_jump(bundle):
        raise ValueError("当前不能跳过试做。")
    state = bundle["practice"]
    for _ in range(state["round"]["pos"], len(bundle["examples"])):
        state = session.submit(state, index, "", skip=True)
    return state


def advance(data, slot, state):
    bundle = data[slot]
    r = state["round"]
    if r["pos"] < len(r["keys"]):
        updated = dict(bundle, practice=state)
        if r["pos"] != bundle["practice"]["round"]["pos"]:
            updated.pop("view", None)
        return {**data, slot: updated}
    done = data["done"]
    if slot == "learn":
        key = bundle["groups"][0]
        done = [k for k in done if k != key] + [key]
    return {**data, slot: None, "done": done}


SUBMITTED_ERRORS = {"wrong", "stem"}


def _stage_summary(stage, results):
    skipped = results.count("skip")
    errors = sum(result in SUBMITTED_ERRORS for result in results)
    prefix = f"{stage} · " if stage else ""
    return (f"{prefix}答对 {results.count('correct')} 题"
            f" · 提交错误 {errors} 题 · 主动看答案 {results.count('unknown')} 题 · 跳过 {skipped} 题")


def trial_summary(r, trials):
    results = r["results"][:trials]
    return _stage_summary(f"试做 {len(results) - results.count('skip')} 题", results)


def mix_summary(r, trials):
    return _stage_summary("合练", r["results"][trials:])


def round_summary(r):
    return _stage_summary("", r["results"])


def missed_stages(r, index, trials):
    """Keep the first display key for each directed transformation across presentations."""
    first = {}
    stages = {}
    for pos, (key, result) in enumerate(zip(r["keys"], r["results"])):
        if result not in SUBMITTED_ERRORS:
            continue
        ticket = index[key] if index is not None else None
        card = getattr(ticket, "card", None)
        item = getattr(card, "item", None)
        identity = key if item is None else (
            ticket.section, getattr(item, "record_key", item), card.source, card.target)
        representative = first.setdefault(identity, key)
        stages.setdefault(representative, set()).add("试做" if pos < trials else "合练")
    return stages


def missed_keys(r, index=None):
    return list(missed_stages(r, index, 0))


def record(data, ticket, r):
    match = classify(ticket.section, ticket.card)
    if not match or r["results"][-1] == "skip":
        return data
    key = match[0]
    marks = data.get("marks", {})
    group = GROUPS[key]
    if r["results"][-1] == "correct":
        if not mastery.independent_input(ticket, r):
            return data
        status = "solo"
    else:
        status = "weak"
    row = {**marks.get(key, {}), teaching.focus(group, ticket): status}
    return dict(data, marks={**marks, key: row})


def label(data, key):
    states = data.get("marks", {}).get(key, {}).values()
    if "weak" in states:
        return "待巩固"
    return "有独立答对" if "solo" in states else "已学过"


def _valid(keys):
    return isinstance(keys, list) and len(keys) <= len(GROUPS) and all(
        isinstance(k, str) and k in GROUPS for k in keys) and len(keys) == len(set(keys))


def validate(data, verify_cards=True):
    try:
        if not isinstance(data, dict) or data.keys() - {"marks"} != empty().keys() or not _valid(data["done"]):
            raise ValueError
        marks = data.get("marks", {})
        if not isinstance(marks, dict) or not marks.keys() <= GROUPS.keys():
            raise ValueError
        for row in marks.values():
            if (not isinstance(row, dict) or len(row) > 512
                    or any(not isinstance(k, str) or not 0 < len(k) <= 128 or v not in ("weak", "solo")
                           for k, v in row.items())):
                raise ValueError
        for slot in ("learn", "last", "review"):
            bundle = data[slot]
            if bundle is None:
                continue
            if not isinstance(bundle, dict) or set(bundle) - {"view"} != {"practice", "groups", "examples"}:
                raise ValueError
            if "view" in bundle and (slot != "learn" or bundle["view"] not in ("example", "question")):
                raise ValueError
            keys, examples = bundle["groups"], bundle["examples"]
            if not keys or not _valid(keys) or not isinstance(examples, list):
                raise ValueError
            state = bundle["practice"]
            r = state["round"]
            retry = bool(r and slot == "learn" and r["keys"] and r["keys"][-1] in r["keys"][:-1])
            if retry:
                j = r["keys"].index(r["keys"][-1])
                if (j >= len(examples) or r["pos"] < len(examples) or j >= len(r["results"])
                        or r["results"][j] == "correct" or len(r["keys"]) - len(examples) < 3):
                    raise ValueError
            session.validate(state, Options, retry_last=retry)
            if (not r or r["version"] != session.REVISION or state["options"] != r["options"]
                    or r["pos"] >= len(r["keys"]) or r["options"]["count"] != len(r["keys"])):
                raise ValueError
            if slot != "learn":
                if slot == "last" and len(keys) != 1:
                    raise ValueError
                if examples or not set(keys).issubset(data["done"]):
                    raise ValueError
            elif (len(keys) != 1 or len(examples) != (len(GROUPS[keys[0]].endings) or 1)
                  or len(examples) > len(r["keys"])
                  or not all(isinstance(k, str) and len(k) <= 128 for k in examples)):
                raise ValueError
            if bundle.get("view") == "example" and r["pos"] >= len(examples):
                raise ValueError
            if verify_cards:
                index = restore(bundle, complete=True)
                if slot == "learn":
                    trial_keys(GROUPS[keys[0]], r, index)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise ValueError("规则学习进度无效。") from None
