"""Read-only recommendations over independent chapter, round and rule records."""
from dataclasses import dataclass

from ..predicate_drill import progress
from ..predicate_drill.forms import CHAPTERS
from ..predicate_drill.bank import source_for
from . import track
from .forms import LABELS
from .runtime import SECTIONS

BRANCHES = ("verb", "adjective", "noun")


@dataclass(frozen=True)
class Step:
    section: str
    chapter: str = ""
    focus: str = ""
    resume: bool = False

    @property
    def title(self):
        if self.focus:
            from ..free_drill.extensions import LABELS as extra
            return extra[self.focus]
        label = SECTIONS.get(self.section, "自由练习")
        if self.chapter:
            label += " · " + (LABELS if self.section == "verb" else CHAPTERS)[self.chapter]
        return label


def pending(state):
    r = state.get("round")
    return bool(r and r["pos"] < len(r["keys"]))


def catalogue(store, plan):
    """A saved chapter counts even if earlier versions recorded no dated attempts."""
    from ..free_drill import bank, extensions
    unfinished, learn, review = [], [], []
    totals = {}
    for section in ("free", *SECTIONS):
        key = (bank.KEY if section == "free" else progress.key_for(section, "drill")
               if section in BRANCHES[1:] else section + "_drill_v1")
        state = store.get_setting(key, {})
        if section == "free":
            mixed_medium = state.get("options", {}).get("medium", "mixed")
        if pending(state):
            unfinished.append(Step(section, resume=True))
        if section not in BRANCHES:
            continue
        verb = section == "verb"
        data = store.get_setting(track.KEY if verb else progress.key_for(section, "track"), {"lessons": {}})
        chapters = {k: (k,) for k in LABELS} if verb else progress.lessons(section)
        selected = state.get("options", {}).get("medium", "text")
        done = 0
        for i, (key, targets) in enumerate(chapters.items()):
            item = data["lessons"].get(key)
            if item and pending(item["practice"]):
                unfinished.append(Step(section, key, resume=True))
            passed = item and (len(item["words"]) == track.GOAL if verb else progress.summary(item, targets)[1])
            step = Step(section, key)
            if passed:
                done += 1
            else:
                learn.append((i, step))
            for rule, e in plan.rules.items():
                sec, source, target, _, medium = rule.split("|")
                if sec != section or target not in targets or selected not in (medium, "mixed"):
                    continue
                origin = ("masu" if key == "base" else "base") if verb else source_for("auto", target)
                if source == origin and (e.errors or e.due(plan.day)):
                    review.append((not e.errors, e.day, step))
        totals[section] = (done, len(chapters))
    for section in tuple(SECTIONS)[3:]:
        seen = [e for key, e in plan.rules.items() if key.startswith(section + "|")]
        if not seen:
            learn.append(({"contraction": 9, "auxiliary": 12, "honorific": 14}.get(section, 20), Step(section)))
        for e in seen:
            if e.errors or e.due(plan.day):
                review.append((not e.errors, e.day, Step(section)))
    for focus in extensions.LABELS:
        step = Step("free", focus=focus)
        seen = [e for key, e in plan.rules.items() if key.split("|")[2] == focus
                and key.split("|")[1] in ("convert", "restore")
                and mixed_medium in ("mixed", key.split("|")[-1])]
        if not seen:
            learn.append((8 if focus in extensions.DIRECT else 13, step))
        for e in seen:
            if e.errors or e.due(plan.day):
                review.append((not e.errors, e.day, step))
    fresh = min(learn, key=lambda x: x[0])[1] if learn else None
    revisit = min(review, key=lambda x: x[:2])[2] if review else None
    pick = (fresh or revisit) if plan.breadth else (revisit or fresh)
    return unfinished, pick or Step("free"), totals, bool(revisit and pick == revisit)
