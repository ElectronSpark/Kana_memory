"""Application service for course question queueing, withdrawn-task replacement & material replacement (Design 13 S7.7c)."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any

from .. import answer_input
from .. import course_planning
from .. import learning_questions
from .. import learning_replacement
from .. import personal_content_versions
from .. import practice_round


@dataclass(frozen=True)
class ReplacementCandidate:
    service: Any
    prepared: Any
    guided: bool
    item: dict[str, Any]


class QueuePass(course_planning.PassFacts):
    """Inputs held fixed while planning and collecting one synchronous queue."""

    def __init__(self, queries):
        super().__init__(queries)
        self.questions = []
        self._enabled = self._system_input = None

    def enabled(self, load):
        if self._enabled is None:
            self._enabled = tuple(load()["enabled"])
        return self._enabled

    def system_input(self, store):
        if self._system_input is None:
            self._system_input = answer_input.system_japanese_enabled(store)
        return self._system_input


class CourseQueueService:
    """Owns course queueing, withdrawn-task exchanges, and blocked-material replacements."""

    def __init__(self, store: Any, learning_store: Any):
        self._store = store
        self._learning_store = learning_store

    def question_plans(
        self,
        item: dict[str, Any],
        *,
        enabled_kinds: Sequence[str],
        facts: Any = None,
        refresh_history=None,
    ) -> Any:
        units = item.get("units") if isinstance(facts, QueuePass) else None
        return course_planning.iter_question_plans(
            item,
            enabled_kinds=enabled_kinds,
            queries=self._store.queries,
            learning_store=self._learning_store,
            system_japanese_input=(facts.system_input(self._store) if isinstance(facts, QueuePass)
                                   else answer_input.system_japanese_enabled(self._store)),
            unit_states={unit["ability"]: unit for unit in units} if units is not None else None,
            facts=facts, refresh_history=refresh_history,
        )

    def queue_questions(
        self,
        item: dict[str, Any],
        *,
        plans_fn: Callable[..., Iterable[tuple[Any, dict[str, Any]]]],
        build_question: Callable[..., dict[str, Any]] | None = None,
        exposure_tables: Any = None,
        early_ability: str | None = None,
        facts: Any = None,
    ) -> None:
        inside = practice_round.sealed(self._store)
        if inside and early_ability is None:
            return
        from ..course_practice_source import for_planning
        item = for_planning(item)
        builder = build_question or learning_questions.build_learning_question
        templates = None
        plans = plans_fn(item) if facts is None else plans_fn(item, facts)
        for _state, plan in plans:
            if inside and plan.get("ability") != early_ability:
                continue
            if "answer" in plan:
                q = plan
            else:
                if templates is None:
                    templates = (learning_questions.practice_templates(item) if facts is None else facts.templates(item))
                # The append assigns the final ID and writes its assessment
                # contract. The intermediate factory ID would make a different contract.
                options = {"_defer_assessment": True} if (
                    isinstance(facts, QueuePass) and builder is learning_questions.build_learning_question) else {}
                q = builder(item, plan["kind"], variant=plan["variant"], templates=templates, **options)
                q["id"] = plan["id"]
                if "bridge_revision" in plan:
                    q.update((k, v) for k, v in plan.items() if k.startswith("bridge_"))
                course_planning.carry_selection_reason(plan, q)
            if "_enrolled_revision" in item:
                q = dict(q, enrolled_revision=item["_enrolled_revision"])
            if isinstance(facts, QueuePass):
                facts.questions.append(q)
            elif exposure_tables is None:
                self._learning_store.append_questions([q])
            else:
                self._learning_store.append_questions([q], exposure_tables=exposure_tables)

    def replace_withdrawn_questions(
        self,
        question_id: str | None = None,
        *,
        pass_seconds: float = 0.5,
    ) -> int:
        if question_id is None:
            if practice_round.sealed(self._store):
                return 0
            candidates = [(qid, True, False) for qid in self._learning_store.withdrawn_pending_ids()]
            seen = {qid for qid, _, _ in candidates}
            retired_fn = getattr(self._learning_store, "retired_pending_ids", None)
            if callable(retired_fn):
                for qid in retired_fn():
                    if qid not in seen:
                        candidates.append((qid, False, True))
                        seen.add(qid)
        else:
            candidates = [(question_id, True, True)]
        if not candidates:
            return 0
        service = learning_replacement.LearningReplacementStore(self._learning_store)
        deadline, done = monotonic() + pass_seconds, 0
        for current, is_withdrawn, is_retired in candidates:
            try:
                service.commit(service.prepare_question(current, withdrawn=is_withdrawn, retired=is_retired))
                done += 1
            except (ValueError, KeyError):
                pass
            if monotonic() >= deadline:
                break
        return done

    def queue_missing_questions(
        self,
        *,
        replace_withdrawn_fn: Callable[[], int],
        queue_item_fn: Callable[..., None],
    ) -> None:
        learning = self._learning_store
        if hasattr(learning, "recover_open_probes"):
            learning.recover_open_probes()
        replace_withdrawn_fn()
        if practice_round.sealed(self._store):
            return
        questions, tables = self.collect_missing_questions(queue_item_fn)
        if questions:
            learning.append_questions(questions, exposure_tables=tables)

    def prepare_missing_questions(self, *, queue_item_fn):
        """Plan snapshots on a reader, leaving reconciliation and commit to the caller."""
        if practice_round.sealed(self._store):
            return []
        questions, tables = self.collect_missing_questions(queue_item_fn)
        return self._learning_store.prepare_question_rows(questions, exposure_tables=tables)

    def collect_missing_questions(self, queue_item_fn):
        learning = self._learning_store
        tables = facts = None
        for item in learning.items_needing_questions():
            if facts is None:
                tables, facts = learning.exposure_tables(), QueuePass(learning.queries)
            queue_item_fn(item, tables, facts=facts)
        # The planner sees earlier choices within the lesson via _LessonSentences.
        # Fresh snapshots in other lessons have no exposure or draft to contribute.
        return (facts.questions if facts is not None else []), tables

    def prepare_replacement(
        self,
        question_ids: Sequence[str] = (),
        item: dict[str, Any] | None = None,
    ) -> ReplacementCandidate | None:
        service = learning_replacement.LearningReplacementStore(self._learning_store)
        candidates: list[tuple[dict[str, Any], str | None]] = [(item, None)] if item else []
        for qid in question_ids:
            q = self._learning_store.get_question(qid)
            if q and q["status"] == "pending" and q.get("result") is None:
                scope = self._learning_store.ability_instruction_scope(q["target_id"], q["ability"])
                candidates.append((self._learning_store.instruction_item(q["target_id"], scope), qid))
        for current, qid in candidates:
            guide = current.get("checkpoint", {}).get("guide_question") if current["stage"] == "guide" else None
            try:
                guided = bool(guide and personal_content_versions.question_blocked(self._store, current, guide))
                prepared = (
                    service.prepare_guide(current["id"], current.get("instruction_scope"))
                    if guided
                    else service.prepare_question(qid)
                )
            except (ValueError, KeyError):
                continue
            return ReplacementCandidate(service=service, prepared=prepared, guided=guided, item=current)
        return None

    def commit_replacement(self, candidate: ReplacementCandidate) -> dict[str, Any] | None:
        candidate.service.commit(candidate.prepared)
        if candidate.guided:
            return self._learning_store.instruction_item(
                candidate.item["id"], candidate.item.get("instruction_scope")
            )
        return None
