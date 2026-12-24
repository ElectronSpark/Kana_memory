"""C4 pure page builder for kana and word-spelling feedback (design 13, S6.3).

Draws strictly from KanaFeedbackModel plus injected comparison/rule/practice
widgets and callbacks. No app, no store, no service imports.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

import kanamemory.ui_components as u
from kanamemory.answer_feedback import build_answer_feedback

from ..display import KanaFeedbackModel


def answer_heading(heading, *, audio_text: str, audio_caption: str = "", on_speak: Callable[[], object]):
    """Wrap the verdict heading with one answer-only speaker when audio_text is present."""
    if not audio_text:
        return heading
    lines = [heading]
    if audio_caption:
        lines.append(u.label(audio_caption, size=12, color=u.MUTED, margin_bottom=0))
    description = "朗读正确答案" + (" · " + audio_caption if audio_caption else "")
    return u.row(u.col(*lines, flex=1), u.speaker_button(lambda w, **kw: on_speak(), description), align_items="start")


def feedback_page(
    model: KanaFeedbackModel,
    *,
    comparison,
    rule_widgets: Iterable = (),
    practice_rows: Iterable = (),
    on_speak: Callable[[], object],
    on_rate: Callable[[int | None], object],
) -> list:
    """Build the widget list for the kana or word-spelling feedback screen."""
    # Lookup and exposure also set the assisted flag. Only a result with
    # no submitted text shows the answer in place of the learner's attempt.
    info = model.feedback_info
    if model.assisted and not model.answered_text.strip():
        info = {**info, "revealed": True}
    heading = answer_heading(
        build_answer_feedback(info, reference=model.expected_answer),
        audio_text=model.audio_text,
        audio_caption=model.audio_caption,
        on_speak=on_speak,
    )
    children = [heading, comparison]
    if model.mismatch_note:
        children.append(u.label(model.mismatch_note, size=13, color=u.MUTED))
    for note in model.notes:
        children.append(u.label(note, size=12, color=u.MUTED))
    children.extend(rule_widgets)
    rows = list(practice_rows)
    if rows:
        return [*children, *u.answer_space(), *rows]
    actions = []
    grid = u.current_platform == "android" and tuple(a.rating for a in model.actions) == (1, 2, 3, 4)
    for action in model.actions:
        button = u.button(
            action.label,
            lambda w, r=action.rating, **kw: on_rate(r),
            primary=action.primary,
            **(u.rating_style(action.rating) if grid else {}),
        )
        button.enabled = action.enabled
        actions.append(button)
    if u.current_platform == "android" and actions:
        if grid:
            actions = u.rating_rows(*actions)
        return [*children, *u.answer_space(), u.answer_dock(*actions)]
    return [*children, *actions]
