"""AddContentService: the business of the add-content page 添加学习内容.

The service reads through the path service's read operations, plans the
selection, counts its workload and writes through the existing owners
(StudyPathService.add_entries, create_personal_route; practice_round.restart
through the injected ``restart``). AddSession is one showing of the page: the
selection, the last plan and the re-entry flag of 创建路线. Neither imports
Toga or takes the app object; the page's display state (what is expanded,
whether 按顺序选多节 is open and what it says) comes in as arguments.

an operation does no more than the page did before: opening, a tick,
清空选择 and 加入勾选 each open one read operation, plan once and count the
workload once; a rebase also re-reads the route; the section-count preview
asks the path service for the next sections, as each keystroke did, and
for the next sections of each line, as its quick choice will.

The two-line view: each plan also draws the route's two
lines (study_lines.route_lines over the overview the session holds, with the
readiness the path service has in memory and the selection counted as known);
the quick choices take a line; 一并加入 ticks the lessons a line's next section
misses. The orientation is read once per opening or rebase (``breadth``), and
with it the line behind its share of the new-content time (``behind``,
the suggestion's rule (b) follows it).
"""
from __future__ import annotations

from collections.abc import Callable, Collection
import sqlite3
from typing import Any

from .. import admission_workload
from ..arrangement.settings import MAX_EXCLUDED_MEMBERS
from ..study_lines import (GRAMMAR, LINES, WORD, Recommendation, SectionNames, next_sections, readiness_ids,
                           route_lines, route_sections)
from ..study_path import SELECTION_CHANGED, selection_change_key
from ..study_path_display import active_route, closure_text, has_other_routes, route_key, route_kwargs, route_title
from ..study_path_selection import NodeKey, StudyPathReviewSelection, StudyPathSelection, line_shortcut_sections
from ..study_routes import CORE_ROUTE_ID, CORE_ROUTE_TITLE
from .display import (LINE_PREVIEW_VISIBLE, OUTSIDE_ROUTE, PREVIEW_VISIBLE, REMOVAL_SAVE_FAILED,
                      REVIEW_REFRESH_FAILED, REVIEW_SAVE_FAILED, ROUTE_EMPTY, ROUTE_SAVE_FAILED, SELECTION_REFRESH_FAILED,
                      SELECTION_SAVE_FAILED, UNTITLED,
                      AddDelta, AddPageModel, LinePreview, LinesModel, NodeModel, PendingChanges, PlanModel, Prerequisites,
                      RemovalModel, RouteProgressModel, ShortcutPreview, removal_confirm_label, removal_confirm_message,
                      route_switch, selection_feedback, tree_nodes, visible_rows)
from .model import AddResult, RemovalConfirmation, section_count

# What 加入并继续 turns into a message (the enrollment, the round restart and what the outer layer does next).
ENROLL_ERRORS = (ValueError, KeyError, sqlite3.Error, OSError)
RECOMMENDATION_CHANGED = "语法推荐已变化。请重新打开学习路线查看，或手动选择要加入的内容。"
REMOVAL_CONFIRM_REQUIRED = "请先查看待移出范围并确认，再保存变更。"


def enrollment_failure(error: BaseException, model: AddPageModel | None = None, *,
                       fallback_message: str = SELECTION_SAVE_FAILED) -> AddResult:
    """rejected with the error's own text for a refused enrollment/removal, failed for a storage error."""
    if isinstance(error, (ValueError, KeyError)):
        return AddResult("rejected", str(error), model=model)
    return AddResult("failed", fallback_message, model=model)


def _section_choices(sections):
    """All offered section IDs and their new entries, including the collapsed tail."""
    return tuple((s, ()) if isinstance(s, str) else
                 (s["id"], tuple(e["id"] for e in s["entries"] if e.get("state") == "new"))
                 for s in sections)


def _selected_supplements(overview, plan):
    """Only direct new word choices in optional sections. Never offer to undo automatic prerequisites."""
    if not plan:
        return ()
    direct = set(plan.get("selected_entry_ids", ())) - set(plan.get("prerequisite_entry_ids", ()))
    if not direct:
        return ()
    return tuple((entry["id"], entry["title"])
                 for section in route_sections(overview) if section.get("optional")
                 for entry in section.get("entries", ())
                 if entry.get("id") in direct and entry.get("state", "new") == "new"
                 and entry.get("kind") == "learning" and entry.get("family") == "word" and entry.get("title"))


