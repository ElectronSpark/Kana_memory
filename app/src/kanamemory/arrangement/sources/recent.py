"""RecentFirsts: the first formal rating of course units, and the queue's serviceable due of one unit.

Read-only, no SQL here: TeachingQueries.course_earliest_answers (one index
seek per unit, the instant the study clock's first ratings use) answers
"when was this unit first formally rated"; one object memorises what it read
for one queue pass (LearningStore keeps one with a pass's exposure tables).
serviceable() applies rules/recent.serviceable_due to a unit row and a due
the caller computed: the one reading of "is it due" for the course queue,
the home counts, the records page and extra practice.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime

from fsrs import State

from ..rules.recent import RecentPolicy, is_recent, served_early, word_due, word_pace


def _instant(value) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


class RecentFirsts:
    """{unit_id: first formal rating or None}, read on demand and kept for one pass."""

    def __init__(self, store):
        from ...scheduler_profile import course_days

        self._store = store
        self.policy = RecentPolicy.from_days(course_days(store))
        self._known: dict[str, datetime | None] = {}
        self._paces: dict[str, str | None] = {}
        self._unread: set[str] = set()

    def prime(self, unit_ids: Iterable[str]) -> None:
        """Read the units not yet known in one query."""
        missing = sorted({unit_id for unit_id in unit_ids if unit_id and unit_id not in self._known})
        if not missing:
            return
        self._unread.update(missing)
        for unit_id in missing:
            self._known[unit_id] = None
        for row in self._store.teaching_queries.course_earliest_answers(missing):
            self._known[row["unit_id"]] = _instant(row["at"])

    def first(self, unit_id: str) -> datetime | None:
        if unit_id not in self._known:
            self.prime((unit_id,))
        return self._known.get(unit_id)

    def pace(self, unit_id: str) -> str | None:
        """Load bounded word evidence once per queue pass, not once per candidate."""
        if unit_id not in self._paces:
            missing = sorted(self._unread | {unit_id})
            self._unread.clear()
            self._paces.update(dict.fromkeys(missing))
            rows = list(self._store.teaching_queries.word_review_evidence(missing))
            choices = [(r["question_id"], r["content_id"], r["revision"]) for r in rows
                       if r["kind"] == "vocab_reading_choice" and r["correct"]]
            reports = self._store.queries.reading_reports(choices) if choices else {}
            grouped = {}
            for row in rows:
                grouped.setdefault(row["unit_id"], []).append(row)
            for key, history in grouped.items():
                self._paces[key] = word_pace(_observations(history, reports))
        return self._paces[unit_id]

    def recent(self, unit_id: str, now: datetime) -> bool:
        return is_recent(self.first(unit_id), now, policy=self.policy)


def _observations(rows, reports):
    samples = []
    for row in rows:
        if (not row["scheduled"] or row["retracted"] or row["rating"] not in (1, 2, 3, 4)
                or row["content_revision"] != row["revision"]):
            break
        choice = row["kind"] == "vocab_reading_choice"
        key = row["question_id"], row["content_id"], row["revision"]
        if row["assisted"] and row["outcome"] == "revealed" and row["rating"] == 1:
            # Keep only a leading run of explicit reveals. Never bridge two
            # independent answers across a hint or infer a miss from it.
            if samples and samples[0][1] != "reveal":
                break
            samples.append((_instant(row["finalized"] or row["occurred_at_utc"]), "reveal", choice))
            continue
        if samples and samples[0][1] == "reveal":
            break
        if (not row["eligible"] or row["assisted"] or row["translated"]
                or (row["ability"] == "reading" and row["heard"])):
            break
        if row["outcome"] == "incorrect" or row["rating"] == 1:
            outcome = "miss"
        elif not row["correct"] or row["outcome"] != "correct":
            break
        elif row["rating"] == 2 or (choice and reports.get(key) in ("guessed", "unsure")):
            outcome = "hard"
        else:
            outcome = "easy" if row["rating"] == 4 else "good"
        samples.append((_instant(row["finalized"] or row["occurred_at_utc"]), outcome, choice))
    return samples


def _scheduler_state(unit: dict) -> dict:
    state = unit.get("scheduler_state")
    if state is None:
        raw = unit.get("scheduler_state_json")
        state = json.loads(raw) if raw else {}
    return state or {}


def last_rated(unit: Mapping) -> datetime | None:
    """A unit's last formal rating: its scheduler state's last_review (only a formal rating sets it)."""
    return _instant(_scheduler_state(dict(unit)).get("last_review"))


def serviceable(unit: Mapping, due: str | None, firsts: RecentFirsts, now: datetime) -> tuple[str | None, bool]:
    """(the serviceable due of ``unit`` as an ISO string, whether it is due at ``now`` only by that reading).

    ``due``: the due the caller schedules the unit at. The interval is
    measured on the unit's stored due (``due_at_utc``) from its last formal
    rating; the result is never later than ``due``.
    """
    unit = dict(unit)
    state = _scheduler_state(unit)
    # A single 24-hour step rated Hard can last 36 hours. Step ownership
    # follows FSRS state even when the interval spans more than a day.
    if state.get("state") in (State.Learning.value, State.Relearning.value):
        return due, False
    when, stored, last = _instant(due), _instant(unit.get("due_at_utc")), _instant(state.get("last_review"))
    if when is None or stored is None or last is None or not unit.get("unit_id"):
        return due, False
    first = firsts.first(unit["unit_id"])
    earliest = word_due(stored, last, first, now, firsts.pace(unit["unit_id"]), policy=firsts.policy)
    if earliest is None or earliest >= when:
        return due, False
    return earliest.isoformat(), served_early(when, earliest, now)


def lesson_firsts(store) -> list[tuple[str, datetime | None]]:
    """(lesson content id, first formal rating) of each scored, unsuspended course state (extra practice).

    StudyQueries.review_unit_queue_rows lists the states; one RecentFirsts pass reads their first ratings.
    """
    rows = list(store.queries.review_unit_queue_rows())
    firsts = RecentFirsts(store)
    firsts.prime(row["unit_id"] for row in rows)
    return [(row["content_id"], firsts.first(row["unit_id"])) for row in rows]
