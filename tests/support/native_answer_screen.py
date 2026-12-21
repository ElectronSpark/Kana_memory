"""Drive real native projections with a test host and Toga doubles."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import ui_components as u
from kanamemory.app import KanaMemory
from support.fake_ui import View
from support.learning_fixtures import use_real_detail_back


@pytest.fixture
def native_course_screen(app, monkeypatch):
    """Run real screen/navigation and the native wire protocol without Android."""
    from json import loads
    from types import MethodType

    from kanamemory import native_answer_ui
    from kanamemory.feedback_lifecycle import FeedbackLifecycleMixin
    from kanamemory.native_ui import NativeUI
    from support.fake_ui import ScrollView

    class Box(View):
        pass

    class Label(View):
        _impl = SimpleNamespace(native=Mock())

    class Button(View):
        _impl = SimpleNamespace(native=Mock())

    class ScrollContainer(ScrollView):
        pass

    class TextInput(View):
        @property
        def value(self):
            return self._value

        @value.setter
        def value(self, value):
            self._value = value
            if callable(getattr(self, "on_change", None)):
                self.on_change(self)

    def button(caption, handler, **style):
        widget = Button(text=caption, style=SimpleNamespace(**style))
        widget.on_press = lambda *_: handler(widget)
        return u.mark_native_answer(widget, style="primary" if style.get("primary") else "secondary")

    def tree(direction):
        return lambda *children, **style: Box(*children, style=SimpleNamespace(direction=direction, **style))

    def confirm(field, action, *, active=None):
        field._native_answer_confirm = lambda: action(field) if active is None or active() else None

    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(u, "has_answer_dock", lambda: True)
    monkeypatch.setattr(u, "button", button)
    monkeypatch.setattr(u, "label", lambda text, size=14, bold=False, **style: Label(
        text=text, style=SimpleNamespace(**{"font_size": size, "font_weight": "bold" if bold else "normal", **style})))
    monkeypatch.setattr(u, "col", tree("column"))
    monkeypatch.setattr(u, "row", tree("row"))
    monkeypatch.setattr(u.toga, "ScrollContainer", ScrollContainer)
    monkeypatch.setattr(u.toga, "TextInput", TextInput)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": button(description, handler))
    monkeypatch.setattr(u, "focus_answer", lambda field, *_args, **_kwargs: setattr(field, "_native_answer_focus", True))
    for name in ("announce_changes", "dismiss_keyboard", "keep_above_keyboard", "describe_android"):
        monkeypatch.setattr(u, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(u, "bind_enter_submit", confirm)
    monkeypatch.setattr(native_answer_ui, "_text", lambda widget: str(widget.text))
    monkeypatch.setattr(native_answer_ui, "_description", lambda widget: "")
    app.content_label = u.label
    app.mixed_label = lambda *parts, **style: u.label("".join(str(getattr(part, "text", part)) for part in parts), **style)
    app.heading = app.note = u.label
    app.entry_card = u.col
    use_real_detail_back(app)
    monkeypatch.setattr(KanaMemory, "_update_chrome", lambda self: None)
    app.navigation, app.root = Box(), Box()
    app.header_title_box, app.header_back_slot, app.header_back_button = Box(), Box(), Button()
    app._feedback_return_stack = []
    for name in ("begin_page_feedback", "return_from_feedback", "_restore_feedback_page"):
        setattr(app, name, MethodType(getattr(FeedbackLifecycleMixin, name), app))
    captured = {"page": {"name": "learning_question"}, "completeness": {"complete": True, "warnings": []}}
    monkeypatch.setattr("kanamemory.feedback_lifecycle.capture_feedback_context", lambda *_args, **_kw: deepcopy(captured))
    app.render_feedback_editor = lambda *_: app.screen("report_editor", "页面反馈")
    current, frame, restores = {}, object(), []

    def render(payload):
        current.clear()
        current.update(loads(payload))

    def restore(payload, retained):
        restores.append(retained)
        render(payload)

    # The application tests use SimpleNamespace; NativeUI needs a weakrefable owner.
    class Owner:
        def __getattr__(self, name):
            return getattr(app, name)

    owner = Owner()
    app._native_ui = NativeUI(owner, SimpleNamespace(render=render, restore=restore, capture=lambda: frame,
                                                     compat=current.clear, flushEditor=lambda: None))

    def all_nodes(nodes):
        for node in nodes:
            yield node
            yield from all_nodes(node.get("children", ()))

    def controls():
        return all_nodes(current["body"] + current["dock"])

    def press(caption):
        target = next(node for node in controls() if node.get("text") == caption and node.get("enabled"))
        return app._native_ui.dispatch(current["token"], target["id"], "click", "")

    yield SimpleNamespace(screen=current, bridge=app._native_ui, controls=controls, press=press,
                          restores=restores, frame=frame, owner=owner)
