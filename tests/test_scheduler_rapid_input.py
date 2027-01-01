"""Drive the Android bridge with a controllable loop and a temporary scheduler store."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import kanamemory
from kanamemory import scheduler_profile as config, scheduler_settings_ui as settings
from kanamemory.domain import StudyStore
from kanamemory.native_ui import NativeUI, Page, node


FIELD = "scheduler_settings.plan"
SAVE = "scheduler_settings.save"
# A valid, synthetic 21-coefficient FSRS input with a 139-character wire value.
WEIGHTS = ",".join(f"{int(i in (4, 16))}.{1234 if i < 14 else 123}" for i in range(21))


class Window:
    def __init__(self, route="scheduler_settings"):
        self.page = route
        self._page_token = object()
        self.navigation = self.header_back_button = None
        self.root = self.header_title_box = self.header_back_slot = SimpleNamespace(children=[])
        self.title_label = self.subtitle_label = SimpleNamespace(text="")
        self.go_back = self.begin_page_feedback = Mock()
        self.store = SimpleNamespace()
        self.loop = self
        self.queue = []
        self.frames = []
        self.bridge = NativeUI(self, self)

    def call_soon(self, callback):
        self.queue.append(callback)
        return SimpleNamespace(cancel=lambda: self.queue.remove(callback))

    def drain(self):
        while self.queue:
            self.queue.pop(0)()

    def render(self, raw):
        # KanaNativeControls.Field.bind, editable non-answer, no composition:
        # a changed projection can replace text typed after the previous event.
        value = json.loads(raw)["body"][0]["text"]
        if not self.frames or self.frames[-1] != value:
            self.buffer = value
        self.frames.append(value)

    def compat(self):
        raise AssertionError("Native page failed to mount")

    def publish(self, key=FIELD):
        # A focused editor takes a fresh snapshot before a click.
        payload = dict(text=self.buffer, start=len(self.buffer), end=len(self.buffer))
        return self.bridge.dispatch(self.bridge.display_token, key, "edit", json.dumps(payload))

    def click(self, key):
        return self.bridge.dispatch(self.bridge.display_token, key, "click", "")


class SchedulerRapidInputTests(unittest.TestCase):
    def replay_long_input(self, *, force_refresh):
        # Reproduce the old multiline race independently of the current settings form.
        window = Window()
        drafts = []
        window.bridge.show(lambda: Page([node("field", FIELD, text=drafts[-1] if drafts else "", multiline=True)],
                                        inputs={FIELD: drafts.append}))
        window.buffer = WEIGHTS[:86]
        self.assertTrue(window.publish())
        if force_refresh:
            window.bridge.request_refresh()
        window.buffer += WEIGHTS[86:]
        self.assertEqual(len(window.buffer), 139)
        window.drain()
        return window, drafts

    def test_queued_previous_frame_can_overwrite_the_focused_editor(self):
        """Negative control: force the old scheduling even on the fixed bridge."""
        window, _ = self.replay_long_input(force_refresh=True)
        self.assertEqual(window.buffer, WEIGHTS[:86])

    def test_plain_editor_preserves_the_full_139_character_burst(self):
        window, drafts = self.replay_long_input(force_refresh=False)
        self.assertEqual(window.buffer, WEIGHTS)
        self.assertTrue(window.publish())
        self.assertEqual(drafts, [WEIGHTS[:86], WEIGHTS])
        self.assertEqual(window.bridge.feedback_frame()["body"][0]["text"], WEIGHTS)
        self.assertEqual(window.frames, [""])

    def test_rapid_fsrs_input_reaches_the_real_save_callback_intact(self):
        window = Window()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        window.store = StudyStore(directory.name, "UTC")
        self.addCleanup(window.store.close)
        window.show_scheduler_settings = Mock()
        window.alert = Mock()
        actions = {}
        ui = SimpleNamespace(MUTED=None, Pack=SimpleNamespace, selection=SimpleNamespace,
                             label=lambda text, **kw: text, row=lambda *items, **kw: items,
                             col=lambda *items, **kw: SimpleNamespace(children=list(items)),
                             sync_children=lambda box, items: setattr(box, "children", list(items)),
                             button=lambda name, fn, **kw: actions.setdefault(name, fn),
                             toga=SimpleNamespace(TextInput=SimpleNamespace,
                                                  MultilineTextInput=SimpleNamespace))
        initial = config.current(window.store)
        with patch.object(kanamemory, "ui_components", ui, create=True):
            settings.widgets(window)
            actions["模型参数"]()
        fields = window._scheduler_controls
        keys = [f"scheduler_settings.w{i}" for i in range(21)]
        values = WEIGHTS.split(",")
        first = fields["w0"].value
        received = []

        def change(i, text):
            received.append((i, text))
            fields[f"w{i}"].value = text

        window.bridge.show(lambda: Page(
            [node("field", key, text=fields[f"w{i}"].value) for i, key in enumerate(keys)],
            inputs={key: (lambda text, i=i: change(i, text)) for i, key in enumerate(keys)},
            actions={SAVE: actions["保存调度设置"]}))
        with patch.object(config, "apply", wraps=config.apply) as write:
            for i in range(1, 21):
                window.buffer = values[i]
                self.assertTrue(window.publish(keys[i]))
            # Finish on the focused field (body[0]). Even its prefix is valid,
            # so a stale redraw could silently persist a different coefficient.
            window.buffer = values[0][:3]
            self.assertTrue(window.publish(keys[0]))
            window.buffer += values[0][3:]
            window.drain()
            self.assertEqual(window.buffer, values[0])
            self.assertTrue(window.publish(keys[0]))
            self.assertEqual(received, list(enumerate(values[1:], 1)) + [(0, "0.1"), (0, values[0])])
            self.assertEqual([part["text"] for part in window.bridge.feedback_frame()["body"]], values)
            self.assertFalse(window.queue)
            write.assert_not_called()
            self.assertEqual(config.current(window.store), initial)
            self.assertTrue(window.click(SAVE))
            window.alert.assert_not_called()
            expected = replace(initial, parameters=tuple(map(float, values)))
            write.assert_called_once_with(window.store, expected, expected=initial)
            window.drain()
            self.assertEqual(window.frames, [first, values[0]])
        self.assertEqual(config.current(window.store), expected)
        with closing(StudyStore(directory.name, "UTC")) as reopened:
            self.assertEqual(config.current(reopened), expected)

    def test_plain_edits_preserve_every_snapshot_and_confirm_redraws(self):
        window = Window()
        key = "scheduler_settings.37"
        changes = []
        confirm = Mock(return_value=None)
        window.bridge.show(Page([node("field", key, text="")], inputs={key: changes.append},
                                actions={key + ".confirm": confirm}))
        snapshots = ["1", "12", "", "2，5", "2，5,9"]
        for value in snapshots:
            window.buffer = value
            self.assertTrue(window.publish(key))
            self.assertFalse(window.queue)
        self.assertEqual(changes, snapshots)
        self.assertTrue(window.click(key + ".confirm"))
        confirm.assert_called_once_with()
        window.drain()
        self.assertEqual(len(window.frames), 2)

    def test_other_routes_namespaces_and_structured_edits_still_refresh(self):
        for route, key, structured in (
                ("learning_settings", FIELD, False),
                ("scheduler_settings", "scheduler_settings_extra.37", False),
                ("scheduler_settings", FIELD, True)):
            with self.subTest(route=route, key=key, structured=structured):
                window = Window(route)
                plain, edits = [], []
                window.bridge.show(Page([node("field", key, text="")], inputs={key: plain.append},
                                        edits={key: edits.append} if structured else {}))
                window.buffer = "abc"
                self.assertTrue(window.publish(key))
                self.assertEqual(plain, [] if structured else ["abc"])
                self.assertEqual(edits, [dict(text="abc", start=3, end=3)] if structured else [])
                window.drain()
                self.assertEqual(len(window.frames), 2)


if __name__ == "__main__":
    unittest.main()
