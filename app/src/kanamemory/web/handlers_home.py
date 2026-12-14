"""Web handlers for 今日学习 (home), 学习方式 (study_orientation), and 暂不复习 (study_pause_chooser).

Directly reuses HomeOverviewService, StoreArrangement, and ArrangementPresenter.
"""
from __future__ import annotations

from typing import Any

from ..arrangement.model import Focus, FocusScope, KanaTilt, LineTilt, Orientation, Tilt
from ..arrangement.rules.depth import KanaDepth
from ..domain import _utc
from ..home.display import HomeButton, HomeModel
from ..home.model import HomeAction, HomeActionKind, HomeInputs
from ..home.service import HomeOverviewService
from ..practice_round import restart as restart_main_round
from ..study_path_display import route_kwargs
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


def register_home_handlers(shell: WebShellController) -> None:
    def show_home(runtime: WebRuntime, _identity: Any = None) -> None:
        service = build_home_service(runtime)
        model = service.overview(build_home_inputs(runtime))
        shell.navigate(
            runtime,
            "home",
            "假名记忆",
            _home_payload(runtime, model),
            view_key=("show_home", None),
            replace=True,
        )

    def _run_home_action(runtime: WebRuntime, data: dict[str, Any]) -> None:
        kind = str(data.get("kind") or "")
        if kind == HomeActionKind.PRIMARY.value:
            then = data.get("then")
            if isinstance(then, dict):
                _run_home_action(runtime, then)
            else:
                shell._action_handlers["continue.run"](runtime, {})
            return
        if kind == HomeActionKind.CONTINUE.value:
            shell._action_handlers["continue.run"](runtime, {})
            return
        if kind == HomeActionKind.PREVIEW_RECOMMENDATION.value:
            shell._action_handlers["path.open"](runtime, {"route_id": data.get("route_id"),
                                                        "recommendation_id": data.get("recommendation_id")})
            return
        if kind == HomeActionKind.ADD_SECTIONS.value:
            section_id = data.get("section_id")
            route_id = data.get("route_id")
            if section_id:
                runtime.study_path_service().add_sections([section_id], start_learning=True, **route_kwargs(route_id))
                restart_main_round(runtime.store)
                shell.bump_content_generation()
                shell.toast("已加入本小节。")
                if "continue.run" in shell._action_handlers:
                    shell._action_handlers["continue.run"](runtime, {})
                    return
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
                "only_switch": to_jsonable(getattr(focus_model, "only", None)),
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
        if params.get("depth"):
            arr.choose_kana_depth(KanaDepth(str(params["depth"])))
        if "focus_kind" in params:
            fk = params.get("focus_kind")
            fid = params.get("focus_id")
            tilt = Tilt(str(params.get("tilt") or Tilt.MODERATE.value))
            kana_tilt = KanaTilt(str(params.get("kana_tilt") or KanaTilt.BALANCED.value))
            line_tilt = LineTilt(str(params.get("line_tilt") or LineTilt.BALANCED.value))
            scope = FocusScope(str(fk), str(fid or "")) if fk else None
            arr.focus.change(Focus(scope=scope, tilt=tilt, kana_tilt=kana_tilt, line_tilt=line_tilt))
        shell.toast("学习方式已保存。")
        show_home(runtime)

    def toggle_only_scope(runtime: WebRuntime, params: dict[str, Any]) -> None:
        enabled = bool(params.get("enabled", False))
        runtime.study_arrangement().review_filter.set_only_scope(enabled)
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
        kind = str(params["kind"])
        identity = str(params["id"])
        pause = bool(params.get("pause", True))
        scope = FocusScope(kind, identity)
        rf = runtime.study_arrangement().review_filter
        if pause:
            rf.pause_scope(scope)
        else:
            rf.restore_scope(scope)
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
