"""StoreAdmission: the add-content use case put together for one learner store (design 13 S2).

The composition root of the package: the two caches (AdmissionCosts), the
workload context admission_workload reads, and the service. Built lazily by
its user (kanamemory.admission_runtime for the app) and replaced together
with the store object, like arrangement.assembly.StoreArrangement: the caches
belong to one connection.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..admission_workload import WorkloadContext
from .costs import AdmissionCosts
from .model import AddInputs
from .service import AddContentService


@dataclass(frozen=True)
class StoreAdmission:
    store: Any
    learning_store: Any
    costs: AdmissionCosts          # the question-plan preview (shared with the home counts) and the existing work
    workload: WorkloadContext      # what admission_workload reads
    service: AddContentService     # the operations of the add page

    @classmethod
    def for_store(cls, store, learning_store, *, paths: Callable[[], Any] | None = None,
                  repository: Callable[[], Any] | None = None,
                  inputs: Callable[[Any], AddInputs] | None = None,
                  arrangement: Callable[[], Any] | None = None) -> StoreAdmission:
        """``paths``: the app's current StudyPathService; ``repository``: its content repository;
        ``inputs(pending)``: the device abilities and settings, read at every workload count;
        ``arrangement()``: the store's StoreArrangement (its dispatcher measures the line behind its share,
        design 12 LS8), None: the suggestion keeps the route order.

        Without them only what needs none of them works (the caches, the
        course and kana dues); asking a missing one raises LookupError.
        """
        costs = AdmissionCosts(store)
        workload = WorkloadContext(store, learning_store, costs, paths or _missing("paths"),
                                   repository or _missing("repository"), inputs or _missing("inputs"))
        service = AddContentService(paths=workload.paths, workload=workload,
                                    restart=lambda: _restart_main_round(store), breadth=lambda: _breadth(store),
                                    behind=None if arrangement is None else lambda: _behind(arrangement),
                                    paused_members=None if arrangement is None else lambda: _paused_members(arrangement),
                                    set_review_paused=(
                                        None if arrangement is None
                                        else lambda members, paused: _set_review_paused(arrangement, members, paused)
                                    ))
        return cls(store, learning_store, costs, workload, service)

    def serves(self, store, learning_store) -> bool:
        return self.store is store and self.learning_store is learning_store


def _missing(name: str) -> Callable[..., Any]:
    def ask(*args):
        raise LookupError(f"StoreAdmission was built without {name}")
    return ask


def _breadth(store) -> bool:
    """Whether the learner's orientation is 广度优先 (the arrangement's preferences, one settings read); a stored
    value of a bad shape counts as not chosen (深度优先), as the suggestion then follows the route order."""
    from ..arrangement.model import Orientation
    from ..arrangement.services.preferences import ArrangementPreferences
    if not callable(getattr(store, "get_setting", None)):
        return False   # a store without settings (tests): no orientation was chosen
    try:
        return ArrangementPreferences(store).orientation() is Orientation.BREADTH
    except ValueError:
        return False


def _behind(arrangement: Callable[[], Any]) -> str | None:
    """The line behind its share of the new-content time now (ShareDispatcher.line_behind), or None; asked only
    when the orientation is 广度优先."""
    from ..domain import _utc
    return arrangement().dispatcher.line_behind(_utc(None), breadth=True)


def _paused_members(arrangement: Callable[[], Any]) -> frozenset[str]:
    review_filter = getattr(arrangement(), "review_filter", None)
    return frozenset() if review_filter is None else review_filter.paused_members()


def _set_review_paused(arrangement: Callable[[], Any], member_ids, paused: bool) -> frozenset[str]:
    review_filter = getattr(arrangement(), "review_filter", None)
    if review_filter is None:
        return frozenset()
    setting = review_filter.set_members_paused(member_ids, paused)
    return review_filter.paused_members(setting)


def _restart_main_round(store) -> None:
    """One new scheduling pass of the main lane after an enrollment (owner: practice_round)."""
    from ..practice_round import restart
    restart(store, lane="main", same_round=True)
