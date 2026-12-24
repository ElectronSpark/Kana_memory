"""Presentation-only answer signals shared by every practice lane."""
from __future__ import annotations


def _outcome(result):
    # Initial placement can carry a local judgement alongside an unsettled
    # schedule. A skipped attempt has no judgement, even in a restored view.
    if result.get("outcome") == "skipped":
        return "skipped"
    return result.get("diagnostic_outcome") or result.get("outcome")


def feedback_state(result: dict) -> str:
    """Describe this attempt, without inferring mastery or changing scheduling."""
    outcome = _outcome(result)
    if outcome and outcome not in {"correct", "incorrect", "revealed"}:
        return "ungraded"
    if outcome == "revealed" or result.get("revealed") or result.get("assisted"):
        return "assisted"
    # Only legacy result models omit the explicit outcome.
    if outcome:
        return outcome
    if result.get("correct") is True:
        return "correct"
    if result.get("correct") is False:
        return "incorrect"
    return "ungraded"


# The shape and accessible name carry the meaning independently of colour.
SIGNALS = {
    "correct": ("✓", "#176B3A", "#E1F3E6", "回答正确", ""),
    "incorrect": ("×", "#B3261E", "#FCE6E4", "回答错误", ""),
    "assisted": ("↪", "#865800", "#FFF1CF", "已使用提示或查看答案", "已用提示"),
    "ungraded": ("…", "#52616B", "#E8EDF0", "本题未评分", "未评分"),
}


def drill_outcome(value):
    """Map form, number and auxiliary drill results without changing the stored grade."""
    return {"correct": "correct", "unknown": "revealed", "skip": "skipped",
            "wrong": "incorrect", "stem": "incorrect"}.get(value, "ungraded")


def drill_feedback(value):
    return build_answer_feedback({"outcome": drill_outcome(value)}, distinguish_reveal=True)


def drill_progress(values):
    codes = {"correct": "c", "incorrect": "x", "revealed": "r", "skipped": "s", "ungraded": "u"}
    return "".join(codes[drill_outcome(value)] for value in values) + "p"


def build_answer_feedback(result: dict, *, structure_error=None, distinguish_reveal=True, reference="", review_allowed=True):
    from . import ui_components as u

    state = feedback_state(result)
    outcome = _outcome(result)
    # A proven arrangement error is visible even when its cause cannot be
    # attributed to the target word's memory. The frozen result stays unknown.
    from .word_blocks import SENTENCE_END_ERROR
    structure_error = (structure_error == SENTENCE_END_ERROR and state == "ungraded"
                       and outcome != "skipped"
                       and not result.get("assisted") and not result.get("revealed"))
    symbol, foreground, background, accessible_name, caption = SIGNALS[state]
    if distinguish_reveal and state == "assisted":
        if outcome == "revealed" or result.get("revealed") is True:
            caption = "已显示答案"
        accessible_name = caption
    if outcome == "skipped":
        caption = accessible_name = "已跳过 · 未评分"
    elif structure_error:
        caption = accessible_name = "语序有误 · 本次未评分"
    elif state == "ungraded" and result.get("unresolved_reason") == "accepted_unscored":
        caption = accessible_name = "答法可接受 · 本次未评分"
    elif not result.get("assisted") and not result.get("revealed"):
        # Distinguish a spelling mistake from a reading mistake in the same signal.
        if state in {"incorrect", "ungraded"}:
            caption = {"spelling": "写法有误 · 读音相同", "reading": "读音不符",
                       "mixed": "写法与读音有误"}.get(result.get("error_category"), caption)
        elif state == "correct":
            if result.get("accepted_alternative") or result.get("accepted_spelling"):
                caption = "允许的写法"
            elif result.get("accepted_homophone"):
                caption = "同音答案可接受"
        presentation = result.get("presentation")
        if (state in {"correct", "incorrect"} and isinstance(presentation, dict)
                and presentation.get("translation_opened") is True):
            caption = (caption + " · " if caption else "") + "已展开中文提示"
        if caption and caption not in accessible_name:
            accessible_name = accessible_name + "，" + caption
            if state == "ungraded":
                # A specific observation is not a negative grade. Keep the
                # uncertainty visible as well as present in the spoken name.
                caption = "未评分 · " + caption
    icon = u.label(symbol, size=30, color=foreground, bold=True,
                   text_align="center", margin_bottom=0,
                   **({"width": 52 * u.font_scale()} if caption else {"flex": 1}))
    children = [icon]
    if caption:
        children.append(u.label(caption, size=13, color=foreground, flex=1, margin_bottom=0))
    signal = u.row(*children, align_items="center", background_color=background,
                   padding=4, margin_bottom=4)
    signal._feedback_fragment = {"kind": "answer_feedback", "state": state}
    if structure_error:
        signal._feedback_fragment["structure_error"] = SENTENCE_END_ERROR
    if u.current_platform == "android":
        # Keep the full verdict when the native host replaces the Toga row.
        # The icon alone would lose both the caption and the colour cue.
        u.mark_native_answer(signal, verdict=(state, symbol, caption, accessible_name),
                             reference=reference, review_allowed=review_allowed)
        icon._impl.native.setContentDescription(accessible_name)
        icon._impl.native.setAccessibilityLiveRegion(1)
    return signal
