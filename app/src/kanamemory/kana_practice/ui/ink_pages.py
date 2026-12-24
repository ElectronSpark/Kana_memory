"""C4 pure page builder and display helpers for handwriting / ink canvas pages (Design 13 S7.8c)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import InkPageBinding

INK_MODEL_BUTTON_TEXT: dict[str, str] = {
    "ready": "识别笔迹",
    "not_downloaded": "未下载模型",
    "checking": "检查中…",
    "downloading": "下载中…",
    "error": "模型未就绪",
    "unavailable": "安卓可用",
}


@dataclass(frozen=True)
class InkPageHandles:
    binding: InkPageBinding
    children: tuple[Any, ...]
    scroll: bool


def build_ink_page(
    *,
    free: bool,
    script: str,
    visual_prompt: str | None,
    scroll_page: bool,
    is_android: bool,
    model_controls_widget: Any,
    question_notice: Any,
    answer_hint_widget: Any,
    on_press: Callable[..., Any],
    on_drag: Callable[..., Any],
    on_release: Callable[..., Any],
    on_resize: Callable[..., Any],
    on_play_audio: Callable[..., Any],
    on_undo: Callable[..., Any],
    on_clear: Callable[..., Any],
    on_recognize: Callable[..., Any],
) -> InkPageHandles:
    result_box = u.col()
    model_panel = u.col(model_controls_widget)
    status_text = (
        "写一个假名或组合，然后提交识别。"
        if free
        else ("根据罗马音书写，再确认识别结果。" if visual_prompt is not None else "先播放声音，再写出要求的假名。")
    )
    status_label = u.label(status_text, size=12, color=u.MUTED)

    def drawing_press(widget, x, y, **kwargs):
        if scroll_page and is_android:
            parent = widget._impl.native.getParent()
            if parent is not None:
                parent.requestDisallowInterceptTouchEvent(True)
        on_press(widget, x, y, **kwargs)

    def drawing_release(widget, x, y, **kwargs):
        try:
            on_release(widget, x, y, **kwargs)
        finally:
            if scroll_page and is_android:
                parent = widget._impl.native.getParent()
                if parent is not None:
                    parent.requestDisallowInterceptTouchEvent(False)

    canvas = u.toga.Canvas(
        on_press=drawing_press,
        on_drag=on_drag,
        on_release=drawing_release,
        on_resize=on_resize,
        style=u.Pack(height=210, background_color=u.WHITE, margin_bottom=8),
    )
    recognize_button = u.button("识别笔迹", on_recognize, primary=True, flex=1)

    heading = "自由书写，不计入复习" if free else ("请写片假名" if script == "katakana" else "请写平假名")
    children: list[Any] = [u.label(heading, size=17, bold=True), model_panel]
    if not free:
        children.append(question_notice)
        if visual_prompt is not None:
            children.append(u.label(visual_prompt, size=30, color=u.GREEN, bold=True))
        else:
            children.append(u.button("播放声音", on_play_audio))
        children.append(answer_hint_widget)
    actions = u.row(
        u.button("撤销一笔", on_undo, flex=1, margin_right=5),
        u.button("清空", on_clear, flex=1, margin_right=5),
        recognize_button,
    )
    if u.current_platform == "android":
        actions._native_answer_dock = actions._native_answer_pin = True
    children.extend(
        [
            status_label,
            canvas,
            actions,
            result_box
            if scroll_page
            else u.toga.ScrollContainer(content=result_box, horizontal=False, style=u.Pack(flex=1)),
        ]
    )
    binding = InkPageBinding(
        free_ink=free,
        strokes=[],
        ink_width=360,
        ink_height=210,
        view_width=360,
        view_height=210,
        canvas=canvas,
        result_box=result_box,
        status_label=status_label,
        recognize_button=recognize_button,
        model_panel=model_panel,
    )
    return InkPageHandles(binding=binding, children=tuple(children), scroll=scroll_page)


def apply_ink_action_state(recognize_button: Any, *, model_state: str, busy: bool) -> None:
    ready = model_state == "ready" and not busy
    recognize_button.enabled = ready
    recognize_button.text = "识别中…" if busy else INK_MODEL_BUTTON_TEXT.get(model_state, "模型未就绪")
    if getattr(recognize_button, "style", None) is not None:
        recognize_button.style.color = u.WHITE if ready else u.MUTED
        recognize_button.style.background_color = u.GREEN if ready else "#E0E4E1"


def render_ink_candidates(
    result_box: Any,
    choices: Sequence[tuple[str, str | None]],
    *,
    free: bool,
    on_confirm: Callable[[str], Any],
) -> None:
    if not free and choices and u.current_platform == "android":
        result_box.add(u.label("选中我写的字并提交", size=14, bold=True))
    for start in range(0, len(choices), 3):
        cells = []
        for text, kind_label in choices[start : start + 3]:
            choice = u.button(
                text,
                lambda w, value=text, **kw: on_confirm(value),
                flex=1,
                margin=2,
                font_size=20,
                compact=True,
                text_role="study",
            )
            if free and kind_label is not None:
                cells.append(
                    u.col(
                        choice,
                        u.label(kind_label, size=11, color=u.MUTED, text_align="center", margin_bottom=4),
                        flex=1,
                    )
                )
            else:
                cells.append(choice)
        result_box.add(u.row(*cells))
    result_box.add(u.label("候选不符可重写。候选排名不是正确率或字形分数。", size=11, color=u.MUTED))


def render_ink_confirmation(
    result_box: Any,
    *,
    confirmed_label: Any,
    kind_label: str,
) -> None:
    result_box.clear()
    result_box.add(confirmed_label)
    result_box.add(u.label(kind_label, size=12, color=u.MUTED))
