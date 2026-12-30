"""In-process and on-disk derived cache for the static core study-path derivation tree.

The derivation tree depends only on the active content pack / extension libraries,
library availability, the kana lexicon, and any learner-added custom lessons
outside the catalogue. Enrolling catalogue lessons or studying never changes it.

Derived data only: stored under ``<data_dir>/derived/study_path_derivation_v1.json``,
never inside the learner database or a backup. Reading never creates or writes
files; background start-up warm-up persists the built tree atomically so later
launches skip rebuilding the full curriculum graph.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import threading

from . import content_caches, study_path_catalog

DIRECTORY = "derived"
FILE_NAME = "study_path_derivation_v1.json"
TEMPORARY_NAME = FILE_NAME + ".tmp"
CACHE_VERSION = 1
MAX_BYTES = 8 * 1024 * 1024
BUNDLED_INDEX = "initial_route.idx"
_MAX_MEMO = 4

_ORIGINAL_BUILD_STUDY_PATH = study_path_catalog.build_study_path
_DERIVATION_MEMO = {}
_MEMO_LOCK = threading.Lock()
_SAVING = threading.Lock()
content_caches.register(_DERIVATION_MEMO.clear, "study_path_cache._DERIVATION_MEMO")


def is_default_builder(builder) -> bool:
    """True only when study_path_catalog.build_study_path has not been monkeypatched."""
    return builder is _ORIGINAL_BUILD_STUDY_PATH


def extra_saved_digest(saved, known_ids) -> str:
    """Fast digest of learner lessons outside the bundled/library catalogue (usually empty)."""
    extras = []
    for item in saved:
        cid = item.get("id")
        if cid not in known_ids:
            extras.append({k: v for k, v in item.items() if k != "question_templates"})
    if not extras:
        return ""
    try:
        encoded = json.dumps(extras, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return ""
    return hashlib.sha256(encoded.encode("utf-8", "surrogatepass")).hexdigest()


def kana_rows_digest(kana_rows) -> str | None:
    """Fast digest of the kana lexicon fields that build_study_path reads."""
    try:
        rows = [
            [row.get(name) for name in ("id", "hiragana", "katakana", "category", "tier")]
            for row in kana_rows
        ]
        encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded.encode("utf-8", "surrogatepass")).hexdigest()


def _review_stamp() -> list | None:
    try:
        from .content_pack import side_file_path
        from .material_review import REVIEW_FILE

        path = Path(side_file_path(REVIEW_FILE))
        st = path.stat()
        return [path.name, st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def derivation_cache_key(
    kana_rows,
    *,
    unavailable_ids,
    has_library_of: bool,
    extra_digest: str,
    content_identity_override=None,
) -> dict | None:
    """Deterministic cache key bound to the active content pack and libraries, or None."""
    if content_identity_override is not None:
        identity = content_identity_override
    else:
        from .route_mix.sources import content_identity

        identity = content_identity()
    if identity is None:
        return None
    kana_digest = kana_rows_digest(kana_rows)
    if kana_digest is None:
        return None
    return {
        "cache_version": CACHE_VERSION,
        "path_version": study_path_catalog.PATH_VERSION,
        "content_identity": identity,
        "unavailable_ids": sorted(unavailable_ids),
        "has_library_of": bool(has_library_of),
        "kana_digest": kana_digest,
        "extra_digest": extra_digest,
        "review_stamp": _review_stamp(),
    }


def _memo_token(key: dict) -> str:
    return json.dumps(key, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _valid_tree(tree) -> bool:
    return (
        isinstance(tree, dict)
        and tree.get("version") == study_path_catalog.PATH_VERSION
        and isinstance(tree.get("stages"), list)
        and all(
            isinstance(stage, dict)
            and isinstance(stage.get("id"), str)
            and isinstance(stage.get("units"), list)
            for stage in tree["stages"]
        )
    )


def bundled_route_key(content_key, kana_rows, lesson_ids):
    """Bind the shipped tree to exact course order, kana rows and reviewed pack."""
    if content_key is None:
        return None
    try:
        payload = json.dumps([CACHE_VERSION, study_path_catalog.PATH_VERSION, kana_rows, list(lesson_ids)],
                             sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    except (ValueError, TypeError):
        return None
    return hashlib.sha256(content_key + payload).digest()


def bundled_route(kana_rows, items):
    """Use only the bundled catalogue. A miss leaves the ordinary builder in charge."""
    from . import content_pack, learning_conditions
    if content_pack.library_layers() or not (source := content_pack.bundled_inventory_source()):
        return None
    path = source[0].with_name(BUNDLED_INDEX)
    try:
        if not 32 < path.stat().st_size <= MAX_BYTES:
            return None
        key = bundled_route_key(learning_conditions._index_key(), kana_rows, (item["id"] for item in items))
        if key is None:
            return None
        data = path.read_bytes()
        if hashlib.sha256(key + data[32:]).digest() != data[:32]:
            return None
        tree = json.loads(data[32:])
        return tree if _valid_tree(tree) else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def get_memo(key: dict | None) -> dict | None:
    if key is None:
        return None
    token = _memo_token(key)
    with _MEMO_LOCK:
        return _DERIVATION_MEMO.get(token)


def put_memo(key: dict | None, tree: dict) -> None:
    if key is None:
        return
    token = _memo_token(key)
    with _MEMO_LOCK:
        if len(_DERIVATION_MEMO) >= _MAX_MEMO and token not in _DERIVATION_MEMO:
            _DERIVATION_MEMO.clear()
        _DERIVATION_MEMO[token] = tree


def cache_path(data_dir) -> Path:
    return Path(data_dir) / DIRECTORY / FILE_NAME


def load_derivation_tree(data_dir, key: dict | None) -> dict | None:
    """Read-only load of the cached derivation tree when its key matches; None on miss or error."""
    if key is None or data_dir is None:
        return None
    path = cache_path(data_dir)
    try:
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            return None
        if path.stat().st_size > MAX_BYTES:
            return None
        raw = path.read_bytes()
        if len(raw) > MAX_BYTES:
            return None
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or payload.get("version") != CACHE_VERSION:
        return None
    if payload.get("key") != key:
        return None
    tree = payload.get("tree")
    if not _valid_tree(tree):
        return None
    return tree


def save_derivation_tree(data_dir, key: dict | None, tree: dict) -> bool:
    """Atomically persist the static derivation tree; returns True when written."""
    if key is None or data_dir is None or not _valid_tree(tree):
        return False
    path = cache_path(data_dir)
    temporary = path.with_name(TEMPORARY_NAME)
    try:
        encoded = json.dumps(
            {"version": CACHE_VERSION, "key": key, "tree": tree},
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return False
    if len(encoded) > MAX_BYTES:
        return False
    directory = path.parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with _SAVING:
            if directory.is_symlink() or path.is_symlink():
                return False
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            handle = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, path)
            except BaseException:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
                raise
    except OSError:
        return False
    return True
