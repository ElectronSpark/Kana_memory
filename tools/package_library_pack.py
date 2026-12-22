"""Package runtime resources as a kanamemory-library-pack v1 ZIP (design 08 §4).

The pack file is written as ``.kmlib`` (design 08 section 16.8; the format is the same ZIP): given a
directory (default: the current one) the tool names it KanaMemory-<app version>.<edition>-<short id>.kmlib,
for example KanaMemory-0.36.7.1-core.kmlib: <app version> is this tree's app version (build_info.VERSION),
<edition> is --edition N (a positive integer), else one more than the highest edition of the files
KanaMemory-<app version>.*-<short id>.kmlib already in that directory (1 when there is none), and <short id>
is --short-id, else the part of the library id after its last dot (kanamemory.core -> core). An explicit
output file name is kept as given, an older ``.zip`` name too. The name changes nothing inside the pack
(its minimum app version and library_version stay what they are).

The default library is the core library ``kanamemory.core``: the teaching
database (v1 or v2) is carried once, as teaching/teaching_content.sqlite3, and
its namespaces are listed in provides.namespaces; the app reads an installed
core's teaching content from that database (content_pack.pack_path), so the
namespaces are not exported again as teaching/<name>.json (the rules accept a
core pack without them; core packs built before still carry them and still
import). The lexicon, annotation databases, the review overlay, media and
NOTICE.txt follow the layer layout. ``--extension`` packs only the selected
namespaces as an extension library, one teaching/<name>.json document each (no
lexicon, no teaching database). Before the archive is written the file table is
checked against the app's size limits (content_library_rules MAX_PACK_BYTES,
MAX_FILE_BYTES, MAX_TEACHING_BYTES); a pack over one stops with a breakdown of
the bytes by kind. Nothing executable or learner-related enters the archive;
tools/package_content_bundle.py is unchanged.

For a lesson-based extension, --reading-guides accepts a JSON object with schema_version 1 and an
excerpts array. Each row names one lesson_id in the selected catalogue and supplies text, reading,
translation, main_clause, transfer_retest_sentence, source_attribution and license as strings. Use
arrays of strings for modifiers, omitted_elements and obstacle_content_ids. The last are optional
lookups at reading time, so missing courses are skipped. A guide belongs to its lesson and is
included in the archive digest. Adding one requires a new library_version and preserves grading
fingerprints. Do not combine with --rewrite-ids.

Phase 3/4: every manifest carries provides/references/retires/aliases/overrides
and item revisions (conflict rule c). references are derived: depends_on ids
of provided items that the pack itself does not define (required unless named
with --optional-reference). For tests and native checks, ``--rewrite-ids``
turns a copy of (demo) content into a separate extension library: every
catalogue id family:rest becomes family:<library_id>:rest throughout the
selected namespaces; ``--depend-on-source`` makes each copied item depend on
its original id (a cross-library required reference).

Typed answers (design 03 rule T9): the typed templates of the packed lessons that have no kana answer
(the app never serves them; tools/typed_answer_check.py, the app's own rule) are listed as a warning on
standard error, or refused with ``--refuse-typed-without-kana``. A pack that carries answer_overlay rows
needs an app that reads them: its requires.app_min_version is raised to ANSWER_OVERLAY_MIN_APP (an older
app opens the pack and ignores the namespace, judging those templates without their corrections). Content
with a lesson that lists no ability (abilities: [], only read) or a practice extension (varied_practice) holding
kinds of an ability its packed lesson does not list breaks apps older than ABILITY_RULES_MIN_APP: such a pack
gets that minimum (minimum_app_version; a higher given version is kept, and the result names the rule).

The bundled content's stamp (design 08 section 5.7): ``--stamp-resources <resources folder>`` (core packs
only) writes bundled_library.json into that folder after the pack is written, with the pack's library id,
version and scheme and the teaching database's content hash, through tools/stamp_bundled_library.py's own
stamp(); it is refused before anything is written when the folder's teaching database is not the one packed.
The stamp itself never enters a pack.

Phase 5: ``--sign-key <local key file>`` signs the manifest with Ed25519 through
the same implementation as tools/sign_library_pack.py
(kanamemory.content_library_signing); ``--key-id`` names the public key.

Study routes (design 10, WP-R4a): ``--route <json file>`` (repeatable,
extension only) writes route specs into the study_routes namespace
({"routes": {route_id: spec}}); a file holds one spec with its route_id or a
list of them, and route_id must start with route:<library_id>:. With
``--rewrite-ids``, ``--sample-route`` adds route:<library_id>:sample with two
explicit sections over the rewritten ids (and their source ids). Route ids
are listed in manifest provides.routes; route identities outside the pack
that no depends_on already references become optional references (Q7).
WP-R4b: a spec without library_id/version gets the library's id and version 1,
which the install precheck's full route check requires.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import content_library_merge as merge  # noqa: E402
from kanamemory import content_library_rules as rules  # noqa: E402
from kanamemory import content_library_signing as signing  # noqa: E402
from kanamemory.content_pack import namespace_document, read_pack_namespaces, validate_pack  # noqa: E402
from kanamemory.answer_policy import overlay as answer_overlay  # noqa: E402
from kanamemory.material_review import item_fingerprint  # noqa: E402

from kanamemory.build_info import VERSION as APP_VERSION  # noqa: E402
from kanamemory.library_file_open import EXTENSION as PACK_SUFFIX  # noqa: E402

LEARNER_TABLES = {"study_card", "review_event", "session_checkpoint", "learning_unit", "app_setting"}
# The side files (content_library_rules.SIDE_FILES: annotations/ and review/) a core pack carries when the resources
# hold them; the app reads an installed core's copy in place of the bundled one (content_pack.side_file_path). An
# app that does not read one of them yet installs the pack and keeps its bundled copy (validate_library_pack accepts
# any .sqlite3/.json/.txt member in those layers), so no minimum app version follows from them.
SIDE_FILES = tuple(rules.SIDE_FILES)
CARD_QUOTE_READINGS_FILE = "card_quote_readings.json"
SPLIT_CARD_QUOTE_SUBPATH = Path("content_sources") / "full" / "side_files" / "card_quote_readings"


def _load_split_tool():
    name = "kanamemory_content_source_split"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).resolve().parent / "content_source_split.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _find_card_quote_split_dir(resources, side_files_source=None):
    """Locate the split directory for card_quote_readings.json, or None when absent."""
    if side_files_source is not None:
        base = Path(side_files_source)
        if (base / "manifest.json").is_file():
            return base
        nested = base / "card_quote_readings"
        if (nested / "manifest.json").is_file():
            return nested
        raise ValueError(f"Split card_quote_readings manifest not found under {base}")
    resolved = Path(resources).resolve()
    parts = tuple(p.lower() for p in resolved.parts)
    if len(parts) >= 4 and parts[-4:] == ("app", "src", "kanamemory", "resources"):
        candidate = resolved.parents[3] / SPLIT_CARD_QUOTE_SUBPATH
        if (candidate / "manifest.json").is_file():
            return candidate
    return None


def _verify_or_sync_card_quote_readings(resources, *, profile, side_files_source=None,
                                        sync_side_files=False, skip_check=False):
    """Verify (or with sync_side_files, auto-join) resources/card_quote_readings.json against split source.

    Returns 'verified', 'synced', or None (when no split directory is in scope).
    """
    if skip_check:
        return None
    if side_files_source is None and profile != "personal":
        return None
    split_dir = _find_card_quote_split_dir(resources, side_files_source=side_files_source)
    if split_dir is None:
        return None
    splitter = _load_split_tool()
    expected = splitter.assemble(split_dir)
    target = Path(resources) / CARD_QUOTE_READINGS_FILE
    current = target.read_bytes() if target.is_file() else None
    if current == expected:
        return "verified"
    if sync_side_files:
        temp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        temp.write_bytes(expected)
        temp.replace(target)
        return "synced"
    if current is None:
        raise ValueError(
            f"{CARD_QUOTE_READINGS_FILE} is missing from {resources} while split source exists at {split_dir}; "
            "run tools/content_source_split.py join or pass --sync-side-files"
        )
    raise ValueError(
        f"{CARD_QUOTE_READINGS_FILE} in {resources} differs from split source at {split_dir}; "
        "run tools/content_source_split.py split to commit resources edits, or "
        "tools/content_source_split.py join / --sync-side-files to restore from content_sources"
    )
# The first app version that reads the answer_overlay namespace (design 08): set by the version bump that
# ships it. An older app accepts a pack with the namespace and ignores it.
ANSWER_OVERLAY_MIN_APP = "0.36.17"
# The first app version that serves lessons without abilities and ignores practice of an ability a lesson does not
# list (read_only_lessons, learning_questions._listed_kinds); older apps break on such content (brief J11 F4).
ABILITY_RULES_MIN_APP = "0.36.18"
# The first app version that supports staged MAIN_ROUTE_ORDER (C3 Option B), LEGACY_NODE_SNAPSHOTS scope
# migration (C2), and derived question_dependencies readers for decoupled practice.background_ids.
STAGED_ROUTE_MIN_APP = "0.36.53"


def minimum_app_version(values, given):
    """(requires.app_min_version, the rule that raised it or None) for the packed namespaces ``values``.

    answer_overlay: rows of that namespace (ANSWER_OVERLAY_MIN_APP); abilities: a packed lesson with
    ``abilities: []``, or a varied_practice entry of a packed lesson holding a kind whose ability
    (question_kinds.REGISTRY) the lesson's list leaves out (ABILITY_RULES_MIN_APP); staged_main_route:
    study_path_catalog carries staged MAIN_ROUTE_ORDER or LEGACY_NODE_SNAPSHOTS (STAGED_ROUTE_MIN_APP).
    A given version at or above the rule's is kept; the highest rule wins.
    """
    from kanamemory import main_route_order, study_path_catalog
    from kanamemory.question_kinds import REGISTRY
    lessons = {cid: item for value in values.values() for cid, item in _items(value)}
    abilities = REGISTRY.abilities()
    practice = values.get("varied_practice")
    practice = practice.get("items") if isinstance(practice, dict) else None

    def unlisted(cid, entry):
        listed = lessons.get(cid, {}).get("abilities")
        templates = entry.get("templates") if isinstance(entry, dict) else None
        return (isinstance(listed, list) and isinstance(templates, dict)
                and any(kind in abilities and abilities[kind] not in listed for kind in templates))
    rules_found = [(ANSWER_OVERLAY_MIN_APP, "answer_overlay")] if answer_overlay.row_count(
        values.get(answer_overlay.NAMESPACE)) else []
    if (any(item.get("abilities") == [] for item in lessons.values())
            or isinstance(practice, dict) and any(unlisted(cid, entry) for cid, entry in practice.items())):
        rules_found.append((ABILITY_RULES_MIN_APP, "abilities"))
    catalog = values.get("study_path_catalog")
    if isinstance(catalog, dict) and (
            main_route_order.is_staged(catalog.get(main_route_order.ORDER_KEY))
            or bool(catalog.get(study_path_catalog.LEGACY_NODE_SNAPSHOTS_KEY))):
        rules_found.append((STAGED_ROUTE_MIN_APP, "staged_main_route"))
    version, rule = given, None
    for minimum, name in rules_found:
        if version is None or rules.app_version_key(version) < rules.app_version_key(minimum):
            version, rule = minimum, name
    return version, rule


def short_id(library_id):
    """The library id's part after its last dot: kanamemory.core -> core, mylibrary -> mylibrary."""
    return str(library_id).rsplit(".", 1)[-1]


