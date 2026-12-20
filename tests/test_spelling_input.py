"""Short offline drills and Android answer controls. No live learner data."""
from datetime import timedelta
from unittest.mock import Mock

import pytest

from kanamemory import ui_components as ui
from kanamemory.answer_input import SETTING as JAPANESE
from kanamemory.learning.service import LearningViewService
from kanamemory.spelling_input import (KEYBOARD, MODES, SETTING, TABLE, TAP, SpellingDeck, beats,
                                        course_readings, initial_mode)
from support import course_support as course
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401
from support.learning_store_fixtures import item, question


@pytest.mark.parametrize("answer", ["おかあさん", "がっこう", "としょかん", "コーヒー", "びょういん", "さっか", "てがみ", "さか"])
def test_neighbors_are_available_even_with_one_non_vowel_kana_missing_or_repeated(answer):
    sounds = beats(answer)
    for seed in range(24):
        deck = SpellingDeck([answer], seed=seed)
        for i in range(len(sounds)):
            for variant in (sounds[:i] + sounds[i + 1:], sounds[:i] + [sounds[i]] + sounds[i:]):
                prefix = ""
                for key in variant:
                    assert key in deck.panel(prefix)
                    prefix += key
        previous = ()
        for i in range(len(sounds) + 6):
            prefix = "".join(sounds[:i]) + "ん" * max(0, i - len(sounds))
            main = deck.panel(prefix)
            extra = deck.panel(prefix, more=True)
            assert len(main) == len(extra) == 6 and len(set(main + extra)) == 12
            assert main == deck.panel("た" * i)
            if previous:
                assert len(set(main) & set(previous)) == 4
                assert all(k not in main or main[j] == k for j, k in enumerate(previous))
            previous = main


def test_same_depth_same_slots_and_no_exhaustion_or_regrading():
    deck = SpellingDeck(["おかあさん"], ["おかさん"], seed=98)
    assert deck.panel("おかあ") == deck.panel("おあさ") == deck.panel("おかか")
    assert {"さ", "ん", "あ"} <= set(deck.panel("おかあ"))
    assert beats("きょうっコーヒー") == ["きょ", "う", "っ", "コ", "ー", "ヒ", "ー"]
    original = deck.panel("おあ", more=True)
    assert len(deck.panel("な" * 81)) == 6
    assert deck.panel("おあ", more=True) == original
    assert deck.panel("おあ") == SpellingDeck(["おかあさん"], ["おかさん"], seed=98).panel("おあ")


def test_short_variant_padding_never_crowds_out_later_spellings():
    endings = "あいうえおかきくけこさし"
    paths = list("たちつてとなにぬねのはひふへほ") + ["ながい" + key for key in endings]
    for seed in range(12):
        deck = SpellingDeck(paths, seed=seed)
        main = deck.panel("ながい")
        assert deck.panel("まちが") == main
        assert set(main + deck.panel("ながい", more=True)) == set(endings)


def test_variants_and_non_spelling_tasks():
    deck = SpellingDeck(["にほん", "にっぽん", "ニホン"], ["にほ"], seed=4)
    for path in ("にほん", "にっぽん", "ニホン"):
        for i, key in enumerate(path):
            assert key in deck.panel(path[:i]) + deck.panel(path[:i], more=True)
    assert course_readings({"kind": "grammar_cloze", "input_mode": "text", "answer": "あ"}) is None
    assert course_readings({"kind": "vocab_reading", "input_mode": "choice", "answer": "あ"}) is None
    assert initial_mode(TAP, None, "ky") == KEYBOARD
    assert initial_mode(KEYBOARD, TAP, "きゃ") == TAP
    assert initial_mode(KEYBOARD, TABLE, "") == KEYBOARD
    assert initial_mode(TAP, {}, "あ") == TABLE


def _press(root, text):
    button = next(n for n in descendants(root) if n.on_press and n.text == text)
    assert button.enabled
    button.on_press(button)
    return button


