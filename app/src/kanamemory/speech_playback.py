"""Opt-in routing for a single course playback owner, independent of the UI."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Literal

from .answer_speech import _GAP
from .speech_pack import SpeechPack, Utterance


class RecordingUnavailable(RuntimeError):
    """Adapter signal for a local media failure where system speech is safe."""


class RecordingNotStarted(RecordingUnavailable):
    """The file could not be opened or decoded before playback began."""
    playback_started = False


def _private_or_guided(row):
    return any(row.get(k) for k in ("local_edit", "personal_revision", "personal_content_revision",
                                    "personal_reading", "personal_rubric", "ai_generated", "guided"))


def _same_revision(value, revision):
    return type(value) in (str, int) and str(value) == revision


def matches_question(question: dict, utterance: Utterance) -> bool:
    """Snapshot gate only. Use course_target for actual teaching fields."""
    if (_private_or_guided(question)
            or question.get("content_id") != utterance.content_id
            or question.get("target_id", utterance.content_id) != utterance.content_id):
        return False
    revision = question.get("revision")
    if (not _same_revision(revision, utterance.revision)
            or not _same_revision(question.get("content_revision", revision), utterance.revision)):
        return False
    if question.get("bridge_key"):
        return (utterance.purpose == f"{question['bridge_key']}/{question.get('bridge_revision')}"
                and question.get("audio_text") == utterance.text)
    return utterance.purpose in ("word", "example")


def course_target(question, lesson, reviewed: Utterance | None, *, purpose: str,
                  surface: str, reading: str, rate: str) -> Utterance | None:
    """Select a full approved field, never search by the audible string alone.

    The caller supplies the live public lesson and the current projection's
    purpose, original surface, complete reading and rate independently of the
    reviewed candidate. If any are unavailable, retain the original route.
    Only whole Bridge recordings use purpose="bridge". Never call for a
    segment, a count group, a completed gap or a feedback fragment.
    SpeechPack.resolve still verifies the pinned review and rights entry.
    """
    if (not isinstance(reviewed, Utterance) or not isinstance(question, Mapping)
            or not isinstance(lesson, Mapping) or not matches_question(question, reviewed)
            or _private_or_guided(lesson) or lesson.get("id") != reviewed.content_id
            or not _same_revision(lesson.get("revision"), reviewed.revision)
            or (surface, reading, rate) != (reviewed.text, reviewed.reading, reviewed.rate)):
        return None
    support = question.get("support", {})
    prompt = question.get("prompt", "")
    if (not isinstance(support, Mapping) or not isinstance(prompt, str)
            or not _same_revision(support.get("content_revision", reviewed.revision), reviewed.revision)
            or support.get("has_gap") or question.get("has_gap") or question.get("multi_cloze")
            or _GAP.search(prompt) or _GAP.search(surface) or _GAP.search(reading)):
        return None
    if question.get("bridge_key"):
        if (purpose != "bridge" or not reviewed.purpose.startswith("bridge1/")
                or not question.get("bridge_revision")
                or not question.get("requires_audio") or surface.count("\n") != reading.count("\n")
                or not all(line.strip() for line in (surface + "\n" + reading).split("\n"))):
            return None
        return reviewed
    if (purpose != reviewed.purpose or question.get("requires_audio") or question.get("audio_only")
            or question.get("audio_text") or "\n" in surface or "\n" in reading):
        return None
    if purpose == "word":
        if (lesson.get("family") == "word" and lesson.get("title") == surface
                and lesson.get("reading") == reading):
            return reviewed
    elif purpose == "example":
        instruction = lesson.get("instruction")
        if isinstance(instruction, Mapping) and instruction.get("example") == surface:
            return reviewed
    return None


class CourseSpeech:
    """Share one instance for auto-play and replay on the UI event loop.

    The owner still guards page/question identity, calls stop on navigation,
    and records a heard prompt only on a non-None result while still current.
    """

    def __init__(self, platform, pack: SpeechPack | None = None, *, require_unstarted=False):
        self._platform = platform
        self._pack = pack
        self._require_unstarted = require_unstarted
        self._enabled = False
        self._generation = 0
        self._playing = False

    def stop(self):
        self._generation += 1
        if self._playing:
            self._playing = False
            self._platform.stop()

    def set_enabled(self, enabled: bool):
        if type(enabled) is not bool:
            raise ValueError("Expected boolean speech preference")
        if self._enabled != enabled:
            self._enabled = enabled
            self.stop()

    async def play(self, text: str, *, active: Callable[[], bool],
                   target: Utterance | None = None) -> Literal["pack", "system"] | None:
        """Use the caller's existing Japanese TTS projection verbatim on a miss.

        Pass a trusted target only for a reviewed, current public source. Never
        route arbitrary feedback, personal corrections or a partial dialogue.
        """
        if not text.strip() or not active():
            return None
        self.stop()
        generation = self._generation

        def current():
            return self._generation == generation and active()

        path = None
        if (self._enabled and self._pack is not None and target is not None
                and text in (target.text, target.reading)):
            path = await asyncio.to_thread(self._pack.resolve, target)
        if not current():
            return None
        self._playing = True
        try:
            if path is not None:
                try:
                    await self._platform.play_recording(path)
                except (RecordingUnavailable, FileNotFoundError) as exc:
                    if not current():
                        return None
                    if any(getattr(exc, flag, False) for flag in
                           ("app_stopped", "audio_focus_denied", "audio_focus_lost")):
                        raise
                    started = getattr(exc, "playback_started", None)
                    if started is True or (self._require_unstarted and started is not False
                                           and not isinstance(exc, FileNotFoundError)):
                        raise
                else:
                    return "pack" if current() else None
            await self._platform.play(text)
            return "system" if current() else None
        except asyncio.CancelledError:
            if self._generation == generation:
                self.stop()
            raise
        finally:
            if self._generation == generation:
                self._playing = False
