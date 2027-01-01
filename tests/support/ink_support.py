"""Test accessor for handwriting / ink canvas bindings and runtime state (Design 13 S7.8c)."""
from __future__ import annotations

from dataclasses import replace

from kanamemory import ink_runtime as _rt
from kanamemory.kana_practice.model import InkPageBinding


def ink_page(app):
    return _rt.peek_page(app)


def free_ink(app) -> bool:
    return _rt.is_free_ink(app)


def set_free_ink(app, value: bool) -> None:
    page = _rt.peek_page(app)
    if page is not None:
        _rt.bind_page(app, replace(page, free_ink=bool(value)))
    else:
        app.free_ink = bool(value)


def strokes(app):
    return _rt.strokes(app)


def set_strokes(app, value) -> None:
    page = _rt.peek_page(app)
    if page is not None:
        _rt.bind_page(app, replace(page, strokes=list(value)))
    else:
        app.strokes = list(value)


def ink_width(app) -> int:
    return _rt.ink_dimensions(app)[0]


def ink_height(app) -> int:
    return _rt.ink_dimensions(app)[1]


def set_ink_dimensions(app, width: int, height: int) -> None:
    page = _rt.peek_page(app)
    if page is not None:
        _rt.bind_page(app, replace(page, ink_width=width, ink_height=height))
    else:
        app.ink_width, app.ink_height = width, height


def ink_view_width(app) -> float:
    return _rt.view_dimensions(app)[0]


def ink_view_height(app) -> float:
    return _rt.view_dimensions(app)[1]


def set_view_dimensions(app, width: float, height: float) -> None:
    page = _rt.peek_page(app)
    if page is not None:
        _rt.bind_page(app, replace(page, view_width=width, view_height=height))
    else:
        app._ink_view_width, app._ink_view_height = width, height


def canvas(app):
    return _rt.canvas(app)


def ink_result_box(app):
    return _rt.result_box(app)


def ink_status_label(app):
    return _rt.status_label(app)


def recognize_button(app):
    return _rt.recognize_button(app)


def ink_model_panel(app):
    return _rt.model_panel(app)


def ink_busy(app) -> bool:
    return _rt.is_busy(app)


def set_ink_busy(app, value: bool) -> None:
    _rt.set_busy(app, value)


def ink_revision(app) -> int:
    return _rt.revision(app)


def set_ink_revision(app, value: int) -> None:
    _rt.state(app).revision = value


def active_stroke(app):
    return _rt.active_stroke(app)


def set_active_stroke(app, value) -> None:
    _rt.set_active_stroke(app, value)


def paint_handle(app):
    return _rt.paint_handle(app)


def set_paint_handle(app, value) -> None:
    _rt.state(app).paint_handle = value


def ink_event_offset(app) -> int:
    rt = _rt.peek_state(app)
    if rt is not None:
        return rt.event_offset
    return int(getattr(app, "_ink_event_offset", 0))


def ink_renderer(app):
    rt = _rt.peek_state(app)
    if rt is not None:
        return rt.renderer
    return getattr(app, "_ink_renderer", None)


def set_ink_renderer(app, value) -> None:
    _rt.state(app).renderer = value


def init_ink_page(
    app,
    *,
    free_ink: bool = False,
    strokes=None,
    ink_width: int = 360,
    ink_height: int = 210,
    view_width: float | None = None,
    view_height: float | None = None,
    canvas=None,
    result_box=None,
    status_label=None,
    recognize_button=None,
    model_panel=None,
) -> InkPageBinding:
    binding = InkPageBinding(
        free_ink=free_ink,
        strokes=[] if strokes is None else list(strokes),
        ink_width=ink_width,
        ink_height=ink_height,
        view_width=ink_width if view_width is None else view_width,
        view_height=ink_height if view_height is None else view_height,
        canvas=canvas,
        result_box=result_box,
        status_label=status_label,
        recognize_button=recognize_button,
        model_panel=model_panel,
    )
    _rt.bind_page(app, binding)
    return binding
