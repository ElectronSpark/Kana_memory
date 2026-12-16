"""Width-aware Android text measurement for the pinned Toga 0.5.7 backend.

Toga's TextView rehint measures without a width constraint. A wrapped label
therefore expands its parent horizontally and reports only its unwrapped height.
Measure at Pack's allocated width instead, without rewriting text or link spans.
"""
from contextlib import contextmanager
from decimal import ROUND_UP
import time
from types import MethodType
import weakref

from toga.platform import current_platform
from toga.style import Pack
from toga.style.pack import NONE
from travertino.size import at_least


def has_dock_space():
    """Keep all controls scrollable in landscape, split windows and large type."""
    if current_platform != "android":
        return False
    from org.beeware.android import MainActivity
    config = MainActivity.singletonThis.getResources().getConfiguration()
    return int(config.screenHeightDp) >= 580 and float(config.fontScale) <= 1.5


def narrow_controls():
    """Whether a horizontal row of short captions needs more space on Android."""
    if current_platform != "android":
        return False
    from org.beeware.android import MainActivity
    config = MainActivity.singletonThis.getResources().getConfiguration()
    return int(config.screenWidthDp) < 380 or float(config.fontScale) >= 1.2


def font_scale():
    if current_platform != "android":
        return 1.0
    from org.beeware.android import MainActivity
    return float(MainActivity.singletonThis.getResources().getConfiguration().fontScale)


class AnswerColumnPack(Pack):
    """Place Android controls relative to the usable area below the header.

    The right thumb rests about a quarter of the way up this area. Work in
    Pack's measured coordinates so wrapping, window resizing and IME insets
    take effect in the same layout pass as the buttons.
    """

    def _layout_children(self, available_width, available_height, use_all_width, use_all_height):
        sizes = super()._layout_children(available_width, available_height, use_all_width, use_all_height)
        node = self._applicator.node
        if available_height < 500 or available_height <= available_width:
            return sizes
        dock = getattr(node, "_answer_footer", None)
        if dock is not None:
            # Non-flex Android boxes receive a zero height allocation. Work
            # on the outer flex column, where the viewport is known.
            if dock.children:
                scroll, footer = node.children
                # A secondary toolbar may occupy the space below the rating.
                anchor = getattr(dock, "_answer_anchor", dock.children[-1]).layout
                center = (footer.layout.content_top + dock.layout.content_top
                          + anchor.content_top + anchor.content_height / 2)
                keep = max(scroll.layout.min_content_height, round(available_height * .60))
                shift = max(0, min(scroll.layout.content_height - keep, round(center - available_height * .75)))
                scroll.layout.content_height -= shift
                footer.layout.content_top -= shift
            return sizes

        # Inline choices and entry fields can only borrow existing blank
        # space. Move the entire tail together, including secondary actions.
        for i, spacer in enumerate(node.children):
            targets = (node.children[i + 1:] if getattr(spacer, "_answer_tail", False)
                       else getattr(spacer, "_answer_targets", ()))
            if not targets or not spacer.layout.content_height:
                continue
            first, last = targets[0].layout, targets[-1].layout
            center = (first.content_top + last.content_top + last.content_height) / 2
            fraction = .75 if len(targets) == 1 and first.content_height < 100 else .70
            shift = min(spacer.layout.content_height, max(0, round(center - available_height * fraction)))
            spacer.layout.content_height -= shift
            for child in node.children[i + 1:]:
                child.layout.content_top -= shift
            break
        return sizes


# Travertino keeps the property registry on each concrete style class.
AnswerColumnPack._PROPERTIES = Pack._PROPERTIES.copy()
AnswerColumnPack._ALL_PROPERTIES = Pack._ALL_PROPERTIES.copy()


class TextPack(Pack):
    """Let native text wrap to the allocated width and grow vertically.

    As with other flexible Pack content, text in a ROW needs flex or an explicit
    width. It has no unwrapped minimum width that could widen the whole page.
    """

    def _layout_node(self, alloc_width, alloc_height, use_all_width, use_all_height):
        node = self._applicator.node
        measure = getattr(node._impl, "_measure_text_width", None)
        if measure is not None:
            width = self.width if self.width != NONE else max(1, alloc_width - self.margin_left - self.margin_right)
            measure(width)
        super()._layout_node(alloc_width, alloc_height, use_all_width, use_all_height)


# Travertino registers properties per concrete style class. This subclass adds
# layout behavior only, so use the complete Pack property catalog unchanged.
TextPack._PROPERTIES = Pack._PROPERTIES.copy()
TextPack._ALL_PROPERTIES = Pack._ALL_PROPERTIES.copy()


def text_style(**options):
    return (TextPack if current_platform == "android" else Pack)(**options)


_NO_CONTAINER_ATTR = object()


def editor_width(field, raw):
    """Measure the typed draft with the actual Android typeface and invalidate its wrapped height."""
    if current_platform != "android":
        return None
    from math import ceil
    impl = field._impl
    native = impl.native
    paint = native.getPaint()
    pixels = max(paint.measureText(raw), paint.measureText(field.placeholder or ""))
    pixels += native.getCompoundPaddingLeft() + native.getCompoundPaddingRight()
    impl._invalidate_text_measure()
    return impl.scale_out(ceil(pixels)) + 12


