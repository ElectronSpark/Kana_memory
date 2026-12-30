"""Single-writer installer for externally approved, immutable local speech directories.

Call from the UI loop. The host supplies a private root and a trusted, independent
release list. Neither a directory nor the active pointer can confer approval.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .answer_speech import _GAP
from .material_review import item_fingerprint
from .speech_host import PublicLesson, RATES, _InstalledSpeech, bind_prompt_pack, notify_status
from .speech_pack import (MAX_ENTRIES, SpeechPack, Utterance, _digest, _reviewed_entry,
                          _verified_bytes)
from .speech_playback import _private_or_guided
from .speech_prompt import PromptReview, PromptSpeech, _NUMERIC

MAX_PACK_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class ClipApproval:
    """An external decision for this exact recording, including its media digest."""

    review: PromptReview
    render: str
    sha256: str
    rights_ref: str


@dataclass(frozen=True)
class Release:
    """The pin and decisions come from the host, not the directory being installed."""

    index_sha256: str
    clips: tuple[ClipApproval, ...]


def _local_path(path):
    """Both the version and clip names are full digests. Retain them on Windows."""
    value = os.path.abspath(path)
    if os.name == "nt" and not value.startswith("\\\\?\\"):
        value = "\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value
    return Path(value)


def _directory(path):
    return path.is_dir() and not path.is_symlink() and not getattr(path, "is_junction", lambda: False)()


def _check_scope(target, item, lesson):
    if (not isinstance(item, Mapping) or not isinstance(lesson, PublicLesson)
            or item.get("id") != target.content_id or item.get("family") != "word"
            or type(item.get("revision")) not in (int, str) or str(item["revision"]) != target.revision
            or _private_or_guided(item) or item.get("personal_content_unavailable")
            or item.get("personal_withdrawal_id") or item_fingerprint(item) != lesson.fingerprint
            or target.rate not in RATES or _NUMERIC.search(target.text)
            or any(_GAP.search(s) or len(s.splitlines()) != 1 or s != s.strip()
                   for s in (target.text, target.reading))):
        return False
    instruction = item.get("instruction")
    example = instruction.get("example") if isinstance(instruction, Mapping) else None
    if item.get("title") == example:
        return False
    if target.purpose == "word":
        return (target.text, target.reading) == (item.get("title"), item.get("reading"))
    return (target.purpose == "example" and target.text == example
            and instruction.get("example_text_role", "study") == "study"
            and target.reading == lesson.example_reading)


def _preflight(source, release, catalogue, lessons, destination=None):
    """Verify a closed set. Never copy arbitrary paths or use self-reported approvals."""
    if not _directory(source):
        raise ValueError("Missing speech directory")
    index = SpeechPack(source, release.index_sha256)._index()
    if not index:
        raise ValueError("Unpinned speech directory")
    raw, entries = index
    if not 0 < len(release.clips) == len(entries) <= MAX_ENTRIES:
        raise ValueError("Incomplete speech review")
    seen, files, reviews, used = set(), {}, [], {}
    for clip in release.clips:
        if not isinstance(clip, ClipApproval) or not isinstance(clip.review, PromptReview):
            raise ValueError("Missing independent review")
        review = clip.review
        u = review.target
        if (review.listening_passed is not True or review.rights_cleared is not True
                or not isinstance(u, Utterance) or u.key in seen):
            raise ValueError("Unapproved or duplicate recording")
        item, lesson = catalogue.get(u.content_id), lessons.get(u.content_id)
        if not _check_scope(u, item, lesson):
            raise ValueError("Recording outside approved course scope")
        row = entries.get(u.key)
        if (not _reviewed_entry(row) or row["sha256"] != clip.sha256
                or row["render"] != clip.render or row["rights_ref"] != clip.rights_ref):
            raise ValueError("Recording differs from independent review")
        if files.setdefault(clip.sha256, row["bytes"]) != row["bytes"]:
            raise ValueError("Conflicting recording sizes")
        seen.add(u.key)
        used[u.content_id] = lesson
        reviews.append(review)
    if sum(files.values()) > MAX_PACK_BYTES:
        raise ValueError("Speech directory too large")
    expected = {"index.json", *(digest + ".wav" for digest in files)}
    for path in source.iterdir():
        if path.name not in expected:
            raise ValueError("Unexpected speech directory member")
        expected.remove(path.name)
    if expected:
        raise ValueError("Missing speech directory member")
    if destination:
        destination.mkdir()
        (destination / "index.json").write_bytes(raw)
    for digest, size in files.items():
        data = _verified_bytes(source, digest, size)
        if data is None:
            raise ValueError("Damaged recording")
        if destination:
            (destination / (digest + ".wav")).write_bytes(data)
    return used, tuple(reviews)


class SpeechInstaller:
    """One instance per host. Installation failures leave the current selection intact."""

    def __init__(self, app, root: Path, *, catalogue, lessons, releases=()):
        self.app = app
        self.root = _local_path(root)
        self._catalogue = dict(catalogue)
        self._lessons = dict(lessons)
        self._approved = {}
        for release in releases:
            if (not isinstance(release, Release) or not _digest(release.index_sha256)
                    or not isinstance(release.clips, tuple) or release.index_sha256 in self._approved):
                raise ValueError("Invalid speech release registry")
            self._approved[release.index_sha256] = release
        self._serial = 0
        self._context = app, app.store, app.learning_store, app.platform

    def _current(self):
        if self._context is None:
            return False
        app, store, learning, platform = self._context
        session = getattr(app, "_course_speech_session", None)
        return (self.app is app and (session is None or session is self)
                and getattr(app, "store", None) is store
                and getattr(app, "learning_store", None) is learning
                and getattr(app, "platform", None) is platform)

    def _request_guard(self):
        """Stop can synchronously withdraw or replace the binding, even on the UI loop."""
        self._serial += 1
        serial = self._serial
        session = getattr(self.app, "_course_speech_session", None)

        def current(expected):
            return (serial == self._serial and self._current()
                    and getattr(self.app, "_course_speech_session", None) is session
                    and getattr(self.app, "_course_prompt_speech", None) is expected)

        return current

    def _retire(self):
        """Invalidate even a callback created before the change but not yet awaited."""
        self._context = None
        self._serial += 1

    def _prepare(self, source, pin):
        if source is None:
            pointer = self.root / "active"
            if (not _directory(self.root) or pointer.is_symlink() or not pointer.is_file()):
                return None
            with pointer.open("rb") as f:
                pin = f.read(65).decode("ascii")
        if not _digest(pin) or pin not in self._approved:
            return None
        release = self._approved[pin]
        dest = self.root / pin
        if source is not None:
            self.root.mkdir(parents=True, exist_ok=True)
            if not _directory(self.root):
                return None
            with TemporaryDirectory(dir=self.root) as area:
                stage = Path(area) / "stage"
                _preflight(source, release, self._catalogue, self._lessons, stage)
                if not dest.exists() and not dest.is_symlink():
                    stage.rename(dest)
        # Check the actual installed bytes, including a pre-existing immutable version.
        lessons, reviews = _preflight(dest, release, self._catalogue, self._lessons)
        return SpeechPack(dest, pin), lessons, reviews

    def _publish(self, pin):
        handle = NamedTemporaryFile(dir=self.root, delete=False)
        pointer = Path(handle.name)
        try:
            with handle:
                handle.write(pin.encode("ascii"))
            pointer.replace(self.root / "active")
        except OSError:
            pointer.unlink(missing_ok=True)
            raise

    async def _change(self, source, pin):
        current = self._request_guard()
        previous = getattr(self.app, "_course_prompt_speech", None) if source is not None else None
        try:
            if source is None:
                bind_prompt_pack(self.app, None)
                if not current(None):
                    return False
            result = await asyncio.to_thread(self._prepare, source, pin)
            if not result or not current(previous):
                return False
            pack, lessons, reviews = result
            owner = _InstalledSpeech(self.app, pack, lessons, reviews)
            if not current(previous):
                return False
            # Invalidate the previous request before committing. A platform stop
            # failure must not leave the pointer ahead of the mounted version.
            if isinstance(previous, PromptSpeech):
                previous.stop()
            if not current(previous):
                return False
            if source is not None:
                self._publish(pack.index_sha256)
        except (OSError, ValueError, TypeError, LookupError, RuntimeError):
            return False
        self.app._course_prompt_speech = owner
        notify_status(self.app)
        return True

    async def install(self, source: Path, index_sha256: str):
        """Stage a local directory selected from the external registry."""
        if not self._current() or not isinstance(source, Path):
            return False
        return await self._change(_local_path(source), index_sha256)

    async def load(self):
        """Startup or change of profile. Never retain the previous host on failure."""
        if not self._current():
            return False
        return await self._change(None, None)

    def withdraw(self):
        """Revoke selection and cancel pending work. Keep immutable versions for recovery."""
        if not self._current():
            return
        current = self._request_guard()
        try:
            bind_prompt_pack(self.app, None)
        finally:
            if current(None) and _directory(self.root):
                (self.root / "active").unlink(missing_ok=True)
