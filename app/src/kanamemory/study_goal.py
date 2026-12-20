"""A bounded native study sitting, independent of the short-lived dispatch plans.

A unit is one lesson and one ability. Replacing a question, sealing another
queue, or a newly due review cannot silently move the finish line.
"""
from dataclasses import dataclass, field
from itertools import chain, islice
import json


def slot(q):
    return q.get("target_id") or q.get("content_id"), q.get("ability")


def action(q):
    mode = q.get("input_mode", "choice")
    return "text" if mode in ("text", "typing", "free_text") else mode


def displayed_choices(q, attempt):
    """Permute the visual buttons only. The option payload and grading stay immutable."""
    values = q.get("choices") or []
    if (attempt and not q.get("bridge_key") and len(values) > 1 and q.get("kind") in {
            "grammar_cloze", "vocab_audio_meaning", "vocab_listening", "vocab_meaning", "vocab_usage"}
            and not any(ch in str(q.get("task", "")) + str(q.get("prompt", "")) + str(q.get("feedback", ""))
                        for ch in ("①", "②", "选项A", "选项B", "第一项", "第二项", "以上"))):
        offset = attempt % len(values)
        return values[offset:] + values[:offset]
    return values


def reading_recall(q):
    return (q.get("kind") == "vocab_recall" and
            ((q.get("practice") or {}).get("task_family") == "kana_reading_recall"
             or q.get("task") in ("写出对应的日语假名读音。", "写出该词的平假名读音（只写平假名）。")))


@dataclass
class Goal:
    targets: frozenset
    modes: dict = field(default_factory=dict)
    first_units: dict = field(default_factory=dict)
    completed: set = field(default_factory=set)
    seen: set = field(default_factory=set)
    streak: int = 0
    last: str = ""
    recent: list = field(default_factory=list)
    window: object = None

    def complete(self, q):
        if q.get("guided") or q["id"] in self.seen:
            return
        self.seen.add(q["id"])
        if self.window is not None:
            self.window.shown(q)
            self.window.complete(slot(q))
        if slot(q) in self.targets:
            self.completed.add(slot(q))
        op = action(q)
        self.streak = self.streak + 1 if op == self.last else 1
        self.last = op
        self.recent = [*self.recent[-4:], slot(q)[0]]

    @property
    def done(self):
        return self.completed == self.targets

    def caption(self):
        extra = len(self.seen) - len(self.completed)
        return (f"本轮已完成 {len(self.completed)} / {len(self.targets)} 项"
                + (f" · 回访等 {extra} 题" if extra else ""))

    def first_checks(self):
        """Reserve one turn in four for an untouched dimension in this sitting."""
        if len(self.seen) % 4 != 2:
            return ()
        pending = [(key, uid) for key, uid in self.first_units.items() if key not in self.completed]
        from collections import Counter
        debt = Counter(key[0] for key, _ in pending)
        pending.sort(key=lambda pair: (pair[0][0] in self.recent, -debt[pair[0][0]]))
        return tuple(uid for key, uid in pending if key[0] not in self.recent)

    def order(self, rows, tier):
        """Move a comparable peer forward. The caller still applies every eligibility gate."""
        stream = iter(rows)
        window = list(islice(stream, 24))
        eligible = []
        for i, row in enumerate(window):
            key = row["content_id"], row["ability"]
            if (row["result_json"] is not None or row["draft_json"] not in ("{}", None)
                    or not row["instruction_ready"]):
                break
            if key not in self.targets or key in self.completed:
                continue
            if not eligible:
                first_tier = tier(row)
                if first_tier < 3:
                    break
            if tier(row) == first_tier:
                eligible.append((i, key))
        if eligible:
            first = eligible[0][0]

            def cost(entry):
                i, (cid, _) = entry
                mode = self.modes.get(window[i]["question_id"])
                alternate = self.streak >= 3 and mode is not None and mode != self.last
                return cid in self.recent, not alternate, i

            best = min(eligible, key=cost)[0]
            if best != first:
                window.insert(first, window.pop(best))
        return chain(window, stream)


