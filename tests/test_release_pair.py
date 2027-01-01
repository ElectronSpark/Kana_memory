"""Synthetic APK audit, companion pack and indexes, entirely in memory."""
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from release_checks import check_pair


class MemoryFile(io.BytesIO):
    def open(self, mode):
        return io.BytesIO(self.getvalue())

    def read_bytes(self):
        return self.getvalue()


class Resources(dict):
    def __truediv__(self, name):
        return MemoryFile(self[name])


class ReleasePairTests(unittest.TestCase):
    def check(self, actual, expected):
        version = "1.0.50"
        digest = "a" * 64
        library = dict(library_id="synthetic", library_version="1")
        hashes = {}
        pack = MemoryFile()
        files = {}
        with ZipFile(pack, "w") as archive:
            for member in ("teaching/teaching_content.sqlite3", "lexicon/content.sqlite3"):
                data = member.encode()
                archive.writestr(member, data)
                sha = hashlib.sha256(data).hexdigest()
                files[member] = {"sha256": sha}
                hashes["kanamemory/resources/" + Path(member).name] = sha
            archive.writestr("manifest.json", json.dumps(dict(library, files=files)))
        raw = json.dumps([1, version, digest, [1]]).encode()
        route = MemoryFile()
        with ZipFile(route, "w") as archive:
            archive.comment = f"1/{version}/{expected}/1/{digest}".encode()
            archive.writestr("lesson", b"1")
        resources = Resources({
            "question_inventory.idx": hashlib.sha256(raw).hexdigest().encode() + b"\n" + raw,
            "route_readiness.idx": route.getvalue(),
        })
        for name, data in resources.items():
            hashes["kanamemory/resources/" + name] = hashlib.sha256(data).hexdigest()
        audit = dict(passed=True, complete_application_inventory_checked=True,
                     identity=dict(version=version, build_number=actual),
                     bundled_library_stamp=dict(library, teaching_content_sha256=digest),
                     resource_sha256=hashes)
        return check_pair(audit, pack, resources, version=version, build=expected, route_algorithm=1)

    def test_reject_invalid_or_mismatched_builds(self):
        for actual, expected in [(True, 1), (1, True), (1005002.0, 1005002),
                                 (1005002, 1005002.0), (0, 0), (-1, -1),
                                 ("1", "1"), (None, None), (1005002, 1005003)]:
            with self.subTest(actual=actual, expected=expected), self.assertRaises(ValueError):
                self.check(actual, expected)

    def test_same_version_distinct_builds(self):
        for number in (1005002, 1005003):
            result = self.check(number, number)
            self.assertEqual(result["version"], "1.0.50")
            self.assertEqual(result["build_number"], number)
