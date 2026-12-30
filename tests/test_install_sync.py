"""Synthetic registry writes at the installation commit boundary."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import content_library_rules as rules
from kanamemory import content_library_service as library


class InstallSync(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        staging = root / "staging"
        staging.mkdir()
        target = root / "synthetic"
        target.mkdir()
        manifest = target / rules.MANIFEST_FILE
        manifest.write_bytes(b"{}")
        base = rules.default_registry()
        registry = rules.default_registry()
        entry = dict(
            library_id="synthetic.ext", library_version="1", profile="extension",
            content_sha256="a" * 64, enabled=True, path=target.name, state="pending_restart",
            installed_at_utc="2026-01-01T00:00:00+00:00",
            source=dict(kind="file", name="sample", sha256="b" * 64, signature_status="unsigned"),
        )
        registry["libraries"].append(entry)
        registry["priority"].append(entry["library_id"])
        self.prepared = library.PreparedInstall(
            SimpleNamespace(staging=staging), base, rules.validate_registry(registry),
            entry, target, target.stat(), manifest.stat(),
        )
        self.settings = {rules.REGISTRY_SETTING: base}
        self.save = Mock(side_effect=self.settings.__setitem__)
        self.notify = Mock()
        store = SimpleNamespace(get_setting=self.settings.get, set_setting=self.save)
        self.service = library.ContentLibraryService(store, root=root, on_registry_saved=self.notify)
        self.enterContext(patch.object(library, "record_error"))

    def assert_saved_once(self, error):
        with self.assertRaises(library.PendingRegistryMirrorError) as caught:
            self.service.commit_install(self.prepared)
        self.assertIs(caught.exception.__cause__, error)
        message = str(caught.exception)
        for text in ("安装已保存", "重试", "无需重复安装"):
            self.assertIn(text, message)
        self.assertRegex(message, "重新打开|下次启动|重启")
        self.assertFalse(self.prepared.inspection.staging.exists())
        self.assertTrue(self.prepared.target.is_dir())
        self.assertEqual(self.service.registry(), self.prepared.registry)
        with self.assertRaises(ValueError):
            self.service.commit_install(self.prepared)
        self.save.assert_called_once_with(rules.REGISTRY_SETTING, self.prepared.registry)
        self.notify.assert_called_once_with(self.service, self.prepared.registry)

    def test_success_publishes_saved_registry(self):
        with patch.object(self.service, "write_mirror") as publish:
            self.assertEqual(self.service.commit_install(self.prepared), self.prepared.entry)
        self.save.assert_called_once_with(rules.REGISTRY_SETTING, self.prepared.registry)
        self.notify.assert_called_once_with(self.service, self.prepared.registry)
        publish.assert_called_once_with(self.prepared.registry)
        self.assertTrue(self.prepared.target.is_dir())
        self.assertFalse(self.prepared.inspection.staging.exists())

    def test_registry_changed_during_install(self):
        changed = rules.default_registry()
        changed["libraries"][0]["library_version"] = "2.0.0"
        self.settings[rules.REGISTRY_SETTING] = changed
        with self.assertRaisesRegex(ValueError, "安装期间"):
            self.service.commit_install(self.prepared)
        self.save.assert_not_called()
        self.notify.assert_not_called()
        self.assertEqual(self.service.registry(), changed)
        self.assertFalse(self.prepared.target.exists())
        self.assertFalse(self.prepared.inspection.staging.exists())

    def test_notification_failed_after_save(self):
        self.notify.side_effect = RuntimeError("notification")
        self.assert_saved_once(self.notify.side_effect)

    def test_mirror_failed_after_save(self):
        error = OSError("mirror")
        with patch.object(self.service, "write_mirror", side_effect=error):
            self.assert_saved_once(error)

    def test_save_failed_before_notification(self):
        error = OSError("store")
        self.save.side_effect = error
        with self.assertRaises(OSError) as caught:
            self.service.commit_install(self.prepared)
        self.assertIs(caught.exception, error)
        self.notify.assert_not_called()
        self.assertEqual(self.service.registry(), self.prepared.base)
        self.assertFalse(self.prepared.target.exists())
        self.assertFalse(self.prepared.inspection.staging.exists())
