"""Exercise guided summaries with synthetic tickets and no installed question packs."""
import sys
import unittest
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS


def load_guided():
    # Private package names keep the real app and its data providers out of this test.
    root = Path(__file__).resolve().parents[1] / "app/src/kanamemory"
    modules = {}
    for folder in ("", "verb_drill", "free_drill"):
        name = "_summary" + ("." + folder if folder else "")
        package = modules[name] = ModuleType(name)
        package.__path__ = [str(root / folder)]
    verb = modules["_summary.verb_drill"]
    verb.mastery = verb.runtime = NS()
    free = modules["_summary.free_drill"]
    free.bank = free.clue_rules = free.clue_ui = free.guide = free.rule_pages = NS()
    free.rule_bank = NS(CONTRASTS={})
    free.teaching = NS(recall=lambda group: False)
    modules["_summary"].ui_components = NS()

    def note(text, *args, **kwargs):
        notes.append(text)

    notes = []
    stubs = {
        "draft_debounce": NS(create_task_awake=None),
        "spelling_input": NS(MODES={}),
        "verb_drill.bank": NS(Options=None),
        "verb_drill.forms": NS(NEGATIVE=(), ORIGINAL=(), POLITE=(), Verb=object,
                               GROUPS={"godan": "五段", "ichidan": "一段", "special": "特殊"}),
        "verb_drill.surface": NS(note=note, box=lambda *a, **kw: None,
                                 footer=lambda *a: None, link=lambda *a: None, roman_switch=None),
        "verb_drill.ui": NS(Drill=object),
        "free_drill.ui": NS(FreeDrill=object),
        "free_drill.curriculum": NS(GROUPS={}, ROUTE=[], SOUNDS={}, classify=lambda *a: None),
    }
    modules.update({"_summary." + name: value for name, value in stubs.items()})
    # Rendering these two screens never starts an event loop.
    sys.modules.update(modules)
    stub_async = "asyncio" not in sys.modules
    if stub_async:
        sys.modules["asyncio"] = ModuleType("asyncio")
    try:
        ui = import_module("_summary.free_drill.course_ui")
    finally:
        if stub_async:
            del sys.modules["asyncio"]
        for name in list(sys.modules):
            if name == "_summary" or name.startswith("_summary."):
                del sys.modules[name]
    return ui, notes


def ticket(item, script="text", target="end"):
    return NS(key=f"verb:{item}|base|{target}|{script}|whole", section="verb",
              card=NS(source="base", target=target, item=NS(record_key=item)), item=item,
              source="verb", target="base." + target, script=script, blank="whole",
              hint="", rule="rule", given=NS(written="same"), answer="result",
              grade=lambda value: value)


class GuidedSummaryTests(unittest.TestCase):
    def setUp(self):
        self.ui, self.notes = load_guided()

    def run_round(self, trials, mix):
        session = self.ui.session
        actions = trials + mix
        cards = [card for card, _ in actions]
        index = {card.key: card for card in cards}
        state = session.start(dict(options={"guided": True, "count": len(cards)}, counts={}),
                              cards, "test")
        view = NS(index=index, trials=len(trials), group=NS(variant="", title="", unit="", key="x"),
                  screen=lambda *a, **kw: None, home=None, slot="learn", data=self.ui.course.empty())
        before = []
        for i, (_, result) in enumerate(actions, 1):
            skip, reveal = result == "skip", result == "unknown"
            state = session.submit(state, index, "" if skip or reveal else result,
                                   skip=skip, reveal=reveal)
            if not skip:
                state = session.advance(state)
            view.state = state
            if i == len(trials):
                self.ui.Guided.complete(view)
                before = self.notes.copy()
                self.notes.clear()
        self.ui.Guided.done(view)
        self.assertEqual(state["round"]["results"], [result for _, result in actions])
        return before

    def test_four_actions_and_repeated_miss(self):
        a = ticket("a")
        before = self.run_round(
            [(a, "wrong"), (ticket("b"), "unknown"), (ticket("c"), "skip"),
             (ticket("d"), "correct"), (ticket("m"), "correct")],
            [(a, "stem"), (ticket("a", "kana"), "wrong"), (ticket("e"), "correct"),
             (ticket("f"), "unknown"), (ticket("g"), "unknown"), (ticket("h"), "unknown"),
             (ticket("i"), "skip"), (ticket("j"), "skip"), (ticket("k"), "skip"),
             (ticket("l"), "skip")])
        summary = "试做 4 题 · 答对 2 题 · 提交错误 1 题 · 主动看答案 1 题 · 跳过 1 题"
        self.assertIn(summary, before)
        self.assertIn(summary, self.notes)
        self.assertFalse(any(s.startswith("合练 ") for s in before))
        self.assertIn("合练答对 1 / 10 题", self.notes)
        self.assertIn("合练 · 答对 1 题 · 提交错误 2 题 · 主动看答案 3 题 · 跳过 4 题", self.notes)
        self.assertEqual([s for s in self.notes if " → " in s], ["same → result · 试做和合练均错"])

    def test_distinct_items_and_targets_with_identical_display(self):
        before = self.run_round([(ticket("a"), "stem"), (ticket("a"), "wrong")],
                                [(ticket("b"), "wrong"), (ticket("a", target="other"), "wrong")])
        self.assertTrue(any("提交错误 2 题" in s for s in before))
        self.assertEqual(self.notes.count("same → result · 试做错"), 1)
        self.assertEqual(self.notes.count("same → result · 合练错"), 2)

    def test_only_unsubmitted(self):
        before = self.run_round([(ticket("a"), "unknown"), (ticket("b"), "skip")],
                                [(ticket("a"), "skip"), (ticket("b"), "unknown")])
        summary = "试做 1 题 · 答对 0 题 · 提交错误 0 题 · 主动看答案 1 题 · 跳过 1 题"
        self.assertIn(summary, before)
        self.assertIn(summary, self.notes)
        self.assertIn("合练答对 0 / 2 题", self.notes)
        self.assertIn("合练 · 答对 0 题 · 提交错误 0 题 · 主动看答案 1 题 · 跳过 1 题", self.notes)
        self.assertFalse(any(" → " in s for s in self.notes))

    def test_without_trials_keeps_original_score(self):
        self.run_round([], [(ticket("a"), "correct"), (ticket("b"), "skip")])
        self.assertIn("答对 1 / 2 题", self.notes)
        self.assertIn("答对 1 题 · 提交错误 0 题 · 主动看答案 0 题 · 跳过 1 题", self.notes)
        self.assertFalse(any(s.startswith(("试做 ", "合练 ")) for s in self.notes))

    def test_without_trials_counts_all_actions(self):
        self.run_round([], [(ticket("a"), "wrong"), (ticket("a"), "stem"),
                            (ticket("b"), "unknown"), (ticket("c"), "skip"),
                            (ticket("d"), "correct")])
        self.assertIn("答对 1 / 5 题", self.notes)
        self.assertIn("答对 1 题 · 提交错误 2 题 · 主动看答案 1 题 · 跳过 1 题", self.notes)
        self.assertFalse(any(s.startswith(("试做 ", "合练 ")) for s in self.notes))
