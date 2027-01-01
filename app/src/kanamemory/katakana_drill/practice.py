"""Schedule mixed rounds from drill progress and local exclusions."""
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
import json

from ..spelling_input import KEYBOARD, MODES, TAP
from ..verb_drill import session
from ..verb_drill.mastery import INTERVALS
from .bank import AXES, RULES
from .grading import Grade, evidence, grade, inputs
from .integrity import DIGEST, HISTORY, LAST_DAY, check_history, check_round

KEY = "katakana_drill_v1"


@dataclass(frozen=True)
class Options:
    axes: tuple = ("rule", "spelling")
    rules: tuple = ()
    count: int = 12
    practice: str = "mixed"
    no_text: bool = False
    breadth: bool = True

    def __post_init__(self):
        for key, valid in (("axes", AXES), ("rules", RULES)):
            value = getattr(self, key)
            if (not isinstance(value, (list, tuple)) or len(set(value)) != len(value)
                    or not set(value).issubset(valid)):
                raise ValueError("专项范围无效")
            object.__setattr__(self, key, tuple(value))
        if (not self.axes or self.practice not in ("mixed", "repair", "guided")
                or type(self.count) is not int or not 1 <= self.count <= 60
                or type(self.no_text) is not bool or type(self.breadth) is not bool):
            raise ValueError("专项设置无效")


def empty():
    return {"options": asdict(Options()), "round": None, "counts": {}, "progress": {}, "recent": [],
            "observations": []}


