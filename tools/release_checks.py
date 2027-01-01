"""Release checks on already signed APKs and validated core packs. No signing or publishing."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET
from zipfile import ZipFile

MIB = 1024 * 1024


def apk_layout(apk, *, previous_bytes=None):
    """Count holes outside local file records, including space before the central directory.

    Small data descriptors, native alignment and the signing block are expected.
    Report growth separately so an intentional content increase can be reviewed.
    """
    size = apk.stat().st_size
    with ZipFile(apk) as archive, apk.open("rb") as stream:
        entries = sorted(archive.infolist(), key=lambda entry: entry.header_offset)
        if not entries or len({e.filename for e in entries}) != len(entries):
            raise ValueError("Empty APK or duplicate members")
        gaps = []
        end = 0
        for entry in entries:
            gaps.append(entry.header_offset - end)
            stream.seek(entry.header_offset)
            header = stream.read(30)
            if len(header) != 30 or not header.startswith(b"PK\x03\x04"):
                raise ValueError("Bad local header")
            name, extra = struct.unpack_from("<HH", header, 26)
            end = entry.header_offset + 30 + name + extra + entry.compress_size
        gaps.append(archive.start_dir - end)
        if min(gaps) < 0:
            raise ValueError("Overlapping APK members")
    excess = sum(max(0, n - 16384 - 24) for n in gaps)
    if excess > max(2 * MIB, size // 100):
        raise ValueError(f"Excessive APK padding ({excess} bytes). Rebuild from a fresh APK output.")
    return {"bytes": size, "members": len(entries), "largest_gap": max(gaps),
            "excess": excess, "growth_review": bool(previous_bytes and size > previous_bytes * 1.15)}


def new_run(parent, version, library_version, run):
    """Create a unique evidence directory. Never reuse another build's logs."""
    for name in (version, library_version, run):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", name):
            raise ValueError("Invalid release label")
    path = parent / version / library_version / run
    if not path.resolve().is_relative_to(parent.resolve()):
        raise ValueError("Invalid release path")
    path.mkdir(parents=True, exist_ok=False)
    return path


def test_summary(xml):
    """Include the exact failing parameterized cases. No machine paths or traces."""
    cases = list(ET.parse(xml).iter("testcase"))
    if not cases:
        raise ValueError("Missing test evidence")
    totals = Counter()
    problems = []
    for case in cases:
        outcome = next((x for x in ("error", "failure", "skipped") if case.find(x) is not None), "passed")
        totals[outcome] += 1
        if outcome in ("error", "failure"):
            problems.append({"case": case.attrib["classname"] + "::" + case.attrib["name"], "outcome": outcome})
    return {"total": len(cases), "counts": dict(totals), "problems": problems}


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_pair(audit, pack, resources, *, version, build, route_algorithm):
    """Cross-check the actual APK audit with the companion pack and generated indexes."""
    identity = audit["identity"]
    if not audit.get("passed") or not audit.get("complete_application_inventory_checked"):
        raise ValueError("Missing APK inventory")
    apk_build = identity.get("build_number")
    if any(type(number) is not int or number <= 0 for number in (apk_build, build)):
        raise ValueError("APK and source build numbers must be positive integers")
    if (identity["version"], apk_build) != (version, build):
        raise ValueError("APK identity differs from source")
    stamp = audit["bundled_library_stamp"]
    digest = stamp["teaching_content_sha256"]
    with ZipFile(pack) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if any(stamp[name] != manifest[name] for name in ("library_id", "library_version")):
            raise ValueError("Core pack and APK versions differ")
        for member in ("teaching/teaching_content.sqlite3", "lexicon/content.sqlite3"):
            declared = manifest["files"][member]["sha256"]
            with archive.open(member) as source:
                actual = hashlib.file_digest(source, "sha256").hexdigest()
            if declared != actual or audit["resource_sha256"]["kanamemory/resources/" + Path(member).name] != actual:
                raise ValueError(f"Core pack and APK disagree on {member}")
    for name in ("question_inventory.idx", "route_readiness.idx"):
        if file_hash(resources / name) != audit["resource_sha256"]["kanamemory/resources/" + name]:
            raise ValueError(f"Resource mismatch: {name}")
    checksum, raw = (resources / "question_inventory.idx").read_bytes().split(b"\n", 1)
    if checksum != hashlib.sha256(raw).hexdigest().encode("ascii"):
        raise ValueError("Bad question index")
    schema, app, content, rows = json.loads(raw)
    if (schema, app, content) != (1, version, digest) or not rows:
        raise ValueError("Stale question index")
    with ZipFile(resources / "route_readiness.idx") as route:
        if (route.comment != f"1/{version}/{build}/{route_algorithm}/{digest}".encode("utf8")
                or not route.infolist() or route.testzip() is not None):
            raise ValueError("Stale or damaged route index")
        return {"version": version, "build_number": apk_build, "library": stamp["library_version"],
                "question_lessons": len(rows),
                "route_lessons": len(route.infolist()), "core_sha256": file_hash(pack)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    print(json.dumps(apk_layout(args.apk, previous_bytes=args.previous.stat().st_size if args.previous else None)))


if __name__ == "__main__":
    main()
