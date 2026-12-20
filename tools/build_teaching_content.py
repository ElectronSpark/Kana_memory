"""Build a non-executable teaching pack from versioned namespace JSON files.

The default layout (pack version 2) stores each namespace as checksummed
shards and records every shard's sha256 and size in a manifest whose checksum
is metadata.manifest_sha256. Large item tables are split per content id so the
App decodes only the records it reads. layout="legacy" writes version 1.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.content_pack import (FORMAT, VERSION, SHARDED_VERSION, NAMESPACE_FORMAT,
                                     PERSONAL_REQUIRED_NAMESPACES, ContentPackError,
                                     ITEM_PREFIX, SHARDED, TOP_PREFIX, WHOLE, WHOLE_KEY,
                                     _NAME, _TAG_BYTES, _reject_nonfinite,
                                     decode_value, encode_value, manifest_digest, namespace_document,
                                     shard_digest, validate_pack)
from kanamemory.loanword_origins import NAMESPACE as LOANWORD_ORIGINS, candidate_count

# The two largest namespaces (about 32 and 4 MiB of JSON), both looked up by
# content id and bound by item_fingerprint (08 section 6.2, 09 section 3), and
# the per-template dependency and reading tables (11 sections 5 and 7), looked
# up by content id and raw template sha256, and the answer overlay keyed like them (design 03); all five
# use the items key "items".
SHARDED_NAMESPACES = frozenset({"bridge_v1", "varied_practice", "context_choice", "question_dependencies", "question_readings",
                                "answer_overlay", "listening_replies", "reviewed_audio_segments", "grammar_transfer"})
ITEMS_KEY = "items"
_LIMIT = 32 * 1024 * 1024
_CACHE_DIR = Path(tempfile.gettempdir()) / "kanamemory_teaching_pack_cache"


def _encoded(value, *, plain=False):
    encoded = value if plain else encode_value(value)
    return json.dumps(encoded, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _shardable(value):
    return (type(value) is dict and type(value.get(ITEMS_KEY)) is dict
            and all(type(record) is dict for record in value[ITEMS_KEY].values()))


def _shards(name, value, shard, *, plain=False):
    """Rows (shard_key, kinds_json, item_fingerprint, payload) and the structure."""
    if name not in shard or not _shardable(value):
        return WHOLE, {}, [(WHOLE_KEY, "[]", None, _encoded(value, plain=plain))]
    structure = {"top": list(value), "items_key": ITEMS_KEY}
    rows = [(TOP_PREFIX + key, "[]", None, _encoded(part, plain=plain))
            for key, part in value.items() if key != ITEMS_KEY]
    for cid, record in value[ITEMS_KEY].items():
        templates = record.get("templates")
        kinds = sorted(templates) if type(templates) is dict else []
        fingerprint = record.get("item_fingerprint")
        rows.append((ITEM_PREFIX + cid, json.dumps(kinds, ensure_ascii=False),
                     fingerprint if isinstance(fingerprint, str) else None, _encoded(record, plain=plain)))
    return SHARDED, structure, rows


def _source_cache_path(manifest_sha256: str) -> Path:
    return _CACHE_DIR / f"{manifest_sha256[:24]}.json"


def _load_source_cache(manifest_sha256: str) -> dict:
    path = _source_cache_path(manifest_sha256)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("manifest_sha256") == manifest_sha256:
            files = data.get("files")
            if isinstance(files, dict):
                return files
    except (OSError, ValueError):
        pass
    return {}


def _save_source_cache(manifest_sha256: str, files: dict) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = _source_cache_path(manifest_sha256)
        raw = json.dumps({"manifest_sha256": manifest_sha256, "files": files},
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        handle = tempfile.NamedTemporaryFile(prefix=".cache-", suffix=".json", dir=_CACHE_DIR, delete=False)
        tmp = Path(handle.name)
        try:
            with handle:
                handle.write(raw)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    except OSError:
        pass


def _open_reuse_base(reuse_pack: Path | str | None):
    """Validate and summarize an existing sharded pack for incremental reuse, or return None."""
    if reuse_pack is None:
        return None
    base_path = Path(reuse_pack)
    if not base_path.is_file():
        return None
    try:
        meta = validate_pack(base_path, deep=False)
    except ContentPackError:
        return None
    if meta.get("version") != str(SHARDED_VERSION):
        return None
    manifest_sha = meta.get("manifest_sha256")
    if not isinstance(manifest_sha, str):
        return None
    cache = _load_source_cache(manifest_sha)
    if not cache:
        return None
    try:
        with closing(sqlite3.connect(base_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            ns_rows = {name: (ns_layout, structure_json)
                       for name, ns_layout, structure_json in conn.execute(
                           "SELECT name, layout, structure_json FROM namespace")}
            shard_rows: dict[str, list] = {}
            for ns, key, ordinal, kinds, fp, size, sha in conn.execute(
                    "SELECT namespace, shard_key, ordinal, kinds_json, item_fingerprint, size, sha256 "
                    "FROM shard ORDER BY namespace, ordinal, shard_key"):
                shard_rows.setdefault(ns, []).append([key, ordinal, kinds, fp, size, sha])
            origins_payload = None
            row = conn.execute("SELECT payload FROM shard WHERE namespace=? AND shard_key=?",
                               (LOANWORD_ORIGINS, WHOLE_KEY)).fetchone()
            if row is not None and isinstance(row[0], bytes):
                origins_payload = row[0]
    except sqlite3.Error:
        return None
    return {
        "path": base_path.resolve(),
        "cache": cache,
        "namespaces": ns_rows,
        "shards": shard_rows,
        "origins_payload": origins_payload,
    }


def _write_sharded(connection, profile, names, entries, shard, *, reuse_base=None):
    connection.executescript("""
        CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE namespace(name TEXT PRIMARY KEY,layout TEXT NOT NULL,structure_json TEXT NOT NULL);
        CREATE TABLE shard(namespace TEXT NOT NULL REFERENCES namespace(name),shard_key TEXT NOT NULL,
            ordinal INTEGER NOT NULL,kinds_json TEXT NOT NULL,item_fingerprint TEXT,size INTEGER NOT NULL,
            sha256 TEXT NOT NULL,payload BLOB NOT NULL,PRIMARY KEY(namespace,shard_key));""")
    reused_names = [name for name, item in entries if item["reused"]]
    attached = False
    if reused_names and reuse_base is not None:
        connection.execute("ATTACH DATABASE ? AS reuse_base",
                           (reuse_base["path"].as_uri() + "?mode=ro",))
        attached = True
    manifest, shard_count = [], 0
    try:
        for name, item in entries:
            if item["reused"]:
                ns_layout, raw = reuse_base["namespaces"][name]
                listed = reuse_base["shards"].get(name, [])
                connection.execute("INSERT INTO namespace VALUES (?,?,?)", (name, ns_layout, raw))
                connection.execute(
                    "INSERT INTO shard SELECT namespace, shard_key, ordinal, kinds_json, "
                    "item_fingerprint, size, sha256, payload FROM reuse_base.shard WHERE namespace=?",
                    (name,),
                )
                shard_count += len(listed)
                manifest.append([name, ns_layout, raw, listed])
                continue
            ns_layout, structure, rows = _shards(name, item["value"], shard, plain=item["plain"])
            raw = json.dumps(structure, ensure_ascii=False, separators=(",", ":"))
            connection.execute("INSERT INTO namespace VALUES (?,?,?)", (name, ns_layout, raw))
            listed = []
            shard_params = []
            for ordinal, (key, kinds, fingerprint, payload) in enumerate(rows):
                if len(payload) > _LIMIT:
                    raise ContentPackError("Namespace shard too large: " + name + "/" + key)
                sha = shard_digest(payload)
                shard_params.append((name, key, ordinal, kinds, fingerprint, len(payload), sha, payload))
                listed.append([key, ordinal, kinds, fingerprint, len(payload), sha])
            connection.executemany("INSERT INTO shard VALUES (?,?,?,?,?,?,?,?)", shard_params)
            shard_count += len(listed)
            manifest.append([name, ns_layout, raw, listed])
        digest = manifest_digest(manifest)
        connection.executemany("INSERT INTO metadata VALUES (?,?)", [
            ("format", FORMAT), ("version", str(SHARDED_VERSION)), ("profile", profile),
            ("namespaces", json.dumps(sorted(names))),
            ("manifest_sha256", digest), ("content_sha256", digest)])
        connection.commit()
    finally:
        if attached:
            connection.execute("DETACH DATABASE reuse_base")
    return digest, shard_count


def _write_legacy(connection, profile, names, documents):
    connection.executescript("CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);"
                             "CREATE TABLE namespace(name TEXT PRIMARY KEY,payload_json TEXT NOT NULL);")
    digest = hashlib.sha256(json.dumps(documents, ensure_ascii=False).encode("utf-8")).hexdigest()
    connection.executemany("INSERT INTO metadata VALUES (?,?)", [
        ("format", FORMAT), ("version", str(VERSION)), ("profile", profile),
        ("namespaces", json.dumps(sorted(names))),
        ("content_sha256", digest)])
    connection.executemany("INSERT INTO namespace VALUES (?,?)", documents)
    connection.commit()
    return digest


def build(source, destination, *, profile="personal", layout="sharded", shard=SHARDED_NAMESPACES, reuse_pack=None):
    source, destination = Path(source), Path(destination)
    if profile not in {"personal", "demo"}:
        raise ContentPackError("Unknown pack profile")
    if layout not in {"sharded", "legacy"}:
        raise ContentPackError("Unknown pack layout")
    shard_set = frozenset(shard)
    reuse_base = _open_reuse_base(reuse_pack) if layout == "sharded" else None
    reuse_cache = reuse_base["cache"] if reuse_base is not None else {}

    documents, entries = [], []
    source_meta = {}
    rebuilt_names = set()
    reused_count = 0
    origins = None

    for path in sorted(source.glob("*.json")):
        raw_bytes = path.read_bytes()
        src_sha = hashlib.sha256(raw_bytes).hexdigest()
        src_len = len(raw_bytes)
        cached = reuse_cache.get(path.name)
        if (reuse_base is not None and isinstance(cached, dict)
                and cached.get("source_sha256") == src_sha and cached.get("source_bytes") == src_len
                and cached.get("name") in reuse_base["namespaces"]
                and bool(cached.get("sharded")) == (cached["name"] in shard_set)):
            name = cached["name"]
            entries.append((name, {"reused": True}))
            source_meta[path.name] = dict(cached)
            reused_count += 1
            if name == LOANWORD_ORIGINS and reuse_base["origins_payload"] is not None:
                raw_origins = reuse_base["origins_payload"]
                parsed_origins = json.loads(raw_origins.decode("utf-8"), parse_constant=_reject_nonfinite)
                origins = parsed_origins if _TAG_BYTES not in raw_origins else decode_value(parsed_origins)
            continue

        plain = _TAG_BYTES not in raw_bytes
        try:
            document = json.loads(raw_bytes.decode("utf-8"), parse_constant=_reject_nonfinite)
        except (UnicodeDecodeError, ValueError) as error:
            if isinstance(error, ContentPackError):
                raise
            raise ContentPackError("Invalid namespace JSON: " + path.name) from error
        if not isinstance(document, dict) or document.get("format") != NAMESPACE_FORMAT or document.get("version") != VERSION:
            raise ContentPackError("Unsupported namespace document: " + path.name)
        name = document.get("name")
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ContentPackError("Invalid namespace name")
        raw_payload = document["payload"]
        value = raw_payload if plain else decode_value(raw_payload)
        if layout == "legacy":
            canonical_payload = value if plain else namespace_document(name, value)["payload"]
            payload_text = json.dumps(canonical_payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if len(payload_text.encode("utf-8")) > _LIMIT:
                raise ContentPackError("Namespace too large: " + path.name)
            documents.append((name, payload_text))
        else:
            entries.append((name, {"reused": False, "value": value, "plain": plain}))
            source_meta[path.name] = {
                "name": name,
                "source_sha256": src_sha,
                "source_bytes": src_len,
                "sharded": name in shard_set,
            }
            rebuilt_names.add(name)
        if name == LOANWORD_ORIGINS:
            origins = value

    total_count = len(documents) if layout == "legacy" else len(entries)
    names_list = [name for name, _ in (documents if layout == "legacy" else entries)]
    names = set(names_list)
    if not total_count or len(names) != total_count:
        raise ContentPackError("Need unique, nonempty namespace documents")
    # Namespace identity, not an author's filename, defines checksum order.
    # The runtime validates rows with ORDER BY name after SQLite persistence.
    if layout == "legacy":
        documents.sort(key=lambda row: row[0])
    else:
        entries.sort(key=lambda row: row[0])
    if profile == "personal" and not PERSONAL_REQUIRED_NAMESPACES <= names:
        raise ContentPackError("Personal teaching pack is incomplete: " + ", ".join(sorted(PERSONAL_REQUIRED_NAMESPACES - names)))
    if destination.exists():
        try:
            with closing(sqlite3.connect(destination.resolve().as_uri() + "?mode=ro", uri=True)) as old:
                metadata = dict(old.execute("SELECT key,value FROM metadata"))
            if metadata.get("format") != FORMAT:
                raise ContentPackError("Refusing to overwrite a non-content database")
        except sqlite3.Error as error:
            raise ContentPackError("Refusing to overwrite an unrelated file") from error
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(prefix=".teaching-", suffix=".sqlite3", dir=destination.parent, delete=False)
    temporary = Path(handle.name)
    handle.close()
    result = {"namespaces": total_count, "profile": profile}
    if origins is not None:  # design 11 section 19: a released pack should hold no unreviewed entry
        result["loanword_origin_candidates"] = candidate_count(origins)
    try:
        with closing(sqlite3.connect(temporary.as_uri(), uri=True)) as connection:
            connection.execute("PRAGMA journal_mode=MEMORY")
            connection.execute("PRAGMA synchronous=OFF")
            if layout == "legacy":
                digest = _write_legacy(connection, profile, names, documents)
            else:
                digest, result["shards"] = _write_sharded(connection, profile, names, entries, shard_set,
                                                          reuse_base=reuse_base)
        # The written file must pass the full (every shard) check before use.
        # When reusing already-validated shards, every shard's size & sha256 are
        # still verified while full JSON/schema decoding runs on rebuilt namespaces.
        deep_ns = rebuilt_names if (layout == "sharded" and reuse_base is not None and reused_count > 0) else None
        validate_pack(temporary, deep=True, deep_namespaces=deep_ns)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    if layout == "sharded":
        _save_source_cache(digest, source_meta)
    result["content_sha256"] = digest
    if reused_count:
        result["reused_namespaces"] = reused_count
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Directory containing only namespace JSON documents")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--profile", choices=("personal", "demo"), default="personal")
    parser.add_argument("--layout", choices=("sharded", "legacy"), default="sharded")
    parser.add_argument("--reuse-pack", type=Path, default=None,
                        help="Optional existing sharded teaching pack to reuse unchanged namespaces from")
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.destination, profile=args.profile, layout=args.layout,
                           reuse_pack=args.reuse_pack),
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
