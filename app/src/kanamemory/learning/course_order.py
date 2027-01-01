"""Course ordering rules. No clock reads, SQL, queue mutation or round freezing."""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from ..arrangement.rules.focus import scoped_priority, sort_component
from ..arrangement.rules.recent import ordered_priority
from ..learning_dependencies import has_started_answer


def resume_priority(*, answered: bool, ready: bool, draft: dict | None) -> tuple | None:
    """Protect an existing result and actual input, never a presentation mark alone."""
    if answered:
        return (0, 0)
    if ready and has_started_answer(draft):
        return (1, 0)
    return None


@dataclass(frozen=True)
class CourseOrder:
    fair_new: bool
    prefer_unassessed: bool
    focus_scope: Collection[str] | None

    def teaching_priority(self, stage: str, checkpoint: Mapping, *, read_only: bool = False) -> tuple | None:
        """Return None for reviews. A read-only stand-in can only resume its introduction."""
        if not read_only and stage not in {"intro", "guide"}:
            return None
        started = bool(checkpoint.get("instruction_exposed_at_utc"))
        if not read_only:
            answer = checkpoint.get("guide_answer")
            if (stage == "guide" and isinstance(answer, str) and answer.strip()
                    and type(checkpoint.get("guide_correct")) is bool):
                return (1, 0)
            started = (stage == "guide" or started
                       or (checkpoint.get("initial_familiarity") or {}).get("diagnostic_state") == "needs_teaching")
        return (4, -1 if started else 0) if self.fair_new else (5, 0)

    def service_priority(self, priority: tuple, *, content_id: str, recent: bool,
                         unassessed: bool | None) -> tuple:
        """Apply focus and recency only to the collection key, never to the frozen priority.

        None means no pool preference applies. False denotes an introduction.
        """
        held = priority == (4, -1)
        key = ordered_priority(priority, recent)
        if self.focus_scope is not None:
            key = scoped_priority(key, sort_component(content_id, self.focus_scope), held=held)
        pool = int(unassessed != self.prefer_unassessed) if unassessed is not None and priority[0] >= 4 else 0
        return pool, key

    def choose_head(self, heads: Mapping[str, dict]) -> dict:
        """Continue an open introduction first, then apply focus and the preferred pool."""
        preferred = "additional" if self.prefer_unassessed else "introduction"
        opened = heads.get("introduction", {}).get("new_dispatch_continue")
        selected = "introduction" if opened else preferred if preferred in heads else next(iter(heads))
        inside = [pool for pool, head in heads.items() if head["content"]["id"] in (self.focus_scope or ())]
        if self.focus_scope is not None and not opened and len(heads) == 2 and len(inside) == 1:
            selected = inside[0]
        return {**heads[selected], "selected_course_pool": selected,
                "service_pool_candidates": {pool: {
                    "content_id": head["content"]["id"], "question_id": head["question"]["id"],
                    "ability": head["question"]["ability"], "kind": head["question"]["kind"]}
                    for pool, head in heads.items()}}
