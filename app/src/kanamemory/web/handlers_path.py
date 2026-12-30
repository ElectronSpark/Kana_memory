"""Web handlers for 学习路线与添加内容 (study_path) and stage/unit/section/reference detail views.

Directly reuses StoreAdmission (AddContentService + AddSession with dual 加入｜复习
checkboxes), StudyPathService, and StudyPathViewService.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..admission.display import REMOVAL_CONFIRM_TITLE, REMOVAL_UNDO, REVIEW_COLUMN_HINT, AddPageModel, NodeModel
from ..admission.service import AddSession
from ..study_path_display import active_route, route_kwargs, route_title
from ..study_path_selection import NodeKey
from ..study_path_views.service import StudyPathViewService
from ..study_routes import CORE_ROUTE_ID
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


@dataclass
class _PathUIState:
    session: AddSession | None = None
    expanded: set[NodeKey] = field(default_factory=set)
    preview_text: str | None = None
    prerequisites_open: bool = False
    removal_open: bool = False
    last_plan: Any = None
    route_switch: Any = None
    has_review: bool = True
    is_non_core: bool = False


def _node_key_from_param(raw: Any) -> NodeKey:
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (str(raw[0]), str(raw[1]))
    raise ValueError("无效的节点标识。")


def _serialize_node(row: NodeModel, expanded: set[NodeKey], *, stage_labels: dict[str, str]) -> dict[str, Any]:
    st = row.status
    st_state = getattr(st, "state", str(st))
    selectable = bool(getattr(row, "enabled", getattr(st, "enabled", True)))
    removed_count = int(getattr(st, "removed_count", 0))
    rst = row.review_status
    rst_state = getattr(rst, "state", None) if rst is not None else None
    reviewable = bool(getattr(rst, "enabled", rst is not None and rst_state not in {None, "none", "disabled"}))
    return {
        "key": [row.key[0], row.key[1]],
        "kind": row.key[0],
        "id": row.key[1],
        "level": int(row.depth),
        "title": stage_labels.get(row.key[1], row.title) if row.key[0] == "stage" else row.title,
        "detail": row.description,
        "status": str(st_state),
        "removed_count": removed_count,
        "review_status": str(rst_state) if rst_state is not None else None,
        "expandable": row.key[0] in {"stage", "unit", "section", "grammar_category", "grammar_section"},
        "expanded": row.key in expanded,
        "selectable": selectable,
        "reviewable": reviewable,
    }


def _build_path_payload(
    runtime: WebRuntime,
    state: _PathUIState,
    model: AddPageModel | None = None,
    *,
    rejection: str | None = None,
) -> dict[str, Any]:
    assert state.session is not None
    if model is not None:
        state.expanded = set(model.expanded)
        state.last_plan = model.plan
        if model.route_switch is not None:
            state.route_switch = model.route_switch
        state.has_review = model.has_review
        state.is_non_core = bool(getattr(model, "keyed", getattr(model, "route", False)))
        nodes = model.nodes
        prereqs = model.prerequisites
        preview = model.preview
    else:
        nodes = state.session.shown_rows(state.expanded)
        prereqs = runtime.study_admission().service.prerequisites(state.session, open=state.prerequisites_open)
        preview = (
            runtime.study_admission().service.preview_sections(state.session, state.preview_text)
            if state.preview_text is not None
            else None
        )
    view_svc = StudyPathViewService(runtime.store, runtime.repo)
    svc = runtime.study_path_service()
    shown_route = state.session.route_id or CORE_ROUTE_ID
    # Only decorate the displayed text. Keep selection keys, draft and review state intact.
    stage_labels = {}
    arrangement = getattr(runtime, "study_arrangement", None)
    if callable(arrangement) and any(row.key[0] == "stage" for row in nodes):
        stage_labels = arrangement().presenter.stage_row_labels(shown_route)
    current_route = active_route(svc)
    routes = []
    for rid in svc.route_set().route_ids():
        st = svc.route_state(rid)
        routes.append({
            "id": rid,
            "title": route_title(svc, rid),
            "enabled": bool(st.get("enabled")),
            "personal": bool(st.get("personal")),
            "active": rid == current_route,
        })
    route_progress = (
        model.route_progress
        if model is not None and model.route_progress is not None
        else state.session.route_progress()
    )
    pending = state.session.pending_changes()
    impact = (runtime.study_admission().service.removal_details(state.session, open=True)
              if state.removal_open and state.session.has_pending_removals else None)
    return {
        "route_id": shown_route,
        "route_title": route_title(svc, shown_route),
        "is_core": shown_route == CORE_ROUTE_ID,
        "routes": routes,
        "has_review": state.has_review,
        "review_hint": REVIEW_COLUMN_HINT,
        "pending_changes": {**to_jsonable(pending), "outside_filter_text": pending.outside_filter_text},
        "removal_details": to_jsonable(impact),
        "undo_removals_label": REMOVAL_UNDO if state.session.has_pending_removals else None,
        "line_filter": state.session.line_filter,
        "route_progress": {
            "active_filter": route_progress.active_filter,
            "has_filter": route_progress.has_filter,
            "lines": [
                {
                    "line": item.line,
                    "title": item.title,
                    "total": item.total,
                    "added": item.added,
                    "started": item.started,
                    "completed": item.completed,
                    "new_count": item.new_count,
                    "percent": item.percent,
                    "text": text,
                }
                for item, text in zip(route_progress.lines, route_progress.texts)
            ],
        },
        "nodes": [_serialize_node(row, state.expanded, stage_labels=stage_labels) for row in nodes],
        "plan": to_jsonable(state.last_plan),
        "prerequisites": to_jsonable(prereqs),
        "preview": to_jsonable(preview),
        "preview_text": state.preview_text or "",
        "recommendation": (to_jsonable(state.session.recommendation) if state.session.line_filter is None else None),
        "route_switch": to_jsonable(state.route_switch),
        "planned_round_running": view_svc.planned_round_running(),
        "rejection": rejection,
    }


def register_path_handlers(shell: WebShellController) -> None:
    state = _PathUIState()

    def _render(runtime: WebRuntime, model: AddPageModel | None = None, *, replace: bool = False, rejection: str | None = None) -> None:
        assert state.session is not None
        shown_route = state.session.route_id or CORE_ROUTE_ID
        shell.navigate(
            runtime,
            "study_path",
            "学习路线",
            _build_path_payload(runtime, state, model, rejection=rejection),
            view_key=("show_study_path", shown_route),
            replace=replace,
        )

    def open_path(runtime: WebRuntime, params: dict[str, Any]) -> None:
        route_id = params.get("route_id")
        raw_sel = params.get("selection_key")
        sel_key = _node_key_from_param(raw_sel) if raw_sel else None
        service = runtime.study_admission().service
        options = {"recommendation_id": params["recommendation_id"]} if params.get("recommendation_id") else {}
        session, model = service.open(route_id=route_id, selection_key=sel_key, **options)
        state.session = session
        state.preview_text = None
        state.prerequisites_open = False
        state.removal_open = False
        _render(runtime, model, replace=bool(params.get("replace", False)), rejection=model.recommendation_notice)

    def toggle_expand(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            open_path(runtime, {})
            return
        key = _node_key_from_param(params["key"])
        if key in state.expanded:
            state.expanded.discard(key)
        else:
            state.expanded.add(key)
        _render(runtime, replace=True)

    def set_line_filter(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            open_path(runtime, {})
            return
        raw = params.get("line_filter")
        line_filter = None if raw in {None, "", "all"} else str(raw)
        runtime.study_admission().service.set_line_filter(
            state.session, line_filter, expanded=state.expanded
        )
        _render(runtime, replace=True)

    def toggle_add(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            open_path(runtime, {})
            return
        key = _node_key_from_param(params["key"])
        delta = runtime.study_admission().service.toggle(state.session, key)
        if delta.plan is not None:
            state.last_plan = delta.plan
        _render(runtime, replace=True, rejection=delta.rejection)

    def toggle_review(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            open_path(runtime, {})
            return
        key = _node_key_from_param(params["key"])
        delta = runtime.study_admission().service.toggle_review(state.session, key)
        message = delta.rejection or delta.notice
        if message:
            shell.toast(message)
        _render(runtime, replace=True, rejection=delta.rejection)

    def clear_selection(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if state.session is None:
            return
        delta = runtime.study_admission().service.clear(state.session)
        if delta is not None and delta.plan is not None:
            state.last_plan = delta.plan
        _render(runtime, replace=True)

    def undo_removals(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if state.session is None:
            return
        delta = runtime.study_admission().service.undo_removals(state.session)
        state.last_plan = delta.plan
        state.removal_open = False
        _render(runtime, replace=True)

    def toggle_removal_details(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if state.session is None or not state.session.has_pending_removals:
            return
        state.removal_open = not state.removal_open
        _render(runtime, replace=True)

    def select_next(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            return
        count_text = str(params.get("count") or "1")
        line = params.get("line")
        delta = runtime.study_admission().service.select_next(state.session, count_text, line=line)
        if delta.plan is not None:
            state.last_plan = delta.plan
        if delta.rejection:
            shell.toast(delta.rejection)
        _render(runtime, replace=True, rejection=delta.rejection)

    def select_entries(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            return
        ids = params.get("entry_ids") or []
        delta = runtime.study_admission().service.select_entries(state.session, ids)
        if delta.plan is not None:
            state.last_plan = delta.plan
        _render(runtime, replace=True)

    def select_recommendation(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            return
        delta = runtime.study_admission().service.select_recommendation(state.session, params.get("entry_id", ""))
        if delta.plan is not None:
            state.last_plan = delta.plan
        _render(runtime, replace=True, rejection=delta.rejection)

    def preview_sections(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            return
        text = params.get("count_text")
        state.preview_text = None if text is None else str(text)
        _render(runtime, replace=True)

    def toggle_prereqs(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if state.session is None:
            return
        state.prerequisites_open = not state.prerequisites_open
        _render(runtime, replace=True)

    def set_cascade_dependents(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            return
        delta = runtime.study_admission().service.set_cascade_dependents(
            state.session, bool(params.get("enabled"))
        )
        if delta.plan is not None:
            state.last_plan = delta.plan
        _render(runtime, replace=True)

    def _run_submit(runtime: WebRuntime, *, confirmation=None) -> None:
        if state.session is None:
            return
        result = runtime.study_admission().service.submit(
            state.session,
            expanded=state.expanded,
            preview_text=state.preview_text,
            prerequisites_open=state.prerequisites_open,
            confirmation=confirmation,
        )
        if result.ok:
            shell.bump_content_generation()
            if result.message:
                shell.toast(result.message)
                _render(runtime, result.model, replace=True)
                return
            if result.removed and not result.added:
                shell.toast("已移出所选学习项并清除其学习记录。")
                _render(runtime, result.model, replace=True)
                return
            shell.toast("已保存学习计划变更。" if result.removed else "已加入所选学习内容。")
            if "continue.run" in shell._action_handlers:
                shell._action_handlers["continue.run"](runtime, {})
            else:
                open_path(runtime, {"route_id": state.session.route_id, "replace": True})
            return
        if result.message:
            shell.toast(result.message)
        _render(runtime, result.model, replace=True, rejection=result.message)

    def submit_selection(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        session = state.session
        if session is None:
            return
        if session.has_pending_removals:
            confirmation = runtime.study_admission().service.removal_confirmation(session, destination="apply")
            if confirmation:
                def on_confirmed(rt: WebRuntime, choice: str) -> None:
                    if choice == "confirm" and state.session is session:
                        _run_submit(rt, confirmation=confirmation)

                shell.open_dialog(
                    dialog_id="confirm_study_path_removal_apply",
                    title=REMOVAL_CONFIRM_TITLE,
                    message=confirmation.message,
                    confirm_label=confirmation.action_label,
                    cancel_label="取消",
                    destructive=True,
                    on_response=on_confirmed,
                )
                return
        _run_submit(runtime)

    def _leave_guard(runtime: WebRuntime, destination: str, proceed) -> bool:
        session = state.session
        if session is None or not session.has_pending_removals:
            return False
        confirmation = runtime.study_admission().service.removal_confirmation(session, destination=destination)
        if not confirmation:
            return False

        def on_response(rt: WebRuntime, choice: str) -> None:
            if choice != "confirm" or state.session is not session:
                return
            result = rt.study_admission().service.apply_removals(
                session,
                expanded=state.expanded,
                preview_text=state.preview_text,
                prerequisites_open=state.prerequisites_open,
                confirmation=confirmation,
            )
            if not result.ok and result.outcome != "ignored":
                if result.message:
                    shell.toast(result.message)
                _render(rt, result.model, replace=True, rejection=result.message)
                return
            shell.bump_content_generation()
            proceed()

        shell.open_dialog(
            dialog_id="confirm_study_path_removal_leave",
            title=REMOVAL_CONFIRM_TITLE,
            message=confirmation.message,
            confirm_label=confirmation.action_label,
            cancel_label="取消",
            destructive=True,
            on_response=on_response,
        )
        return True

    def switch_route(runtime: WebRuntime, params: dict[str, Any]) -> None:
        route_id = str(params["route_id"])
        svc = runtime.study_path_service()
        svc.set_active_route(route_id)
        shell.bump_content_generation()
        open_path(runtime, {"route_id": route_id, "replace": True})

    def save_route(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.session is None:
            return
        title = str(params.get("title") or "").strip()
        result = runtime.study_admission().service.save_route(state.session, title)
        if result.ok and result.route_id:
            shell.bump_content_generation()
            shell.toast("已创建个人学习路线。")
            open_path(runtime, {"route_id": result.route_id, "replace": True})
            return
        shell.toast(result.message or "未能创建路线。")
        _render(runtime, replace=True, rejection=result.message)

    def delete_route(runtime: WebRuntime, params: dict[str, Any]) -> None:
        route_id = str(params["route_id"])
        runtime.study_path_service().delete_personal_route(route_id)
        shell.bump_content_generation()
        shell.toast("已删除个人路线。")
        open_path(runtime, {"route_id": CORE_ROUTE_ID, "replace": True})

    def recompute_queue(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        StudyPathViewService(runtime.store, runtime.repo).restart_main_round()
        shell.toast("已重新安排当前队列。")
        _render(runtime, replace=True)

    def open_section(runtime: WebRuntime, params: dict[str, Any]) -> None:
        section_id = str(params["section_id"])
        route_id = params.get("route_id") or CORE_ROUTE_ID
        overview = runtime.study_path_service().overview(**route_kwargs(route_id))
        found = None
        for stage in overview.get("stages", ()):
            for unit in stage.get("units", ()):
                for sec in unit.get("sections", ()):
                    if sec["id"] == section_id:
                        found = (stage, unit, sec)
                        break
        if found is None:
            shell.toast("未找到该小节。")
            return
        stage, unit, sec = found
        shell.navigate(
            runtime,
            "study_section",
            sec.get("title") or "小节详情",
            {
                "route_id": route_id,
                "stage_title": stage.get("title", ""),
                "unit_title": unit.get("title", ""),
                "section": to_jsonable(sec),
            },
            view_key=("show_study_section", section_id),
        )

    def open_reference(runtime: WebRuntime, params: dict[str, Any]) -> None:
        entry_id = str(params["entry_id"])
        svc = runtime.study_path_service()
        entry = svc.entries.get(entry_id)
        if not entry:
            shell.toast("未找到该参考条目。")
            return
        model = StudyPathViewService(runtime.store, runtime.repo).build_reference_model(entry_id, entry)
        shell.navigate(
            runtime,
            "study_reference",
            model.title,
            {"reference": to_jsonable(model)},
            view_key=("show_study_reference", entry_id),
        )

    def enroll_section(runtime: WebRuntime, params: dict[str, Any]) -> None:
        section_id = str(params["section_id"])
        route_id = params.get("route_id") or CORE_ROUTE_ID
        runtime.study_path_service().add_sections([section_id], start_learning=True, **route_kwargs(route_id))
        StudyPathViewService(runtime.store, runtime.repo).restart_main_round()
        shell.bump_content_generation()
        shell.toast("已加入该小节。")
        if "continue.run" in shell._action_handlers:
            shell._action_handlers["continue.run"](runtime, {})

    shell.register_rebuilder("show_study_path", lambda rt, rid: open_path(rt, {"route_id": rid, "replace": True}))
    shell.register_leave_guard("study_path", _leave_guard)
    shell.register_action("path.open", open_path)
    shell.register_action("path.toggle_expand", toggle_expand)
    shell.register_action("path.set_line_filter", set_line_filter)
    shell.register_action("path.toggle_add", toggle_add)
    shell.register_action("path.toggle_review", toggle_review)
    shell.register_action("path.clear", clear_selection)
    shell.register_action("path.undo_removals", undo_removals)
    shell.register_action("path.toggle_removal_details", toggle_removal_details)
    shell.register_action("path.set_cascade_dependents", set_cascade_dependents)
    shell.register_action("path.select_next", select_next)
    shell.register_action("path.select_entries", select_entries)
    shell.register_action("path.select_recommendation", select_recommendation)
    shell.register_action("path.preview_sections", preview_sections)
    shell.register_action("path.toggle_prereqs", toggle_prereqs)
    shell.register_action("path.submit", submit_selection)
    shell.register_action("path.switch_route", switch_route)
    shell.register_action("path.save_route", save_route)
    shell.register_action("path.delete_route", delete_route)
    shell.register_action("path.recompute_queue", recompute_queue)
    shell.register_action("path.open_section", open_section)
    shell.register_action("path.open_reference", open_reference)
    shell.register_action("path.enroll_section", enroll_section)
