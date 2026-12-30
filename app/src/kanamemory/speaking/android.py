"""Adapter for an explicitly mounted foreground practice page.

The page owner must call close before navigation, before granting any other
audio client access, and when disabling practice. No import-time Android work.
"""
from __future__ import annotations

import asyncio
from time import monotonic

from ..draft_debounce import create_task_awake, loop_scheduler
from .microphone import Microphone, preflight
from .session import Result, Session, Stage

_BRIDGE = "org.example.kanamemory.KanaSpeaking"


class AndroidPort:
    def __init__(self, app, reference, current, clock=monotonic):
        self.app, self.reference, self.current = app, reference, current
        self._clock = clock
        self._task = None
        self._native = self._events = None
        self._activity = None
        self._view = self._attachment = None
        self.session = None
        self._serial = None

    def bind(self, decoder, root):
        c = self.app.platform._jclass
        self._activity = c("org.beeware.android.MainActivity").singletonThis
        if self._activity is None or not self._microphone().usable:
            raise PermissionError("Microphone unavailable")
        owner = self

        class Events(self.app.platform._dynamic_proxy(c(_BRIDGE + "$Events"))):
            # Java sends all callbacks on the activity thread. Never queue
            # capture from here or keep raw platform results in a log.
            def permission(self, token, granted):
                owner._deliver("permission", token, granted is True)

            def captured(self, token, valid, silent):
                owner._deliver("captured", token, valid=valid is True, silent=silent is not False)

            def replayed(self, token, success):
                if owner.session is not None and owner.session.view.stage is Stage.REPLAY:
                    owner._mark_quiet()
                owner._deliver("played", token, success is True)

            def recognized(self, token, text, ambiguous):
                final = None if text is None else Result(str(text), ambiguous is not False)
                owner._deliver("recognized", token, final)

            def interrupted(self):
                owner._deliver("pause")
                owner._deliver("resume")

            def visibility(self, resumed):
                owner._deliver("resume" if resumed is True else "pause")

        self._events = Events()
        self._native = c(_BRIDGE)(self._activity, self._events, decoder)
        if root is not None:
            self._watch(root._impl.native)

    def _watch(self, view):
        """A removed widget must stop collection even if a navigation hook was missed."""
        platform = self.app.platform
        interface = platform._jclass("android.view.View$OnAttachStateChangeListener")
        owner = self

        class Attachment(platform._dynamic_proxy(interface)):
            def onViewAttachedToWindow(self, native):
                pass

            def onViewDetachedFromWindow(self, native):
                if owner.session is not None:
                    owner.session.close()

        self._view, self._attachment = view, Attachment()
        view.addOnAttachStateChangeListener(self._attachment)

    def _active(self):
        if self.session is None or self.session.view.stage is Stage.CLOSED:
            return False
        try:
            return self.current() is True
        except Exception:
            return False

    def _deliver(self, name, *args, **kwargs):
        if self.session is None:
            return
        if not self._active():
            self.session.close()
            return
        getattr(self.session, name)(*args, **kwargs)

    def _guard(self):
        if not self._active():
            raise RuntimeError("Inactive speech page")

    def _foreground(self):
        self._guard()
        view = self._view
        if view is not None and (view.isAttachedToWindow() is not True
                                 or view.isShown() is not True
                                 or view.hasWindowFocus() is not True):
            raise RuntimeError("Inactive speech window")

    def _microphone(self):
        return preflight(self.app, enabled=True, owner=self._activity)

    def permitted(self):
        self._foreground()
        state = self._microphone()
        if not state.usable:
            raise PermissionError("Microphone unavailable")
        value = self._native.permitted()
        expected = state is Microphone.GRANTED
        if value is not expected:
            raise PermissionError("Inconsistent microphone permission")
        return value

    def request(self, token):
        self._foreground()
        if getattr(self.app, "_speaking_access", None) is not None:
            # The explicit trial switch accepts only an existing grant.
            raise PermissionError("Pre-authorized trial lost microphone access")
        if self._microphone() is not Microphone.REQUEST:
            raise PermissionError("Cannot request permission")
        self._native.request(token)

    def example(self, token):
        if self.reference is None:
            raise RuntimeError("No reference available")
        self._output_idle()
        app = self.app

        async def play():
            task = asyncio.current_task()
            if self._task is not task:
                return
            success = False
            try:
                if self._active() and self._serial == app._audio_serial:
                    await self.reference()
                    success = self._serial == app._audio_serial
            except Exception:
                pass
            finally:
                if self._task is task:
                    self._task = None
                    self._mark_quiet()
                    self._deliver("played", token, success)

        self._task = create_task_awake(app.loop, play())

    def _mark_quiet(self):
        # A new card or a restored page creates a new port during this interval.
        self.app._speaking_quiet_until = self._clock() + 0.3

    def _output_idle(self):
        self._foreground()
        platform = self.app.platform
        if (self._task is not None or self._clock() < getattr(self.app, "_speaking_quiet_until", 0.0)
                or getattr(platform, "_current_utterance", None) is not None
                or getattr(platform, "_recording", None) is not None):
            raise RuntimeError("Audio busy")
        self._serial = self.app._audio_serial = getattr(self.app, "_audio_serial", 0) + 1

    def capture(self, token, seconds):
        if self._microphone() is not Microphone.GRANTED:
            raise PermissionError("Cannot record")
        self._output_idle()
        self._native.capture(token, seconds)

    def finish(self, token):
        self._native.finish(token)

    def recognize(self, token):
        self._guard()
        self._native.recognize(token)

    def abort_recognition(self):
        self._native.abortRecognition()

    def replay(self, token):
        self._output_idle()
        self._native.replay(token)

    def reset(self):
        task, self._task = self._task, None
        session = self.session
        try:
            if task is not None:
                task.cancel()
                if self._serial == self.app._audio_serial:
                    self.app.platform.stop()
        finally:
            if task is not None or (session and session.view.stage is Stage.REPLAY):
                self._mark_quiet()
            if self._native is not None:
                self._native.reset()

    def close(self):
        native, self._native = self._native, None
        view, self._view = self._view, None
        attachment, self._attachment = self._attachment, None
        self.session = self._events = self.reference = self._activity = None
        try:
            if native is not None:
                native.close()
        finally:
            if view is not None:
                view.removeOnAttachStateChangeListener(attachment)


def open_session(app, *, enabled=False, current, render, reference=None,
                 listen_first=False, seconds=8, decoder=None, root=None):
    """Mount after page activation. An absent bridge leaves ordinary study intact.

    reference is an async zero-argument player that awaits actual output
    completion. decoder is a reviewed native OfflineDecoder, never a network
    callback. No installed adapter means replay and self-assessment only.
    """
    if enabled is not True or app.platform.name != "android":
        return None
    port = AndroidPort(app, reference, current)
    session = Session(port, loop_scheduler(app.loop), render, enabled=True,
                      listen_first=listen_first, seconds=seconds)
    port.session = session
    if not port._active():
        return None
    try:
        port.bind(decoder, root)
    except Exception:
        session.close()
        return None
    return session
