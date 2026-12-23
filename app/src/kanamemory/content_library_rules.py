"""Pure rules for importable content libraries (design 08, phases 0-1 and 3-4).

Registry shape, library-pack manifest shape, file-level pack validation, the
namespace merge policy table of section 6.2 and the offline install precheck
live here (read-time availability is content_availability's; review B-11
removed the phase-0 orphan projection). Nothing here touches Toga, the
platform, the network or the learner database; the only file access is
reading a candidate pack ZIP. A library pack never contains executable code
and never gains permission to change scheduling, settings or enrolment.
Phase 3/4: the merge policy table and conflict rules live in
content_library_merge (re-exported here); this module adds the registry's
overrides_accepted, the manifest's optional revisions, conflict rule c in
the precheck and the same-library upgrade precheck (sections 4.2, 5.5, 6.3).
Phase 5: the manifest's optional signature block, the pack's signature status
(content_library_signing: Ed25519 + TOFU against the registry's trusted_keys),
signature-aware source fields and the invalid-signature install refusal.
Parallel study routes (design 10 sections 6.2/10.4, WP-R4a): manifest
provides may list ``routes``; PackReport carries the pack's raw study_routes
payload; route_spec_problems is the shape pre-check (route_id prefix, stages
or build, entry shapes, the 20000-entry limit) and precheck_pack counts the
pack's routes, their entries and identities outside the pack (classified by
references required/optional; undeclared ones are an author-error warning).
WP-R4b: after the shape pre-check every route also gets the full
study_routes.validate_route_spec check against the installed effective
catalogue plus the pack's provides (kana identities from the kana table when
given); a route failing it is listed in route_errors as a warning and is
ignored after install, never blocking (design 10 section 6.1 note).
route_problems_in_catalogue applies the same check to the routes of the
running effective catalogue (library rows' routes_ignored).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import zipfile
import zlib

from . import content_library_signing as signing
from . import study_routes
from .content_library_merge import (  # noqa: F401  (re-exported policy table)
    CONTRIBUTION_KEYS, ITEM_TABLE_KEYS, MergeReport, ROUTE_NAMESPACE, ROUTE_TABLE_KEY, SINGLETON_KEYS,
    merge_namespace, route_id_problem, route_prefix,
)

REGISTRY_SETTING = "content_libraries_v1"
# A restored backup's registry is kept here read-only (device configuration
# stays local, design 08 Q7 / review B-02); nothing installs from it.
RESTORED_HINT_SETTING = "content_libraries_restored_hint_v1"
MAX_PENDING_DELETE = 256
REGISTRY_VERSION = 1
MIRROR_FILE = "content_libraries.json"
LIBRARIES_DIRECTORY = "libraries"
CORE_LIBRARY_ID = "kanamemory.core"
INTEGRATED_CURRICULUM = "kanamemory.optional.curriculum_complete"
PACK_FORMAT = "kanamemory-library-pack"
PACK_VERSION = 1
NAMESPACE_FORMAT = "kanamemory-teaching-namespace"
NAMESPACE_VERSION = 1
MANIFEST_FILE = "manifest.json"
NOTICE_FILE = "NOTICE.txt"
SIGNATURE_FILE = "signature.json"
TEACHING_DIRECTORY = "teaching"
TEACHING_PACK_FILE = "teaching/teaching_content.sqlite3"
LEXICON_FILE = "lexicon/content.sqlite3"
LAYERS = ("teaching", "lexicon", "annotations", "media", "review", "notice")
LAYER_PREFIX = {"teaching": "teaching/", "lexicon": "lexicon/", "annotations": "annotations/",
                "media": "media/", "review": "review/", "notice": ""}
# Side files (design 08 section 4.1): per-text data beside the teaching content, read from the active core library
# when its pack carries the file, else from the bundled resources (content_pack.side_file_path). name -> layer.
SIDE_FILES = {"sentence_annotations.sqlite3": "annotations", "natural_translations.sqlite3": "annotations",
              "order_translations.sqlite3": "annotations", "lexical_sentence_review.sqlite3": "annotations",
              "card_quote_readings.json": "annotations", "learning_material_review.json": "review"}


def side_file_member(name):
    """The pack member path of a side file (annotations/<name> or review/<name>); KeyError for another name."""
    return LAYER_PREFIX[SIDE_FILES[name]] + name
PROFILES = frozenset({"core", "extension"})
TEACHING_PROFILES = frozenset({"personal", "demo"})
STATES = frozenset({"ready", "pending_restart", "damaged"})
SOURCE_KINDS = frozenset({"bundled", "file"})
# Registry source statuses: "unverified"/"verified" are phase 0-2 records kept
# readable; phase 5 writes unsigned/valid/untrusted_key ("invalid" never installs).
SIGNATURE_STATUSES = frozenset({"unsigned", "unverified", "verified", "valid", "untrusted_key"})
PACK_SIGNATURE_STATUSES = frozenset(signing.PACK_SIGNATURE_STATUSES)
SOURCE_KEYS = frozenset({"kind", "name", "sha256", "signature_status"})
SOURCE_SIGNATURE_KEYS = frozenset({"public_key_id", "key_fingerprint"})
VERSION_SCHEMES = frozenset({"date", "semver"})
REQUIREMENTS = frozenset({"required", "optional"})
MERGE_POLICIES = frozenset({"items_by_id", "map_by_key", "contribution", "singleton"})
# Same rejection rule as tools/package_content_bundle.py, plus native code.
FORBIDDEN_SUFFIXES = frozenset({".py", ".pyc", ".pyd", ".dll", ".exe", ".ps1", ".js", ".jks", ".keystore",
                                ".so", ".sh", ".bat", ".cmd", ".jar", ".dex", ".apk"})
# Import limits (design 08 section 16.10). The import streams: the pack file is copied and hashed in blocks
# and its members are unpacked one at a time, so no limit is bounded by memory. The full core pack is about
# 76 MiB as a file and 306 MiB unpacked (lexicon 99 MiB). The import channel of both platforms and the
# service refuse a file over MAX_PACK_BYTES; each limit has its own sentence.
_MIB = 1024 * 1024
MAX_PACK_BYTES = 512 * _MIB          # the pack file itself
PACK_TOO_LARGE = f"内容库文件超过 {MAX_PACK_BYTES // _MIB} MiB 限制。"
MAX_FILE_BYTES = 400 * _MIB          # one member, unpacked
MEMBER_TOO_LARGE = f"内容库文件里有一个文件解压后超过 {MAX_FILE_BYTES // _MIB} MiB 限制，不能导入。"
MAX_UNPACKED_BYTES = 1024 * _MIB     # all members together, unpacked
UNPACKED_TOO_LARGE = f"内容库文件解压后合计超过 {MAX_UNPACKED_BYTES // _MIB} MiB 限制，不能导入。"
MAX_PACK_MEMBERS = 20000             # files in the file table (as before)
TOO_MANY_MEMBERS = f"内容库文件里的文件超过 {MAX_PACK_MEMBERS} 个，不能导入。"
MAX_TEACHING_BYTES = 64 * _MIB  # one namespace document; same bound as content_pack._MAX_PAYLOAD_BYTES
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_LIBRARIES = 64
MAX_VERSIONS_PER_LIBRARY = 64
BUNDLED_VERSION_KEY = "__bundled__"
VERSION_SORT_MODES = frozenset({"import_time", "version", "version_grouped"})
CONTENT_ID_LIMIT = 10000
LIBRARY_ID = re.compile(r"[a-z][a-z0-9_.-]{2,63}\Z")
NAMESPACE_NAME = re.compile(r"[a-z][a-z0-9_]{0,79}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
VERSION_TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\Z")
APP_VERSION = re.compile(r"\d+(?:\.\d+){0,3}\Z")  # requires.app_min_version that can be compared: 0.36 or 0.36.0
APP_TOO_OLD = "这个内容库需要 {needed} 或更新版本的应用（当前 {current}）。请先更新应用，再导入。"
FAMILIES = ("word", "grammar", "pronunciation", "kana")
ROUTE_ENTRY_LIMIT = 20000  # same limit as study_path.validate_path_state
KANA_IDENTITY_PREFIX = "kana:"

class ContentLibraryError(ValueError):
    """The registry, manifest or pack does not have a supported shape."""


class AppTooOldError(ContentLibraryError):
    """The pack needs a newer app (requires.app_min_version): a version refusal, not an unreadable file."""


# What a learner reads when a file they chose cannot be imported (design 08 section 16.8): one short sentence
# per kind of problem; the importer's own (English) detail goes only to the diagnostic record.
NOT_A_PACK = "这不是内容库文件。"  # not a ZIP at all, or a ZIP without a manifest
DAMAGED_PACK = "内容库文件已损坏，请重新获取。"  # a truncated or corrupted pack
PART_TOO_LARGE = "这个内容库文件里有超过大小限制的部分，不能导入。"
NEWER_PACK = "这个内容库文件需要更新版本的应用才能导入，请先更新应用。"
WRONG_SHAPE = "这个内容库文件的格式不对，不能导入。"
HOLDS_LEARNER_STATE = "这个内容库文件里含有学习记录，不能导入。"
FORBIDDEN_FILE = "这个内容库文件里含有不允许的文件（程序、密钥或链接），不能导入。"
# A ZIP file starts with a local file header (or, empty, with the end record); a file that does not is no
# pack at all, one that does but cannot be opened was cut short or damaged.
_ZIP_SIGNATURES = (b"PK\x03\x04", b"PK\x05\x06")
_LEARNER_SENTENCES = (
    (NOT_A_PACK, ("Not a library pack ZIP file", "Library pack has no manifest.json",
                  "Library manifest is not valid JSON", "Invalid library manifest")),
    (DAMAGED_PACK, ("Damaged library pack ZIP file", "Library file checksum mismatch",
                    "Library file size does not match",
                    "Library file is larger than its manifest", "Library content checksum does not match",
                    "Pack files and manifest file table disagree", "Duplicate pack entry",
                    "Teaching document is not valid JSON", "Library database is not an SQLite file",
                    "Bad CRC-32", "File is not a zip file", "Truncated file header", "Bad magic number")),
    (MEMBER_TOO_LARGE, ("Library file exceeds its size limit",)),
    (UNPACKED_TOO_LARGE, ("Library members exceed their total size limit",)),
    (TOO_MANY_MEMBERS, ("Library pack has too many files",)),
    (PART_TOO_LARGE, ("Teaching namespace exceeds its size limit", "Library manifest is too large")),
    (NEWER_PACK, ("Unsupported library pack format", "Unsupported library requirements")),
    (HOLDS_LEARNER_STATE, ("Learner state must never enter",)),
    (FORBIDDEN_FILE, ("Library packs cannot contain links", "Executable code or credential material")),
)


def learner_error(error):
    """The sentence a learner reads for an importer error about their file, or None when ``error`` is not one
    (a platform or storage failure keeps its own message). A message already in Chinese is kept as it is."""
    if isinstance(error, (zipfile.BadZipFile, zlib.error, EOFError)) or type(error).__name__ == "DatabaseError":
        return DAMAGED_PACK  # a damaged archive, or a damaged database inside it (sqlite3.DatabaseError)
    if not isinstance(error, ValueError):
        return None
    text = str(error).strip()
    if any("一" <= ch <= "鿿" for ch in text):
        return text.splitlines()[0]
    for sentence, starts in _LEARNER_SENTENCES:
        if text.startswith(starts):
            return sentence
    return WRONG_SHAPE


def is_version_refusal(error):
    """Whether ``error`` refuses a pack for its version requirements (the pack needs a newer app): the file
    was read, so its sentence is shown alone, never after "could not read" (design 08 section 16.10)."""
    return isinstance(error, AppTooOldError) or learner_error(error) == NEWER_PACK


def _text(value, name, *, allow_empty=False, limit=4096):
    if not isinstance(value, str) or (not allow_empty and not value.strip()) or len(value) > limit or "\x00" in value:
        raise ContentLibraryError("Invalid " + name)
    return value


def _utc_text(value, name):
    try:
        parsed = datetime.fromisoformat(_text(value, name, limit=64))
    except ValueError as error:
        raise ContentLibraryError("Invalid " + name) from error
    if parsed.tzinfo is None:
        raise ContentLibraryError("Invalid " + name)
    return value


def now_utc_text(now):
    """ISO text of an aware instant; callers pass the App clock's time."""
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ContentLibraryError("Need an aware datetime")
    return now.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def relative_path(value, name="path", *, allow_empty=False):
    """A POSIX relative path inside a library directory or pack; no escapes."""
    text = _text(value, name, allow_empty=allow_empty, limit=512)
    if text == "":
        return text
    parts = text.split("/")
    if (text.startswith("/") or "\\" in text or ":" in text or any(not part or part in {".", ".."} for part in parts)
            or any(part.startswith(".") for part in parts)):
        raise ContentLibraryError("Invalid " + name)
    return text


