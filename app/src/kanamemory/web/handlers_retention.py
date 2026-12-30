"""Web handlers for Extra Practice (加练), Retention Checks (巩固测验), and Diagnostics (诊断测验).

Directly reuses StoreArrangement.extra/extra_parts and RetentionService.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import uuid4

from .. import multi_cloze
from ..arrangement.model import Part
from ..domain import _utc
from ..learning_content import learning_item_views
from ..retention.display import sample_scope_recommendations
from ..retention.service import RetentionService
from ..retention_session import BUDGETS, LIVE
from .actor import WebRuntime
from .serialize import to_jsonable, web_question_instruction
from .shell import WebShellController


@dataclass
class _RetentionState:
    check_session_id: str | None = None
    diag_session_id: str | None = None
    diag_tick: float | None = None


def register_retention_handlers(shell: WebShellController) -> None:
    state = _RetentionState()

    def _service(runtime: WebRuntime) -> RetentionService:
        return RetentionService(runtime.store, runtime.learning_store, repo=runtime.repo)

    # --- Manual Extra Practice (加练) ---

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
        previous = arr.review_filter.part()
        was_active = arr.extra.active
        arr.review_filter.set_part(members)
        try:
            arr.extra.start(now)
        except Exception as exc:
            # A first read failure precedes activation. Keep the old sitting's scope.
            if arr.extra.active and not was_active:
                raise
            arr.review_filter.set_part(previous)
            if not isinstance(exc, (sqlite3.Error, OSError, RuntimeError)):
                raise
            shell.toast("未能读取加练内容，请重试。")
            return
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
        active_check, active_diag = svc.checks().active(), svc.diagnostics().active()

        def summary(value):
            if value is None:
                return None
            return {"id": value["id"], "status": value["status"], "count": len(value["entries"])}

        shell.navigate(
            runtime,
            "retention_center",
            "巩固与诊断",
            {
                "active_check": summary(active_check),
                "active_diagnostic": summary(active_diag),
                "enrolled_count": len(runtime.learning_store.list_items(include_units=False)),
                "budgets": [limit // 60000 for _, _, limit in BUDGETS.values()],
            },
            view_key=("retention_center", None),
        )

    def start_retention_check(runtime: WebRuntime, params: dict[str, Any]) -> None:
        svc = _service(runtime)
        checks = svc.checks()
        active = checks.active()
        if active:
            show_episode(runtime, diagnostic=False, identity=active["id"])
            return
        enabled = runtime.learning_preferences()["enabled"]
        targets = params.get("target_ids")
        if targets is None:
            family = params.get("family", "word")
            if family not in {"word", "grammar"}:
                raise ValueError("请选择词汇或语法。")
            targets = svc.pick_check_targets(
                family, enabled, learning_item_views(family=family, shared=True),
            )
            if not targets:
                shell.toast("当前没有可用的新内容检查题。请检查题型设置。")
                return
        episode = checks.start(targets, enabled, request_id(params))
        show_episode(runtime, diagnostic=False, identity=episode["id"])

    def open_diagnostic_scope(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        svc = _service(runtime)
        items = svc.diagnostic_scope_items()
        shell.navigate(
            runtime,
            "diagnostic_scope",
            "诊断测验范围",
            {
                "item_count": len(items),
                "items": [{"id": it["content_id"], "title": it.get("title", it["content_id"])} for it in items[:40]],
                "recommended": sample_scope_recommendations(items),
                "budgets": [limit // 60000 for _, _, limit in BUDGETS.values()],
                "budget_options": [{"id": key, "minutes": limit // 60000, "target_limit": count}
                                   for key, (count, _, limit) in BUDGETS.items()],
            },
            view_key=("diagnostic_scope", None),
        )

    def start_diagnostic(runtime: WebRuntime, params: dict[str, Any]) -> None:
        svc = _service(runtime)
        diag = svc.diagnostics()
        active = diag.active()
        if active:
            show_episode(runtime, diagnostic=True, identity=active["id"])
            return
        budget = params.get("budget", "quick")
        if type(budget) is int:
            budget = next((key for key, (_, _, limit) in BUDGETS.items() if limit // 60000 == budget), None)
        if not isinstance(budget, str) or budget not in BUDGETS:
            raise ValueError("请选择有效的诊断测验时长。")
        targets = params.get("scope_ids")
        if targets is None:
            targets = sample_scope_recommendations(svc.diagnostic_scope_items())[:BUDGETS[budget][0]]
        if not targets:
            shell.toast("当前没有可诊断的已学内容。")
            return
        episode = diag.start(targets, runtime.learning_preferences()["enabled"], request_id(params),
                             budget=budget)
        show_episode(runtime, diagnostic=True, identity=episode["id"])

    def request_id(params: dict[str, Any]) -> str:
        value = params.get("request_id")
        if value is None:
            return uuid4().hex
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise ValueError("无效的测验请求。")
        return value

    def show_episode(runtime: WebRuntime, *, diagnostic: bool, identity: str) -> None:
        svc = _service(runtime)
        store = svc.diagnostics() if diagnostic else svc.checks()
        value = store.get(identity)
        if value is None:
            open_retention_center(runtime, {})
            return
        prefix = "diagnostic" if diagnostic else "retention"
        if diagnostic:
            state.diag_session_id = identity
            state.diag_tick = None
        else:
            state.check_session_id = identity
        row = store.current(identity, runtime.learning_preferences()["enabled"])
        if row is None:
            finished = value["status"] not in LIVE
            page = f"{prefix}_done" if finished else f"{prefix}_wait"
            payload = {"episode_id": identity, "status": value["status"]}
            if finished:
                payload["summary"] = to_jsonable(svc.load_diagnostic_summary(value) if diagnostic
                                                 else svc.load_check_done(value))
            else:
                payload["message"] = "当前题型或材料暂不可用。测验进度已保存。"
            shell.navigate(runtime, page, "测验结果" if finished else "测验已保存", payload,
                           view_key=(page, identity), replace=True)
            return
        q = row["question"]
        result = row["result"]
        if diagnostic and result is None:
            row = store.present(identity, row["id"])
        if diagnostic:
            state.diag_tick = monotonic()
        phase = "feedback" if result is not None else "question"
        page = f"{prefix}_{phase}"
        payload = {
            "episode_id": identity,
            "question_id": row["id"],
            "question": public_question(q, svc.prompt_context()[0], reveal=result is not None),
            "draft": row["draft"],
        }
        if result is not None:
            observed = result.get("observed_judgement", result)
            payload.update(answer=result["answered_text"], correct=observed.get("correct"),
                           outcome=result.get("outcome"), expected=q.get("answer", ""),
                           explanation=q.get("feedback", q.get("explanation", "")))
        if diagnostic:
            payload["budget"] = svc.budget_line(store.get(identity))
        shell.navigate(runtime, page, "测验结果" if result is not None else ("诊断测验" if diagnostic else "巩固测验"),
                       payload, view_key=(page, row["id"]), replace=True)

    def public_question(q, known, *, reveal: bool):
        """Before answering, send the display fields and exclude answer/grading metadata."""
        has_audio = bool(q.get("audio_text"))
        visible = reveal or (not has_audio and q.get("prompt_visible") is not False
                             and not q.get("audio_only") and not q.get("has_hidden_transcript"))
        prompt = q.get("prompt", "") if visible else None
        task, role, spans, hint, folded = web_question_instruction(q, known if visible else None, prompt)
        if not visible:
            task = "听题后作答" if has_audio else task
            hint = ""
        if hint and not folded:
            task = f"{task}\n{hint}" if task else hint
        payload = {
            "id": q["id"],
            "kind": q["kind"],
            "input_mode": q.get("input_mode", "choice"),
            "prompt": prompt or "",
            "task": task,
            "instruction": task,
            "instruction_role": role,
            "target_spans": spans,
            "chinese_hint": hint if folded else "",
            "choices": q.get("choices", []),
            "has_audio": has_audio,
        }
        if visible and multi_cloze.is_cloze_question(q):
            slots = multi_cloze.specification(q)["slots"]
            payload["cloze_spec"] = {"slots": [
                {"id": slot["id"], "quote": slot["quote"], "choices": list(slot["choices"])}
                for slot in slots
            ]}
        return payload

    def current_episode(store, *, diagnostic: bool, requested: Any = None):
        if requested is not None:
            if not isinstance(requested, str) or not requested:
                raise ValueError("无效的测验编号。")
            return store.get(requested)
        active = store.active()
        if active:
            return active
        identity = state.diag_session_id if diagnostic else state.check_session_id
        return store.get(identity) if identity is not None else None

    def spend_diagnostic_time(store, identity: str):
        now, prior = monotonic(), state.diag_tick
        state.diag_tick = now
        if prior is not None and state.diag_session_id == identity:
            return store.consume(identity, min(600000, max(0, round((now - prior) * 1000))))
        return store.get(identity)

    def episode_action(runtime: WebRuntime, params: dict[str, Any], *, diagnostic: bool, phase: str):
        store = _service(runtime).diagnostics() if diagnostic else _service(runtime).checks()
        prefix = "diagnostic" if diagnostic else "retention"
        identity = shell.payload.get("episode_id") if shell.page == f"{prefix}_{phase}" else None
        if identity is None:
            raise ValueError("当前页面没有可操作的测验题目。")
        enabled = runtime.learning_preferences()["enabled"]
        row = store.current(identity, enabled)
        if row is None or row["id"] != shell.payload.get("question_id") or params.get("question_id", row["id"]) != row["id"]:
            raise ValueError("测验题目已变更，请继续测验。")
        return store, identity, enabled, row

    def submit_episode(runtime: WebRuntime, params: dict[str, Any], *, diagnostic: bool) -> None:
        store, identity, enabled, row = episode_action(runtime, params, diagnostic=diagnostic, phase="question")
        answer, revealed = params.get("answer", ""), params.get("revealed", False)
        if "cloze_values" in params and multi_cloze.is_cloze_question(row["question"]):
            slots = multi_cloze.specification(row["question"])["slots"]
            values = params["cloze_values"]
            if (not isinstance(values, list) or len(values) != len(slots)
                    or any(not isinstance(value, str) or value not in slot["choices"]
                           for value, slot in zip(values, slots, strict=True))):
                raise ValueError("请完成所有填空。")
            answer = multi_cloze.encode_answer(values)
        if not isinstance(answer, str) or type(revealed) is not bool or len(answer) > 10000:
            raise ValueError("测验答案格式不正确。")
        if diagnostic:
            value = spend_diagnostic_time(store, identity)
            if value["status"] not in LIVE:
                show_episode(runtime, diagnostic=True, identity=identity)
                return
            if row["question"].get("audio_text") and not row["draft"].get("audio_ok") and not revealed:
                raise ValueError("请先播放题目。")
        store.submit(identity, row["id"], answer, enabled, revealed=revealed)
        show_episode(runtime, diagnostic=diagnostic, identity=identity)

    def next_episode(runtime: WebRuntime, params: dict[str, Any], *, diagnostic: bool) -> None:
        prefix = "diagnostic" if diagnostic else "retention"
        if shell.page == f"{prefix}_feedback" and shell.payload.get("episode_id"):
            store, identity, enabled, row = episode_action(runtime, params, diagnostic=diagnostic, phase="feedback")
            if diagnostic:
                spend_diagnostic_time(store, identity)
                store.advance(identity, row["id"], enabled)
            else:
                store.advance(identity, row["id"])
        else:
            resume_episode(runtime, params, diagnostic=diagnostic)
            return
        show_episode(runtime, diagnostic=diagnostic, identity=identity)

    def resume_episode(runtime: WebRuntime, params: dict[str, Any], *, diagnostic: bool) -> None:
        svc = _service(runtime)
        store = svc.diagnostics() if diagnostic else svc.checks()
        current = current_episode(store, diagnostic=diagnostic, requested=params.get("episode_id"))
        if current is None:
            open_retention_center(runtime, {})
            return
        show_episode(runtime, diagnostic=diagnostic, identity=current["id"])

    def play_diagnostic(runtime: WebRuntime, params: dict[str, Any]) -> None:
        _, _, _, row = episode_action(runtime, params, diagnostic=True, phase="question")
        audio = row["question"].get("audio_text")
        if audio:
            runtime.platform.speak(audio, language="ja")

    def save_diagnostic_audio(runtime: WebRuntime, params: dict[str, Any]) -> None:
        store, identity, _, row = episode_action(runtime, params, diagnostic=True, phase="question")
        if row["question"].get("audio_text"):
            store.save_draft(identity, row["id"], {"audio_ok": True})
            shell.payload["draft"]["audio_ok"] = True

    shell.register_action("extra.open", open_extra)
    shell.register_action("extra.start", start_extra)
    shell.register_action("extra.stop", stop_extra)
    shell.register_action("retention.open", open_retention_center)
    shell.register_action("retention.start_check", start_retention_check)
    shell.register_action("retention.next_check", lambda rt, p: next_episode(rt, p, diagnostic=False))
    shell.register_action("retention.resume_check", lambda rt, p: resume_episode(rt, p, diagnostic=False))
    shell.register_action("retention.submit_check", lambda rt, p: submit_episode(rt, p, diagnostic=False))
    shell.register_action("diagnostic.scope", open_diagnostic_scope)
    shell.register_action("diagnostic.start", start_diagnostic)
    shell.register_action("diagnostic.next", lambda rt, p: next_episode(rt, p, diagnostic=True))
    shell.register_action("diagnostic.resume", lambda rt, p: resume_episode(rt, p, diagnostic=True))
    shell.register_action("diagnostic.submit", lambda rt, p: submit_episode(rt, p, diagnostic=True))
    shell.register_action("diagnostic.play", play_diagnostic)
    shell.register_action("diagnostic.audio_played", save_diagnostic_audio)