class AddSession:
    """One showing of the add page: kept while the page is on screen or in the back stack.

    ``selection``: the StudyPathSelection over the shown route's overview;
    ``plan``: the last preview_entries result (None after a failed plan);
    ``removal_plan``: the last preview_removal result (None when nothing is marked for removal);
    ``cascade_dependents``: whether removing items also removes enrolled downstream dependents;
    ``saving_route``: True while 创建路线 is writing. No database state is
    held: every operation opens its own read operation.
    """

    def __init__(self, selection: StudyPathSelection, review: StudyPathReviewSelection | None = None):
        self.selection = selection
        self.review = review
        self.plan: dict | None = None
        self.removal_plan: dict | None = None
        self.cascade_dependents = False
        self.saving_route = False
        self.show_recommendation = True
        self.recommendation: Recommendation | None = None
        self.selected_recommendation: str | None = None
        self.section_choices = {}
        self.breadth = False   # the learner's orientation is 广度优先 (read at opening and at each rebase)
        self.behind: str | None = None   # the line behind its share of new content (read with ``breadth``)
        self.line_filter: str | None = None   # None (全部), GRAMMAR (语法), or WORD (词汇表达)
        self._shown: dict[NodeKey, NodeModel] = {}   # the rows last drawn; a delta reports on these
        self._shown_unwindowed = None
        self._window_source = None
        self._window_filter = None

    @property
    def route_id(self) -> str | None:
        """The shown route for the path service (None: the core route)."""
        return self.selection.route_id

    @property
    def has_pending_removals(self) -> bool:
        return bool(self.selection.removed_count)

    def rows(self, expanded: Collection[NodeKey], *, window=None) -> tuple:
        """The visible rows under ``expanded`` (expanding is display only: no read, no plan)."""
        overview = self.selection.overview
        reuse = window is not None and self._window_source is overview and self._window_filter == self.line_filter
        rows = visible_rows(self.selection, expanded, self.review, line_filter=self.line_filter, window=window,
                            previous=self._shown if reuse else None)
        self._window_source = overview if window is not None else None
        self._window_filter = self.line_filter
        self._shown = {row.key: row for row in rows if isinstance(row, NodeModel)}
        self._shown_unwindowed = None if window is not None else (frozenset(expanded), self.line_filter)
        return rows

    def shown_rows(self, expanded: Collection[NodeKey]) -> tuple[NodeModel, ...]:
        """Web can serialize the full visible layout while retaining its unaffected row models."""
        if self._shown_unwindowed == (frozenset(expanded), self.line_filter):
            return tuple(self._shown.values())
        return self.rows(expanded)

    def route_progress(self) -> RouteProgressModel:
        """Current route-level per-line progress summary (语法 and 词汇表达) with active tree filter."""
        return RouteProgressModel.of(self.selection.overview, active_filter=self.line_filter)

    def pending_changes(self, *, includes_add: bool = True) -> PendingChanges:
        selection = self.selection
        adds = ()
        if includes_add:
            adds = self.plan["entry_ids"] if self.plan is not None else selection.selected_entry_ids
        removals = self.removal_plan["entry_ids"] if self.removal_plan is not None else selection.removed_entry_ids
        return PendingChanges(len(adds), len(removals), selection.outside_line_count(adds, self.line_filter),
                              selection.outside_line_count(removals, self.line_filter))

    def changed_rows(self, keys=None) -> tuple[NodeModel, ...]:
        """The drawn rows whose selection or review state changed since they were last handed out."""
        changed = []
        shown = self._shown
        rows = shown.items() if keys is None else ((key, shown[key]) for key in keys if key in shown)
        for key, row in rows:
            status = self.selection.node_status(key, line_filter=self.line_filter)
            review_status = (
                None if self.review is None else self.review.node_status(key, line_filter=self.line_filter)
            )
            if status != row.status or review_status != row.review_status:
                row = self._shown[key] = row.with_status(status, review_status)
                changed.append(row)
        return tuple(changed)

    def selection_feedback(self) -> dict | None:
        """The selection tree's fragment for the last plan, without display fields; None after a failed plan."""
        if self.plan is None:
            return None
        base = selection_feedback(self.plan)
        rem = self.removal_plan
        if rem and rem.get("direct_count"):
            return {
                **base,
                "removed_count": rem["total_count"],
                "direct_removed_count": rem["direct_count"],
                "dependent_removed_count": rem["dependent_count"],
                "cascade_dependents": bool(rem.get("cascade_dependents")),
            }
        return base


