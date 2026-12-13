"""Regression tests for pressing Enter / Android IME Done to submit typed answers."""
from __future__ import annotations

from datetime import timedelta
import gc
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import answer_input, course_answer_runtime, kana_practice_runtime, text_layout, ui_components
from kanamemory.answer_input_ui import INCOMPLETE_ROMAJI, answer_controls
from kanamemory.arrangement.display import DeckQuestionModel
from kanamemory.arrangement.model import DeckAnswerMode
from kanamemory.arrangement.ui import practice_deck_page
from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION
from support import kana_support as _ks
from support.answer_option_ui_support import preview_app, render as render_kana  # noqa: F401
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, text_of
from support.learning_fixtures import learning_app  # noqa: F401


class _FakeImpl:
    """Minimal Toga impl double supporting weakref.proxy (like toga_android TextInput)."""

    def __init__(self, interface, native):
        self.interface = interface
        self.native = native

    def _on_confirm(self):
        handler = getattr(self.interface, "on_confirm", None)
        if callable(handler):
            handler(self.interface)


def _key_event(key_code: int, action: int):
    return SimpleNamespace(getKeyCode=lambda: key_code, getAction=lambda: action)


def _android_field(monkeypatch, *, value: str = ""):
    """Create a synthetic TextInput with mocked Android native EditText and IME APIs."""
    monkeypatch.setitem(
        sys.modules,
        "android.widget",
        SimpleNamespace(TextView=SimpleNamespace(OnEditorActionListener=object)),
    )
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(dynamic_proxy=lambda iface: object))
    monkeypatch.setattr(ui_components, "current_platform", "android")

    manager = Mock()
    native = SimpleNamespace(
        ime_options=None,
        listener=None,
        token=object(),
        setImeOptions=Mock(),
        setOnEditorActionListener=Mock(),
        getContext=Mock(return_value=SimpleNamespace(getSystemService=Mock(return_value=manager))),
        getWindowToken=Mock(return_value="tok"),
    )

    def _capture_listener(listener):
        native.listener = listener

    native.setOnEditorActionListener.side_effect = _capture_listener
    control = SimpleNamespace(value=value, enabled=True, on_confirm=None)
    impl = _FakeImpl(control, native)
    control._impl = impl
    return control, impl, native, manager


def _typed_reading_word(cid: str = "word:synthetic:enter-submit"):
    return {
        "id": cid,
        "content_id": cid,
        "family": "word",
        "title": "思います",
        "reading": "おもいます",
        "meaning": "想；认为",
        "revision": "1",
        "abilities": ["reading"],
        "source_ids": ["test"],
        "instruction": {
            "summary": "想；认为",
            "rule": "五段动词。",
            "steps": [],
            "example": "そう思います。",
            "translation": "我这么认为。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_reading": [
                {
                    "prompt": "思います",
                    "answer": "おもいます",
                    "task": "用平假名写出这个词的读法。",
                    "input_mode": "text",
                    "feedback": "思います读作おもいます。",
                    "strict": True,
                }
            ]
        },
    }


def test_bind_enter_submit_desktop_and_guards(monkeypatch):
    monkeypatch.setattr(ui_components, "current_platform", "windows")
    native = Mock()
    control = SimpleNamespace(value="abc", enabled=True, on_confirm=None, _impl=SimpleNamespace(native=native))
    is_active = [True]
    calls = []

    ui_components.bind_enter_submit(control, calls.append, active=lambda: is_active[0])

    native.setImeOptions.assert_not_called()
    native.setOnEditorActionListener.assert_not_called()

    control.on_confirm(control)
    control.on_confirm(None)
    assert calls == [control, control]

    # Disabled or inactive fields never submit.
    control.enabled = False
    control.on_confirm(control)
    control.enabled = True
    is_active[0] = False
    control.on_confirm(control)
    assert len(calls) == 2


