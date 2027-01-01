"""Stateless native controls shared by pages and the application shell.

Handlers are supplied by callers. These constructors do not reveal answers,
change learning state or own application/worker resources. Toga, Pack, the text
adapters and theme constants form the small namespace passed to composers.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import toga
from toga.platform import current_platform
from toga.style import Pack
from toga.style.pack import COLUMN, ROW

from .presentation import wrapped as fixed_wrapped
from .text_layout import (
    AnswerColumnPack,
    configure_enter_submit,
    configure_keyboard_companion,
    configure_text,
    keyboard_effect,
    narrow_controls,
    font_scale,
    request_keyboard_visible,
    text_style,
)
from .typography import font_family, configure_text_role
from .selection_layout import configure_selection
from .ui_theme import GREEN, INK, MUTED, PAPER, WHITE, ENTRY_BACKGROUNDS, NEUTRAL, SELECTED_TINT, RATING_COLORS
from .crash_events import install_app_loop_hook, install_toga_hook

# Every page builds its controls here, so this is where handler errors start
# being kept for feedback (crash_events) instead of only reaching logcat.
install_toga_hook()

__all__ = [
    "col", "row", "sync_children", "wrapped", "switch", "selection", "label", "button", "speaker_button",
    "activity_indicator", "bind_enter_submit", "bind_keyboard_companion", "keep_above_keyboard", "use_answer_keyboard",
    "GREEN", "INK", "MUTED", "PAPER", "WHITE", "ENTRY_BACKGROUNDS",
    "toga", "Pack", "text_style", "font_scale", "current_platform",
]


def col(*children: toga.Widget, _pack=Pack, **style: Any) -> toga.Box:
    return toga.Box(children=list(children), style=_pack(direction=COLUMN, **style))


def row(*children: toga.Widget, **style: Any) -> toga.Box:
    return toga.Box(children=list(children), style=Pack(direction=ROW, **style))


def choice_bank(buttons):
    """Group immediate answers only. Preserve order, guards and delayed visibility."""
    if current_platform == "android":
        bank = object()
        for button in buttons:
            mark_native_answer(button, bank=bank)
    return buttons


def mark_native_answer(widget, **properties):
    """Attach display metadata used by Android's answer renderer."""
    widget._native_answer = {**getattr(widget, "_native_answer", {}), **properties}
    return widget


INCOMPLETE_IME = "请先确认输入法中的文字。"


def defer_composing_submission(field, status):
    """Keep the editor open until the input method commits its composing text."""
    if not getattr(field, "_native_answer_composing", False) or getattr(field, "_native_answer_preview", None) is not None:
        return False
    previous = getattr(status, "text", None)
    if previous != INCOMPLETE_IME:
        field._native_composition_notice = (status, previous)
    field.refused_status = status
    if status is not None:
        status.text = INCOMPLETE_IME
    if note := getattr(field, "refusal_note", None):
        note(INCOMPLETE_IME)
    return True


def clear_composing_submission_notice(field):
    """Restore the pre-submit text when the IME finishes and the warning is still current."""
    notice = getattr(field, "_native_composition_notice", None)
    if notice is None:
        return
    del field._native_composition_notice
    status, previous = notice
    if status is not None:
        if status.text != INCOMPLETE_IME:
            return
        status.text = previous
    if note := getattr(field, "refusal_note", None):
        note("")


def clear_native_editor_composition(widget):
    """Let an explicit clear replace an Android editor's active composing text."""
    if widget is not None and getattr(widget, "_native_answer_composing", False):
        widget._native_answer_composing = False
        widget._native_answer_preview = None
        widget._native_answer_force_text = True


def describe_android(widget, description: str) -> None:
    if current_platform == "android":
        native = getattr(getattr(widget, "_impl", None), "native", None)
        describe = getattr(native, "setContentDescription", None)
        if describe is not None:
            describe(description)


def announce_changes(widget, *, heading: bool = False) -> None:
    """Publish changes to an existing TalkBack node without moving focus."""
    if current_platform == "android":
        native = getattr(getattr(widget, "_impl", None), "native", None)
        live_region = getattr(native, "setAccessibilityLiveRegion", None)
        if live_region is not None:
            live_region(1)  # ACCESSIBILITY_LIVE_REGION_POLITE
        set_heading = getattr(native, "setAccessibilityHeading", None)
        if heading and set_heading is not None:
            set_heading(True)


