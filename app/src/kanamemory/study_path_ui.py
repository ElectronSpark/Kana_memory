"""A quiet, resumable course route over the existing learning queues.

Sections select content. They do not own review schedules or duplicate cards.
"""
from __future__ import annotations

import sqlite3
from typing import Any, NamedTuple

from . import admission_runtime as _adm_rt
from . import study_path_view_runtime as _view_rt
from .admission import display as add_text
from .admission.ui.add_page import AddPage
from .navigation import page_view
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
    """Section-page lines for hard prerequisites outside this route (design 10 D2)."""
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


def focus_models(app, *scopes):
    """display.FocusButtonModel (or None) for each FocusScope a page shows, one settings read (design 12 UI6)."""
    from .study_path_runtime import StudyPathRuntimeMixin

    return StudyPathRuntimeMixin.study_arrangement(app).presenter.focus_buttons(scopes)


def focus_controls(app, model, redraw):
    """设为重点 / 取消重点 and 暂不复习 / 恢复复习 of a page's own object (design 12 UI6, H6, H9)."""
    from .arrangement.ui.focus_button import focus_button
    from .study_path_runtime import StudyPathRuntimeMixin

    def change(scope):
        StudyPathRuntimeMixin.study_arrangement(app).focus.with_scope(scope)
        redraw()

    def pause(scope):
        try:
            StudyPathRuntimeMixin.study_arrangement(app).review_filter.pause(scope)
        except ValueError as exc:
            app.alert(str(exc))
            return
        redraw()

    def restore(scope):
        StudyPathRuntimeMixin.study_arrangement(app).review_filter.restore(scope)
        redraw()

    return focus_button(model, on_set=change, on_cancel=lambda: change(None), on_pause=pause, on_restore=restore)


def node_focus_scope(route_id, node_id):
    """The focus scope of a stage, unit or section page (route_id None is the core route)."""
    from .arrangement.model import FocusScope

    return FocusScope.node(route_id or CORE_ROUTE_ID, node_id)


