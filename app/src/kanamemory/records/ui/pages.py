"""Pure widget builders for ability-level learning records (Design 13 C4, S7.6b)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import kanamemory.ui_components as u

from ..model import RecordsPageModel


def create_records_panel(*, ui: Any = None) -> Any:
    kit = u if ui is None else ui
    return kit.col()


def render_records_panel(
    panel: Any,
    model: RecordsPageModel,
    *,
    is_active: Callable[[], bool],
    on_toggle_ability: Callable[[str, str, bool], Any],
    on_move: Callable[[int], Any],
    ui: Any = None,
) -> None:
    kit = u if ui is None else ui
    drawing = panel._records_drawing = object()

    def current():
        return panel._records_drawing is drawing and is_active()

    panel.clear()
    panel.add(kit.label(model.summary_line, size=15))
    if model.observations:
        history = kit.col()

        def toggle_history(widget: Any = None, **kwargs: Any) -> None:
            if not current():
                return
            if history.children:
                history.clear()
                return
            history.add(kit.label("已保存作答，未选择复习评分；不自动修改到期时间。", size=12, color=kit.MUTED))
            for entry in model.observations:
                history.add(
                    kit.label(entry.title, bold=True),
                    kit.label(entry.answered_text, text_role="study"),
                    kit.label(entry.at_text, size=12, color=kit.MUTED),
                )

        panel.add(kit.button("未评级作答 · 最近记录", toggle_history, compact=True), history)

    if model.empty_text is not None:
        panel.add(kit.label(model.empty_text, color=kit.MUTED))
        return

    narrow = getattr(kit, "narrow_controls", lambda: False)()
    for item in model.items:
        panel.add(
            kit.label(item.title, size=20, bold=True, color=kit.GREEN),
            kit.label(item.subtitle, size=12, color=kit.MUTED),
        )
        if item.unavailable_note:
            panel.add(kit.label(item.unavailable_note, size=12, color=kit.MUTED))
        for unit in item.units:
            title = kit.label(unit.title_line, bold=True, **({} if narrow else {"flex": 1}))
            action = kit.button(
                unit.action_label,
                lambda _w, cid=unit.content_id, ab=unit.ability, p=unit.pause_action:
                    current() and on_toggle_ability(cid, ab, p),
                compact=True, multiline=True, **({} if narrow else {"width": 72}),
            )
            u.describe_android(action, f"{unit.action_label}，{item.title}，{unit.title_line}")
            if not narrow:
                panel.add(kit.row(title, action))
            else:
                panel.add(title)
            if unit.schedule_line:
                panel.add(kit.label(unit.schedule_line, size=13, color=kit.MUTED))
            if unit.latest_rating_line:
                panel.add(kit.label(unit.latest_rating_line, size=13, color=kit.MUTED))
            if narrow:
                panel.add(action)

    if model.pagination is not None:
        pag = model.pagination
        previous = kit.button("上一页", lambda _w: current() and on_move(pag.previous_offset), compact=True, flex=1)
        following = kit.button("下一页", lambda _w: current() and on_move(pag.next_offset), compact=True, flex=1)
        previous.enabled, following.enabled = pag.has_previous, pag.has_next
        panel.add(
            kit.label(pag.range_text, size=12, color=kit.MUTED),
            kit.row(previous, following),
        )
