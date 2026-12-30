"""Optional work beyond a lesson's historical five-word milestone."""
from . import mastery, session

NAMES = {"ichidan": "一段", "suru": "する", "kuru": "来る", "iku": "行く", "aru": "ある",
         "i": "い形容词", "na": "な形容词", "n": "名词"}


def checks(pool, plan):
    """Only ask for distinctions this bank can actually test in the selected medium."""
    groups = {}
    for c in pool:
        if not c.shared:
            groups.setdefault(mastery.skill(c, plan.section), []).append(c)
    covered = transfer = weak = 0
    missing = []
    for key, items in groups.items():
        e = plan.rules.get(key)
        if e and e.errors:
            weak += 1
        if e and e.proof_day:
            covered += 1
            transfer += int(bool(e.transfers))
            if not e.due(plan.day):
                continue
        missing.append(items)
    return len(groups), covered, transfer, weak, missing


def supplement(missing, plan, rng):
    # No filling a short check with unrelated material. Avoid repeating a word
    # when both audio and text of a rule still need verification.
    groups = list(missing)
    rng.shuffle(groups)
    groups.sort(key=lambda cards: plan.priority(cards[0], int(plan.breadth)))
    cards, used = [], set()
    for group in groups:
        candidates = [c for c in group if session.signature(c) not in used]
        if not candidates:
            continue
        rng.shuffle(candidates)
        c = min(candidates, key=lambda c: (c.item in [p.item for p in cards], plan.cooldown(c)))
        cards.append(c)
        used.add(session.signature(c))
        if len(cards) == 3:
            break
    return cards