def pack_file_name(app_version, edition, short):
    """The default file name of a pack: KanaMemory-<app version>.<edition>-<short id>.kmlib."""
    if type(edition) is not int or edition < 1:
        raise ValueError("The edition is a positive integer")
    for part in (str(app_version), str(short)):
        if not part or any(ch in part for ch in '/\\:*?"<>|') or not part.isprintable():
            raise ValueError("Not usable in a file name: " + part[:80])
    return f"KanaMemory-{app_version}.{edition}-{short}{PACK_SUFFIX}"


def next_edition(directory, app_version, short):
    """One more than the highest edition N of KanaMemory-<app version>.<N>-<short id>.kmlib in ``directory``
    (1 when there is none)."""
    pattern = re.compile(re.escape(f"KanaMemory-{app_version}.") + r"([1-9][0-9]*)"
                         + re.escape(f"-{short}{PACK_SUFFIX}"))
    found = [int(match.group(1)) for path in Path(directory).iterdir() if (match := pattern.fullmatch(path.name))]
    return max(found, default=0) + 1


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _check_file(path, resources):
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise ValueError("Library packs cannot contain links")
    relative = path.relative_to(resources)
    if path.suffix.lower() in rules.FORBIDDEN_SUFFIXES or any(p.startswith(".") for p in relative.parts):
        raise ValueError("Executable code, temporary files or credential material is not library content: " + str(relative))
    raw = path.read_bytes()
    if raw.startswith(b"SQLite format 3\0"):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables & LEARNER_TABLES:
            raise ValueError("Learner state must never enter a library pack: " + str(relative))
    return raw


