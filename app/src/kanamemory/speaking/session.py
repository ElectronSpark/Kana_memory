"""Single-owner state machine for one optional utterance.

The host serializes UI actions and callbacks on the UI thread. A token authorizes
one operation, never the next one. PCM stays exclusively with the local port.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, Protocol


class Stage(Enum):
    OFF = auto()
    READY = auto()
    PERMISSION = auto()
    EXAMPLE = auto()
    QUIET = auto()
    RECORDING = auto()
    STOPPING = auto()
    RECOGNIZING = auto()
    REVIEW = auto()
    REPLAY = auto()
    PAUSED = auto()
    CLOSED = auto()


class Notice(Enum):
    NONE = auto()
    PRESS_AGAIN = auto()
    DENIED = auto()
    INPUT_UNAVAILABLE = auto()
    INTERRUPTED = auto()
    PLAY_FAILED = auto()
    CAPTURE_FAILED = auto()
    NO_SIGNAL = auto()
    UNCERTAIN = auto()
    UNAVAILABLE = auto()
    TIMEOUT = auto()
    EXPIRED = auto()


@dataclass(frozen=True)
class Result:
    """A final local transcription. No partial, score, interpretation or audio."""
    text: str = field(default="", repr=False)
    ambiguous: bool = False


class Port(Protocol):
    """Per-session, nonblocking. Only capture may open the microphone.

    Capture ends on finish or a native hard limit. Recognize and replay use
    the same retained clip. Aborting recognition must preserve this clip.
    Reset revokes every pending callback and destroys all audio.
    """
    def permitted(self) -> bool: ...
    def request(self, token: int) -> None: ...
    def example(self, token: int) -> None: ...
    def capture(self, token: int, seconds: int) -> None: ...
    def finish(self, token: int) -> None: ...
    def recognize(self, token: int) -> None: ...
    def abort_recognition(self) -> None: ...
    def replay(self, token: int) -> None: ...
    def reset(self) -> None: ...
    def close(self) -> None: ...


class Timer(Protocol):
    def cancel(self) -> None: ...


@dataclass(frozen=True)
class View:
    stage: Stage
    notice: Notice
    heard: bool
    clip: bool
    transcript: str = field(repr=False)
    can_record: bool


class Session:
    """Disabled unless a host explicitly opts in. No course answer is emitted."""

    def __init__(self, port: Port, later: Callable[[float, Callable], Timer],
                 render: Callable[[View], None], *, enabled=False, listen_first=False,
                 seconds=8):
        if type(seconds) is not int or not 1 <= seconds <= 15:
            raise ValueError("Invalid capture bound")
        self._port, self._later, self._render = port, later, render
        self._seconds, self._listen_first = seconds, listen_first
        self._stage = Stage.READY if enabled is True else Stage.OFF
        self._notice = Notice.NONE
        self._token = 0
        self._timer = None
        self._heard = self._clip = False
        self._text = ""

    @property
    def view(self):
        ready = self._stage in (Stage.READY, Stage.REVIEW)
        return View(self._stage, self._notice, self._heard, self._clip, self._text,
                    ready and (self._heard or not self._listen_first))

    def _change(self, stage, notice=Notice.NONE, *, delay=None, same_token=False):
        if not same_token:
            self._token += 1
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._stage, self._notice = stage, notice
        token = self._token
        if delay is not None:
            self._timer = self._later(delay, lambda: self._deadline(token, stage))
        self._render(self.view)
        return token

    def _run(self, stage, method, *args, delay=None, same_token=False):
        token = self._change(stage, delay=delay, same_token=same_token)
        if self._token != token or self._stage is not stage:
            return
        try:
            method(token, *args)
        except Exception as error:
            # Never send device exception messages or hypotheses to diagnostics.
            if self._token != token:
                return
            if stage in (Stage.PERMISSION, Stage.RECORDING) and isinstance(error, PermissionError):
                self._clear(Stage.READY, Notice.INPUT_UNAVAILABLE)
            elif stage is Stage.RECOGNIZING:
                self._abort(Notice.UNAVAILABLE)
            elif stage in (Stage.EXAMPLE, Stage.REPLAY):
                self.played(token, False)
            else:
                self._clear(Stage.READY, Notice.DENIED if stage is Stage.PERMISSION
                            else Notice.CAPTURE_FAILED)

    def _clear(self, stage, notice=Notice.NONE):
        self._token += 1
        self._text, self._clip = "", False
        if stage in (Stage.PAUSED, Stage.CLOSED):
            self._heard = False
        try:
            self._port.reset()
        except Exception:
            stage, notice = Stage.CLOSED, Notice.UNAVAILABLE
        if stage is Stage.CLOSED:
            try:
                self._port.close()
            except Exception:
                notice = Notice.UNAVAILABLE
        return self._change(stage, notice)

    def _deadline(self, token, stage):
        if token != self._token or self._stage is not stage:
            return
        if stage is Stage.QUIET:
            self._ready(self._notice)
        elif stage is Stage.RECOGNIZING:
            self._abort(Notice.TIMEOUT)
        elif stage is Stage.REVIEW:
            self._clear(Stage.READY, Notice.EXPIRED)
        else:
            self._clear(Stage.READY, Notice.TIMEOUT)

    def _ready(self, notice):
        self._change(Stage.REVIEW if self._clip else Stage.READY, notice,
                     delay=60 if self._clip else None)

    def example(self):
        if self._stage in (Stage.READY, Stage.REVIEW):
            self._run(Stage.EXAMPLE, self._port.example, delay=30)

    def replay(self):
        if self._stage is Stage.RECOGNIZING:
            self._abort(Notice.UNCERTAIN)
        if self._stage is Stage.REVIEW:
            self._run(Stage.REPLAY, self._port.replay, delay=self._seconds + 5)

    def played(self, token, success):
        if token != self._token or self._stage not in (Stage.EXAMPLE, Stage.REPLAY):
            return
        if success and self._stage is Stage.EXAMPLE:
            self._heard = True
        # Never queue a tap across output completion or a permission prompt.
        self._change(Stage.QUIET, Notice.NONE if success else Notice.PLAY_FAILED, delay=0.3)

    def record(self):
        if not self.view.can_record:
            return
        if self._clip:
            # Rendering READY can cancel this retry and still leave us READY.
            cleared = self._clear(Stage.READY)
            if cleared != self._token or not self.view.can_record:
                return
        # A synchronous permission check can re-enter cancel or close.
        token = self._token
        try:
            allowed = self._port.permitted()
        except Exception as error:
            if token == self._token:
                self._ready(Notice.INPUT_UNAVAILABLE if isinstance(error, PermissionError)
                            else Notice.DENIED)
            return
        if token != self._token:
            return
        if allowed is False:
            self._run(Stage.PERMISSION, self._port.request, delay=60)
        elif allowed is True:
            self._run(Stage.RECORDING, self._port.capture, self._seconds,
                      delay=self._seconds + 2)
        else:
            self._ready(Notice.DENIED)

    def permission(self, token, granted):
        if token == self._token and self._stage is Stage.PERMISSION:
            self._ready(Notice.PRESS_AGAIN if granted is True else Notice.DENIED)

    def finish(self):
        if self._stage is Stage.RECORDING:
            self._run(Stage.STOPPING, self._port.finish, delay=2, same_token=True)

    def captured(self, token, *, valid, silent=False):
        if token != self._token or self._stage not in (Stage.RECORDING, Stage.STOPPING):
            return
        if not valid or silent:
            self._clear(Stage.READY, Notice.NO_SIGNAL if silent else Notice.CAPTURE_FAILED)
            return
        self._clip = True
        self._run(Stage.RECOGNIZING, self._port.recognize, delay=5)

    def _abort(self, notice):
        self._token += 1
        try:
            self._port.abort_recognition()
        except Exception:
            self._clear(Stage.READY, Notice.UNAVAILABLE)
        else:
            self._ready(notice)

    def recognized(self, token, result: Result | None):
        if token != self._token or self._stage is not Stage.RECOGNIZING:
            return
        if result is None:
            self._ready(Notice.UNAVAILABLE)
        elif (not isinstance(result, Result) or result.ambiguous or
              type(result.text) is not str or not result.text.strip() or
              len(result.text) > 256 or not result.text.isprintable()):
            self._ready(Notice.UNCERTAIN)
        else:
            self._text = result.text.strip()
            self._ready(Notice.NONE)

    def cancel(self):
        if self._stage not in (Stage.OFF, Stage.PAUSED, Stage.CLOSED):
            self._clear(Stage.READY)

    def pause(self):
        if self._stage not in (Stage.OFF, Stage.PAUSED, Stage.CLOSED):
            self._clear(Stage.PAUSED, Notice.INTERRUPTED)

    def resume(self):
        if self._stage is Stage.PAUSED:
            self._ready(Notice.INTERRUPTED)

    def close(self):
        if self._stage is Stage.OFF:
            self._change(Stage.CLOSED)
        elif self._stage is not Stage.CLOSED:
            self._clear(Stage.CLOSED)