def check_peer(app, head, now, read, skipped):
    """The first-check query keeps all ordinary question and prerequisite gates."""
    goal = current(app.store)
    if (not goal or not head or head.get("type") != "question" or head.get("draft") or head.get("result")
            or head.get("word_focus") or head.get("input_recovery")):
        return None
    units = goal.first_checks()
    if not units:
        return None
    peer = app.learning_store.current(app.learning_preferences()["enabled"], now=now, fair_new=True,
                                      projection=read, first_checks=units, skip_teaching_ids=skipped)
    if (peer and peer.get("type") == "question" and not peer.get("draft") and not peer.get("result")
            and not peer.get("input_recovery") and slot(peer["question"]) in goal.first_units):
        return peer
    return None


def current(store):
    if getattr(store, "practice_lane", "main") == "main":
        return getattr(store, "_study_goal", None)
    return None


def disarm(app):
    store = getattr(app, "store", None)
    if getattr(store, "_study_goal", None) or getattr(store, "_start_study_goal", False):
        store._study_goal = None
        store._start_study_goal = False
        store._goal_opening = {}


def arm(app):
    from .extra_practice_runtime import manages_round
    store = getattr(app, "store", None)
    if store is not None and getattr(app, "_native_ui", None) is not None and not manages_round(app):
        store._goal_opening = {}
        store._study_goal = None
        store._start_study_goal = True


def open_card(app, question):
    store = getattr(app, 'store', None)
    if not getattr(store, "_start_study_goal", False) or question.get("guided"):
        return
    from .day0_practice import is_day0_question
    from .extra_practice_runtime import manages_round
    from .home_runtime import _header_filter
    from .domain import _utc
    if is_day0_question(question) or manages_round(app) or getattr(store, "practice_lane", "main") != "main":
        return
    from .course_candidates import pending
    opening = store._goal_opening
    opening[question["id"]] = slot(question)
    batch = pending(store)
    if batch and any(not f.done() for f in batch.lessons.values()):
        # Do not stall a newly opened editor on the remaining lessons.
        return
    rows = []
    app.learning_store._counts(tuple(app.learning_preferences()["enabled"]), _utc(None),
                               serve=_header_filter(app), ready_rows=rows, for_goal=True)
    keys = {(r["content_id"], r["ability"]) for r in rows}
    keys.update(opening.values())
    questions = {r["question_id"]: json.loads(r["snapshot_json"]) for r in rows}
    modes = {qid: action(q) for qid, q in questions.items()}
    fresh = {(r["content_id"], r["ability"]): r["unit_id"] for r in rows if not r["review_count"]}
    goal = Goal(frozenset(keys), modes, fresh)
    from .bridge_dispatch import Window, mode
    policy = mode(store)
    if policy != "off":
        goal.window = Window.from_questions(policy, questions)
    for qid, unit in opening.items():
        if qid != question["id"]:
            goal.completed.add(unit)
            goal.seen.add(qid)
    store._study_goal = goal
    store._goal_opening = {}
    store._start_study_goal = False


def pause(app, goal, due=None):
    """A drained dispatch batch is not the end of the sitting."""
    from datetime import datetime
    from math import ceil
    from .domain import _utc
    from .next_step.display import WAIT_PAGE
    from .study_goal_ui import pause_rows
    if goal.done:
        return close(app, goal)
    seconds = None
    if due:
        instant = datetime.fromisoformat(due) if isinstance(due, str) else due
        seconds = max(1, ceil((instant - _utc(None)).total_seconds()))

    def resume(widget=None):
        if current(app.store) is goal and app.page == WAIT_PAGE:
            from .practice_round import restart
            restart(app.store, lane="main")
            app.continue_study_path(widget, _checkpoint_saved=True)

    app.screen(WAIT_PAGE, "本轮稍候", *pause_rows(goal, seconds, resume, app.leave_learning))
    if seconds and seconds <= 60:
        app.arm_learning_wait(due)


def close(app, goal):
    from .study_goal_ui import goal_rows
    from .practice_round import mark_finished
    from .next_step.display import DONE_PAGE
    from .home_runtime import _header_filter
    from .domain import _utc
    store = app.store
    store._study_goal = None
    store._start_study_goal = False
    mark_finished(store)
    counts = app.learning_store._counts(tuple(app.learning_preferences()["enabled"]), _utc(None),
                                        serve=_header_filter(app))
    from .home_runtime import home_service
    ready = counts["ready"] + len(home_service(app).unqueued_due())
    def more(widget=None):
        if app.store is store and app.page == DONE_PAGE:
            arm(app)
            app.continue_study_path(widget)
    app.screen(DONE_PAGE, "本轮完成", *goal_rows(goal, ready, more, app.leave_learning))
