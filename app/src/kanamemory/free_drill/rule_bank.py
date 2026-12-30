"""Selection over real, unambiguous free-drill tickets. Never manufacture an extra word."""
from collections import defaultdict
from functools import lru_cache

from ..content_caches import content_cache
from ..verb_drill import mastery
from . import bank, teaching
from .curriculum import GROUPS, classify


@content_cache
@lru_cache(maxsize=3)
def catalogue(section, complete=False):
    result = defaultdict(list)
    for card in bank.topic_cards(section, "text", complete=complete):
        slot = classify(section, card)
        if slot:
            result[slot[0]].append((slot[1], bank.Ticket(section, card)))
    return result


def load(group, complete=False):
    rows = catalogue(group.section, complete).get(group.key)
    if not rows:
        raise ValueError("当前学习包缺少这组的练习词，请先选择其他组。")
    return rows


def identity(ticket):
    item = ticket.item
    return getattr(item, "word", mastery.word(ticket))


def rank(ticket, plan):
    c = ticket.card
    if ticket.section == "auxiliary":
        return len(c.solutions[0].tags), plan.cooldown(ticket)
    return plan.cooldown(ticket), len(c.given.kana)


def order(rows, rng, plan):
    pool = list(rows)
    rng.shuffle(pool)
    pool.sort(key=lambda pair: rank(pair[1], plan))
    return pool


# A unique exception cannot transfer to invented siblings. Contrast it with the
# matching regular endings instead, and keep this distinct in both UI and evidence.
CONTRASTS = {"aru": ("godan", "る"), "iku": ("く", "く"), "kureru": ("ichidan", ""),
             "いい": ("i", "")}


def related(group):
    if group.variant not in CONTRASTS:
        return ()
    kind, _ = CONTRASTS[group.variant]
    return tuple(".".join((group.section, t, kind)) for t in
                 (group.endings if group.variant == "いい" else (group.target,)))


def lesson(group, rng, plan):
    """Reserve a different word for every trial before selecting demonstrations."""
    rows = order(load(group), rng, plan)
    if teaching.recall(group):
        # Within a memorisation set, short readings are not necessarily easier.
        rng.shuffle(rows)
        rows.sort(key=lambda pair: (plan.cooldown(pair[1]),
                                    group.variant == "native" and pair[1].item.value == 10))
    trials, examples, used = [], [], set()
    answers = set()
    for page in group.endings or ("",):
        candidates = [c for tag, c in rows if tag == page]
        if not candidates:
            raise ValueError(f"当前词库缺少「{page}」的可用题目。")
        if group.target == "te":
            candidates.sort(key=lambda x: x.card.target != ("te" if len(trials) % 2 == 0 else "ta"))
        trial = min(candidates, key=lambda c: c.answer in answers)
        trials.append(trial)
        used.add(identity(trial))
        answers.add(trial.answer)
        sample = None
        if not teaching.recall(group):
            sample = min((c for c in candidates if identity(c) not in used),
                         key=lambda c: c.answer in answers, default=None)
        examples.append(sample)
        if sample:
            used.add(identity(sample))
            answers.add(sample.answer)
    tail = mix(group, rows, trials, examples, rng, plan)
    return examples, trials, tail


def mix(group, rows, trials, examples, rng, plan, missed=()):
    """Choose by actual ending before word length. No inferred or synthetic forms."""
    used = {identity(c) for c in trials + examples if c}
    answers = {c.answer for c in trials + examples if c}
    fresh = []
    extra = [c for _, c in rows if identity(c) not in used]
    if group.variant in CONTRASTS:
        _, regular = CONTRASTS[group.variant]
        extra = [c for key in related(group) for page, c in order(load(GROUPS[key]), rng, plan)
                 if page == regular and identity(c) not in used]

    def ending(c):
        if group.endings and group.section == "verb":
            return c.item.kind if group.variant == "irregular" else c.item.kana[-1]
        return mastery.family(c)

    weak = {ending(c) for c in missed}
    # The only word for some endings (e.g. 来る) has no new sibling.
    retry = next((t for t in missed if not any(ending(c) == ending(t) for c in extra)), None)
    if group.variant == "iku":
        retry = None
    rotation = list(dict.fromkeys(ending(c) for c in extra))
    rng.shuffle(rotation)
    rank_by_end = {end: i for i, end in enumerate(rotation)}
    for _ in range(3 - int(bool(retry))):
        if not extra:
            break
        # Multi-ending groups can jump directly to the mix. Cover て and た
        # in the mix itself, even if neither trial was attempted.
        targets = {v.card.target for v in (fresh if group.target == "te" and group.endings else trials + fresh)}
        covered = {ending(v) for v in fresh}

        def priority(c):
            family = ending(c)
            evidence = plan.evidence(c)
            return (group.target == "te" and c.card.target in targets,
                    family in covered, family not in weak,
                    c.answer in answers, not (evidence and evidence.errors),
                    plan.cooldown(c), rank_by_end[family])

        chosen = min(extra, key=priority)
        fresh.append(chosen)
        answers.add(chosen.answer)
        extra = [c for c in extra if identity(c) != identity(chosen)]
    if group.variant == "iku":
        fresh.append(next(c for _, c in rows if c.card.target == "ta"))
    rng.shuffle(fresh)
    if retry:
        fresh.append(retry)
    return fresh


def adapt(group, r, n, examples, index, rng, plan):
    """Change only the unseen tail, once at the trial boundary."""
    trials = [index[k] for k in r["keys"][:n]]
    missed = [t for t, result in zip(trials, r["results"]) if result not in ("correct", "skip")]
    if not missed:
        return r
    if teaching.recall(group):
        # Retain the previewed word list, spacing a missed item behind two other words.
        keys = r["keys"][:]
        if len(keys) - n >= 3:
            keys[-1] = missed[0].key
        return dict(r, keys=keys)
    rows = order(load(group), rng, plan)
    tail = mix(group, rows, trials, [index.get(k) for k in examples], rng, plan, missed)
    if len(tail) != len(r["keys"]) - n:
        return r
    index.update((c.key, c) for c in tail)
    return dict(r, keys=r["keys"][:n] + [c.key for c in tail])


def review(keys, rng, plan, marks=None):
    """One ticket per learned group in comprehensive review, up to five for a single group."""
    seen, result = set(), []
    for key in keys:
        rows = order(load(GROUPS[key]), rng, plan)
        evidence = (marks or {}).get(key, {})
        rows.sort(key=lambda r: (evidence.get(teaching.focus(GROUPS[key], r[1])) != "weak",
                                 identity(r[1]) in seen, plan.priority(r[1], len(result))))
        selected = set()
        for _, c in rows:
            token = identity(c) if GROUPS[key].target != "good" else c.key
            if token in selected:
                continue
            selected.add(token)
            result.append(c)
            seen.add(identity(c))
            if len(selected) == (5 if len(keys) == 1 else 1):
                break
    if len(keys) > 1:
        rng.shuffle(result)
    return result


def resolve(keys, groups, complete=False):
    wanted, result = set(keys), {}
    targets = set(groups)
    for group in groups:
        targets.update(related(GROUPS[group]))
    for key in sorted(targets):
        for _, ticket in load(GROUPS[key], complete):
            if ticket.key in wanted:
                result[ticket.key] = ticket
    if len(result) != len(wanted):
        raise ValueError("本轮题目在当前学习包中不可用，原进度已保留。")
    return result