class StudyPathUIMixin:
    def _path_feedback(self, widget, kind, value):
        widget._feedback_fragment = _display.feedback_fragment(kind, value)
        return widget

    def _path_section_caption(self, section):
        return _display.section_caption(section)

    def _path_next_controls(self, overview, route_id=None, *, compact=False, others=()):
        """Next-step controls of one route's overview (default: the core route)."""
        route = route_kwargs(route_id)
        offered = getattr(self, "offered_section", lambda _rid, section: section)
        next_section = offered(route.get("route_id"), overview.get("next_section"))
        available = getattr(self, "study_path_can_continue", None)
        can_continue = callable(available) and available()
        offered_others = [row for row in others if offered(row["route_id"], row.get("next_section"))][:3]
        title = CORE_ROUTE_TITLE if not route else route_title(self.study_path_service(), route_id)
        model = _display.build_next_controls_model(
            overview,
            can_continue=can_continue,
            route_title_text=title,
            compact=compact,
            offered_next=next_section,
            offered_others=offered_others,
        )
        return _pages.build_next_controls(
            model,
            on_continue=self.continue_study_path,
            on_add_section=lambda identity: self._add_study_sections((identity,), **route),
            on_add_other_section=lambda sid, rid: self._add_study_sections((sid,), **route_kwargs(rid)),
            on_open_add=self.show_study_path_add if route_id is None else (lambda _w: self.show_study_path_add(route_id=route_id)),
        )

    def _path_route_list(self, service, shown):
        """Route list rows of the route page; [] for the core route alone (design 10 section 9)."""
        reader = getattr(service, "routes_overview", None)
        if not callable(reader):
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
            on_ask_delete=lambda rid, box: self._ask_delete_study_route(rid, box, shown),
        )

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
        """Enable/disable a non-core route (12 Q2: the core route stays enabled)."""
        try:
            self.study_path_service().set_route_enabled(route_id, enabled)
        except ValueError as exc:
            self.alert(str(exc))
        self.show_study_path(route_id=route_id if enabled else None)

    @page_view()
    def show_study_path(self, widget=None, *, route_id=None, **kwargs):
        """Route list (only with other routes) and one route's stage tree (default: the current route)."""
        from .arrangement.model import FocusScope

        service = self.study_path_service()
        shown = route_id or active_route(service)
        if route_key(shown) is not None and shown not in service.route_set():
            shown = active_route(service)  # an old link to a route that is gone
        route = route_kwargs(shown)
        overview = service.overview(**route)
        notice = _view_rt.take_notice(self)
        others = other_route_rows(service, shown) if not overview.get("next_section") else ()
        focus_widgets = focus_controls(
            self,
            focus_models(self, FocusScope("route", shown))[0],
            lambda: self.show_study_path(route_id=shown),
        )
        queue_widgets = self.study_queue_controls() if callable(getattr(self, "study_queue_controls", None)) else ()
        children = _pages.build_route_page(
            notice=notice,
            route_list_widgets=self._path_route_list(service, shown),
            next_widgets=self._path_next_controls(overview, route_id=shown, others=others),
            focus_widgets=focus_widgets,
            queue_widgets=queue_widgets,
            stage_rows=_display.build_stage_rows(overview.get("stages", [])),
            on_open_stage=lambda identity: self.show_study_stage(identity, **route),
            on_open_library=self.show_learning_library,
            on_open_notes=self.show_study_path_notes,
        )
        self.screen("study_path", "学习路线", *children)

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
            focus_widgets=focus_widgets,
            unit_rows=_display.build_unit_rows(stage.get("units", [])),
            on_open_unit=lambda uid: self.show_study_unit(uid, identity, **route),
        )
        self.screen("study_stage", stage["title"], *children)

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
            focus_widgets=focus_widgets,
            has_remaining=has_remaining,
            section_rows=_display.build_section_rows(sections),
            on_open_unit_add=lambda _w: self.show_study_path_add(
                selection_key=("unit", unit_id), route_id=route_id or CORE_ROUTE_ID
            ),
            on_open_section=lambda identity: self.show_study_section(identity, **route),
        )
        self.screen("study_unit", unit["title"], *children)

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
            on_open_section_add=lambda _w: self.show_study_path_add(
                selection_key=("section", identity), route_id=route_id or CORE_ROUTE_ID
            ),
            on_open_kana_detail=lambda content_id: self.show_kana_detail(content_id),
            on_mark_read=lambda _w: self.mark_study_reference_read(identity, **route),
        )
        self.screen("study_section", model.title, *children)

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
        self.screen("study_reference", "认识字形", *children)

    def finish_study_reference(self, entry_id, route_id=None):
        # A delayed or double-tapped old button cannot acknowledge the next item.
        if self.page != "study_reference" or _view_rt.current_reference_entry_id(self) != entry_id:
            return
        self.study_path_service().mark_reference_entry_read(entry_id, **route_kwargs(route_id))
        _view_rt.bind_reference(self, None)
        # Normal due work keeps its priority; never drain references recursively.
        self.continue_study_path()

    # ------------------------------------------------------------ 添加学习内容 (design 13 S2)

    def study_admission(self):
        """The add-content service and its caches for the current store, built on first use (design 13 S2)."""
        return _adm_rt.get_admission(self)

    @page_view()
    def show_study_path_add(self, widget=None, *, selection_key=None, route_id=None, **kwargs):
        """Selection tree of one route (default: the current route)."""
        from .admission.service import AddOperations

        service = self.study_admission().service
        session, model = service.open(route_id=route_id, selection_key=selection_key)
        operations = AddOperations(service, session)
        page = AddPage(
            model,
            operations,
            live=lambda: self.page == "study_path_add" and _adm_rt.peek_showing(self).page is page,
            on_submit=self._submit_study_selection,
            on_save_route=self._save_study_route,
            on_detail=self._show_study_selection_entry,
            on_switch_route=lambda rid: self.show_study_path_add(route_id=rid),
            alert=lambda message: self.alert(message),
        )
        showing = _adm_rt.set_showing(self, AddShowing(operations, page))
        self.screen("study_path_add", add_text.PAGE_TITLE, *page.widgets())
        self._read_add_readiness(showing)

    def _rebase_study_selection(self):
        """Back (app.go_back), and a failed continue after 加入并继续: the page re-reads and redraws."""
        showing = _adm_rt.peek_showing(self)
        showing.page.rebase()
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
            if self.page == "study_path_add" and _adm_rt.peek_showing(self) is showing:
                showing.page.rebase()

        create_task_awake(self.loop, read())

    def _submit_study_selection(self, shown):
        """加入并继续 (``shown``: the page's display state); shared adding guard prevents re-entry."""
        if _view_rt.is_adding(self):
            return
        from .admission.service import ENROLL_ERRORS, enrollment_failure

        _view_rt.set_adding(self, True)
        try:
            showing = _adm_rt.peek_showing(self)
            result = showing.operations.submit(**shown)
            if result.message:
                self.alert(result.message)
            showing.page.redraw(result.model)
            if result.ok:
                try:
                    self.continue_study_path()
                except ENROLL_ERRORS as exc:
                    self.alert(enrollment_failure(exc).message)
                    self._rebase_study_selection()
        finally:
            _view_rt.set_adding(self, False)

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

    def _add_study_sections(self, identities, route_id=None):
        """Enroll whole sections of one route (default: the core route), then continue."""
        if _view_rt.is_adding(self):
            return
        _view_rt.set_adding(self, True)
        try:
            from .continue_runtime import continue_state

            continue_state(self).notice = None
            if identities:
                result = self.study_path_service().add_sections(
                    list(identities), start_learning=True, **route_kwargs(route_id)
                )
                _view_rt.service(self).restart_main_round()
                from .study_path_runtime import enrollment_notice

                continue_state(self).notice = enrollment_notice(result, identities)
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
        self.screen("study_path_notes", "课程说明", *children)