def sync_children(container: Any, desired: list[Any] | tuple[Any, ...]) -> None:
    """Synchronize ``container``'s children to ``desired`` in-place with at most one layout refresh.

    Retained children stay mounted in their native container (never detached or
    recreated during their own click callbacks), removed children are detached
    together, and newly inserted children are attached before a single refresh.
    """
    target = list(desired)
    current = list(container.children)
    if len(current) == len(target) and all(a is b for a, b in zip(current, target)):
        return
    impl = getattr(container, "_impl", None)
    if impl is None or not isinstance(container, toga.Widget):
        container.children[:] = target
        return
    desired_ids = {id(child) for child in target}
    removed = [child for child in current if id(child) not in desired_ids]
    for child in removed:
        if child.parent is container:
            super(toga.Widget, container).remove(child)
            child.window = None
            child.app = None
            impl.remove_child(child._impl)
    # Reorder retained children and attach only new ones, without per-child refresh().
    ordered = []
    for index, child in enumerate(target):
        if child.parent is container:
            ordered.append(child)
            continue
        if child.parent is not None:
            child.parent.remove(child)
        child.app = container.app
        child.window = container.window
        pos = min(index, len(container._children))
        super(toga.Widget, container).insert(pos, child)
        impl.insert_child(pos, child._impl)
        ordered.append(child)
    container._children[:] = ordered
    container.refresh()


def wrapped(text: object, columns: int = 44) -> str:
    # Android wraps native text at its actual allocated width, including font
    # scaling. Keep the desktop preview's existing explicit line breaks.
    return str(text or "") if current_platform == "android" else fixed_wrapped(text, columns)


def activity_indicator(**style: Any) -> toga.Widget:
    """A running indicator for work in progress (Android: an indeterminate ProgressBar)."""
    return toga.ActivityIndicator(running=True, style=Pack(**style))


def switch(*args: Any, style: Any = None, **kwargs: Any) -> toga.Switch:
    return configure_text(toga.Switch(*args, style=text_style(**dict(style or {})), **kwargs), minimum_height=48)


def answer_space(*targets, tail=False):
    """Yield space on long pages. A rebuilt recall panel can target its whole tail."""
    if current_platform != "android":
        return []
    spacer = col(flex=1)
    if tail:
        spacer._answer_tail = True
    elif targets:
        spacer._answer_targets = targets
    return [spacer]


def answer_body(*children, **style):
    if not children or any(getattr(child, "_answer_targets", ()) for child in children):
        return col(*children, _pack=AnswerColumnPack, **style)
    return col(*children, **style)


def answer_frame(scroll, dock):
    frame = col(scroll, col(dock, margin=(0, 16, 8, 16)), flex=1, background_color=PAPER, _pack=AnswerColumnPack)
    frame._answer_footer = dock
    return frame


def rating_style(rating):
    """Style only the four explicit grades, never an answer or automatic retry."""
    style = dict(flex=1, multiline=True)
    if current_platform == "android":
        if isinstance(rating, int):
            rating = {1: "again", 2: "hard", 3: "good", 4: "easy"}[rating]
        style.update(background_color=RATING_COLORS[rating], color=WHITE, font_weight="bold")
    return style


def rating_rows(again, hard, good, easy):
    """Only move already-bound ratings. Question choices never use this grid."""
    if current_platform == "android":
        for button, rating in ((again, "again"), (hard, "hard"), (good, "good"), (easy, "easy")):
            mark_native_answer(button, style=rating)
        return [row(easy, good), row(again, hard)]
    return [row(again, hard), row(good, easy)]


def has_answer_dock():
    from .text_layout import has_dock_space
    return has_dock_space()


def answer_dock(*rows, tools=None):
    """A marker consumed by the shell. Keep one scrolling surface on short displays."""
    dock = col(*rows) if tools is None else col(*rows, tools)
    dock._answer_dock = has_answer_dock()
    dock._native_answer_dock = True
    dock._native_answer_pin = True
    if tools is not None:
        dock._answer_anchor = rows[-1]
    return dock


def practice_footer(actions, advance):
    """Keep next to hand after long feedback, with a scrollable fallback for small screens."""
    if current_platform == "android":
        dock = answer_dock(actions, advance)
        if dock._answer_dock:
            return [dock]
        return [*answer_space(dock), dock]
    return [actions, advance]