def content_digest(files):
    """sha256 over the sorted (path, sha256) list; the manifest's content_sha256."""
    rows = [[path, files[path]["sha256"]] for path in sorted(files)]
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def family_of(content_id):
    head = content_id.split(":", 1)[0] if isinstance(content_id, str) else ""
    if head in FAMILIES:
        return head
    if isinstance(content_id, str) and content_id.startswith("kana-"):
        return "kana"
    return "other"


def count_families(content_ids):
    counts = {}
    for content_id in content_ids:
        family = family_of(content_id)
        counts[family] = counts.get(family, 0) + 1
    return dict(sorted(counts.items()))


# ---------------------------------------------------------------- registry

BUNDLED_VERSION = "bundled"  # library_version of the bundled core entry when its content carries no valid stamp


def bundled_core_version(stamp=None):
    """The library_version the bundled core entry stores: the valid stamp's version (section 5.7), else
    BUNDLED_VERSION."""
    return stamp["library_version"] if stamp else BUNDLED_VERSION


def core_entry(stamp=None):
    """The bundled core entry; ``stamp``: the bundled content's valid stamp (content_pack.bundled_stamp) or None."""
    return {"library_id": CORE_LIBRARY_ID, "library_version": bundled_core_version(stamp), "profile": "core",
            "content_sha256": None, "enabled": True, "installed_at_utc": None,
            "source": {"kind": "bundled", "name": "resources", "sha256": None, "signature_status": "unsigned"},
            "path": "", "state": "ready", "summary": {"title": "内置核心库"}}


def default_registry(stamp=None):
    """First start: only the bundled core library, enabled and not removable."""
    return {"version": REGISTRY_VERSION, "libraries": [core_entry(stamp)], "priority": [CORE_LIBRARY_ID],
            "trusted_keys": []}


def with_bundled_version(registry, stamp):
    """A copy of ``registry`` whose bundled core entry stores bundled_core_version(stamp), or None when it
    already does (or the core is an imported pack). Registries written before the stamp counted store
    "bundled"; a start brings them up (no restart: the bundled content itself is the same)."""
    entry = registry_entry(registry, CORE_LIBRARY_ID)
    version = bundled_core_version(stamp)
    if entry is None or entry["source"]["kind"] != "bundled" or entry["library_version"] == version:
        return None
    registry = json.loads(json.dumps(registry))
    registry_entry(registry, CORE_LIBRARY_ID)["library_version"] = version
    return validate_registry(registry)


def _summary(value):
    if not isinstance(value, dict) or set(value) - {"title", "families", "namespaces", "item_count",
                                                     "teaching_profile", "description", "language_pair"}:
        raise ContentLibraryError("Invalid library summary")
    result = {}
    for key in ("title", "description", "language_pair", "teaching_profile"):
        if key in value:
            result[key] = _text(value[key], "library " + key, allow_empty=True, limit=2000)
    if "families" in value:
        families = value["families"]
        if (not isinstance(families, dict) or any(not isinstance(k, str) or type(v) is not int or v < 0
                                                  for k, v in families.items())):
            raise ContentLibraryError("Invalid library family counts")
        result["families"] = dict(families)
    if "namespaces" in value:
        names = value["namespaces"]
        if not isinstance(names, list) or any(not isinstance(n, str) or not NAMESPACE_NAME.fullmatch(n) for n in names):
            raise ContentLibraryError("Invalid library namespace list")
        result["namespaces"] = list(names)
    if "item_count" in value:
        if type(value["item_count"]) is not int or value["item_count"] < 0:
            raise ContentLibraryError("Invalid library item count")
        result["item_count"] = value["item_count"]
    return result


def _validate_source(source):
    if (not isinstance(source, dict) or not SOURCE_KEYS <= set(source) or set(source) - SOURCE_KEYS - SOURCE_SIGNATURE_KEYS
            or source["kind"] not in SOURCE_KINDS or source["signature_status"] not in SIGNATURE_STATUSES):
        raise ContentLibraryError("Invalid library source")
    if "public_key_id" in source and (not isinstance(source["public_key_id"], str)
                                      or not signing.PUBLIC_KEY_ID.fullmatch(source["public_key_id"])):
        raise ContentLibraryError("Invalid library source key id")
    if "key_fingerprint" in source and (not isinstance(source["key_fingerprint"], str)
                                        or not SHA256.fullmatch(source["key_fingerprint"])):
        raise ContentLibraryError("Invalid library source key fingerprint")
    if (set(source) & SOURCE_SIGNATURE_KEYS) and source["signature_status"] not in {"valid", "untrusted_key"}:
        raise ContentLibraryError("Only a signed source records its key")
    _text(source["name"], "source name", allow_empty=True, limit=512)
    return dict(source)


def _validate_version_record(record, library_id):
    required = {"library_version", "content_sha256", "installed_at_utc", "source", "path"}
    optional = {"version_scheme", "summary", "state"}
    if not isinstance(record, dict) or not required <= set(record) or set(record) - required - optional:
        raise ContentLibraryError("Invalid library version record")
    if not VERSION_TEXT.fullmatch(_text(record["library_version"], "library_version", limit=64)):
        raise ContentLibraryError("Invalid library_version")
    if "version_scheme" in record and record["version_scheme"] not in VERSION_SCHEMES:
        raise ContentLibraryError("Invalid version_scheme")
    if "state" in record and record["state"] not in STATES:
        raise ContentLibraryError("Invalid library version state")
    source = _validate_source(record["source"])
    if source["kind"] != "file":
        raise ContentLibraryError("Retained version record must come from a file")
    for key, value in (("content_sha256", record["content_sha256"]), ("source sha256", source["sha256"])):
        if not isinstance(value, str) or not SHA256.fullmatch(value):
            raise ContentLibraryError("Invalid " + key)
    _utc_text(record["installed_at_utc"], "installed_at_utc")
    path = relative_path(record["path"], "version path")
    if not path.startswith(library_id + "/"):
        raise ContentLibraryError("Version path must stay inside its library folder")
    result = {"library_version": record["library_version"], "content_sha256": record["content_sha256"],
              "installed_at_utc": record["installed_at_utc"], "source": source, "path": path}
    if "version_scheme" in record:
        result["version_scheme"] = record["version_scheme"]
    if "summary" in record:
        result["summary"] = _summary(record["summary"])
    if "state" in record:
        result["state"] = record["state"]
    return result


def validate_entry(entry):
    required = {"library_id", "library_version", "profile", "content_sha256", "enabled", "installed_at_utc",
                "source", "path", "state"}
    optional = {"summary", "versions", "version_scheme"}
    if not isinstance(entry, dict) or not required <= set(entry) or set(entry) - required - optional:
        raise ContentLibraryError("Invalid library registry entry")
    library_id = _text(entry["library_id"], "library_id", limit=64)
    if not LIBRARY_ID.fullmatch(library_id):
        raise ContentLibraryError("Invalid library_id")
    if not VERSION_TEXT.fullmatch(_text(entry["library_version"], "library_version", limit=64)):
        raise ContentLibraryError("Invalid library_version")
    if "version_scheme" in entry and entry["version_scheme"] not in VERSION_SCHEMES:
        raise ContentLibraryError("Invalid version_scheme")
    if entry["profile"] not in PROFILES or type(entry["enabled"]) is not bool or entry["state"] not in STATES:
        raise ContentLibraryError("Invalid library registry entry")
    source = _validate_source(entry["source"])
    bundled = source["kind"] == "bundled"
    for key, value in (("content_sha256", entry["content_sha256"]), ("source sha256", source["sha256"])):
        if value is None:
            if not bundled:
                raise ContentLibraryError("Installed library needs a " + key)
        elif not isinstance(value, str) or not SHA256.fullmatch(value):
            raise ContentLibraryError("Invalid " + key)
    if entry["installed_at_utc"] is not None:
        _utc_text(entry["installed_at_utc"], "installed_at_utc")
    elif not bundled:
        raise ContentLibraryError("Installed library needs installed_at_utc")
    path = relative_path(entry["path"], allow_empty=True)
    if bundled != (path == ""):
        raise ContentLibraryError("Library path must match its source")
    if bundled and library_id != CORE_LIBRARY_ID:
        raise ContentLibraryError("Only the core library is bundled")
    if library_id == CORE_LIBRARY_ID and (not entry["enabled"] or entry["profile"] != "core"):
        raise ContentLibraryError("The core library stays enabled")
    result = {key: entry[key] for key in required}
    result["source"] = source
    if "version_scheme" in entry:
        result["version_scheme"] = entry["version_scheme"]
    if "summary" in entry:
        result["summary"] = _summary(entry["summary"])
    if "versions" in entry:
        raw_versions = entry["versions"]
        if not isinstance(raw_versions, list) or len(raw_versions) > MAX_VERSIONS_PER_LIBRARY:
            raise ContentLibraryError("Invalid library versions list")
        versions = [_validate_version_record(item, library_id) for item in raw_versions]
        paths = [item["path"] for item in versions]
        if len(set(paths)) != len(paths):
            raise ContentLibraryError("Duplicate library version path")
        if not bundled:
            active = next((item for item in versions if item["path"] == path), None)
            if (active is None or active["library_version"] != entry["library_version"]
                    or active["content_sha256"] != entry["content_sha256"]):
                raise ContentLibraryError("Active library version must be listed in versions")
        if versions:
            result["versions"] = versions
    return result


def _validate_app_core_marker(value):
    keys = {"app_version", "bundled_version", "bundled_sha256"}
    if not isinstance(value, dict) or set(value) != keys:
        raise ContentLibraryError("Invalid app_core_marker")
    app_version = _text(value["app_version"], "app_version", limit=64)
    bundled_version = _text(value["bundled_version"], "bundled_version", limit=64)
    if not VERSION_TEXT.fullmatch(bundled_version):
        raise ContentLibraryError("Invalid app_core_marker bundled_version")
    sha = value["bundled_sha256"]
    if sha is not None and (not isinstance(sha, str) or not SHA256.fullmatch(sha)):
        raise ContentLibraryError("Invalid app_core_marker bundled_sha256")
    return {"app_version": app_version, "bundled_version": bundled_version, "bundled_sha256": sha}


