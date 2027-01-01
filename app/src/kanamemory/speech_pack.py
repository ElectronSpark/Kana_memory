"""Read a pinned, preinstalled optional speech directory. No active app binding.

The caller supplies a trusted index digest from outside the directory. Install
immutable versions under separate roots. The directory is never a source of
course text, TTS prompts, permissions or user preferences.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re

MAX_INDEX_BYTES = 512 * 1024
MAX_CLIP_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 1024


def _digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def _key(domain, fields):
    data = json.dumps([domain, fields], ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _text(value):
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class Utterance:
    """One complete word, sentence or ordered dialogue from reviewed content."""

    content_id: str
    revision: str
    purpose: str
    text: str
    reading: str
    rate: str

    def __post_init__(self):
        if not all(_text(value) for value in asdict(self).values()):
            raise ValueError("Incomplete course utterance")

    @property
    def key(self):
        return _key("course-utterance-v1", asdict(self))


@dataclass(frozen=True)
class Render:
    """Ordered (voice, actual engine input) turns and a versioned recipe."""

    model: str
    model_revision: str
    recipe: str
    turns: tuple[tuple[str, str], ...]
    pauses_ms: tuple[int, ...]

    def __post_init__(self):
        if (not all(map(_text, (self.model, self.model_revision, self.recipe)))
                or not isinstance(self.turns, tuple) or not self.turns
                or any(not isinstance(t, tuple) or len(t) != 2 or not all(map(_text, t))
                       for t in self.turns)
                or not isinstance(self.pauses_ms, tuple)
                or len(self.pauses_ms) != len(self.turns) - 1
                or any(type(p) is not int or p < 0 for p in self.pauses_ms)):
            raise ValueError("Incomplete speech recipe")

    def key(self, utterance: Utterance):
        return _key("course-render-v1", [utterance.key, asdict(self)])


def _verified_bytes(root, digest, size):
    if not _digest(digest) or type(size) is not int or not 0 < size <= MAX_CLIP_BYTES:
        return None
    try:
        path = root / (digest + ".wav")
        if root.is_symlink() or path.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size != size:
            return None
        with path.open("rb") as f:
            data = f.read(size + 1)
        if len(data) == size and hashlib.sha256(data).hexdigest() == digest:
            return data
    except OSError:
        return None
    return None


def _verified_file(root, digest, size):
    if _verified_bytes(root, digest, size) is not None:
        return root / (digest + ".wav")
    return None


def _reviewed_entry(row):
    return (isinstance(row, dict)
            and set(row) == {"render", "sha256", "bytes", "reviewed", "rights_ref"}
            and row["reviewed"] is True and _text(row["rights_ref"])
            and _digest(row["render"]) and _digest(row["sha256"])
            and type(row["bytes"]) is int and 0 < row["bytes"] <= MAX_CLIP_BYTES)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate speech index key")
    return obj


@dataclass(frozen=True)
class SpeechPack:
    root: Path
    index_sha256: str

    def _index(self):
        """Return only the bytes parsed under the external pin."""
        if not _digest(self.index_sha256):
            return None
        try:
            path = self.root / "index.json"
            if self.root.is_symlink() or path.is_symlink() or not path.is_file():
                return None
            with path.open("rb") as f:
                data = f.read(MAX_INDEX_BYTES + 1)
            if len(data) > MAX_INDEX_BYTES or hashlib.sha256(data).hexdigest() != self.index_sha256:
                return None
            doc = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
            if (not isinstance(doc, dict) or set(doc) != {"version", "entries"}
                    or type(doc["version"]) is not int or doc["version"] != 1):
                return None
            entries = doc["entries"]
            if not isinstance(entries, dict) or len(entries) > MAX_ENTRIES:
                return None
            return data, entries
        except (OSError, ValueError, RecursionError):
            return None

    def resolve(self, utterance: Utterance) -> Path | None:
        """Bounded blocking read. Fail closed to a miss, never use partial turns."""
        index = self._index()
        if index is None:
            return None
        row = index[1].get(utterance.key)
        if not _reviewed_entry(row):
            return None
        return _verified_file(self.root, row["sha256"], row["bytes"])
