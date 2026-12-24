"""Kana drills keep their original fixed/partial table and conversion policy."""
from . import kana_practice_runtime as practice
from .spelling_input import KEYBOARD, TABLE, TAP, SpellingDeck, default_mode, initial_mode
from .spelling_input_ui import ModeBar, TapPad, clear_native_editor_composition, mark
from .native_answer_ui import refresh


def word_pad(app, u, question, label, keyboard, conversion):
    def session():
        return practice.kana_session(app)

    def value():
        return session().word_answer

    converter = app._word_converter
    default = default_mode(app.store)
    body = u.col()
    pad = None
    direct = None
    restoring = False

    def active():
        return (app.page == "word_question" and session().question is question
                and practice.word_answer_label(app) is label)

    def occupied():
        return value() or (converter and converter.source_input.value)

    def display(answer):
        practice.replace_session(app, word_answer=answer)
        practice.set_word_answer_text(app, u.wrapped(answer or "＿", columns=18))
        bar.refresh()

    def edit(answer):
        display(answer)
        app._keystroke_checkpoint()

    def clear():
        answer = value()
        source = converter.source_input.value if converter else ""
        current = session()
        clear_native_editor_composition(editor())
        if converter:
            converter.restore("", current.word_conversion_convention)
            practice.set_word_conversion(app, source="", convention=current.word_conversion_convention,
                                         used=current.word_used_conversion)
        if direct is not None:
            direct.value = ""
        display("")
        if pad:
            pad.refresh()
        app._checkpoint()

        def restore():
            nonlocal restoring
            if converter:
                converter.restore(source, current.word_conversion_convention)
                practice.set_word_conversion(app, source=source, convention=current.word_conversion_convention,
                                             used=current.word_used_conversion)
            elif direct is not None and bar.mode == KEYBOARD:
                restoring = True
                try:
                    direct.value = answer
                finally:
                    restoring = False
            display(answer)
            if pad:
                pad.refresh()
            app._checkpoint()

        return restore

    def editor():
        return converter.source_input if converter else direct

    def focus(user=False):
        if bar.mode == KEYBOARD:
            u.focus_answer(editor(), lambda: active() and bar.mode == KEYBOARD, user_initiated=user)

    def switch(mode):
        if mode != KEYBOARD and editor() is not None:
            u.dismiss_keyboard(editor())
        render()
        focus(True)

    bar = ModeBar(u, default, active=active, occupied=occupied, select=switch, clear=clear)

    def back(widget):
        if not active():
            return
        if converter and converter.source_input.value:
            converter.source_input.value = converter.source_input.value[:-1]
        elif direct is not None and bar.mode == KEYBOARD:
            direct.value = value()[:-1]
        else:
            edit(value()[:-1])

    def submit(widget=None):
        if not active() or getattr(editor(), "_native_answer_composing", False):
            return
        if converter and converter.source_input.value:
            converter.commit_value()
            if converter.source_input.value or not active():
                return
        if value():
            if bar.mode == KEYBOARD:
                u.dismiss_keyboard(editor())
            app.check_answer(value())

    if converter:
        previous = converter.changed

        def notify(*args):
            if bar.mode != KEYBOARD or not active():
                return False
            result = previous(*args)
            bar.refresh()
            return result

        converter.changed = notify
    else:
        # A prompt displaying romaji must never convert a copy of its own cue.
        direct = u.toga.TextInput(placeholder="用系统键盘输入假名", style=u.text_style(font_size=18))

        def typed(widget, **kwargs):
            if not restoring and active() and bar.mode == KEYBOARD:
                edit((widget.value or "")[:10000])

        direct.on_change = typed
    u.bind_enter_submit(editor(), submit, active=lambda: active() and bar.mode == KEYBOARD)

    submit_button = u.button("提交答案", submit, primary=True)
    mark(submit_button, advance="submit", weight=4)
    keyboard._native_answer_dock = True

    def render():
        nonlocal pad, restoring
        body.clear()
        bar.reset_tools()
        practice.replace_session(app, word_input_mode=bar.mode)
        if bar.mode == TAP:
            if pad is None:
                deck = SpellingDeck([question.answer], seed=session().attempt_key)
                pad = TapPad(u, deck, active=lambda: active() and bar.mode == TAP, value=value, edit=edit)
            pad.refresh()
            bar.tap_tools(pad)
            body.add(label, pad.panel)
        else:
            backspace = mark(u.button("删除末字", back, compact=True, flex=1, font_size=12), repeatable=True)
            bar.edit_tools(mark(backspace, key="spelling.undo"))
            if bar.mode == TABLE:
                body.add(label, submit_button, keyboard)
            elif converter:
                body.add(label, *conversion)
            else:
                restoring = True
                try:
                    direct.value = value()
                finally:
                    restoring = False
                body.add(direct)
        if bar.mode != TABLE:
            body.add(submit_button)
        bar.refresh()

    def restore(state):
        if session().word_conversion_source and converter:
            bar.mode = KEYBOARD
        else:
            bar.mode = initial_mode(default, state.get("word_input_mode"), value())
        render()
        focus()
        refresh(app)

    label.restore_spelling = restore
    label.refresh_spelling = bar.refresh
    label.focus_spelling = focus
    render()
    return [bar.row, bar.menu, body]
