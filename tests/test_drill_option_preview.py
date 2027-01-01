"""Synthetic pending verb rounds, with no installed bank or device UI."""
from copy import deepcopy
from dataclasses import asdict
from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest



def load_ui():
    root = Path(__file__).resolve().parents[1] / "app/src/kanamemory"
    package = ModuleType("_preview")
    package.__path__ = [str(root)]
    verb = ModuleType("_preview.verb_drill")
    verb.__path__ = [str(root / "verb_drill")]
    verb.runtime = NS(plan=lambda drill: None)
    verb.mastery = NS(skill=lambda card: card.target)
    components = NS(mark_native_answer=lambda widget, **kw: widget,
                    button=lambda text, fn, **kw: NS(text=text, tap=lambda: fn(None)),
                    row=lambda *items: items, label=lambda text, **kw: text)
    package.ui_components = components
    modules = {
        "_preview": package, "_preview.verb_drill": verb,
        "_preview.ui_components": components,
        "_preview.content_caches": NS(content_cache=lambda fn: fn),
        "_preview.furigana_ui": NS(furigana_block=lambda *a, **kw: ("sample",)),
        "_preview.spelling_input": NS(MODES={}),
        "_preview.verb_drill.lexicon": NS(ALTERNATE_STEMS={}, HEADS={}, READINGS={},
                                         ambiguity_witnesses=None, paradigms=None, suitable=None),
    }
    sys.modules.update(modules)
    try:
        return import_module("_preview.verb_drill.ui")
    finally:
        for key in tuple(sys.modules):
            if key == "_preview" or key.startswith("_preview."):
                del sys.modules[key]


ui = load_ui()


def card(key, item, target):
    verb = ui.session.Verb("書く", "かく", "godan") if item == 1 else ui.session.Verb("読む", "よむ", "godan")
    return NS(key=key, item=verb, verb=verb, source="base", target=target, given=verb,
              script="plain", prompt=verb.word, label=ui.LABELS[target], left="", right="",
              shared=False, hint="")


class DrillOptionPreview(unittest.TestCase):
    def setUp(self):
        self.original = ui.Options(script="plain", targets=("masu",), groups=("godan",))
        old = [card("a", 1, "masu"), card("b", 2, "masu")]
        new = [card("x", 1, "te"), card("duplicate", 1, "te"), card("y", 2, "te")]
        bank = NS(cards=lambda opts: {("masu",): old, ("te",): new}.get(opts.targets, []),
                  resume_index=lambda r: {c.key: c for c in old})
        state = ui.session.start(dict(options=asdict(self.original), counts={}), old, "test")
        state["round"].update(pos=1, results=["skip"], draft="draft")
        self.before = deepcopy(state)
        app = NS(screen=self.screen, alert=self.fail)
        self.drill = app._verb_drill = ui.Drill(app, state, "test", bank=bank)
        self.drill.tabs = lambda: ()
        self.asked = []
        self.drill.ask = lambda card, *args: self.asked.append(card.key)
        self.saved = []
        ui.runtime.persist = lambda drill, state, key: self.saved.append(deepcopy(state))

    def screen(self, name, title, *controls, **kwargs):
        self.buttons = {b.text: b.tap for b in controls if isinstance(b, NS) and b.enabled}
        self.labels = "\n".join(b for b in controls if isinstance(b, str))

    def action(self, prefix):
        matches = [fn for text, fn in self.buttons.items() if text.startswith(prefix)]
        self.assertEqual(len(matches), 1, self.buttons.keys())
        return matches[0]

    def preview(self):
        self.drill.choose("targets", ("te",))
        self.action("重新开始")()
        return self.action("确认重开")

    def unchanged(self):
        self.assertFalse(self.saved)
        self.assertEqual(self.drill.state, self.before)
        self.assertEqual(self.drill.options, self.original)

    def test_empty_pool_can_resume_original_question(self):
        self.drill.choose("targets", ("nai",))
        self.assertFalse(any(k.startswith(("重新开始", "确认重开")) for k in self.buttons))
        self.action("继续作答")()
        self.unchanged()
        self.assertEqual(self.asked, ["b"])

    def test_cancel_restores_options_and_invalidates_confirmation(self):
        confirm = self.preview()
        self.action("返回设置")()
        self.unchanged()
        confirm()
        self.unchanged()

    def test_replaced_controller_ignores_confirmation(self):
        confirm = self.preview()
        self.drill.app._verb_drill = None
        confirm()
        self.assertFalse(self.saved)
        self.assertEqual(self.drill.state, self.before)

    def test_empty_pool_cancel_and_resume_in_new_controller(self):
        self.drill.choose("targets", ("nai",))
        self.action("取消变更")()
        self.unchanged()
        app = self.drill.app
        restored = app._verb_drill = ui.Drill(app, deepcopy(self.drill.state), "test",
                                             bank=self.drill.bank)
        restored.ask = self.drill.ask
        restored.resume()
        self.assertEqual(self.asked, ["b"])
        self.assertEqual(restored.state, self.before)
        self.assertFalse(self.saved)

    def test_new_choice_invalidates_confirmation(self):
        confirm = self.preview()
        self.drill.choose("count", 5)
        confirm()
        self.assertFalse(self.saved)
        self.assertEqual(self.drill.state, self.before)
        self.assertEqual(self.drill.options.count, 5)

    def test_changed_round_invalidates_confirmation(self):
        for field, value in (("keys", ["b", "a"]), ("hint", True),
                             ("results", ["skip", "correct"]), ("pos", 0)):
            with self.subTest(field=field):
                self.drill.state = deepcopy(self.before)
                confirm = self.preview()
                self.drill.state["round"][field] = value
                expected = deepcopy(self.drill.state)
                confirm()
                self.assertFalse(self.saved)
                self.assertEqual(self.drill.state, expected)

    def test_confirm_uses_distinct_pool_once(self):
        confirm = self.preview()
        self.assertIn("ます形", self.labels)
        self.assertIn("て形", self.labels)
        self.assertIn("可出 2 题", self.labels)
        self.assertFalse(self.saved)
        self.assertEqual(self.drill.state, self.before)
        confirm()
        confirm()
        self.assertEqual(self.saved, [self.drill.state])
        state = self.drill.state
        current = state["round"]
        self.assertEqual(current["options"], state["options"])
        self.assertEqual(tuple(current["options"]["targets"]), ("te",))
        self.assertEqual((current["pos"], current["draft"], current["results"]), (0, "", []))
        self.assertEqual(len(current["keys"]), 2)
        self.assertIn("y", current["keys"])


if __name__ == "__main__":
    unittest.main()