def _table_items(payload, keys):
    """(content_id, row) pairs from the given item tables of one namespace payload."""
    if not isinstance(payload, dict):
        return []
    found = []
    for key in sorted(keys):
        table = payload.get(key)
        if isinstance(table, dict):
            found.extend((cid, item) for cid, item in table.items() if isinstance(cid, str) and isinstance(item, dict))
        elif isinstance(table, list):
            found.extend((row["id"], row) for row in table if isinstance(row, dict) and isinstance(row.get("id"), str))
    return found


def _items(payload):
    """(content_id, item) pairs of the lessons one namespace payload defines.

    Only the learning-catalogue tables count (content_library_merge.CATALOGUE_TABLE_KEYS).
    The "items" table of a per-item side table (varied_practice, context_choice,
    question_dependencies, question_readings) holds records about lessons, not lessons: its
    ids are never provided items, so a side table that names a core lesson does not claim
    (and conflict with) that lesson at install. That is all it means: the App merges a side
    table per content id and the first owner wins, the core first (content_pack._LayeredItems).
    Rows a library ships for a core lesson are dropped as a whole wherever the core has an entry
    for that lesson (reported as a merge conflict), or replace the core's whole entry when the
    learner accepted the override; a library can rely on side-table rows only for its own items.
    """
    return _table_items(payload, merge.CATALOGUE_TABLE_KEYS)