def _hash(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def target(card):
    e = card.entry
    return _hash(e.course_id, e.sense_id, e.reading_id)


def direction(card):
    if card.axis == "rule":
        return "rule/" + card.rule_id
    if card.axis == "restore" and card.entry.focus_sense_id != card.entry.sense_id:
        return "restore/" + _hash(target(card), card.entry.focus_sense_id, card.restore, card.answers)
    return card.axis + "/" + _hash(target(card), card.restore, card.answers)


@dataclass(frozen=True)
class Record:
    attempts: int = 0
    correct: int = 0
    independent: int = 0
    pending: bool = False
    last: str = ""
    day: int = 0
    streak: int = 0
    proof_day: int = 0
    proof: str = ""

    def update(self, card, event, day):
        ok = event["result"] == "correct"
        # A typed segment can demonstrate its rule, never the entire word.
        proof = ok and (event["independent"] or (
            card.axis == "rule" and event["cue"] == "segment" and not event["hint"]))
        word = target(card)
        new_day = proof and day > self.proof_day and (card.axis != "rule" or word != self.proof)
        # Fixing a choice ends local correction. It does not advance independent recall.
        repaired = proof or ok and event["method"] == "choice"
        return Record(self.attempts + 1, self.correct + ok, self.independent + proof,
                      not ok or self.pending and not repaired, word, day,
                      (self.streak + new_day) if ok else 0,
                      (day if new_day else self.proof_day) if ok else 0,
                      (word if new_day else self.proof) if ok else "")

    def due(self, day):
        if not self.streak:
            return self.day < day
        return day >= self.proof_day + INTERVALS[min(self.streak - 1, len(INTERVALS) - 1)]


def observations(state, index, paused):
    """Read-only projection. Rebind using the full card fingerprint, never a bare task ID."""
    r = state["round"]
    result = []
    totals = Counter()
    for token, digest, day, method, outcome, no_text, hint in state.get("observations", ()):
        card = index.get(digest)
        if not card or card.entry.course_id in paused:
            continue
        if method not in inputs(card, no_text=no_text):
            raise ValueError("题目与作答方式不符")
        event = evidence(card, token, Grade(outcome, ""), method, no_text=no_text, hint=hint)
        if token == f'{r["id"]}.{r["pos"]}':
            current(state, index)
        key = direction(card)
        record = Record(**state["progress"].get(key, {}))
        correct = outcome == "correct"
        totals[key, correct] += 1
        totals[key, "solo"] += correct and event["independent"]
        if (totals[key, correct] > (record.correct if correct else record.attempts - record.correct)
                or totals[key, "solo"] > record.independent or day > record.day):
            raise ValueError("作答凭据与专项进度不符")
        result.append(dict(event, study_day=day))
    return result


def validate(state):
    try:
        if (not isinstance(state, dict) or set(state) | {"observations"} != set(empty())
                or state["counts"] or set(state["options"]) != set(Options.__dataclass_fields__)):
            raise ValueError
        session.validate({k: state[k] for k in session.FIELDS}, Options)
        check_round(state["round"], state["options"])
        if (not isinstance(state["progress"], dict) or len(state["progress"]) > 20000
                or not isinstance(state["recent"], list) or len(state["recent"]) > 12
                or any(not DIGEST(w) for w in state["recent"])):
            raise ValueError
        fields = vars(Record())
        for key, row in state["progress"].items():
            axis, _, value = key.partition("/")
            if (axis not in AXES or (value not in RULES if axis == "rule" else not DIGEST(value))
                    or not isinstance(row, dict) or row.keys() != fields.keys()
                    or any(type(v) is not type(fields[k]) or type(v) is int and v < 0 for k, v in row.items())):
                raise ValueError
            e = Record(**row)
            if (not 0 <= e.streak <= e.independent <= e.correct <= e.attempts or not e.attempts
                    or not 1 <= e.day <= LAST_DAY or not DIGEST(e.last)
                    or (not DIGEST(e.proof) if e.streak else e.proof != "")
                    or bool(e.streak) != bool(e.proof_day) or e.proof_day > e.day
                    or e.pending and (e.streak or e.correct == e.attempts)):
                raise ValueError
        check_history(state)
    except (TypeError, AttributeError, KeyError, ValueError):
        raise ValueError("片假名专项记录无效，原记录已保留") from None


def select(state, index, options, day, *, paused=()):
    """One opportunity per word per round. Reserve alternating new and review slots."""
    blocked = set(paused)
    pool = []
    for card in index.values():
        if card.axis not in options.axes or card.entry.course_id in blocked:
            continue
        if options.rules and not set(options.rules).intersection(
                (card.rule_id,) if card.axis == "rule" else card.entry.rules):
            continue
        if not inputs(card, no_text=options.no_text):
            continue
        key, word = direction(card), target(card)
        row = Record(**state["progress"].get(key, {}))
        if options.practice == "repair" and not row.pending:
            continue
        if options.practice == "guided" and row.attempts and not row.pending and not row.due(day):
            continue
        pool.append((card, word, key, row))
    selected, used, axes = [], Counter(), Counter()
    while pool and len(selected) < options.count:
        new_first = len(selected) % 2 == int(not options.breadth)

        def rank(pair):
            card, word, key, row = pair
            if not row.attempts:
                tier = 0 if new_first else 2
            elif row.pending:
                tier = 1 if new_first else 0
            elif row.due(day):
                tier = 2 if new_first else 1
            else:
                tier = 3
            return (tier, used[key], axes[card.axis], word == row.last,
                    word in state["recent"], row.day, bool(card.choices), card.task_id)

        card, _, key, _ = min(pool, key=rank)
        selected.append(card)
        used[key] += 1
        axes[card.axis] += 1
        pool = [x for x in pool if x[0].entry.course_id != card.entry.course_id
                and x[0].entry.reading != card.entry.reading]
    return selected


def start(state, cards, options, mode=KEYBOARD):
    if mode not in MODES or not cards or len(cards) > options.count or any(
            c.axis not in options.axes or not inputs(c, no_text=options.no_text) for c in cards):
        raise ValueError("当前设置下没有可用练习")
    new = session.start({**state, "options": asdict(options)}, cards, mode, options)
    new.setdefault("observations", [])
    new["round"]["script"] = "katakana"
    return new


def current(state, index):
    r = state["round"]
    if not r or r["pos"] == len(r["keys"]):
        return None
    if r["keys"][r["pos"]] not in index:
        raise ValueError("题目已经更新，请重新选一组。原进度已保留。")
    card = index[r["keys"][r["pos"]]]
    modes = inputs(card, no_text=r["options"]["no_text"])
    if card.axis not in r["options"]["axes"] or not modes:
        raise ValueError("题目与设置不匹配")
    answered = r["pos"] < len(r["results"])
    if (r["heard"] and not card.listening or card.listening and not r["heard"] and (answered or r["draft"])
            or card.choices and r["draft"] and r["draft"] not in card.choices):
        raise ValueError("题目与作答状态不符")
    if answered:
        outcome = r["results"][-1]
        if grade(card, r["entered"], reveal=outcome == "unknown").outcome != outcome:
            raise ValueError("答案与已保存的判分不符")
    return card, f'{r["id"]}.{r["pos"]}', r["mode"] if r["mode"] in modes else modes[0]


def edit(state, index, token, value, mode, *, hint=False):
    r = state["round"]
    active = current(state, index)
    if not active or token != active[1] or r["pos"] != len(r["results"]):
        return state
    if active[0].listening and not r["heard"]:
        raise ValueError("请先听读音")
    if mode not in inputs(active[0], no_text=r["options"]["no_text"]) or len(value) > 256:
        raise ValueError("输入方式或长度无效")
    # Seeing the six-key panel is already a cue, even if the user switches away before typing.
    assisted = r["hint"] or hint or mode == TAP or active[2] == TAP
    return {**state, "round": dict(r, draft=value, mode=mode if mode in MODES else r["mode"], hint=assisted)}


def submit(state, index, token, value, day, *, reveal=False, skip=False):
    active = current(state, index)
    r = state["round"]
    if not active or token != active[1] or r["pos"] != len(r["results"]):
        return state, None
    card, _, method = active
    if skip:
        skipped = dict(r, results=r["results"] + ["skip"])
        return session.advance({**state, "round": skipped}), None
    if card.listening and not r["heard"]:
        raise ValueError("请先听读音，播放失败可跳过")
    result = grade(card, value, reveal=reveal)
    event = evidence(card, token, result, method, no_text=r["options"]["no_text"], hint=r["hint"])
    key = direction(card)
    old = Record(**state["progress"].get(key, {}))
    record = old.update(card, event, max(day, old.day))
    saved = dict(r, results=r["results"] + [result.outcome], draft="", entered="" if reveal else value,
                 mode=method if method in MODES else r["mode"])
    recent = state["recent"] if card.axis == "restore" else [*state["recent"], target(card)][-12:]
    trace = [token, r["keys"][r["pos"]], day, method, result.result, event["mode"] == "no_text", r["hint"]]
    new = {**state, "round": saved, "recent": recent, "progress": {**state["progress"], key: asdict(record)}}
    if "observations" in state or not r["results"]:
        new["observations"] = [*state.get("observations", []), trace][-HISTORY:]
    return new, event
