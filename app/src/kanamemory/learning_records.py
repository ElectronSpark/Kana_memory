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
