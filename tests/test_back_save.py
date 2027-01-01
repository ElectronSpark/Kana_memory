"""Synthetic native navigation checks without starting a GUI or event loop."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import app as native


class BackSaveTests(unittest.TestCase):
    def setUp(self):
        self.app = SimpleNamespace(page="learning_feedback", _page_token=1, alert=Mock())
        self.enterContext(patch.object(native._backup_rt, "is_busy", return_value=False))
        self.enterContext(patch.object(native, "flush_editor"))
        self.enterContext(patch.object(native, "record_other_failure"))
        self.enterContext(patch.multiple(
            native.KanaMemory,
            diagnostic_leaving=Mock(return_value=True),
            _unsaved_notice=Mock(return_value="unsaved"),
            save_material_reference_draft=Mock(return_value=None),
            _apply_text_input=Mock(return_value=None),
            _refresh_draft_notice=Mock(),
        ))
        self.kana = self.enterContext(patch.object(native.KanaMemory, "flush_kana_draft", return_value=None))
        self.navigate = self.enterContext(patch.object(native.KanaMemory, "_go_back_navigate", return_value=True))

    def test_overlay_consumes_back_before_save(self):
        self.app._native_ui = SimpleNamespace(dismiss_overlay=Mock(return_value=True))
        self.assertTrue(native.KanaMemory.go_back(self.app))
        self.app._native_ui.dismiss_overlay.assert_called_once()
        self.kana.assert_not_called()
        self.navigate.assert_not_called()

    def test_failed_back_and_exit_then_retry(self):
        for page in ("learning_feedback", "learning_question", "question", "feedback"):
            with self.subTest(page=page):
                app = self.app
                app.page = page
                app.alert.reset_mock()
                self.navigate.reset_mock()
                self.kana.reset_mock(side_effect=True)
                app.flush_learning_draft = Mock(return_value=None)
                save = app.flush_learning_draft if page.startswith("learning_") else self.kana
                save.side_effect = [False, False, False, None]

                self.assertTrue(native.KanaMemory.go_back(app))
                self.navigate.assert_not_called()
                app.alert.assert_called_once()
                self.assertFalse(native.KanaMemory.on_exit(app))
                self.assertTrue(native.KanaMemory.go_back(app))
                self.navigate.assert_not_called()
                self.assertTrue(native.KanaMemory.go_back(app))
                self.assertEqual(save.call_count, 4)
                self.navigate.assert_called_once_with(app)


if __name__ == "__main__":
    unittest.main()
