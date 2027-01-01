"""Application service and snapshot builder for ability-level learning records."""
from __future__ import annotations

from datetime import datetime
import json
from types import SimpleNamespace
from typing import Any

from ..arrangement.sources.recent import RecentFirsts
from ..retention_schedule import active_due
from ..content_availability import AVAILABLE
from ..domain import _utc
from ..learning_questions import stored_enabled_kinds
from ..learning_store import offered_due, pending_review_state
from ..practice_archive import archived_attempts
from .display import build_records_page_model
from .model import PAGE_SIZE, RecordsPageModel


def learning_records_snapshot(learning: Any, *, offset: int = 0, limit: int = PAGE_SIZE, now: datetime | None = None) -> dict[str, Any]:
    """Counts refer to content; per-ability review details are subordinate."""
    if type(offset) is not int or offset < 0 or type(limit) is not int or limit < 1:
        raise ValueError("Invalid learning-record page")
    now = _utc(now)
    with learning.read_operation(now=now) as read:
        return _learning_records_snapshot(learning, read, offset, limit, now)


def _learning_records_snapshot(learning, read, offset, limit, now):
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
    content_rows = {}
    tables = SimpleNamespace(first_rated=RecentFirsts(learning.store), confirmation=active_due(learning.store, now))

    def content_row(cid):
        if cid not in content_rows:
            content_rows[cid] = queries.course_row(cid)
        return content_rows[cid]

    def dependency_state(cid: str) -> Any:
        if cid not in dependency_states:
            dependency_states[cid] = learning.prerequisite_status(cid, ready_ids=read.ready_ids())
        return dependency_states[cid]

    for pending in learning.iter_pending_questions(enabled, projection=read):
        cid = pending["content_id"]
        if cid in ready_content:
            continue
        content = content_row(cid)
        if content["stage"] in {"intro", "guide"}:
            continue
        if content["stage"] == "bridge" and not learning.retrieval_ready(content, now):
            continue
        # Only a scheduled unit date and the checkpoint floor enter this
        # count. The question's full presentation and assessment belong to
        # its per-ability details below.
        submitted = pending["result_json"] is not None and json.loads(pending["result_json"]) is not None
        effective_due = None
        if not submitted:
            original, floor = pending["due_at_utc"], pending["not_before_utc"]
            offered = learning.scheduled_question_due(pending, {}, now, tables=tables)
            effective_due = offered_due(original, offered, floor)
        if ((submitted or not effective_due or datetime.fromisoformat(effective_due) <= now)
                and not dependency_state(cid)["blocked"]):
            ready_content.add(cid)
    # Use the home screen's read-only continuation preview at this same instant.
    # A lesson with several ready abilities still contributes only one item.
    from ..admission.costs import AdmissionCosts
    from ..home.previews import course_preview
    _, unqueued = course_preview(
        learning.store, learning, course_kinds=lambda: enabled,
        costs=lambda: AdmissionCosts(learning.store), projection=read, round_limited=False,
    )
    ready_content.update(cid for cid, _ability in unqueued["due"])
    due = len(ready_content)
    items = []
    availability = learning.availability(projection=read)
    non_typing = learning.non_typing_only()
    for content_id in queries.course_ids_page(limit, offset):
        item = learning.get_item(content_id)
        item["dependency_status"] = dependency_state(content_id)
        # records stay readable; unavailable content is not practisable.
        item["availability"] = availability.state_of(content_id)
        content = content_row(content_id)
        for unit in item["units"]:
            event = queries.latest_primary_rating(unit["unit_id"])
            unit["latest_rating"] = dict(event) if event is not None else None
            unit.update(pending_review_state(
                learning, unit, content, enabled=enabled, non_typing=non_typing,
                available=item["availability"] == AVAILABLE, blocked=item["dependency_status"]["blocked"], now=now,
                tables=tables,
            ))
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


def archive_answer_text(entry, *, include_short_reply=False):
    """Show only the saved response, never reconstruct a grade or display the solution."""
    question, entered = entry.get("question") or {}, entry.get("answered_text")
    if not isinstance(entered, str) or not entered:
        return "没有保存作答内容。"
    if entry.get("lane") != "course":
        return entered
    if include_short_reply and isinstance(question, dict):
        from ..listening_replies import KINDS, report
        result = entry.get("result")
        choices = question.get("choices")
        if (isinstance(result, dict) and result.get("answered_text") == entered
                and result.get("outcome") in ("correct", "incorrect", "unresolved")
                and isinstance(question.get("kind"), str) and question["kind"] in KINDS
                and question.get("input_mode") == "choice" and question.get("audio_text")
                and isinstance(choices, (list, tuple)) and entered in choices
                and entry.get("question_id") and question.get("id") == entry["question_id"]
                and question.get("target_id") == entry.get("content_id")
                and (label := report(result.get("presentation")))):
            return f"选项前短答 · {label}（不计分）\n最终选择　{entered}"
    return _course_answer_text(question, entered) or "原题信息不足，无法还原作答。"


def course_history_question(row):
    """Only use a submitted attempt belonging to the same completed question."""
    entered = row["answered_text"]
    if (row["outcome"] not in {"correct", "incorrect", "unresolved"}
            or not isinstance(entered, str) or not entered.strip() or not row["snapshot_json"]):
        return None
    try:
        question = json.loads(row["snapshot_json"])
    except (ValueError, TypeError):
        return None
    if (not isinstance(question, dict) or question.get("id") != row["question_id"]
            or question.get("target_id") != row["content_id"] or question.get("kind") != row["kind"]
            or question.get("ability") != row["ability"]):
        return None
    return question


def course_history_response(row):
    question = course_history_question(row)
    return _course_answer_text(question, row["answered_text"]) if question else ""


def _course_answer_text(question, entered):
    from .. import multi_cloze, pitch_alignment, pitch_practice, pitch_sequence
    if not isinstance(question, dict):
        return ""
    try:
        if multi_cloze.is_cloze_question(question):
            return multi_cloze.recorded_answer_label(question, entered)
        if pitch_practice.is_pitch_question(question):
            pitch_practice.validate_snapshot(question)
            return pitch_practice.answer_label(question, entered)
    except (ValueError, TypeError, KeyError):
        return ""
    prefixes = (multi_cloze.PREFIX, pitch_practice.PREFIX, pitch_sequence.PREFIX, pitch_alignment.PREFIX)
    if entered.startswith(prefixes) and (not question.get("input_mode")
                                         or str(question.get("answer", "")).startswith(prefixes)):
        return ""
    return entered


class RecordsService:
    def __init__(self, store: Any, learning_store: Any):
        self._store = store
        self._learning_store = learning_store

    def load_page(self, offset: int = 0) -> tuple[int, RecordsPageModel]:
        snapshot = learning_records_snapshot(self._learning_store, offset=offset)
        observations = [{**entry, "answered_text": archive_answer_text(entry, include_short_reply=True)}
                        for entry in archived_attempts(self._store)]
        model = build_records_page_model(snapshot, observations, tz=self._store.zone)
        return snapshot["offset"], model

    def set_suspended(self, content_id: str, ability: str, paused: bool) -> None:
        self._learning_store.set_suspended(content_id, ability, paused)
