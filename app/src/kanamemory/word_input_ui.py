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
        reset_selection()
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
        reset_selection()
        if converter and converter.source_input.value:
            converter.source_input.value = converter.source_input.value[:-1]
        elif direct is not None and bar.mode == KEYBOARD:
            direct.value = value()[:-1]
        else:
            edit(value()[:-1])

    def submit(widget=None):
        if not active() or getattr(editor(), "_native_answer_composing", False):
            return
        if direct is not None and bar.mode == KEYBOARD and (direct.value or "") != value():
            typed(direct)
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
        u.use_answer_keyboard(direct)

        def typed(widget, **kwargs):
            if not restoring and active() and bar.mode == KEYBOARD:
                answer = widget.value or ""
                if len(answer) > 10000:
                    clear_native_editor_composition(widget)
                    widget.value = value()
                    app.alert("答案最多 10000 个字符，已保留原答案。请缩短后再输入。")
                    return
                edit(answer)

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

    # The projected Android editor sends its own UTF-16 offsets. Its backing
    # Toga widget does not receive selection-only changes.
    projected = None

    def reset_selection():
        nonlocal projected
        projected = None
        editor()._native_answer_selection = None

    def native_edit(event):
        nonlocal projected
        if not active() or bar.mode != KEYBOARD:
            return
        field = editor()
        text = event["text"][:10000]
        start, end = event.get("start"), event.get("end")
        field._native_answer_selection = None
        projected = (text, start, end) if type(start) is int and type(end) is int else None
        if field.value != text:
            field.value = text
        else:
            app._keystroke_checkpoint()

    editor()._native_answer_edit = native_edit

    def position():
        if not active() or bar.mode != KEYBOARD:
            return None
        try:
            field = editor()
            text = field.value or ""
            if not text or text != (session().word_conversion_source if converter else value()):
                reset_selection()
                return None
            if projected and projected[0] == text:
                return ["source" if converter else "answer", *projected[1:]]
            native = field._impl.native
            return ["source" if converter else "answer", int(native.getSelectionStart()),
                    int(native.getSelectionEnd())]
        except (AttributeError, TypeError, RuntimeError, ValueError):
            return None

    def restore_position(state):
        nonlocal projected
        if not active() or bar.mode != KEYBOARD:
            return
        field = editor()
        text = field.value or ""
        reset_selection()
        # Android offsets count UTF-16 units. Reject split surrogate pairs and invalid positions.
        stops = {0}
        end = 0
        for char in text:
            end += 1 + (ord(char) > 0xffff)
            stops.add(end)
        saved = state.get("spelling_position_v1")
        start = tail = end
        from .kana_practice.session import spelling_draft_digest
        from .session_content import fingerprint
        current = session()
        if (text and isinstance(saved, list) and len(saved) == 6
                and saved[:4] == [current.session_id, current.question_index, fingerprint(question),
                                  "source" if converter else "answer"]
                and state.get("spelling_draft_digest_v1") == spelling_draft_digest(state)
                and current.word_answer == state.get("word_answer")
                and current.word_conversion_source == state.get("word_conversion_source")
                and text == (current.word_conversion_source if converter else current.word_answer)
                and all(type(x) is int and x in stops for x in saved[4:])):
            start, tail = saved[4:]
        field._native_answer_selection = (start, tail)
        try:
            field._impl.native.setSelection(start, tail)
        except (AttributeError, TypeError, RuntimeError, ValueError):
            projected = (text, start, tail)

    label.spelling_position = position

    def restore(state):
        if session().word_conversion_source and converter:
            bar.mode = KEYBOARD
        else:
            bar.mode = initial_mode(default, state.get("word_input_mode"), value())
        render()
        restore_position(state)
        focus()
        refresh(app)

    label.restore_spelling = restore
    label.refresh_spelling = bar.refresh
    label.focus_spelling = focus
    render()
    return [bar.row, bar.menu, body]
