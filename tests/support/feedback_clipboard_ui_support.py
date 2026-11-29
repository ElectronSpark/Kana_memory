"""Shared feedback clipboard ui fixtures and assertions; no collected scenarios."""
from support import feedback_view_support as _fv


def clipboard(app):
    control = _fv.export_controls(app)["format"]
    control.value = "复制到剪贴板"
    control.on_change(control)
