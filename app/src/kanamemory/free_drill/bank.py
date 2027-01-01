"""One shared card stream for mixed rounds, targeted lessons and the offline preview."""
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from random import Random

from ..verb_drill import bank as verbs, session
from ..verb_drill.mastery import skill
from ..predicate_drill import bank as predicates
from ..number_drill import bank as numbers
from ..auxiliary_drill import bank as auxiliary
from ..contraction_drill import bank as contractions
from ..honorific_drill import bank as honorifics
from ..compound_drill import bank as compounds
from ..derivation_drill import bank as derivations
from ..verb_drill.runtime import SECTIONS
from . import extensions

KEY = "mixed_forms_v1"
COUNTS = (10, 20, 30, 50, 100)
PAIRED = dict(auxiliary=auxiliary, contraction=contractions, honorific=honorifics,
              compound=compounds, derivation=derivations)


@dataclass(frozen=True)
class Options:
    topics: tuple = ("verb", "adjective", "noun")
    medium: str = "mixed"
    count: int = 30
    focus: str = ""

    def __post_init__(self):
        if (not isinstance(self.topics, (list, tuple)) or len(self.topics) > len(SECTIONS)
                or any(t not in SECTIONS for t in self.topics) or len(set(self.topics)) != len(self.topics)
                or self.medium not in verbs.MEDIA or type(self.count) is not int or self.count not in COUNTS
                or not isinstance(self.focus, str) or self.focus and self.focus not in extensions.LABELS):
            raise ValueError("自由练习设置无效")
        object.__setattr__(self, "topics", tuple(self.topics))


@dataclass(frozen=True, slots=True)
class Ticket:
    """Namespace saved keys and statistics. All answer checks stay with the native card."""
    section: str
    card: object

    def __getattr__(self, name):
        return getattr(self.card, name)

    @property
    def key(self):
        return self.section + ":" + self.card.key

    @property
    def rule(self):
        return self.section + "." + self.card.rule

    @property
    def source(self):
        return self.section

    @property
    def target(self):
        return self.card.source + "." + self.card.target


def topic_cards(section, medium, *, complete=False):
    if section == "verb":
        b = extensions.verb_bank(complete)
        for source, targets in [(("base",), tuple(verbs.LABELS)[1:]), (("masu",), ("base",))]:
            yield from b.cards(verbs.Options(medium=medium, sources=source, targets=targets,
                                            hints=True, blank="whole"))
        # Audio blanks must not disclose the written prompt.
        if medium != "audio":
            yield from b.cards(verbs.Options(targets=("masu", "te", "ta", "nai", "ba"),
                                             hints=True, blank="tail"))
        yield from extensions.cards(medium, complete=complete)
    elif section in ("adjective", "noun"):
        groups = ("n",) if section == "noun" else ("i", "na")
        b = predicates.Bank(extensions.terms(complete))
        yield from b.cards(predicates.Options(groups=groups, medium=medium, targets=tuple(predicates.LABELS)))
        yield from extensions.formal_cards(section, medium, complete=complete)
    elif section == "number":
        direction = {"text": "read", "audio": "hear", "mixed": "mixed"}[medium]
        yield from numbers.Bank().cards(numbers.Options(direction=direction))
    else:
        module = PAIRED[section]
        b = module.Bank() if complete else module.installed_bank()
        yield from b.cards(module.Options(medium=medium))


def topics(o):
    return (extensions.section(o.focus),) if o.focus else o.topics


def stream(section, o, complete=False):
    if o.focus:
        return extensions.cards(o.medium, focus=o.focus, complete=complete)
    return topic_cards(section, o.medium, complete=complete)


def capacity(options, cache):
    """Count distinct prompts, stopping once the largest possible round is guaranteed."""
    total = 0
    for section in topics(options):
        key = section, options.medium, options.focus
        if key not in cache:
            seen = set()
            for card in stream(section, options):
                seen.add(session.signature(Ticket(section, card)))
                if len(seen) == max(COUNTS):
                    break
            cache[key] = len(seen)
        total += cache[key]
        if total >= max(COUNTS):
            return max(COUNTS)
    return total


def preview(options):
    """Inspect each selected topic separately, even when a previous one fills the round."""
    rows = []
    for section in topics(options):
        try:
            size = capacity(replace(options, topics=(section,)), {})
        except ValueError:
            size = None
        rows.append((section, size))
    cap = max(COUNTS)
    known = sum(size or 0 for _, size in rows)
    if known >= cap:
        return rows, cap
    return rows, None if any(size is None for _, size in rows) else known