def _android(monkeypatch):
    monkeypatch.setattr(ui, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(ui, "speaker_button", lambda handler, description="播放读音": ui.button(description, handler))
    for name in ("focus_answer", "dismiss_keyboard", "keep_above_keyboard", "bind_enter_submit"):
        monkeypatch.setattr(ui, name, Mock())


def _put(app):
    kind = "vocab_reading"
    cid = "word:synthetic:spelling"
    when = app._test_clock[0] - timedelta(days=2)
    app.store.set_setting("learning_preferences_v1", {"enabled": [kind]})
    learn = app.learning_store
    learn.enroll(item(cid, family="word", title="お母さん", reading="おかあさん", abilities=["reading"]), now=when)
    learn.advance_instruction(cid, "intro_done", now=when)
    learn.advance_instruction(cid, "guide_correct", now=when)
    learn.append_questions(question(cid, "spell-1", kind=kind, family="word", ability="reading",
        input_mode="text", prompt="友達のお母さんは先生です。", task="标记部分怎么读？", answer="おかあさん",
        choices=[], strict=True, feedback="合成结果"), now=when + timedelta(days=1))


@pytest.mark.parametrize("system", [False, True])
def test_android_single_mode_lock_clear_resume_and_submit(learning_app, monkeypatch, system):
    _android(monkeypatch)
    app = learning_app
    _put(app)
    app.store.set_setting(JAPANESE, {"system_japanese": system})
    service = LearningViewService(app.store, app.learning_store)
    assert service.spelling_mode() == KEYBOARD
    service.set_spelling_mode(TAP)
    assert service.spelling_mode() == TAP
    assert service.system_japanese() == system

    def open_page():
        app.show_learning_question(app.learning_store.current(["vocab_reading"]))
        return course.answer_field(app)

    field = open_page()
    assert field.readonly and field.spelling_mode == TAP
    press = lambda key: _press(app.body, key)
    assert "清音" not in course.captions(app)
    toggle = press("点选拼写 ▾")
    assert set(MODES.values()) <= set(course.captions(app))
    stale = press("键盘输入")
    assert not field.readonly and "换一组" not in course.captions(app)
    course.type_into(field, "k")
    assert not toggle.enabled
    toggle.on_press(toggle)
    stale.on_press(stale)
    assert field.value == "k" and field.spelling_mode == KEYBOARD
    press("清空")
    assert toggle.enabled and field.value == ""
    press("键盘输入 ▾")
    press("假名表")
    assert field.readonly and "换一组" not in course.captions(app)
    press("あ")
    assert field.value == "あ" and not toggle.enabled
    press("退格")
    assert toggle.enabled
    press("假名表 ▾")
    press("点选拼写")
    assert "清音" not in course.captions(app)
    press("お")
    old = press("か")
    assert field.value == "おか" and not toggle.enabled
    service.set_spelling_mode(KEYBOARD)
    field = open_page()
    assert field.value == "おか" and field.spelling_mode == TAP
    old.on_press(old)
    assert field.value == "おか"
    for key in "あさん":
        press(key)
    assert field.value == "おかあさん" and "换一组" in course.captions(app)
    assert app.learning_store.get_question("spell-1")["result"] is None
    press("提交")
    result = app.learning_store.get_question("spell-1")["result"]
    assert result["answered_text"] == "おかあさん" and result["correct"]
    assert app.store.get_setting(SETTING) == KEYBOARD


def test_tap_pad_undo_whole_sound_and_restore_other_panel(setup_app):
    from kanamemory.spelling_input_ui import TapPad
    value = [""]
    pad = TapPad(ui, SpellingDeck(["びょういん"], seed=6), active=lambda: True,
                 value=lambda: value[0], edit=lambda text: value.__setitem__(0, text))
    _press(pad.panel, "びょ")
    _press(pad.tools, "退格")
    assert value == [""]
    _press(pad.tools, "换一组")
    previous = [b.text for b in descendants(pad.panel) if b.on_press]
    _press(pad.panel, previous[-1])
    _press(pad.tools, "退格")
    assert value == [""] and [b.text for b in descendants(pad.panel) if b.on_press] == previous

@pytest.mark.parametrize("kind", ["word_kana", "word_meaning_kana"])
def test_word_drill_lock_applies_to_pending_and_committed_text(question_app, monkeypatch, kind):
    from kanamemory import app as module
    from kanamemory.domain import Question
    from support import kana_support as ks
    from kanamemory import kana_practice_runtime as practice
    _android(monkeypatch)
    monkeypatch.setattr(module, "current_platform", "android")
    app = question_app
    app.store.get_setting.side_effect = lambda key, default=None: TAP if key == SETTING else default
    app._keystroke_checkpoint = Mock()
    app.question_notice = View()
    app.flush_kana_draft = Mock()
    app.repo.get_word.return_value = None
    app.check_answer = Mock()
    q = Question("word-test", kind, "hiragana", "", "きょう", options=["き", "ょ", "う", "か"],
                 audio_text="きょう", metadata={"romaji": "kyou", "meaning_hint": "today", "word_table": "partial"})
    ks.set_question(app, q)
    app.show_word_question("合成")
    def press(text):
        return _press(app.body, text)
    press("きょ")
    assert practice.kana_session(app).word_answer == "きょ"
    press("退格")
    assert not practice.kana_session(app).word_answer
    toggle = press("点选拼写 ▾")
    press("假名表")
    press("き")
    assert not toggle.enabled
    press("清空")
    assert not practice.kana_session(app).word_answer
    press("假名表 ▾")
    press("键盘输入")
    if kind == "word_kana":
        editor = app._word_converter.source_input
        editor.value = "k"
        editor.on_change(editor)
        assert not toggle.enabled
        press("提交答案")
        app.check_answer.assert_not_called()
    else:
        editor = next(n for n in descendants(app.body) if n.placeholder == "用系统键盘输入假名")
        editor.value = "あ"
        editor.on_change(editor)
        assert not toggle.enabled
    press("清空")
    assert toggle.enabled and not editor.value and not practice.kana_session(app).word_answer
    press("键盘输入 ▾")
    press("点选拼写")
    press("きょ")
    press("う")
    press("提交答案")
    app.check_answer.assert_called_once_with("きょう")

def test_settings_picker_and_nonempty_draft_guard(learning_app, monkeypatch):
    app = learning_app
    _android(monkeypatch)
    app.show_learning_settings()
    picker = next(v for v in descendants(app.body) if v.items == list(MODES.values()))
    assert picker.value == MODES[KEYBOARD]
    picker.value = MODES[TABLE]
    picker.on_change(picker)
    assert app.store.get_setting(SETTING) == TABLE
    _put(app)
    app.show_learning_question(app.learning_store.current(["vocab_reading"]))
    field = course.answer_field(app)
    assert field.spelling_mode == TABLE and field.readonly
    picker.value = MODES[TAP]
    picker.on_change(picker)
    assert app.store.get_setting(SETTING) == TABLE
    _press(app.body, "假名表 ▾")
    _press(app.body, "键盘输入")
    _press(app.body, "键盘输入 ▾")
    stale = next(n for n in descendants(app.body) if n.text == "点选拼写")
    course.type_into(field, " ")
    stale.on_press(stale)
    assert field.spelling_mode == KEYBOARD and field.value == " "
    _press(app.body, "清空")
    assert field.value == "" and "键盘输入 ▾" in course.captions(app)