def validate_registry(value):
    """Return a normalized copy of content_libraries_v1 or raise."""
    base = {"version", "libraries", "priority", "trusted_keys"}
    optional = {"overrides_accepted", "pending_delete", "app_core_marker"}
    if (not isinstance(value, dict) or not base <= set(value) or set(value) - base - optional
            or value["version"] != REGISTRY_VERSION or not isinstance(value["libraries"], list)
            or not isinstance(value["priority"], list) or not isinstance(value["trusted_keys"], list)
            or not value["libraries"] or len(value["libraries"]) > MAX_LIBRARIES):
        raise ContentLibraryError("Invalid content library registry")
    libraries = [validate_entry(entry) for entry in value["libraries"]]
    ids = [entry["library_id"] for entry in libraries]
    if len(set(ids)) != len(ids) or CORE_LIBRARY_ID not in ids:
        raise ContentLibraryError("Registry needs unique libraries including the core library")
    if sum(1 for entry in libraries if entry["profile"] == "core") != 1:
        raise ContentLibraryError("Exactly one core library is registered")
    priority = value["priority"]
    if sorted(priority) != sorted(ids) or priority[0] != CORE_LIBRARY_ID:
        raise ContentLibraryError("Priority must list every library once with the core library first")
    try:
        keys = signing.validate_trusted_keys(value["trusted_keys"])
    except signing.SigningError as error:
        raise ContentLibraryError(str(error)) from error
    result = {"version": REGISTRY_VERSION, "libraries": libraries, "priority": list(priority), "trusted_keys": keys}
    if "overrides_accepted" in value:
        result["overrides_accepted"] = _overrides_accepted(value["overrides_accepted"], ids)
    if "pending_delete" in value:
        result["pending_delete"] = _pending_delete(value["pending_delete"])
    if "app_core_marker" in value:
        result["app_core_marker"] = _validate_app_core_marker(value["app_core_marker"])
    return result


def _pending_delete(rows):
    """Library-root relative folders a later startup deletes (review B-03)."""
    if not isinstance(rows, list) or len(rows) > MAX_PENDING_DELETE:
        raise ContentLibraryError("Invalid pending deletions")
    paths = [relative_path(row, "pending deletion") for row in rows]
    if len(set(paths)) != len(paths):
        raise ContentLibraryError("Duplicate pending deletion")
    return paths


def with_pending_delete(registry, add=(), drop=()):
    """A new registry whose pending_delete lists ``add`` and no longer lists ``drop``.

    Removing or replacing a library never deletes a folder the running
    process may still read (v2 shards are read lazily); the service's next
    startup_sync deletes these folders instead. The oldest rows are dropped
    when the list would exceed MAX_PENDING_DELETE (a leftover folder is inert).
    """
    registry = validate_registry(registry)
    gone = set(drop)
    rows = [path for path in registry.get("pending_delete", []) if path not in gone]
    rows += [relative_path(path, "pending deletion") for path in dict.fromkeys(add)
             if path not in rows and path not in gone]
    rows = rows[-MAX_PENDING_DELETE:]
    if rows:
        registry["pending_delete"] = rows
    else:
        registry.pop("pending_delete", None)
    return validate_registry(registry)


def _overrides_accepted(rows, library_ids):
    """Section 6.3 b: (library_id, id) pairs the user accepted; never for the core library."""
    if not isinstance(rows, list) or len(rows) > 100000:
        raise ContentLibraryError("Invalid accepted overrides")
    result, seen = [], set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"library_id", "id"} or row["library_id"] not in library_ids
                or row["library_id"] == CORE_LIBRARY_ID):
            raise ContentLibraryError("Invalid accepted override")
        pair = (row["library_id"], _text(row["id"], "override id", limit=CONTENT_ID_LIMIT))
        if pair in seen:
            raise ContentLibraryError("Duplicate accepted override")
        seen.add(pair)
        result.append({"library_id": pair[0], "id": pair[1]})
    return result


def accepted_overrides(registry):
    """(library_id, id) pairs of the registry's overrides_accepted (empty when absent)."""
    return frozenset((row["library_id"], row["id"]) for row in (registry or {}).get("overrides_accepted", ()))


def with_accepted_overrides(registry, library_id, content_ids):
    """A new registry accepting library_id's declared overrides for content_ids.

    Rows of the same library are replaced; the caller (the service) persists it.
    """
    registry = validate_registry(registry)
    rows = [row for row in registry.get("overrides_accepted", []) if row["library_id"] != library_id]
    rows += [{"library_id": library_id, "id": cid} for cid in dict.fromkeys(content_ids)]
    if rows:
        registry["overrides_accepted"] = rows
    else:
        registry.pop("overrides_accepted", None)
    return validate_registry(registry)


def with_trusted_key(registry, public_key_id, public_key, *, now):
    """A new registry with one learner-confirmed signing key (TOFU, section 4.5).

    now is the App clock's aware datetime. The same key again is a no-op; a
    known public_key_id with a different public key is refused (never
    replaced automatically). The service persists the result through its
    registry write (StudyStore.set_setting).
    """
    registry = validate_registry(registry)
    try:
        registry["trusted_keys"] = signing.with_trusted_key(registry["trusted_keys"], public_key_id, public_key,
                                                            now_utc_text(now))
    except signing.SigningError as error:
        raise ContentLibraryError(str(error)) from error
    return validate_registry(registry)


def pack_signature(report, registry=None):
    """The pack's SignatureCheck, trust re-decided against registry when given."""
    check = report.signature
    return check.with_trust(registry) if registry is not None else check


def install_refusal(report):
    """Reason an install must be refused whatever the learner chose, or None."""
    return report.signature.refusal_reason()


def source_signature_fields(report, registry=None):
    """signature_status (+ public_key_id, key_fingerprint) for the registry source."""
    try:
        return signing.source_signature_fields(pack_signature(report, registry))
    except signing.SigningError as error:
        raise ContentLibraryError(str(error)) from error


def registry_entry(registry, library_id):
    return next((entry for entry in registry["libraries"] if entry["library_id"] == library_id), None)


def integrated_curriculum(registry):
    """Return only the legacy extension superseded by the selected, healthy core."""
    extra = registry_entry(registry, INTEGRATED_CURRICULUM)
    core = registry_entry(registry, CORE_LIBRARY_ID)
    if not extra or not core or core["state"] == "damaged":
        return None
    version = library_version_key(extra["library_version"], "date")
    base = library_version_key(core["library_version"], "date")
    if version and version <= (20261217, 1) and base and base >= (20261223, 1):
        return extra
    return None


def effective_entries(registry):
    """Enabled, undamaged libraries in priority order; the core library first."""
    order = {library_id: index for index, library_id in enumerate(registry["priority"])}
    absorbed = integrated_curriculum(registry)
    entries = [entry for entry in registry["libraries"]
               if entry is not absorbed and entry["enabled"] and entry["state"] != "damaged"]
    return sorted(entries, key=lambda entry: order[entry["library_id"]])


def pending_restart(registry):
    return any(entry["state"] == "pending_restart" for entry in registry["libraries"])


# ---------------------------------------------------------------- the bundled content's version (section 5.7)

BUNDLED_STAMP_FILE = "bundled_library.json"  # beside teaching_content.sqlite3 in the runtime resources
BUNDLED_STAMP_FORMAT = "kanamemory-bundled-library"
BUNDLED_STAMP_VERSION = 1
BUNDLED_NOTICE_FILE = "bundled_core_notice.json"  # in the library root: which pack the bundled content replaced
_BUNDLED_STAMP_KEYS = frozenset({"format", "version", "library_id", "library_version", "version_scheme",
                                 "teaching_content_sha256"})
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_DATE_VERSION = re.compile(r"\d+(?:\.\d+)*\Z")
_SEMVER_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?\Z")
_NATURAL_TOKEN = re.compile(r"(\d+)")


def _infer_scheme(version, hint=None):
    if hint in VERSION_SCHEMES:
        return hint
    if isinstance(version, str):
        if _SEMVER_VERSION.fullmatch(version):
            return "semver"
        if _DATE_VERSION.fullmatch(version):
            return "date"
    return None


def library_version_key(version, scheme):
    """Sort key of a date-scheme library version, or None when it cannot be compared.

    Scheme "date": dot-separated digit groups as integers ("20261119.3" -> (20261119, 3), "20261121" ->
    (20261121,)), so 20261119.3 < 20261121 < 20261121.1.
    """
    if scheme != "date" or not isinstance(version, str) or not _DATE_VERSION.fullmatch(version):
        return None
    return tuple(int(part) for part in version.split("."))


def _semver_version_key(version):
    if not isinstance(version, str):
        return None
    match = _SEMVER_VERSION.fullmatch(version)
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    pre = match.group(4)
    if not pre:
        return ((major, minor, patch), 1, ())
    parts = tuple((0, int(tok)) if tok.isdigit() else (1, tok) for tok in pre.split("."))
    return ((major, minor, patch), 0, parts)


def compare_library_versions(left, left_scheme, right, right_scheme):
    """-1, 0 or 1 for left against right; None when either is not comparable."""
    scheme_a = left_scheme if left_scheme in VERSION_SCHEMES else (
        right_scheme if right_scheme in VERSION_SCHEMES else None
    )
    scheme_b = right_scheme if right_scheme in VERSION_SCHEMES else (
        left_scheme if left_scheme in VERSION_SCHEMES else None
    )
    if scheme_a is None or scheme_a != scheme_b:
        return None
    if scheme_a == "date":
        a, b = library_version_key(left, "date"), library_version_key(right, "date")
    elif scheme_a == "semver":
        a, b = _semver_version_key(left), _semver_version_key(right)
    else:
        return None
    if a is None or b is None:
        return None
    return (a > b) - (a < b)


def version_sort_key(version, scheme=None):
    """Deterministic total-order sort key for version lists (higher means newer)."""
    if not isinstance(version, str) or version == BUNDLED_VERSION:
        return (0, (), str(version or ""))
    resolved = _infer_scheme(version, scheme)
    if resolved == "date":
        parsed = library_version_key(version, "date")
        if parsed is not None:
            return (2, (0, parsed), version)
    elif resolved == "semver":
        parsed = _semver_version_key(version)
        if parsed is not None:
            return (2, (1, parsed[0], parsed[1], parsed[2]), version)
    tokens = tuple((1, int(part)) if part.isdigit() else (0, part.lower())
                   for part in _NATURAL_TOKEN.split(version) if part)
    return (1, tokens, version)


def library_versions(entry):
    """Normalized list of retained imported file version records for ``entry``."""
    if not isinstance(entry, dict):
        return []
    if "versions" in entry:
        return [json.loads(json.dumps(item)) for item in entry["versions"]]
    if entry.get("source", {}).get("kind") == "file":
        record = {
            "library_version": entry["library_version"],
            "content_sha256": entry["content_sha256"],
            "installed_at_utc": entry["installed_at_utc"],
            "source": dict(entry["source"]),
            "path": entry["path"],
        }
        if entry.get("state") == "damaged":
            record["state"] = "damaged"
        if "version_scheme" in entry:
            record["version_scheme"] = entry["version_scheme"]
        if "summary" in entry:
            record["summary"] = json.loads(json.dumps(entry["summary"]))
        return [record]
    return []


def sort_library_versions(records, *, mode="import_time", descending=True):
    """Sort version records for the version list UI.

    mode="import_time": newest/oldest installed_at_utc first (bundled core pinned first).
    mode="version": highest/lowest version number first (ties broken by import time).
    """
    if mode not in VERSION_SORT_MODES:
        raise ContentLibraryError("Invalid version sort mode")
    items = list(records)
    if mode == "import_time":
        bundled = [item for item in items if item.get("is_bundled")]
        imported = [item for item in items if not item.get("is_bundled")]
        imported.sort(
            key=lambda item: (
                item.get("installed_at_utc") or "",
                version_sort_key(item.get("library_version"), item.get("version_scheme")),
                item.get("path") or "",
            ),
            reverse=bool(descending),
        )
        return tuple(bundled + imported)
    items.sort(
        key=lambda item: (
            version_sort_key(item.get("library_version"), item.get("version_scheme")),
            item.get("installed_at_utc") or "",
            1 if item.get("is_bundled") else 0,
            item.get("path") or "",
        ),
        reverse=bool(descending),
    )
    return tuple(items)


def group_library_versions(records, *, descending=True):
    """Group version records by library_version, ordering groups by version and members by import time."""
    groups = {}
    schemes = {}
    for item in records:
        ver = str(item.get("library_version") or BUNDLED_VERSION)
        groups.setdefault(ver, []).append(item)
        if item.get("version_scheme") in VERSION_SCHEMES and ver not in schemes:
            schemes[ver] = item["version_scheme"]
    ordered_versions = sorted(
        groups,
        key=lambda ver: (version_sort_key(ver, schemes.get(ver)), ver),
        reverse=bool(descending),
    )
    result = []
    for ver in ordered_versions:
        members = sort_library_versions(groups[ver], mode="import_time", descending=descending)
        result.append((ver, members))
    return tuple(result)


