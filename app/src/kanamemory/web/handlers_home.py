"""Web handlers for 今日学习 (home), 学习方式 (study_orientation), and 暂不复习 (study_pause_chooser).

Directly reuses HomeOverviewService, StoreArrangement, and ArrangementPresenter.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from ..arrangement.model import Focus, FocusScope, KanaTilt, LineTilt, Orientation, Tilt
from ..arrangement.rules.depth import KanaDepth
from ..domain import _utc
from ..home.display import HomeButton, HomeModel
from ..home.model import HomeAction, HomeActionKind, HomeInputs
from ..home.service import HomeOverviewService
from ..practice_round import restart as restart_main_round
from ..study_path_display import route_kwargs
from ..study_routes import CORE_ROUTE_ID
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


def _serialize_action(action: HomeAction) -> dict[str, Any]:
    result = {
        "kind": action.kind.value,
        "route_id": action.route_id,
        "section_id": action.section_id,
        "orientation": action.orientation,
        "no_new_content": action.no_new_content,
        "backlog": action.backlog,
        "then": _serialize_action(action.then) if action.then is not None else None,
    }
    if action.recommendation_id is not None:
        result["recommendation_id"] = action.recommendation_id
    return result


def _serialize_button(btn: HomeButton | None) -> dict[str, Any] | None:
    if btn is None:
        return None
    return {"caption": btn.caption, "action": _serialize_action(btn.action)}


def build_home_service(runtime: WebRuntime) -> HomeOverviewService:
    return HomeOverviewService(
        runtime.store,
        runtime.learning_store,
        repository=lambda: runtime.repo,
        paths=runtime.study_path_service,
        presenter=lambda: runtime.study_arrangement().presenter,
        costs=lambda: runtime.study_admission().costs,
        course_kinds=lambda: runtime.learning_preferences()["enabled"],
        queue_kinds=runtime.queue_kinds,
        word_count=runtime.word_drill_remaining,
        arrangement=runtime.study_arrangement,
    )


def build_home_inputs(runtime: WebRuntime) -> HomeInputs:
    return HomeInputs(
        practice_preferences=runtime.practice_preferences,
        speech_ready=bool(runtime.platform.tts_ready),
        handwriting_ready=runtime.model_state == "ready",
        libraries_page=True,
    )


def _home_payload(runtime: WebRuntime, model: HomeModel) -> dict[str, Any]:
    rows = model.rows
    focus = model.focus
    invite = None
    if getattr(rows, "invite", False):
        invite = {
            "heading": "选择学习方式",
            "text": getattr(rows, "invite_text", None) or "",
            "options": [
                {
                    "title": getattr(rows, "choose_breadth", "广度优先"),
                    "text": "",
                    "recommended": True,
                    "orientation": Orientation.BREADTH.value,
                },
                {
                    "title": getattr(rows, "keep_thorough", "保持深度优先"),
                    "text": "",
                    "recommended": False,
                    "orientation": Orientation.THOROUGH.value,
                },
            ],
        }
    note = None
    if rows.note is not None:
        note = {
            "text": rows.note.text,
            "section_id": rows.note.section_id,
            "route_id": rows.note.route_id,
            "mark": rows.note.mark,
            "action": _serialize_action(model.note_add) if model.note_add is not None else None,
        }
    return {
        "heading": model.heading,
        "hint": model.hint,
        "has_work": model.has_work,
        "primary": _serialize_button(model.primary),
        "next_review_line": model.next_review_line,
        "backlog_line": model.backlog_line,
        "paused_line": model.paused_line,
        "stats_line": model.stats_line,
        "route_progress": getattr(rows, "progress_line", None),
        "today_minutes": getattr(rows, "usage_line", None),
        "invite": invite,
        "note": note,
        "focus": to_jsonable(focus) if focus is not None else None,
        "add_next": _serialize_button(model.add_next),
        "line_next": [_serialize_button(btn) for btn in model.line_next],
        "other_routes": [_serialize_button(btn) for btn in model.other_routes],
        "route_page": _serialize_button(model.route_page),
        "add_content": _serialize_button(model.add_content),
        "orphans": _serialize_button(model.orphans),
        "word_drill": _serialize_button(model.word_drill),
        "extra_entry": _serialize_button(model.extra_entry),
        "next_change_at": model.next_change_at.isoformat() if model.next_change_at else None,
        "profile": runtime.content_profile(),
    }


def _section_target(action):
    if not isinstance(action, dict) or action.get("kind") != HomeActionKind.ADD_SECTIONS.value:
        return None
    route = action.get("route_id")
    section = action.get("section_id")
    if route is None:
        route = CORE_ROUTE_ID
    if isinstance(route, str) and route and isinstance(section, str) and section:
        return route, section
    return None


def _offer_source(payload, target, primary):
    """Identify the control on a server-built page. The request cannot choose its policy."""
    if primary:
        action = (payload.get("primary") or {}).get("action")
        if (isinstance(action, dict) and action.get("kind") == HomeActionKind.PRIMARY.value
                and _section_target(action.get("then")) == target):
            return "primary"
        return None
    for source in ("note", "add_next"):
        if _section_target((payload.get(source) or {}).get("action")) == target:
            return source
    if any(_section_target(button["action"]) == target for button in payload.get("line_next", ())):
        return "line_next"
    return None


def _still_offered(runtime, target, source):
    route, section = target
    arrangement = runtime.study_arrangement()
    review = arrangement.review_filter
    serve = review.current(_utc(None))
    if not review.offers_section(serve, route, section):
        return False
    if source == "note" and serve is not None and serve.limits_to_scope:
        # An unsolicited breadth suggestion adds the whole live section. A preserved
        # focus snapshot may refer to different members under the very same node ID.
        live = arrangement.catalog.node_snapshot(FocusScope.node(route, section))
        return bool(live and live["kind"] == "section" and live["members"]
                    and set(live["members"]) <= serve.only)
    return True


def _scope(kind, identity):
    if not isinstance(identity, str) or not identity.strip():
        raise ValueError("请指定学习范围。")
    scope = FocusScope(kind, identity)
    if scope.kind == "node" and not FocusScope.split_node(scope.id):
        raise ValueError("学习范围缺少路线或节点。")
    return scope


def _updated_focus(current: Focus, params: dict[str, Any]) -> Focus:
    scope = current.scope
    if "focus_kind" in params:
        kind, identity = params["focus_kind"], params.get("focus_id")
        if kind in (None, "") and identity in (None, ""):
            scope = None
        else:
            scope = _scope(kind, identity)
    elif "focus_id" in params:
        raise ValueError("请同时指定学习范围的类型。")
    return Focus(scope=scope, tilt=Tilt(params.get("tilt", current.tilt)),
                 kana=KanaTilt(params.get("kana_tilt", current.kana)),
                 lines=LineTilt(params.get("line_tilt", current.lines)))


def register_home_handlers(shell: WebShellController) -> None:
    def current_home(runtime):
        model = build_home_service(runtime).overview(build_home_inputs(runtime))
        return _home_payload(runtime, model)

    def display_home(runtime, payload):
        shell.navigate(
            runtime,
            "home",
            "假名记忆",
            payload,
            view_key=("show_home", None),
            replace=True,
        )

    def show_home(runtime: WebRuntime, _identity: Any = None) -> None:
        display_home(runtime, current_home(runtime))

    def _run_home_action(runtime: WebRuntime, data: dict[str, Any]) -> None:
        kind = str(data.get("kind") or "")
        primary = kind == HomeActionKind.PRIMARY.value
        if primary:
            parent_route = data.get("route_id")
            then = data.get("then")
            if not isinstance(then, dict):
                shell._action_handlers["continue.run"](runtime, {})
                return
            data = then
            kind = data.get("kind")
        if kind == HomeActionKind.CONTINUE.value:
            shell._action_handlers["continue.run"](runtime, {})
            return
        if kind == HomeActionKind.PREVIEW_RECOMMENDATION.value:
            shell._action_handlers["path.open"](runtime, {"route_id": data.get("route_id"),
                                                        "recommendation_id": data.get("recommendation_id")})
            return
        if kind == HomeActionKind.ADD_SECTIONS.value:
            if shell.page != "home":
                return
            target = _section_target(data)
            if primary and target and (CORE_ROUTE_ID if parent_route is None else parent_route) != target[0]:
                target = None
            source = _offer_source(shell.payload, target, primary) if target else None
            fresh = current_home(runtime)
            if (not source or _offer_source(fresh, target, primary) != source
                    or not _still_offered(runtime, target, source)):
                display_home(runtime, fresh)
                return
            route_id, section_id = target
            try:
                runtime.study_path_service().add_sections([section_id], start_learning=True, **route_kwargs(route_id))
            except (sqlite3.Error, OSError):
                shell.toast("本小节未能加入，请重试。")
                return
            # Enrollment is committed even if the following round refresh fails.
            shell.bump_content_generation()
            try:
                restart_main_round(runtime.store)
            except (sqlite3.Error, OSError, RuntimeError):
                shell.toast("本小节已加入，练习重排失败，请从首页继续学习，无需重复加入。")
                show_home(runtime)
                return
            shell.toast("已加入本小节。")
            if "continue.run" in shell._action_handlers:
                shell._action_handlers["continue.run"](runtime, {})
            else:
                show_home(runtime)
            return
        if kind in {HomeActionKind.ROUTE_PAGE.value, HomeActionKind.ADD_CONTENT.value}:
            shell._action_handlers["path.open"](runtime, {"route_id": data.get("route_id")})
            return
        if kind == HomeActionKind.OTHER_ROUTE.value:
            shell._action_handlers["path.open"](runtime, {"route_id": data.get("route_id")})
            return
        if kind == HomeActionKind.WORD_DRILL.value:
            if "word_drill.setup_open" in shell._action_handlers:
                shell._action_handlers["word_drill.setup_open"](runtime, {})
            else:
                shell.toast("单词拼写入口正在加载。")
            return
        if kind == HomeActionKind.ORIENTATION.value:
            show_orientation(runtime, {})
            return
        if kind == HomeActionKind.CANCEL_FOCUS.value:
            runtime.study_arrangement().focus.clear()
            show_home(runtime)
            return
        if kind == HomeActionKind.CHOOSE_ORIENTATION.value:
            orientation = data.get("orientation")
            if orientation:
                runtime.study_arrangement().choose_orientation(Orientation(str(orientation)))
            show_home(runtime)
            return
        if kind == HomeActionKind.EXTRA.value:
            if "extra.open" in shell._action_handlers:
                shell._action_handlers["extra.open"](runtime, {})
            else:
                shell.toast("加练入口将在 M3 启用。")
            return
        if kind == HomeActionKind.LIBRARIES.value:
            if "libraries.open" in shell._action_handlers:
                shell._action_handlers["libraries.open"](runtime, {})
            else:
                shell.toast("内容库管理将在 M4 启用。")
            return
        show_home(runtime)

    def show_orientation(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        arr = runtime.study_arrangement()
        now = _utc(None)
        model = arr.presenter.orientation_model(now)
        focus_model = arr.presenter.focus_model()
        shell.navigate(
            runtime,
            "study_orientation",
            "学习方式",
            {
                "orientation": to_jsonable(model),
                "focus": to_jsonable(focus_model),
                "only_switch": to_jsonable(focus_model.only_switch),
                "paused": to_jsonable(getattr(focus_model, "paused", None)),
            },
            view_key=("show_study_orientation", None),
        )

    def choose_orientation(runtime: WebRuntime, params: dict[str, Any]) -> None:
        mode = Orientation(str(params["orientation"]))
        runtime.study_arrangement().choose_orientation(mode)
        show_orientation(runtime, {})

    def save_orientation_settings(runtime: WebRuntime, params: dict[str, Any]) -> None:
        arr = runtime.study_arrangement()
        # Parse the entire patch before either service can persist a change.
        depth = KanaDepth(params["depth"]) if "depth" in params else None
        focus = None
        if params.keys() & {"focus_kind", "focus_id", "tilt", "kana_tilt", "line_tilt"}:
            focus = _updated_focus(arr.focus.focus(), params)
        if depth is not None:
            runtime.practice_preferences = arr.preferences.apply_kana_depth(depth)
        if focus is not None:
            arr.focus.change(focus)
        shell.toast("学习方式已保存。")
        show_home(runtime)

    def toggle_only_scope(runtime: WebRuntime, params: dict[str, Any]) -> None:
        runtime.study_arrangement().review_filter.set_only(params.get("enabled"))
        show_orientation(runtime, {})

    def open_pause_chooser(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        arr = runtime.study_arrangement()
        chooser = arr.presenter.pause_chooser()
        shell.navigate(
            runtime,
            "study_pause_chooser",
            "暂不复习",
            {"chooser": to_jsonable(chooser)},
            view_key=("show_study_pause_chooser", None),
        )

    def toggle_pause_scope(runtime: WebRuntime, params: dict[str, Any]) -> None:
        scope = _scope(params.get("kind"), params.get("id"))
        pause = params.get("pause", True)
        if type(pause) is not bool:
            raise ValueError("请选择暂停或恢复。")
        rf = runtime.study_arrangement().review_filter
        if pause:
            rf.pause(scope)
        else:
            rf.restore(scope)
        open_pause_chooser(runtime, {})

    shell.register_rebuilder("show_home", show_home)
    shell.register_action("home.refresh", lambda rt, _p: show_home(rt))
    shell.register_action("home.action", _run_home_action)
    shell.register_action("home.primary", lambda rt, _p: shell._action_handlers["continue.run"](rt, {}))
    shell.register_action("orientation.open", show_orientation)
    shell.register_action("orientation.choose", choose_orientation)
    shell.register_action("orientation.save", save_orientation_settings)
    shell.register_action("orientation.toggle_only", toggle_only_scope)
    shell.register_action("pause.open", open_pause_chooser)
    shell.register_action("pause.toggle", toggle_pause_scope)
