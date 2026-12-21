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
    carried: tuple = (0, 0)

    def replace_question(self, prior, question):
        """Refresh only the presentation metadata. The lesson/ability target is unchanged."""
        if prior not in self.modes:
            return
        del self.modes[prior]
        self.modes[question['id']] = action(question)
        if self.window is not None:
            self.window.replace_question(prior, question)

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

    def totals(self):
        prior, answers = self.carried
        return prior + len(self.completed), prior + len(self.targets), answers + len(self.seen)

    def caption(self):
        done, total, answers = self.totals()
        extra = answers - done
        return (f"本轮已完成 {done} / {total} 项"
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
        store._goal_carry = None
        store._goal_refilling = False


def arm(app, *, carry=None):
    from .extra_practice_runtime import manages_round
    store = getattr(app, "store", None)
    if store is not None and getattr(app, "_native_ui", None) is not None and not manages_round(app):
        store._goal_opening = {}
        store._study_goal = None
        store._start_study_goal = True
        store._goal_carry = carry
        store._goal_refilling = carry is not None


def opening_totals(store):
    """Committed work while the next set of question IDs is still being assembled."""
    if not getattr(store, "_start_study_goal", False) or getattr(store, "practice_lane", "main") != "main":
        return 0, 0
    done, answers = getattr(store, "_goal_carry", None) or (0, 0)
    opening = store._goal_opening
    return done + len(set(opening.values())), answers + len(opening)


def rated(app, question):
    """Count an opening answer on commit, never just because a different card appeared."""
    goal = current(app.store)
    if goal is not None:
        goal.complete(question)
        if goal.done:
            close(app, goal)
            return True
    elif getattr(app.store, "_start_study_goal", False) and not question.get("guided") and _normal(app):
        from .day0_practice import is_day0_question
        if not is_day0_question(question):
            app.store._goal_opening[question["id"]] = slot(question)
    return False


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
    batch = pending(store)
    if batch and any(not f.done() for f in batch.lessons.values()):
        # Do not stall a newly opened editor on the remaining lessons.
        return
    rows = []
    app.learning_store._counts(tuple(app.learning_preferences()["enabled"]), _utc(None),
                               serve=_header_filter(app), ready_rows=rows, for_goal=True)
    keys = {(r["content_id"], r["ability"]) for r in rows}
    keys.add(slot(question))
    keys.update(opening.values())
    questions = {r["question_id"]: json.loads(r["snapshot_json"]) for r in rows}
    modes = {qid: action(q) for qid, q in questions.items()}
    fresh = {(r["content_id"], r["ability"]): r["unit_id"] for r in rows if not r["review_count"]}
    goal = Goal(frozenset(keys), modes, fresh, carried=getattr(store, "_goal_carry", None) or (0, 0))
    from .bridge_dispatch import Window, mode
    policy = mode(store)
    if policy != "off":
        goal.window = Window.from_questions(policy, questions)
    goal.completed.update(opening.values())
    goal.seen.update(opening)
    store._study_goal = goal
    store._goal_opening = {}
    store._start_study_goal = False


def _remainder(app):
    from .home_runtime import _header_filter, home_service
    from .study_path_runtime import skipped_teaching_ids
    try:
        serve = _header_filter(app)
        with app.study_arrangement().serving(serve):
            ready, fresh = home_service(app).course_remainder(skipped_teaching_ids(app))
            return ready, fresh and not getattr(serve, "learned_only", False)
    except Exception as exc:
        # The last rating has committed. Keep an explicit retry if preview fails.
        from .diagnostic_events import record_error
        record_error("practice_rating", "read", exc)
        return None, False


def _refill(app, goal):
    """Start one new collection. Only an actual card can permit another automatic attempt."""
    from .practice_round import restart
    if goal is None:
        # Another introduction before the first formal question. Keep the
        # current opening intact, including ratings made during async work.
        app.store._goal_refilling = True
    else:
        done, _, answers = goal.totals()
        arm(app, carry=(done, answers))
    restart(app.store, lane="main")
    app.continue_study_path(_checkpoint_saved=True)


def _normal(app):
    from .extra_practice_runtime import manages_round
    store = getattr(app, "store", None)
    return (getattr(app, "_native_ui", None) is not None and store is not None
            and getattr(store, "practice_lane", "main") == "main"
            and not getattr(store, "_goal_refilling", False) and not manages_round(app))


def drained(app, due=None):
    """The queue can run dry before the first graded card, or between two goals."""
    store = getattr(app, "store", None)
    goal = current(store)
    if goal and goal.seen:
        pause(app, goal, due)
        return True
    if not (getattr(store, "_start_study_goal", False) or goal) or not _normal(app):
        return False
    ready, fresh = _remainder(app)
    if fresh:
        _refill(app, goal)
        return True
    done, answers = opening_totals(store)
    if due is None and done:
        _finish(app, (done, done, answers), ready)
        return True
    return False


def pause(app, goal, due=None):
    """A drained dispatch batch is not the end of the sitting."""
    from datetime import datetime
    from math import ceil
    from .domain import _utc
    from .next_step.display import WAIT_PAGE
    from .extra_practice_runtime import practice_page_guard
    from .study_goal_ui import pause_rows
    if goal.done:
        return close(app, goal)
    seconds = None
    if due:
        instant = datetime.fromisoformat(due) if isinstance(due, str) else due
        seconds = max(1, ceil((instant - _utc(None)).total_seconds()))

    def resume(widget=None):
        if mounted() and current(app.store) is goal:
            from .practice_round import restart
            restart(app.store, lane="main", same_round=True)
            app.continue_study_path(widget, _checkpoint_saved=True)

    short = seconds and seconds <= 60
    if _normal(app) and _remainder(app)[1]:
        return _refill(app, goal)
    body = app.screen(WAIT_PAGE, "本轮稍候", *pause_rows(goal, seconds, resume, app.leave_learning))
    mounted = practice_page_guard(app, WAIT_PAGE, body)
    if short:
        app.arm_learning_wait(due)
    else:
        app._learning_wait_due = None


def close(app, goal):
    if current(app.store) is not goal or not goal.done:
        return
    ready, fresh = _remainder(app)
    if fresh and _normal(app):
        return _refill(app, goal)
    _finish(app, goal.totals(), ready)


def _finish(app, totals, ready):
    from .study_goal_ui import goal_rows
    from .practice_round import active, mark_finished
    from .extra_practice_runtime import practice_page_guard
    from .next_step.display import DONE_PAGE
    store = app.store
    disarm(app)
    mark_finished(store)

    def more(widget=None):
        if mounted() and not active(store):
            arm(app)
            app.continue_study_path(widget)

    body = app.screen(DONE_PAGE, "本轮完成", *goal_rows(totals, ready, more, app.leave_learning))
    mounted = practice_page_guard(app, DONE_PAGE, body)
