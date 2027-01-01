"""Synthetic choice grids across native answer page rebuilds."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.native_answer_ui import answer_page, choice_panel


class ChoiceReopen(unittest.TestCase):
    def setUp(self):
        self.bridge = SimpleNamespace()
        self.app = SimpleNamespace(_native_ui=self.bridge)

    def columns(self, card, count=4):
        panel = choice_panel(SimpleNamespace(col=SimpleNamespace),
                             [(str(i), lambda: None) for i in range(count)], "study")
        page = answer_page(self.app, "retention_question", [panel], answer_id=card)
        page.node = lambda kind, id, **props: dict(kind=kind, id=id, **props)
        page.actions = {}
        grid, _ = page._project(panel, {})
        return grid["columns"]

    def test_reopen_then_change_card(self):
        self.assertEqual(self.columns("a"), 1)
        self.bridge.dual_choices = True
        answer_page(self.app, "study_reference", [])
        self.assertEqual(self.columns("a"), 1)
        self.assertEqual(self.columns("b"), 2)
        self.assertEqual(self.columns("b", 3), 1)

    def test_feedback_releases_layout_even_for_same_id(self):
        self.bridge.dual_choices = True
        self.assertEqual(self.columns("a"), 2)
        self.bridge.dual_choices = False
        self.assertEqual(self.columns("a"), 2)
        answer_page(self.app, "retention_feedback", [])
        self.assertEqual(self.columns("a"), 1)

    def test_anonymous_questions_do_not_share_layout(self):
        self.assertEqual(self.columns(None), 1)
        self.bridge.dual_choices = True
        self.assertEqual(self.columns(None), 2)


if __name__ == "__main__":
    unittest.main()
