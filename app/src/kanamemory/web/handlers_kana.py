"""Web handlers for Kana & Word Practice (practice_setup, word_drill_setup, kana_introduction,
question, word_question, feedback, session_done, session_wait, dependency_wait).

Directly reuses PracticeSetupService, WordDrillSetupService, KanaPracticeSession,
KanaAnswering, AttemptFacts, LearningViewService, word_keyboard, and spelling_display.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import timezone
import random
import sqlite3
import time
from typing import Any

from .. import app_clock
from ..domain import build_practice_batch, word_romaji_unit_plan
from ..kana_audio import kana_audio_plan
from ..kana_learning_intro import should_introduce
from ..kana_practice.answering import (
    Graded,
    GradeRefused,
    KanaAnswering,
    PractisedOn,
    RateBusy,
    Rated,
    RateError,
    RateRefused,
)
from ..kana_practice.evidence import AttemptFacts
from ..kana_practice.model import KanaRuntimeState, KanaSession, KanaStepKind
from ..kana_practice.session import KanaPracticeSession
from ..learning.service import LearningViewService
from ..practice_preferences import (
    MIXED_PRACTICE_KINDS,
    PRACTICE_BATCHES,
    PRACTICE_COUNTS,
    PRACTICE_KINDS,
    PRACTICE_SCHEDULES,
    PRACTICE_SCOPES,
    PRACTICE_SCRIPTS,
    PRACTICE_WORD_COLLECTIONS,
    WORD_PRACTICE_KINDS,
    WORD_TABLES,
    clean_preferences,
    enabled_preference_kinds,
)
from ..practice_setup.service import PracticeSetupService, WordDrillSetupService
from ..romaji_input import convert_romaji
from ..spelling_display import spelling_pairs
from ..word_keyboard import keyboard_grid, normalize_word_keyboard_options
from ..word_romaji_practice import (
    WORD_DRILL_DIRECTIONS,
    WORD_ROMAJI_COLLECTIONS,
    build_word_romaji_drill,
)
from ..word_romaji_units import compose_romaji_parts
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


@dataclass
class _KanaState:
    session: KanaSession = field(default_factory=KanaSession)
    attempts: AttemptFacts = field(default_factory=AttemptFacts)
    runtime_state: KanaRuntimeState = field(default_factory=KanaRuntimeState)
    intro_question: Any = None
    word_answer: str = ""
    word_romaji_buffer: str = ""
    last_feedback_model: Any = None


def _pos_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
        return parsed if parsed > 0 else default
    except (TypeError, ValueError):
        return default


def _resolve_pref_code(mapping: dict[str, Any], value: Any, default: str) -> str:
    raw = str(value or "")
    if raw in mapping.values():
        return raw
    if raw in mapping:
        return str(mapping[raw])
    return default


def _resolved_practice_config(prefs: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": _resolve_pref_code(PRACTICE_KINDS, prefs.get("kind"), "mixed"),
        "script": _resolve_pref_code(PRACTICE_SCRIPTS, prefs.get("script"), "both"),
        "schedule_mode": _resolve_pref_code(PRACTICE_SCHEDULES, prefs.get("schedule_mode"), "spaced"),
        "word_table": _resolve_pref_code(WORD_TABLES, prefs.get("word_table"), "partial"),
        "word_collection": (
            PRACTICE_WORD_COLLECTIONS.get(
                prefs.get("word_collection"),
                prefs.get("word_collection")
                if prefs.get("word_collection") in PRACTICE_WORD_COLLECTIONS.values()
                else next(iter(PRACTICE_WORD_COLLECTIONS.values())),
            )
        ),
        "count": PRACTICE_COUNTS.get(prefs.get("count")) or _pos_int(
            prefs.get("custom_count") if prefs.get("count") == "自定义" else prefs.get("count"), 10
        ),
        "rounds": _pos_int(prefs.get("rounds", prefs.get("batches")), 1),
        "include_research": bool(prefs.get("include_research", False)),
        "new_only": bool(prefs.get("new_only", False)),
        "categories": [cat for scope in prefs.get("scopes", ()) for cat in PRACTICE_SCOPES.get(scope, ())],
    }


def _due_text(due) -> str:
    if due is None:
        return "稍后可继续复习。"
    wait = due.astimezone(timezone.utc) - app_clock.utc_now()
    remaining = max(0, wait.days * 86400 + wait.seconds + bool(wait.microseconds))
    if remaining == 0:
        return "已到期，可以继续复习。"
    mins, secs = divmod(remaining, 60)
    hours, mins = divmod(mins, 60)
    parts = []
    if hours:
        parts.append(f"{hours} 小时")
    if mins or hours:
        parts.append(f"{mins} 分")
    parts.append(f"{secs} 秒")
    return f"距离下一题还有 {' '.join(parts)}。"


def register_kana_handlers(shell: WebShellController) -> None:
    state = _KanaState()

    def _session_svc(runtime: WebRuntime) -> KanaPracticeSession:
        return KanaPracticeSession(runtime.store, runtime.repo)

    def _answering_svc(runtime: WebRuntime) -> KanaAnswering:
        return KanaAnswering(runtime.store, runtime.repo)

    def _learning_svc(runtime: WebRuntime) -> LearningViewService:
        return LearningViewService(runtime.store, runtime.learning_store, repo=runtime.repo)

    def _regular_kinds(runtime: WebRuntime) -> list[str]:
        return list(enabled_preference_kinds(runtime.practice_preferences))

    def _show_step(runtime: WebRuntime, *, restoring: bool = False) -> None:
        svc = _session_svc(runtime)
        session, step = svc.prepare_open(
            state.session,
            state.attempts,
            regular_kinds=_regular_kinds(runtime),
            audio_available=bool(runtime.platform.tts_ready),
            handwriting_available=runtime.model_state == "ready",
            study_path_available=True,
            has_learning_store=True,
            should_introduce_fn=lambda q: should_introduce(runtime, q),
            restoring=restoring,
        )
        state.session = session
        kind = step.kind

        if kind is KanaStepKind.REDIRECT_STUDY_PATH:
            shell._action_handlers["continue.run"](runtime, {})
            return

        if kind is KanaStepKind.SESSION_DONE:
            summary = svc.session_done_summary(session)
            shell.navigate(
                runtime,
                "session_done",
                "本轮练习完成",
                {"summary": to_jsonable(summary)},
                view_key=("session_done", session.session_id),
                replace=True,
            )
            return

        if kind is KanaStepKind.KANA_INTRO:
            state.intro_question = step.question
            lsvc = _learning_svc(runtime)
            try:
                lsvc.ensure_kana_intro_checkpoint(
                    session, step.question, state.attempts.session_assisted(session.session_id)
                )
            except ValueError:
                pass
            data, familiarity, diagram, rule_deps = lsvc.kana_intro_context(step.question)
            item = runtime.repo.get_kana(data["content_id"]) or {}
            plan = kana_audio_plan(item)
            shell.navigate(
                runtime,
                "kana_introduction",
                f"认识假名 · {data.get('symbol') or ''}",
                {
                    "data": to_jsonable(data),
                    "familiarity": to_jsonable(familiarity),
                    "diagram": to_jsonable(diagram),
                    "rule_deps": to_jsonable(rule_deps),
                    "audio_text": plan.text if plan.playable else "",
                    "audio_label": plan.label,
                },
                view_key=("kana_introduction", f"{step.question.content_id}:{step.question.script}"),
                replace=True,
            )
            return

        if kind is KanaStepKind.KANA_INTRO_WAIT:
            shell.navigate(
                runtime,
                "kana_intro_wait",
                "稍后试一题",
                {
                    "message": _due_text(step.due),
                    "due_at": step.due.isoformat() if step.due else None,
                },
                view_key=("kana_intro_wait", step.due.isoformat() if step.due else "wait"),
                replace=True,
            )
            return

        if kind is KanaStepKind.REVIEW_WAIT:
            shell.navigate(
                runtime,
                "session_wait",
                "等待下次复习",
                {
                    "message": _due_text(step.due),
                    "due_at": step.due.isoformat() if step.due else None,
                    "waiting_count": step.waiting_count,
                },
                view_key=("session_wait", session.session_id),
                replace=True,
            )
            return

        if kind in {KanaStepKind.DEPENDENCY_BLOCKED, KanaStepKind.SETTINGS_BLOCKED, KanaStepKind.CONTENT_BLOCKED}:
            shell.navigate(
                runtime,
                "dependency_wait",
                "暂不可作答",
                {
                    "kind": kind.value,
                    "blocked_prerequisites": list(step.blocked_prerequisites or ()),
                    "receipt_id": step.receipt_id,
                    "prompt": getattr(step.question, "prompt", ""),
                },
                view_key=("dependency_wait", f"{session.session_id}:{session.question_index}"),
                replace=True,
            )
            return

        # SHOW_QUESTION or RESUME_PARKED_WORD
        q = step.question
        assert q is not None
        needs_audio = q.kind in {"listening_choice", "listening_kana", "word_listening", "audio_kana"}
        audio_text = str(q.metadata.get("audio_text") or "")
        if not audio_text and q.kind not in WORD_PRACTICE_KINDS:
            rec = runtime.repo.get_kana(q.content_id)
            if isinstance(rec, dict):
                audio_text = kana_audio_plan(rec).text
        ev = session.evidence.for_question(
            revealed=state.attempts.is_assisted(session.attempt_key),
            audio_ok=not needs_audio,
            started_at=time.monotonic(),
        )
        session = replace(session, evidence=ev, word_used_conversion=False)

        word_romaji_plan = None
        if q.kind == "word_romaji":
            word_romaji_plan = word_romaji_unit_plan(q)
            if word_romaji_plan:
                parts = [""] * len(word_romaji_plan["units"])
                session = replace(
                    session,
                    word_romaji_plan=word_romaji_plan,
                    word_romaji_parts=parts,
                    word_romaji_unit_mode=True,
                )
        state.session = session
        state.word_answer = ""
        state.word_romaji_buffer = ""

        if q.kind in {"word_kana", "word_meaning_kana"}:
            word_table = "full" if session.use_full_keyboard else "partial"
            options = normalize_word_keyboard_options(
                q.answer, list(q.options or ()), q.script, word_table=word_table
            )
            grid_rows, extras = keyboard_grid(options)
            shell.navigate(
                runtime,
                "word_question",
                f"拼写单词 ({step.question_index + 1}/{step.total_count})",
                {
                    "kind": q.kind,
                    "script": q.script,
                    "prompt": q.prompt,
                    "gloss": q.metadata.get("gloss", ""),
                    "hint": q.metadata.get("hint", ""),
                    "answer": state.word_answer,
                    "romaji_buffer": state.word_romaji_buffer,
                    "word_table": word_table,
                    "grid": [{"label": lbl, "cells": [list(c) for c in cells]} for lbl, cells in grid_rows],
                    "extras": list(extras),
                    "audio_text": audio_text,
                    "audio_ok": bool(session.evidence.question_audio_ok),
                    "progress": f"{step.question_index + 1} / {step.total_count}",
                },
                view_key=("word_question", f"{session.session_id}:{session.question_index}"),
                replace=True,
            )
            return

        shell.navigate(
            runtime,
            "question",
            f"假名练习 ({step.question_index + 1}/{step.total_count})",
            {
                "kind": q.kind,
                "script": q.script,
                "prompt": q.prompt,
                "options": list(q.options or ()),
                "word_romaji_plan": to_jsonable(word_romaji_plan),
                "word_romaji_parts": list(session.word_romaji_parts or ()),
                "audio_text": audio_text,
                "needs_audio": needs_audio,
                "audio_ok": bool(session.evidence.question_audio_ok),
                "progress": f"{step.question_index + 1} / {step.total_count}",
                "is_word_drill": bool(step.is_word_romaji_drill),
                "revealed": bool(session.evidence.answer_revealed),
            },
            view_key=("question", f"{session.session_id}:{session.question_index}"),
            replace=True,
        )
        if needs_audio and audio_text and runtime.platform.tts_ready:
            runtime.platform.speak(audio_text, language="ja")

    def resume_practice(runtime: WebRuntime, params: dict[str, Any]) -> None:
        lane = str(params.get("lane") or "main")
        previous = getattr(runtime.store, "practice_lane", "main")
        try:
            runtime.store.practice_lane = lane
            svc = _session_svc(runtime)
            session, pending, _, aborted = svc.begin_resume(
                state.session,
                state.attempts,
                regular_kinds=_regular_kinds(runtime),
            )
        except Exception as exc:
            runtime.store.practice_lane = previous
            if not isinstance(exc, (sqlite3.Error, OSError, RuntimeError)):
                raise
            shell.toast("未能读取练习进度，请重试。")
            return
        state.session = session
        if aborted:
            shell.toast("请至少启用一种提问方式后再继续练习。")
            shell.return_home(runtime)
            return
        if not pending:
            if lane == "main":
                shell._action_handlers["continue.run"](runtime, {})
            else:
                open_word_drill_setup(runtime, {})
            return
        _show_step(runtime, restoring=True)

    def open_practice_setup(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        previous = getattr(runtime.store, "practice_lane", "main")
        try:
            runtime.store.practice_lane = "main"
            _render_practice_setup(runtime)
        finally:
            runtime.store.practice_lane = previous

    def _render_practice_setup(runtime: WebRuntime) -> None:
        svc = PracticeSetupService(runtime.store, runtime.repo)
        prefs = clean_preferences(runtime.practice_preferences)
        runtime.practice_preferences = prefs
        cfg = _resolved_practice_config(prefs)
        kinds = enabled_preference_kinds(prefs)
        summary = svc.plan_summary(
            (cfg["kind"], cfg["script"], cfg["include_research"], cfg["word_table"], cfg["categories"], cfg["count"]),
            kinds=kinds,
            rounds=cfg["rounds"],
            schedule_mode=cfg["schedule_mode"],
            handwriting_available=runtime.model_state == "ready",
            audio_available=bool(runtime.platform.tts_ready),
            word_collection=cfg["word_collection"],
            new_only=cfg["new_only"],
        )
        pending = svc.load_progress()
        shell.navigate(
            runtime,
            "practice_setup",
            "假名练习设置",
            {
                "preferences": {**prefs, **cfg},
                "summary": to_jsonable(summary),
                "has_pending": bool(pending and not pending.get("completed")),
                "options": {
                    "kinds": to_jsonable(PRACTICE_KINDS),
                    "mixed_kinds": list(MIXED_PRACTICE_KINDS),
                    "scripts": to_jsonable(PRACTICE_SCRIPTS),
                    "scopes": list(PRACTICE_SCOPES.keys()),
                    "counts": list(PRACTICE_COUNTS),
                    "batches": list(PRACTICE_BATCHES),
                    "schedules": to_jsonable(PRACTICE_SCHEDULES),
                    "word_tables": to_jsonable(WORD_TABLES),
                    "word_collections": to_jsonable(PRACTICE_WORD_COLLECTIONS),
                },
            },
            view_key=("practice_setup", None),
        )

    def update_practice_setup(runtime: WebRuntime, params: dict[str, Any]) -> None:
        normalized = dict(params)
        for field_name, mapping in (
            ("script", PRACTICE_SCRIPTS),
            ("kind", PRACTICE_KINDS),
            ("schedule_mode", PRACTICE_SCHEDULES),
            ("word_table", WORD_TABLES),
            ("word_collection", PRACTICE_WORD_COLLECTIONS),
        ):
            if field_name in normalized and normalized[field_name] in mapping.values():
                label = next(k for k, v in mapping.items() if v == normalized[field_name])
                normalized[field_name] = label
        if "count" in normalized:
            count = str(normalized["count"])
            if count.isascii() and count.isdecimal():
                label = next((k for k, v in PRACTICE_COUNTS.items() if str(v) == count), None)
                normalized["count"] = label or "自定义"
                if label is None:
                    normalized["custom_count"] = count
            else:
                normalized["count"] = count
        merged = {**runtime.practice_preferences, **normalized}
        cleaned = clean_preferences(merged)
        try:
            runtime.store.set_setting("practice_preferences", cleaned)
        except (sqlite3.Error, OSError, RuntimeError):
            shell.toast("练习设置未能保存，请重试。")
            open_practice_setup(runtime, {})
            return
        runtime.practice_preferences = cleaned
        open_practice_setup(runtime, {})

    def start_practice_setup(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        _start_lane(runtime, "main", _start_main)

    def _start_lane(runtime: WebRuntime, lane: str, start: Any) -> None:
        # Generation reads the target lane, but only a new session commits it.
        previous = getattr(runtime.store, "practice_lane", "main")
        current = state.session
        try:
            runtime.store.practice_lane = lane
            start(runtime)
        finally:
            if state.session is current:
                runtime.store.practice_lane = previous

    def _start_main(runtime: WebRuntime) -> None:
        svc = PracticeSetupService(runtime.store, runtime.repo)
        prefs = clean_preferences(runtime.practice_preferences)
        cfg = _resolved_practice_config(prefs)
        kinds = list(enabled_preference_kinds(prefs))
        if not kinds:
            shell.toast("请至少启用一种题型。")
            return
        seed = random.randint(1, 2**31 - 1)
        questions = build_practice_batch(
            runtime.repo,
            runtime.store,
            kinds=kinds,
            rounds=cfg["rounds"],
            schedule_mode=cfg["schedule_mode"],
            adaptive=cfg["kind"] in MIXED_PRACTICE_KINDS or cfg["script"] == "both",
            handwriting_available=runtime.model_state == "ready",
            audio_available=bool(runtime.platform.tts_ready),
            script=cfg["script"],
            limit=cfg["count"],
            seed=seed,
            include_research=cfg["include_research"],
            word_table=cfg["word_table"],
            kana_categories=cfg["categories"],
            word_collection=cfg["word_collection"],
            new_only=cfg["new_only"],
        )
        if not questions:
            shell.toast("当前范围内暂无可生成的练习题。")
            return
        sid = svc.commit_session(
            append_session_id=None, append_token=None, questions=questions, prepared=None, seed=seed
        )
        svc.restart_round()
        state.session = KanaSession(session_id=sid, questions=questions, question_index=0, session_right=0)
        _show_step(runtime)

    def _word_options(prefs: dict[str, Any]) -> tuple[str, str]:
        script = prefs.get("script")
        direction = prefs.get("direction")
        return (
            script if script in ("native", "hiragana", "katakana") else "hiragana",
            direction if direction in WORD_DRILL_DIRECTIONS.values() else "mixed",
        )

    def _word_count(value: Any) -> int | None:
        if isinstance(value, str):
            value = value.strip()
            if not value.isdecimal():
                return None
            try:
                value = int(value)
            except ValueError:
                return None
        return value if type(value) is int and value > 0 else None

    def open_word_drill_setup(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        svc = WordDrillSetupService(runtime.store, runtime.repo)
        prefs = svc.load_preferences()
        script, direction = _word_options(prefs)
        default_collection = next(iter(WORD_ROMAJI_COLLECTIONS.values()))
        collection = str(prefs.get("collection") or default_collection)
        if collection not in WORD_ROMAJI_COLLECTIONS.values():
            collection = WORD_ROMAJI_COLLECTIONS.get(collection, default_collection)
        count = _word_count(prefs.get("count")) or 10
        pool = svc.pool_counts(script=script, word_collection=collection, word_direction=direction)
        pending = svc.load_progress(lane="word_romaji", lazy_questions=True)
        shell.navigate(
            runtime,
            "word_drill_setup",
            "单词拼写",
            {
                "preferences": {"script": script, "collection": collection, "direction": direction, "count": count},
                "pool": to_jsonable(pool),
                "remaining": runtime.word_drill_remaining(pending),
                "collections": to_jsonable(WORD_ROMAJI_COLLECTIONS),
                "directions": to_jsonable(WORD_DRILL_DIRECTIONS),
            },
            view_key=("word_drill_setup", None),
        )

    def update_word_drill_setup(runtime: WebRuntime, params: dict[str, Any]) -> None:
        svc = WordDrillSetupService(runtime.store, runtime.repo)
        current = svc.load_preferences()
        script, direction = _word_options(current)
        merged = {**current, "script": script, "direction": direction, **params}
        if _word_options(merged) != (merged["script"], merged["direction"]):
            shell.toast("文字体系或练习方向无效，请重新选择。")
            return
        if "collection" in params:
            choice = params["collection"]
            if isinstance(choice, str) and choice in WORD_ROMAJI_COLLECTIONS:
                choice = WORD_ROMAJI_COLLECTIONS[choice]
            if choice not in WORD_ROMAJI_COLLECTIONS.values():
                shell.toast("词集无效，请重新选择。")
                return
            merged["collection"] = choice
        count = _word_count(merged.get("count", 10))
        if count is None:
            shell.toast("练习题数应为正整数，请修改后再保存。")
            return
        merged["count"] = count
        svc.save_preferences(merged)
        open_word_drill_setup(runtime, {})

    def start_word_drill(runtime: WebRuntime, params: dict[str, Any]) -> None:
        resume = params.get("resume", False)
        if not isinstance(resume, bool):
            shell.toast("续练选择无效，请重新选择。")
            return
        if resume:
            resume_practice(runtime, {"lane": "word_romaji"})
            return
        _start_lane(runtime, "word_romaji", _start_word)

    def _start_word(runtime: WebRuntime) -> None:
        svc = WordDrillSetupService(runtime.store, runtime.repo)
        prefs = svc.load_preferences()
        script, direction = _word_options(prefs)
        default_collection = next(iter(WORD_ROMAJI_COLLECTIONS.values()))
        collection = str(prefs.get("collection") or default_collection)
        if collection not in WORD_ROMAJI_COLLECTIONS.values():
            collection = WORD_ROMAJI_COLLECTIONS.get(collection, default_collection)
        count = _word_count(prefs.get("count")) or 10
        seed = random.randint(1, 2**31 - 1)
        questions = build_word_romaji_drill(
            runtime.repo,
            runtime.store,
            script=script,
            word_collection=collection,
            word_direction=direction,
            limit=count,
            seed=seed,
        )
        if not questions:
            shell.toast("当前词表暂无可用题目。")
            return
        sid = svc.commit_session(session_id=None, append_token=None, questions=questions, prepared=None, seed=seed)
        state.session = KanaSession(session_id=sid, questions=questions, question_index=0, session_right=0)
        _show_step(runtime)

    def select_kana_familiarity(runtime: WebRuntime, params: dict[str, Any]) -> None:
        level = str(params.get("level") or "new")
        q = state.intro_question
        if q is None:
            _show_step(runtime)
            return
        _learning_svc(runtime).select_kana_familiarity(
            state.session.session_id, state.session.question_index, q, level, fair_new=True
        )
        if level == "familiar":
            shell._action_handlers["continue.run"](runtime, {})
        else:
            _show_step(runtime)

    def finish_kana_intro(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        q = state.intro_question
        if q is not None:
            _learning_svc(runtime).finish_kana_intro(
                state.session.session_id, state.session.question_index, q, fair_new=True
            )
        shell._action_handlers["continue.run"](runtime, {})

    def word_tap_key(runtime: WebRuntime, params: dict[str, Any]) -> None:
        del runtime
        action = str(params.get("op") or "append")
        if action == "append":
            state.word_answer += str(params.get("char") or "")
        elif action == "backspace":
            state.word_answer = state.word_answer[:-1]
        elif action == "clear":
            state.word_answer = ""
            state.word_romaji_buffer = ""
        elif action == "toggle_table":
            state.session = replace(state.session, use_full_keyboard=not state.session.use_full_keyboard)
            q = state.session.question
            if q is not None:
                wt = "full" if state.session.use_full_keyboard else "partial"
                opts = normalize_word_keyboard_options(q.answer, list(q.options or ()), q.script, word_table=wt)
                grid_rows, extras = keyboard_grid(opts)
                shell.payload["word_table"] = wt
                shell.payload["grid"] = [{"label": lbl, "cells": [list(c) for c in cells]} for lbl, cells in grid_rows]
                shell.payload["extras"] = list(extras)
        elif action == "convert_romaji":
            raw = str(params.get("romaji") or "")
            q = state.session.question
            script = q.script if q is not None else "hiragana"
            converted = convert_romaji(raw, script=script, final=True)["text"]
            if converted:
                state.word_answer += converted
                state.session = replace(state.session, word_used_conversion=True)
            state.word_romaji_buffer = ""
        shell.payload["answer"] = state.word_answer
        shell.payload["romaji_buffer"] = state.word_romaji_buffer

    def set_word_romaji_part(runtime: WebRuntime, params: dict[str, Any]) -> None:
        del runtime
        parts = list(state.session.word_romaji_parts or ())
        idx = params.get("index")
        if isinstance(idx, str) and idx.isascii() and idx.isdecimal():
            digits = idx.lstrip("0") or "0"
            if len(digits) <= len(str(len(parts))):
                idx = int(digits)
        if type(idx) is not int or not 0 <= idx < len(parts):
            shell.toast("拼写格位置无效，请重新选择。")
            return
        parts[idx] = str(params.get("value") or "")
        state.session = replace(state.session, word_romaji_parts=parts)
        shell.payload["word_romaji_parts"] = parts

    def mark_kana_audio_ok(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        del runtime
        state.session = replace(state.session, evidence=state.session.evidence.with_audio_ok(True))
        shell.payload["audio_ok"] = True

    def submit_kana(runtime: WebRuntime, params: dict[str, Any]) -> None:
        session = state.session
        if session.question is None:
            _show_step(runtime)
            return
        revealed = params.get("revealed", False)
        if type(revealed) is not bool:
            shell.toast("答案揭示标志无效，请重新提交。")
            return
        if revealed:
            session = replace(session, evidence=session.evidence.with_revealed(True))
            state.session = session
        q = session.question
        if q.kind in {"word_kana", "word_meaning_kana"}:
            answer = str(params.get("answer") if "answer" in params else state.word_answer)
        elif q.kind == "word_romaji" and session.word_romaji_unit_mode and session.word_romaji_plan:
            answer = compose_romaji_parts(session.word_romaji_plan, list(session.word_romaji_parts or ()))
        else:
            answer = str(params.get("answer") or "")

        answering = _answering_svc(runtime)
        session, outcome = answering.grade(
            session,
            state.attempts,
            answer,
            preferences=runtime.practice_preferences,
            handwriting_available=runtime.model_state == "ready",
            audio_available=bool(runtime.platform.tts_ready),
            monotonic_fn=time.monotonic,
            practice_factory=lambda: runtime.study_arrangement().practice,
        )
        state.session = session
        if isinstance(outcome, GradeRefused):
            shell.toast(outcome.message)
            return
        assert isinstance(outcome, Graded)
        model = outcome.model
        state.last_feedback_model = model
        comparison = [
            {"expected": exp, "actual": act, "match": exp == act}
            for exp, act in spelling_pairs(model.expected_answer, model.answered_text)
        ]
        shell.navigate(
            runtime,
            "feedback",
            model.title,
            {
                "word_practice": model.word_practice,
                "correct": model.correct,
                "assisted": model.assisted,
                "expected_answer": model.expected_answer,
                "answered_text": model.answered_text,
                "comparison": to_jsonable(comparison),
                "audio_text": model.audio_text,
                "audio_caption": model.audio_caption,
                "mismatch_note": model.mismatch_note,
                "notes": list(model.notes),
                "rule_ids": list(model.rule_ids),
                "actions": [
                    {"rating": a.rating, "label": a.label, "primary": a.primary, "enabled": a.enabled}
                    for a in model.actions
                ],
                "practice_only": outcome.practice_effect is not None,
            },
            view_key=("feedback", f"{session.session_id}:{session.question_index}"),
            replace=True,
        )

    def rate_kana(runtime: WebRuntime, params: dict[str, Any]) -> None:
        raw_rating = params.get("rating")
        if raw_rating is None:
            rating = None
        elif type(raw_rating) is int and 1 <= raw_rating <= 4:
            rating = raw_rating
        elif isinstance(raw_rating, str) and raw_rating in ("1", "2", "3", "4"):
            rating = int(raw_rating)
        else:
            shell.toast("自评选项无效，请重新选择。")
            return
        answering = _answering_svc(runtime)
        session, outcome = answering.rate(
            state.session,
            state.attempts,
            rating,
            preferences=runtime.practice_preferences,
            handwriting_available=runtime.model_state == "ready",
            audio_available=bool(runtime.platform.tts_ready),
            lazy=runtime.store.practice_lane == "main",
            existing_practice=runtime.study_arrangement().practice,
        )
        state.session = session
        if isinstance(outcome, (RateRefused, RateBusy, RateError)):
            shell.toast(outcome.message)
            return
        assert isinstance(outcome, (Rated, PractisedOn))
        if runtime.store.practice_lane == "main":
            shell._action_handlers["continue.run"](runtime, {})
        else:
            _show_step(runtime)

    def return_from_feedback(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        """Anti-spoiler rule: returning from feedback marks attempt assisted so rating > 1 is blocked."""
        session = state.session
        if session.question is None:
            return
        state.attempts.mark_assisted(session.attempt_key)
        state.session = replace(session, evidence=session.evidence.with_revealed(True))
        _show_step(runtime, restoring=True)

    shell.register_action("kana.resume_main", lambda rt, _p: resume_practice(rt, {"lane": "main"}))
    shell.register_action("practice.setup_open", open_practice_setup)
    shell.register_action("practice.setup_update", update_practice_setup)
    shell.register_action("practice.setup_start", start_practice_setup)
    shell.register_action("practice.resume", resume_practice)
    shell.register_action("word_drill.setup_open", open_word_drill_setup)
    shell.register_action("word_drill.setup_update", update_word_drill_setup)
    shell.register_action("word_drill.setup_start", start_word_drill)
    shell.register_action("kana.intro_familiarity", select_kana_familiarity)
    shell.register_action("kana.intro_finish", finish_kana_intro)
    shell.register_action("kana.word_key", word_tap_key)
    shell.register_action("kana.word_romaji_part", set_word_romaji_part)
    shell.register_action("kana.audio_played", mark_kana_audio_ok)
    shell.register_action("kana.submit", submit_kana)
    shell.register_action("kana.reveal", lambda rt, _p: submit_kana(rt, {"revealed": True}))
    shell.register_action("kana.rate", rate_kana)
    shell.register_action("kana.return_from_feedback", return_from_feedback)
    shell.register_action("kana.check_wait", lambda rt, _p: _show_step(rt, restoring=True))
