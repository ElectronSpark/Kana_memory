"""Synthetic ZIP transport checks, independent of learner databases."""
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import record_transport as transport


class BackupLimits(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory(dir=Path(__file__).resolve().parent))
        self.store = SimpleNamespace(data_dir=Path(root))
        self.names = ("first", "second")
        self.addCleanup(setattr, transport, "names", transport.names)
        transport.names = lambda: self.names
        self.data = self.archive()
        with ZipFile(BytesIO(self.data)) as archive:
            self.expanded = sum(info.file_size for info in archive.infolist())

    def archive(self, **options):
        return transport.encode_zip_tables(
            [(name, ["id"], [(1,)]) for name in self.names],
            algorithm_version="test", created_at_utc="2026-01-01T00:00:00Z",
            outer_limit=64 * 1024**2, **options,
        )

    def decode(self, limit):
        tables = transport.decode(self.data, self.store, outer_limit=limit)["tables"]
        try:
            self.assertEqual([len(tables[name]) for name in self.names], [1, 1])
        finally:
            tables.close()

    def test_file_limit(self):
        for margin in (1, 0):
            self.decode(len(self.data) + margin)
        with self.assertRaisesRegex(ValueError, "64 MiB"):
            self.decode(len(self.data) - 1)

    def test_total_includes_manifest_and_all_tables_before_first_table_read(self):
        self.assertEqual(transport.EXPANDED_LIMIT, 1024**3)
        self.addCleanup(setattr, transport, "EXPANDED_LIMIT", transport.EXPANDED_LIMIT)
        for margin in (1, 0):
            transport.EXPANDED_LIMIT = self.expanded + margin
            self.decode(len(self.data))

        opened = []
        original = ZipFile.open

        def track(archive, info, *args, **kwargs):
            opened.append(info.filename)
            return original(archive, info, *args, **kwargs)

        self.addCleanup(setattr, ZipFile, "open", original)
        ZipFile.open = track
        transport.EXPANDED_LIMIT = self.expanded - 1
        with self.assertRaisesRegex(ValueError, "1 GiB"):
            self.decode(len(self.data))
        self.assertEqual(opened, ["manifest.json"])
        self.assertEqual(list(self.store.data_dir.iterdir()), [])

    def test_scoped_manifest_rejected_under_full_backup_filename(self):
        path = self.store.data_dir / "full.zip"
        for preset in ("3d", "custom", "progress_only"):
            with self.subTest(preset=preset):
                path.write_bytes(self.archive(
                    format_name=transport.SCOPED_EXPORT_FORMAT,
                    manifest_extra={"restorable": False, "scope": {"preset": preset}},
                ))
                with self.assertRaisesRegex(ValueError, "不能直接覆盖恢复"):
                    transport.decode(path.read_bytes(), self.store, outer_limit=64 * 1024**2)
