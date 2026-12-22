"""Read-only presentation of the current recommendation, chapter and evidence."""
from dataclasses import dataclass
from ..predicate_drill import progress
from ..predicate_drill.forms import CHAPTERS
from . import coverage, mastery, route, track
from .forms import LABELS, inflect


@dataclass(frozen=True)
class Lesson:
    name: str
    position: int
    example: str
    speech: str
    passed: bool
    active: bool
    read: bool


def chapters(branch):
    verb = branch.section == "verb"
    reference = next((v for v in branch.bank.verbs if v.word == "読む"), None) if verb else None
    for i, k in enumerate(LABELS if verb else branch.units, 1):
        data = branch.progress
        raw = track.entry(data, k) if verb else progress.entry(data, k, branch.section)
        item = track.reading(raw, branch.lessons.get(k))
        if verb:
            passed = len(item["words"]) == track.GOAL
        else:
            passed = progress.summary(item, branch.units[k])[1]
        example = speech = ""
        if reference:
            a, b = inflect(reference, "masu" if k == "base" else "base"), inflect(reference, k)
            example, speech = a.written + " → " + b.written, a.kana + "。" + b.kana
        elif k in branch.lessons:
            examples = branch.lessons[k]["sections"][0]["examples"]
            if examples:
                a = examples[0]
                example = a["source"] + " → " + a["target"]
                speech = a["source_kana"] + "。" + a["target_kana"]
        yield k, Lesson((LABELS if verb else CHAPTERS)[k], i, example, speech, passed,
                        route.pending(item["practice"]), bool(k in branch.lessons and item["read"]))


def rule_counts(branch, plan, key):
    pool = list(branch.bank.cards(branch.chapter_options(key)))
    total, done, _, _, _ = coverage.checks(pool, plan)
    keys = {mastery.skill(c, branch.section) for c in pool if not c.shared}
    return done, total, len(keys & plan.rules.keys()) - done


def evidence(plan, step):
    targets = ()
    if step.chapter:
        targets = (step.chapter,) if step.section == "verb" else progress.lessons(step.section)[step.chapter]
    for key, e in plan.rules.items():
        sec, source, target, family, medium = key.split("|")
        if step.section != "free" and sec != step.section:
            continue
        if targets and target not in targets or step.focus and target != step.focus:
            continue
        reverse = target in ("base", "plain") or source == "restore"
        direction = "多层拆解" if source == "split" else (
            ("听音" if medium == "audio" else "看词") + ("还原" if reverse else "变形"))
        yield direction, family, e