def wrap_editor(field):
    """Soft-wrap the same EditText without changing its IME action or accepting newlines."""
    if current_platform == "android":
        native = field._impl.native
        native.setHorizontallyScrolling(False)
        native.setMaxLines(4)


def apply_static_readings(native, text):
    """Retain the source text for copy, links, accessibility and feedback."""
    if current_platform == "android" and ("（" in str(text) or "(" in str(text)):
        from java import jclass
        jclass("org.example.kanamemory.KanaRubySpan").apply(native)


def configure_text(widget, minimum_height=0, *, editor=False, static_label=False):
    """Configure only this widget; do not patch Toga's global widget factories."""
    if current_platform != "android":
        return widget
    from android.view import View

    impl, native = widget._impl, widget._impl.native
    if editor:
        wrap_editor(widget)
    else:
        native.setSingleLine(False)
        native.setHorizontallyScrolling(False)
        native.setMaxLines(2147483647)
    native.setEllipsize(None)
    impl._text_width = None
    impl._measure_cache = None

    def invalidate_cache():
        impl._measure_cache = None

    for setter_name in ("set_text", "set_font"):
        original = getattr(impl, setter_name, None)
        if callable(original) and getattr(original, "_kana_measure_wrapped", None) is not True:
            def wrapped_setter(*args, _orig=original, _name=setter_name, **kwargs):
                impl._measure_cache = None
                result = _orig(*args, **kwargs)
                if static_label and _name == "set_text":
                    apply_static_readings(native, args[0] if args else native.getText())
                return result
            wrapped_setter._kana_measure_wrapped = True
            setattr(impl, setter_name, wrapped_setter)

    if static_label:
        apply_static_readings(native, widget.text)

    def measure(owner, width=None):
        if width is not None:
            owner._text_width = width
            cached = owner._measure_cache
            if cached is not None and cached[0] == width:
                owner.interface.intrinsic.width = at_least(0)
                owner.interface.intrinsic.height = cached[1]
                return
            spec = View.MeasureSpec.makeMeasureSpec(max(1, owner.scale_in(width)), View.MeasureSpec.EXACTLY)
            owner.native.measure(spec, View.MeasureSpec.UNSPECIFIED)
            measured_height = max(minimum_height, owner.scale_out(owner.native.getMeasuredHeight(), ROUND_UP))
            owner._measure_cache = (width, measured_height)
            owner.interface.intrinsic.width = at_least(0)
            owner.interface.intrinsic.height = measured_height
            return
        # Explicit rehint()/refresh(): clear any cached height first.
        owner._measure_cache = None
        # A detached native widget (container is None) is not laid out yet; avoid throwaway JNI measure().
        if getattr(owner, "container", _NO_CONTAINER_ATTR) is None:
            owner.interface.intrinsic.width = at_least(0)
            owner.interface.intrinsic.height = minimum_height
            return
        spec = (View.MeasureSpec.UNSPECIFIED if owner._text_width is None else
                View.MeasureSpec.makeMeasureSpec(max(1, owner.scale_in(owner._text_width)), View.MeasureSpec.EXACTLY))
        owner.native.measure(spec, View.MeasureSpec.UNSPECIFIED)
        measured_height = max(minimum_height, owner.scale_out(owner.native.getMeasuredHeight(), ROUND_UP))
        if owner._text_width is not None:
            owner._measure_cache = (owner._text_width, measured_height)
        owner.interface.intrinsic.width = at_least(0)
        owner.interface.intrinsic.height = measured_height

    impl._invalidate_text_measure = invalidate_cache
    impl._measure_text_width = MethodType(measure, impl)
    impl.rehint = MethodType(measure, impl)
    if getattr(impl, "container", _NO_CONTAINER_ATTR) is not None:
        widget.refresh()
    return widget


_SUBMIT_IME_ACTIONS = frozenset({2, 3, 4, 5, 6})  # GO, SEARCH, SEND, NEXT, DONE
_ENTER_KEYCODES = frozenset({66, 160})  # KEYCODE_ENTER, KEYCODE_NUMPAD_ENTER


def _is_editor_submit_action(action_id: int, event) -> bool:
    action = int(action_id) & 0xFF
    if action in _SUBMIT_IME_ACTIONS:
        return event is None or int(event.getAction()) in (0, 1)
    if action != 0:
        return False
    if event is None:
        return True
    return int(event.getKeyCode()) in _ENTER_KEYCODES and int(event.getAction()) in (0, 1)