def balanced(pool, count, rng, plan=None):
    """Rotate sections and rules. Changing display mode never buys another copy."""
    queues = defaultdict(list)
    for t in pool:
        queues[t.section].append(t)
    order = list(queues)
    rng.shuffle(order)
    room = {k: len(set(map(session.signature, queues[k]))) for k in order}
    quotas = dict.fromkeys(order, 0)
    for _ in range(min(count, sum(room.values()))):
        key = min((k for k in order if quotas[k] < room[k]), key=quotas.get)
        quotas[key] += 1
    batches = [session.choices(queues[k], quotas[k], rng, plan) for k in order]
    chosen = []
    for i in range(count):
        for batch in batches:
            if len(batch) > i:
                chosen.append(batch[i])
                if len(chosen) == count:
                    return chosen
    return chosen


def with_reserves(cards, pool):
    """Keep only a few unused examples per selected direction in memory."""
    index = {c.key: c for c in cards}
    slots = {skill(c): 4 for c in cards if not c.shared}
    for c in pool:
        key = skill(c)
        if slots.get(key) and c.key not in index:
            index[c.key] = c
            slots[key] -= 1
    return index


class Bank:
    def candidates(self, o, rng=None, plan=None):
        rng = rng or Random()
        result = []
        for section in topics(o):
            # Keep the full teaching catalogues out of round state. Sample across each
            # target before applying the shared rule, word and presentation rotation.
            buckets = defaultdict(list)
            for c in stream(section, o):
                buckets[c.target, c.script].append(c)
            for group in buckets.values():
                chosen = rng.sample(group, min(len(group), o.count))
                if len(group) > o.count:
                    # Multiple accepted spellings and display modes share a ticket.
                    seen = {session.signature(Ticket(section, c)) for c in chosen}
                    for c in group:
                        if len(seen) >= o.count:
                            break
                        signature = session.signature(Ticket(section, c))
                        if signature not in seen:
                            chosen.append(c)
                            seen.add(signature)
                if plan and plan.rules and len(group) > o.count:
                    # Sampling a large paradigm must not evict small weak families.
                    wanted = {}
                    for c in group:
                        ticket = Ticket(section, c)
                        evidence = plan.evidence(ticket)
                        if evidence and (evidence.errors or evidence.due(plan.day)):
                            key = skill(ticket)
                            if key not in wanted or plan.cooldown(ticket) < plan.cooldown(wanted[key]):
                                wanted[key] = ticket
                    result.extend(t for t in wanted.values() if t.card not in chosen)
                result.extend(Ticket(section, c) for c in chosen)
        return result

    def resume_index(self, r, complete=False):
        o = Options(**r["options"])
        wanted = set(r["keys"])
        result = {}
        for section in topics(o):
            prefix = section + ":"
            need = {k[len(prefix):] for k in wanted if k.startswith(prefix)}
            if not need:
                continue
            for c in stream(section, o, complete):
                if c.key in need:
                    result[prefix+c.key] = Ticket(section, c)
                    need.remove(c.key)
                    if not need:
                        break
        return result


def empty():
    return dict(session.empty(), options=asdict(Options()))


def validate(state, *, verify_cards=True):
    if isinstance(state, dict) and isinstance(state.get("round"), dict) and state["round"].get("version") != session.REVISION:
        raise ValueError("不支持此自由练习版本")
    session.validate(state, Options)
    r = state["round"]
    if not r:
        return
    if verify_cards:
        cards = session.resolve(r, Bank().resume_index(r, complete=True))
        # Old saved rounds may contain both directions of a regular pair.
        if len(set(map(session.directed_signature, cards))) != len(cards):
            raise ValueError("重复的自由练习题")
        if r["pos"] < len(cards):
            check_current(cards[r["pos"]], r)


def check_current(ticket, r):
    c = ticket.card
    if r["hint"] and not c.allow_hint or c.script != "audio" and (r["text"] or r["heard"] or r["replays"]):
        raise ValueError("无效的提示或听音状态")
    if ticket.section == "auxiliary" and c.source == "split":
        for value in (r["draft"], r["entered"]):
            root, tags = auxiliary.decode(value)
            if root and root not in c.roots():
                raise ValueError("无效的拆解")
    if (len(r["results"]) > r["pos"] and r["results"][-1] == "correct"
            and c.grade(r["entered"]) != "correct" and not extensions.legacy_answer(c, r["entered"])):
        raise ValueError("作答与判定不一致")