def make_bundled_stamp(library_version, version_scheme, teaching_content_sha256):
    stamp = {"format": BUNDLED_STAMP_FORMAT, "version": BUNDLED_STAMP_VERSION, "library_id": CORE_LIBRARY_ID,
             "library_version": library_version, "version_scheme": version_scheme,
             "teaching_content_sha256": teaching_content_sha256}
    if bundled_stamp(stamp, teaching_content_sha256) is None:
        raise ValueError("Invalid bundled library stamp")
    return stamp


def bundled_stamp(value, teaching_content_sha256):
    """The stamp of the bundled content when ``value`` is a valid one for the teaching database actually bundled
    (``teaching_content_sha256``: its metadata.content_sha256); None for a stale, malformed or missing stamp."""
    if (not isinstance(value, dict) or set(value) != _BUNDLED_STAMP_KEYS
            or value["format"] != BUNDLED_STAMP_FORMAT or value["version"] != BUNDLED_STAMP_VERSION
            or value["library_id"] != CORE_LIBRARY_ID or value["version_scheme"] not in VERSION_SCHEMES
            or not isinstance(value["library_version"], str) or not VERSION_TEXT.fullmatch(value["library_version"])
            or not isinstance(value["teaching_content_sha256"], str)
            or not _SHA256.fullmatch(value["teaching_content_sha256"])
            or value["teaching_content_sha256"] != teaching_content_sha256):
        return None
    return dict(value)


def app_core_marker(app_version, stamp):
    """Marker identifying this App build + bundled core content for App-update auto-selection."""
    return {
        "app_version": str(app_version),
        "bundled_version": bundled_core_version(stamp),
        "bundled_sha256": stamp["teaching_content_sha256"] if stamp else None,
    }


def _apply_version_to_entry(entry, record, *, state):
    updated = {
        "library_id": entry["library_id"],
        "library_version": record["library_version"],
        "profile": entry["profile"],
        "content_sha256": record["content_sha256"],
        "enabled": entry["enabled"],
        "installed_at_utc": record["installed_at_utc"],
        "source": dict(record["source"]),
        "path": record["path"],
        "state": state,
    }
    if "version_scheme" in record:
        updated["version_scheme"] = record["version_scheme"]
    if "summary" in record:
        updated["summary"] = json.loads(json.dumps(record["summary"]))
    elif "summary" in entry:
        updated["summary"] = json.loads(json.dumps(entry["summary"]))
    return updated


def core_selected_on_app_update(registry, stamp, app_version, *, scheme_lookup=None):
    """On an App update (or first launch with marker), select the highest-version core library
    among the bundled core and all retained imported core versions — never deleting any version
    and never touching extension libraries.

    On an ordinary restart of the same App build + bundled content, respects whatever core
    version the user manually selected (returns None unless the bundled label alone needs sync).
    """
    core_existing = registry_entry(registry, CORE_LIBRARY_ID)
    if core_existing is None:
        return None
    existing_versions = library_versions(core_existing)
    if stamp is None and not existing_versions and "app_core_marker" not in registry:
        synced = with_bundled_version(registry, stamp)
        return (synced, None) if synced is not None else None
    marker = app_core_marker(app_version, stamp)
    if registry.get("app_core_marker") == marker:
        synced = with_bundled_version(registry, stamp)
        return (synced, None) if synced is not None else None
    updated = json.loads(json.dumps(registry))
    updated["app_core_marker"] = marker
    core = registry_entry(updated, CORE_LIBRARY_ID)
    versions = library_versions(core)
    prev_kind = core["source"]["kind"]
    prev_version = core["library_version"]
    prev_path = core["path"]
    prev_sha = core["content_sha256"]

    if stamp is not None:
        active_record = (
            next((r for r in versions if r["path"] == prev_path), None)
            if prev_kind == "file"
            else None
        )
        active_damaged = core["state"] == "damaged" or (active_record is not None and active_record.get("state") == "damaged")
        active_incomparable = False
        if active_record is not None and not active_damaged:
            active_scheme = active_record.get("version_scheme") or (scheme_lookup(active_record) if scheme_lookup else None)
            if compare_library_versions(
                active_record["library_version"], active_scheme, stamp["library_version"], stamp["version_scheme"]
            ) is None:
                active_incomparable = True

        if active_incomparable:
            new_core = core
        else:
            best_record, best_scheme = None, None
            for record in versions:
                if record.get("state") == "damaged" or (core["state"] == "damaged" and record["path"] == prev_path):
                    continue
                scheme = record.get("version_scheme") or (scheme_lookup(record) if scheme_lookup else None)
                if best_record is None:
                    order = compare_library_versions(
                        record["library_version"], scheme, stamp["library_version"], stamp["version_scheme"]
                    )
                    if order is not None and order > 0:
                        best_record, best_scheme = record, scheme
                else:
                    order = compare_library_versions(
                        record["library_version"], scheme, best_record["library_version"], best_scheme
                    )
                    if order is not None and (
                        order > 0
                        or (order == 0 and (record["installed_at_utc"], record["path"]) > (best_record["installed_at_utc"], best_record["path"]))
                    ):
                        best_record, best_scheme = record, scheme
            if best_record is None:
                new_core = core_entry(stamp)
                if versions:
                    new_core["versions"] = versions
            else:
                new_core = _apply_version_to_entry(core, best_record, state="ready")
                new_core["versions"] = versions
            updated["libraries"][updated["libraries"].index(core)] = new_core
    else:
        if prev_kind == "bundled" and core["library_version"] != BUNDLED_VERSION:
            core["library_version"] = BUNDLED_VERSION
        new_core = core

    changed_selection = (
        new_core["source"]["kind"] != prev_kind
        or new_core["path"] != prev_path
        or new_core["content_sha256"] != prev_sha
    )
    notice = None
    if changed_selection:
        notice = {
            "replaced_version": prev_version,
            "bundled_version": new_core["library_version"],
            "selected_version": new_core["library_version"],
            "selected_kind": new_core["source"]["kind"],
            "previous_kind": prev_kind,
        }
    return validate_registry(updated), notice


def core_reverted_to_bundled(registry, stamp, core_scheme):
    """Legacy entry point retained for tests: switches core to bundled when stamp >= imported core,
    preserving retained imported versions instead of deleting them."""
    entry = registry_entry(registry, CORE_LIBRARY_ID)
    if entry is None or entry["source"]["kind"] != "file" or stamp is None:
        return None
    order = compare_library_versions(stamp["library_version"], stamp["version_scheme"],
                                     entry["library_version"], core_scheme)
    if order is None or order < 0:
        return None
    registry = json.loads(json.dumps(registry))
    core = registry_entry(registry, CORE_LIBRARY_ID)
    versions = library_versions(core)
    replacement = core_entry(stamp)
    if versions:
        replacement["versions"] = versions
    registry["libraries"][registry["libraries"].index(core)] = replacement
    return validate_registry(registry), {"replaced_version": entry["library_version"],
                                         "bundled_version": stamp["library_version"],
                                         "selected_version": stamp["library_version"],
                                         "selected_kind": "bundled",
                                         "previous_kind": "file"}


def duplicate_version_warning(manifest, existing_entry, bundled_stamp=None):
    """Check whether importing ``manifest`` duplicates an already-present version.

    Returns ``(warning_sentence, exact_content)`` when extra user confirmation is required,
    else ``(None, False)``. Never a hard refusal: users may keep multiple versions or re-import
    an identical copy after explicit confirmation.
    """
    versions = library_versions(existing_entry) if existing_entry is not None else []
    active_damaged_path = (
        existing_entry["path"]
        if (existing_entry is not None and existing_entry.get("source", {}).get("kind") == "file"
            and existing_entry.get("state") == "damaged")
        else None
    )
    healthy = [
        record for record in reversed(versions)
        if record.get("state") != "damaged" and record["path"] != active_damaged_path
    ]
    for record in healthy:
        if (record["library_version"] == manifest["library_version"]
                and record["content_sha256"] == manifest["content_sha256"]):
            return (
                f"已存在完全相同的导入版本（版本 {record['library_version']}，内容一致），"
                "再次导入需要额外确认并会保留另一份副本",
                True,
            )
    for record in healthy:
        if record["library_version"] == manifest["library_version"]:
            return (
                f"已存在相同版本号 {manifest['library_version']} 的导入版本（内容不同），"
                "再次导入需要额外确认并会额外保留一份副本",
                False,
            )
    if (manifest["profile"] == "core" and bundled_stamp is not None
            and manifest["library_version"] == bundled_stamp["library_version"]):
        return (
            f"此核心库的版本号 {manifest['library_version']} 与当前应用内建核心库相同，"
            "再次导入需要额外确认并会保留一份导入副本",
            True,
        )
    return None, False


def older_core_note(manifest, bundled_stamp):
    """Informational note when importing a core pack older than bundled core (still installable)."""
    if bundled_stamp is None or manifest["profile"] != "core":
        return None
    order = compare_library_versions(
        manifest["library_version"], manifest.get("version_scheme"),
        bundled_stamp["library_version"], bundled_stamp["version_scheme"],
    )
    if order is not None and order < 0:
        return (
            f"提示：此核心库版本（{manifest['library_version']}）旧于当前应用内建核心库（{bundled_stamp['library_version']}）；"
            "导入后将默认选中最新导入的此版本，可随时一键切换回内建核心库。"
        )
    return None


def bundled_precheck_error(manifest, stamp):
    """Deprecated hard refusal (kept for legacy helper callers; multi-version flow uses duplicate_version_warning)."""
    if stamp is None or manifest["profile"] != "core":
        return None
    order = compare_library_versions(manifest["library_version"], manifest.get("version_scheme"),
                                     stamp["library_version"], stamp["version_scheme"])
    if order is None or order > 0:
        return None
    if order == 0:
        return f"这个核心库文件的版本 {manifest['library_version']} 与应用内置的内容相同，不需要安装"
    return (f"这个核心库文件的版本 {manifest['library_version']} 比应用内置的内容（{stamp['library_version']}）旧，"
            "不能安装")


def same_version_error(manifest, installed):
    """Deprecated hard refusal (kept for legacy helper callers; multi-version flow uses duplicate_version_warning)."""
    if (installed is None or installed["source"]["kind"] != "file" or installed["state"] == "damaged"
            or installed["library_version"] != manifest["library_version"]):
        return None
    return f"这个内容库的版本 {manifest['library_version']} 已经安装，不需要再安装"


def with_installed_version(registry, entry_record, *, profile, library_id, enabled=None):
    """Register a newly imported version, retaining all previous versions and selecting the newly
    imported one as active (most recently imported default)."""
    registry = validate_registry(registry)
    existing = registry_entry(registry, library_id)
    versions = library_versions(existing) if existing is not None else []
    if len(versions) >= MAX_VERSIONS_PER_LIBRARY:
        raise ValueError(f"每个内容库最多保留 {MAX_VERSIONS_PER_LIBRARY} 个版本，请先删除不需要的旧版本。")
    record = _validate_version_record(entry_record, library_id)
    versions.append(record)
    active_enabled = True if library_id == CORE_LIBRARY_ID else (
        bool(enabled) if enabled is not None else (True if existing is None else bool(existing["enabled"]))
    )
    new_entry = {
        "library_id": library_id,
        "library_version": record["library_version"],
        "profile": profile,
        "content_sha256": record["content_sha256"],
        "enabled": active_enabled,
        "installed_at_utc": record["installed_at_utc"],
        "source": dict(record["source"]),
        "path": record["path"],
        "state": "pending_restart",
        "versions": versions,
    }
    if "version_scheme" in record:
        new_entry["version_scheme"] = record["version_scheme"]
    if "summary" in record:
        new_entry["summary"] = json.loads(json.dumps(record["summary"]))
    if existing is None:
        registry["libraries"].append(new_entry)
        registry["priority"].append(library_id)
    else:
        registry["libraries"][registry["libraries"].index(existing)] = new_entry
    return validate_registry(registry), new_entry


