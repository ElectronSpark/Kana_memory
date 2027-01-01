"""Web handlers for 继续学习 dispatch and the Course Line (讲解/探测/答题/反馈/当日加强).

Directly reuses CourseTeaching, BatchIntroduction, CourseAnswering, day0_practice,
pitch_practice, multi_cloze, word_blocks, and question_support without rewriting
any scheduling, grading, or storage logic.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

from .. import app_clock, day0_practice, multi_cloze, pitch_practice
from ..answer_input import available as input_available
from ..course_line.answer import CourseAnswering
from ..course_line.answer_model import (
    AnswerSession,
    Busy,
    Edited,
    EditFailed,
    EditLeft,
    OpenAnswered,
    OpenAsk,
    OpenCancelled,
    Rated,
    Recorded,
    Refused,
)
from ..course_line.batch import BatchIntroduction
from ..course_line.queue import CourseQueueService
from ..course_line.batch_model import (
    BatchClosed,
    BatchOver,
    CardOpened,
    CardStep,
    CardUnavailable,
    QuizAsked,
    QuizPaused,
    QuizSettled,
    QuizStep,
    QuizUnavailable,
)
from ..course_line.teaching import CourseTeaching
from ..course_line.teaching_model import (
    BatchOwns,
    GuideSkipped,
    Introduce,
    MaterialNotReady,
    OpenAbility,
    OpenNewScope,
    ScopeContinue,
    ScopeError,
    ScopeProbe,
    ScopeTeach,
    ScopeWait,
)
from ..domain import _utc
from ..learning_questions import grade_learning_answer
from ..practice_round import begin as round_begin
from ..practice_round import mark_finished as round_mark_finished
from ..practice_round import seal as round_seal
from ..practice_round import sealed as round_sealed
from ..course_line.context_support import build_context_support_data
from ..question_support import option_labels, prompt_support
from ..read_only_lessons import ReadOnlyLessonService
from ..study_path_display import active_route, other_route_rows, route_kwargs
from ..word_blocks import reorder_cue_index
from .actor import WebRuntime
from .serialize import (
    serialize_furigana_segments,
    serialize_lesson_diagram,
    serialize_prosody_cue,
    to_jsonable,
    web_question_instruction,
)
from .shell import WebShellController


@dataclass
class _CourseState:
    session: AnswerSession = field(default_factory=AnswerSession)
    teaching_item: dict[str, Any] | None = None
    card_entry: dict[str, Any] | None = None
    quiz_item: dict[str, Any] | None = None
    quiz_question: dict[str, Any] | None = None
    quiz_feedback: dict[str, Any] | None = None
    chinese_hint_open: bool = False
    open_rule_ids: set[str] = field(default_factory=set)
    feedback_model: Any = None
    probe_again_item: dict[str, Any] | None = None
    day0_active: bool = False
    rated_question_id: str | None = None


def _cloze_values(question, draft):
    slots = multi_cloze.specification(question)["slots"]
    values = draft.get(multi_cloze.STATE_KEY, {}).get("values", {})
    return [values.get(slot["id"], "") for slot in slots]


def _cloze_draft(question, draft, values):
    """Translate the legacy Web list into the same checked edit format as the native controls."""
    slots = multi_cloze.specification(question)["slots"]
    if not isinstance(values, list) or len(values) != len(slots):
        raise ValueError("填空数目不符，请刷新后重试。")
    proposal = draft if multi_cloze.STATE_KEY in draft else {**draft, **multi_cloze.initial_draft(question)}
    for slot, value, previous in zip(slots, values, _cloze_values(question, proposal), strict=True):
        if not isinstance(value, str):
            raise ValueError("填空内容无效，请重新选择。")
        if value != previous:
            proposal = multi_cloze.edit_slot(question, proposal, slot["id"], value or None, clear=not value)
    multi_cloze.validate_draft(question, proposal)
    return proposal


def _is_reorder(question):
    return question.get("input_mode") in {"reorder", "word_blocks"}


def _record_error(area: str, action: str, exc: Exception) -> None:
    from ..diagnostic_events import record_error

    record_error(area, action, exc)


def _course_teaching(runtime: WebRuntime) -> CourseTeaching:
    return CourseTeaching(
        runtime.learning_store,
        runtime.store,
        enabled_kinds=lambda: runtime.learning_preferences()["enabled"],
        fair_new=lambda: True,
        record_error=_record_error,
    )


def _batch_intro(runtime: WebRuntime) -> BatchIntroduction:
    return BatchIntroduction(
        runtime.learning_store,
        runtime.store,
        enabled_kinds=lambda: runtime.learning_preferences()["enabled"],
        fair_new=lambda: True,
        route_available=lambda: True,
    )


def _course_answering(runtime: WebRuntime) -> CourseAnswering:
    arr = runtime.study_arrangement()

    def _early_submit(question_id: str) -> dict[str, Any]:
        extra = getattr(arr, "extra", None)
        if extra is not None and hasattr(extra, "early_submit"):
            return extra.early_submit(question_id)
        return {}

    return CourseAnswering(
        runtime.learning_store,
        runtime.store,
        fair_new=lambda: True,
        early_submit=_early_submit,
        record_error=_record_error,
        enabled_kinds=lambda: runtime.learning_preferences()["enabled"],
    )


def _is_read_only(runtime: WebRuntime, item: dict[str, Any]) -> bool:
    cid = item.get("id")
    if cid:
        try:
            if cid in runtime.learning_store.read_only_state():
                return True
        except Exception:  # noqa: BLE001
            pass
    return bool(item.get("read_only") or (item.get("abilities") == [] and not item.get("units")))


def _serialize_lesson_item(runtime: WebRuntime, item: dict[str, Any]) -> dict[str, Any]:
    width = runtime.platform.capabilities.viewport_width
    scale = runtime.platform.capabilities.font_scale
    diagram = serialize_lesson_diagram(item.get("diagram"), width=min(560, width - 32), font_scale=scale)
    return {
        "id": item.get("id", ""),
        "title": item.get("title", ""),
        "family": item.get("family", ""),
        "category": item.get("category", ""),
        "reading": item.get("reading", ""),
        "gloss": item.get("gloss", ""),
        "summary": item.get("summary", ""),
        "explanation": item.get("explanation", ""),
        "stage": item.get("stage", "intro"),
        "instruction_scope": item.get("instruction_scope"),
        "read_only": _is_read_only(runtime, item),
        "examples": to_jsonable(item.get("examples") or []),
        "notes": to_jsonable(item.get("notes") or []),
        "contrast": to_jsonable(item.get("contrast") or []),
        "structure": to_jsonable(item.get("structure") or item.get("forms") or []),
        "diagram": diagram,
        "pitch": to_jsonable(item.get("pitch") or item.get("accent")),
        "related_ids": list(item.get("related_ids") or []),
    }


def _due_label(due_iso: str | None) -> str:
    if not due_iso:
        return "稍后可继续练习。"
    try:
        due = app_clock.localize(datetime.fromisoformat(due_iso))
        wait = due.astimezone(timezone.utc) - app_clock.utc_now()
        delta = max(0, wait.days * 86400 + wait.seconds + bool(wait.microseconds))
        if delta == 0:
            return "已到期，可以继续复习。"
        mins, secs = divmod(delta, 60)
        hours, mins = divmod(mins, 60)
        parts = []
        if hours:
            parts.append(f"{hours} 小时")
        if mins or hours:
            parts.append(f"{mins} 分")
        parts.append(f"{secs} 秒")
        return f"距离下一题还有 {' '.join(parts)}（{due.strftime('%H:%M')}）。"
    except Exception:  # noqa: BLE001
        return "稍后可继续复习。"


def register_course_handlers(shell: WebShellController) -> None:
    state = _CourseState()

    def _show_intro(runtime: WebRuntime, item: dict[str, Any], *, from_probe_again: bool = False) -> None:
        state.teaching_item = item
        state.probe_again_item = item if from_probe_again else None
        serialized = _serialize_lesson_item(runtime, item)
        read_only = serialized["read_only"]
        primary_label = (
            "知道了"
            if read_only
            else "继续练习"
            if from_probe_again or item.get("stage") == "done"
            else "开始练习"
        )
        shell.navigate(
            runtime,
            "learning_intro",
            item.get("title") or "课程讲解",
            {
                "item": serialized,
                "from_probe_again": from_probe_again,
                "read_only": read_only,
                "read_only_line": "这一项只需了解，不出题。" if read_only else "",
                "primary_label": primary_label,
            },
            view_key=("learning_intro", item.get("id")),
            replace=True,
        )

    def _show_question(runtime: WebRuntime, current: dict[str, Any], *, replace_view: bool = True) -> None:
        answering = _course_answering(runtime)
        session = answering.begin(AnswerSession(), current)
        opened = answering.settle_open(session, current)
        if isinstance(opened, OpenCancelled):
            continue_dispatch(runtime, {})
            return
        if isinstance(opened, OpenAnswered):
            state.session = session
            _show_feedback(runtime, opened.result)
            return
        assert isinstance(opened, OpenAsk)
        question = opened.session.question
        audio_text = str(question.get("audio_text") or "")
        show_prompt = (question.get("prompt_visible") is not False
                       and not (audio_text or question.get("audio_only") or question.get("has_hidden_transcript")))
        known = answering.known_ids()
        session = replace(opened.session, prompt_known=(question, known if show_prompt else None))
        state.session = session
        state.day0_active = day0_practice.is_day0_question(question)
        state.chinese_hint_open = False
        state.open_rule_ids.clear()

        prefs = answering.prompt_preferences()
        plan = prompt_support(question, prefs, known) if show_prompt else {}
        prompt = question.get("prompt") or ""
        is_probe = False
        input_mode = str(question.get("input_mode") or ("choice" if question.get("choices") else "text"))
        cue_index = reorder_cue_index(question)
        instruction, instruction_role, target_spans, hint, folded = web_question_instruction(
            question, known if show_prompt else None, prompt if show_prompt else None)
        instruction = instruction or question.get("instruction") or ""
        if not show_prompt:
            hint = ""
        if hint and not folded:
            instruction = "\n".join(part for part in (instruction, hint) if part)

        raw_choices = list(question.get("choices") or [])
        opt_labels = option_labels(question, known) if raw_choices else {}
        choices = [
            {
                "value": c,
                "label": opt_labels.get(c, c) if isinstance(opt_labels, dict) else c,
            }
            for c in raw_choices
        ]

        ctx_support = (build_context_support_data(
            runtime.store, runtime.learning_store, question, known=known, probe=is_probe) if show_prompt else None)

        pitch_view = None
        if pitch_practice.is_pitch_question(question):
            try:
                pitch_view = pitch_practice.state_view(question, session.state)
            except Exception:  # noqa: BLE001
                pitch_view = None

        cloze_spec = None
        cloze_values: list[str] = []
        if multi_cloze.is_cloze_question(question):
            try:
                spec = multi_cloze.specification(question)
                cloze_spec = {
                    "slots": [
                        {"id": s["id"], "quote": s["quote"], "choices": list(s["choices"])}
                        for s in spec["slots"]
                    ]
                }
                cloze_values = _cloze_values(question, session.state)
            except Exception:  # noqa: BLE001
                cloze_spec = None

        prosody = serialize_prosody_cue(
            question.get("prosody_cue"),
            str(question.get("prompt") or ""),
            width=min(540, runtime.platform.capabilities.viewport_width - 32),
            scale=runtime.platform.capabilities.font_scale,
        ) if show_prompt else None

        target_item = answering.item(question["target_id"]) or {}
        title_base = (target_item.get("title") or question.get("title") or "课程练习") if show_prompt else "课程练习"
        header_title = day0_practice.HEADER_TEMPLATE.format(title=title_base) if state.day0_active else "课程练习"
        can_input = input_available(question, system_japanese=answering.system_japanese())

        answering.presented(session)

        payload = {
            "question_id": question["id"],
            "kind": question.get("kind", ""),
            "target_id": question.get("target_id", ""),
            "target_title": title_base,
            "instruction": instruction,
            "instruction_role": instruction_role,
            "prompt": prompt if show_prompt else "",
            "prompt_segments": serialize_furigana_segments(plan.get("segments")) if show_prompt else [],
            "target_spans": target_spans,
            "input_mode": input_mode,
            "choices": choices,
            "answer": session.answer,
            "parts": list(session.parts),
            "selected_indices": list(session.state.get("used") or []),
            "reorder_cue_index": cue_index,
            "pitch_view": to_jsonable(pitch_view),
            "cloze_spec": cloze_spec,
            "cloze_values": cloze_values,
            "prosody_cue": prosody,
            "audio_text": audio_text,
            "audio_ok": bool(session.audio_ok or not audio_text),
            "context_hint": (ctx_support.context_hint or "") if ctx_support else "",
            "gloss_text": (ctx_support.gloss_text or "") if ctx_support else "",
            "rule_hints": to_jsonable(list(ctx_support.rule_hints or ())) if ctx_support else [],
            "open_rule_ids": sorted(state.open_rule_ids),
            "chinese_hint": "" if not show_prompt else hint if folded else question.get("chinese_hint") or "",
            "chinese_hint_open": state.chinese_hint_open,
            "is_probe": is_probe,
            "is_day0": state.day0_active,
            "can_input": bool(can_input),
            "assisted": bool(session.state.get("assisted")),
        }
        shell.navigate(
            runtime,
            "learning_question",
            header_title,
            payload,
            view_key=("learning_question", question["id"]),
            replace=replace_view,
        )
        if audio_text and runtime.platform.tts_ready:
            runtime.platform.speak(audio_text, language="ja")

    def _show_feedback(runtime: WebRuntime, result: dict[str, Any]) -> None:
        answering = _course_answering(runtime)
        session, model = answering.feedback(state.session, result)
        state.session = session
        state.feedback_model = model

        pitch_answer_view = None
        if pitch_practice.is_pitch_question(model.question):
            try:
                pitch_answer_view = pitch_practice.display_data(model.question, reveal=True)
            except Exception:  # noqa: BLE001
                pitch_answer_view = None

        ratings = []
        if model.ratings:
            for btn in model.ratings:
                ratings.append({"caption": btn.caption, "rating": btn.action.rating})
        save_btn = None
        if model.save is not None:
            save_btn = {"caption": model.save.caption, "rating": model.save.action.rating}

        shell.navigate(
            runtime,
            "learning_feedback",
            model.title,
            {
                "question_id": model.question["id"],
                "target_id": model.question.get("target_id", ""),
                "correct": model.result.get("correct"),
                "outcome": model.result.get("outcome", ""),
                "assisted": bool(model.result.get("assisted")),
                "day0": bool(model.result.get("day0_practice") or day0_practice.is_day0_question(model.question)),
                "reduced": bool(model.reduced),
                "reduced_note": model.reduced_note,
                "answer_kind": model.answer_kind,
                "answer_text": model.answer_text or model.question.get("answer", ""),
                "entered": model.entered,
                "entered_shown": model.entered_shown,
                "asked": model.asked,
                "diagnosis": model.diagnosis,
                "known_wrong": model.known_wrong,
                "needs_teaching": model.needs_teaching,
                "structure_error": to_jsonable(model.structure_error),
                "explanation": model.explanation,
                "option_notes": model.option_notes,
                "extra_option_notes": model.extra_option_notes,
                "unresolved": model.unresolved,
                "pitch_answer": to_jsonable(pitch_answer_view),
                "ratings": ratings,
                "save": save_btn,
            },
            view_key=("learning_feedback", model.question["id"]),
            replace=True,
        )

    def _run_batch(runtime: WebRuntime) -> None:
        batch = _batch_intro(runtime)
        step = batch.advance()
        if isinstance(step, (BatchOver, BatchClosed)):
            continue_dispatch(runtime, {})
            return
        if isinstance(step, CardStep):
            opened = batch.open_card(step.entry)
            if isinstance(opened, CardUnavailable):
                continue_dispatch(runtime, {})
                return
            assert isinstance(opened, CardOpened)
            state.card_entry = opened.entry
            shell.navigate(
                runtime,
                "learning_card",
                f"新项说明 ({opened.index + 1}/{opened.total})",
                {
                    "index": opened.index,
                    "total": opened.total,
                    "item": _serialize_lesson_item(runtime, opened.item),
                },
                view_key=("learning_card", opened.item["id"]),
                replace=True,
            )
            return
        if isinstance(step, QuizStep):
            opened = batch.open_quiz()
            if opened is None or isinstance(opened, QuizUnavailable):
                if isinstance(opened, QuizUnavailable):
                    shell.toast(opened.message)
                continue_dispatch(runtime, {})
                return
            if isinstance(opened, QuizPaused):
                shell.toast("当前批小测题型已关闭，可在设置中开启。")
                shell.return_home(runtime)
                return
            if isinstance(opened, QuizSettled):
                shell.navigate(
                    runtime,
                    "learning_batch_quiz",
                    "批小测完成",
                    {"settled": True, "item": _serialize_lesson_item(runtime, opened.item)},
                    view_key=("learning_batch_quiz", "settled"),
                    replace=True,
                )
                return
            assert isinstance(opened, QuizAsked)
            state.quiz_item = opened.item
            state.quiz_question = opened.question
            state.quiz_feedback = None
            raw_choices = list(opened.question.get("choices") or [])
            labels = opened.labels if isinstance(opened.labels, dict) else {}
            shell.navigate(
                runtime,
                "learning_batch_quiz",
                "批小测",
                {
                    "settled": False,
                    "prompt": opened.question.get("prompt", ""),
                    "instruction": opened.question.get("instruction", ""),
                    "choices": [{"value": c, "label": labels.get(c, c)} for c in raw_choices],
                    "feedback": None,
                },
                view_key=("learning_batch_quiz", opened.question["id"]),
                replace=True,
            )

    def _handle_course_head(runtime: WebRuntime, current: dict[str, Any]) -> bool:
        head_type = current.get("type")
        if head_type == "instruction":
            batch = _batch_intro(runtime)
            if batch.route(current, runtime.learning_preferences()["enabled"]):
                _run_batch(runtime)
                return True
            teaching = _course_teaching(runtime)
            held: dict[str, Any] = {}
            outcome = teaching.step(current["content"], lambda **kw: held.update(kw))
            if isinstance(outcome, MaterialNotReady):
                shell.toast("该条目的教学说明尚不可用。")
                return False
            if isinstance(outcome, BatchOwns):
                _run_batch(runtime)
                return True
            if isinstance(outcome, OpenAbility):
                item = outcome.item
                teaching.start_guide(item)
                continue_dispatch(runtime, {})
                return True
            if isinstance(outcome, OpenNewScope):
                scope_res = teaching.open_new_scope(outcome.item)
                if isinstance(scope_res, ScopeProbe):
                    _show_question(runtime, scope_res.head)
                    return True
                if isinstance(scope_res, ScopeTeach):
                    _show_intro(runtime, scope_res.item)
                    return True
                if isinstance(scope_res, ScopeWait):
                    shell.navigate(
                        runtime,
                        "learning_wait",
                        "稍后继续",
                        {"message": "刚完成一题，请稍后再试下一题。", "due_at": None},
                        view_key=("learning_wait", scope_res.content_id),
                        replace=True,
                    )
                    return True
                if isinstance(scope_res, ScopeError):
                    shell.toast(scope_res.message)
                    shell.return_home(runtime)
                    return True
                if isinstance(scope_res, ScopeContinue):
                    continue_dispatch(runtime, {})
                    return True
            if isinstance(outcome, GuideSkipped):
                continue_dispatch(runtime, {})
                return True
            if isinstance(outcome, Introduce):
                _show_intro(runtime, outcome.item)
                return True
            return False

        if head_type == "question":
            _show_question(runtime, current)
            return True

        if head_type == "wait":
            due_iso = current.get("next_due_at_utc") or current.get("due_at_utc")
            shell.navigate(
                runtime,
                "learning_wait",
                "待到期复习",
                {
                    "message": _due_label(due_iso),
                    "due_at": due_iso,
                    "waiting_count": current.get("waiting_count", 0),
                },
                view_key=("learning_wait", due_iso or "wait"),
                replace=True,
            )
            return True

        if head_type == "blocked":
            content = current.get("content") or {}
            prereq = runtime.learning_store.prerequisite_status(
                content.get("id", ""), content.get("instruction_scope")
            ) if content.get("id") else {}
            shell.navigate(
                runtime,
                "learning_prerequisite",
                "前置要求未满足",
                {
                    "item": _serialize_lesson_item(runtime, content) if content else None,
                    "status": to_jsonable(prereq),
                    "reason": current.get("reason") or "需要先完成前置内容。",
                },
                view_key=("learning_prerequisite", content.get("id")),
                replace=True,
            )
            return True

        return False

    def continue_dispatch(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        now = _utc(None)
        arr = runtime.study_arrangement()
        serve = arr.serve_filter(now)
        with arr.serving(serve):
            runtime.store.practice_lane = "main"
            round_begin(runtime.store, restart_finished=True)
            arr.dispatched(now)
            service = runtime.study_path_service()
            enabled_course = runtime.learning_preferences()["enabled"]
            audio_ok = bool(runtime.platform.tts_ready)
            hw_ok = runtime.model_state == "ready"
            with runtime.learning_store.read_operation(now=now) as read:
                runtime.learning_store.ensure_prerequisites()
                existing_kana = runtime.store.load_session_progress(lane="main", lazy_questions=True)
                kana_kinds = runtime.queue_kinds(existing_kana)
                if not round_sealed(runtime.store):
                    service.ensure_kana_queue(
                        kana_kinds,
                        audio_available=audio_ok,
                        handwriting_available=hw_ok,
                        lazy_questions=True,
                    )
                qsvc = CourseQueueService(runtime.store, runtime.learning_store)
                qsvc.queue_missing_questions(
                    replace_withdrawn_fn=qsvc.replace_withdrawn_questions,
                    queue_item_fn=lambda item, exposure_tables=None, **kw: qsvc.queue_questions(
                        item,
                        plans_fn=lambda it, facts=None: qsvc.question_plans(it, enabled_kinds=enabled_course, facts=facts),
                        exposure_tables=exposure_tables,
                        **kw,
                    ),
                )

            pending_kana = runtime.store.load_session_progress(lane="main", lazy_questions=True)
            kana_head = None
            if pending_kana and not pending_kana.get("completed"):
                kana_head = runtime.store.prepare_next_question(
                    pending_kana["session_id"], now=now, lazy_questions=True, fair_new=True
                )
            kana_ready = (
                isinstance(kana_head, dict)
                and not kana_head.get("waiting_until_utc")
                and not kana_head.get("content_blocked")
                and not kana_head.get("settings_blocked")
                and not kana_head.get("dependency_blocked")
                and kana_head.get("question_index", 0) < len(kana_head.get("questions") or [])
            )

            with runtime.learning_store.read_operation(now=now) as read:
                course_head = runtime.learning_store.current(enabled_course, projection=read)

            course_ready = isinstance(course_head, dict) and course_head.get("type") in {"question", "instruction"}
            if course_ready:
                round_seal(runtime.store)
                if _handle_course_head(runtime, course_head):
                    return
            if kana_ready and "kana.resume_main" in shell._action_handlers:
                shell._action_handlers["kana.resume_main"](runtime, {})
                return

            if isinstance(course_head, dict) and course_head.get("type") in {"wait", "blocked"}:
                if _handle_course_head(runtime, course_head):
                    return

            if isinstance(kana_head, dict) and kana_head.get("waiting_until_utc"):
                due_iso = kana_head["waiting_until_utc"]
                shell.navigate(
                    runtime,
                    "learning_wait",
                    "待到期复习",
                    {"message": _due_label(due_iso), "due_at": due_iso, "waiting_count": 1},
                    view_key=("learning_wait", due_iso),
                    replace=True,
                )
                return

            round_mark_finished(runtime.store)
            current_route = active_route(service)
            overview = service.overview(**route_kwargs(current_route))
            offer = arr.review_filter.next_offer(serve, current_route, overview)
            if offer is None:
                offer = arr.review_filter.next_offer(
                    serve, current_route, None, other_route_rows(service, current_route))
            offered_route, next_sec = offer if offer else (None, None)
            shell.navigate(
                runtime,
                "learning_done",
                "本轮已保存",
                {
                    "message": "当前已加入的内容暂无需立即作答的题目。",
                    "next_section": (
                        {"id": next_sec["id"], "title": next_sec.get("title", ""), "route_id": offered_route}
                        if isinstance(next_sec, dict)
                        else None
                    ),
                },
                view_key=("learning_done", None),
                replace=True,
            )

    def start_practice_from_intro(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        item = state.teaching_item
        if item is None:
            continue_dispatch(runtime, {})
            return
        if _is_read_only(runtime, item):
            if item.get("introduction_id"):
                ReadOnlyLessonService(runtime.learning_store).complete(item, fair_new=True)
            continue_dispatch(runtime, {})
            return
        if state.probe_again_item is not None or item.get("stage") == "done":
            state.probe_again_item = None
            continue_dispatch(runtime, {})
            return
        teaching = _course_teaching(runtime)
        teaching.start_guide(item)
        continue_dispatch(runtime, {})

    def choose_card(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.card_entry is None:
            continue_dispatch(runtime, {})
            return
        choice = str(params.get("choice") or "next")
        _batch_intro(runtime).choose_card(state.card_entry, choice)
        _run_batch(runtime)

    def answer_quiz(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if state.quiz_question is None:
            continue_dispatch(runtime, {})
            return
        ans = str(params.get("answer") or "")
        batch = _batch_intro(runtime)
        res = batch.answer(state.quiz_question, ans)
        state.quiz_feedback = to_jsonable(res)
        _run_batch(runtime)

    def finish_quiz(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        runtime.learning_store.complete_intro_batch(fair_new=True)
        continue_dispatch(runtime, {})

    def submit_answer(runtime: WebRuntime, params: dict[str, Any]) -> None:
        session = state.session
        if session.question is None:
            continue_dispatch(runtime, {})
            return
        answering = _course_answering(runtime)
        revealed = bool(params.get("revealed", False))
        question = session.question
        if pitch_practice.is_pitch_question(question):
            answer = str(session.state.get("answer") or "")
        elif multi_cloze.is_cloze_question(question):
            values = params.get("cloze_values")
            if values is not None and not revealed:
                answer = _cloze_draft(question, session.state, values)["answer"]
            else:
                answer = str(params.get("answer", session.answer) or "")
        elif _is_reorder(question):
            answer = "".join(session.parts or ())
        else:
            answer = str(params.get("answer") or "")

        if revealed:
            session = answering.mark_assisted(session)
            state.session = session

        graded = answering.grade(session, answer, revealed=revealed)
        if isinstance(graded, Refused):
            shell.toast(graded.message)
            return
        recorded = answering.record(session, answer, graded)
        if isinstance(recorded, Busy):
            shell.toast("数据库正忙，请稍后重试。")
            return
        assert isinstance(recorded, Recorded)
        _show_feedback(runtime, recorded.result)

    def decline_probe(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        continue_dispatch(runtime, {})

    def mark_audio_played(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        session = state.session
        if session.question is None:
            return
        answering = _course_answering(runtime)
        state.session = answering.audio_played(session, session.question)
        shell.payload["audio_ok"] = True

    def edit_word_block(runtime: WebRuntime, params: dict[str, Any]) -> None:
        session = state.session
        if session.question is None or not _is_reorder(session.question):
            return
        index = params.get("index")
        if index is not None and type(index) is not int:
            shell.toast("词块位置无效，请重试。")
            return
        if index is not None and index == reorder_cue_index(session.question):
            return
        answering = _course_answering(runtime)
        res = answering.edit_parts(session, index)
        if isinstance(res, Edited):
            state.session = replace(session, state=res.draft, answer=res.draft.get("answer", ""),
                                    parts=list(res.draft.get("parts") or []), used=list(res.draft.get("used") or []))
            shell.payload["parts"] = list(state.session.parts)
            shell.payload["selected_indices"] = list(state.session.used)
            shell.payload["answer"] = state.session.answer
            # Undo is relative to the visible order. A retried request with the
            # old page token must not remove the next block as well.
            shell.page_token += 1
        elif isinstance(res, EditFailed):
            shell.toast("草稿保存失败，请重试。")
        elif isinstance(res, EditLeft):
            continue_dispatch(runtime, {})

    def edit_pitch(runtime: WebRuntime, params: dict[str, Any]) -> None:
        session = state.session
        if session.question is None or not pitch_practice.is_pitch_question(session.question):
            return
        question = session.question
        if "action" in params:
            new_draft = pitch_practice.editor_action(question, session.state, str(params["action"]))
        elif "field" in params:
            new_draft = pitch_practice.set_selection(question, session.state, str(params["field"]), int(params["value"]))
        else:
            return
        answering = _course_answering(runtime)
        answering.save_draft(question["id"], new_draft)
        state.session = replace(session, state=new_draft, answer=str(new_draft.get("answer") or ""))
        shell.payload["pitch_view"] = to_jsonable(pitch_practice.state_view(question, new_draft))
        shell.payload["answer"] = state.session.answer

    def toggle_chinese_hint(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        del runtime
        state.chinese_hint_open = not state.chinese_hint_open
        shell.payload["chinese_hint_open"] = state.chinese_hint_open

    def toggle_rule_hint(runtime: WebRuntime, params: dict[str, Any]) -> None:
        del runtime
        rid = str(params.get("rule_id") or "")
        if not rid:
            return
        if rid in state.open_rule_ids:
            state.open_rule_ids.discard(rid)
        else:
            state.open_rule_ids.add(rid)
        shell.payload["open_rule_ids"] = sorted(state.open_rule_ids)

    def skip_unavailable(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if state.session.question is None:
            return
        if _course_answering(runtime).skip(state.session):
            shell.toast("已跳过当前设备无法输入的题目。")
            continue_dispatch(runtime, {})

    def continue_after_rating(runtime: WebRuntime) -> None:
        token = shell.page_token
        try:
            continue_dispatch(runtime, {})
        except Exception:
            if shell.page_token == token and shell.page == "learning_feedback":
                shell.toast("评分已保存，下一页未打开。请点继续，无需重新评分。")

    def rate_feedback(runtime: WebRuntime, params: dict[str, Any]) -> None:
        if shell.page != "learning_feedback":
            return
        question_id = shell.payload.get("question_id")
        if not question_id or params.get("question_id", question_id) != question_id:
            return
        # Dispatch may fail after replacing the session but before replacing the page.
        # Retrying the visible feedback must only resume navigation in that case.
        if state.rated_question_id == question_id:
            continue_after_rating(runtime)
            return
        session = state.session
        question = session.question
        if question is None or question.get("id") != question_id:
            return
        if state.day0_active or day0_practice.is_day0_question(question):
            state.day0_active = False
            continue_dispatch(runtime, {})
            return
        rating = str(params.get("rating") or "good")
        try:
            res = _course_answering(runtime).rate(session, rating, load_item=False)
        except Exception:
            shell.toast("评分未保存，作答已保留，请重试。")
            return
        if isinstance(res, Busy):
            shell.toast("数据库正忙，评分未保存，作答已保留，请稍后重试。")
            return
        assert isinstance(res, Rated)
        state.rated_question_id = question_id
        shell.payload.update(ratings=[{"caption": "继续", "rating": rating}], save=None)
        continue_after_rating(runtime)

    def open_feedback_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        target_id = str(params.get("target_id") or (state.session.question or {}).get("target_id") or "")
        item = runtime.learning_store.get_item(target_id) if target_id else None
        if item is None:
            shell.toast("未找到条目详情。")
            return
        related = []
        for rid in item.get("related_ids") or ():
            rel = runtime.learning_store.get_item(rid)
            if rel:
                related.append({"id": rel["id"], "title": rel.get("title", rid), "gloss": rel.get("gloss", "")})
        shell.navigate(
            runtime,
            "learning_feedback_detail",
            item.get("title") or "讲解详情",
            {"item": _serialize_lesson_item(runtime, item), "related": related},
            view_key=("learning_feedback_detail", item["id"]),
        )

    def _check_draft_flush(runtime: WebRuntime, kind: str, data: dict[str, Any]) -> bool:
        if kind == "course_answer" and state.session.question is not None:
            q = state.session.question
            # A navigation may retry an autosave after opening another course question.
            if any(value not in (None, q["id"])
                   for value in (data.get("question_id"), shell.payload.get("question_id"))):
                return True
            if _is_reorder(q):
                return True  # Reorder edits already save the exact selected indices.
            if multi_cloze.is_cloze_question(q):
                if "cloze_values" not in data:
                    return True  # Older generic autosaves carry no editable gap state.
                new_state = _cloze_draft(q, state.session.state, data["cloze_values"])
            else:
                new_state = {**state.session.state, "answer": str(data.get("answer") or "")}
            saved = _course_answering(runtime).save_draft(q["id"], new_state)
            if saved is not None and saved.get("status") not in (None, "pending"):
                return True
            state.session = replace(state.session, state=new_state, answer=new_state["answer"])
            if multi_cloze.is_cloze_question(q) and "cloze_values" in shell.payload:
                shell.payload["cloze_values"] = _cloze_values(q, new_state)
            # Bootstrap after a browser reload reads the current page snapshot.
            if shell.payload.get("question_id") == q["id"] and "answer" in shell.payload:
                shell.payload["answer"] = new_state["answer"]
            return True
        return True

    shell.set_draft_flusher(_check_draft_flush)
    shell.register_action("continue.run", continue_dispatch)
    shell.register_action("course.start_practice", start_practice_from_intro)
    shell.register_action("course.choose_card", choose_card)
    shell.register_action("course.answer_quiz", answer_quiz)
    shell.register_action("course.finish_quiz", finish_quiz)
    shell.register_action("course.submit", submit_answer)
    shell.register_action("course.reveal", lambda rt, _p: submit_answer(rt, {"revealed": True}))
    shell.register_action("course.decline_probe", decline_probe)
    shell.register_action("course.audio_played", mark_audio_played)
    shell.register_action("course.word_block", edit_word_block)
    shell.register_action("course.pitch_edit", edit_pitch)
    shell.register_action("course.toggle_chinese_hint", toggle_chinese_hint)
    shell.register_action("course.toggle_rule_hint", toggle_rule_hint)
    shell.register_action("course.skip_unavailable", skip_unavailable)
    shell.register_action("course.rate", rate_feedback)
    shell.register_action("course.open_detail", open_feedback_detail)
    shell.register_action("course.retry_wait", continue_dispatch)
    # Silence unused import warning for grade_learning_answer if needed in future quiz hooks
    _ = grade_learning_answer