def test_bind_enter_submit_android_ime_actions_dedup_and_dismiss(monkeypatch):
    control, impl, native, manager = _android_field(monkeypatch, value="omoimasu")
    clock = [10.0]
    monkeypatch.setattr(text_layout.time, "monotonic", lambda: clock[0])

    events = []
    manager.hideSoftInputFromWindow.side_effect = lambda token, flags: events.append(("dismiss", token, flags))
    ui_components.bind_enter_submit(control, lambda w: events.append(("submit", w.value)))

    native.setImeOptions.assert_called_once_with(6)  # EditorInfo.IME_ACTION_DONE
    native.setOnEditorActionListener.assert_called_once()
    assert impl._kana_editor_action_listener is native.listener

    # Soft keyboard IME_ACTION_DONE (6) dismisses keyboard BEFORE submitting.
    assert native.listener.onEditorAction(native, 6, None) is True
    assert events == [("dismiss", "tok", 0), ("submit", "omoimasu")]

    # Duplicate KeyEvent/on_confirm within 250ms for the SAME value is ignored.
    clock[0] = 10.05
    impl._on_confirm()
    assert len(events) == 2

    # Editing the text allows immediate submission even within 250ms.
    control.value = "omou"
    clock[0] = 10.10
    assert native.listener.onEditorAction(native, 4, None) is True  # IME_ACTION_SEND
    assert events[-2:] == [("dismiss", "tok", 0), ("submit", "omou")]

    # After >250ms, submitting the same text again is allowed (e.g. after a refusal).
    clock[0] = 10.50
    for action_id, event in (
        (2, None),  # IME_ACTION_GO
        (3, None),  # IME_ACTION_SEARCH
        (5, None),  # IME_ACTION_NEXT
        (0, None),  # IME_ACTION_UNSPECIFIED (soft Enter without KeyEvent)
        (0, _key_event(66, 0)),   # KEYCODE_ENTER ACTION_DOWN
        (0, _key_event(160, 1)),  # KEYCODE_NUMPAD_ENTER ACTION_UP
    ):
        before = len(events)
        assert native.listener.onEditorAction(native, action_id, event) is True
        assert len(events) == before + 2
        clock[0] += 0.30

    # Non-submit IME action (IME_ACTION_NONE=1) or non-Enter key (TAB=61) is NOT consumed.
    before = len(events)
    assert native.listener.onEditorAction(native, 1, None) is False
    assert native.listener.onEditorAction(native, 0, _key_event(61, 0)) is False
    assert len(events) == before

    # Weakref safety: after the widget impl is GC'd, the native listener returns False cleanly.
    listener = native.listener
    control._impl = None
    del impl
    gc.collect()
    assert listener.onEditorAction(native, 6, None) is False


@pytest.mark.parametrize("system_japanese", [False, True])
def test_answer_controls_enter_submits_in_native_and_system_modes(setup_app, system_japanese):
    question = {
        "kind": "vocab_reading",
        "family": "word",
        "input_mode": "text",
        "prompt": "思います",
        "answer": "おもいます",
        "choices": [],
        "strict": True,
    }
    active = [True]
    submitted = []
    field, _controls = answer_controls(
        ui_components,
        question,
        "",
        lambda w: None,
        lambda: active[0],
        system_japanese=system_japanese,
        on_submit=lambda w: submitted.append(w.value),
    )
    field.value = "omoimasu"
    field.on_confirm(field)
    assert submitted == ["omoimasu"]

    field.enabled = False
    field.on_confirm(field)
    field.enabled = True
    active[0] = False
    field.on_confirm(field)
    assert submitted == ["omoimasu"]