def focus_answer(field, active, *, user_initiated=False):
    """Request the IME once after mount. Never edit a draft or reopen a dismissed keyboard."""
    if current_platform != "android" or field is None or getattr(field, "readonly", False):
        return
    field._native_answer_focus = True
    app = getattr(field, "app", None)
    bridge = getattr(app, "_native_ui", None)
    if bridge is not None and bridge.is_current(bridge.display_token):
        bridge.request_refresh()
        return
    from .text_layout import request_answer_focus
    request_answer_focus(field, active, keep_above_keyboard, user_initiated=user_initiated)


def dismiss_keyboard(control: toga.Widget) -> None:
    """Hide the soft keyboard once a text entry is confirmed; Android only."""
    if current_platform != "android":
        return
    with keyboard_effect():
        native = control._impl.native
        token = native.getWindowToken()
        if token is not None:
            manager = native.getContext().getSystemService("input_method")
            if manager is not None:
                manager.hideSoftInputFromWindow(token, 0)


def use_answer_keyboard(control: toga.Widget) -> None:
    """Mark a response, including those on an ordinary form, before it takes focus.

    Toga's Android backend clears NO_SUGGESTIONS when readonly becomes False.
    Reapply after a keypad switch without changing the composing buffer or caret.
    """
    if current_platform != "android":
        return
    mark_native_answer(control, answer_input=True)
    from android.text import InputType
    from android.view import View
    from android.view.inputmethod import EditorInfo

    view = control._impl.native
    previous = view.getInputType()
    unwanted = InputType.TYPE_TEXT_FLAG_AUTO_CORRECT | InputType.TYPE_TEXT_FLAG_AUTO_COMPLETE
    desired = (previous & ~unwanted) | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
    if desired != previous:
        view.setRawInputType(desired)
    view.setImeOptions(view.getImeOptions() | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING)
    view.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO)


def use_done_key(control: toga.Widget) -> None:
    """Show Done on the soft keyboard, so confirming stays on this field; Android only.

    With another field below, Android otherwise shows Next, which moves the
    cursor there even though confirming hides the keyboard.
    """
    if current_platform != "android":
        return
    with keyboard_effect():
        from android.view.inputmethod import EditorInfo
        view = control._impl.native
        options = EditorInfo.IME_ACTION_DONE
        if getattr(control, "_native_answer", {}).get("answer_input"):
            options |= view.getImeOptions() & ~EditorInfo.IME_MASK_ACTION
        view.setImeOptions(options)


def bind_enter_submit(
    control: toga.Widget,
    handler: Callable[..., Any],
    *,
    active: Callable[[], bool] | None = None,
) -> None:
    """Submit ``control`` when the user presses Enter / Done on desktop or Android IME."""
    if current_platform == "android":
        def native_confirm():
            if getattr(control, "enabled", True) and (active is None or active()):
                return handler(control)

        control._native_answer_confirm = native_confirm
    configure_enter_submit(
        control,
        handler,
        active=active,
        is_android=lambda: current_platform == "android",
        use_done_key=use_done_key,
        dismiss_keyboard=dismiss_keyboard,
    )


def bind_keyboard_companion(control: toga.Widget, *companions: toga.Widget) -> None:
    """Keep ``control`` and companion views (such as kana preview) visible above the Android IME."""
    configure_keyboard_companion(control, *companions, is_android=lambda: current_platform == "android")


def keep_above_keyboard(control: toga.Widget) -> None:
    """Ensure ``control`` and its companion preview remain visible above the Android IME."""
    request_keyboard_visible(control, is_android=lambda: current_platform == "android")


def selection(*args: Any, style: Any = None, **kwargs: Any) -> toga.Selection:
    return configure_selection(toga.Selection(*args, style=text_style(**dict(style or {})), **kwargs))


def label(text: object, size: float = 14, color: str = INK, bold: bool = False, wrap: bool = True, text_role: str = "ui", **style: Any) -> toga.Label:
    options = dict(font_size=size, color=color, font_weight="bold" if bold else "normal", margin_bottom=8)
    options.update(style)
    options["font_family"] = font_family(text_role, options.get("font_family"))
    widget = toga.Label(wrapped(text, columns=max(12, round(40 * 14 / max(14, size)))) if wrap else str(text), style=text_style(**options))
    configure_text_role(widget, text_role, options["font_family"])
    return configure_text(widget, static_label=True)