def _install_android_editor_action(control) -> None:
    """Forward Android soft-keyboard Done/Enter actions to ``control.on_confirm``.

    Toga Android's TextInput only binds View.OnKeyListener (hardware / raw KeyEvent),
    which many Android soft keyboards never fire when tapping Done/Enter.
    """
    impl = getattr(control, "_impl", None)
    native = getattr(impl, "native", None)
    if native is None or not hasattr(native, "setOnEditorActionListener"):
        return
    try:
        from android.widget import TextView
        from java import dynamic_proxy
    except ImportError:
        return

    class EditorActionListener(dynamic_proxy(TextView.OnEditorActionListener)):
        def __init__(self, owner):
            super().__init__()
            self.owner = weakref.proxy(owner)

        def onEditorAction(self, _view, action_id, event):
            if not _is_editor_submit_action(action_id, event):
                return False
            try:
                owner = self.owner
                if hasattr(owner, "_on_confirm"):
                    owner._on_confirm()
                else:
                    handler = getattr(owner.interface, "on_confirm", None)
                    if callable(handler):
                        handler(owner.interface)
            except ReferenceError:
                return False
            return True

    listener = EditorActionListener(impl)
    impl._kana_editor_action_listener = listener
    native.setOnEditorActionListener(listener)


@contextmanager
def keyboard_effect():
    """Only guard optional Android IME operations, never an actual submit callback."""
    try:
        yield
    except Exception as exc:
        from .diagnostic_events import record_error
        record_error("platform_keyboard", "request", exc)


def _answer_card_blocked():
    if current_platform != "android":
        return False
    with keyboard_effect():
        from java import jclass
        activity = jclass("org.beeware.android.MainActivity").singletonThis
        return bool(jclass("org.example.kanamemory.KanaSwipeHandler").blocksEditorAction(activity.getWindow()))
    return False


def configure_enter_submit(
    control,
    handler,
    *,
    active=None,
    is_android=None,
    use_done_key=None,
    dismiss_keyboard=None,
) -> None:
    """Submit ``control`` when the user presses Enter / Done on desktop or Android IME."""
    last_confirm = [None, None]
    android_check = is_android if callable(is_android) else (lambda: current_platform == "android")

    def confirm(widget=None, **kwargs):
        target = control if widget is None else widget
        if not getattr(control, "enabled", True):
            return None
        if active is not None and not active():
            return None
        if android_check():
            if _answer_card_blocked():
                return None
            now = time.monotonic()
            text = str(getattr(control, "value", "") or "")
            if last_confirm[0] is not None and now - last_confirm[0] < 0.25 and last_confirm[1] == text:
                return None
            last_confirm[0], last_confirm[1] = now, text
            if callable(dismiss_keyboard):
                dismiss_keyboard(control)
        return handler(target)

    control.on_confirm = confirm
    if android_check():
        if callable(use_done_key):
            use_done_key(control)
        with keyboard_effect():
            _install_android_editor_action(control)


def _native_view(widget):
    impl = getattr(widget, "_impl", None)
    return getattr(impl, "native", None)


def _keyboard_insets_bridge():
    try:
        from java import jclass
    except ImportError:
        return None
    try:
        return jclass("org.example.kanamemory.KanaKeyboardInsets")
    except Exception:
        return None


def configure_keyboard_companion(control, *companions, is_android=None) -> None:
    """Register companion views below ``control`` (e.g. kana preview) with Android keyboard insets."""
    android_check = is_android if callable(is_android) else (lambda: current_platform == "android")
    if not android_check():
        return
    native_control = _native_view(control)
    if native_control is None:
        return
    bridge = _keyboard_insets_bridge()
    if bridge is None or not hasattr(bridge, "registerCompanion"):
        return
    for companion in companions:
        native_companion = _native_view(companion)
        if native_companion is not None:
            with keyboard_effect():
                bridge.registerCompanion(native_control, native_companion)


def request_answer_focus(field, active, reveal, *, user_initiated=False):
    """Wait for an attached and visible Android editor without modifying its text."""
    import asyncio
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # Android native callbacks can run between asyncio ticks.
        loop = getattr(getattr(field, "app", None), "loop", None)
        if loop is None or loop.is_closed():
            return

    token = field._answer_focus_token = object()

    def request(left):
        if (field._answer_focus_token is not token or not active() or not field.enabled
                or getattr(field, "readonly", False)):
            return
        with keyboard_effect():
            view = field._impl.native
            if not view.isAttachedToWindow() or not view.hasWindowFocus() or not view.isShown():
                if left:
                    loop.call_later(.04, request, left - 1)
                return
            context = view.getContext()
            if not user_initiated:
                accessibility = context.getSystemService("accessibility")
                if accessibility is not None and accessibility.isTouchExplorationEnabled() is True:
                    return
            if view.requestFocus():
                manager = context.getSystemService("input_method")
                if manager is not None:
                    manager.showSoftInput(view, 1)  # SHOW_IMPLICIT, respect hardware keyboards
                reveal(field)

    loop.call_soon(request, 6)


def request_keyboard_visible(control, *, is_android=None) -> None:
    """Re-scroll ``control`` and its companion preview above the soft keyboard on Android."""
    android_check = is_android if callable(is_android) else (lambda: current_platform == "android")
    if not android_check():
        return
    native_control = _native_view(control)
    if native_control is None:
        return
    bridge = _keyboard_insets_bridge()
    if bridge is None or not hasattr(bridge, "ensureVisible"):
        return
    with keyboard_effect():
        bridge.ensureVisible(native_control)