def _matches_loaded(loaded_registry, library_id, *, kind, path, sha256, enabled):
    if loaded_registry is None:
        return kind == "bundled" and library_id == CORE_LIBRARY_ID
    mirrored = registry_entry(loaded_registry, library_id)
    if mirrored is None:
        return False
    return (
        mirrored["source"]["kind"] == kind
        and mirrored["path"] == path
        and mirrored["content_sha256"] == sha256
        and bool(mirrored["enabled"]) == bool(enabled)
    )


def with_selected_version(registry, library_id, version_path, *, loaded_registry=None):
    """Switch ``library_id``'s active version to an already-retained imported version ``version_path``."""
    registry = validate_registry(registry)
    existing = registry_entry(registry, library_id)
    if existing is None:
        raise ValueError("没有这个内容库。")
    versions = library_versions(existing)
    target = next((item for item in versions if item["path"] == version_path), None)
    if target is None:
        raise ValueError("没有找到这个内容库版本。")
    same_active = (
        existing["source"]["kind"] == "file"
        and existing["path"] == target["path"]
        and existing["content_sha256"] == target["content_sha256"]
        and existing["state"] != "damaged"
    )
    if same_active:
        return registry, existing, False
    already_loaded = _matches_loaded(
        loaded_registry, library_id,
        kind="file", path=target["path"], sha256=target["content_sha256"], enabled=existing["enabled"],
    )
    new_entry = _apply_version_to_entry(existing, target, state="ready" if already_loaded else "pending_restart")
    new_entry["versions"] = versions
    registry["libraries"][registry["libraries"].index(existing)] = new_entry
    return validate_registry(registry), new_entry, True


def with_selected_bundled_core(registry, stamp, *, loaded_registry=None):
    """Switch the core library back to the built-in bundled core while retaining all imported core versions."""
    registry = validate_registry(registry)
    existing = registry_entry(registry, CORE_LIBRARY_ID)
    if existing is None:
        raise ValueError("没有核心库记录。")
    versions = library_versions(existing)
    if existing["source"]["kind"] == "bundled":
        return registry, existing, False
    already_loaded = _matches_loaded(
        loaded_registry, CORE_LIBRARY_ID,
        kind="bundled", path="", sha256=None, enabled=True,
    )
    replacement = core_entry(stamp)
    replacement["state"] = "ready" if already_loaded else "pending_restart"
    if versions:
        replacement["versions"] = versions
    registry["libraries"][registry["libraries"].index(existing)] = replacement
    return validate_registry(registry), replacement, True


def with_deleted_versions(registry, library_id, version_paths, *, stamp=None, loaded_registry=None):
    """Delete one or more retained imported versions of ``library_id`` (single or batch).

    Never deletes the built-in bundled core. If the active version is among the deleted ones,
    falls back to the most recently imported remaining version (or bundled core for core library;
    removes the extension library entry if no versions remain).
    """
    registry = validate_registry(registry)
    existing = registry_entry(registry, library_id)
    if existing is None:
        raise ValueError("没有这个内容库。")
    targets = list(dict.fromkeys(version_paths))
    if not targets:
        raise ValueError("请先选择要删除的版本。")
    if BUNDLED_VERSION_KEY in targets:
        raise ValueError("内置核心库不能删除。")
    versions = library_versions(existing)
    by_path = {item["path"]: item for item in versions}
    missing = [path for path in targets if path not in by_path]
    if missing:
        raise ValueError("包含不存在的版本记录，请刷新后重试。")
    target_set = set(targets)
    remaining = [item for item in versions if item["path"] not in target_set]
    active_deleted = existing["source"]["kind"] == "file" and existing["path"] in target_set
    library_removed = False
    new_active_version = existing["library_version"]
    new_active_kind = existing["source"]["kind"]

    if not active_deleted:
        updated_entry = dict(existing)
        if remaining:
            updated_entry["versions"] = remaining
        else:
            updated_entry.pop("versions", None)
        registry["libraries"][registry["libraries"].index(existing)] = updated_entry
    elif library_id == CORE_LIBRARY_ID:
        if remaining:
            fallback = max(remaining, key=lambda item: (item["installed_at_utc"], item["path"]))
            already_loaded = _matches_loaded(
                loaded_registry, CORE_LIBRARY_ID,
                kind="file", path=fallback["path"], sha256=fallback["content_sha256"], enabled=True,
            )
            updated_entry = _apply_version_to_entry(
                existing, fallback, state="ready" if already_loaded else "pending_restart"
            )
            updated_entry["versions"] = remaining
            new_active_version, new_active_kind = updated_entry["library_version"], "file"
        else:
            already_loaded = _matches_loaded(
                loaded_registry, CORE_LIBRARY_ID,
                kind="bundled", path="", sha256=None, enabled=True,
            )
            updated_entry = core_entry(stamp)
            updated_entry["state"] = "ready" if already_loaded else "pending_restart"
            new_active_version, new_active_kind = updated_entry["library_version"], "bundled"
        registry["libraries"][registry["libraries"].index(existing)] = updated_entry
    else:
        if remaining:
            fallback = max(remaining, key=lambda item: (item["installed_at_utc"], item["path"]))
            already_loaded = _matches_loaded(
                loaded_registry, library_id,
                kind="file", path=fallback["path"], sha256=fallback["content_sha256"], enabled=existing["enabled"],
            )
            updated_entry = _apply_version_to_entry(
                existing, fallback, state="ready" if already_loaded else "pending_restart"
            )
            updated_entry["versions"] = remaining
            registry["libraries"][registry["libraries"].index(existing)] = updated_entry
            new_active_version, new_active_kind = updated_entry["library_version"], "file"
        else:
            if any(row["library_id"] == library_id for row in registry.get("overrides_accepted", ())):
                registry = with_accepted_overrides(registry, library_id, ())
                existing = registry_entry(registry, library_id)
            registry["libraries"].remove(existing)
            registry["priority"].remove(library_id)
            library_removed = True
            new_active_version, new_active_kind = None, None

    registry = with_pending_delete(registry, add=tuple(targets))
    return validate_registry(registry), {
        "deleted_paths": tuple(targets),
        "active_changed": active_deleted,
        "library_removed": library_removed,
        "new_active_version": new_active_version,
        "new_active_kind": new_active_kind,
    }


def change_blocked_reason(*, backup_busy=False, focused=False):
    """Section 5.3: no exclusive stage (backup or restore) and the learner not on a practice page
    (``focused``). A round the learner has left does not block: every change takes effect after the
    restart, whose ordinary exit and start archive that round as always."""
    if backup_busy:
        return "备份或恢复正在进行，请等它结束后再更改内容库。"
    if focused:
        return "当前练习还没有结束，请先完成或退出练习，再更改内容库。"
    return None


# ---------------------------------------------------------------- manifest

def _string_list(value, name, *, limit=100000, item_limit=CONTENT_ID_LIMIT):
    if not isinstance(value, list) or len(value) > limit:
        raise ContentLibraryError("Invalid " + name)
    for item in value:
        _text(item, name + " entry", limit=item_limit)
    if len(set(value)) != len(value):
        raise ContentLibraryError("Duplicate " + name + " entry")
    return list(value)


def _file_table(files):
    if not isinstance(files, dict) or not files:
        raise ContentLibraryError("Invalid file table")
    if len(files) > MAX_PACK_MEMBERS:
        raise ContentLibraryError("Library pack has too many files")
    total, result = 0, {}
    for path, info in files.items():
        name = relative_path(path, "file path")
        if (name == MANIFEST_FILE or not isinstance(info, dict) or set(info) != {"bytes", "sha256"}
                or type(info["bytes"]) is not int or info["bytes"] < 0
                or not isinstance(info["sha256"], str) or not SHA256.fullmatch(info["sha256"])):
            raise ContentLibraryError("Invalid file entry: " + str(path)[:200])
        if info["bytes"] > MAX_FILE_BYTES:
            raise ContentLibraryError("Library file exceeds its size limit: " + name[:200])
        total += info["bytes"]
        result[name] = {"bytes": info["bytes"], "sha256": info["sha256"]}
    if total > MAX_UNPACKED_BYTES:
        raise ContentLibraryError("Library members exceed their total size limit")
    return result


def app_version_key(text):
    """The numbers of a dotted app version (0.36.0 -> (0, 36, 0, 0)), or None when the text is not one."""
    text = text.strip() if isinstance(text, str) else ""
    if not APP_VERSION.fullmatch(text):
        return None
    numbers = tuple(int(part) for part in text.split("."))
    return numbers + (0,) * (4 - len(numbers))


def app_too_old(manifest, app_version):
    """requires.app_min_version of a manifest when the running app is older than it, else None.

    Compared number by number (0.36 equals 0.36.0). A requirement or an app version that is not a dotted
    number cannot be compared and refuses nothing: packs written before the comparison existed may hold any
    text in that field. The pack tool writes only comparable values.
    """
    needed = manifest.get("requires", {}).get("app_min_version")
    wanted, have = app_version_key(needed), app_version_key(app_version)
    return needed.strip() if wanted is not None and have is not None and have < wanted else None


