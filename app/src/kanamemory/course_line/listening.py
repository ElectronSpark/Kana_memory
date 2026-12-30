"""One drawing of a listening question. Only acknowledged writes unlock actions.

Playback scheduling and persistence live outside this module. A failed write
belongs to this drawing alone and is never restored as evidence of hearing.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum, auto


class Stage(Enum):
    HIDDEN = auto()
    PREVIEW = auto()
    SAVING = auto()
    REPLY = auto()
    CHOICE = auto()


class Recovery(Enum):
    NONE = auto()
    READING = auto()
    RETRY = auto()


@dataclass(frozen=True)
class ListeningView:
    stage: Stage
    recovery: Recovery = Recovery.NONE
    prompt: str = ""
    cue: bool = False
    first_play: bool = False

    @classmethod
    def restore(cls, draft: dict, *, heard: bool) -> ListeningView:
        if heard:
            return cls(Stage.CHOICE, cue=draft.get("reply_prompt_seen") is True or "reply_before_choices" in draft)
        return cls(Stage.PREVIEW if draft.get("options_before_audio") else Stage.HIDDEN,
                   first_play="options_before_audio" not in draft and not draft.get("reply_prompt_seen"))

    def preview_saved(self) -> ListeningView:
        return replace(self, stage=Stage.PREVIEW, first_play=False) if self.stage is Stage.HIDDEN else self

    def failed(self, *, save: bool, day0: bool, reading_available: bool = False) -> ListeningView:
        if day0 or self.stage not in (Stage.HIDDEN, Stage.PREVIEW):
            return self
        if save:
            # A preview already seen stays visible but disabled. Never offer
            # a new preview after the audio finished and the write failed.
            stage = Stage.SAVING if self.stage is Stage.HIDDEN else self.stage
            return replace(self, stage=stage, recovery=Recovery.RETRY)
        if self.recovery is Recovery.NONE and reading_available:
            return replace(self, recovery=Recovery.READING)
        return self

    def playback_saved(self, *, reply_prompt: str = "", cue: bool = False) -> ListeningView:
        if self.stage in (Stage.REPLY, Stage.CHOICE):
            return self  # Replay must preserve typed text and accessibility focus.
        if self.first_play and reply_prompt:
            return ListeningView(Stage.REPLY, prompt=reply_prompt)
        return ListeningView(Stage.CHOICE, cue=cue)

    def finish_reply(self) -> ListeningView:
        return ListeningView(Stage.CHOICE, cue=True) if self.stage is Stage.REPLY else self


@dataclass(frozen=True)
class ReplyError:
    message: str
    refocus: bool = False


@dataclass(frozen=True)
class ListeningActions:
    """Commands for the panel. None as reply text skips the optional observation."""
    preview: Callable[[], None]
    submit: Callable[[str], None]
    skip: Callable[[], None]
    accepting_reply: Callable[[], bool]
    finish_reply: Callable[[str | None, Callable[[], None]], ReplyError | None]
    retry: Callable[[], None]
    reading: Callable[[], None]


def task_label(question):
    """A dialogue line can contain multiple sentences. Point to the complete turn."""
    task = question["task"]
    lines = question.get("audio_text", "").splitlines()
    focus = question.get("bridge_focus")
    if len(lines) < 2 or type(focus) is not int or not 0 <= focus < len(lines):
        return task
    speaker = "AB"[focus % 2]
    turn = focus // 2 + 1
    old = f"听 {speaker} 的第 {turn} 句，"
    if not task.startswith(old):
        return task
    ordinal = f" 第 {turn} 次" if len(lines[focus % 2::2]) > 1 else " "
    return f"听 {speaker}{ordinal}说的话，" + task[len(old):]


@dataclass(frozen=True)
class ListeningReview:
    """A local retry of this exact stimulus. The learner's decisions are never persisted."""
    cue: str
    parts: tuple[str, ...]
    order: tuple[str, ...]
    goal: str = ""
    choices: tuple[str, ...] = ()
    reference: str = ""
