"""Shell runtime coordinator for handwriting / ink canvas pages and strokes.

Imports neither Toga nor ui_components nor app; page modules are imported at
call time. Read-only peek_* helpers never lazily attach attributes onto bare
mock/SimpleNamespace objects, and seamlessly support legacy SimpleNamespace
attributes when no InkPageBinding was created via show_ink_page.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import time
from typing import Any

from .ink_candidates import ink_candidate_kind, practice_ink_candidates
from .ink_renderer import InkRenderer
from .kana_practice.model import InkPageBinding, InkRuntimeState
from .presentation import short
from .ui_theme import GREEN

INK_PAGES = frozenset({"free_ink", "ink_question"})


def _error_message(exc: Exception) -> str:
    message = str(exc).splitlines()[0] if str(exc) else "操作未能完成，请重试。"
    return short(message, 180)


def peek_page(app: Any) -> InkPageBinding | None:
    binding = getattr(app, "_ink_page", None)
    return binding if isinstance(binding, InkPageBinding) else None


def bind_page(app: Any, binding: InkPageBinding) -> None:
    app._ink_clear_undo = None
    app._ink_page = binding


def peek_state(app: Any) -> InkRuntimeState | None:
    return getattr(app, "_ink_runtime", None)


def state(app: Any) -> InkRuntimeState:
    current = peek_state(app)
    if current is None:
        current = InkRuntimeState(
            busy=bool(getattr(app, "_ink_busy", False)),
            revision=int(getattr(app, "_ink_revision", 0)),
            active_stroke=getattr(app, "_active_stroke", None),
            paint_handle=getattr(app, "_paint_handle", None),
            event_offset=int(getattr(app, "_ink_event_offset", 0)),
            renderer=getattr(app, "_ink_renderer", None),
        )
        app._ink_runtime = current
    return current


def init_startup_state(app: Any) -> None:
    app._ink_runtime = InkRuntimeState()


# --- State accessors with SimpleNamespace fallback ---


def is_busy(app: Any) -> bool:
    rt = peek_state(app)
    if rt is not None:
        return rt.busy
    return bool(getattr(app, "_ink_busy", False))


def set_busy(app: Any, value: bool) -> None:
    state(app).busy = bool(value)


def revision(app: Any) -> int:
    rt = peek_state(app)
    if rt is not None:
        return rt.revision
    return int(getattr(app, "_ink_revision", 0))


def bump_revision(app: Any) -> int:
    rt = state(app)
    rt.revision += 1
    return rt.revision


def active_stroke(app: Any) -> Any:
    rt = peek_state(app)
    if rt is not None:
        return rt.active_stroke
    return getattr(app, "_active_stroke", None)


def set_active_stroke(app: Any, stroke: Any) -> None:
    state(app).active_stroke = stroke


def clear_active_stroke(app: Any) -> None:
    rt = peek_state(app)
    if rt is not None:
        rt.active_stroke = None
    elif hasattr(app, "_active_stroke"):
        app._active_stroke = None


def paint_handle(app: Any) -> Any:
    rt = peek_state(app)
    if rt is not None:
        return rt.paint_handle
    return getattr(app, "_paint_handle", None)


def cancel_paint(app: Any) -> None:
    rt = peek_state(app)
    if rt is not None:
        if rt.paint_handle:
            rt.paint_handle.cancel()
            rt.paint_handle = None
        return
    handle = getattr(app, "_paint_handle", None)
    if handle:
        handle.cancel()
        app._paint_handle = None


def strokes(app: Any) -> list[Any]:
    page = peek_page(app)
    if page is not None:
        return page.strokes
    return getattr(app, "strokes", [])


def has_strokes(app: Any) -> bool:
    return peek_page(app) is not None or hasattr(app, "strokes")


def reset_strokes(app: Any) -> None:
    app._ink_clear_undo = None
    page = peek_page(app)
    if page is not None:
        bind_page(app, replace(page, strokes=[]))
    elif hasattr(app, "strokes"):
        app.strokes = []
    clear_active_stroke(app)


def restore_strokes(app: Any, saved_strokes: list[Any], *, ink_width: int = 360, ink_height: int = 210) -> None:
    app._ink_clear_undo = None
    points = [point for stroke in saved_strokes for point in stroke]
    if points:
        offset = int(time.monotonic() * 1000) - 1 - max(point[2] for point in points)
        saved_strokes = [[(x, y, timestamp + offset) for x, y, timestamp in stroke] for stroke in saved_strokes]
    page = peek_page(app)
    if page is not None:
        bind_page(app, replace(page, strokes=saved_strokes, ink_width=ink_width, ink_height=ink_height))
    else:
        app.strokes = saved_strokes
        app.ink_width, app.ink_height = ink_width, ink_height


def ink_dimensions(app: Any) -> tuple[int, int]:
    page = peek_page(app)
    if page is not None:
        return page.ink_width, page.ink_height
    return getattr(app, "ink_width", 360), getattr(app, "ink_height", 210)


def view_dimensions(app: Any) -> tuple[float, float]:
    page = peek_page(app)
    if page is not None:
        return page.view_width, page.view_height
    w, h = ink_dimensions(app)
    return getattr(app, "_ink_view_width", w), getattr(app, "_ink_view_height", h)


def canvas(app: Any) -> Any:
    page = peek_page(app)
    if page is not None:
        return page.canvas
    return getattr(app, "canvas", None)


def result_box(app: Any) -> Any:
    page = peek_page(app)
    if page is not None:
        return page.result_box
    return getattr(app, "ink_result_box", None)


def status_label(app: Any) -> Any:
    page = peek_page(app)
    if page is not None:
        return page.status_label
    return getattr(app, "ink_status_label", None)


def recognize_button(app: Any) -> Any:
    page = peek_page(app)
    if page is not None:
        return page.recognize_button
    return getattr(app, "recognize_button", None)


def model_panel(app: Any) -> Any:
    page = peek_page(app)
    if page is not None:
        return page.model_panel
    return getattr(app, "ink_model_panel", None)


def is_free_ink(app: Any) -> bool:
    page = peek_page(app)
    if page is not None:
        return page.free_ink
    return bool(getattr(app, "free_ink", False))


# --- Page & Drawing Operations ---


def show_ink_page(
    app: Any,
    *,
    free: bool,
    title: str,
    script: str,
    visual_prompt: str | None,
    scroll_page: bool,
    is_android: bool,
    question_notice: Any,
    answer_hint_widget: Any,
) -> Any:
    from .kana_practice.ui import ink_pages

    bump_revision(app)
    set_active_stroke(app, None)
    handles = ink_pages.build_ink_page(
        free=free,
        script=script,
        visual_prompt=visual_prompt,
        scroll_page=scroll_page,
        is_android=is_android,
        model_controls_widget=app.model_controls(compact=True),
        question_notice=question_notice,
        answer_hint_widget=answer_hint_widget,
        on_press=lambda widget, x, y, **kw: app.ink_press(widget, x, y, **kw),
        on_drag=app.ink_drag,
        on_release=lambda widget, x, y, **kw: app.ink_release(widget, x, y, **kw),
        on_resize=app.ink_resize,
        on_play_audio=app.play_question_audio,
        on_undo=app.undo_ink,
        on_clear=app.clear_ink,
        on_recognize=app.recognize_ink,
    )
    bind_page(app, handles.binding)
    if is_android:
        cvs = handles.binding.canvas
        app.platform.bind_ink_touch(cvs, lambda phase, points: app.ink_touch_batch(cvs, phase, points))
    refresh_ink_action(app)
    return handles


def refresh_ink_action(app: Any) -> None:
    btn = recognize_button(app)
    if btn is None:
        return
    from .kana_practice.ui import ink_pages

    ink_pages.apply_ink_action_state(btn, model_state=app.model_state, busy=is_busy(app))
    if getattr(app, "page", None) in INK_PAGES:
        from .native_answer_ui import refresh
        refresh(app)


def ink_resize(app: Any, widget: Any, width: float, height: float) -> None:
    if widget is None or widget is not canvas(app) or not (0 < width < float("inf") and 0 < height < float("inf")):
        return
    page = peek_page(app)
    if page is not None:
        # Geometry changed on the same surface. A page rebind would discard undo.
        app._ink_page = replace(page, view_width=width, view_height=height)
    else:
        if not has_strokes(app):
            app.strokes = []
        app._ink_view_width, app._ink_view_height = width, height
    app._schedule_ink_draw()


def ink_transform(app: Any) -> tuple[float, float, float]:
    ink_w, ink_h = ink_dimensions(app)
    width, height = view_dimensions(app)
    scale = min(width / ink_w, height / ink_h)
    return scale, (width - ink_w * scale) / 2, (height - ink_h * scale) / 2


def ink_point(app: Any, x: float, y: float) -> tuple[float, float]:
    scale, left, top = ink_transform(app)
    return (x - left) / scale, (y - top) / scale


def _invalidate_candidates(app: Any, *, remaining: bool) -> None:
    app._ink_clear_undo = None
    bump_revision(app)
    result_box(app).clear()
    if is_free_ink(app) and (label := status_label(app)) is not None:
        label.text = "请重新识别当前笔迹。" if remaining else "请先在方框中写字。"


def ink_touch_batch(app: Any, widget: Any, phase: str, points: Any) -> None:
    if is_busy(app) or widget is not canvas(app) or app.page not in INK_PAGES:
        return
    rt = state(app)
    ink_w, ink_h = ink_dimensions(app)
    current_strokes = strokes(app)
    if phase == "down":
        rt.active_stroke = None
        if not points:
            return
        x, y = app._ink_point(points[0][0], points[0][1])
        if not (0 <= x <= ink_w and 0 <= y <= ink_h):
            return
        previous = next((s[-1][2] for s in reversed(current_strokes) if s), 0)
        rt.event_offset = max(int(time.monotonic() * 1000), previous + 1) - points[0][2]
        _invalidate_candidates(app, remaining=True)
        rt.active_stroke = []
        current_strokes.append(rt.active_stroke)
    changed = False
    for x, y, timestamp in points:
        if rt.active_stroke is None:
            break
        x, y = app._ink_point(x, y)
        if not (0 <= x <= ink_w and 0 <= y <= ink_h):
            rt.active_stroke = None
            break
        rt.active_stroke.append((float(x), float(y), timestamp + rt.event_offset))
        changed = True
    if changed:
        app._schedule_ink_draw()
    if phase in {"up", "cancel"}:
        rt.active_stroke = None
        app._checkpoint()


def ink_press(app: Any, widget: Any, x: float, y: float) -> None:
    if is_busy(app) or widget is not canvas(app):
        return
    ink_w, ink_h = ink_dimensions(app)
    x, y = app._ink_point(x, y)
    if not (0 <= x <= ink_w and 0 <= y <= ink_h):
        return
    _invalidate_candidates(app, remaining=True)
    stroke = [(float(x), float(y), int(time.monotonic() * 1000))]
    state(app).active_stroke = stroke
    strokes(app).append(stroke)
    app._schedule_ink_draw()


def ink_drag(app: Any, widget: Any, x: float, y: float) -> None:
    rt = state(app)
    if rt.active_stroke is None or is_busy(app) or widget is not canvas(app):
        return
    ink_w, ink_h = ink_dimensions(app)
    x, y = app._ink_point(x, y)
    if not (0 <= x <= ink_w and 0 <= y <= ink_h):
        rt.active_stroke = None
        return
    rt.active_stroke.append((float(x), float(y), int(time.monotonic() * 1000)))
    app._schedule_ink_draw()


def ink_release(app: Any, widget: Any, x: float, y: float) -> None:
    if widget is not canvas(app):
        return
    app.ink_drag(widget, x, y)
    set_active_stroke(app, None)
    app._checkpoint()


def schedule_ink_draw(app: Any) -> None:
    rt = state(app)
    if rt.paint_handle is None:
        rt.paint_handle = app.loop.call_soon(app._redraw_ink)


def redraw_ink(app: Any) -> None:
    rt = state(app)
    rt.paint_handle = None
    cvs = canvas(app)
    if cvs is None or app.page not in INK_PAGES:
        return
    if rt.renderer is None or rt.renderer.canvas is not cvs:
        rt.renderer = InkRenderer(cvs, GREEN)
    ink_w, ink_h = ink_dimensions(app)
    rt.renderer.render(strokes(app), ink_w, ink_h, app._ink_transform())


def clear_ink(app: Any) -> None:
    if is_busy(app):
        return
    current = strokes(app)
    if not current and getattr(app, "_ink_clear_undo", None) is not None:
        return
    saved = deepcopy(current)
    reset_strokes(app)
    _invalidate_candidates(app, remaining=False)
    token = getattr(app, "_page_token", None)
    if saved and token is not None:
        app._ink_clear_undo = (token, app.page, canvas(app), strokes(app), revision(app), saved)
        status_label(app).text = "已清空，可撤销恢复笔迹。"
    else:
        status_label(app).text = "已清空，请重新书写。"
    app._redraw_ink()
    app._checkpoint()


def undo_ink(app: Any) -> None:
    if is_busy(app):
        return
    current = strokes(app)
    cleared = getattr(app, "_ink_clear_undo", None)
    if current:
        current.pop()
    elif cleared is not None:
        token, page, surface, empty, rev, saved = cleared
        if (token == getattr(app, "_page_token", None) and app.page == page
                and canvas(app) is surface and current is empty and revision(app) == rev):
            current.extend(saved)
            status_label(app).text = "已恢复笔迹，请重新识别。"
    set_active_stroke(app, None)
    _invalidate_candidates(app, remaining=bool(current))
    app._redraw_ink()
    app._checkpoint()


async def recognize_ink(app: Any, *, cur_question: Any, refresh_action_fn: Any, wrapped_fn: Any) -> None:
    if is_busy(app):
        return
    status = status_label(app)
    if app.model_state != "ready":
        status.text = "请先完成上方的日语手写模型准备。"
        app.refresh_model_ui()
        return
    current_strokes = strokes(app)
    if not current_strokes:
        status.text = "请先在方框中写字。"
        return
    token = app._page_token
    rev = bump_revision(app)
    snapshot = [list(s) for s in current_strokes]
    set_active_stroke(app, None)
    set_busy(app, True)
    refresh_action_fn()
    status.text = "正在识别笔迹…"
    ink_w, ink_h = ink_dimensions(app)
    free = is_free_ink(app)
    box = result_box(app)
    try:
        candidates = await app.platform.recognize(snapshot, ink_w, ink_h)
        if token != app._page_token or rev != revision(app):
            return
        box.clear()
        if not candidates:
            status.text = "没有识别到文字，请重写；不影响复习记录。"
            return
        choices = (
            list(dict.fromkeys(candidates))[:5]
            if free
            else practice_ink_candidates(candidates, cur_question.script)
        )
        if not choices:
            script_name = "片假名" if cur_question.script == "katakana" else "平假名"
            status.text = f"没有识别出本题要求的{script_name}，请重写；不影响复习记录。"
            return
        status.text = "识别候选（请确认你实际写的字）："
        question = None if free else cur_question
        from .kana_practice.ui import ink_pages

        labeled = tuple((text, ink_candidate_kind(text) if free else None) for text in choices)
        def confirm_current(value):
            if (app._page_token == token and revision(app) == rev
                    and result_box(app) is box and strokes(app) == snapshot
                    and app.page == ("free_ink" if free else "ink_question")
                    and value in choices):
                app.confirm_ink(value, question)

        ink_pages.render_ink_candidates(
            box,
            labeled,
            free=free,
            on_confirm=confirm_current,
        )
    except Exception as exc:
        if token == app._page_token:
            status.text = wrapped_fn(_error_message(exc))
    finally:
        set_busy(app, False)
        if app.page in INK_PAGES:
            refresh_action_fn()


def confirm_ink(app: Any, text: str, question: Any = None) -> None:
    if is_free_ink(app):
        if app.page != "free_ink" or question is not None:
            return
        status_label(app).text = "已确认以下文字（未生成复习记录）："
        from .kana_practice.ui import ink_pages

        ink_pages.render_ink_confirmation(
            result_box(app),
            confirmed_label=app.content_label(text, size=24, bold=True, text_role="study"),
            kind_label=ink_candidate_kind(text),
        )
    else:
        app.choose_practice_answer(text, question)