def _rewrite(value, mapping):
    """Exact-string id rewrite through a decoded payload (keys and values)."""
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, dict):
        return {mapping.get(k, k) if isinstance(k, str) else k: _rewrite(v, mapping) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return type(value)(_rewrite(v, mapping) for v in value)
    return value


def derived_id(content_id, library_id):
    family, _, rest = content_id.partition(":")
    return f"{family}:{library_id}:{rest}" if rest else f"{content_id}:{library_id}"


def _derive(values, library_id, depend_on_source):
    mapping = {}
    for value in values.values():
        for content_id, _ in _table_items(value, rules.ITEM_TABLE_KEYS):  # side-table keys are rewritten too
            mapping.setdefault(content_id, derived_id(content_id, library_id))
    result = {}
    for name, value in values.items():
        value = _rewrite(value, mapping)
        if depend_on_source and isinstance(value, dict):
            source = {new: old for old, new in mapping.items()}
            for key in rules.ITEM_TABLE_KEYS - {"items"}:
                table = value.get(key)
                rows = table.values() if isinstance(table, dict) else table if isinstance(table, list) else ()
                for row in rows:
                    if isinstance(row, dict) and row.get("id") in source:
                        row["depends_on"] = [*row.get("depends_on", []), source[row["id"]]]
        result[name] = value
    return result, mapping


def load_route_specs(path):
    """Route specs from one JSON file: a spec object or a list of spec objects."""
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    specs = value if isinstance(value, list) else [value]
    if not specs or any(not isinstance(spec, dict) or not isinstance(spec.get("route_id"), str) for spec in specs):
        raise ValueError("A route file holds a spec object (with route_id) or a list of them: " + str(path))
    return specs


def sample_route(library_id, title, mapping, provided):
    """route:<library_id>:sample: two explicit sections over rewritten ids (test libraries)."""
    rewritten = set(mapping.values())
    own = [cid for cid in provided if cid in rewritten][:6]
    if not own:
        raise ValueError("--sample-route needs rewritten items")
    source = {new: old for old, new in mapping.items()}
    sections = [{"id": "own", "title": "本库内容", "entries": own}]
    originals = [source[cid] for cid in own if cid in source]
    if originals:
        sections.append({"id": "source", "title": "原内容对照", "entries": originals})
    return {"route_id": rules.route_prefix(library_id) + "sample", "title": (title or library_id) + " 示例路线",
            "description": "打包工具生成的示例路线", "library_id": library_id, "version": 1,
            "stages": [{"id": "sample", "title": "示例",
                        "units": [{"id": "main", "title": "示例单元", "sections": sections}]}]}


def _route_table(library_id, specs):
    table = {}
    for spec in specs:
        route_id = spec.get("route_id")
        problems = rules.route_spec_problems(library_id, route_id, spec)
        if problems:
            raise ValueError(f"Invalid route {str(route_id)[:200]}: {problems[0]}")
        if route_id in table:
            raise ValueError("Duplicate route_id: " + route_id)
        # The full route check (study_routes.validate_route_spec) needs these;
        # a hand-written spec may leave them to the tool (WP-R4b).
        table[route_id] = {**spec, "library_id": spec.get("library_id", library_id), "version": spec.get("version", 1)}
    return table


SIZE_KINDS = ("teaching sqlite", "teaching json", "lexicon", "annotations", "media", "review", "other")


def size_kind(path):
    """The kind a pack member is counted under in the size breakdown."""
    if path == rules.TEACHING_PACK_FILE:
        return "teaching sqlite"
    if path.startswith(rules.LAYER_PREFIX["teaching"]):
        return "teaching json"
    for kind in ("lexicon", "annotations", "media", "review"):
        if path.startswith(rules.LAYER_PREFIX[kind]):
            return kind
    return "other"


def size_breakdown(files):
    """{kind: [member count, bytes]} for every kind in SIZE_KINDS."""
    totals = {kind: [0, 0] for kind in SIZE_KINDS}
    for path, info in files.items():
        row = totals[size_kind(path)]
        row[0] += 1
        row[1] += info["bytes"]
    return totals


def _mib(value):
    return f"{value / (1024 * 1024):.1f} MiB"


def size_problem(files):
    """A message naming every size limit of the app the file table breaks, with the breakdown by kind; or None.

    The same limits validate_manifest and validate_library_pack apply, checked before the archive is
    written so that the content side sees what grew rather than a bare refusal.
    """
    problems = []
    total = sum(info["bytes"] for info in files.values())
    if total > rules.MAX_UNPACKED_BYTES:
        problems.append(f"the members add up to {total:,} bytes ({_mib(total)}), over MAX_UNPACKED_BYTES "
                        f"{rules.MAX_UNPACKED_BYTES:,} ({_mib(rules.MAX_UNPACKED_BYTES)}) by "
                        f"{total - rules.MAX_UNPACKED_BYTES:,}")
    if len(files) > rules.MAX_PACK_MEMBERS:
        problems.append(f"{len(files):,} members, over MAX_PACK_MEMBERS {rules.MAX_PACK_MEMBERS:,}")
    for path, info in sorted(files.items()):
        if info["bytes"] > rules.MAX_FILE_BYTES:
            problems.append(f"{path} is {info['bytes']:,} bytes, over MAX_FILE_BYTES {rules.MAX_FILE_BYTES:,}")
        elif size_kind(path) == "teaching json" and info["bytes"] > rules.MAX_TEACHING_BYTES:
            problems.append(f"{path} is {info['bytes']:,} bytes, over MAX_TEACHING_BYTES "
                            f"{rules.MAX_TEACHING_BYTES:,} (one namespace document)")
    if not problems:
        return None
    lines = ["Library pack exceeds the app's size limits: " + "; ".join(problems) + ".", "Bytes by kind:"]
    for kind, (count, size) in size_breakdown(files).items():
        if count:
            lines.append(f"  {kind:16s} {count:5d} files {size:>14,d} ({_mib(size)})")
    largest = sorted(files.items(), key=lambda pair: -pair[1]["bytes"])[:5]
    lines.append("Largest members: " + ", ".join(f"{path} {_mib(info['bytes'])}" for path, info in largest))
    return "\n".join(lines)


def _attach_reading_guides(values, document):
    """Bind supplements to the exact lessons provided by this extension before hashing the archive."""
    from kanamemory.materials.guides import guide_for
    if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
            or document["schema_version"] != 1 or not isinstance(document.get("excerpts"), list)
            or not document["excerpts"]):
        raise ValueError("Expected a version 1 reading guide document with excerpts")
    lessons = {}
    for payload in values.values():
        for cid, item in _items(payload):
            if cid in lessons:
                raise ValueError("Ambiguous reading guide target: " + cid)
            lessons[cid] = item
    allowed = {"lesson_id", "text", "reading", "translation", "main_clause", "modifiers",
               "omitted_elements", "obstacle_content_ids", "transfer_retest_sentence", "source_attribution",
               "license"}
    additions = {}
    for row in document["excerpts"]:
        cid = row.get("lesson_id") if isinstance(row, dict) else None
        if not isinstance(cid, str) or cid not in lessons or cid in additions or "reading_guide" in lessons[cid]:
            raise ValueError("Unknown or duplicate reading guide target")
        guide = {key: row[key] for key in sorted(allowed) if key in row}
        guide["schema_version"] = 1
        guide_for(dict(lessons[cid], reading_guide=guide), lessons.get)
        additions[cid] = guide
    for cid, guide in additions.items():
        lessons[cid]["reading_guide"] = guide


