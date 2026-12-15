"""Optional bundled route data. No learner settings or saved progress belong here.

One independently checksummed member per lesson keeps small previews cheap.
The archive is open only for a single worker job. A miss always means to use
the original teaching namespaces, never that a lesson has no questions.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import json
import zipfile
import zlib

from ..build_info import BUILD_NUMBER, VERSION
from ..content_caches import content_cache
from ..content_library_index import inventory_signature
from .params import ALGORITHM_VERSION
from .readiness import CHOICE_PREFIX

NAME = "route_readiness.idx"
_ERRORS = (OSError, ValueError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error)


def _identity(digest):
    return f"1/{VERSION}/{BUILD_NUMBER}/{ALGORITHM_VERSION}/{digest}".encode("utf8")


@content_cache
@lru_cache(maxsize=1)
def changed_inputs():
    from ..content_pack import QUESTION_DEPENDENCIES, bundled_index_changes

    return bundled_index_changes({
        "learning_questions": ("GRAMMAR_QUESTIONS",),
        "varied_practice": ("items", "template_retirements"),
        "context_choice": ("items",),
        "word_sound_mix": ("cognate_words",),
        QUESTION_DEPENDENCIES: ("items",),
    })


def write_index(path, digest, items, readiness):
    """Build only in generated resources. Use fixed member times for reproducible output."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.comment = _identity(digest)
        for cid in readiness.item_ids():
            signature = inventory_signature(items[cid])
            if signature is not None:
                raw = json.dumps(readiness.abilities(cid), ensure_ascii=False, separators=(",", ":"))
                member = zipfile.ZipInfo(signature)
                member.create_system = 3
                archive.writestr(member, raw.encode("utf8"), compress_type=zipfile.ZIP_DEFLATED)


@contextmanager
def bundled_index(enabled):
    from ..content_pack import bundled_inventory_source

    source = bundled_inventory_source() if enabled else None
    if not source:
        yield None
        return
    path, digest = source
    path = path.with_name(NAME)
    try:
        if path.stat().st_size > 32 * 1024 * 1024:
            archive = None
        else:
            archive = zipfile.ZipFile(path)
    except _ERRORS:
        archive = None
    if archive is None:
        yield None
        return
    with archive:
        yield archive if archive.comment == _identity(digest) else None


def lookup(archive, item, abilities):
    """Keep kinds separate until the learner's active switches are known."""
    if archive is None:
        return None
    signature = inventory_signature(item)
    if signature is None:
        return None
    try:
        member = archive.getinfo(signature)
        if member.file_size > 2 * 1024 * 1024 or member.compress_type != zipfile.ZIP_DEFLATED:
            return None
        rows = json.loads(archive.read(member))
        if not isinstance(rows, dict):
            return None
        for key, variants in rows.items():
            if key.removeprefix(CHOICE_PREFIX) not in abilities:
                return None
            if not isinstance(variants, list):
                return None
            for pair in variants:
                if (not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str)
                        or not isinstance(pair[1], list) or not all(isinstance(v, str) for v in pair[1])):
                    return None
        return rows
    except (KeyError, *_ERRORS):
        return None
