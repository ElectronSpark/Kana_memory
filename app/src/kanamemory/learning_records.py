"""Ability-level learning records, using the app's native wrapping widgets."""
from __future__ import annotations

from . import records_runtime as _rt
from .records.model import ABILITY_LABELS, PAGE_SIZE, RATING_LABELS, STAGE_LABELS
from .records.service import learning_records_snapshot
from .records.ui import pages as _pages

__all__ = [
    "ABILITY_LABELS",
    "PAGE_SIZE",
    "RATING_LABELS",
    "STAGE_LABELS",
    "build_learning_records",
    "learning_records_snapshot",
]


def _ui():
    from . import ui_components as kit
    return kit


def native_records(app, host):
    """Build controls directly from the same paginated snapshot as the desktop panel."""
    from functools import partial
    from .native_study_pages import StudyPage, caption, compact, row, section
    from .native_ui import refresh
    panel = object()
    _rt.bind_panel(app, panel)
    model = None
    expanded = False

    def load(offset):
        nonlocal model, expanded
        offset, model = _rt.service(app).load_page(offset=offset)
        _rt.set_offset(app, offset)
        expanded = False

    def move(source, offset):
        if source is model and _rt.is_active(app, panel):
            load(offset)
            refresh(app)

    def change(source, unit):
        if source is model and _rt.is_active(app, panel):
            _rt.service(app).set_suspended(unit.content_id, unit.ability, unit.pause_action)
            move(source, _rt.offset(app))

    def toggle(source):
        nonlocal expanded
        if source is model and _rt.is_active(app, panel):
            show_history = not expanded
            load(_rt.offset(app))
            expanded = show_history and bool(model.observations)
            refresh(app)

    def render():
        if host.children:
            return None
        page = StudyPage()
        parts = [caption(model.summary_line, "body")]
        if model.observations:
            parts.append(page.button("records.history", "未评级作答 · 最近记录",
                                     partial(toggle, model), selected=expanded))
            if expanded:
                parts.append(caption("已保存作答，未选择复习评分；不自动修改到期时间。"))
                for entry in model.observations:
                    parts.append(section(entry.title, caption(entry.answered_text, "body"), caption(entry.at_text)))
        if model.empty_text is not None:
            parts.append(caption(model.empty_text))
        for i, item in enumerate(model.items):
            lines = [caption(item.subtitle)]
            if item.unavailable_note:
                lines.append(caption(item.unavailable_note))
            for j, unit in enumerate(item.units):
                action = page.button(f"records.{i}.{j}", unit.action_label, partial(change, model, unit),
                                     description=f"{unit.action_label}，{item.title}，{unit.title_line}")
                lines.append(compact(caption(unit.title_line, "title"), action))
                lines.extend(caption(line) for line in (unit.schedule_line, unit.latest_rating_line) if line)
            parts.append(section(item.title, *lines))
        if (pager := model.pagination) is not None:
            parts.extend([caption(pager.range_text), row(
                page.button("records.previous", "上一页", partial(move, model, pager.previous_offset),
                            enabled=pager.has_previous),
                page.button("records.next", "下一页", partial(move, model, pager.next_offset),
                            enabled=pager.has_next))])
        return page.page(parts)

    def mount():
        if not host.children:
            host.add(build_learning_records(app))

    load(_rt.offset(app))
    render.mount_compat = mount
    return render


def build_learning_records(app):
    """Return a live Box; host it on the `learning_records` application page."""
    kit = _ui()
    panel = _pages.create_records_panel(ui=kit)
    _rt.bind_panel(app, panel)

    def active():
        return _rt.is_active(app, panel)

    def change(content_id, ability, paused):
        if not active():
            return
        _rt.service(app).set_suspended(content_id, ability, paused)
        render()

    def move(offset):
        if not active():
            return
        _rt.set_offset(app, offset)
        render()

    def render():
        clamped_offset, model = _rt.service(app).load_page(offset=_rt.offset(app))
        _rt.set_offset(app, clamped_offset)
        _pages.render_records_panel(
            panel,
            model,
            is_active=active,
            on_toggle_ability=change,
            on_move=move,
            ui=kit,
        )

    render()
    return panel
