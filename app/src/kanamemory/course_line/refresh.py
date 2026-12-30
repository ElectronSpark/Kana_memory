"""Explicitly reselect ready course exercises, without rating or rescheduling them."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
from uuid import uuid4

from .. import course_planning
from ..domain import _utc
from ..learning_store import LearningStore
from ..material_qualification import bind_resources
from .queue import CourseQueueService, QueuePass


@dataclass(frozen=True)
class Exchange:
    original_id: str
    floor: str | None
    question: dict
    previous: tuple = ()


def stimulus(q):
    """A menu reordering or different distractors alone do not change the prompt."""
    from ..practice_rotation import visible
    return (q.get("kind"), q.get("variant", 0), *visible(q), bool(q.get("_was_presented")))


def slot(q):
    # Compare only visible content across editions. Template indexes are
    # meaningful within one edition and are never carried across versions.
    return q.get("target_id"), q.get("ability")


def remember(history, changes):
    for exchange in changes:
        if exchange.previous:
            key = slot(exchange.question)
            history[key] = (exchange.previous,)


def prepare_refresh(content, progress, *, enabled, serve, now, history=None):
    """Run on a private reader. No changes are made until the UI accepts this plan."""
    bind_resources(progress, repo=content)
    learning = LearningStore.reader(progress)
    with learning.read_operation(now=now):
        return plan_refresh(learning, enabled, serve=serve, now=now, history=history)


def plan_refresh(learning, enabled, *, serve=None, now=None, history=None):
    history = history or {}
    progress = learning.store
    rows = learning.ready_queue_rows(enabled, _utc(now), serve=serve)
    by_lesson = defaultdict(dict)
    for row in rows:
        if json.loads(row["draft_json"]).get("presented") and json.loads(row["snapshot_json"]).get("bridge_revision"):
            continue
        by_lesson[row["content_id"]][row["ability"]] = row
    queue = CourseQueueService(progress, learning)
    unavailable = learning.availability().unavailable_ids
    facts = QueuePass(learning.queries)
    cancel = getattr(progress, "_build_cancel_check", None)
    changes = []
    for cid, slots in by_lesson.items():
        if cancel:
            cancel()
        item = learning.get_item(cid)
        if not item or item.get("personal_revision") or item.get("ai_generated"):
            continue
        old = {ability: json.loads(row["snapshot_json"]) for ability, row in slots.items()}

        for ability, snapshot in old.items():
            snapshot["_was_presented"] = bool((json.loads(slots[ability]["draft_json"]) or {}).get("presented"))

        def plans(item, facts, old=old):
            # An index from the old edition can mean a different exercise now.
            templates = {ability: ((q["kind"], q.get("variant", 0))
                                   if q.get("revision") == item["revision"] else None)
                         for ability, q in old.items()}
            return course_planning.iter_question_plans(
                item, enabled_kinds=enabled, queries=learning.queries, learning_store=learning,
                system_japanese_input=facts.system_input(progress), facts=facts,
                unit_states={unit["ability"]: unit for unit in item["units"]},
                unavailable_ids=unavailable, refresh_templates=templates, refresh_history=history,
                refresh_current=old,
            )

        queue.queue_questions(item, plans_fn=plans, facts=facts)
        for question in facts.questions:
            ability = question["ability"]
            previous = old[ability]
            # Do not churn IDs just because a single eligible template shuffled its choices.
            if all(previous.get(key) == question.get(key) for key in (
                    "revision", "kind", "variant", "prompt", "answer", "task", "feedback", "question_template_revision",
                    "support", "input_mode", "accepted_answers", "audio_text", "bridge_key", "bridge_revision")):
                continue
            # With only two suitable forms hold the second one until practice
            # advances. Never keep an obsolete edition for the sake of variety.
            same = all(previous.get(k) == question.get(k) for k in ("revision", "bridge_revision", "bridge_key"))
            if previous.get("audio_text") != question.get("audio_text"):
                same = False
            past = history.get(slot(previous), ())
            if same and any(stimulus(question)[2:4] == seen[2:4] for seen in past):
                continue
            row = slots[ability]
            question["id"] = question["question_id"] = uuid4().hex
            changes.append(Exchange(row["question_id"], row["not_before_utc"], question,
                                    stimulus(previous) if same else ()))
        facts.questions.clear()
    return changes


def apply_refresh(learning, changes, *, expected_revision, now=None):
    """Replace all selected slots together or roll back, including any display receipts."""
    if learning.store.in_transaction:
        return False
    return learning.refresh_questions(changes, expected_revision=expected_revision, now=now) is not None


def exchange_local_edit(learning, db, original, row):
    """Only exchange an unowned ordinary slot. Never touch a draft, result, due date or event."""
    from .. import question_delta as delta
    from ..practice_archive import refreshable_course_rows, retire_for_refresh
    cid, kind, variant = delta.slot(original)
    pending = db.execute("SELECT q.* FROM learning_question q JOIN learning_unit u USING(unit_id) "
                         "WHERE u.content_id=? AND q.kind=? AND q.status='pending'", (cid, kind)).fetchall()
    for prior in pending:
        q = json.loads(prior["snapshot_json"])
        if q.get("variant") != variant or not delta.eligible(q):
            continue
        source = q.get("local_edit", {}).get("base_sha256") or delta.baseline(q)
        if source != delta.baseline(original):
            continue
        if not refreshable_course_rows(db, [prior]):
            return "已保存。当前草稿或作答记录保留，下次出题生效。", None
        now = _utc(None)
        old_id = prior["question_id"]
        if row and row["disabled"]:
            retire_for_refresh(db, old_id, original, now.isoformat())
            return "已停用本题。", (old_id, None)
        fresh = dict(original)
        fresh.update((k, v) for k, v in q.items() if k.startswith("bridge_") or k == "enrolled_revision")
        fresh["id"] = fresh["question_id"] = uuid4().hex
        change = Exchange(old_id, prior["not_before_utc"], fresh)
        rows = learning._refresh_rows_in_transaction(db, [change], now)
        learning._append_questions_in_transaction(None, _rows=rows)
        return "已更新待答题。", (old_id, fresh["id"])
    return "已保存，下次出题生效。" if row else "已恢复原题。", None