def button(text: str, handler: Callable[..., Any], *, primary: bool = False, selected: bool = False, compact: bool = False, dense: bool = False, multiline: bool = False, text_role: str = "ui", start_aligned: bool = False, **style: Any) -> toga.Button:
    # start_aligned: on Android the caption starts at the leading edge on every wrapped line (tree captions).
    # selected: the chosen one of a row of choices (a tab row): the neutral shape on a light tint of GREEN, its
    # caption GREEN and bold; not an action, so never together with primary. Toga's Android button applies the
    # colour, the background (as a tint of the native shape) and the font weight, as on the desktop.
    if primary and selected:
        raise ValueError("A button is either the primary action or the selected choice")
    # The app loop exists once pages build buttons: keep its task errors too.
    install_app_loop_hook()
    options = dict(
        font_size=13 if dense else 14,
        height=34 if dense else 46,
        margin_bottom=2 if dense else 6,
        color=WHITE if primary else GREEN,
        background_color=GREEN if primary else SELECTED_TINT if selected else NEUTRAL,
    )
    if selected:
        options["font_weight"] = "bold"
    options.update(style)
    options["font_family"] = font_family(text_role, options.get("font_family"))
    if dense:
        options["height"] = max(options["height"], options["font_size"] + 16)
    else:
        options["height"] = max(options["height"], 2 * options["font_size"] + 20)
    minimum_height = options["height"]
    if current_platform == "android":
        del options["height"]
    widget = toga.Button(text, on_press=handler, style=text_style(**options))
    configure_text_role(widget, text_role, options["font_family"])
    if current_platform == "android":
        mark_native_answer(widget, style="primary" if primary else "secondary", selected=selected,
                           size=options["font_size"], weight=options.get("flex", 1))
        native = widget._impl.native
        native.setAllCaps(False)
        if multiline:
            native.setSingleLine(False)
            native.setMaxLines(20)
            native.setEllipsize(None)
            # Toga's Button constructor keeps only the first text line.
            # Restore the complete caption after enabling native wrapping.
            native.setText(str(text))
        if dense:
            native.setMinHeight(0)
            native.setMinimumHeight(0)
            if compact:
                native.setMinWidth(0)
                native.setMinimumWidth(0)
            scale_in = getattr(widget._impl, "scale_in", None)
            pad_v = scale_in(4) if callable(scale_in) else max(2, native.getPaddingTop() // 3)
            pad_h = (scale_in(4 if compact else 8) if callable(scale_in)
                     else (0 if compact else max(4, native.getPaddingLeft() // 2)))
            native.setPadding(pad_h, pad_v, pad_h, pad_v)
        elif compact:
            native.setPadding(0, native.getPaddingTop(), 0, native.getPaddingBottom())
        configure_text(widget, minimum_height=minimum_height)
        if start_aligned:
            # android.view.Gravity.START (0x800003) | CENTER_VERTICAL (0x10); the native horizontal
            # padding around large-font CJK glyphs stays.
            native.setGravity(0x800003 | 0x10)
    elif multiline:
        widget._impl.set_text(str(text))
        widget.refresh()
    return widget


def reading_comparison(play, compare, *, selected=False, lesson_reading=False):
    """Keep both replay actions reachable at large type without shrinking the text."""
    narrow = narrow_controls()
    caption = "连听所选和标准" if selected else "连听输入和本课读音" if lesson_reading else "连听输入和标准"
    style = {} if narrow else {"flex": 1}
    single = button("听所选读音" if selected else "听我的读音", play, compact=True, font_size=13, **style)
    both = button(caption, compare, compact=True, font_size=13, multiline=narrow or lesson_reading, **style)
    if current_platform == "android":
        first = "所选读音" if selected else "输入的读音"
        last = "本课读音" if lesson_reading and not selected else "标准读音"
        both._impl.native.setContentDescription(f"先听{first}，停顿后再听{last}")
    return col(single, both) if narrow else row(single, both)


def prompt_replay(handler):
    """A repeatable prompt action, independent of draft and first-play eligibility."""
    if current_platform != "android":
        return speaker_button(handler, "播放题目")
    play = button("播放题目", handler, height=52, font_size=16)
    play._native_answer_dock = True
    return mark_native_answer(play, repeatable=True)


def speaker_button(handler: Callable[..., Any], description: str = "播放读音") -> toga.Button:
    widget = button("🔊", handler, compact=True, width=52, height=52, font_size=16,
                    margin_left=6, margin_bottom=0)
    if current_platform == "android":
        mark_native_answer(widget, repeatable=True)
        widget._impl.native.setContentDescription(description)
    return widget


def speaker_row(content, speaker):
    """Keep a full-sized playback target beside wrapping study text."""
    return mark_native_answer(row(content, speaker), trailing_speaker=True)
