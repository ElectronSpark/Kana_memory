"""StoreConsolidation: the course states taught today, as rules/consolidation needs them (design 12 N5).

Read-only, no SQL here: everything comes from what is stored already, so a
restart (and the start's archive of pending course questions) loses nothing.

- Teaching marks: TeachingQueries.instruction_rows (a lesson's guide, or an
  added ability's own guide: guided_at_utc) of lessons started under the
  probe-first flow (learning_store._probe_era) within TAUGHT_WINDOW. A
  lesson's mark covers its units; an added ability's mark covers that unit.
- A unit counts only when its first formal rating (RecentFirsts) is not
  before the mark: an ability whose probe passed before the lesson was
  taught is recent but not "taught today".
- The unit's due is the queue's (LearningStore.serviceable_due, with its
  pending question); ``in_step`` and ``last_rated`` come from its scheduler
  state.
- ``repeats``, ``correct_count``, ``correct_kinds`` and the last practice
  answer: TeachingQueries.consolidation_exposures (event ids
  practice:consolidation:...) and formal_course_answers_since since the mark.
- ``available_kinds``: course_planning.selectable_kinds under the learner's
  enabled course kinds and known background (read once per pass via PassFacts).
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import datetime

from fsrs import Card, State

from ..model import ConsolidationFacts, StateRef
from ..rules.consolidation import TAUGHT_WINDOW
from .recent import RecentFirsts, last_rated


def _instant(value) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _stored_kinds(store) -> tuple[str, ...]:
    from ...learning_questions import stored_enabled_kinds
    return tuple(stored_enabled_kinds(store.get_setting("learning_preferences_v1", {})))


class StoreConsolidation:
    """The facts of every course state whose lesson was taught today, read from one learner store."""

    def __init__(self, store, learning=None, *,
                 course_kinds: Callable[[], Iterable[str]] | None = None,
                 japanese_input: Callable[[], bool] | None = None):
        self._store = store
        self._learning = learning
        self._course_kinds = course_kinds
        self._japanese_input = japanese_input

    @property
    def learning(self):
        if self._learning is None:
            from ...learning_store import LearningStore
            self._learning = LearningStore(self._store)
        return self._learning

    def _enabled_kinds(self) -> tuple[str, ...]:
        if self._course_kinds is not None:
            return tuple(self._course_kinds())
        return _stored_kinds(self._store)

    def _marks(self, now: datetime) -> dict[tuple[str, str | None], datetime]:
        """{(content id, added ability or None): the latest probe-first teaching mark within the window}."""
        from ...learning_store import _probe_era
        queries = self._store.teaching_queries
        marks: dict[tuple[str, str | None], datetime] = {}
        for row in queries.instruction_rows(queries.ability_states()):
            at = _instant(row["guided_at_utc"])
            if at is None or not (now - TAUGHT_WINDOW < at <= now) or not _probe_era(row["checkpoint_json"]):
                continue
            key = (row["content_id"], dict(row).get("instruction_scope"))
            marks[key] = max(at, marks.get(key, at))
        return marks

    def facts(self, now: datetime) -> list[ConsolidationFacts]:
        from ...course_planning import PassFacts, selectable_kinds
        marks = self._marks(now)
        if not marks:
            return []
        learning = self.learning
        unavailable = learning.availability().unavailable_ids
        firsts = RecentFirsts(self._store)
        since = min(marks.values())
        exposures: dict[tuple[str, str], list[dict]] = {}
        for row in self._store.teaching_queries.consolidation_exposures(since):
            at = _instant(row["at"])
            if at is not None:
                exposures.setdefault((row["target_id"], row["ability"]), []).append({
                    "at": at, "kind": row["kind"] or "", "outcome": row["outcome"] or "",
                    "assisted": bool(row["assisted"]),
                })
        formals: dict[tuple[str, str], list[dict]] = {}
        for row in self._store.teaching_queries.formal_course_answers_since(since):
            at = _instant(row["at"])
            if at is not None:
                formals.setdefault((row["content_id"], row["ability"]), []).append({
                    "at": at, "kind": row["kind"] or "", "outcome": row["outcome"] or "",
                    "assisted": bool(row["assisted"]),
                })
        enabled = self._enabled_kinds()
        system_japanese = bool(self._japanese_input()) if self._japanese_input is not None else False
        pass_facts = PassFacts(self._store.queries) if enabled else None
        result = []
        for content_id in sorted({content for content, _ in marks}):
            if content_id in unavailable:
                continue
            item = learning.get_item(content_id)
            for unit in (item or {}).get("units") or ():
                if unit is None or unit["suspended"] or not unit["review_count"]:
                    continue
                taught = marks.get((content_id, unit["ability"])) or marks.get((content_id, None))
                if taught is None:
                    continue
                first = firsts.first(unit["unit_id"])
                if first is None or first < taught:
                    continue   # a passed probe (rated before the teaching) is recent but not taught today
                key = (content_id, unit["ability"])
                kinds_count = (len(selectable_kinds(item, unit["ability"], enabled_kinds=enabled,
                                                    queries=self._store.queries, learning_store=learning,
                                                    system_japanese_input=system_japanese, unit_state=unit,
                                                    facts=pass_facts))
                               if enabled else 0)
                result.append(self._facts(unit, taught, exposures.get(key, ()), formals.get(key, ()),
                                          kinds_count, now))
        return result

    def _facts(self, unit: dict, taught: datetime, answers: Iterable[dict], formal_answers: Iterable[dict],
               available_kinds: int, now: datetime) -> ConsolidationFacts:
        learning = self.learning
        question_id = self._store.queries.first_pending_question_id(unit["unit_id"])
        question = learning.get_question(question_id) if question_id else None
        due = learning.scheduled_question_due(unit, question or {}, now)
        state = unit.get("scheduler_state") or json.loads(unit.get("scheduler_state_json") or "{}")
        card = Card.from_dict(state) if state else None
        since = [entry for entry in answers if entry["at"] >= taught]
        formal_since = [entry for entry in formal_answers if entry["at"] >= taught]
        last = last_rated(unit)
        latest = max([at for at in (last, *(entry["at"] for entry in since)) if at is not None], default=None)
        correct_consolidation = [entry for entry in since if entry["outcome"] == "correct" and not entry["assisted"]]
        correct_formal = [entry for entry in formal_since if entry["outcome"] == "correct" and not entry["assisted"]]
        correct_kinds = frozenset(entry["kind"] for entry in (*correct_formal, *correct_consolidation) if entry["kind"])
        latest_entry = max((*formal_since, *since), key=lambda entry: entry["at"], default=None)
        return ConsolidationFacts(
            StateRef.course(unit["content_id"], unit["ability"]), taught, last, _instant(due),
            in_step=bool(card and card.last_review is not None and card.state in (State.Learning, State.Relearning)),
            repeats=len(since), last_exposure=latest,
            last_kind=latest_entry["kind"] if latest_entry else "",
            correct_count=len(correct_consolidation),
            formal_correct=len(correct_formal),
            correct_kinds=correct_kinds,
            available_kinds=available_kinds,
        )
