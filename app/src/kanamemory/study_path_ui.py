"""A quiet, resumable course route over the existing learning queues.

Sections select content. They do not own review schedules or duplicate cards.
"""
from __future__ import annotations

from collections.abc import Mapping
import sqlite3
from typing import Any, NamedTuple

from .native_widget_controls import form_args as native_form_args
from . import admission_runtime as _adm_rt
from . import learning_runtime as _learning_rt
from . import study_path_view_runtime as _view_rt
from .admission import display as add_text
from .admission.ui.add_page import AddPage
from .navigation import page_view
from .study_lines import line_progress_lines
from .study_path_display import (  # noqa: F401
    SECTION_STATES,
    active_route,
    closure_text,
    has_other_routes,
    other_route_rows,
    path_display_snapshot,
    route_key,
    route_kwargs,
    route_title,
)
from .study_path_views import display as _display
from .study_path_views.display import (  # noqa: F401
    ROUTE_CREATED_NOTICE,
    ROUTE_DELETED_NOTICE,
    ROUTE_DELETE_HINT,
    ROUTE_REFUSED_TEXT,
    ROUTE_STATUS,
    progress_text,
)
from .study_path_views.ui import pages as _pages
from .study_routes import CORE_ROUTE_ID, CORE_ROUTE_TITLE


def route_overview(service, route_id):
    return service.overview(**route_kwargs(route_id))


def external_prerequisite_lines(service, section, route_id):
    """Section-page lines for hard prerequisites outside this route."""
    external = list(section.get("external_prerequisites") or ())
    if route_key(route_id) is None or not external:
        return []
    owners, missing = {}, 0
    current = route_key(route_id)
    for identity in external:
        found = [rid for rid in service.entry_owners(identity) if rid != current]
        for rid in found:
            owners[rid] = owners.get(rid, 0) + 1
        if not found:
            missing += 1
    lines = []
    if owners:
        lines.append(
            "前置在：" + "、".join(f"{route_title(service, rid)}（{count} 项）" for rid, count in owners.items())
        )
    if missing:
        lines.append(f"前置不在任何路线（添加时自动加入）：{missing} 项")
    return lines


class AddShowing(NamedTuple):
    """One showing of 添加学习内容, kept on the app as _study_add (Back restores it with the page's widgets)."""

    operations: Any   # admission.service.AddOperations: the service bound to this showing's session
    page: AddPage


def focus_models(app, *scopes, known_resolves=None, include_pause=True):
    """display.FocusButtonModel (or None) for each FocusScope a page shows, one settings read."""
    from .study_path_runtime import StudyPathRuntimeMixin

    return StudyPathRuntimeMixin.study_arrangement(app).presenter.focus_buttons(
        scopes, known_resolves=known_resolves, include_pause=include_pause
    )


def apply_review_change(app, change, redraw):
    """Keep the current controls on failed writes. Redraw a committed change even if restart failed."""
    from .study_path_runtime import StudyPathRuntimeMixin

    try:
        service = StudyPathRuntimeMixin.study_arrangement(app).review_filter
        before = service.setting()
    except Exception:
        app.alert(add_text.REVIEW_SAVE_FAILED)
        return
    refresh_failed = False
    try:
        change(service)
    except Exception:
        # Restart runs after the transaction. Never invert or repeat a saved edit.
        try:
            saved = service.setting() != before
        except Exception:
            app.alert("无法确认复习设置是否已保存，请重新打开学习页查看。")
            return
        if not saved:
            app.alert(add_text.REVIEW_SAVE_FAILED)
            return
        refresh_failed = True
    try:
        redraw()
    except Exception:
        refresh_failed = True
    if refresh_failed:
        app.alert(add_text.REVIEW_REFRESH_FAILED)


