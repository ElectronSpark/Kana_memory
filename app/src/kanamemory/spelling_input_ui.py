"""Shared compact switch and six-key pad for native spelling exercises."""
from .spelling_input import KEYBOARD, MODES, TABLE, TAP, SpellingDeck, beats, initial_mode
from .ui_components import clear_native_editor_composition, mark_native_answer as mark


class ModeBar:
    """Keep the chooser collapsed. Recheck the actual draft even for deferred callbacks."""

    def __init__(self, u, mode, *, active, occupied, select, clear):
        self.mode, self._active, self._occupied = mode, active, occupied
        self._select, self._clear = select, clear
        self._u = u
        self.toggle = u.button("", self._toggle, compact=True, font_size=13, flex=2)
        self.clear = u.button("清空", self._erase, compact=True, font_size=13, flex=1)
        self.menu = u.col()
        self.tools = u.row(flex=2.5)
        self.row = u.row(self.toggle, self.tools, self.clear)
        self.row._native_answer_dock = True
        self.menu._native_answer_dock = True
        mark(self.toggle, key="spelling.mode", weight=2)
        self._restore = None
        mark(self.clear, style="quiet", same_caption=True, key="spelling.clear")
        self.refresh()

    def reset_tools(self):
        self.tools.clear()
        mark(self.row, children=None)

    def tap_tools(self, pad):
        self.tools.add(pad.tools)
        mark(self.row, children=(self.toggle, pad.previous, pad.more, self.clear, pad.undo))

    def edit_tools(self, *buttons):
        self.tools.add(*buttons)
        mark(self.row, children=(self.toggle, *buttons[:-1], self.clear, buttons[-1]))

    def refresh(self):
        locked = bool(self._occupied())
        if locked:
            self._restore = None
        self.toggle.enabled = not locked
        self.clear.enabled = locked or self._restore is not None
        self.clear.text = "撤销清空" if self._restore else "清空"
        caption = MODES[self.mode] + ("" if locked else " ▾")
        if self.toggle.text != caption:
            self.toggle.text = caption
        if locked and self.menu.children:
            self.menu.clear()

    def _toggle(self, widget):
        if not self._active() or self._occupied():
            return
        if self.menu.children:
            self.menu.clear()
            return
        row = self._u.row()

        def choose(button, mode):
            if (not self._active() or self._occupied() or row not in self.menu.children
                    or button not in row.children):
                return
            self.menu.clear()
            if mode != self.mode:
                self._restore = None
                self.mode = mode
                self.refresh()
                self._select(mode)

        for mode in MODES:
            row.add(self._u.button(MODES[mode], lambda w, m=mode: choose(w, m),
                                   compact=True, selected=mode == self.mode, font_size=12, flex=1))
        self.menu.add(row)

    def _erase(self, widget):
        if not self._active():
            return
        if self._occupied():
            self._restore = self._clear()
        elif self._restore:
            restore, self._restore = self._restore, None
            restore()
        self.refresh()


class TapPad:
    """The six buttons stay mounted across taps. Never schedule a second wave of keys."""

    def __init__(self, u, deck, *, active, value, edit):
        self.deck, self.active, self.value, self.edit = deck, active, value, edit
        self._extra = 0
        self._buttons = [u.button("", self._press, compact=True, text_role="study", flex=1,
                                  font_size=18, height=60, margin=3) for _ in range(6)]
        for index, button in enumerate(self._buttons):
            mark(button, key=f"spelling.key.{index}", repeatable=True, same_caption=True)
        self.panel = u.col(*(u.row(*self._buttons[i:i + 3]) for i in (0, 3)))
        mark(self.panel, layout="grid", children=tuple(self._buttons), layout_args={"columns": 3})
        self.panel._native_answer_dock = True
        self.previous = u.button("上一组", self._swap, compact=True, flex=1, font_size=12)
        mark(self.previous, key="spelling.previous", style="quiet", size=14, repeatable=True, same_caption=True)
        self.more = u.button("", self._swap, compact=True, flex=1, font_size=12)
        mark(self.more, key="spelling.group", repeatable=True, same_caption=True)
        self.undo = u.button("退格", self._undo, compact=True, flex=1, font_size=12)
        mark(self.undo, key="spelling.undo", style="secondary", weight=1, repeatable=True)
        self.tools = u.row(self.previous, self.more, self.undo)
        self._history = []
        self.refresh()

    def refresh(self):
        text = self.value()
        if len(self._history) > len(text):
            self._history.clear()
        self._extra = 0
        self._render()

    def _render(self):
        value = self.value()
        choices = self.deck.panel(value, more=self._extra)
        for button, key in zip(self._buttons, choices):
            if button.text != key:
                button.text = key
        count = self.deck.panel_count(value)
        self.more.text = f"{self._extra + 1}/{count} →"
        self.undo.enabled = bool(value)

    def snapshot(self):
        return tuple(self._history), self._extra

    def restore(self, snapshot):
        history, self._extra = snapshot
        self._history[:] = history
        self._render()

    def _swap(self, widget):
        if self.active():
            step = -1 if widget is self.previous else 1
            self._extra = (self._extra + step) % self.deck.panel_count(self.value())
            self._render()

    def _press(self, widget):
        if not self.active() or widget not in self._buttons:
            return
        old, key = self.value(), widget.text
        if len(old) + len(key) > 10000:
            return
        self._history.append((len(old), key, self._extra))
        self.edit(old + key)
        self.refresh()

    def _undo(self, widget):
        if not self.active() or not (value := self.value()):
            return
        extra = 0
        if self._history and value[self._history[-1][0]:] == self._history[-1][1]:
            length, _, extra = self._history.pop()
        else:
            length = len(value) - len(beats(value)[-1])
            self._history.clear()
        self.edit(value[:length])
        self._extra = extra
        self._render()


