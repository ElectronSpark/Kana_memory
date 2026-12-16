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


@pytest.mark.parametrize("failure", ["manager", "window", "dismiss", "action", "listener"])
def test_ime_failure_keeps_normal_submit_once(monkeypatch, failure):
    control, impl, native, manager = _android_field(monkeypatch, value="answer")
    if failure == "manager":
        native.getContext().getSystemService.return_value = None
    elif failure == "window":
        native.getWindowToken.return_value = None
    elif failure == "dismiss":
        manager.hideSoftInputFromWindow.side_effect = RuntimeError()
    elif failure == "action":
        native.setImeOptions.side_effect = RuntimeError()
    else:
        native.setOnEditorActionListener.side_effect = RuntimeError()
    monkeypatch.setattr(text_layout.time, "monotonic", lambda: 2.0)
    submit = Mock()
    ui_components.bind_enter_submit(control, submit)
    if native.listener is not None:
        assert native.listener.onEditorAction(native, 6, None)
    impl._on_confirm()
    impl._on_confirm()
    submit.assert_called_once_with(control)
    if failure == "window":
        manager.hideSoftInputFromWindow.assert_not_called()
    control.value = "changed"
    submit.side_effect = ValueError("grading failed")
    with pytest.raises(ValueError, match="grading failed"):
        impl._on_confirm()


def test_keyboard_bridge_failure_does_not_break_the_other_companions(monkeypatch):
    field, _, native, _ = _android_field(monkeypatch)
    bridge = Mock()
    bridge.registerCompanion.side_effect = [RuntimeError(), None]
    bridge.ensureVisible.side_effect = RuntimeError()
    monkeypatch.setattr(text_layout, "_keyboard_insets_bridge", lambda: bridge)
    note, buttons = [SimpleNamespace(_impl=SimpleNamespace(native=object())) for _ in range(2)]
    ui_components.bind_keyboard_companion(field, note, buttons)
    ui_components.keep_above_keyboard(field)
    assert bridge.registerCompanion.call_count == 2
    bridge.registerCompanion.assert_called_with(native, buttons._impl.native)
    bridge.ensureVisible.assert_called_once_with(native)


def test_first_frame_drops_ime_submit_without_dismiss_or_debounce(monkeypatch):
    control, _, native, manager = _android_field(monkeypatch, value="ka")
    blocked = [True]
    monkeypatch.setattr(text_layout, "_answer_card_blocked", lambda: blocked[0])
    submit = Mock()
    ui_components.bind_enter_submit(control, submit)
    assert native.listener.onEditorAction(native, 6, None)
    submit.assert_not_called()
    manager.hideSoftInputFromWindow.assert_not_called()
    blocked[0] = False
    assert native.listener.onEditorAction(native, 6, None)
    submit.assert_called_once_with(control)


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


@pytest.mark.parametrize("flag", [{"prompt_visible": False}, {"has_hidden_transcript": True},
                                  {"audio_only": True}, {"audio_text": "ほんをかいました"}])
def test_practice_deck_hides_transcript_in_widgets_and_fallback_text(setup_app, flag):
    from kanamemory.arrangement.sources.deck_course import CourseDeckLane

    q = dict(kind="listening_comprehension", family="word", input_mode="choice", prompt="本を買いました。",
             task="听句子回答：「本を買いました」是谁说的？", choices=["小明", "小王"], answer="小明", **flag)
    texts = CourseDeckLane(None, None).texts(None, q)
    assert not texts.prompt and texts.prompt_view() == []
    assert texts.task == texts.cue()[0] == "听句 · 选答案"
    assert texts.answer == "小明" and texts.audio_text == flag.get("audio_text", "")
    assert q["prompt"] == "本を買いました。"


def test_practice_deck_requires_every_reviewed_block_without_hiding_the_prompt(setup_app):
    from dataclasses import replace
    from kanamemory.arrangement.model import DeckCard
    from kanamemory.arrangement.services.deck_presenter import DeckPresenter
    from kanamemory.arrangement.sources.deck_course import CourseDeckLane
    from kanamemory.question_instruction_ui import control_help

    prompt = "猫来了。"
    q = dict(kind="vocab_usage", family="word", input_mode="reorder", prompt=prompt,
             choices=["来た。", "猫が"], answer="猫が来た。", task="",
             practice=dict(schema_version=1, reviewed=True, task_family="translation_wordbank", scaffold="cued",
                           target_spans=[dict(start=0, end=len(prompt), quote=prompt)]))
    lane = CourseDeckLane(None, None)
    card = DeckCard(None, q, lane.mode(None, q), lane.texts(None, q), 1)
    model = DeckPresenter().question(card, 0)
    assert model.reorder_all_required and model.reorder_cue_index is None
    assert "每块用一次" in control_help(q, "重排 · 不用变形")
    # Keep the control test independent of the annotation widget tree.
    model = replace(model, prompt_view=None, cue=None)
    answers = []
    widgets = practice_deck_page.deck_question_page(
        model, on_answer=answers.append, on_reveal=lambda: None, on_self_check=lambda _: None, on_leave=lambda: None)
    assert any(w.text == model.prompt for w in widgets)
    first, end, submit = (next(w for w in widgets if w.text == label)
                          for label in ("猫が", "来た。", model.submit_caption + "（还差 2 块）"))
    first.on_press(first)
    submit.on_press(submit)
    assert not submit.enabled and not answers
    end.on_press(end)
    submit.on_press(submit)
    assert answers == ["猫が来た。"]


def test_practice_deck_fixed_chip_allows_one_more_copy_and_needs_all_public_slots(setup_app):
    from kanamemory.word_blocks import reorder_filled_prompt
    q = dict(input_mode="reorder", choices=["はい、", "どうぞ。", "はい、"], prompt="はい、 ＿＿ ＿＿")
    model = DeckQuestionModel(header="练习", progress="1 / 1", prompt=q["prompt"], mode=DeckAnswerMode.REORDER,
                              options=tuple(q["choices"]), reorder_cue_index=0,
                              reorder_prompt=lambda parts: reorder_filled_prompt(q, parts))
    answers = []
    widgets = practice_deck_page.deck_question_page(
        model, on_answer=answers.append, on_reveal=lambda: None, on_self_check=lambda _: None, on_leave=lambda: None)
    assert sum(w.text == "はい、" for w in widgets) == 1
    first = next(w for w in widgets if w.text == "はい、")
    end = next(w for w in widgets if w.text == "どうぞ。")
    submit = next(w for w in widgets if w.text == model.submit_caption + "（还差 2 块）")
    first.on_press(first)
    submit.on_press(submit)
    assert not submit.enabled and not answers
    end.on_press(end)
    assert submit.enabled and submit.text == model.submit_caption
    undo = next(w for w in widgets if w.text == model.undo_caption)
    undo.on_press(undo)
    assert not submit.enabled and end.enabled and not first.enabled
    end.on_press(end)
    submit.on_press(submit)
    assert answers == ["はい、どうぞ。"]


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