class AddContentService:
    """The operations of the add page, one call each; the session is the caller's.

    ``paths``: the current StudyPathService (asked at each operation, as the
    page did); ``workload``: the admission_workload.WorkloadContext of this
    store; ``restart``: one new pass of the main round (practice_round.restart
    of this store, an owner call); ``breadth()``: whether the learner's
    orientation is 广度优先 (one settings read; None: never, the suggestion
    is the route's next section); ``behind()``: the line behind its share of
    the new-content time (the arrangement's ShareDispatcher.line_behind; None:
    no arrangement, the suggestion's rule (b) keeps the route order).
    """

    def __init__(self, *, paths: Callable[[], Any], workload: admission_workload.WorkloadContext,
                 restart: Callable[[], object], breadth: Callable[[], bool] | None = None,
                 behind: Callable[[], str | None] | None = None,
                 paused_members: Callable[[], Collection[str]] | None = None,
                 set_review_paused: Callable[[Collection[str], bool], Collection[str]] | None = None):
        self._paths = paths
        self._workload = workload
        self._restart = restart
        self._breadth = breadth
        self._behind = behind
        self._paused_members = paused_members
        self._set_review_paused = set_review_paused

    # ------------------------------------------------------------ opening and rebasing
    def open(self, *, route_id: str | None = None,
             selection_key: NodeKey | None = None,
             additional_sections: tuple[str, ...] = (),
             recommendation_id: str | None = None,
             expected_recommendation: Recommendation | None = None,
             path_service=None) -> tuple[AddSession, AddPageModel]:
        """A new session on ``route_id`` (default: the current route; an old link to a route that is gone shows
        the current route) with ``selection_key`` chosen when explicitly requested (nothing preselected by default),
        and the whole page."""
        service = self._paths() if path_service is None else path_service
        shown = route_id or active_route(service)
        if route_key(shown) is not None and shown not in service.route_set():
            shown = active_route(service)  # an old link to a route that is gone
        route = route_kwargs(shown)
        with service.read_operation() as read:
            overview = read.overview(**route)
            selection = StudyPathSelection(overview, route_id=route_key(shown))
            review = (
                StudyPathReviewSelection(selection.overview, self._paused_members(),
                                         grammar_taxonomy=selection.grammar_taxonomy)
                if self._paused_members is not None
                else None
            )
            session = AddSession(selection, review=review)
            self._orient(session)
            expanded = _choose(session.selection, overview, selection_key)
            if additional_sections:
                session.selection.select_many(("section", sid) for sid in additional_sections)
            session.show_recommendation = selection_key is None and not additional_sections
            session.recommendation = self._recommendation(service, session, overview)
            recommendation_notice = None
            if recommendation_id:
                if (self._matches_recommendation(session, recommendation_id)
                        and (expected_recommendation is None or expected_recommendation == session.recommendation)):
                    self._choose_recommendation(session)
                elif session.recommendation is not None:
                    recommendation_notice = "推荐已更新，尚未勾选。请查看后再选择。"
                else:
                    recommendation_notice = RECOMMENDATION_CHANGED
            nodes = session.rows(expanded)
            plan = self._plan(session, read)
            switch = _route_switch(read.service, shown)
        return session, AddPageModel(nodes, frozenset(expanded), plan, bool(route), route_switch=switch,
                                     prerequisites=self.prerequisites(session, open=False),
                                     has_review=session.review is not None,
                                     route_progress=session.route_progress(),
                                     line_filter=session.line_filter, recommendation=session.recommendation,
                                     recommendation_notice=recommendation_notice)

    def resume(self, session: AddSession, selection_key: NodeKey | None = None) -> AddPageModel:
        """Open the normal confirmation page without discarding edits made in a branch."""
        expanded = _choose(session.selection, session.selection.overview, selection_key,
                           line_filter=session.line_filter)
        return self.refresh(session, expanded=expanded)

    def sync_review(self, session: AddSession) -> None:
        """Refresh after changing the whole scope's pause setting in a detail view."""
        if session.review is not None and self._paused_members is not None:
            session.review.set_paused(self._paused_members())

    def refresh(self, session: AddSession, *, expanded: Collection[NodeKey], preview_text: str | None = None,
                prerequisites_open: bool = False, window=None) -> AddPageModel:
        """Rebase on what is enrolled now (after Back, around 加入并继续): re-read the route, keep the choices that
        are still new, and redraw everything; ``preview_text``: the section count while 按顺序选多节 is open;
        ``prerequisites_open``: whether the page shows the prerequisite titles (they are read here, with the
        page, so that 加入并继续 reads them before it writes)."""
        with self._paths().read_operation() as read:
            route = route_kwargs(session.route_id)
            session.selection.refresh(read.overview(**route))
            if session.review is not None and self._paused_members is not None:
                session.review.refresh(session.selection.overview, self._paused_members(),
                                       grammar_taxonomy=session.selection.grammar_taxonomy)
            self._orient(session)
            session.recommendation = self._recommendation(read.service, session, session.selection.overview)
            nodes = session.rows(expanded, window=window)
            preview = None if preview_text is None else self._preview(session, preview_text, read)
            plan = self._plan(session, read)
        return AddPageModel(nodes, frozenset(expanded), plan, bool(route), preview=preview,
                            prerequisites=self.prerequisites(session, open=prerequisites_open),
                            has_review=session.review is not None,
                            route_progress=session.route_progress(),
                            line_filter=session.line_filter, recommendation=session.recommendation)

    def replan(self, session: AddSession, *, prerequisites_open: bool = False) -> tuple[PlanModel, Prerequisites | None]:
        """Recompute only the current selection plan and lines (e.g. after background readiness loads)."""
        with self._paths().read_operation() as read:
            plan = self._plan(session, read)
        return plan, self.prerequisites(session, open=prerequisites_open)

    def set_line_filter(
        self,
        session: AddSession,
        line_filter: str | None,
        *,
        expanded: Collection[NodeKey],
        window=None,
    ) -> tuple[tuple, RouteProgressModel]:
        """Switch the visible tree filter (None=全部, GRAMMAR=语法, WORD=词汇表达) without changing selection."""
        normalized = line_filter if line_filter in {GRAMMAR, WORD} else None
        session.line_filter = normalized
        return session.rows(expanded, window=window), session.route_progress()

    # ------------------------------------------------------------ changing the selection
    def toggle(self, session: AddSession, key: NodeKey) -> AddDelta:
        """Tick or untick one node (scoped to the active line filter when filtered)."""
        session.selection.toggle(key, line_filter=session.line_filter)
        if session.selected_recommendation not in session.selection.selected_entry_ids:
            session.selected_recommendation = None
        return self._replan(session, changed_keys=session.selection.related_selection_keys(key, session.line_filter))

    def toggle_review(self, session: AddSession, key: NodeKey) -> AddDelta:
        """Toggle review participation for one node and persist immediately without altering add selection."""
        if session.review is None or self._set_review_paused is None:
            return AddDelta()
        members, paused = session.review.toggle_plan(key, line_filter=session.line_filter)
        if not members:
            return AddDelta()
        notice = rejection = ""
        try:
            updated = self._set_review_paused(members, paused)
        except ValueError as exc:
            if exc.args == ("Too many paused items",):
                if paused:
                    reason = "未能暂停。所选内容会超出单项暂停上限"
                    alternative = "也可以减少本次暂停的内容。"
                else:
                    reason = "未能恢复。范围内其余内容需逐项暂停，会超出单项暂停上限"
                    alternative = "如需恢复整个范围，请到「学习重点」的「暂不复习」列表操作。"
                return AddDelta(rejection=(
                    f"{reason}（{MAX_EXCLUDED_MEMBERS} 项）。请先在学习路线恢复部分单项，再重试。"
                    f"{alternative}"
                ))
            return AddDelta(rejection=str(exc))
        except (sqlite3.Error, OSError):
            if self._paused_members is None:
                return AddDelta(rejection=REVIEW_SAVE_FAILED)
            try:
                updated = frozenset(self._paused_members())
            except (sqlite3.Error, OSError):
                return AddDelta(rejection=REVIEW_SAVE_FAILED)
            if all((member in updated) == paused for member in members):
                notice = REVIEW_REFRESH_FAILED
            else:
                rejection = REVIEW_SAVE_FAILED
        changed = session.review.set_paused(updated)
        return AddDelta(session.changed_rows(session.selection.related_review_keys(changed)),
                        rejection=rejection, notice=notice)

    def clear(self, session: AddSession, *, replan: bool = True) -> AddDelta | None:
        """清空选择. ``replan`` False: only the selection is emptied and nothing is read (a 清空选择 kept from
        a page that was left; step A pinned that it still empties the selection)."""
        session.selection.clear()
        session.selected_recommendation = None
        session.cascade_dependents = False
        session.removal_plan = None
        return self._replan(session) if replan else None

    def undo_removals(self, session: AddSession) -> AddDelta:
        """Undo staged removals across all filters and retain the new additions."""
        keys = session.selection.related_keys(session.selection.removed_entry_ids)
        session.selection.clear_removals()
        session.cascade_dependents = False
        session.removal_plan = None
        return self._replan(session, changed_keys=keys)

    def set_cascade_dependents(self, session: AddSession, enabled: bool) -> AddDelta:
        """Toggle whether removing enrolled items also removes enrolled downstream dependents."""
        session.cascade_dependents = bool(enabled)
        return self._replan(session)

    def select_next(self, session: AddSession, count_text: str, line: str | None = None) -> AddDelta:
        """加入勾选: add the route's next ``count_text`` sections to the selection (nothing is enrolled);
        ``line`` (study_lines.WORD / GRAMMAR, 只勾选词汇 / 只勾选语法): the next sections of that line."""
        try:
            count = section_count(count_text)
        except ValueError as exc:
            return AddDelta(rejection=str(exc))
        route = route_kwargs(session.route_id)
        with self._paths().read_operation() as read:
            sections = read.plan_next(count, **route) if line is None else line_shortcut_sections(read.overview(**route), count, line)
            if session.section_choices and session.section_choices.get((count, line)) != _section_choices(sections):
                return AddDelta(rejection="可选小节已变化，这次没有勾选。请核对更新后的预览。", refresh_preview=True)
            changed = session.selection.select_many(
                (("section", section if isinstance(section, str) else section["id"]) for section in sections),
                line_filter=line)
            return self._replan(session, read, changed_keys=session.selection.related_keys(changed))

    def select_entries(self, session: AddSession, entry_ids) -> AddDelta:
        """一并加入: tick these entries (the lessons a line's next section misses; nothing is enrolled)."""
        changed = session.selection.select_many(("entry", entry_id) for entry_id in entry_ids)
        return self._replan(session, changed_keys=session.selection.related_keys(changed))

    def unselect_supplement(self, session: AddSession, entry_id: str) -> AddDelta:
        """Withdraw one explicit choice, even when its row is outside the visible line filter."""
        selection = session.selection
        if (entry_id not in selection.selected_entry_ids
                or entry_id not in dict(_selected_supplements(selection.overview, session.plan))):
            return AddDelta(rejection=RECOMMENDATION_CHANGED)
        selection.select(("entry", entry_id), False)
        if session.selected_recommendation == entry_id:
            session.selected_recommendation = None
        return self._replan(session, changed_keys=selection.related_keys({entry_id}))

    def select_optional_word(self, session: AddSession, entry_id: str, *, selected: bool = True) -> AddDelta:
        """Change an explicit tick only while the displayed offer is current."""
        shown = session.recommendation
        if not shown or session.line_filter is not None or not any(w.entry_id == entry_id for w in shown.optional_words):
            return AddDelta(rejection=RECOMMENDATION_CHANGED)
        with self._paths().read_operation() as read:
            overview = read.overview(**route_kwargs(session.route_id))
            if self._recommendation(read.service, session, overview) != shown:
                return AddDelta(rejection=RECOMMENDATION_CHANGED)
            if selected:
                changed = session.selection.select_many((("entry", entry_id),))
            else:
                if (entry_id not in session.selection.selected_entry_ids or not session.plan
                        or entry_id not in session.plan["selected_entry_ids"]
                        or entry_id in session.plan["prerequisite_entry_ids"]):
                    return AddDelta(rejection=RECOMMENDATION_CHANGED)
                session.selection.select(("entry", entry_id), False)
                changed = {entry_id}
            return self._replan(session, read, changed_keys=session.selection.related_keys(changed))

    def select_recommendation(self, session: AddSession, entry_id: str) -> AddDelta:
        """Select the displayed lesson only. The normal submit control still asks for consent."""
        if session.line_filter is not None or not self._matches_recommendation(session, entry_id):
            return AddDelta(rejection=RECOMMENDATION_CHANGED)
        with self._paths().read_operation() as read:
            overview = read.overview(**route_kwargs(session.route_id))
            recommendation = self._recommendation(read.service, session, overview)
            if recommendation != session.recommendation:
                return AddDelta(rejection=RECOMMENDATION_CHANGED)
            session.selection.refresh(overview)
            session.recommendation = recommendation
            self._choose_recommendation(session)
            return self._replan(session, read)

    def _recommendation(self, paths, session, overview):
        method = getattr(paths, "recommend_new", None)
        if not session.show_recommendation or not callable(method):
            return None
        return method(overview, route_id=session.route_id, kinds=lambda: self._workload.inputs(None).course_kinds,
                      paused_members=self._paused_members)

    @staticmethod
    def _matches_recommendation(session, entry_id):
        return session.recommendation is not None and session.recommendation.entry_id == entry_id

    @staticmethod
    def _choose_recommendation(session):
        entry_id = session.recommendation.entry_id
        session.selection.select(("entry", entry_id))
        session.selected_recommendation = entry_id

    def readiness_job(self, session: AddSession):
        """A worker-thread callable that reads the readiness the session's lines lack (the outer layer runs it
        and then rebases the page), or None when nothing is missing or the path service keeps none."""
        make = getattr(self._paths(), "line_readiness_job", None)
        return make(readiness_ids(session.selection.overview)) if callable(make) else None

    def preview_sections(self, session: AddSession, count_text: str) -> ShortcutPreview:
        """What 加入勾选 would select for ``count_text`` (the shortcut opening and every keystroke)."""
        return self._preview(session, count_text, None)

    # ------------------------------------------------------------ queries of the drawn page
    def prerequisites(self, session: AddSession, *, open: bool) -> Prerequisites | None:
        """The prerequisites line of the last plan (None after a failed plan); the titles only while ``open``.

        Titles inside the route come from the tree; on a route, the others come
        from the whole catalogue and are marked （路线外）.
        """
        plan = session.plan
        if plan is None:
            return None
        if not plan["prerequisite_count"] or not open:
            return Prerequisites(plan["prerequisite_count"], open)
        ordered = plan["prerequisite_entry_ids"]
        identities = set(ordered)
        titles = {key[1]: value.get("title", UNTITLED)
                  for key, value, _ in tree_nodes(session.selection.overview)
                  if key[0] == "entry" and key[1] in identities}
        if session.route_id and identities - titles.keys():
            catalogue = self._paths().entries
            for eid in identities - titles.keys():
                titles[eid] = catalogue.get(eid, {}).get("title", UNTITLED) + OUTSIDE_ROUTE
        return Prerequisites(plan["prerequisite_count"], open,
                             tuple(titles.get(eid, UNTITLED) for eid in ordered))

    def removal_details(self, session: AddSession, *, open: bool = False) -> RemovalModel | None:
        """Current staged removal summary and, while ``open``, the titles of direct and downstream entries."""
        rem = session.removal_plan
        if not rem or not rem.get("direct_count"):
            return None
        if not open:
            return RemovalModel(
                direct_count=rem["direct_count"],
                dependent_count=rem["dependent_count"],
                total_count=rem["total_count"],
                cascade_dependents=bool(rem.get("cascade_dependents")),
                open=False,
            )
        paths = self._paths()
        catalogue = getattr(paths, "entries", {}) or {}

        def title_of(eid: str) -> str:
            title = session.selection.entry_title(eid)
            if title is not None:
                return title
            base = catalogue.get(eid, {}).get("title", UNTITLED)
            return base + OUTSIDE_ROUTE if session.route_id else base

        direct_titles = tuple(title_of(eid) for eid in rem.get("direct_entry_ids", ()))
        dep_titles = tuple(title_of(eid) for eid in rem.get("dependent_entry_ids", ()))
        counter = getattr(paths, "removal_record_count", None)
        try:
            count = counter(rem["entry_ids"], **route_kwargs(session.route_id)) if callable(counter) else None
        except (sqlite3.Error, OSError):
            count = None
        return RemovalModel(
            direct_count=rem["direct_count"],
            dependent_count=rem["dependent_count"],
            total_count=rem["total_count"],
            cascade_dependents=bool(rem.get("cascade_dependents")),
            open=True,
            titles=direct_titles,
            dependent_titles=dep_titles,
            record_count=count,
        )

    def removal_confirm_message(self, session: AddSession, *, destination: str = "home") -> str | None:
        """Confirmation dialog body for staged removals, or None when nothing is staged for removal."""
        confirmation = self.removal_confirmation(session, destination=destination)
        return confirmation.message if confirmation else None

    def removal_confirmation(self, session: AddSession, *, destination: str) -> RemovalConfirmation | None:
        """Capture the destructive scope when constructing the confirmation dialog."""
        includes_add = destination == "apply"
        if includes_add and session.plan is None:
            return None
        details = self.removal_details(session, open=True)
        if details is None or not details.active:
            return None
        addition = session.plan if includes_add else None
        message = removal_confirm_message(
            details,
            selected_count=session.selection.selected_count,
            prerequisite_count=(addition or {}).get("prerequisite_count", 0),
            destination=destination,
            outside_filter_text=session.pending_changes(includes_add=includes_add).outside_filter_text,
        )
        action = removal_confirm_label(destination, adds=bool(addition and addition["selected_entry_ids"]))
        return RemovalConfirmation(message, selection_change_key(addition, session.removal_plan), action,
                                   details.record_count)

    # ------------------------------------------------------------ writing
    def _finish_selection(self, session, model, shown, *, added, removed):
        if added and session.selected_recommendation is not None:
            session.selected_recommendation = None
            session.recommendation = None
        if removed:
            session.selection.clear_removals()
            session.cascade_dependents = False
            session.removal_plan = None
        message = ""
        try:
            self._restart()
        except ENROLL_ERRORS:
            message = SELECTION_REFRESH_FAILED
        if removed:
            try:
                model = self.refresh(session, **shown)
            except ENROLL_ERRORS:
                model = None
                message = SELECTION_REFRESH_FAILED
        return AddResult("ok", message, model=model, added=added, removed=removed)

    def apply_removals(self, session: AddSession, *, expanded: Collection[NodeKey],
                       preview_text: str | None = None, prerequisites_open: bool = False,
                       confirmation: RemovalConfirmation | None = None) -> AddResult:
        """Apply only staged removals (used when confirming removal while returning to main screen)."""
        shown = dict(expanded=expanded, preview_text=preview_text, prerequisites_open=prerequisites_open)
        expected = confirmation.expected if confirmation else selection_change_key(None, session.removal_plan)
        model = self.refresh(session, **shown)
        removed_ids = list(session.selection.removed_entry_ids)
        if not removed_ids:
            return AddResult("ignored", model=model)
        if confirmation is None:
            return AddResult("rejected", REMOVAL_CONFIRM_REQUIRED, model=model)
        cascade = session.cascade_dependents
        record_options = ({"expected_record_count": confirmation.record_count}
                          if confirmation.record_count is not None else {})
        try:
            _, removal = self._paths().change_entries(
                (), removed_ids, expected=expected, cascade_dependents=cascade, **route_kwargs(session.route_id),
                **record_options,
            )
        except ENROLL_ERRORS as exc:
            return enrollment_failure(exc, self.refresh(session, **shown), fallback_message=REMOVAL_SAVE_FAILED)
        if not removal["removed_entry_ids"]:
            return AddResult("ignored", model=model)
        return self._finish_selection(session, model, shown, added=False, removed=True)

    def submit(self, session: AddSession, *, expanded: Collection[NodeKey], preview_text: str | None = None,
               prerequisites_open: bool = False, confirmation: RemovalConfirmation | None = None) -> AddResult:
        """Rebase and save the selection, then refresh the practice round."""
        shown = dict(expanded=expanded, preview_text=preview_text, prerequisites_open=prerequisites_open)
        shown_recommendation = session.recommendation
        expected = confirmation.expected if confirmation else selection_change_key(session.plan, session.removal_plan)
        model = self.refresh(session, **shown)
        removed_ids = list(session.selection.removed_entry_ids)
        selected_ids = list(session.selection.selected_entry_ids)
        if not model.plan.valid:
            return AddResult("rejected", model.plan.summary, model=model)
        if removed_ids and confirmation is None:
            return AddResult("rejected", REMOVAL_CONFIRM_REQUIRED, model=model)
        recommendation_id = session.selected_recommendation
        if recommendation_id is not None:
            current = session.recommendation
            if (current is None or current.entry_id != recommendation_id or current != shown_recommendation
                    or selection_change_key(session.plan, session.removal_plan) != expected):
                return AddResult("rejected", RECOMMENDATION_CHANGED, model=model)
        if not model.plan.can_submit:
            return AddResult("ignored", model=model)
        if selection_change_key(session.plan, session.removal_plan) != expected:
            return AddResult("rejected", SELECTION_CHANGED, model=model)
        route = route_kwargs(session.route_id)
        record_options = ({"expected_record_count": confirmation.record_count}
                          if confirmation is not None and confirmation.record_count is not None else {})
        try:
            # Even an add-only preview can gain a prerequisite between the rebase
            # above and the write. Compare the same identities under the write lock.
            addition, removal = self._paths().change_entries(
                selected_ids, removed_ids, expected=expected,
                cascade_dependents=bool(removed_ids) and session.cascade_dependents,
                **route, **record_options,
            )
            added = bool(addition and addition["entry_ids"])
            removed = bool(removal["removed_entry_ids"])
        except ENROLL_ERRORS as exc:
            fallback = REMOVAL_SAVE_FAILED if removed_ids and not selected_ids else SELECTION_SAVE_FAILED
            return enrollment_failure(exc, self.refresh(session, **shown), fallback_message=fallback)
        if not (added or removed):
            return AddResult("ignored", model=model)
        return self._finish_selection(session, model, shown, added=added, removed=removed)

    def save_collection(self, session: AddSession, title: str, targets) -> AddResult:
        ids = list(dict.fromkeys(targets))
        if any(session.selection.entry_state(k) not in ("added", "completed") for k in ids):
            return AddResult("rejected", "课程状态已变化，请重新选择收藏。")
        return self._store_route(session, title, ids)

    def save_route(self, session: AddSession, title: str) -> AddResult:
        return self._store_route(session, title, list(session.selection.selected_entry_ids))

    def _store_route(self, session: AddSession, title: str, selected) -> AddResult:
        """创建路线: save the selection as a personal route (nothing is enrolled); ok carries its route_id."""
        if session.saving_route:
            return AddResult("ignored")
        if not selected:
            return AddResult("rejected", ROUTE_EMPTY)
        session.saving_route = True
        try:
            route_id = self._paths().create_personal_route(title, selected)
        except ValueError as exc:
            return AddResult("rejected", str(exc))
        except (sqlite3.Error, OSError):
            return AddResult("failed", ROUTE_SAVE_FAILED)
        finally:
            session.saving_route = False
        return AddResult("ok", route_id=route_id)

    # ------------------------------------------------------------ inside
    def _replan(self, session: AddSession, read=None, *, changed_keys=None) -> AddDelta:
        if read is None:
            with self._paths().read_operation() as read:
                return self._replan(session, read, changed_keys=changed_keys)
        nodes = session.changed_rows(changed_keys)
        return AddDelta(nodes, self._plan(session, read))

    def _plan(self, session: AddSession, read) -> PlanModel:
        """Plan the selection under ``read``; the workload is counted in the same read context."""
        read.check_active()
        selection = session.selection
        route = route_kwargs(session.route_id)
        can_save_route = bool(selection.selected_entry_ids)
        removal_model = self._preview_removal(session, read, route)
        try:
            removing = (session.removal_plan or {}).get("entry_ids", ())
            addition_options = {"removing": removing} if removing and selection.selected_entry_ids else {}
            plan = read.preview_entries(selection.selected_entry_ids, **route, **addition_options)
        except (ValueError, KeyError) as exc:
            session.plan = None
            return PlanModel.failed(str(exc), selection.selected_entry_ids,
                                    can_save_route=can_save_route, removal=removal_model)
        session.plan = plan
        # where the closure's items sit (one progress, different routes).
        routes_line = closure_text(read.service, plan) if route else None
        # A route's closure can reach items outside that route; the core
        # overview holds every catalogue entry with the same item-level states.
        workload = admission_workload.admission_snapshot(
            self._workload, plan, overview=read.overview() if route else selection.overview, read=read)
        return PlanModel.planned(plan, workload, admission_workload.admission_text(workload),
                                 routes_line=routes_line, can_save_route=can_save_route,
                                 lines=self._lines(session, plan, getattr(read, "service", None)),
                                 removal=removal_model)

    def _preview_removal(self, session: AddSession, read, route: dict) -> RemovalModel | None:
        removed_ids = session.selection.removed_entry_ids
        if not removed_ids:
            session.removal_plan = None
            return None
        preview_fn = getattr(read, "preview_removal", None)
        if not callable(preview_fn):
            preview_fn = getattr(self._paths(), "preview_removal", None)
        if callable(preview_fn):
            rem = preview_fn(removed_ids, cascade_dependents=session.cascade_dependents, **route)
        else:
            rem = {
                "direct_entry_ids": list(removed_ids),
                "dependent_entry_ids": [],
                "entry_ids": list(removed_ids),
                "direct_count": len(removed_ids),
                "dependent_count": 0,
                "total_count": len(removed_ids),
                "cascade_dependents": bool(session.cascade_dependents),
            }
        session.removal_plan = rem
        if not rem.get("direct_count"):
            return None
        return RemovalModel(
            direct_count=rem["direct_count"],
            dependent_count=rem["dependent_count"],
            total_count=rem["total_count"],
            cascade_dependents=bool(rem.get("cascade_dependents")),
            open=False,
        )

    def _lines(self, session: AddSession, plan, service) -> LinesModel:
        """The two lines of the shown route: the selection and its prerequisites count as known."""
        overview = session.selection.overview
        known = getattr(service, "line_readiness", None)
        readiness = (known(readiness_ids(overview), kinds=lambda: self._workload.inputs(None).course_kinds)
                     if callable(known) else None)
        ticked = (*session.selection.selected_entry_ids, *plan.get("prerequisite_entry_ids", ()))
        lines = route_lines(overview, readiness=readiness, ticked=ticked, breadth=session.breadth, behind=session.behind)
        return LinesModel.of(lines, show_suggestion=session.recommendation is None or session.line_filter is not None,
                             selected_words=_selected_supplements(overview, plan))

    def _orientation(self) -> bool:
        return bool(self._breadth()) if self._breadth is not None else False

    def _orient(self, session: AddSession) -> None:
        """The orientation and, under breadth, the line behind its share (one clock read)."""
        session.breadth = self._orientation()
        session.behind = self._behind() if session.breadth and self._behind is not None else None

    def _preview(self, session: AddSession, count_text: str, read) -> ShortcutPreview:
        session.section_choices = {}
        try:
            count = section_count(count_text)
        except ValueError:
            return ShortcutPreview.invalid(count_text)
        route = route_kwargs(session.route_id)
        # One overview of the route for the whole preview (one pass: a plan per button read the route three times).
        # 加入勾选, 只勾选词汇 and 只勾选语法 ask plan_next(count) and plan_next(count, line=…) of their read, which is
        # study_lines.next_sections over that read's overview: the preview applies the same rule to its overview.
        overview = (read if read is not None else self._paths()).overview(**route)
        # Sections that share a title are named apart (study_lines.section_name), in both parts of the preview.
        names = SectionNames(overview)
        sections = next_sections(overview, count)
        session.section_choices[count, None] = _section_choices(sections)
        visible = sections[:PREVIEW_VISIBLE]
        complete = None
        if not sections:
            complete = route_title(self._paths(), route["route_id"]) if route else CORE_ROUTE_TITLE
        lines = []
        for line in LINES:
            planned = line_shortcut_sections(overview, count, line)
            session.section_choices[count, line] = _section_choices(planned)
            lines.append(LinePreview.of(line, [section["id"] for section in planned],
                                        [names(section) for section in planned[:LINE_PREVIEW_VISIBLE]]))
        return ShortcutPreview.planned(count_text, count, sections, visible, complete, lines, names=names)