def package(resources, output, *, library_id=rules.CORE_LIBRARY_ID, library_version=None, title=None,
            extension=False, namespaces=None, include_media=True, description="", rewrite_ids=False,
            depend_on_source=False, optional_references=(), retires=(), aliases=None, overrides=(),
            sign_seed=None, key_id=None, routes=(), with_sample_route=False, app_min_version=None, edition=None,
            short=None, refuse_typed_without_kana=False, typed_check=None, report=None, stamp_resources=None,
            side_files_source=None, sync_side_files=False, skip_side_files_check=False, reading_guides=None):
    """Write the pack (see the module text). typed_check(teaching_db, content_ids) -> rows replaces the
    typed-answer check (tests); report(text) receives the warning (default: standard error).
    stamp_resources: a runtime resources folder that gets bundled_library.json for this (core) pack after it
    is written, exactly as tools/stamp_bundled_library.py writes it; refused before anything is written when
    that folder's teaching database is not the one packed."""
    resources, output = Path(resources).resolve(), Path(output).resolve()
    if app_min_version is not None and rules.app_version_key(app_min_version) is None:
        raise ValueError("app_min_version must be a dotted number such as 0.36.0")
    to_directory = output.is_dir()
    if output.is_relative_to(resources) or (output.exists() and not to_directory):
        raise ValueError("Choose a new output file outside the runtime resources")
    if not rules.LIBRARY_ID.fullmatch(library_id):
        raise ValueError("Invalid library_id")
    if extension == (library_id == rules.CORE_LIBRARY_ID):
        raise ValueError("The core library id is reserved for core packs and required for them")
    teaching_db = resources / "teaching_content.sqlite3"
    metadata = validate_pack(teaching_db, deep=True)
    if stamp_resources is not None:
        # Checked before anything is written: the stamp folder must hold the teaching database being packed.
        import stamp_bundled_library as bundled_stamp_tool
        if extension:
            raise ValueError("--stamp-resources stamps the bundled core content: only a core pack")
        if bundled_stamp_tool.resources_teaching_sha256(stamp_resources) != metadata["content_sha256"]:
            raise ValueError("The stamp folder's teaching database is not the one in this pack "
                             "(content_sha256 differs); nothing was written")
    selected = set(namespaces or ())
    entries, files, layers = {}, {}, {layer: [] for layer in rules.LAYERS}
    provides_items, fingerprints, provided_namespaces = [], {}, []

    def add(name, raw, layer):
        if name in entries:
            raise ValueError("Duplicate pack entry: " + name)
        entries[name] = raw
        files[name] = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        layers[layer].append(name)

    if (rewrite_ids or depend_on_source) and not extension:
        raise ValueError("Only an extension library can be derived with rewritten ids")
    if (routes or with_sample_route) and not extension:
        raise ValueError("Only an extension library carries study routes")
    if with_sample_route and not rewrite_ids:
        raise ValueError("--sample-route needs --rewrite-ids")
    values = {name: value for name, value in read_pack_namespaces(teaching_db) if not selected or name in selected}
    if reading_guides is not None:
        if not extension or rewrite_ids:
            raise ValueError("Reading guides require an extension with stable lesson IDs")
        _attach_reading_guides(values, reading_guides)
    mapping = {}
    if rewrite_ids:
        values, mapping = _derive(values, library_id, depend_on_source)
    if (routes or with_sample_route) and rules.ROUTE_NAMESPACE in values:
        raise ValueError("The selected namespaces already contain study_routes")
    revisions, dependencies = {}, set()
    for name, value in values.items():
        provided_namespaces.append(name)
        if extension:  # a core pack serves its namespaces from the teaching database it carries
            add("teaching/" + name + ".json", _encoded(namespace_document(name, value)), "teaching")
        for content_id, item in _items(value):
            if content_id not in fingerprints:
                provides_items.append(content_id)
                fingerprints[content_id] = item_fingerprint(item)
                if item.get("revision") is not None:
                    revisions[content_id] = str(item["revision"])[:200]
            dependencies.update(d for d in item.get("depends_on", ()) if isinstance(d, str))
    if selected - set(provided_namespaces):
        raise ValueError("Unknown namespaces: " + ", ".join(sorted(selected - set(provided_namespaces))))
    # Design 03 rule T9: typed templates without a kana answer are never served; listed or refused here.
    checked_ids = None if not extension else set(provides_items) | {
        cid for value in values.values() if isinstance(value, dict) and isinstance(value.get("items"), dict)
        for cid in value["items"] if isinstance(cid, str)}
    if typed_check is None:
        from typed_answer_check import check_pack as typed_check
    typed_rows = typed_check(teaching_db, checked_ids)
    if typed_rows:
        listing = "\n".join("  " + "\t".join(str(row.get(key)) for key in
                                             ("content_id", "kind", "variant", "template_sha256", "answer"))
                            for row in typed_rows)
        text = f"{len(typed_rows)} typed templates without a kana answer (never served):\n{listing}"
        if refuse_typed_without_kana:
            raise ValueError(text)
        (report or (lambda line: print(line, file=sys.stderr)))(text)
    app_min_version, app_min_rule = minimum_app_version(values, app_min_version)
    route_specs = [*routes, *([sample_route(library_id, title, mapping, provides_items)] if with_sample_route else [])]
    route_table = _route_table(library_id, route_specs)
    route_references = []
    if route_table:
        provided_namespaces.append(rules.ROUTE_NAMESPACE)
        add("teaching/" + rules.ROUTE_NAMESPACE + ".json",
            _encoded(namespace_document(rules.ROUTE_NAMESPACE, {rules.ROUTE_TABLE_KEY: route_table})), "teaching")
        for spec in route_table.values():
            route_references.extend(cid for cid in rules.route_entry_ids(spec)
                                    if cid not in fingerprints and not cid.startswith(rules.KANA_IDENTITY_PREFIX)
                                    and cid not in dependencies)
        route_references = sorted(set(route_references))
    card_quote_readings_status = None
    if not extension:
        card_quote_readings_status = _verify_or_sync_card_quote_readings(
            resources, profile=metadata["profile"], side_files_source=side_files_source,
            sync_side_files=sync_side_files, skip_check=skip_side_files_check,
        )
        add(rules.TEACHING_PACK_FILE, _check_file(teaching_db, resources), "teaching")
        add(rules.LEXICON_FILE, _check_file(resources / "content.sqlite3", resources), "lexicon")
        for name in SIDE_FILES:
            if (resources / name).is_file():
                add(rules.side_file_member(name), _check_file(resources / name, resources), rules.SIDE_FILES[name])
        if include_media and (resources / "media").is_dir():
            for path in sorted(p for p in (resources / "media").rglob("*") if p.is_file()):
                add(path.relative_to(resources).as_posix(), _check_file(path, resources), "media")
    add(rules.NOTICE_FILE, _check_file(resources / rules.NOTICE_FILE, resources), "notice")
    if any(PurePosixPath(name).name == rules.BUNDLED_STAMP_FILE for name in entries):
        raise ValueError("The bundled content's stamp never enters a library pack")  # design 08 section 5.7
    problem = size_problem(files)
    if problem:
        raise ValueError(problem)
    with closing(sqlite3.connect(resources.joinpath("content.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        lexicon = dict(db.execute("SELECT key,value FROM metadata"))
    version = library_version or json.loads(lexicon.get("content_version", '"' + metadata["content_sha256"][:12] + '"'))
    version = str(version)
    if not rules.VERSION_TEXT.fullmatch(version):
        version = metadata["content_sha256"][:12]
    if to_directory:
        label = short or short_id(library_id)
        output = output / pack_file_name(APP_VERSION, next_edition(output, APP_VERSION, label)
                                         if edition is None else edition, label)
        if output.exists():
            raise ValueError("Choose a new output file: " + output.name)
    manifest = {
        "format": rules.PACK_FORMAT, "version": rules.PACK_VERSION, "library_id": library_id,
        "library_version": version, "version_scheme": "date" if version[:8].isdigit() else "semver",
        "title": title or ("KanaMemory 核心内容库" if not extension else library_id),
        "description": description, "language_pair": "ja-zh",
        "profile": "extension" if extension else "core", "teaching_profile": metadata["profile"],
        "requires": {"teaching_format": 1, "namespace_version": rules.NAMESPACE_VERSION,
                     **({} if app_min_version is None else {"app_min_version": app_min_version.strip()})},
        "layers": layers, "files": files, "content_sha256": rules.content_digest(files),
        "provides": {"items": provides_items, "namespaces": sorted(provided_namespaces),
                     **({"routes": list(route_table)} if route_table else {})},
        "fingerprints": fingerprints, "revisions": revisions,
        "references": [{"id": cid, "kind": "item",
                        "requirement": "optional" if cid in set(optional_references) else "required"}
                       for cid in sorted(dependencies - set(fingerprints))]
                      + [{"id": cid, "kind": "item", "requirement": "optional"} for cid in route_references],
        "depends_libraries": ([{"library_id": rules.CORE_LIBRARY_ID, "version_range": ""}]
                              if extension and dependencies - set(fingerprints) else []),
        "overrides": [{"id": cid, "reason": "declared by the packaging tool"} for cid in overrides],
        "retires": [{"id": cid, "replaced_by": replacement, "reason": "declared by the packaging tool"}
                    for cid, replacement in retires],
        "aliases": dict(aliases or {}), "merge_policies": {},
    }
    rules.validate_manifest(manifest)
    if sign_seed is not None:
        manifest = signing.sign_manifest(manifest, sign_seed, public_key_id=key_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zipfile.ZipInfo(rules.MANIFEST_FILE, date_time=(1980, 1, 1, 0, 0, 0)),
                         _encoded(manifest), compress_type=zipfile.ZIP_DEFLATED)
        for name in sorted(entries):
            archive.writestr(zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), entries[name],
                             compress_type=zipfile.ZIP_DEFLATED)
    if output.stat().st_size > rules.MAX_PACK_BYTES:
        size = output.stat().st_size
        output.unlink()
        raise ValueError(f"The pack file is {size:,} bytes ({_mib(size)}), over MAX_PACK_BYTES "
                         f"{rules.MAX_PACK_BYTES:,} ({_mib(rules.MAX_PACK_BYTES)}); nothing was written")
    checked = rules.validate_library_pack(output)
    stamped = None
    if stamp_resources is not None:
        # The same implementation as tools/stamp_bundled_library.py, on the pack just written; refused, the
        # pack is removed again so that a pack and its stamp are written together or not at all.
        try:
            stamped = bundled_stamp_tool.stamp(stamp_resources, output)
        except BaseException:
            output.unlink(missing_ok=True)
            raise
    return {"path": str(output), "library_id": library_id, "library_version": version, "stamp": stamped,
            "content_sha256": manifest["content_sha256"], "files": len(files), "items": len(provides_items),
            "namespaces": len(provided_namespaces), "bytes": checked.total_bytes,
            "references": len(manifest["references"]), "provides": list(provides_items),
            "signature_status": checked.signature.status, "public_key_id": checked.signature.public_key_id,
            "routes": list(route_table), "typed_without_kana": len(typed_rows),
            "app_min_version": manifest["requires"].get("app_min_version"), "app_min_version_rule": app_min_rule,
            **({"card_quote_readings_source": card_quote_readings_status} if card_quote_readings_status else {})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resources", type=Path, help="Runtime resources directory (content.sqlite3, teaching_content.sqlite3, NOTICE.txt)")
    parser.add_argument("output", type=Path, nargs="?", default=Path("."),
                        help="Directory for KanaMemory-<app version>.<edition>-<short id>.kmlib (default: the "
                        "current directory), or a new file name kept as given (an older .zip name too); outside "
                        "the resources directory")
    parser.add_argument("--edition", type=int, help="Edition in the default file name, a positive integer "
                        "(default: one more than the highest edition of this app version and short id there)")
    parser.add_argument("--short-id", help="Short id in the default file name (default: the library id after its "
                        "last dot)")
    parser.add_argument("--library-id", default=rules.CORE_LIBRARY_ID)
    parser.add_argument("--library-version")
    parser.add_argument("--title")
    parser.add_argument("--description", default="")
    parser.add_argument("--extension", action="store_true", help="Package an extension library (selected namespaces only)")
    parser.add_argument("--namespace", action="append", default=[], help="Namespace to include (repeatable)")
    parser.add_argument("--no-media", action="store_true")
    parser.add_argument("--rewrite-ids", action="store_true",
                        help="Extension only: copy content under new ids family:<library_id>:rest (test libraries)")
    parser.add_argument("--depend-on-source", action="store_true",
                        help="With --rewrite-ids: each copied item depends on its original id (required reference)")
    parser.add_argument("--optional-reference", action="append", default=[], help="Reference id marked optional")
    parser.add_argument("--retire", action="append", default=[], help="ID or ID=REPLACEMENT this library retires")
    parser.add_argument("--alias", action="append", default=[], help="OLD=NEW identity alias")
    parser.add_argument("--override", action="append", default=[], help="ID this library intentionally overrides")
    parser.add_argument("--sign-key", type=Path, help="Local Ed25519 key file (64 hex digits) to sign the manifest")
    parser.add_argument("--key-id", help="public_key_id for --sign-key (default ed25519:<fingerprint prefix>)")
    parser.add_argument("--route", action="append", default=[], type=Path,
                        help="Extension only: JSON file with a study route spec (or a list of specs); repeatable")
    parser.add_argument("--app-min-version", help="The oldest app version that can use this library (a dotted "
                        "number such as 0.36.0); an older app then refuses the import with a message")
    parser.add_argument("--sample-route", action="store_true",
                        help="With --rewrite-ids: add route:<library_id>:sample over the rewritten ids")
    parser.add_argument("--stamp-resources", type=Path,
                        help="Core only: after writing the pack, write bundled_library.json for it into this runtime "
                        "resources folder (as tools/stamp_bundled_library.py does); refused when that folder's "
                        "teaching database is not the one packed")
    parser.add_argument("--reading-guides", type=Path,
                        help="Version 1 JSON excerpts for the extension's own lessons (preserves question identities)")
    parser.add_argument("--refuse-typed-without-kana", action="store_true",
                        help="Refuse the pack when a typed template has no kana answer (default: a warning list)")
    parser.add_argument("--side-files-source", type=Path,
                        help="Core only: split side-files directory (e.g. content_sources/full/side_files or "
                        ".../card_quote_readings) to verify/sync resources/card_quote_readings.json against")
    parser.add_argument("--sync-side-files", action="store_true",
                        help="Core only: when split card_quote_readings source exists, auto-join it into resources "
                        "if missing or stale instead of refusing")
    parser.add_argument("--skip-side-files-check", action="store_true",
                        help="Core only: skip automatic verification of resources/card_quote_readings.json against "
                        "content_sources/full/side_files/card_quote_readings")
    args = parser.parse_args()
    if args.key_id and not args.sign_key:
        parser.error("--key-id needs --sign-key")
    seed = signing.parse_seed(args.sign_key.read_text(encoding="ascii")) if args.sign_key else None
    retires = [tuple(value.split("=", 1)) if "=" in value else (value, None) for value in args.retire]
    aliases = dict(value.split("=", 1) for value in args.alias)
    result = package(args.resources, args.output, library_id=args.library_id, library_version=args.library_version,
                     title=args.title, extension=args.extension, namespaces=args.namespace or None,
                     include_media=not args.no_media, description=args.description, rewrite_ids=args.rewrite_ids,
                     depend_on_source=args.depend_on_source, optional_references=args.optional_reference,
                     retires=retires, aliases=aliases, overrides=args.override, sign_seed=seed, key_id=args.key_id,
                     routes=[spec for path in args.route for spec in load_route_specs(path)],
                     with_sample_route=args.sample_route, app_min_version=args.app_min_version,
                     edition=args.edition, short=args.short_id,
                     refuse_typed_without_kana=args.refuse_typed_without_kana,
                     stamp_resources=args.stamp_resources,
                     reading_guides=(json.loads(args.reading_guides.read_text(encoding="utf-8"))
                                     if args.reading_guides else None),
                     side_files_source=args.side_files_source,
                     sync_side_files=args.sync_side_files,
                     skip_side_files_check=args.skip_side_files_check)
    result.pop("provides")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
