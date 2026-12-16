"""Pure display/formatting helpers for AI tutoring (design 13, S7.4)."""
from __future__ import annotations

from copy import deepcopy

from ..answer_result_ui import answer_text, cloze_practice_hint, known_wrong_note, shown_answer, shown_explanation
from .model import (
    TutorBackgroundGlossModel,
    TutorCenterModel,
    TutorChatModel,
    TutorFeedbackModel,
    TutorLoadingModel,
    TutorMessageModel,
    TutorReorderModel,
    TutorReorderOption,
    TutorWaitModel,
)


def split_tutor_history(messages):
    """Keep the newest user/assistant turn visible, with at most eight messages."""
    messages = messages[-8:]
    if not messages:
        return [], []
    count = 1
    if len(messages) > 1 and messages[-1]["role"] == "assistant" and messages[-2]["role"] == "user":
        user, assistant = messages[-2:]
        user_turn, assistant_turn = user.get("turn_id", ""), assistant.get("turn_id", "")
        same_turn = (
            not user_turn
            and not assistant_turn
            or user_turn.endswith(":user")
            and assistant_turn.endswith(":assistant")
            and user_turn[:-5] == assistant_turn[:-10]
        )
        if same_turn and user.get("target_id") == assistant.get("target_id"):
            count = 2
    return messages[-count:], messages[:-count]


def tutor_message_targets(message) -> set[str]:
    return {
        identity
        for identity in [message.get("target_id"), *message.get("related_target_ids", [])]
        if identity
    }


def recall_description(history):
    if not history.delayed:
        return "还没有间隔两天以上的复测。" if history.observations >= 2 else ""
    correct = history.delayed - history.forgotten
    period = "近半年" if history.observations < 96 else "近半年最近 96 次作答中"
    text = f"{period}，答对后隔至少两天再测，{history.delayed} 次中答对 {correct} 次。"
    if history.consecutive_retained >= 2 and history.forgotten:
        return text + "最近两次隔天复测都答对了。"
    if history.forgotten >= 2 and not history.consecutive_retained:
        return text + "下次可以隔几天再试。"
    return text


def review_description(review, label):
    outcomes = review.outcomes
    pending = "（含本次待保存）" if review.pending_id else ""
    count = f"{label} · 近 14 天内，最近 {len(outcomes)} 次独立作答中错了 {outcomes.count('incorrect')} 次{pending}。"
    if not outcomes:
        return f"{label} · 近 14 天还没有可用的独立作答，暂不建议加强。"
    if review.status == "improving":
        return count + "最近两次都答对了，暂不建议加强。"
    if review.status == "repeat":
        return count + "建议接下来 3 天优先复习这一项。"
    return count + "证据还不足，暂不建议加强。"


def build_center_model(state: dict) -> TutorCenterModel:
    pending = any(row["status"] == "pending" for row in state["entries"])
    return TutorCenterModel(
        primary_caption="继续针对性练习" if pending else "开始针对性练习",
        show_resume_chat=bool(state.get("chat_draft") or state.get("chat_context")),
    )


def build_wait_model(context: dict) -> TutorWaitModel:
    when = context.get("wait_until")
    message = (
        "这一项刚看过答案，先休息或学习其他内容，稍后再独立检验。"
        if when
        else "当前题型没有可用题目；原题和草稿已保留。"
    )
    return TutorWaitModel(message=message)


def build_background_gloss_model(glosses, known_ids) -> TutorBackgroundGlossModel | None:
    visible = [hint for hint in glosses if hint.get("target_id") not in known_ids]
    if not visible:
        return None
    parts, ranges, offset = [], [], 0
    for surface, meaning in dict.fromkeys((hint["surface"], hint["meaning"]) for hint in visible):
        part = surface + "：" + meaning
        parts.append(part)
        ranges.append((offset, offset + len(surface)))
        offset += len(part) + 3
    return TutorBackgroundGlossModel(text=" · ".join(parts), study_ranges=tuple(ranges))


def build_reorder_model(choices, used, labels: dict, *, fixed=None, remaining=None, prompt=None,
                        undo_notice="") -> TutorReorderModel:
    used_list = list(used)
    submit_text = "".join(choices[index] for index in used_list)
    composed = "".join(labels.get(choices[index], choices[index]) for index in used_list)
    options = tuple(
        TutorReorderOption(
            index=index,
            caption=labels.get(choice, choice),
            enabled=index not in used_list,
        )
        for index, choice in enumerate(choices)
        if index != fixed
    )
    return TutorReorderModel(
        composed_text=prompt or composed or "按顺序点选词块",
        has_used=any(index != fixed for index in used_list),
        options=options,
        submit_text=submit_text,
        remaining=remaining,
        undo_notice=undo_notice,
    )