def focus_controls(app, model, redraw):
    """设为重点 / 取消重点 and 暂不复习 / 恢复复习 of a page's own object."""
    from .arrangement.ui.focus_button import focus_button
    from .study_path_runtime import StudyPathRuntimeMixin

    def change(scope):
        try:
            service = StudyPathRuntimeMixin.study_arrangement(app).focus
        except Exception:
            app.alert("无法读取学习重点，请重新打开学习页。")
            return

        # with_scope commits before restarting the round. A failed restart
        # must not cause a second write or leave the opposite action visible.
        restart_failed = False
        try:
            service.with_scope(scope)
        except Exception:
            try:
                stored = service.focus().scope
            except Exception:
                app.alert("无法确认学习重点是否已保存，请重新打开学习页查看。")
                return
            if stored != scope:
                app.alert("未能保存学习重点，请重试。")
                return
            restart_failed = True

        try:
            redraw()
        except Exception:
            app.alert("学习重点已保存。页面未能刷新，请重新打开学习页。")
            return
        if restart_failed:
            app.alert("学习重点已保存。练习安排未能刷新，请重新打开学习页。")

    def update_review(scope, *, paused):
        def change_review(service):
            (service.pause if paused else service.restore)(scope)

        apply_review_change(app, change_review, redraw)

    return focus_button(model, on_set=change, on_cancel=lambda: change(None),
                        on_pause=lambda scope: update_review(scope, paused=True),
                        on_restore=lambda scope: update_review(scope, paused=False))


def node_focus_scope(route_id, node_id):
    """The focus scope of a stage, unit or section page (route_id None is the core route)."""
    from .arrangement.model import FocusScope

    return FocusScope.node(route_id or CORE_ROUTE_ID, node_id)


def _route_learning_item_ids(overview: Mapping[str, Any] | None) -> tuple[str, ...]:
    if not isinstance(overview, Mapping):
        return ()
    ordered: list[str] = []
    seen: set[str] = set()
    for stage in overview.get("stages", ()):
        for unit in stage.get("units", ()):
            for section in unit.get("sections", ()):
                for entry in section.get("entries", ()):
                    if entry.get("kind") in {"kana", "reference"}:
                        continue
                    cid = entry.get("content_id")
                    if isinstance(cid, str) and cid and cid not in seen:
                        seen.add(cid)
                        ordered.append(cid)
    return tuple(ordered)


