"""Synthetic card filters and button callbacks, without a device or learner store."""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
import kanamemory
from kanamemory import app_views_runtime as runtime
from kanamemory.app_views import ui
from kanamemory.app_views.display import CARD_STATES
from kanamemory.card_management import WEAK_SOURCES


class Control:
    def __init__(self, value, items=()):
        self.items = list(items)
        self._value = value
        self.on_change = None

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self._value = value
        if self.on_change:
            self.on_change(self)


class CardFilterUndo(unittest.TestCase):
    def setUp(self):
        self.buttons = {}
        widgets = SimpleNamespace(
            MUTED=None, label=lambda text, **kw: text,
            button=lambda text, callback, **kw: self.buttons.update({text: callback}),
        )
        spec = importlib.util.find_spec("kanamemory.app_views.ui.cards_pages")
        pages = importlib.util.module_from_spec(spec)
        with patch.object(kanamemory, "ui_components", widgets, create=True), patch.dict(
            sys.modules, {"kanamemory.ui_components": widgets, spec.name: pages}
        ):
            spec.loader.exec_module(pages)
        self.enterContext(patch.object(ui, "cards_pages", pages, create=True))
        self.controls = (
            Control(" sample "), Control("已到期", CARD_STATES),
            Control("独立方向薄弱", WEAK_SOURCES),
        )
        self.original = self.values()
        self.app = SimpleNamespace(page="cards", store=None, repo=None, entry_card=lambda *a, **k: None,
                                   show_card_detail=None, refresh_cards=self.refresh)
        self.binding = runtime.CardsPageBinding(
            self.controls[0], self.controls[1],
            SimpleNamespace(clear=self.buttons.clear, add=lambda item: None),
            SimpleNamespace(), 0, SimpleNamespace(), SimpleNamespace(), self.controls[2],
        )
        runtime.bind_cards_page(self.app, self.binding)
        self.refresh()

    def values(self):
        return tuple(control.value for control in self.controls)

    def refresh(self, widget=None, *, reset=True):
        runtime.refresh_cards(self.app, widget, reset=reset, card_manager_cls=lambda repo, store: self)

    def list_items(self, **filters):
        items = [] if filters["query"] else [dict(content_id="x", title="X", subtitle="",
                                                  state_label="test", due=True, review_count=1)]
        return dict(items=items, total=len(items), has_next=False)

    def relax(self, field):
        self.buttons["只清除" + field](None)
        return self.buttons["撤销上次清除"]

    def test_each_filter_restores_exact_value_including_synchronous_refresh(self):
        for control in self.controls[1:]:
            control.on_change = self.refresh
        defaults = ("", "全部状态", "不限薄弱来源")
        for index, field in enumerate(("搜索词", "学习状态", "薄弱来源")):
            with self.subTest(field=field):
                undo = self.relax(field)
                expected = list(self.original)
                expected[index] = defaults[index]
                self.assertEqual(self.values(), tuple(expected))
                undo(None)
                self.assertEqual(self.values(), self.original)
                self.assertNotIn("撤销上次清除", self.buttons)

    def test_only_last_relaxation_is_reversible(self):
        first = self.relax("薄弱来源")
        second = self.relax("学习状态")
        first(None)
        self.assertEqual(self.values(), (" sample ", "全部状态", "不限薄弱来源"))
        second(None)
        self.assertEqual(self.values(), (" sample ", "已到期", "不限薄弱来源"))

    def test_manual_change_before_debounced_refresh(self):
        undo = self.relax("搜索词")
        self.controls[0].value = "different"
        undo(None)
        self.assertEqual(self.controls[0].value, "different")

    def test_changed_then_reselected_does_not_revive_undo(self):
        undo = self.relax("学习状态")
        for value in ("未开始", "全部状态"):
            self.controls[1].value = value
            self.refresh(self.controls[1])
        undo(None)
        self.assertEqual(self.controls[1].value, "全部状态")

    def test_departure_and_new_page_reject_old_callback(self):
        undo = self.relax("学习状态")
        self.app.page = "home"
        undo(None)
        self.assertEqual(self.controls[1].value, "全部状态")
        self.app.page = "cards"
        runtime.bind_cards_page(self.app, self.binding)
        undo(None)
        self.assertEqual(self.controls[1].value, "全部状态")

    def test_return_with_retained_controls_drops_undo(self):
        self.app._page_token = 10
        self.refresh()
        undo = self.relax("学习状态")
        self.app._page_token += 1
        undo(None)
        self.assertEqual(self.controls[1].value, "全部状态")
        self.refresh(reset=False)
        self.assertNotIn("撤销上次清除", self.buttons)

    def test_delayed_query_refresh_keeps_current_undo(self):
        self.relax("搜索词")
        self.refresh(self.controls[0])
        self.buttons["撤销上次清除"](None)
        self.assertEqual(self.values(), self.original)

    def test_clear_all_returns_to_defaults_and_invalidates_undo(self):
        undo = self.relax("薄弱来源")
        self.buttons["清除筛选，查看全部"](None)
        undo(None)
        self.assertEqual(self.values(), ("", "全部状态", "不限薄弱来源"))


if __name__ == "__main__":
    unittest.main()
