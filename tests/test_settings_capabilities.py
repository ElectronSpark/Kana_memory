"""Synthetic service states and settings controls, without a device."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import kanamemory
from kanamemory.app_views.display import build_model_controls_model, build_settings_page_model


def settings_notes(status):
    widgets = SimpleNamespace(
        MUTED=None, col=lambda child: child, row=lambda *args: args,
        label=lambda text, **kw: text, switch=lambda *args, **kw: None,
        button=lambda caption, action, **kw: caption,
    )
    spec = importlib.util.find_spec("kanamemory.app_views.ui.settings_pages")
    pages = importlib.util.module_from_spec(spec)
    with patch.object(kanamemory, "ui_components", widgets, create=True), patch.dict(
        sys.modules, {"kanamemory.ui_components": widgets, spec.name: pages}
    ):
        spec.loader.exec_module(pages)
    model = build_settings_page_model(
        service_message=status, pitch={}, chinese_voices=(), version="test", build_date=""
    )
    notes = []
    page = pages.build_settings_page(
        model, model_controls_widget=None, heading_builder=str, note_builder=notes.append,
        entry_card_builder=None, sample_label_widget=None, on_pitch_change=None,
        on_free_ink=None, on_install_tts=None, on_refresh_services=None,
        on_open_tts_settings=None, on_speak_japanese=None, on_speak_chinese=None,
        on_export_backup=None, on_import_backup=None, on_convert_legacy=None,
        on_export_previous=None, on_delete_data=None, on_notices=None,
    )
    return page.binding.settings_message, "".join(notes)


class SettingsCapabilities(unittest.TestCase):
    def test_system_voice_never_implies_capture_or_mora_grading(self):
        for status in ("系统语音可用", "试播成功", "声音检查失败"):
            with self.subTest(status=status):
                displayed, notes = settings_notes(status)
                self.assertEqual(displayed, status)
                self.assertIn("试播只检查系统朗读", notes)
                self.assertIn("没有联网和录音权限", notes)
                self.assertIn("无法用麦克风录音或识词", notes)
                self.assertIn("不能据此判定每一拍", notes)
                self.assertIn("重新检查声音", notes)

    def test_ready_and_error_handwriting_states(self):
        ready = build_model_controls_model("ready", "")
        self.assertIn("可离线识别", ready.status_text)
        self.assertFalse(ready.show_download)
        self.assertEqual(build_model_controls_model("error", "fixture").message, "fixture")

    def test_handwriting_details_preserve_limits_and_recovery(self):
        guidance = {
            "unavailable": ("手写", "待设备服务可用后"),
            "downloading": ("完成后", "自动重新检查模型", "核验通过前"),
            "not_downloaded": ("没有联网权限",),
        }
        for compact in (False, True):
            for state, phrases in guidance.items():
                for detail in ("", "服务详情 #42"):
                    with self.subTest(compact=compact, state=state, detail=detail):
                        model = build_model_controls_model(state, detail, compact=compact)
                        if detail:
                            self.assertIn(detail, model.message)
                        for phrase in phrases:
                            self.assertIn(phrase, model.message)
                        self.assertIn("重新检查模型", model.message)
                        self.assertFalse(model.compact_ready)
                        self.assertEqual(model.show_recheck, state != "downloading")
                        if state == "unavailable":
                            self.assertFalse(model.show_download)
                        elif state == "downloading":
                            self.assertFalse(model.download_enabled)