class StudyPathUIMixin:
    def _path_feedback(self, widget, kind, value):
        widget._feedback_fragment = _display.feedback_fragment(kind, value)
        return widget

    def _path_section_caption(self, section):
        return _display.section_caption(section)

    def _path_next_controls(
        self,
        overview,
        route_id=None,
        *,
        compact=False,
        others=(),
        include_open_route=True,
        can_continue=None,
        service=None,
        recommendation=None,
    ):
        """Next-step controls of one route's overview (default: the core route)."""
        route = route_kwargs(route_id)
        offered = getattr(self, "offered_section", lambda _rid, section: section)
        next_section = offered(route.get("route_id"), overview.get("next_section"))
        if can_continue is None:
            available = getattr(self, "study_path_can_continue", None)
            can_continue = callable(available) and available()
        offered_others = [row for row in others if offered(row["route_id"], row.get("next_section"))]
        path_service = service if service is not None else (self.study_path_service() if route else None)
        title = CORE_ROUTE_TITLE if not route else route_title(path_service, route_id)
        model = _display.build_next_controls_model(
            overview,
            can_continue=can_continue,
            route_title_text=title,
            compact=compact,
            offered_next=next_section,
            offered_others=offered_others,
        )
        on_open_route = None
        if include_open_route:
            on_open_route = (
                self.show_study_path
                if route_id is None
                else (lambda _w: self.show_study_path(route_id=route_id))
            )
        rows = _pages.build_next_controls(
            model,
            on_continue=self.continue_study_path,
            on_add_section=lambda identity: self._add_study_sections((identity,), **route),
            on_add_other_section=lambda sid, rid: self._add_study_sections((sid,), **route_kwargs(rid)),
            on_open_add=on_open_route,
        )
        if recommendation is not None:
            rows.insert(0, _pages.recommendation_button(recommendation, lambda widget: self.show_study_path_add(
                widget, recommendation_id=recommendation.entry_id, expected_recommendation=recommendation, **route)))
        return rows

    def _path_route_list(self, service, shown):
        """Route list rows of the route page; [] for the core route alone."""
        reader = getattr(service, "routes_overview", None)
        if not callable(reader):
            return []
        has_list = getattr(service, "has_route_list", None)
        if callable(has_list) and not has_list():
            return []
        rows = reader()["routes"]
        if len(rows) < 2:
            return []
        libraries = _view_rt.service(self).library_titles()
        model = _display.build_route_list_model(rows, shown, libraries)
        return _pages.build_route_list(
            model,
            on_view=lambda rid: self.show_study_path(route_id=rid),
            on_activate=self.set_study_route_active,
            on_toggle_enabled=self.set_study_route_enabled,
            titles={row["route_id"]: row["title"] for row in rows},
            on_rename=lambda rid, name: self.rename_study_route(rid, name, shown),
            on_ask_delete=lambda rid, box: self._ask_delete_study_route(rid, box, shown),
        )

    def rename_study_route(self, route_id, title, shown):
        try:
            self.study_path_service().rename_personal_route(route_id, title)
        except ValueError as exc:
            self.alert(str(exc))
            return False
        except (sqlite3.Error, OSError):
            self.alert("未能修改路线名称，请重试。")
            return False
        self._refresh_study_path_header(shown)
        return True

    def _ask_delete_study_route(self, route_id, box, shown):
        """Second confirmation of "删除路线", inline under that route's row."""
        _pages.populate_delete_route_confirm(
            box,
            on_confirm=lambda _w: self.delete_study_route(route_id, shown=shown),
        )

    def delete_study_route(self, route_id, *, shown=None):
        """Delete a personal route (spec and route state only; progress stays)."""
        try:
            self.study_path_service().delete_personal_route(route_id)
        except ValueError as exc:
            self.alert(str(exc))
            return
        except (sqlite3.Error, OSError):
            self.alert("未能删除路线，请重试。")
            return
        _view_rt.set_notice(self, ROUTE_DELETED_NOTICE)
        self.show_study_path(route_id=None if shown in {None, route_id} else shown)

    def set_study_route_active(self, route_id):
        """"设为当前": writes study_routes_v1.active_route only; queues are untouched."""
        try:
            self.study_path_service().set_active_route(route_id)
        except ValueError as exc:
            self.alert(str(exc))
        self.show_study_path(route_id=route_id)

    def set_study_route_enabled(self, route_id, enabled):
        """Enable/disable a non-core route (the core route stays enabled)."""
        try:
            self.study_path_service().set_route_enabled(route_id, enabled)
        except ValueError as exc:
            self.alert(str(exc))
        self.show_study_path(route_id=route_id if enabled else None)

    def _unified_can_continue(self, overview, plan):
        """Whether 继续已加入的学习 can reach work now without repeating open()'s database reads."""
        from .study_path_runtime import StudyPathRuntimeMixin

        available = getattr(self, "study_path_can_continue", None)
        if callable(available) and getattr(available, "__func__", None) is not StudyPathRuntimeMixin.study_path_can_continue:
            return bool(available())
        workload = plan.workload if plan is not None else None
        if workload is not None:
            if workload.get("ready_unit_count", 0) or workload.get("pending_intro_count", 0):
                return True
            for stage in overview.get("stages", ()):
                for unit in stage.get("units", ()):
                    for section in unit.get("sections", ()):
                        for entry in section.get("entries", ()):
                            if entry.get("kind") == "reference" and entry.get("state") == "added":
                                return True
            return False
        return callable(available) and bool(available())

    def _study_path_header_widgets(self, service, shown, overview, plan, *, notice=None):
        from .arrangement.model import FocusScope

        route_list_widgets = self._path_route_list(service, shown)
        can_continue = self._unified_can_continue(overview, plan) or not overview.get("next_section")
        scope = FocusScope("route", shown)
        route_resolves = (
            callable(getattr(service, "route_set", None))
            and shown in service.route_set()
            and bool(service.route_state(shown)["enabled"])
        )
        # Top of the unified 学习路线 page keeps only 设为重点 / 取消重点; review pausing lives in the tree checkboxes.
        focus_widgets = focus_controls(
            self,
            focus_models(self, scope, known_resolves={scope: route_resolves}, include_pause=False)[0],
            lambda: self._refresh_study_path_header(shown),
        )
        queue_widgets = self.study_queue_controls() if callable(getattr(self, "study_queue_controls", None)) else ()
        return route_list_widgets, _pages.build_route_header(
            notice=notice,
            route_list_widgets=route_list_widgets,
            focus_widgets=focus_widgets,
            queue_widgets=queue_widgets,
            can_continue=can_continue,
            on_continue=self.continue_study_path,
        )

    def _refresh_study_path_header(self, shown, *, plan=None):
        showing = _adm_rt.peek_showing(self)
        if self.page != "study_path" or showing is None:
            self.show_study_path(route_id=shown)
            return
        service = self.study_path_service()
        session = showing.operations.session
        resolved_plan = plan if plan is not None else getattr(showing.page, "last_plan", None)
        _, header_widgets = self._study_path_header_widgets(
            service, shown, session.selection.overview, resolved_plan
        )
        showing.page.set_header(header_widgets)
        from .native_ui import request_refresh
        request_refresh(self)

    def _open_study_node_detail(self, key, route_id):
        kind, node_id = key
        route = route_kwargs(route_id)
        if kind == "stage":
            self.show_study_stage(node_id, **route)
            return
        if kind == "section":
            self.show_study_section(node_id, **route)
            return
        if kind == "unit":
            showing = _adm_rt.peek_showing(self)
            overview = (
                showing.operations.session.selection.overview
                if showing is not None
                else self.study_path_service().overview(**route)
            )
            stage_id = next(
                (
                    stage["id"]
                    for stage in overview.get("stages", ())
                    for unit in stage.get("units", ())
                    if unit["id"] == node_id
                ),
                None,
            )
            if stage_id is not None:
                self.show_study_unit(node_id, stage_id, **route)

    def _show_study_path_page(self, *, route_id=None, selection_key=None, recommendation_id=None,
                              expected_recommendation=None, additional_sections=(), select=False,
                              start_after_submit=True):
        """Unified 学习路线 page: route management, next-step shortcuts, focus/pause, selection tree, and notes."""
        from .admission.service import AddOperations
        from .native_route_pages import RouteDetail, RoutePage
        from .native_study_pages import native_args

        service = self.study_path_service()
        admission = self.study_admission().service
        options = {"recommendation_id": recommendation_id} if recommendation_id is not None else {}
        if expected_recommendation is not None:
            options["expected_recommendation"] = expected_recommendation
        if additional_sections:
            options["additional_sections"] = additional_sections
        detail = RouteDetail.current(self, route_id) if (select or selection_key) and not options else None
        if detail is not None and detail.session is not None:
            session = detail.session
            model = detail.preview(admission, selection_key)
            start_after_submit = detail.start_after_submit
        else:
            session, model = admission.open(route_id=route_id, selection_key=selection_key, path_service=service, **options)
        shown = session.route_id or CORE_ROUTE_ID
        notice = _view_rt.take_notice(self)
        route_list_widgets, header_widgets = self._study_path_header_widgets(
            service, shown, session.selection.overview, model.plan, notice=notice
        )
        footer_widgets = _pages.build_route_footer(
            on_open_library=self.show_learning_library,
            on_open_notes=self.show_study_path_notes,
        )
        operations = AddOperations(admission, session)
        page = AddPage(
            model,
            operations,
            live=lambda: (
                self.page == "study_path"
                and _adm_rt.peek_showing(self) is not None
                and _adm_rt.peek_showing(self).page is page
            ),
            on_submit=(self._submit_study_selection if start_after_submit else
                       lambda shown: self._submit_study_selection(shown, start=False)),
            on_save_route=self._save_study_route,
            on_detail=self._show_study_selection_entry,
            on_switch_route=lambda rid: self.show_study_path(route_id=rid),
            alert=lambda message: self.alert(message),
            header_widgets=header_widgets,
            footer_widgets=footer_widgets,
            show_route_switch=not route_list_widgets,
            on_node_detail=lambda key: self._open_study_node_detail(key, shown),
        )
        showing = _adm_rt.set_showing(self, AddShowing(operations, page))
        native = RoutePage(self, page, session, shown=shown,
                           select=select or selection_key is not None or recommendation_id is not None,
                           start_after_submit=start_after_submit)
        self.screen("study_path", add_text.PAGE_TITLE, *page.widgets(), **native_args(native))
        self._read_add_readiness(showing)

    @page_view()
    def show_study_path(self, widget=None, *, route_id=None, selection_key=None, **kwargs):
        """Unified 学习路线 page combining route controls and content selection (default: the current route)."""
        self._show_study_path_page(route_id=route_id, selection_key=selection_key)

    def _path_stage(self, identity, route_id=None):
        overview = self.study_path_service().overview(**route_kwargs(route_id))
        return next((stage for stage in overview.get("stages", []) if stage["id"] == identity), None)

    @page_view(detail=True)
    def show_study_stage(self, identity, route_id=None):
        route = route_kwargs(route_id)
        stage = self._path_stage(identity, **route)
        if stage is None:
            self.show_study_path(**route)
            return
        focus_widgets = focus_controls(
            self,
            focus_models(self, node_focus_scope(route_id, identity))[0],
            lambda: StudyPathUIMixin.show_study_stage.__wrapped__(self, identity, route_id),
        )
        children = _pages.build_stage_page(
            progress_text(stage.get("progress", {})),
            line_progress_lines=line_progress_lines(stage),
            focus_widgets=focus_widgets,
            unit_rows=_display.build_unit_rows(stage.get("units", [])),
            on_open_unit=lambda uid: self.show_study_unit(uid, identity, **route),
        )
        from .native_route_pages import RouteDetail
        from .native_study_pages import native_args
        self.screen("study_stage", stage["title"], *children,
                    **native_args(RouteDetail(self, children, f"stage:{identity}", "单元", route_id)))

    @page_view(detail=True)
    def show_study_unit(self, unit_id, stage_id, route_id=None):
        route = route_kwargs(route_id)
        stage = self._path_stage(stage_id, **route)
        unit = next((row for row in (stage or {}).get("units", []) if row["id"] == unit_id), None)
        if unit is None:
            self.show_study_path(**route)
            return
        _view_rt.bind_unit(self, stage_id, unit_id)
        focus_widgets = focus_controls(
            self,
            focus_models(self, node_focus_scope(route_id, unit_id))[0],
            lambda: StudyPathUIMixin.show_study_unit.__wrapped__(self, unit_id, stage_id, route_id),
        )
        sections = unit.get("sections", [])
        has_remaining = any(section.get("new_count", 0) > 0 for section in sections)
        children = _pages.build_unit_page(
            progress_text(unit.get("progress", {})),
            line_progress_lines=line_progress_lines(unit),
            focus_widgets=focus_widgets,
            has_remaining=has_remaining,
            section_rows=_display.build_section_rows(sections),
            on_open_unit_add=lambda _w: self.show_study_path(
                selection_key=("unit", unit_id), route_id=route_id or CORE_ROUTE_ID
            ),
            on_open_section=lambda identity: self.show_study_section(identity, **route),
        )
        from .native_route_pages import RouteDetail
        from .native_study_pages import native_args
        self.screen("study_unit", unit["title"], *children,
                    **native_args(RouteDetail(self, children, f"unit:{unit_id}", "小节", route_id)))

    @page_view(detail=True)
    def show_study_section(self, identity, route_id=None):
        route = route_kwargs(route_id)
        service = self.study_path_service()
        section = service.section(identity, **route)
        _view_rt.bind_section(self, identity)
        references = [entry for entry in section.get("entries", []) if entry.get("kind") == "reference"]
        reference_only = bool(references) and len(references) == len(section.get("entries", []))
        following = service.overview(**route).get("next_section") if reference_only and section.get("state") == "completed" else None
        model = _display.build_section_page_model(
            identity,
            section,
            external_lines=external_prerequisite_lines(service, section, route_id),
            following_section_id=following["id"] if following else None,
        )
        focus_widgets = focus_controls(
            self,
            focus_models(self, node_focus_scope(route_id, identity))[0],
            lambda: StudyPathUIMixin.show_study_section.__wrapped__(self, identity, route_id),
        )
        children = _pages.build_section_page(
            model,
            focus_widgets=focus_widgets,
            on_continue=self.continue_study_path,
            on_add_following=lambda sid: self._add_study_sections((sid,), **route),
            on_open_section_add=lambda _w: self.show_study_path(
                selection_key=("section", identity), route_id=route_id or CORE_ROUTE_ID
            ),
            on_open_kana_detail=lambda content_id: self.show_kana_detail(content_id),
            on_mark_read=lambda _w: self.mark_study_reference_read(identity, **route),
        )
        from .native_route_pages import RouteDetail
        from .native_study_pages import native_args
        self.screen("study_section", model.title, *children,
                    **native_args(RouteDetail(self, children, f"section:{identity}", "本节内容", route_id)))

    def mark_study_reference_read(self, identity, route_id=None):
        route = route_kwargs(route_id)
        self.study_path_service().mark_reference_read(identity, **route)
        StudyPathUIMixin.show_study_section.__wrapped__(self, identity, **route)

    @page_view(replace=True)
    def show_study_reference(self, entry_id, route_id=None):
        """Present the actual reference inline, then return to the dispatcher."""
        route = route_kwargs(route_id)
        entry = self.study_path_service().reference_entry(entry_id, **route)
        if entry["state"] != "added":
            self.continue_study_path()
            return
        _view_rt.bind_reference(self, entry_id)
        model = _view_rt.service(self).build_reference_model(entry_id, entry)
        children = _pages.build_reference_page(
            model,
            on_play_audio=self.speak_text,
            on_finish=lambda _w: self.finish_study_reference(entry_id, **route),
        )
        self.screen("study_reference", "认识字形", *children,
                    **native_form_args("study_reference", children))

    def finish_study_reference(self, entry_id, route_id=None):
        # A delayed or double-tapped old button cannot acknowledge the next item.
        if self.page != "study_reference" or _view_rt.current_reference_entry_id(self) != entry_id:
            return
        self.study_path_service().mark_reference_entry_read(entry_id, **route_kwargs(route_id))
        _view_rt.bind_reference(self, None)
        # Normal due work keeps its priority; never drain references recursively.
        self.continue_study_path()

    # ------------------------------------------------------------ 添加学习内容

    def study_admission(self):
        """The add-content service and its caches for the current store, built on first use."""
        return _adm_rt.get_admission(self)

    @page_view()
    def show_study_path_add(self, widget=None, *, selection_key=None, route_id=None, recommendation_id=None,
                            expected_recommendation=None, additional_sections=(), start_after_submit=True, **kwargs):
        """Compatibility entry point opening the unified 学习路线 page with optional preselection."""
        options = {"recommendation_id": recommendation_id} if recommendation_id is not None else {}
        if expected_recommendation is not None:
            options["expected_recommendation"] = expected_recommendation
        if additional_sections:
            options["additional_sections"] = additional_sections
        self._show_study_path_page(route_id=route_id, selection_key=selection_key, select=True,
                                   start_after_submit=start_after_submit, **options)

    def _rebase_study_selection(self):
        """Back (app.go_back), and a failed continue after 加入并继续: the page re-reads and redraws."""
        showing = _adm_rt.peek_showing(self)
        if showing is None:
            return
        model = showing.page.rebase()
        if model is not None:
            shown = showing.operations.session.route_id or CORE_ROUTE_ID
            self._refresh_study_path_header(shown, plan=model.plan)
        self._read_add_readiness(showing)

    def _read_add_readiness(self, showing):
        """Read two-line readiness hint on a worker thread for started apps."""
        from . import backup_runtime as _backup_rt

        if not getattr(self, "_background_assembly", False) or _backup_rt.is_closing(self):
            return
        job = showing.operations.readiness_job()
        if job is None:
            return
        import asyncio
        from .draft_debounce import create_task_awake

        async def read():
            try:
                if not await asyncio.to_thread(job):
                    return
            except Exception:  # noqa: BLE001 - an optional hint: the page stays as drawn
                return
            if self.page == "study_path" and _adm_rt.peek_showing(self) is showing:
                plan = showing.page.refresh_plan()
                if plan is not None:
                    shown = showing.operations.session.route_id or CORE_ROUTE_ID
                    self._refresh_study_path_header(shown, plan=plan)

        create_task_awake(self.loop, read())

    def _has_pending_study_removals(self) -> bool:
        """Whether the active study_path showing has enrolled entries unchecked for removal."""
        if getattr(self, "page", None) != "study_path":
            return False
        showing = _adm_rt.peek_showing(self)
        if showing is None:
            return False
        checker = getattr(showing.operations, "has_pending_removals", None)
        return bool(callable(checker) and checker())

    def _confirm_study_path_removals(self, *, destination: str, on_confirmed) -> None:
        """Ask the learner to confirm clearing records for unchecked enrolled items."""
        showing = _adm_rt.peek_showing(self)
        if showing is None:
            on_confirmed(None)
            return
        confirmation = showing.operations.removal_confirmation(destination=destination)
        if confirmation is None:
            if showing.operations.has_pending_removals():
                showing.page.rebase()
            else:
                on_confirmed(None)
            return
        from . import ui_components as _u

        _view_rt.request_removal_confirm(
            self,
            dialog_builder=lambda: _u.toga.ConfirmDialog(confirmation.action_label + "？", confirmation.message),
            on_confirmed=lambda: on_confirmed(confirmation),
        )

    def _apply_study_path_removals_and_leave(self, *, destination: str, proceed) -> bool:
        """Intercept leaving study_path when enrolled items are unchecked; confirm, purge, then leave."""
        if not StudyPathUIMixin._has_pending_study_removals(self):
            return False
        if _view_rt.is_confirming_leave(self):
            return True
        showing = _adm_rt.peek_showing(self)

        def on_confirmed(confirmation):
            if _view_rt.is_adding(self):
                return
            if self.page != "study_path" or _adm_rt.peek_showing(self) is not showing:
                return
            _view_rt.set_adding(self, True)
            try:
                result = showing.operations.apply_removals(confirmation=confirmation, **showing.page.shown())
                if result.message:
                    self.alert(result.message)
                if result.model is not None:
                    showing.page.redraw(result.model)
                    shown = showing.operations.session.route_id or CORE_ROUTE_ID
                    self._refresh_study_path_header(shown, plan=result.model.plan)
                if not result.ok and result.outcome != "ignored":
                    return
                if getattr(self, "_guide_skipped_ids", None):
                    self._guide_skipped_ids.clear()
            finally:
                _view_rt.set_adding(self, False)
            proceed()

        StudyPathUIMixin._confirm_study_path_removals(self, destination=destination, on_confirmed=on_confirmed)
        return True

    def _execute_study_selection_submit(self, showing, shown, *, confirmation=None, start=True):
        """Commit staged removals and/or additions for the active study_path showing."""
        if _view_rt.is_adding(self):
            return
        if self.page != "study_path" or _adm_rt.peek_showing(self) is not showing:
            return
        from .admission.service import ENROLL_ERRORS

        _view_rt.set_adding(self, True)
        try:
            confirmation_args = {"confirmation": confirmation} if confirmation is not None else {}
            result = showing.operations.submit(**shown, **confirmation_args)
            if result.message:
                self.alert(result.message)
            if result.model is not None:
                showing.page.redraw(result.model)
            if result.ok:
                if result.removed and getattr(self, "_guide_skipped_ids", None):
                    self._guide_skipped_ids.clear()
                if result.message:
                    return
                if not start:
                    self.go_back()
                    return
                if result.removed and not result.added:
                    route_id = showing.operations.session.route_id or CORE_ROUTE_ID
                    self._refresh_study_path_header(route_id, plan=result.model.plan if result.model else None)
                    return
                try:
                    self.continue_study_path()
                except ENROLL_ERRORS:
                    self.alert(add_text.SELECTION_REFRESH_FAILED)
                    self._rebase_study_selection()
        finally:
            _view_rt.set_adding(self, False)

    def _submit_study_selection(self, shown, *, start=True):
        """加入并继续 / 确认移出 / 保存变更并继续 (``shown``: the page's display state)."""
        if _view_rt.is_adding(self):
            return
        showing = _adm_rt.peek_showing(self)
        if showing is None:
            return
        checker = getattr(showing.operations, "has_pending_removals", None)
        if callable(checker) and checker():
            StudyPathUIMixin._confirm_study_path_removals(
                self,
                destination="apply",
                on_confirmed=lambda confirmation: StudyPathUIMixin._execute_study_selection_submit(
                    self, showing, shown, confirmation=confirmation, start=start,
                ),
            )
            return
        StudyPathUIMixin._execute_study_selection_submit(self, showing, shown, start=start)

    def _save_study_route(self, title):
        """创建路线: the personal route from the selection, then its route page."""
        result = _adm_rt.peek_showing(self).operations.save_route(title)
        if result.message:
            self.alert(result.message)
        if not result.ok:
            return
        _view_rt.set_notice(self, ROUTE_CREATED_NOTICE)
        self.show_study_path(route_id=result.route_id)

    def _show_study_selection_entry(self, detail):
        kind, content_id = detail
        if kind == "kana":
            self.show_kana_detail(content_id)
        else:
            showing = _adm_rt.peek_showing(self)
            overview = showing.operations.session.selection.overview if showing is not None else None
            _learning_rt.set_detail_browse_ids(self, _route_learning_item_ids(overview))
            self.show_learning_detail(content_id)

    def advance_study_path(self, widget=None, **kwargs):
        self.add_next_study_sections(count=1)

    def add_next_study_sections(self, widget=None, *, count=1, route_id=None, **kwargs):
        if type(count) is not int or count < 1:
            self.alert("请输入大于 0 的小节数量。")
            return
        route = route_kwargs(route_id)
        sections = self.study_path_service().plan_next(count, **route)
        identities = [section if isinstance(section, str) else section["id"] for section in sections]
        self._add_study_sections(identities, **route)

    def _add_study_sections(self, identities, route_id=None, *, start_learning=True):
        """Enroll whole sections of one route (default: the core route), then continue."""
        if _view_rt.is_adding(self):
            return
        _view_rt.set_adding(self, True)
        try:
            from .continue_runtime import continue_state

            identities = tuple(identities)
            if identities:
                result = self.study_path_service().add_sections(
                    list(identities), start_learning=start_learning, preview_if_expanded=True, **route_kwargs(route_id)
                )
                if result is None:
                    options = {} if start_learning else {"start_after_submit": False}
                    self.show_study_path_add(selection_key=("section", identities[0]),
                                             additional_sections=identities[1:], route_id=route_id or CORE_ROUTE_ID,
                                             **options)
                    return
                _view_rt.service(self).restart_main_round()
                from .study_path_runtime import enrollment_notice

                if start_learning:
                    continue_state(self).notice = enrollment_notice(result, identities)
                else:
                    self.refresh_home_actions()
            else:
                continue_state(self).notice = None
            if start_learning:
                self.continue_study_path()
        except (ValueError, KeyError) as exc:
            self.alert(str(exc))
        except (sqlite3.Error, OSError):
            self.alert("未能保存本次选择，请重试。")
        finally:
            _view_rt.set_adding(self, False)

    @page_view()
    def show_study_path_notes(self, widget=None, **kwargs):
        children = _pages.build_notes_page(
            on_open_url=lambda url, title, summary: self.open_url(url, title=title, summary=summary)
        )
        self.screen("study_path_notes", "课程说明", *children,
                    **native_form_args("study_path_notes", children))
