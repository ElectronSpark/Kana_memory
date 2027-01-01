"""Synthetic local reader regression tests without a device or learner profile."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import kanamemory
from kanamemory.material_input import LOCAL_READER
from kanamemory.materials.service import MaterialAppService


class Field:
    on_change = None

    def __init__(self, value, **kwargs):
        self.value = value

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self._value = value
        if self.on_change:
            self.on_change(self)


class Slot(list):
    add = list.append


def build_form(service, active, opened):
    widgets = SimpleNamespace(
        toga=SimpleNamespace(MultilineTextInput=Field), MUTED=None,
        Pack=dict, col=Slot, label=lambda text, **kw: SimpleNamespace(text=text),
        button=lambda caption, action, **kw: lambda: action(None),
    )
    spec = importlib.util.find_spec("kanamemory.materials.ui.pages")
    pages = importlib.util.module_from_spec(spec)
    with patch.object(kanamemory, "ui_components", widgets, create=True), patch.dict(
        sys.modules, {"kanamemory.ui_components": widgets, spec.name: pages}
    ):
        spec.loader.exec_module(pages)
    return pages.local_reading_form(service.local_source(), active=active,
                                    on_save=service.save_local_source,
                                    on_open=lambda *args: opened.append(args))


class LocalReaderTests(unittest.TestCase):
    def setUp(self):
        self.data = {LOCAL_READER: "old"}
        self.service = MaterialAppService(SimpleNamespace(
            get_setting=self.data.get, set_setting=self.data.__setitem__))
        self.active = True
        self.opened = []
        self.field, self.submit, *_, self.clear, self.slot = build_form(
            self.service, lambda: self.active, self.opened)

    def test_input_limits(self):
        for value in ("", "  ", "a" * 4001, "a\0b", "\ud800"):
            with self.subTest(value=repr(value[:5])):
                self.field.value = value
                self.submit()
                self.assertEqual(self.service.local_source(), "old")
                self.assertFalse(self.opened)
        self.field.value = "\U0001f600" * 4000
        self.submit()
        self.assertEqual(self.service.local_source(), self.field.value)
        self.assertEqual(len(self.opened), 1)

    def test_whitespace_cannot_replace_source(self):
        with self.assertRaises(ValueError):
            self.service.save_local_source("old", " \t")
        self.assertEqual(self.service.local_source(), "old")

    def test_duplicate_cues(self):
        text = "00:01.000 --> 00:02.000\nX\n\n00:03.000 --> 00:04.000\nX"
        self.service.save_local_source("old", text)
        self.service.bookmark_line(LOCAL_READER, text, text.rindex("X"))
        self.assertEqual(self.service.local_reader(text, LOCAL_READER).initial, 1)
        for changed in (text.replace("01.", "00."), text.replace("X", "Y", 1)):
            self.assertEqual(self.service.local_reader(changed, LOCAL_READER).initial, 0)

    def test_edit_then_erase_invalidates_undo(self):
        self.clear()
        undo = self.slot[0]
        self.field.value = "next"
        self.field.value = ""
        undo()
        self.assertEqual(self.service.local_source(), "")
        self.assertEqual(self.field.value, "")

    def test_undo_belongs_to_one_clear(self):
        self.clear()
        stale = self.slot[0]
        self.field.value = "next"
        self.clear()
        latest = self.slot[0]
        stale()
        self.assertEqual(self.field.value, "")
        latest()
        self.assertEqual(self.field.value, "next")
        self.assertEqual(self.service.local_source(), "")

    def test_changed_saved_source_blocks_undo(self):
        self.clear()
        self.service.save_local_source("", "replacement")
        self.slot[0]()
        self.assertEqual(self.service.local_source(), "replacement")
        self.assertEqual(self.field.value, "")

    def test_page_and_saved_value(self):
        self.clear()
        self.slot[0]()
        self.assertEqual(self.service.local_source(), "old")
        self.clear()
        self.active = False
        self.slot[0]()
        self.assertEqual(self.service.local_source(), "")


if __name__ == "__main__":
    unittest.main()
