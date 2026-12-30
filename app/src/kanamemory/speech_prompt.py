"""Optional course prompt audio. Scheduling, visibility and receipts stay with the page."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
import sqlite3

from .speech_pack import Utterance
from .speech_playback import CourseSpeech, _private_or_guided, course_target

_NUMERIC = re.compile(r"[\d〇零一二三四五六七八九十百千万億兆壱弐参]")


@dataclass(frozen=True)
class PromptReview:
    """Trusted local review, separate from the current lesson and reading projection."""

    target: Utterance
    rights_cleared: bool
    listening_passed: bool


class PromptSpeech(CourseSpeech):
    """Inject as app._course_prompt_speech only with local public-source lookups.

    lookup_lesson(id) supplies the live effective lesson. lookup_reading and
    lookup_review each take (id, purpose, original text). The former returns
    the current approved full reading, independently of the recording index.
    rate() returns the current rate key. No lookup may generate audio or use
    a network service. This instance starts disabled.
    """

    def __init__(self, platform, pack, *, lookup_lesson, lookup_reading, lookup_review, rate):
        super().__init__(platform, pack, require_unstarted=True)
        self._lesson = lookup_lesson
        self._reading = lookup_reading
        self._review = lookup_review
        self._rate = rate

    def _select(self, question, text):
        cid = question.get("content_id")
        if (not isinstance(cid, str) or not cid or _private_or_guided(question)
                or question.get("target_id", cid) != cid
                or _NUMERIC.search(text)):
            return None
        lesson = self._lesson(cid)
        if (not isinstance(lesson, Mapping) or lesson.get("id") != cid
                or _private_or_guided(lesson)):
            return None
        if question.get("bridge_key"):
            if text != question.get("audio_text"):
                return None
            purpose = "bridge"
            field = f"{question['bridge_key']}/{question.get('bridge_revision')}"
        else:
            # Do not substitute answer audio for listening, a quoted fragment,
            # or a prompt that only happens to contain the lesson title.
            if (text != question.get("prompt") or question.get("requires_audio")
                    or question.get("audio_text") or question.get("audio_only")):
                return None
            instruction = lesson.get("instruction")
            word = lesson.get("family") == "word" and text == lesson.get("title")
            example = (isinstance(instruction, Mapping) and text == instruction.get("example")
                       and instruction.get("example_text_role", "study") == "study")
            if word == example:
                return None
            support = question.get("support", {})
            if not isinstance(support, Mapping) or support.get("reading_ambiguity"):
                return None
            if word and any(not isinstance(s, Mapping) or
                            (s.get("reading") and (s.get("surface") != text
                                                   or s["reading"] != lesson.get("reading")))
                            for s in support.get("segments", ())):
                return None
            field = purpose = "word" if word else "example"
        review = self._review(cid, field, text)
        if (not isinstance(review, PromptReview) or review.rights_cleared is not True
                or review.listening_passed is not True):
            return None
        reading = lesson.get("reading") if purpose == "word" else self._reading(cid, field, text)
        return course_target(question, lesson, review.target, purpose=purpose, surface=text,
                             reading=reading, rate=self._rate())

    def _candidate(self, question, text):
        try:
            return self._select(question, text)
        except (LookupError, OSError, ValueError, TypeError, sqlite3.Error):
            return None

    async def play_prompt(self, question, text, active):
        if not self._enabled or self._pack is None or not active():
            return await self.play(text, active=active)
        target = self._candidate(question, text)
        if target is None:
            return await self.play(text, active=active)

        # The live course or edit may change while the file is checked off-thread.
        # A changed request is cancelled, including any pending system fallback.
        def current():
            return active() and self._enabled and self._candidate(question, text) == target

        return await self.play(text, active=current, target=target)


async def play_course_prompt(app, question, text, active):
    """Receive already-eligible text only. Return completion, never count it here."""
    return await play_prompt_source(app, question, text, active) is not None


async def play_prompt_source(app, question, text, active):
    """Report the route that completed while this prompt was current."""
    if not active():
        return None
    owner = getattr(app, "_course_prompt_speech", None)
    if not isinstance(owner, PromptSpeech) or owner._platform is not app.platform:
        await app.platform.play(text)
        return "system" if active() else None

    def current():
        return (active() and getattr(app, "_course_prompt_speech", None) is owner
                and owner._platform is app.platform)

    return await owner.play_prompt(question, text, current)
