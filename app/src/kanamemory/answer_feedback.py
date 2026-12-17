"""Presentation-only answer signals shared by every practice lane."""
from __future__ import annotations


def feedback_state(result: dict) -> str:
    """Describe this attempt, without inferring mastery or changing scheduling."""
    outcome = result.get("diagnostic_outcome") or result.get("outcome")
    if outcome and outcome not in {"correct", "incorrect", "revealed"}:
        return "ungraded"
    if outcome == "revealed" or result.get("revealed") or result.get("assisted"):
        return "assisted"
    if outcome == "correct" or result.get("correct") is True:
        return "correct"
    if outcome == "incorrect" or result.get("correct") is False:
        return "incorrect"
    return "ungraded"


# The shape and accessible name carry the meaning independently of colour.
SIGNALS = {
    "correct": ("✓", "#176B3A", "#E1F3E6", "回答正确", ""),
    "incorrect": ("×", "#B3261E", "#FCE6E4", "回答错误", ""),
    "assisted": ("↪", "#865800", "#FFF1CF", "已使用提示或查看答案", "已用提示"),
    "ungraded": ("…", "#52616B", "#E8EDF0", "本题未评分", "未评分"),
}


def build_answer_feedback(result: dict, *, structure_error=None, distinguish_reveal=False):
    from . import ui_components as u

    state = feedback_state(result)
    # A proven arrangement error is visible even when its cause cannot be
    # attributed to the target word's memory. The frozen result stays unknown.
    from .word_blocks import SENTENCE_END_ERROR
    structure_error = (structure_error == SENTENCE_END_ERROR and state == "ungraded"
                       and not result.get("assisted") and not result.get("revealed"))
    if structure_error:
        state = "incorrect"
    symbol, foreground, background, accessible_name, caption = SIGNALS[state]
    if distinguish_reveal and state == "assisted":
        if result.get("outcome") == "revealed" or result.get("revealed") is True:
            caption = "已显示答案"
        accessible_name = caption
    if structure_error:
        caption = "语序有误"
    # A kana spelling can be wrong even when it represents the same sound.
    # This short distinction belongs in the existing signal, not a second
    # large explanation competing with the review controls.
    if not result.get("assisted") and not result.get("revealed"):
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
        if caption and caption != accessible_name:
            accessible_name = accessible_name + "，" + caption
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
        u.mark_native_answer(signal, verdict=(state, symbol, caption, accessible_name))
        icon._impl.native.setContentDescription(accessible_name)
        icon._impl.native.setAccessibilityLiveRegion(1)
    return signal