class AddOperations:
    """The service bound to one session: what one showing of the add page can ask.

    The page (admission.ui.add_page) uses the selection and preview
    operations and draws what they return; ``submit`` and ``save_route`` are
    the outer layer's, because what follows them is navigation. No app object
    and no Toga: the outer layer builds one per showing and keeps it with the page.
    """

    def __init__(self, service: AddContentService, session: AddSession):
        self._service = service
        self.session = session

    # ------------------------------------------------------------ the page's
    def rows(self, expanded: Collection[NodeKey]) -> tuple[NodeModel, ...]:
        return self.session.rows(expanded)

    def window_rows(self, expanded: Collection[NodeKey], window) -> tuple:
        return self.session.rows(expanded, window=window)

    def set_line_filter(
        self,
        line_filter: str | None,
        *,
        expanded: Collection[NodeKey],
        window=None,
    ) -> tuple[tuple, RouteProgressModel]:
        return self._service.set_line_filter(self.session, line_filter, expanded=expanded, window=window)

    def toggle(self, key: NodeKey) -> AddDelta:
        return self._service.toggle(self.session, key)

    def toggle_review(self, key: NodeKey) -> AddDelta:
        return self._service.toggle_review(self.session, key)

    def clear(self, *, replan: bool = True) -> AddDelta | None:
        return self._service.clear(self.session, replan=replan)

    def undo_removals(self) -> AddDelta:
        return self._service.undo_removals(self.session)

    def pending_changes(self) -> PendingChanges:
        return self.session.pending_changes()

    def set_cascade_dependents(self, enabled: bool) -> AddDelta:
        return self._service.set_cascade_dependents(self.session, enabled)

    def select_next(self, count_text: str, line: str | None = None) -> AddDelta:
        return self._service.select_next(self.session, count_text, line)

    def select_entries(self, entry_ids) -> AddDelta:
        return self._service.select_entries(self.session, entry_ids)

    def unselect_supplement(self, entry_id: str) -> AddDelta:
        return self._service.unselect_supplement(self.session, entry_id)

    def select_optional_word(self, entry_id: str, *, selected: bool = True) -> AddDelta:
        return self._service.select_optional_word(self.session, entry_id, selected=selected)

    def select_recommendation(self, entry_id: str) -> AddDelta:
        return self._service.select_recommendation(self.session, entry_id)

    def readiness_job(self):
        return self._service.readiness_job(self.session)

    def preview_sections(self, count_text: str) -> ShortcutPreview:
        return self._service.preview_sections(self.session, count_text)

    def prerequisites(self, *, open: bool) -> Prerequisites | None:
        return self._service.prerequisites(self.session, open=open)

    def removal_details(self, *, open: bool = False) -> RemovalModel | None:
        return self._service.removal_details(self.session, open=open)

    def has_pending_removals(self) -> bool:
        return self.session.has_pending_removals

    def removal_confirmation(self, *, destination: str) -> RemovalConfirmation | None:
        return self._service.removal_confirmation(self.session, destination=destination)

    def selection_feedback(self) -> dict | None:
        return self.session.selection_feedback()

    def refresh(self, *, expanded: Collection[NodeKey], preview_text: str | None = None,
                prerequisites_open: bool = False, window=None) -> AddPageModel:
        return self._service.refresh(self.session, expanded=expanded, preview_text=preview_text,
                                     prerequisites_open=prerequisites_open, window=window)

    def replan(self, *, prerequisites_open: bool = False) -> tuple[PlanModel, Prerequisites | None]:
        return self._service.replan(self.session, prerequisites_open=prerequisites_open)

    # ------------------------------------------------------------ the outer layer's
    def apply_removals(self, *, expanded: Collection[NodeKey], preview_text: str | None = None,
                       prerequisites_open: bool = False, confirmation: RemovalConfirmation | None = None) -> AddResult:
        return self._service.apply_removals(self.session, expanded=expanded, preview_text=preview_text,
                                            prerequisites_open=prerequisites_open, confirmation=confirmation)

    def submit(self, *, expanded: Collection[NodeKey], preview_text: str | None = None,
               prerequisites_open: bool = False, confirmation: RemovalConfirmation | None = None) -> AddResult:
        return self._service.submit(self.session, expanded=expanded, preview_text=preview_text,
                                    prerequisites_open=prerequisites_open, confirmation=confirmation)

    def save_collection(self, title: str, targets) -> AddResult:
        return self._service.save_collection(self.session, title, targets)

    def save_route(self, title: str) -> AddResult:
        return self._service.save_route(self.session, title)


def _choose(selection: StudyPathSelection, overview, key: NodeKey | None, *, line_filter=None) -> set[NodeKey]:
    """Select ``key`` and return the expanded set that reveals it in ``overview``: its ancestors and itself."""
    expanded: set[NodeKey] = set()
    if not key:
        return expanded
    selection.select(key, line_filter=line_filter)
    # Reveal the selected branch while leaving unrelated groups compact.
    for stage in overview["stages"]:
        for unit in stage["units"]:
            for section in unit["sections"]:
                keys = (("stage", stage["id"]), ("unit", unit["id"]), ("section", section["id"]))
                if key in keys:
                    expanded.update(keys[:keys.index(key)])
    expanded.add(key)
    return expanded


def _route_switch(service, shown):
    """The route line of the page; None for the core route alone."""
    if not has_other_routes(service):
        return None
    current = route_key(shown) or CORE_ROUTE_ID
    others = [(rid, route_title(service, rid)) for rid in service.route_set().route_ids()
              if rid != current and service.route_state(rid)["enabled"]]
    return route_switch(route_title(service, current), others)

