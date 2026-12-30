"""Optional, trusted course recordings. Never discover packs from learner settings."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
import sqlite3

from .material_review import item_fingerprint
from .speech_pack import MAX_ENTRIES, SpeechPack, Utterance, _digest
from .speech_prompt import PromptReview, PromptSpeech

SETTING = "course_prompt_speech_v1"
RATES = ("normal", "teaching")


@dataclass(frozen=True)
class SpeechPreference:
    enabled: bool = False
    rate: str = "normal"

    def __post_init__(self):
        if type(self.enabled) is not bool or self.rate not in RATES:
            raise ValueError("Invalid course speech preference")


def preference(store):
    try:
        value = store.get_setting(SETTING, None) if store is not None else None
        if isinstance(value, dict) and set(value) == {"enabled", "rate"}:
            return SpeechPreference(**value)
    except (ValueError, TypeError, OSError, sqlite3.Error):
        pass
    return SpeechPreference()


@dataclass(frozen=True)
class PublicLesson:
    """Trusted public item fingerprint and independently checked sentence reading."""

    fingerprint: str
    example_reading: str | None = None


class _InstalledSpeech(PromptSpeech):
    def __init__(self, app, pack, lessons, reviews):
        if (not isinstance(pack, SpeechPack) or not isinstance(pack.root, Path)
                or not _digest(pack.index_sha256)
                or not callable(getattr(app.platform, "play_recording", None))
                or not isinstance(lessons, Mapping) or not 0 < len(lessons) <= MAX_ENTRIES):
            raise ValueError("Invalid installed speech source")
        public = dict(lessons)
        approved = {}
        seen = set()
        for row in reviews:
            if not isinstance(row, PromptReview) or not isinstance(row.target, Utterance):
                raise ValueError("Invalid speech review")
            u = row.target
            key = u.content_id, u.purpose, u.text, u.rate
            if key in seen or len(seen) >= MAX_ENTRIES:
                raise ValueError("Duplicate or excess speech review")
            seen.add(key)
            lesson = public.get(u.content_id)
            if (row.rights_cleared is True and row.listening_passed is True
                    and isinstance(lesson, PublicLesson) and _digest(lesson.fingerprint)
                    and u.rate in RATES and u.purpose in ("word", "example")
                    and (u.purpose == "word" or lesson.example_reading == u.reading)):
                approved[key] = row
        if not approved:
            raise ValueError("No approved course recordings")

        allowed = {key[0] for key in approved}

        def live(cid):
            if cid not in allowed or app.store is not self.store or app.learning_store is not self.learning:
                return None
            item = self.learning.get_item(cid)
            if (isinstance(item, Mapping) and item.get("family") == "word"
                    and not item.get("personal_content_unavailable")
                    and not item.get("personal_withdrawal_id")
                    and item_fingerprint(item) == public[cid].fingerprint):
                return item
            return None

        self.preference = preference(app.store)
        self.store = app.store
        self.learning = app.learning_store
        super().__init__(
            app.platform, pack, lookup_lesson=live,
            lookup_reading=lambda cid, field, text: public[cid].example_reading,
            lookup_review=lambda cid, field, text: approved.get((cid, field, text, self.preference.rate)),
            rate=lambda: self.preference.rate,
        )
        self.set_enabled(self.preference.enabled)

    def _select(self, question, text):
        # The ordinary prompt gate still runs first. Only full, public meaning
        # prompts are in this release scope, never a listening or Bridge turn.
        support = question.get("support")
        if (question.get("kind") != "vocab_meaning" or question.get("bridge_key")
                or question.get("response", question.get("input_mode")) != "choice"
                or not isinstance(support, Mapping) or support.get("reviewed") is not True
                or support.get("audio_safe") is not True or support.get("has_gap") is not False
                or support.get("prompt") != text or question.get("tests_reading")
                or question.get("tests_pitch")):
            return None
        return super()._select(question, text)

    def configure(self, value):
        if self.preference != value:
            if self.preference.enabled == value.enabled:
                self.stop()
            self.preference = value
            self.set_enabled(value.enabled)


def installed(app):
    owner = getattr(app, "_course_prompt_speech", None)
    return (isinstance(owner, _InstalledSpeech) and owner._platform is app.platform
            and owner.store is app.store and owner.learning is app.learning_store)


def notify_status(app):
    """Optional UI-loop listener. A display failure cannot change authorization."""
    callback = getattr(app, "_course_speech_status_changed", None)
    if callable(callback):
        try:
            callback(app)
        except Exception as error:
            from .diagnostic_events import record_error
            record_error("platform_native_ui", "refresh", error)


def bind_prompt_pack(app, pack: SpeechPack | None, *, lessons=None, reviews=()):
    """Trusted installer entry. Unmount before replacing a release, including on failure."""
    old = getattr(app, "_course_prompt_speech", None)
    app._course_prompt_speech = None
    try:
        if isinstance(old, PromptSpeech):
            old.stop()
        if pack is None:
            return False
        try:
            app._course_prompt_speech = _InstalledSpeech(app, pack, lessons, reviews)
        except (ValueError, TypeError, OSError, sqlite3.Error):
            return False
        return True
    finally:
        notify_status(app)


def save_preference(app, value: SpeechPreference):
    if not isinstance(value, SpeechPreference):
        raise ValueError("Invalid course speech preference")
    app.store.set_setting(SETTING, asdict(value))
    if installed(app):
        app._course_prompt_speech.configure(value)
