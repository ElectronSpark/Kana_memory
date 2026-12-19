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


def prepare_refresh(content, progress, *, enabled, serve, now):
    """Run on a private reader. No changes are made until the UI accepts this plan."""
    bind_resources(progress, repo=content)
    learning = LearningStore.reader(progress)
    with learning.read_operation(now=now):
        return plan_refresh(learning, enabled, serve=serve, now=now)


def plan_refresh(learning, enabled, *, serve=None, now=None):
    progress = learning.store
    rows = learning.ready_queue_rows(enabled, _utc(now), serve=serve)
    by_lesson = defaultdict(dict)
    for row in rows:
        by_lesson[row["content_id"]][row["ability"]] = row
    queue = CourseQueueService(progress, learning)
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

        def plans(item, facts, old=old):
            # An index from the old edition can mean a different exercise now.
            templates = {ability: ((q["kind"], q.get("variant", 0))
                                   if q.get("revision") == item["revision"] else None)
                         for ability, q in old.items()}
            return course_planning.iter_question_plans(
                item, enabled_kinds=enabled, queries=learning.queries, learning_store=learning,
                system_japanese_input=facts.system_input(progress), facts=facts,
                unit_states={unit["ability"]: unit for unit in item["units"]},
                refresh_templates=templates,
            )

        queue.queue_questions(item, plans_fn=plans, facts=facts)
        for question in facts.questions:
            ability = question["ability"]
            previous = old[ability]
            # Do not churn IDs just because a single eligible template shuffled its choices.
            if all(previous.get(key) == question.get(key) for key in (
                    "revision", "kind", "variant", "prompt", "answer", "task", "feedback", "question_template_revision",
                    "support", "input_mode", "accepted_answers")):
                continue
            row = slots[ability]
            question["id"] = question["question_id"] = uuid4().hex
            changes.append(Exchange(row["question_id"], row["not_before_utc"], question))
        facts.questions.clear()
    return changes


def apply_refresh(learning, changes, *, expected_revision, now=None):
    """Replace all selected slots together or roll back, including any display receipts."""
    if learning.store.in_transaction:
        return False
    return learning.refresh_questions(changes, expected_revision=expected_revision, now=now) is not None
