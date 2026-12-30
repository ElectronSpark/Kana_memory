"""Synthetic reading attachments at the native recording boundary."""
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.enrichment_presentation import recording_path
from kanamemory.reading_audio import MODERN, matched_reading_audio


class RecordingRevision(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "media" / "sample.wav"
        self.file.parent.mkdir()
        self.file.write_bytes(b"version1")

    def attachment(self, data):
        audio = dict(id="sample", reading_id="row", reading_kind=MODERN,
                     recording_type="human_recording", character="X", reading="x",
                     notation_system="IPA", author="fixture", license="CC0",
                     source_url="https://example.invalid/sample", source_ids=["fixture"],
                     match_status="exact_reading", locality_id="test", locality_label="Test",
                     local_path="media/sample.wav", sha256=sha256(data).hexdigest().upper())
        row = dict(id="row", character="X", romanization="x", notation_system="IPA",
                   locality_id="test", reading_audio=[audio])
        match, = matched_reading_audio([row], MODERN)
        return match.audio

    def test_switch_and_rollback_recheck_same_name(self):
        first = self.attachment(b"version1")
        second = self.attachment(b"version2")
        self.assertEqual(recording_path(self.root, first), self.file)
        with self.assertRaises(ValueError):
            recording_path(self.root, second)
        self.file.write_bytes(b"version2")
        self.assertEqual(recording_path(self.root, second), self.file)
        with self.assertRaises(ValueError):
            recording_path(self.root, first)
        self.file.write_bytes(b"version1")
        self.assertEqual(recording_path(self.root, first), self.file)

    def test_missing_file_after_selection(self):
        audio = self.attachment(b"version1")
        self.file.unlink()
        with self.assertRaisesRegex(ValueError, "无法播放"):
            recording_path(self.root, audio)

    def test_invalid_digest_cannot_bypass_check(self):
        audio = self.attachment(b"version1")
        del audio["sha256"]
        for change in ({}, {"sha256": None}, {"sha256": "unknown"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                recording_path(self.root, {**audio, **change})


if __name__ == "__main__":
    unittest.main()