def build_feedback_model(
    question: dict,
    result: dict,
    *,
    has_answer_audio: bool,
    has_near_miss: bool,
    has_detail_item: bool,
    pitch_entered_label: str | None = None,
) -> TutorFeedbackModel:
    entered = result.get("answered_text", "")
    wrong_answer_line = None
    if not result.get("correct") and entered and entered != question["answer"] and not has_near_miss:
        shown = pitch_entered_label if pitch_entered_label is not None else shown_answer(question, entered)
        wrong_answer_line = "我的回答：" + shown

    note = known_wrong_note(question, result)
    known_wrong_text = shown_explanation(question, note) if note else None

    explanation = str(result.get("explanation") or question.get("feedback") or "").strip()
    explanation_text = (
        shown_explanation(question, explanation)
        if explanation and explanation != answer_text(question).strip()
        else None
    )
    return TutorFeedbackModel(
        result=result,
        has_answer_audio=has_answer_audio,
        wrong_answer_line=wrong_answer_line,
        known_wrong_text=known_wrong_text,
        explanation_text=explanation_text,
        has_detail_item=has_detail_item,
        practice_hint=cloze_practice_hint(question, result),
    )


def build_message_models(messages, origin: dict) -> tuple[TutorMessageModel, ...]:
    return tuple(
        TutorMessageModel(
            text=message["text"],
            is_assistant=message["role"] == "assistant",
            feedback_fragment={
                "kind": "tutor_message",
                "message": deepcopy(message),
                "origin": deepcopy(origin),
            },
        )
        for message in messages
    )


def assistant_exposed_targets(messages) -> set[str]:
    return {
        target
        for message in messages
        if message["role"] == "assistant"
        for target in tutor_message_targets(message)
    }


def build_chat_model(
    *,
    state: dict,
    origin: dict,
    row: dict | None,
    latest_messages,
    has_previous_history: bool,
    memory_notice: str,
) -> TutorChatModel:
    models = build_message_models(latest_messages, origin)
    empty_hint = None
    if not models:
        empty_hint = (
            "可以直接提问；答题中求助后会保留提示记录。"
            if row and not row.get("result")
            else "结合你已学的内容提问。"
        )
    finished = bool(origin.get("source") == "tutor" and row and row["status"] == "completed")
    return TutorChatModel(
        initial_draft=state.get("chat_draft", ""),
        initial_status=memory_notice or "",
        finished=finished,
        show_diagnostic_button=origin.get("source") == "general",
        latest_messages=models,
        empty_history_hint=empty_hint,
        back_caption="返回题目" if origin.get("question_id") else "返回练习",
        has_previous_history=has_previous_history,
    )


def build_loading_model(intent: str) -> TutorLoadingModel:
    return TutorLoadingModel(
        title="针对性练习" if intent == "next" else "问 AI",
        status_text="正在准备下一步…" if intent == "next" else "正在回应你的问题…",
        show_local_button=intent == "next",
    )


def should_request_model(context: dict, state: dict, *, force_ai: bool = False) -> tuple[bool, bool, bool]:
    """Return (needs_model, correction, native_routes) for continue_tutor."""
    completed = [row for row in state["entries"] if row["status"] == "completed"]
    completed_count = state.get("completed_count", len(completed))
    correction = bool(context.get("correction_row_id"))
    native_routes = any(c.get("native_lane") for c in context.get("candidates", []))
    needs_model = (
        force_ai
        or correction
        or bool(completed_count and completed_count % 3 == 0)
        or not context.get("candidates")
        or native_routes
    )
    if context.get("harness", {}).get("mode") == "independent_check" and not correction:
        needs_model = False
    return needs_model, correction, native_routes


def collect_exposed_targets(response: dict, context: dict, origin: dict, target_id: str) -> set[str]:
    exposed = {
        target_id,
        origin.get("target_id"),
        response.get("target_id"),
        (context.get("target") or {}).get("id"),
        (context.get("question") or {}).get("target_id"),
    }
    learner = context.get("learner_context") or {}
    sent_facts = {fact["id"] for fact in learner.get("facts", [])}
    exposed.update(
        match["target_id"]
        for match in learner.get("retrieval", [])
        if match.get("source") == "saved_learning_content" and match.get("target_id") in sent_facts
    )
    return exposed - {None, ""}
