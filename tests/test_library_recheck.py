"""Exercise staged library files with a synthetic extension and no learner data."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import content_library_rules as rules
from kanamemory.content_library_service import ContentLibraryService


class SyntheticService(ContentLibraryService):
    def _precheck(self, report, registry=None, unpacked=None):
        # Only the candidate and an empty synthetic catalogue are in scope.
        return rules.precheck_pack(report.manifest, installed_fingerprints={}, learned_ids=(),
                                   installed_library_ids=(), catalogue_ids=())


def synthetic_archive():
    members = {rules.NOTICE_FILE: b"synthetic", "media/sample.bin": b"1234"}
    files = {name: dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
             for name, data in members.items()}
    manifest = dict(format=rules.PACK_FORMAT, version=rules.PACK_VERSION,
                    library_id="synthetic.media", library_version="1.0.0",
                    version_scheme="semver", title="Synthetic", profile="extension",
                    requires=dict(teaching_format=1, namespace_version=1),
                    layers=dict(media=["media/sample.bin"], notice=[rules.NOTICE_FILE]),
                    files=files, content_sha256=rules.content_digest(files),
                    provides=dict(items=[], namespaces=[]))
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr(rules.MANIFEST_FILE, json.dumps(manifest))
        for name, payload in members.items():
            archive.writestr(name, payload)
    return data.getvalue()


class LibraryRecheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(folder.cleanup)
        self.registry = rules.default_registry()
        self.service = SyntheticService(self, root=folder.name)
        self.staged = self.service.inspect_bytes(synthetic_archive())

    def get_setting(self, key, default=None):
        self.assertEqual(key, rules.REGISTRY_SETTING)
        return self.registry

    def set_setting(self, key, value):
        self.fail("Unexpected registry write")

    def test_unchanged_members_pass(self):
        prepared = self.service.prepare_install(self.staged)
        self.assertEqual((prepared.target / "media/sample.bin").read_bytes(), b"1234")

    def test_missing_member_is_not_an_external_dependency(self):
        (self.staged.unpacked / "media/sample.bin").unlink()
        with self.assertRaisesRegex(rules.ContentLibraryError, "media/sample"):
            self.service.prepare_install(self.staged, accept_missing_references=True)
        self.assertFalse(self.staged.staging.exists())

    def test_same_path_size_and_timestamp_do_not_authorize_changed_media(self):
        path = self.staged.unpacked / "media/sample.bin"
        before = path.stat()
        path.write_bytes(b"4321")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(self.service._member_stamps(self.staged.unpacked, self.staged.manifest),
                         self.staged.members)
        with self.assertRaisesRegex(rules.ContentLibraryError, "media/sample"):
            self.service.prepare_install(self.staged, accept_missing_references=True)
        self.assertFalse(self.staged.staging.exists())
