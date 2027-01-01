"""Read-only explanations of native dispatches. No probing, logging or durable state.

The decision carries one temporary identity until the actual opening. Only
fixed copy and localized times survive on this instance of StudyStore.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field

from . import app_clock


_RULES = {
    "explicit": "先接着学你刚选的内容。",
    "opening": "本轮开始，先安排讲解或初次回想。",
    "opening_review": "本轮开始，先安排已到时间的复习。",
    "review_only": "本轮只复习已选的内容，暂不加入新项。",
    "protected": "给已安排的教学留一个位置，避免一直被挤到后面。",
    "lesson": "在复习之间穿插一次讲解或初次回想。",
    "revisit": "本轮的短间隔回访已到时间，先回来巩固。",
    "backlog": "这项复习已经等了较久，本次先补上。",
    "focus": "这项正在加强练习，本次优先巩固。",
    "recent": "近期新学的内容进入复习，先巩固一次。",
    "first_check": "先检查已学内容中还没独立练过的方向。",
    "lines": "按单词和语法的练习进度，轮到这一类。",
    "share": "按已完成的任务数和当前学习比重，轮到这一类。",
    "scope": "优先练习你选定的范围。",
    "only": "这次参与分配的只有这一类练习。",
    "day0": "先巩固今天学过的内容，再开新项。",
    "intake": "先做已开始的练习，暂缓加入新词。",
    "alternate": "与刚练过的词隔开，先换一项。",
    "group": "这项与上题的答题方式相同，连着练可以少切换一次。",
    "resume": "接着完成上次已经打开的练习。",
}
_TIERS = {
    0: "上次作答尚未评分，先处理结果。",
    1: "上次还有未完成的作答，先接着做。",
    2: "短间隔复习已到时间，先巩固一次。",
    3: "按本轮复习顺序，先练这一项。",
    4: "按本轮顺序，轮到这一项练习。",
    5: "按本轮顺序，先看这项讲解。",
}
# Only the selector knows whether a configured preference actually won.
# Never infer this from the enabled settings, last rating or recent word.
_ORDER = {
    "spaced": "同一个词刚练过，先选间隔更长的一项。",
    "familiar": "同组里较熟的旧题这次让位，到期时间不变。",
    "urgent": "回访已达到优先时间，先练其中最早到期的一项。",
    "old_limit": "连续复习旧题已达到设置的数量，优先安排新内容。",
}


@dataclass(frozen=True)
class Explanation:
    key: tuple = field(repr=False)
    text: str


def _time(store, value):
    if not isinstance(value, str):
        return ""
    try:
        return app_clock.localize(value, getattr(store, "zone", None)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError, KeyError, OSError):
        return ""


def _course_key(head):
    qid = (head.get("question") or {}).get("id")
    if qid and head.get("type") in ("question", "instruction"):
        tier = (head.get("dispatch_priority") or (None,))[0]
        order = head.get("scheduler_reason")
        return ("course", head["type"], qid, tier, bool(head.get("draft")), bool(head.get("result")),
                order if isinstance(order, str) and order in _ORDER else None)


def _kana_key(sid, index, question):
    if sid and type(index) is int and question is not None:
        # A replacement can occupy exactly the same slot, including after Back.
        from .session_content import fingerprint
        try:
            return "kana", sid, index, fingerprint(question)
        except (AttributeError, TypeError, ValueError, KeyError):
            return None


@dataclass
class Trace:
    """One call to decide. Only the branch that actually returned a head can win."""

    rule: str = ""

    def explain(self, store, step, heads, protected):
        from .next_step.model import CourseItem, KanaItem
        availability, _, _, current, kp, cp, kana = heads
        current = current or {}
        if isinstance(step, CourseItem):
            head = step.selected_current or current
            key = _course_key(head)
            priority = head.get("dispatch_priority") or cp
        elif isinstance(step, KanaItem):
            head = protected[1] if protected else kana or {}
            key = _kana_key(head.get("session_id"), head.get("question_index"), head.get("question"))
            priority = head.get("dispatch_priority") or kp
        else:
            return None
        if not key:
            return None
        rule = self.rule
        if rule == "review_only" and key[0] != "course":
            rule = ""
        reason = _RULES.get(rule) or _TIERS.get(priority[0] if priority else None)
        if key[0] == "course" and key[-1] and not head.get("draft") and not head.get("result"):
            reason = _ORDER[key[-1]]
        if not reason:
            return None
        lines = [reason]
        if key[0] == "course":
            if cp and (original := _course_key(current)) and original[2] != key[2]:
                lines.append("原来排在前面的课程练习稍后再排。")
            if kp:
                lines.append("假名练习也已就绪，本次先做课程。")
            elif getattr(availability, "waiting_count", 0):
                when = _time(store, availability.next_due_utc)
                lines.append("假名练习还没到时间。" + (f"预计最早 {when} 可练。" if when else ""))
            elif getattr(availability, "blocked_count", 0):
                lines.append("部分假名练习要先完成前置学习。")
        elif cp:
            lines.append("课程也已就绪，本次先练假名。")
        elif current.get("type") == "waiting":
            when = _time(store, current.get("due_at_utc"))
            lines.append("课程练习还在等待。" + (f"预计最早 {when} 可练。" if when else ""))
        elif current.get("type") == "prerequisite":
            lines.append("课程要等前置学习完成。")
        return Explanation(key, "".join(lines))


@contextmanager
def presenting(app, explanation):
    """One-shot handoff through synchronous routing, including redirects and failures."""
    previous = getattr(app, "_presenting_schedule", None)
    app._presenting_schedule = explanation
    try:
        yield
    finally:
        app._presenting_schedule = previous


def take(app):
    note = getattr(app, "_presenting_schedule", None)
    if isinstance(note, Explanation):
        app._presenting_schedule = None
        return note


def attach(current, note):
    # Never mutate the queue head, lesson, question or draft. This shallow
    # presentation copy also survives a delayed text-editor mount.
    if note and note.key == _course_key(current):
        return {**current, "_schedule_explanation": note}
    return current


def question_reason(current, question):
    note = current.get("_schedule_explanation")
    if (isinstance(note, Explanation) and note.key == _course_key(current)
            and question.get("id") == note.key[2]):
        return note.text
    return ""


def course_opened(store, current, question):
    reason = question_reason(current, question)
    if store is not None:
        store._last_schedule_choice = "最近选题 · 课程\n" + reason if reason else ""


def kana_opened(app, session):
    note = take(app)
    if getattr(app, "store", None) is not None:
        matches = note and note.key == _kana_key(*session.attempt_key, session.question)
        app.store._last_schedule_choice = "最近选题 · 假名\n" + note.text if matches else ""


def rated(store, result, *, course_id=None):
    """Only after a durable rating. An unscheduled event can echo an OLD due."""
    if store is None or not isinstance(result, dict) or result.get("already_recorded"):
        return
    if course_id is not None and result.get("question_id") != course_id:
        return
    if result.get("scheduled") is True:
        when = _time(store, result.get("due_at_utc"))
        text = f"预计 {when} 到期。" if when else "本次没有可显示的到期时间。"
        if result.get("retry_pause"):
            text += "本次已选择暂缓重试，实际练习可能更晚。"
    elif result.get("scheduled") is False:
        text = "本次没有更新复习时间。"
        when = _time(store, result.get("retry_not_before_utc"))
        if when:
            text += f"最早 {when} 可再尝试。"
    else:
        return
    lane = "课程" if course_id is not None else "假名"
    store._last_schedule_revisit = f"最近回访安排 · {lane}\n" + text


def last_summary(store) -> str:
    """The latest observed selection and last settlement are distinct events."""
    parts = (getattr(store, "_last_schedule_choice", None), getattr(store, "_last_schedule_revisit", None))
    return "\n".join(p for p in parts if isinstance(p, str) and p)