def course_pad(u, field, state, spec, *, edit, active, changed, script, refresh_preview, scope, public, actions,
               inline_erase=None):
    """Own only input controls. Preview, submission and persistence remain with the answer field."""
    from .answer_input import BASIC, VOICED, SMALL, SYMBOLS, EXTRA, katakana
    from .kana_keyboard_ui import key_table
    from .question_instruction_ui import reading_editor_by_prompt
    from .text_layout import font_scale, narrow_controls

    default, saved, paths, seed = spec
    inline = inline_erase is not None
    reading = not inline and reading_editor_by_prompt(u, field.kana_question)
    # Older inline drafts predate the switch and were edited from the keyboard.
    mode = initial_mode(default, KEYBOARD if inline and saved is None else saved, field.value or "")
    holder = u.col()
    pad = None

    def live():
        return active() and field.enabled

    def value():
        return field.value or ""

    def clear():
        previous = value()
        original = pad if bar.mode == TAP else None
        snapshot = original.snapshot() if original is not None else None

        def replace(text):
            clear_native_editor_composition(field)
            edit(text)
            if pad is not None:
                pad.refresh()

        replace("")
        def restore():
            replace(previous)
            if original is not None and pad is original and bar.mode == TAP and value() == previous:
                original.restore(snapshot)

        return restore

    def switch(_mode):
        render()
        changed(field)
        if bar.mode == KEYBOARD:
            u.focus_answer(field, lambda: live() and bar.mode == KEYBOARD, user_initiated=True)
        else:
            u.dismiss_keyboard(field)

    bar = ModeBar(u, mode, active=live, occupied=value, select=switch, clear=clear)
    field.spelling_refresh = bar.refresh
    group = "清音"

    def tab(name):
        nonlocal group
        if live() and bar.mode == TABLE:
            group = name
            render()

    def delete(_widget):
        if live() and bar.mode == TABLE:
            edit(value()[:-1])

    def table():
        groups = {"清音": BASIC, "浊音": VOICED, "小字": SMALL + "ー", "符号": SYMBOLS + EXTRA}
        if public:
            groups["题干用字"] = public
        chars = groups[group]
        if state["script"] == "katakana" and group in ("清音", "浊音", "小字"):
            chars = katakana(chars)
        tabs = [u.button(name, lambda w, k=name: tab(k), selected=name == group,
                         font_size=12, compact=True, flex=1) for name in groups]
        cols = 3 if narrow_controls() or len(tabs) > 4 else 4
        for start in range(0, len(tabs), cols):
            row = u.row(*tabs[start:start + cols])
            row._native_answer_dock = True
            holder.add(row)
        keys, height, _ = key_table(u, list(chars), lambda k: edit(value() + k)
                                    if live() and bar.mode == TABLE and keys is field.spelling_keys else None,
                                    scale=font_scale())
        field.spelling_keys = keys
        scroll = u.toga.ScrollContainer(content=keys, horizontal=True, vertical=False,
                                        style=u.Pack(height=height, margin_bottom=6))
        scroll._native_answer_dock = True
        holder.add(scroll)

    def render():
        nonlocal pad
        holder.clear()
        bar.reset_tools()
        field.spelling_keys = None
        field.spelling_mode = bar.mode
        if reading:
            mark(field, above_keys=bar.mode == TABLE)
        if field.readonly != (bar.mode != KEYBOARD):
            field.readonly = bar.mode != KEYBOARD
            if inline:
                from .inline_gap_ui import use_latin_keyboard
                from .text_layout import wrap_editor
                wrap_editor(field)
                if field.kana_only and not field.readonly:
                    use_latin_keyboard(field)
        state["group"] = "罗马音" if bar.mode == KEYBOARD else group
        if inline:
            field.placeholder = "罗马音" if bar.mode == KEYBOARD else "かな"
        elif bar.mode == KEYBOARD:
            field.placeholder = f"{scope}（罗马音或假名）" if scope else "输入罗马音或假名"
        else:
            field.placeholder = scope or "点选下方假名"
        if bar.mode == TAP:
            if pad is None:
                pad = TapPad(u, SpellingDeck(*paths, seed=seed), active=lambda: live() and bar.mode == TAP,
                             value=value, edit=edit)
            pad.refresh()
            bar.tap_tools(pad)
            holder.add(pad.panel)
        elif bar.mode == TABLE:
            bar.edit_tools(script, mark(u.button("退格", delete, compact=True, flex=1, font_size=12),
                                       key="spelling.undo", repeatable=True))
            if actions:
                holder.add(*actions)
            table()
        else:
            if inline:
                bar.edit_tools(script, mark(u.button("⌫", inline_erase, compact=True, flex=1), repeatable=True))
            else:
                bar.tools.add(script)
        if bar.mode != TABLE and actions:
            holder.add(*actions)
        bar.refresh()
        refresh_preview()

    field.spelling_render = render
    render()
    return bar.row, bar.menu, holder