def test_learning_question_enter_submits_romaji_refuses_incomplete_and_grades_invalid(learning_app):
    app = learning_app
    app.store.set_setting(
        "learning_preferences_v1",
        {"enabled": ["vocab_reading"], SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION},
    )
    app.learning_store.enroll([
        _typed_reading_word("word:synthetic:enter-submit-1"),
        _typed_reading_word("word:synthetic:enter-submit-2"),
    ])
    for cid in ("word:synthetic:enter-submit-1", "word:synthetic:enter-submit-2"):
        app.learning_store.advance_instruction(cid, "bridge", now=app._test_clock[0], skip_guide=True)
    app._test_clock[0] += timedelta(minutes=11)
    app.continue_learning()
    assert app.page == "learning_question"

    field = course_answer_runtime.input_control(app)
    assert callable(field.on_confirm)

    # Incomplete valid romaji prefix ("s") is refused on Enter and stays on learning_question.
    field.value = "omoimas"
    field.on_change(field)
    field.on_confirm(field)
    assert app.page == "learning_question"
    assert INCOMPLETE_ROMAJI in text_of(app.body)

    # Completing the romaji ("omoimasu") and pressing Enter grades correct -> learning_feedback.
    field.value = "omoimasu"
    field.on_change(field)
    field.on_confirm(field)
    assert app.page == "learning_feedback"

    # Pressing Enter on the old field after leaving learning_question is a clean no-op.
    field.on_confirm(field)
    assert app.page == "learning_feedback"

    # Rate "good" to advance to the next typed reading question, then press Enter on invalid romaji ("omoimasj").
    app.finish_learning_question("good")
    assert app.page == "learning_question"
    field2 = course_answer_runtime.input_control(app)
    field2.value = "omoimasj"
    field2.on_change(field2)
    field2.on_confirm(field2)
    assert app.page == "learning_feedback"
    assert course_answer_runtime.answer_session(app).feedback_view[1]["correct"] is False


def test_learning_question_does_not_bind_enter_when_input_unavailable(learning_app, monkeypatch):
    app = learning_app
    app.store.set_setting(
        "learning_preferences_v1",
        {"enabled": ["vocab_reading"], SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION},
    )
    app.learning_store.enroll([_typed_reading_word("word:synthetic:enter-unavailable")])
    app.learning_store.advance_instruction("word:synthetic:enter-unavailable", "bridge",
                                           now=app._test_clock[0], skip_guide=True)
    app._test_clock[0] += timedelta(minutes=11)
    app.continue_learning()
    assert app.page == "learning_question"
    q = course_answer_runtime.answer_session(app).question
    monkeypatch.setattr(answer_input, "available", lambda question, system_japanese=False, **kw: False)
    app.show_learning_question({"question": q, "draft": {}})
    assert app.page == "learning_question"
    field = course_answer_runtime.input_control(app)
    assert getattr(field, "on_confirm", None) is None


def test_practice_deck_text_question_enter_submits(setup_app):
    answers = []
    model = DeckQuestionModel(
        header="练习",
        progress="1 / 1",
        prompt="ね",
        mode=DeckAnswerMode.TEXT,
        input_hint="输入罗马音",
    )
    widgets = practice_deck_page.deck_question_page(
        model,
        on_answer=answers.append,
        on_reveal=lambda: None,
        on_self_check=lambda knew: None,
        on_leave=lambda: None,
    )
    field = next(w for w in widgets if isinstance(w, View) and w.placeholder == "输入罗马音")
    field.value = "ne"
    field.on_confirm(field)
    assert answers == ["ne"]


def test_kana_romaji_enter_submits_and_ignores_stale_question(preview_app):
    app = preview_app
    render_kana(app, "kana_romaji")
    assert app.page == "question"
    field = _ks.romaji_input(app)
    field.value = "ka"
    field.on_change(field)
    field.on_confirm(field)
    assert app.page == "feedback"
    assert _ks.answer_correct(app) is True

    # Stale field from the previous question cannot submit again.
    checked = []
    original = app.check_answer
    app.check_answer = lambda *a, **kw: checked.append(a) or original(*a, **kw)
    kana_practice_runtime.replace_session(app, question=None)
    field.on_confirm(field)
    assert checked == []
