"""Optional study-side panel. Only the host can select a reviewed prompt."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .android import open_session
from .session import Notice, Stage


class Mode(Enum):
    REPEAT = "听后跟读"
    WORD = "看词朗读"
    SENTENCE = "短句朗读"


@dataclass(frozen=True)
class Prompt:
    mode: Mode
    display: str
    reading: str
    tip: str = ""

    def __post_init__(self):
        if not isinstance(self.mode, Mode) or not all(
            isinstance(value, str) and value.strip() for value in (self.display, self.reading)
        ):
            raise ValueError("A reviewed prompt and reference reading are required")


class Reflection(Enum):
    CLOSE = "听起来接近"
    UNSURE = "还不确定"
    SKIP = "跳过"


@dataclass(frozen=True)
class PracticeNote:
    """Ephemeral observation for this round only. Never a course outcome."""
    mode: Mode
    reflection: Reflection
    used_clip: bool
    heard_example: bool


_NOTICES = {
    Notice.PRESS_AGAIN: "已允许使用麦克风。准备好后再点录音。",
    Notice.DENIED: "麦克风未授权。可以不录音，直接对照读音。",
    Notice.INPUT_UNAVAILABLE: "无法确认麦克风可用。可以不录音，直接对照读音。",
    Notice.INTERRUPTED: "练习已中断，录音已清除。准备好后再开始。",
    Notice.PLAY_FAILED: "播放未完成。可以重试或看读音。",
    Notice.CAPTURE_FAILED: "录音暂不可用。请等其他声音结束，或直接对照读音。",
    Notice.NO_SIGNAL: "没有录到声音。可检查麦克风，也可不录音。",
    Notice.UNCERTAIN: "没能分清这次说的内容。可以回听，自己比较。",
    Notice.UNAVAILABLE: "本机识别暂不可用。可以回听，自己比较。",
    Notice.TIMEOUT: "等待时间过长。可以重试或自己核对。",
    Notice.EXPIRED: "闲置后录音已清除。",
}
_PROGRESS = {
    Stage.PERMISSION: "等待麦克风授权…",
    Stage.EXAMPLE: "正在播放示范…",
    Stage.REPLAY: "正在回听…",
    Stage.QUIET: "请等播放结束…",
    Stage.STOPPING: "正在停止录音…",
    Stage.RECOGNIZING: "正在本机识别…",
    Stage.PAUSED: "练习已暂停。",
}


class Panel:
    """Expose widget and close(). All UI callbacks are bound to one drawing."""

    def __init__(self, app, ui, prompt, current, leave, has_reference):
        self._app = app
        self.widget = ui.col()
        self._ui, self._prompt = ui, prompt
        self._current, self._leave = current, leave
        self._reference = has_reference
        self._manual = False
        self._revision = 0
        self._disposed = False
        self.session = None

    def close(self):
        if self._disposed:
            return
        self._disposed = True
        self._revision += 1
        if getattr(self._app, "_speaking_panel", None) is self:
            self._app._speaking_panel = None
        if self.session is not None:
            self.session.close()
        self.widget.clear()
        self._leave = None

    def _exit(self, reflection):
        view = self.session.view
        skipped = reflection is Reflection.SKIP
        note = PracticeNote(self._prompt.mode, reflection, view.clip and not skipped,
                            view.heard and not skipped)
        leave = self._leave
        self.close()
        leave(note)

    def _manual_review(self):
        self._manual = True
        self.draw(self.session.view)

    def draw(self, view):
        if self._disposed or self.session is None:
            return
        if self._current() is not True:
            self.close()
            return
        self._revision += 1
        revision = self._revision
        u, body, prompt = self._ui, self.widget, self._prompt
        s, stage = self.session, view.stage
        body.clear()

        def action(label, callback, primary=False):
            def pressed(widget):
                if self._disposed or revision != self._revision:
                    return
                if self._current() is not True:
                    self.close()
                    return
                callback()
            body.add(u.button(label, pressed, primary=primary))

        body.add(u.label(prompt.mode.value + " · 自评，不计分", size=15, bold=True))
        if stage is Stage.CLOSED:
            body.add(u.label("录音服务不可用，可返回继续学习。", size=16))
        elif stage is Stage.PAUSED:
            body.add(u.label(_PROGRESS[stage], size=16))
        else:
            reveal = view.clip or self._manual
            if prompt.mode is not Mode.REPEAT or reveal:
                body.add(u.label(prompt.display, size=22, text_role="study"))
            else:
                body.add(u.label("先听一遍，等示范结束后再跟读。", size=16))
            if reveal:
                if prompt.reading != prompt.display:
                    body.add(u.label(prompt.reading, size=20, text_role="study"))
                if prompt.tip:
                    body.add(u.label(prompt.tip, size=15))
            if view.notice in _NOTICES:
                body.add(u.label(_NOTICES[view.notice], size=15))
            if view.transcript:
                body.add(u.label("系统转写（仅供对照）", size=14),
                         u.label(view.transcript, size=18, text_role="study"),
                         u.label("转写可能猜词，无法确认每一拍或同一汉字的读法。", size=14))
            if stage in _PROGRESS:
                body.add(u.label(_PROGRESS[stage], size=16))
            if stage is Stage.RECORDING:
                body.add(u.label("正在录音", size=18, bold=True))
                action("说完了", s.finish, True)
            if stage in (Stage.REVIEW, Stage.RECOGNIZING):
                action("听我刚才读的", s.replay, True)
            if stage in (Stage.READY, Stage.REVIEW):
                if self._reference:
                    action("听示范", s.example, not view.can_record)
                if view.can_record and not self._manual:
                    limit = 8 if prompt.mode is Mode.SENTENCE else 4
                    body.add(u.label(f"点录音才使用麦克风，最长 {limit} 秒。"
                                     "仅本机处理，离开或重录即清除。", size=14))
                    action("重新录音" if view.clip else "开始录音", s.record, not view.clip)
                if reveal:
                    for choice in (Reflection.CLOSE, Reflection.UNSURE):
                        action(choice.value, lambda value=choice: self._exit(value))
                else:
                    action("不录音，核对读音", self._manual_review)
                if view.clip:
                    action("清除录音", s.cancel)
            elif stage is not Stage.QUIET:
                action("取消并清除", s.cancel)
        action("现在不方便，跳过", lambda: self._exit(Reflection.SKIP))


def close_active(app):
    """Host hook before page changes, opt-out, or an unrelated audio request."""
    active = getattr(app, "_speaking_panel", None)
    if active is not None:
        active.close()


def mount(app, ui, prompt, *, current, leave, enabled=False, reference=None, decoder=None):
    """Return None when disabled or unsupported. No prompt is selected implicitly.

    Install on an exclusive, non-answer page. current must check page identity.
    Release with close() before navigating, disabling, or playing unrelated audio.
    """
    if enabled is not True:
        close_active(app)
        return None
    if current() is not True:
        return None
    close_active(app)
    panel = Panel(app, ui, prompt, current, leave, reference is not None)
    panel.session = open_session(
        app, enabled=True, current=current, render=panel.draw, reference=reference, root=panel.widget,
        decoder=decoder, listen_first=prompt.mode is Mode.REPEAT,
        seconds=8 if prompt.mode is Mode.SENTENCE else 4,
    )
    if panel.session is None:
        return None
    app._speaking_panel = panel
    try:
        panel.draw(panel.session.view)
    except Exception:
        panel.close()
        raise
    return panel