def validate_manifest(value):
    """Return a normalized manifest (section 4.2) or raise ContentLibraryError."""
    required = {"format", "version", "library_id", "library_version", "version_scheme", "title", "profile",
                "requires", "layers", "files", "content_sha256", "provides"}
    optional = {"description", "language_pair", "authors", "license", "license_notice", "teaching_profile",
                "references", "depends_libraries", "overrides", "retires", "aliases", "merge_policies",
                "fingerprints", "revisions", "signature"}
    if not isinstance(value, dict) or not required <= set(value) or set(value) - required - optional:
        raise ContentLibraryError("Invalid library manifest")
    if value["format"] != PACK_FORMAT or value["version"] != PACK_VERSION:
        raise ContentLibraryError("Unsupported library pack format")
    result = {"format": PACK_FORMAT, "version": PACK_VERSION}
    result["library_id"] = _text(value["library_id"], "library_id", limit=64)
    if not LIBRARY_ID.fullmatch(result["library_id"]):
        raise ContentLibraryError("Invalid library_id")
    result["library_version"] = _text(value["library_version"], "library_version", limit=64)
    if not VERSION_TEXT.fullmatch(result["library_version"]) or value["version_scheme"] not in VERSION_SCHEMES:
        raise ContentLibraryError("Invalid library_version")
    result["version_scheme"] = value["version_scheme"]
    result["title"] = _text(value["title"], "title", limit=200)
    if value["profile"] not in PROFILES:
        raise ContentLibraryError("Invalid library profile")
    result["profile"] = value["profile"]
    for key in ("description", "language_pair", "license", "license_notice"):
        if key in value:
            result[key] = _text(value[key], key, allow_empty=True, limit=20000)
    if "authors" in value:
        result["authors"] = _string_list(value["authors"], "authors", limit=100, item_limit=200)
    if "teaching_profile" in value:
        if value["teaching_profile"] not in TEACHING_PROFILES:
            raise ContentLibraryError("Invalid teaching profile")
        result["teaching_profile"] = value["teaching_profile"]
    requires = value["requires"]
    if (not isinstance(requires, dict) or set(requires) - {"app_min_version", "teaching_format", "namespace_version"}
            or requires.get("teaching_format") != 1 or requires.get("namespace_version") != NAMESPACE_VERSION):
        raise ContentLibraryError("Unsupported library requirements")
    result["requires"] = {"teaching_format": 1, "namespace_version": NAMESPACE_VERSION}
    if "app_min_version" in requires:
        result["requires"]["app_min_version"] = _text(requires["app_min_version"], "app_min_version", limit=32)
    result["files"] = _file_table(value["files"])
    if value["content_sha256"] != content_digest(result["files"]):
        raise ContentLibraryError("Library content checksum does not match its file table")
    result["content_sha256"] = value["content_sha256"]
    layers = value["layers"]
    if not isinstance(layers, dict) or set(layers) - set(LAYERS):
        raise ContentLibraryError("Invalid layer table")
    result["layers"] = {}
    for layer in LAYERS:
        paths = _string_list(layers.get(layer, []), layer + " layer", limit=20000, item_limit=512)
        for path in paths:
            if relative_path(path, layer + " layer path") not in result["files"] or not path.startswith(LAYER_PREFIX[layer]):
                raise ContentLibraryError("Layer lists a file outside its folder: " + path[:200])
            if layer == "notice" and path != NOTICE_FILE:
                raise ContentLibraryError("The notice layer holds only NOTICE.txt")
        result["layers"][layer] = paths
    if NOTICE_FILE not in result["files"]:
        raise ContentLibraryError("Library pack needs NOTICE.txt")
    provides = value["provides"]
    if not isinstance(provides, dict) or not {"items", "namespaces"} <= set(provides) \
            or set(provides) - {"items", "namespaces", "routes"}:
        raise ContentLibraryError("Invalid provides table")
    names = _string_list(provides["namespaces"], "namespaces", limit=1000, item_limit=80)
    if any(not NAMESPACE_NAME.fullmatch(name) for name in names):
        raise ContentLibraryError("Invalid namespace name")
    result["provides"] = {"items": _string_list(provides["items"], "items"), "namespaces": names}
    if "routes" in provides:  # route ids of the study_routes namespace (design 10, shape only)
        result["provides"]["routes"] = _string_list(provides["routes"], "routes", limit=1000, item_limit=512)
    declared = {path[len(LAYER_PREFIX["teaching"]):-5] for path in result["layers"]["teaching"] if path.endswith(".json")}
    if declared != set(names) and TEACHING_PACK_FILE not in result["files"]:
        raise ContentLibraryError("Teaching files and provided namespaces disagree")
    if result["profile"] != "core" and (LEXICON_FILE in result["files"] or TEACHING_PACK_FILE in result["files"]):
        raise ContentLibraryError("Only the core library may carry a lexicon or a teaching database")
    fingerprints = value.get("fingerprints", {})
    if (not isinstance(fingerprints, dict) or set(fingerprints) - set(result["provides"]["items"])
            or any(not isinstance(v, str) or not SHA256.fullmatch(v) for v in fingerprints.values())):
        raise ContentLibraryError("Invalid item fingerprints")
    result["fingerprints"] = dict(fingerprints)
    revisions = value.get("revisions", {})
    if (not isinstance(revisions, dict) or set(revisions) - set(result["provides"]["items"])
            or any(not isinstance(v, str) or len(v) > 200 for v in revisions.values())):
        raise ContentLibraryError("Invalid item revisions")
    if "revisions" in value:
        result["revisions"] = dict(revisions)
    references = value.get("references", [])
    if not isinstance(references, list) or len(references) > 100000:
        raise ContentLibraryError("Invalid references")
    result["references"] = []
    for reference in references:
        if (not isinstance(reference, dict) or not {"id", "kind", "requirement"} <= set(reference)
                or set(reference) - {"id", "kind", "requirement", "note"} or reference["kind"] != "item"
                or reference["requirement"] not in REQUIREMENTS):
            raise ContentLibraryError("Invalid reference")
        result["references"].append({"id": _text(reference["id"], "reference id"), "kind": "item",
                                     "requirement": reference["requirement"],
                                     "note": _text(reference.get("note", ""), "reference note", allow_empty=True, limit=2000)})
    depends = value.get("depends_libraries", [])
    if not isinstance(depends, list) or len(depends) > MAX_LIBRARIES:
        raise ContentLibraryError("Invalid library dependencies")
    result["depends_libraries"] = []
    for item in depends:
        if (not isinstance(item, dict) or set(item) != {"library_id", "version_range"}
                or not isinstance(item["library_id"], str) or not LIBRARY_ID.fullmatch(item["library_id"])):
            raise ContentLibraryError("Invalid library dependency")
        result["depends_libraries"].append({"library_id": item["library_id"],
                                            "version_range": _text(item["version_range"], "version_range", allow_empty=True, limit=200)})
    for key, fields in (("overrides", {"id", "reason"}), ("retires", {"id", "replaced_by", "reason"})):
        rows = value.get(key, [])
        if not isinstance(rows, list) or len(rows) > 100000:
            raise ContentLibraryError("Invalid " + key)
        result[key] = []
        for row in rows:
            if not isinstance(row, dict) or "id" not in row or set(row) - fields:
                raise ContentLibraryError("Invalid " + key + " entry")
            entry = {"id": _text(row["id"], key + " id"), "reason": _text(row.get("reason", ""), key + " reason", allow_empty=True, limit=2000)}
            if key == "retires":
                entry["replaced_by"] = _text(row["replaced_by"], "replaced_by") if row.get("replaced_by") is not None else None
            result[key].append(entry)
    aliases = value.get("aliases", {})
    if not isinstance(aliases, dict) or len(aliases) > 100000:
        raise ContentLibraryError("Invalid aliases")
    result["aliases"] = {_text(old, "alias"): _text(new, "alias target") for old, new in aliases.items()}
    policies = value.get("merge_policies", {})
    if not isinstance(policies, dict) or any(not isinstance(k, str) or not NAMESPACE_NAME.fullmatch(k)
                                             or v not in MERGE_POLICIES for k, v in policies.items()):
        raise ContentLibraryError("Invalid merge policies")
    if result["profile"] != "core" and "singleton" in policies.values():
        raise ContentLibraryError("Only the core library may declare singleton namespaces")
    result["merge_policies"] = dict(policies)
    if "signature" in value:
        block = value["signature"]
        # Shape only; content_library_signing decides valid/invalid/untrusted_key.
        if (not isinstance(block, dict) or len(block) > 8
                or any(not isinstance(k, str) or not isinstance(v, str) or len(k) > 64 or len(v) > 512
                       for k, v in block.items())):
            raise ContentLibraryError("Invalid signature block")
        result["signature"] = dict(block)
    return result


def validate_namespace_document(value, name):
    if (not isinstance(value, dict) or set(value) != {"format", "version", "name", "payload"}
            or value["format"] != NAMESPACE_FORMAT or value["version"] != NAMESPACE_VERSION or value["name"] != name):
        raise ContentLibraryError("Invalid teaching namespace document: " + name)
    return value


def manifest_summary(manifest):
    """The small registry copy of a manifest shown in the library list."""
    summary = {"title": manifest["title"], "families": count_families(manifest["provides"]["items"]),
               "namespaces": list(manifest["provides"]["namespaces"]), "item_count": len(manifest["provides"]["items"])}
    for key in ("description", "language_pair", "teaching_profile"):
        if key in manifest:
            summary[key] = manifest[key]
    return summary


# ---------------------------------------------------------------- pack file

@dataclass(frozen=True)
class PackReport:
    manifest: dict
    files: dict
    teaching_documents: tuple  # (namespace, path) pairs for JSON teaching files
    has_teaching_pack: bool
    has_lexicon: bool
    total_bytes: int
    signed: bool
    signature: signing.SignatureCheck = field(default=signing.SignatureCheck("unsigned"))
    study_routes: object = None  # raw JSON payload of teaching/study_routes.json (design 10), or None


def _check_entry(info):
    if info.is_dir():
        return None
    if (info.external_attr >> 16) & 0o170000 == 0o120000:
        raise ContentLibraryError("Library packs cannot contain links")
    name = relative_path(info.filename, "pack entry")
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name.rsplit("/", 1)[-1] else ""
    if suffix and "." + suffix in FORBIDDEN_SUFFIXES:
        raise ContentLibraryError("Executable code or credential material is not library content: " + name[:200])
    if info.file_size > MAX_FILE_BYTES:
        raise ContentLibraryError("Library file exceeds its size limit: " + name[:200])
    return name


_BLOCK_BYTES = 1024 * 1024  # one block of a member read from the archive


def _starts_like_zip(path):
    """Whether the file begins with a ZIP signature (then a ZIP that cannot be opened was damaged)."""
    try:
        with open(path, "rb") as stream:
            return stream.read(4) in _ZIP_SIGNATURES
    except (OSError, TypeError):
        return False


def _hash_member(archive, info, expected_size, *, sink=None, keep=False):
    """sha256 of one member read block by block, checked against its manifest size. ``sink``: a binary file
    each block is also written to (the member is unpacked in the same pass). ``keep``: also return the
    member's bytes (a teaching document, bounded by MAX_TEACHING_BYTES, is parsed whole)."""
    digest, total, kept = hashlib.sha256(), 0, []
    with archive.open(info) as stream:
        while True:
            block = stream.read(_BLOCK_BYTES)
            if not block:
                break
            total += len(block)
            if total > expected_size:
                raise ContentLibraryError("Library file is larger than its manifest says: " + info.filename[:200])
            digest.update(block)
            if sink is not None:
                sink.write(block)
            if keep:
                kept.append(block)
    if total != expected_size:
        raise ContentLibraryError("Library file size does not match its manifest: " + info.filename[:200])
    return (digest.hexdigest(), b"".join(kept)) if keep else digest.hexdigest()


def _write_member(unpack, name, raw=None, archive=None, info=None, expected_size=None, keep=False):
    """One member through _hash_member into ``unpack(name)`` (None: not unpacked); ``raw``: bytes already read."""
    sink = unpack(name) if unpack is not None else None
    try:
        if raw is not None:
            if sink is not None:
                sink.write(raw)
            return None
        return _hash_member(archive, info, expected_size, sink=sink, keep=keep)
    finally:
        if sink is not None:
            sink.close()


