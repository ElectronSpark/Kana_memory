"""设为重点 / 暂不复习 on the page of a route, stage, unit, section or content library (design 12 UI6, H6, H9).

Input: display.FocusButtonModel (or None: no controls) and callbacks;
output: widgets. While the page's object is the focus scope the model's
lines say so and the button cancels it; otherwise the button sets it.
When pause state and callbacks are supplied, a companion 暂不复习 / 恢复复习
button stands beside it in one row so both buttons receive explicit width
on Android. The callbacks change nothing here: the wiring maps them to the
focus and review-filter services.
"""
from __future__ import annotations

from collections.abc import Callable

import kanamemory.ui_components as u
from ..display import FocusButtonModel
from ..model import FocusScope


def focus_button(model: FocusButtonModel | None, *, on_set: Callable[[FocusScope], object],
                 on_cancel: Callable[[], object],
                 on_pause: Callable[[FocusScope], object] | None = None,
                 on_restore: Callable[[FocusScope], object] | None = None) -> list:
    """The status lines (when focused or paused) and compact action button(s)."""
    if model is None:
        return []
    lines = [u.label(line, size=13, color=u.GREEN if index == 0 else u.MUTED)
             for index, line in enumerate(model.lines)]
    lines.extend(u.label(line, size=13, color=u.MUTED) for line in model.pause_lines)
    focus_action = (lambda widget: on_cancel()) if model.current else (lambda widget: on_set(model.scope))
    show_pause = (
        model.paused is not None
        and model.pause_caption is not None
        and (model.paused or model.can_pause)
        and ((on_restore is not None) if model.paused else (on_pause is not None))
    )
    if model.caption and show_pause:
        pause_action = ((lambda widget: on_restore(model.scope)) if model.paused
                        else (lambda widget: on_pause(model.scope)))
        row = u.row(
            u.button(model.caption, focus_action, compact=True, multiline=True, flex=1, margin_right=8),
            u.button(model.pause_caption, pause_action, compact=True, multiline=True, flex=1),
        )
        return [*lines, row]
    if show_pause:
        pause_action = ((lambda widget: on_restore(model.scope)) if model.paused
                        else (lambda widget: on_pause(model.scope)))
        return [*lines, u.button(model.pause_caption, pause_action, compact=True, multiline=True)]
    if model.caption:
        return [*lines, u.button(model.caption, focus_action, compact=True, multiline=True)]
    return lines
