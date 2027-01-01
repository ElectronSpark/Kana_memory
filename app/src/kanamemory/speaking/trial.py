"""Small independent host for a voluntary, ungraded practice round.

Nothing registers this panel as a course or restores a previous recording.
The caller owns page navigation and must close the trial before leaving it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable, Callable

from .catalogue import Card, taught_cards
from .microphone import Microphone, preflight
from .panel import Mode, Reflection, mount


_BLOCKED = {
    Microphone.OFF: "当前无法录音。可跳过或退出练习。",
    Microphone.UNDECLARED: "此版本未声明录音权限，可退出继续学习。",
    Microphone.ABSENT: "设备未提供麦克风功能，可退出继续学习。",
    Microphone.UNAVAILABLE: "麦克风当前不可用，可稍后再试或退出练习。",
    Microphone.UNKNOWN: "无法确认麦克风是否可用，本次不录音。",
}


@dataclass(frozen=True)
class Reference:
    """Only supply an audited local player bound to the exact presented card."""
    card: Card
    play: Callable[[], Awaitable[bool]]


class Trial:
    def __init__(self, app, ui, *, taught, seen_examples=(), current, leave,
                 recording_available=False, reference_for=None, decoder=None, course_id=None):
        self.widget = ui.col()
        self._app, self._ui = app, ui
        self._current, self._leave = current, leave
        self._available = recording_available is True
        self._reference_for, self._decoder = reference_for, decoder
        self._cards = tuple(card for card in taught_cards(taught, seen_examples)
                            if course_id is None or card.course_id == course_id)
        self._index = -1
        self._generation = 0
        self._panel = None
        self._closed = False
        self.widget.add(ui.label("开口练习 · 自愿参加，不计分", size=18, bold=True))
        if self._cards:
            self.widget.add(ui.label("开启练习后，仍需单独点录音。随时可以退出。", size=15))
            self._button("开启练习", self.start, primary=True)
        else:
            self.widget.add(ui.label("暂时没有符合条件的已学内容。", size=15))
        self._button("返回", self._exit)

    def start(self):
        """A host with its own explicit opt-in button may start the round once."""
        if self._index == -1 and self._cards and self._live(self._generation):
            self._next()

    def _live(self, generation):
        if self._closed or generation != self._generation:
            return False
        try:
            return self._current() is True
        except Exception:
            return False

    def _button(self, text, callback, primary=False):
        generation = self._generation

        def pressed(widget):
            if self._live(generation):
                callback()
            elif generation == self._generation:
                self.close()

        self.widget.add(self._ui.button(text, pressed, primary=primary))

    def _retire(self):
        self._generation += 1
        panel, self._panel = self._panel, None
        if panel is not None:
            panel.close()
        self.widget.clear()

    def close(self):
        if not self._closed:
            self._closed = True
            self._retire()
            self._leave = self._decoder = self._reference_for = None

    def _exit(self):
        leave = self._leave
        self.close()
        if leave is not None:
            leave()

    def _reference(self, card):
        if self._reference_for is None:
            return None
        try:
            ref = self._reference_for(card)
        except Exception:
            return None
        if not isinstance(ref, Reference) or ref.card != card or not callable(ref.play):
            return None

        async def play():
            if await ref.play() is not True:
                raise RuntimeError("Reference did not finish")

        return play

    def _next(self):
        self._retire()
        self._index += 1
        if self._index >= len(self._cards):
            self._exit()
            return
        generation = self._generation
        card = self._cards[self._index]
        self.widget.add(self._ui.label(
            f"{self._index + 1} / {len(self._cards)} · {card.prompt.mode.value}", size=15))
        state = preflight(self._app, enabled=self._available)
        reference = self._reference(card) if state.usable else None
        if not state.usable:
            self.widget.add(self._ui.label(_BLOCKED[state], size=16))
        elif card.prompt.mode is Mode.REPEAT and reference is None:
            self.widget.add(self._ui.label("没有可用的示范音，本次跟读不可用。", size=16))
        else:
            def leave(note):
                if generation != self._generation:
                    return
                if not self._live(generation):
                    self.close()
                    return
                if note.reflection is Reflection.SKIP:
                    self._exit()
                else:
                    # Reflection lives only in this transition, never in course history.
                    self._next()

            self._panel = mount(
                self._app, self._ui, card.prompt, enabled=True, reference=reference,
                decoder=self._decoder, current=lambda: self._live(generation), leave=leave,
            )
            if self._panel is None:
                self.widget.add(self._ui.label("本机录音暂不可用。", size=16))
            else:
                if state is Microphone.REQUEST:
                    self.widget.add(self._ui.label("首次录音需授权。允许后请再点录音。", size=14))
                if reference is None:
                    self.widget.add(self._ui.label("暂无示范音，可自行朗读。", size=14))
                self.widget.add(self._panel.widget)
        if self._index + 1 < len(self._cards):
            self._button("下一题", self._next)
        self._button("退出练习", self._exit)