def validate_library_pack(zip_path, *, registry=None, unpack=None, check_manifest=None, decode=None):
    """File-level validation of a library pack: shape, suffixes, sizes, sha256.

    Returns a PackReport whose signature (a SignatureCheck) has status
    unsigned, valid, invalid or untrusted_key; trust is decided against the
    registry's trusted_keys (none given: every valid key is untrusted_key).
    An invalid signature is reported, not raised: install_refusal(report)
    and PackPrecheck.blocking_reasons refuse it. Teaching JSON documents are parsed for shape;
    the learner-table check on bundled databases is the service's job.

    Streaming (design 08 section 16.10): members are read one at a time in blocks and each is decompressed
    once. ``unpack(name)`` returns a binary file opened for writing (or None): every member, manifest.json
    included, is written there while it is hashed. ``check_manifest(manifest)`` runs on the validated
    manifest before any other member is read (an early refusal reads nothing more). ``decode(payload)`` checks
    a teaching document's typed values while the document is in hand. The size limits are checked against
    the archive's own entries before anything is decompressed.
    """
    try:
        archive = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as error:
        raise ContentLibraryError("Damaged library pack ZIP file" if _starts_like_zip(zip_path)
                                  else "Not a library pack ZIP file") from error
    with archive:
        members, declared = {}, 0
        for info in archive.infolist():
            name = _check_entry(info)
            if name is None:
                continue
            if name in members:
                raise ContentLibraryError("Duplicate pack entry: " + name[:200])
            members[name] = info
            if len(members) > MAX_PACK_MEMBERS + 1:
                raise ContentLibraryError("Library pack has too many files")
            if name != MANIFEST_FILE:
                declared += info.file_size
        if MANIFEST_FILE not in members:
            raise ContentLibraryError("Library pack has no manifest.json")
        if declared > MAX_UNPACKED_BYTES:
            raise ContentLibraryError("Library members exceed their total size limit")
        if members[MANIFEST_FILE].file_size > MAX_MANIFEST_BYTES:
            raise ContentLibraryError("Library manifest is too large")
        try:
            manifest_bytes = archive.read(members[MANIFEST_FILE])
            raw_manifest = json.loads(manifest_bytes.decode("utf-8"))
            manifest = validate_manifest(raw_manifest)
        except (UnicodeDecodeError, ValueError) as error:
            if isinstance(error, ContentLibraryError):
                raise
            raise ContentLibraryError("Library manifest is not valid JSON") from error
        if check_manifest is not None:
            check_manifest(manifest)
        listed = set(members) - {MANIFEST_FILE}
        if listed != set(manifest["files"]):
            raise ContentLibraryError("Pack files and manifest file table disagree")
        allowed_roots = {prefix.rstrip("/") for prefix in LAYER_PREFIX.values() if prefix}
        for name in members:
            root = name.split("/", 1)[0] if "/" in name else None
            if name != MANIFEST_FILE and (root is not None and root not in allowed_roots
                                          or root is None and name not in {NOTICE_FILE, SIGNATURE_FILE}):
                raise ContentLibraryError("Unexpected file in library pack: " + name[:200])
        teaching = {}  # path -> namespace name of the JSON teaching documents
        for path in manifest["layers"]["teaching"]:
            if path == TEACHING_PACK_FILE:
                continue
            if not path.endswith(".json"):
                raise ContentLibraryError("Teaching layer holds only namespace JSON documents")
            name = path[len(LAYER_PREFIX["teaching"]):-5]
            if not NAMESPACE_NAME.fullmatch(name) or name not in manifest["provides"]["namespaces"]:
                raise ContentLibraryError("Teaching document is not a declared namespace: " + path[:200])
            if manifest["files"][path]["bytes"] > MAX_TEACHING_BYTES:
                raise ContentLibraryError("Teaching namespace exceeds its size limit: " + name)
            teaching[path] = name
        for layer in ("lexicon", "annotations", "review"):
            for path in manifest["layers"][layer]:
                if not path.endswith((".sqlite3", ".json", ".txt")):
                    raise ContentLibraryError("Unexpected file type in " + layer + " layer: " + path[:200])
        if TEACHING_PACK_FILE in manifest["files"] and TEACHING_PACK_FILE not in manifest["layers"]["teaching"]:
            raise ContentLibraryError("Teaching database must be listed in the teaching layer")
        if LEXICON_FILE in manifest["files"] and LEXICON_FILE not in manifest["layers"]["lexicon"]:
            raise ContentLibraryError("Lexicon must be listed in the lexicon layer")
        _write_member(unpack, MANIFEST_FILE, raw=manifest_bytes)
        total, route_payload = 0, None
        for name, info in members.items():
            if name == MANIFEST_FILE:
                continue
            expected = manifest["files"][name]
            result = _write_member(unpack, name, archive=archive, info=info, expected_size=expected["bytes"],
                                   keep=name in teaching)
            digest, raw = result if name in teaching else (result, None)
            if digest != expected["sha256"]:
                raise ContentLibraryError("Library file checksum mismatch: " + name[:200])
            total += expected["bytes"]
            if raw is None:
                continue
            namespace = teaching[name]
            try:
                document = validate_namespace_document(json.loads(raw.decode("utf-8")), namespace)
            except (UnicodeDecodeError, ValueError, RecursionError) as error:
                if isinstance(error, ContentLibraryError):
                    raise
                raise ContentLibraryError("Teaching document is not valid JSON: " + namespace) from error
            del raw
            if decode is not None:
                decode(document["payload"])
            if namespace == ROUTE_NAMESPACE:
                route_payload = document["payload"]
            del document
        documents = tuple((name, path) for path, name in teaching.items())
        return PackReport(manifest=manifest, files=dict(manifest["files"]), teaching_documents=documents,
                          has_teaching_pack=TEACHING_PACK_FILE in manifest["files"],
                          has_lexicon=LEXICON_FILE in manifest["files"], total_bytes=total,
                          signed=SIGNATURE_FILE in manifest["files"] or "signature" in manifest,
                          signature=signing.check_manifest_signature(raw_manifest, registry),
                          study_routes=route_payload)


# ---------------------------------------------------------------- precheck

@dataclass(frozen=True)
class PackPrecheck:
    """Offline merge result shown before installing (section 5.2 step 2)."""
    library_id: str
    library_version: str
    replaces_version: str | None
    replaces_core: bool
    new_item_count: int
    same_fingerprint_ids: tuple
    conflicting_ids: tuple
    missing_required_references: tuple
    missing_optional_references: tuple
    retired_learned_ids: tuple
    missing_libraries: tuple
    undeclared_overrides: tuple
    unknown_fingerprint_count: int
    warnings: tuple = field(default=())
    revision_errors: tuple = field(default=())  # rule c: same id and revision, different fingerprint
    signature_error: str | None = None  # phase 5: an invalid signature is never installable
    # Design 10 (WP-R4a): the pack's study routes. Shape errors and undeclared
    # outside identities are warnings: merge ignores a refused route.
    route_count: int = 0                     # routes passing the shape and full checks (WP-R4b)
    route_entry_counts: tuple = ()           # (route_id, entry count) of those routes
    route_external_required: tuple = ()      # identities outside the pack declared required
    route_external_optional: tuple = ()      # identities outside the pack declared optional
    route_external_undeclared: tuple = ()    # outside identities missing from references (author error)
    route_external_missing: tuple = ()       # outside identities absent from the installed catalogue
    route_errors: tuple = ()                 # (route_id, reason) refused by the shape or full check
    # Review B-01: a trial merge with the installed libraries (cycle, chain too
    # deep, any merge failure). Never installable, like a signature error.
    merge_errors: tuple = ()
    # Section 5.7: kept for legacy callers; multi-version flow uses duplicate_warning + older_core_note.
    bundled_error: str | None = None
    same_version_error: str | None = None
    # Multi-version flow: non-blocking duplicate warning (requires extra confirmation) & older-core info note.
    duplicate_warning: str | None = None
    duplicate_exact_content: bool = False
    older_core_note: str | None = None

    @property
    def needs_duplicate_confirmation(self):
        return bool(self.duplicate_warning)

    def refusals(self):
        """The reasons this pack is never installed, whatever the learner chooses (no 安装 button)."""
        reasons = []
        if self.bundled_error:
            reasons.append(self.bundled_error)
        if self.same_version_error:
            reasons.append(self.same_version_error)
        if self.signature_error:
            reasons.append(self.signature_error)
        reasons.extend(self.merge_errors)
        if self.revision_errors:
            reasons.append(f"有 {len(self.revision_errors)} 项与已安装内容同 ID、同修订号但内容不同（包错误）")
        return tuple(reasons)

    def blocking_reasons(self):
        """refusals() and the block the learner may lift (missing required references)."""
        reasons = list(self.refusals())
        if self.missing_required_references:
            reasons.append(f"有 {len(self.missing_required_references)} 个必需引用的内容不在已安装的库中")
        return tuple(reasons)


def _is_sequence(value):
    return isinstance(value, (list, tuple))


def _entry_identity(entry):
    """The identity of one route entry: a text id or {id, kind}; None if malformed."""
    if isinstance(entry, str):
        return entry if entry.strip() and len(entry) <= CONTENT_ID_LIMIT and "\x00" not in entry else None
    if (isinstance(entry, dict) and set(entry) == {"id", "kind"} and isinstance(entry["id"], str)
            and entry["id"].strip() and len(entry["id"]) <= CONTENT_ID_LIMIT
            and isinstance(entry["kind"], str) and entry["kind"].strip() and len(entry["kind"]) <= 64):
        return entry["id"]
    return None


def route_entry_ids(spec):
    """Entry identities of an explicit-stages spec in order (malformed entries skipped)."""
    found = []
    stages = spec.get("stages") if isinstance(spec, dict) else None
    for stage in stages if _is_sequence(stages) else ():
        units = stage.get("units") if isinstance(stage, dict) else None
        for unit in units if _is_sequence(units) else ():
            sections = unit.get("sections") if isinstance(unit, dict) else None
            for section in sections if _is_sequence(sections) else ():
                entries = section.get("entries") if isinstance(section, dict) else None
                for entry in entries if _is_sequence(entries) else ():
                    identity = _entry_identity(entry)
                    if identity is not None:
                        found.append(identity)
    return found


def route_spec_problems(library_id, route_id, spec):
    """Shape pre-check of one study route spec (design 10 section 6.2); [] when it passes.

    Checks the route_id prefix, exactly one of stages/build, the
    stage/unit/section/entries nesting, entry shapes (text id or {id, kind})
    and the total entry limit. Whether identities exist, duplicates, optional
    flags and after are left to study_routes.validate_route_spec (WP-R1).
    """
    problem = route_id_problem(library_id, route_id, spec)
    if problem:
        return [problem]
    if not isinstance(spec, dict):
        return ["route spec is not a mapping"]
    problems = []
    if ("stages" in spec) == ("build" in spec):
        problems.append("route spec needs exactly one of stages or build")
    if "build" in spec and (not isinstance(spec["build"], dict) or not isinstance(spec["build"].get("kind"), str)):
        problems.append("build must be a mapping with a kind")
    total = 0
    if "stages" in spec:
        stages = spec["stages"]
        if not _is_sequence(stages) or not stages:
            problems.append("stages must be a non-empty list")
            stages = ()
        for stage in stages:
            units = stage.get("units") if isinstance(stage, dict) else None
            if not _is_sequence(units):
                problems.append("every stage needs a units list")
                continue
            for unit in units:
                sections = unit.get("sections") if isinstance(unit, dict) else None
                if not _is_sequence(sections):
                    problems.append("every unit needs a sections list")
                    continue
                for section in sections:
                    entries = section.get("entries") if isinstance(section, dict) else None
                    if not _is_sequence(entries):
                        problems.append("every section needs an entries list")
                        continue
                    total += len(entries)
                    if any(_entry_identity(entry) is None for entry in entries):
                        problems.append("entries are text ids or {id, kind} objects")
    if total > ROUTE_ENTRY_LIMIT:
        problems.append(f"route has more than {ROUTE_ENTRY_LIMIT} entries")
    return list(dict.fromkeys(problems))


def kana_identities_of(kana_rows):
    """kana:<id>:<script> identities of kana table rows (the study path's kana entries).

    kana_rows is the repository's kana_list() list; anything else means no
    kana table is at hand and gives None (the route check then takes the
    routes' own kana entries as known).
    """
    if not isinstance(kana_rows, (list, tuple)):
        return None
    return frozenset(f"{KANA_IDENTITY_PREFIX}{row['id']}:{script}" for row in kana_rows
                     for script in ("hiragana", "katakana") if row.get(script))


def route_full_problem(library_id, route_id, spec, *, catalogue_ids, kana_identities=None):
    """The full study_routes.validate_route_spec check of one shape-valid route; None when it passes.

    kana_identities None (no kana table at hand) takes every kana:<id>:<script>
    entry of the spec as known; the route build re-checks them.
    """
    if kana_identities is None:
        kana_identities = {identity for identity in route_entry_ids(spec)
                           if identity.startswith(KANA_IDENTITY_PREFIX)}
    try:
        study_routes.validate_route_spec(spec, catalogue_ids=catalogue_ids, kana_identities=kana_identities,
                                         library_id=library_id)
    except ValueError as error:
        return (str(error).splitlines()[0] if str(error) else type(error).__name__)[:200]
    if spec.get("route_id") != route_id:
        return "route spec route_id differs from its key"
    return None


def route_problems_in_catalogue(rows, *, catalogue_ids, kana_identities=None):
    """{library_id: ((route_id, reason), ...)} for routes of a running effective catalogue.

    rows are EffectiveCatalogue.study_routes() triples (route_id, library_id,
    spec); a route listed here is skipped when the RouteSet is built.
    """
    catalogue_ids = set(catalogue_ids)
    result = {}
    for route_id, library_id, spec in rows:
        problems = route_spec_problems(library_id, route_id, spec)
        reason = problems[0] if problems else route_full_problem(
            library_id, route_id, spec, catalogue_ids=catalogue_ids, kana_identities=kana_identities)
        if reason is not None:
            result.setdefault(library_id, []).append((str(route_id)[:200], reason))
    return {library_id: tuple(found) for library_id, found in result.items()}


