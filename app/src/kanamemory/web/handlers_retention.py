"""Web handlers for M3 Extra Practice (加练), Retention Checks (巩固测验), and Diagnostics (诊断测验).

Directly reuses StoreArrangement.extra/extra_parts and RetentionService.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..arrangement.model import Part
from ..domain import _utc
from ..learning_questions import grade_learning_answer
from ..retention.service import RetentionService
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


@dataclass
class _RetentionState:
    check_session_id: str | None = None
    check_question: dict[str, Any] | None = None
    diag_session_id: str | None = None
    diag_question: dict[str, Any] | None = None


def register_retention_handlers(shell: WebShellController) -> None:
    state = _RetentionState()

    def _service(runtime: WebRuntime) -> RetentionService:
        return RetentionService(runtime.store, runtime.learning_store, repo=runtime.repo)

    # --- Manual Extra Practice (加练, design 12 E9) ---

    def open_extra(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        arr = runtime.study_arrangement()
        now = _utc(None)
        counts = arr.extra_parts.counts(now)
        model = arr.presenter.extra_parts(counts, due=0)
        shell.navigate(
            runtime,
            "extra_intro",
            model.header or "加练",
            {
                "model": to_jsonable(model),
                "active": bool(arr.extra.active),
            },
            view_key=("extra_intro", None),
        )

    def start_extra(runtime: WebRuntime, params: dict[str, Any]) -> None:
        part_val = str(params.get("part") or Part.ALL.value)
        arr = runtime.study_arrangement()
        now = _utc(None)
        part = Part(part_val)
        members = arr.extra_parts.members(part, now)
        arr.review_filter.set_part(members)
        arr.extra.start(now)
        shell.toast("已进入加练模式。")
        if "continue.run" in shell._action_handlers:
            shell._action_handlers["continue.run"](runtime, {})

    def stop_extra(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        runtime.study_arrangement().extra.stop()
        shell.toast("已结束加练。")
        shell.return_home(runtime)

    # --- Retention Checks & Diagnostics ---

    def open_retention_center(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        svc = _service(runtime)
        checks = svc.checks()
        diag = svc.diagnostics()
        active_check = checks.active_session() if hasattr(checks, "active_session") else None
        active_diag = diag.active_session() if hasattr(diag, "active_session") else None
        shell.navigate(
            runtime,
            "retention_center",
            "巩固与诊断",
            {
                "active_check": to_jsonable(active_check),
                "active_diagnostic": to_jsonable(active_diag),
                "enrolled_count": len(runtime.learning_store.list_items()),
                "budgets": list(getattr(diag, "BUDGETS", (5, 10, 15))),
            },
            view_key=("retention_center", None),
        )

    def start_retention_check(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        svc = _service(runtime)
        checks = svc.checks()
        enabled = runtime.learning_preferences()["enabled"]
        try:
            session = checks.start(enabled_kinds=enabled) if hasattr(checks, "start") else None
        except Exception as exc:  # noqa: BLE001
            shell.toast(str(exc) or "暂无可用于巩固测验的内容。")
            open_retention_center(runtime, {})
            return
        if not session:
            shell.toast("当前没有可进行巩固测验的已学内容。")
            open_retention_center(runtime, {})
            return
        state.check_session_id = session.get("id") if isinstance(session, dict) else None
        _show_next_check_question(runtime)

    def _show_next_check_question(runtime: WebRuntime) -> None:
        checks = _service(runtime).checks()
        current = checks.current_question() if hasattr(checks, "current_question") else None
        if not current:
            shell.navigate(
                runtime,
                "retention_done",
                "巩固测验完成",
                {"message": "本次巩固测验已完成。"},
                view_key=("retention_done", state.check_session_id),
                replace=True,
            )
            return
        state.check_question = current
        shell.navigate(
            runtime,
            "retention_question",
            "巩固测验",
            {"question": to_jsonable(current)},
            view_key=("retention_question", current.get("id")),
            replace=True,
        )

    def submit_retention_check(runtime: WebRuntime, params: dict[str, Any]) -> None:
        q = state.check_question
        if not q:
            open_retention_center(runtime, {})
            return
        ans = str(params.get("answer") or "")
        graded = grade_learning_answer(q, ans)
        checks = _service(runtime).checks()
        if hasattr(checks, "submit"):
            try:
                checks.submit(q["id"], ans, correct=graded.get("status") == "correct")
            except Exception:  # noqa: BLE001
                pass
        shell.navigate(
            runtime,
            "retention_feedback",
            "巩固测验结果",
            {
                "question": to_jsonable(q),
                "answer": ans,
                "correct": graded.get("status") == "correct",
                "expected": q.get("answer", ""),
                "explanation": q.get("explanation", ""),
            },
            view_key=("retention_feedback", q.get("id")),
            replace=True,
        )

    def open_diagnostic_scope(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        items = runtime.learning_store.list_items()
        shell.navigate(
            runtime,
            "diagnostic_scope",
            "诊断测验范围",
            {
                "item_count": len(items),
                "items": [{"id": it["id"], "title": it.get("title", it["id"])} for it in items[:40]],
                "budgets": [5, 10, 15],
            },
            view_key=("diagnostic_scope", None),
        )

    def start_diagnostic(runtime: WebRuntime, params: dict[str, Any]) -> None:
        budget = int(params.get("budget") or 5)
        diag = _service(runtime).diagnostics()
        enabled = runtime.learning_preferences()["enabled"]
        try:
            session = diag.start(budget=budget, enabled_kinds=enabled) if hasattr(diag, "start") else None
        except Exception as exc:  # noqa: BLE001
            shell.toast(str(exc) or "暂无足够内容开始诊断测验。")
            open_diagnostic_scope(runtime, {})
            return
        if not session:
            shell.toast("当前没有可诊断的已学内容。")
            open_diagnostic_scope(runtime, {})
            return
        state.diag_session_id = session.get("id") if isinstance(session, dict) else None
        _show_next_diagnostic_question(runtime)

    def _show_next_diagnostic_question(runtime: WebRuntime) -> None:
        diag = _service(runtime).diagnostics()
        current = diag.current_question() if hasattr(diag, "current_question") else None
        if not current:
            shell.navigate(
                runtime,
                "diagnostic_done",
                "诊断测验完成",
                {"message": "本次诊断测验已保存结果。"},
                view_key=("diagnostic_done", state.diag_session_id),
                replace=True,
            )
            return
        state.diag_question = current
        shell.navigate(
            runtime,
            "diagnostic_question",
            "诊断测验",
            {"question": to_jsonable(current)},
            view_key=("diagnostic_question", current.get("id")),
            replace=True,
        )

    def submit_diagnostic(runtime: WebRuntime, params: dict[str, Any]) -> None:
        q = state.diag_question
        if not q:
            open_retention_center(runtime, {})
            return
        ans = str(params.get("answer") or "")
        graded = grade_learning_answer(q, ans)
        diag = _service(runtime).diagnostics()
        if hasattr(diag, "submit"):
            try:
                diag.submit(q["id"], ans, correct=graded.get("status") == "correct")
            except Exception:  # noqa: BLE001
                pass
        shell.navigate(
            runtime,
            "diagnostic_feedback",
            "诊断结果",
            {
                "question": to_jsonable(q),
                "answer": ans,
                "correct": graded.get("status") == "correct",
                "expected": q.get("answer", ""),
            },
            view_key=("diagnostic_feedback", q.get("id")),
            replace=True,
        )

    shell.register_action("extra.open", open_extra)
    shell.register_action("extra.start", start_extra)
    shell.register_action("extra.stop", stop_extra)
    shell.register_action("retention.open", open_retention_center)
    shell.register_action("retention.start_check", start_retention_check)
    shell.register_action("retention.next_check", lambda rt, _p: _show_next_check_question(rt))
    shell.register_action("retention.submit_check", submit_retention_check)
    shell.register_action("diagnostic.scope", open_diagnostic_scope)
    shell.register_action("diagnostic.start", start_diagnostic)
    shell.register_action("diagnostic.next", lambda rt, _p: _show_next_diagnostic_question(rt))
    shell.register_action("diagnostic.submit", submit_diagnostic)
