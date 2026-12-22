"""Read-only drill statistics. Keep the independent denominator separate from exposure."""
from collections import defaultdict
from dataclasses import dataclass

from . import mastery
from .coverage import NAMES
from .forms import LABELS, ROWS


@dataclass(frozen=True)
class Record:
    key: str
    direction: str
    family: str
    target: str
    evidence: mastery.Evidence

    @property
    def eligible(self):
        return self.family != "shared" and self.direction != "多层拆解"

    @property
    def caption(self):
        section, source, target, family, _ = self.key.split("|")
        if family == "shared":
            return "同音共答" if section == "verb" else "共用题面"
        if section == "verb":
            if source == "masu" and target == "base" and family in ROWS:
                return f"五段 · ～{ROWS[family][1]}ます → ～{family}"
            if family in ("むぶぬ", "うつる") and target in ("te", "ta"):
                ending = ("んで", "んだ") if family == "むぶぬ" else ("って", "った")
                return "・".join(family) + " → " + ending[target == "ta"]
            return NAMES.get(family, family) + " · " + LABELS.get(target, "变形")
        if section in ("adjective", "noun"):
            from ..predicate_drill.forms import LABELS as names
            return names.get(target, NAMES.get(family, "谓语变化"))
        from .runtime import SECTIONS
        return SECTIONS.get(section, self.direction)


def records(plan, step):
    from ..predicate_drill import progress
    targets = ()
    if step.chapter:
        targets = (step.chapter,) if step.section == "verb" else progress.lessons(step.section)[step.chapter]
    for key, e in plan.rules.items():
        sec, source, target, family, medium = key.split("|")
        if step.section != "free" and sec != step.section:
            continue
        if step.topic and target != step.topic:
            continue
        if targets and target not in targets or step.focus and target != step.focus:
            continue
        reverse = target in ("base", "plain") or source == "restore"
        direction = "多层拆解" if source == "split" else (
            ("听音" if medium == "audio" else "看词") + ("还原" if reverse else "变形"))
        yield Record(key, direction, family, target, e)


def counts(rows):
    eligible = [r for r in rows if r.eligible]
    done = sum(bool(r.evidence.proof_day) for r in eligible)
    return done, len(eligible), len(eligible) - done


def focus(rows, day):
    def order(row):
        e = row.evidence
        return not bool(e.errors), bool(e.proof_day), e.day, row.key
    return min((r for r in rows if r.eligible and (
        r.evidence.errors or not r.evidence.proof_day or r.evidence.due(day))), key=order, default=None)


def reflection(rows, section, proof):
    """Compare actual cards in presentation order, never infer cross-day mastery."""
    groups = defaultdict(list)
    for i, (card, result) in enumerate(rows):
        if result == "skip" or card.shared:
            continue
        key = mastery.skill(card, section)
        if result != "correct":
            groups[key].append(card)
        elif proof.get(i):
            for missed in groups[key]:
                if mastery.word(missed) != mastery.word(card):
                    return "换了一个词，独立答对了", (missed, card)
    for group in groups.values():
        if len(group) > 1:
            return "同一条规则，再练一次", tuple(group[:2])
    return None