def route_precheck(manifest, payload, *, catalogue_ids, kana_identities=None):
    """Route fields of PackPrecheck plus warning lines, from the raw study_routes payload.

    A route passing the shape pre-check is then fully validated against
    catalogue_ids | provides (and kana_identities); a failure joins
    route_errors (warning only, the route is ignored after install). Outside
    identities are classified for every shape-valid route.
    """
    library_id, provided = manifest["library_id"], set(manifest["provides"]["items"])
    references = {row["id"]: row["requirement"] for row in manifest["references"]}
    result = {"route_count": 0, "route_entry_counts": (), "route_external_required": (),
              "route_external_optional": (), "route_external_undeclared": (), "route_external_missing": (),
              "route_errors": ()}
    listed = manifest["provides"].get("routes")
    if payload is None:
        warnings = ["manifest 列出了路线，但包内没有 study_routes 文档"] if listed else []
        return result, warnings
    table = payload.get(ROUTE_TABLE_KEY) if isinstance(payload, dict) else None
    if not isinstance(table, dict):
        result["route_errors"] = (("*", "study_routes 文档应为 {routes: {route_id: 规格}}"),)
        return result, ["study_routes 文档形状不对，本库路线将被忽略"]
    errors, counts, outside, shaped = [], [], [], []
    catalogue = set(catalogue_ids) | provided
    for route_id, spec in table.items():
        problems = route_spec_problems(library_id, route_id, spec)
        if problems:
            errors.append((str(route_id)[:200], problems[0]))
            continue
        shaped.append(route_id)
        identities = route_entry_ids(spec)
        outside.extend(identity for identity in identities
                       if identity not in provided and not identity.startswith(KANA_IDENTITY_PREFIX))
        problem = route_full_problem(library_id, route_id, spec, catalogue_ids=catalogue,
                                     kana_identities=kana_identities)
        if problem is not None:
            errors.append((str(route_id)[:200], problem))
            continue
        counts.append((route_id, len(identities)))
    outside = list(dict.fromkeys(outside))
    result.update(route_count=len(counts), route_entry_counts=tuple(counts), route_errors=tuple(errors),
                  route_external_required=tuple(cid for cid in outside if references.get(cid) == "required"),
                  route_external_optional=tuple(cid for cid in outside if references.get(cid) == "optional"),
                  route_external_undeclared=tuple(cid for cid in outside if cid not in references),
                  route_external_missing=tuple(cid for cid in outside if cid not in catalogue))
    warnings = []
    if errors:
        warnings.append(f"{len(errors)} 条路线规格有误，安装后将被忽略：" + "、".join(rid for rid, _ in errors[:3]))
    if result["route_external_undeclared"]:
        warnings.append(f"包作者错误：路线引用了 {len(result['route_external_undeclared'])} 个本库以外、"
                        "未在 references 中声明的身份")
    if result["route_external_missing"]:
        warnings.append(f"路线引用的 {len(result['route_external_missing'])} 个身份不在已安装的库中，相关条目将显示为依赖缺失")
    if listed is not None and set(listed) != set(shaped):
        warnings.append("manifest 列出的路线与 study_routes 文档不一致")
    return result, warnings


def precheck_pack(manifest, *, installed_fingerprints, learned_ids, installed_library_ids,
                  catalogue_ids=None, replaces_version=None, replaces_core=False, installed_revisions=None,
                  signature=None, routes=None, kana_identities=None, merge_errors=(), previous_ids=()):
    """Compare a validated manifest with what the device already has.

    installed_fingerprints: content id -> item_fingerprint for the libraries
    that stay installed (the replaced version of the same library excluded).
    learned_ids: content ids with learner progress. catalogue_ids defaults to
    the installed fingerprint keys and is what references are resolved against.
    previous_ids: what the replaced version of this library provides; such an
    item is neither new nor a duplicate of installed content (upgrade_precheck
    reports what changed in it), so new_item_count is what the update adds.
    installed_revisions (content id -> revision text) enables conflict rule c.
    signature (the pack's SignatureCheck) adds the invalid-signature refusal.
    routes (PackReport.study_routes, the raw study_routes payload) adds the
    route summary of design 10 section 10.4; its warnings follow the others.
    kana_identities (kana:<id>:<script>, see kana_identities_of) is used by the
    full route check; None takes the routes' kana entries as known.
    merge_errors (content_library_merge.offline_merge_problems) are blocking.
    """
    provided = manifest["provides"]["items"]
    fingerprints = manifest["fingerprints"]
    catalogue = set(installed_fingerprints) if catalogue_ids is None else set(catalogue_ids)
    overrides = {row["id"] for row in manifest["overrides"]}
    previous = set(previous_ids)
    same, conflicts, undeclared, unknown = [], [], [], 0
    new_items = 0
    for content_id in provided:
        if content_id in installed_fingerprints:
            theirs, ours = installed_fingerprints[content_id], fingerprints.get(content_id)
            if ours is None:
                unknown += 1
                conflicts.append(content_id)
            elif ours == theirs:
                same.append(content_id)
            else:
                conflicts.append(content_id)
                if content_id not in overrides and manifest["profile"] != "core":
                    undeclared.append(content_id)
        elif content_id in catalogue:
            same.append(content_id)
        elif content_id not in previous:
            new_items += 1
    available = catalogue | set(provided)
    required = tuple(r["id"] for r in manifest["references"] if r["requirement"] == "required" and r["id"] not in available)
    optional = tuple(r["id"] for r in manifest["references"] if r["requirement"] == "optional" and r["id"] not in available)
    learned = set(learned_ids)
    retired = tuple(sorted(row["id"] for row in manifest["retires"] if row["id"] in learned))
    missing_libraries = tuple(d["library_id"] for d in manifest["depends_libraries"]
                              if d["library_id"] not in set(installed_library_ids))
    warnings = []
    if undeclared:
        warnings.append(f"{len(undeclared)} 项与已安装内容同 ID 但内容不同，且未在 overrides 中声明；按优先级以已安装库为准")
    if missing_libraries:
        warnings.append("依赖的库尚未安装：" + "、".join(missing_libraries))
    if optional:
        warnings.append(f"{len(optional)} 个可选引用的内容不存在，相关前置或背景将被省略")
    if unknown:
        warnings.append(f"{unknown} 项没有指纹，按冲突处理")
    revision_errors = revision_errors_of(manifest, installed_revisions or {}, set(conflicts))
    route_fields, route_warnings = route_precheck(manifest, routes, catalogue_ids=catalogue,
                                                  kana_identities=kana_identities)
    warnings.extend(route_warnings)
    return PackPrecheck(library_id=manifest["library_id"], library_version=manifest["library_version"],
                        replaces_version=replaces_version, replaces_core=replaces_core,
                        new_item_count=new_items, same_fingerprint_ids=tuple(same), conflicting_ids=tuple(conflicts),
                        missing_required_references=required, missing_optional_references=optional,
                        retired_learned_ids=retired, missing_libraries=missing_libraries,
                        undeclared_overrides=tuple(undeclared), unknown_fingerprint_count=unknown,
                        warnings=tuple(warnings), revision_errors=revision_errors,
                        signature_error=signature.refusal_reason() if signature is not None else None,
                        merge_errors=tuple(merge_errors), **route_fields)


def revision_errors_of(manifest, installed_revisions, conflicting_ids):
    """Rule c of 08 §6.3: a changed fingerprint needs a changed revision."""
    revisions = manifest.get("revisions", {})
    return tuple(sorted(cid for cid in conflicting_ids
                        if cid in revisions and cid in installed_revisions
                        and str(installed_revisions[cid]) == revisions[cid]))


@dataclass(frozen=True)
class UpgradePrecheck:
    """Extra differences when a new version of an installed library arrives (section 5.5)."""
    library_id: str
    previous_version: str | None
    library_version: str
    fingerprint_changed_ids: tuple      # same id, different fingerprint
    fingerprint_changed_learned: tuple  # of those, learned: saved snapshot now differs from the catalogue
    added_ids: tuple
    removed_ids: tuple                  # no longer provided, without alias or retirement
    removed_learned: tuple              # of those, learned: they become orphans
    retired_ids: tuple                  # (id, replaced_by|None)
    retired_learned: tuple              # (id, replaced_by|None) with progress
    aliases: tuple                      # (old, new)
    aliased_learned: tuple              # (old, new) whose old id has progress
    overrides: tuple                    # ids declared as intentional overrides of other libraries
    unknown_fingerprint_count: int = 0
    # provided by both versions with the same fingerprint. Not total - changed - added: an item without a
    # fingerprint on either side is neither changed nor the same.
    unchanged_ids: tuple = ()

    def lines(self):
        """One display line per difference category; first what stays as it was."""
        return (f"与被替换的版本相同 {len(self.unchanged_ids)} 项",
                f"指纹变化 {len(self.fingerprint_changed_ids)} 项（其中已学 {len(self.fingerprint_changed_learned)} 项，"
                "已学项沿用保存的教案快照与原路线）",
                f"新版本新增 {len(self.added_ids)} 项",
                f"新版本不再提供 {len(self.removed_ids)} 项（其中已学 {len(self.removed_learned)} 项将变为孤儿，进度保留）",
                f"被 retires 的项 {len(self.retired_ids)} 项（其中已学 {len(self.retired_learned)} 项）",
                f"别名 {len(self.aliases)} 条（旧 ID 已学 {len(self.aliased_learned)} 项；别名只影响新入学与显示，不合并进度）",
                f"声明替代其他库同 ID 内容 {len(self.overrides)} 项（核心库优先；须确认后才以本库为准）")


def upgrade_precheck(manifest, *, previous_fingerprints, learned_ids, previous_version=None):
    """Compare a new version with the installed one of the same library_id.

    previous_fingerprints: content id -> item_fingerprint of the installed
    version (its manifest fingerprints, or the App catalogue for the bundled
    core library). learned_ids: ids with progress. Pure; nothing is written.
    """
    previous, learned = dict(previous_fingerprints), set(learned_ids)
    provided, fingerprints = manifest["provides"]["items"], manifest["fingerprints"]
    changed, unchanged, unknown = [], [], 0
    for cid in provided:
        if cid in previous:
            ours = fingerprints.get(cid)
            if ours is None:
                unknown += 1
            elif previous[cid] and ours != previous[cid]:
                changed.append(cid)
            elif previous[cid]:
                unchanged.append(cid)
    retired = tuple((row["id"], row.get("replaced_by")) for row in manifest["retires"])
    retired_ids = {cid for cid, _ in retired}
    aliases = tuple(sorted(manifest["aliases"].items()))
    aliased = {old for old, _ in aliases}
    current = set(provided)
    removed = tuple(sorted(cid for cid in previous
                           if cid not in current and cid not in retired_ids and cid not in aliased))
    return UpgradePrecheck(
        library_id=manifest["library_id"], previous_version=previous_version,
        library_version=manifest["library_version"], fingerprint_changed_ids=tuple(changed),
        fingerprint_changed_learned=tuple(cid for cid in changed if cid in learned),
        added_ids=tuple(cid for cid in provided if cid not in previous), removed_ids=removed,
        removed_learned=tuple(cid for cid in removed if cid in learned), retired_ids=retired,
        retired_learned=tuple(row for row in retired if row[0] in learned), aliases=aliases,
        aliased_learned=tuple(row for row in aliases if row[0] in learned),
        overrides=tuple(row["id"] for row in manifest["overrides"]), unknown_fingerprint_count=unknown,
        unchanged_ids=tuple(unchanged))


# ---------------------------------------------------------------- merge

def item_ids_of(payload):
    """Content ids a namespace payload defines in its item tables."""
    ids = []
    if not isinstance(payload, dict):
        return ids
    for key in ITEM_TABLE_KEYS:
        table = payload.get(key)
        if isinstance(table, dict):
            ids.extend(k for k in table if isinstance(k, str))
        elif isinstance(table, list):
            ids.extend(row["id"] for row in table if isinstance(row, dict) and isinstance(row.get("id"), str))
    return ids
