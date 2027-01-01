"""Synthetic private-panel departure tests, without a device or profile."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))


def panel_class():
    spec = importlib.util.find_spec("kanamemory.materials.private_panel")
    module = importlib.util.module_from_spec(spec)
    stubs = {"kanamemory.ui_components": SimpleNamespace(),
             "kanamemory.materials.ui.pages": SimpleNamespace(build_reader_page=None)}
    previous = {key: sys.modules.get(key) for key in stubs}
    try:
        sys.modules.update(stubs)
        spec.loader.exec_module(module)
        return module.PrivateMaterialPanel
    finally:
        for key, value in previous.items():
            if value is None:
                sys.modules.pop(key)
            else:
                sys.modules[key] = value


class Session:
    token = "first"
    draft = ""
    closed = False

    def view(self):
        return dict(mode="practice", token=self.token, exercise={"id": "q"}, draft=self.draft)

    def answer(self, token, *, draft):
        assert token == self.token
        self.token, self.draft = "second", draft
        return self.view()

    def checkpoint(self):
        return dict(pack_sha256="a" * 64, entry_ids=["b" * 64], exercise_id="q",
                    answers={"q": dict(text=self.draft, submitted=False, shown=False, done=False)})

    def close(self):
        self.closed = True


class PrivateDepartureTests(unittest.TestCase):
    def setUp(self):
        cls = panel_class()
        panel = self.panel = cls.__new__(cls)
        session = panel._session = Session()
        panel._view = session.view()
        self.field = SimpleNamespace(value="first edit")
        panel._input = self.field, session.token, "q"
        panel._generation = 1
        panel._active = lambda: True
        panel._blocked = panel._busy = panel._closed = panel._saved_verified = False
        panel._uncommitted_draft = panel._saved = None
        panel.widget = [self.field]
        panel._save = lambda *args: self.fail("unexpected write")

    def test_read_failure_keeps_latest_edit(self):
        def load(*args):
            self.field.value = "latest"
            raise OSError()

        self.panel._load = load
        payload = self.panel.suspend()
        self.assertFalse(payload["persisted"])
        self.assertEqual(payload["checkpoint"]["answers"]["q"]["text"], "latest")
        self.assertEqual(payload["uncommitted_input"]["text"], "latest")
        self.assertTrue(self.panel._session.closed)
        self.assertFalse(self.panel.widget)

    def test_verified_write_does_not_cover_later_input(self):
        writes = []

        def save(expected, proposed, guard):
            self.assertTrue(guard())
            writes.append(proposed)
            self.field.value = "x" * 513

        self.panel._save = save
        self.panel._load = lambda *args: writes[-1] if writes else None
        payload = self.panel.suspend()
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["answers"]["q"]["text"], "first edit")
        self.assertFalse(payload["persisted"])
        self.assertEqual(payload["expected_checkpoint"], writes[0])
        self.assertEqual(payload["uncommitted_input"]["text"], "x" * 513)


    def test_normal_departure_confirms_saved_edit(self):
        writes = []
        self.panel._load = lambda *args: writes[-1] if writes else None
        self.panel._save = lambda expected, proposed, guard: writes.append(proposed)
        payload = self.panel.suspend()
        self.assertTrue(payload["persisted"])
        self.assertNotIn("uncommitted_input", payload)
        self.assertEqual(payload["checkpoint"], writes[0])

    def test_failed_app_exit_keeps_field_editable(self):
        def load(*args):
            raise OSError()

        self.panel._load = load
        self.assertFalse(self.panel.flush_for_app_exit())
        self.assertFalse(self.panel._session.closed)
        self.field.value = "post-veto edit"
        recovered = self.panel.checkpoint_for_recovery()
        self.assertEqual(recovered["answers"]["q"]["text"], "post-veto edit")
