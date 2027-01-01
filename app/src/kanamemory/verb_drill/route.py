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
    topic: str = ""

    @property
    def title(self):
        if self.focus:
            from ..free_drill.extensions import LABELS as extra
            prefix = ("特殊词" if self.focus.startswith("exception_") else
                      "な形容词" if self.focus.startswith("adjective_") else
                      "名词" if self.focus.startswith("noun_") else "")
            return (prefix + " · " if prefix else "") + extra[self.focus]
        label = SECTIONS.get(self.section, "自由练习")
        if self.topic:
            if self.section == "number":
                from ..number_drill.readings import GROUPS
                return label + " · " + GROUPS[self.topic]
            from ..free_drill.bank import PAIRED
            return label + " · " + PAIRED[self.section].Options.topics[self.topic]
        if self.chapter:
            label += " · " + (LABELS if self.section == "verb" else CHAPTERS)[self.chapter]
        return label


def pending(state):
    r = state.get("round")
    return bool(r and r["pos"] < len(r["keys"]))


def _step(token):
    family, key = token.split(".")
    if family == "f":
        return Step("free", focus=key)
    if family in ("v", "a", "n"):
        return Step(BRANCHES[("v", "a", "n").index(family)], chapter=key)
    return Step(family, topic=key)


def _stage(name, keys):
    return name, tuple(map(_step, keys.split()))


# Presentation order only. Saved chapters, targets and evidence keys stay stable.
STAGES = (
    _stage("01 · 词类与基本换段",
           "v.masu f.stem v.base a.01 n.01"),
    _stage("02 · 肯否、礼貌与时态",
           "v.masen v.mashita v.masendeshita v.nai a.02 n.02 v.nakatta a.03 n.03 a.04 n.04 a.05 "
           "n.05 auxiliary.basic"),
    _stage("03 · て形与た形",
           "v.te v.ta a.06 n.06 f.naide f.nakute f.tara f.tari"),
    _stage("04 · 完整形与口语缩约",
           "f.iru contraction.ongoing f.shimau contraction.finish f.oku contraction.prepare f.miru "
           "f.iku f.kuru f.aru"),
    _stage("05 · 词干与意向",
           "auxiliary.want f.mashou v.vol a.07 n.07 a.08 a.14 n.14 a.15"),
    _stage("06 · 条件与相似接续",
           "v.ba f.nakereba contraction.duty a.09 n.09 a.10 n.10 a.11 n.11 a.12 n.12 a.13 n.13 "
           "auxiliary.guess a.16 n.16 a.17 n.17 a.18 n.18 contraction.ending contraction.ban "
           "contraction.chain"),
    _stage("07 · 语态与多层拆解",
           "v.potential v.passive v.causative auxiliary.voice v.causative_passive auxiliary.layers "
           "v.imperative v.prohibition"),
    _stage("08 · 特殊词与敬语",
           "f.exception_polite f.exception_negative f.exception_join f.exception_past "
           "honorific.polite honorific.respect honorific.humble honorific.formal honorific.naru "
           "honorific.suru honorific.reru honorific.benefit contraction.rough"),
    _stage("09 · 书面体",
           "a.19 n.19 f.adjective_past f.noun_past f.adjective_negative f.noun_negative "
           "f.adjective_past_negative f.noun_past_negative"),
    _stage("A · 数字与助数词",
           "number.number number.people number.age number.calendar number.clock number.length "
           "number.objects number.sound"),
    _stage("B · 复合词音变",
           "compound.steady compound.stop compound.rendaku compound.semi compound.both "
           "compound.variants"),
    _stage("C · 派生构词",
           "derivation.noun derivation.kata derivation.sa derivation.mi derivation.easy "
           "derivation.hard derivation.zurai derivation.ease derivation.difficulty derivation.maru "
           "derivation.meru derivation.garu derivation.rashii derivation.ppoi derivation.teki "
           "derivation.sei"),
)

CORE_STAGES = 7
POSITION = {step: i for i, (_, steps) in enumerate(STAGES) for step in steps}


def chapters(section):
    return tuple(s.chapter for s in POSITION if s.section == section and s.chapter)


def pending_step(section, state):
    r = state["round"]
    opts = r.get("options", {})
    groups = opts.get("groups", ())
    topic = groups[0] if section == "number" and len(groups) == 1 else opts.get("topic", "")
    return Step(section, focus=opts.get("focus", ""), resume=True, topic="" if topic == "all" else topic)


def progress_keys():
    """Only the rounds and chapters projected onto this route, including mixed practice."""
    from ..free_drill import bank
    yield "free", bank.KEY, None
    for section in SECTIONS:
        if section in progress.BRANCHES:
            yield section, progress.key_for(section, "drill"), progress.key_for(section, "track")
        else:
            yield section, section + "_drill_v1", track.KEY if section == "verb" else None


def inventory(store, plan, *, independent=None):
    """Read one snapshot. Topic exposure is distinct from a passed chapter or an independent answer."""
    unfinished, totals, passed, media = [], {}, set(), {}
    for section, key, chapters_key in progress_keys():
        state = store.get_setting(key, {})
        if pending(state):
            unfinished.append(pending_step(section, state))
        media[section] = state.get("options", {}).get("medium", "mixed" if section == "free" else "text")
        if not chapters_key:
            continue
        verb = section == "verb"
        data = store.get_setting(chapters_key, {"lessons": {}})
        units = {k: (k,) for k in LABELS} if verb else progress.lessons(section)
        done = 0
        for key, targets in units.items():
            item = data["lessons"].get(key)
            if item and pending(item["practice"]):
                unfinished.append(Step(section, key, resume=True))
            if item and (len(item["words"]) == track.GOAL if verb else progress.summary(item, targets)[1]):
                passed.add(Step(section, key))
                done += 1
        totals[section] = (done, len(units))

    reviews, seen = [], set()
    targets = {(sec, t): Step(sec, k) for sec in BRANCHES[1:]
               for k, ts in progress.lessons(sec).items() for t in ts}
    for rule, evidence in plan.rules.items():
        sec, src, target, _, medium = rule.split("|")
        if sec in BRANCHES and src in ("convert", "restore") and Step("free", focus=target) in POSITION:
            step = Step("free", focus=target)
        elif sec == "verb":
            if src != ("masu" if target == "base" else "base"):
                continue
            step = Step(sec, target)
        elif sec in BRANCHES:
            if src != source_for("auto", target):
                continue
            step = targets.get((sec, target))
        else:
            step = Step(sec, topic=target)
        if step not in POSITION:
            continue
        if not step.topic and media[step.section] not in (medium, "mixed"):
            continue
        seen.add(step)
        if independent is not None and evidence.independent:
            independent.add(step)
        if evidence.errors or evidence.due(plan.day):
            reviews.append((not evidence.errors, evidence.day, step))
    return unfinished, totals, passed, seen, reviews


def catalogue(store, plan):
    unfinished, totals, passed, seen, reviews = inventory(store, plan)
    fresh = next((s for s in POSITION if s not in (passed if s.chapter else seen)), None)
    revisit = min(reviews, key=lambda x: x[:2])[2] if reviews else None
    pick = (fresh or revisit) if plan.breadth else (revisit or fresh)
    return unfinished, pick or Step("free"), totals, bool(revisit and pick == revisit)
