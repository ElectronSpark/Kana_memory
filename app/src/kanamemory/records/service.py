"""Application service and snapshot builder for ability-level learning records (Design 13 S7.6b)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..content_availability import AVAILABLE
from ..domain import _utc
from ..learning_questions import stored_enabled_kinds
from ..learning_store import _latest_due
from ..practice_archive import archived_attempts
from .display import build_records_page_model
from .model import PAGE_SIZE, RecordsPageModel


def learning_records_snapshot(learning: Any, *, offset: int = 0, limit: int = PAGE_SIZE, now: datetime | None = None) -> dict[str, Any]:
    """Counts refer to content; per-ability review details are subordinate."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or limit < 1:
        raise ValueError("Invalid learning-record page")
    now = _utc(now)
    queries = learning.store.queries
    total = queries.course_count()
    offset = min(offset, max(0, ((total - 1) // limit) * limit)) if total else 0
    reviewed = queries.reviewed_course_count()
    preferences = learning.store.get_setting("learning_preferences_v1", {})
    enabled = set(stored_enabled_kinds(preferences))
    # Use the same queued opportunities as the home screen. Counting the
    # underlying FSRS cards here would miss earlier free-retrieval probes and
    # would include disabled, paused or answer-feedback cooling opportunities.
    ready_content = set()
    dependency_states: dict[str, Any] = {}

    def dependency_state(cid: str) -> Any:
        if cid not in dependency_states:
            dependency_states[cid] = learning.prerequisite_status(cid)
        return dependency_states[cid]

    for pending in learning.iter_pending_questions(enabled):
        if dependency_state(pending["content_id"])["blocked"]:
            continue
        content = queries.course_row(pending["content_id"])
        if content["stage"] in {"intro", "guide"}:
            continue
        if content["stage"] == "bridge" and not learning.retrieval_ready(content, now):
            continue
        question = learning.get_question(pending["question_id"])
        effective_due = _latest_due(learning.serviceable_ability_due(pending, question, now), pending["not_before_utc"])
        if question["result"] is not None or not effective_due or datetime.fromisoformat(effective_due) <= now:
            ready_content.add(pending["content_id"])
    due = len(ready_content)
    items = []
    availability = learning.availability()
    for content_id in queries.course_ids_page(limit, offset):
        item = learning.get_item(content_id)
        item["dependency_status"] = dependency_state(content_id)
        # 08 section 7.3: records stay readable; unavailable content is not practisable.
        item["availability"] = availability.state_of(content_id)
        content = queries.course_row(content_id)
        for unit in item["units"]:
            event = queries.latest_primary_rating(unit["unit_id"])
            unit["latest_rating"] = dict(event) if event is not None else None
            pending = queries.first_pending_question_id(unit["unit_id"])
            question = learning.get_question(pending) if pending else None
            unit["question_enabled"] = bool(question and question["kind"] in enabled)
            unit["has_pending"] = question is not None
            unit["awaiting_rating"] = bool(question and question["result"] is not None)
            unit["prerequisite_blocked"] = item["dependency_status"]["blocked"]
            effective_due = (
                _latest_due(learning.serviceable_ability_due(unit, question, now), question["not_before_utc"])
                if question
                else None
            )
            if content["stage"] == "bridge" and not learning.retrieval_ready(content, now):
                effective_due = _latest_due(effective_due, content["retrieval_at_utc"])
            unit["practice_due_at_utc"] = effective_due
            unit["due"] = bool(
                question
                and unit["question_enabled"]
                and not unit["suspended"]
                and item["availability"] == AVAILABLE
                and not unit["prerequisite_blocked"]
                and content["stage"] not in {"intro", "guide"}
                and (unit["awaiting_rating"] or not effective_due or datetime.fromisoformat(effective_due) <= now)
            )
        items.append(item)
    return {
        "items": items,
        "total": total,
        "reviewed": reviewed,
        "due": due,
        "offset": offset,
        "limit": limit,
        "has_previous": offset > 0,
        "has_next": offset + limit < total,
    }


class RecordsService:
    def __init__(self, store: Any, learning_store: Any):
        self._store = store
        self._learning_store = learning_store

    def load_page(self, offset: int = 0) -> tuple[int, RecordsPageModel]:
        snapshot = learning_records_snapshot(self._learning_store, offset=offset)
        observations = archived_attempts(self._store)
        model = build_records_page_model(snapshot, observations, tz=self._store.zone)
        return snapshot["offset"], model

    def set_suspended(self, content_id: str, ability: str, paused: bool) -> None:
        self._learning_store.set_suspended(content_id, ability, paused)
