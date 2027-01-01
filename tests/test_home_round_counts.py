"""Synthetic native home and practice header counts."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.arrangement.display import HomeRowsModel
from kanamemory.arrangement.model import RouteFacts
from kanamemory.home.display import compose
from kanamemory.home_counts import HomeCounts
from kanamemory.home_runtime import _load_practice_header
from kanamemory.native_study_pages import home_page
from kanamemory.study_goal import Goal


class HomeRoundCounts(unittest.TestCase):
    def render(self, goal=None, *, ready=0, waiting=0, instruction=0, partial=0):
        model = compose(
            rows=HomeRowsModel(breadth=True), focus=None, route=RouteFacts(),
            no_new_content=True, route_id="main", route_title="主线", core=True,
            has_work=bool(ready or instruction), ready=ready, waiting=waiting, instruction=instruction,
            blocked_content=0, blocked_material=0, blocked_input=0, blocked_kana=0,
            next_section=None, others=(), orphans=0, libraries_page=False, word_count=0,
            completed=0, total=4, added=2, partial=partial,
            next_change_at=datetime(2099, 1, 1, tzinfo=timezone.utc) if waiting else None)
        app = Mock(store=SimpleNamespace(_study_goal=goal) if goal else None)
        page = home_page(app, SimpleNamespace(native_model=model, native_checks=(), shared_count=0))
        hero = page.body[0]
        return hero["title"], [m["text"] for m in hero["children"][0]["children"]], page

    def test_overlap_does_not_inflate_round(self):
        a, b, c = ((key, "understanding") for key in "ABC")
        goal = Goal(frozenset({a, b, c}), completed={a}, revisits={b})
        _, metrics, page = self.render(goal, ready=7, waiting=12, instruction=3, partial=1)
        self.assertIn("本轮还剩 2 张 · 待回访 1 张", metrics)
        self.assertIn("可答 7 题", metrics)
        self.assertIn("新课及新方向 3 项", metrics)
        self.assertIn("待到期 12 题", metrics)
        self.assertIn("部分加入 1 节", [row.get("text") for row in page.body[1]["children"]])

    def test_no_candidates(self):
        _, metrics, page = self.render()
        for line in ("可答 0 题", "新课及新方向 0 项", "待到期 0 题"):
            self.assertIn(line, metrics)
        self.assertIn("部分加入 0 节", [row.get("text") for row in page.body[1]["children"]])

    def test_zero_ready_keeps_revisit_until_completed(self):
        key = ("A", "understanding")
        goal = Goal(frozenset({key}), revisits={key})
        title, metrics, page = self.render(goal, waiting=31)
        self.assertEqual(title, "继续学习")
        self.assertEqual(page.dock[0]["text"], "继续学习")
        self.assertIn("本轮还剩 1 张 · 待回访 1 张", metrics)
        self.assertIn("可答 0 题", metrics)

        goal.revisits.clear()
        goal.completed.add(key)
        title, metrics, page = self.render(goal, waiting=31)
        self.assertEqual(title, "等待复习")
        self.assertIn("本轮还剩 0 张 · 待回访 0 张", metrics)
        self.assertIn("待到期 31 题", metrics)
        self.assertNotEqual(page.dock[0]["text"], "继续学习")

    def test_future_reviews_do_not_prove_completion(self):
        title, metrics, _ = self.render(waiting=31)
        self.assertNotIn("完成", title)
        self.assertIn("可答 0 题", metrics)
        self.assertIn("待到期 31 题", metrics)
        self.assertTrue(any(line.startswith("下次复习") for line in metrics))


class PracticeCounts(unittest.IsolatedAsyncioTestCase):
    async def test_before_goal_opens_course_questions_are_not_targets(self):
        store = SimpleNamespace(_start_study_goal=True)
        app = Mock(store=store, page="learning_question", _page_token=1, _last_practice_header=None)
        app.learning_preferences.return_value = {"enabled": []}
        summary = HomeCounts(ready_total=9, course_due=7)
        with (patch("kanamemory.example_runtime.prewarm_running", return_value=False),
              patch("kanamemory.course_candidates.pending", return_value=None),
              patch("kanamemory.practice_round.RoundSnapshot.capture"),
              patch("kanamemory.home_runtime.home_inputs"),
              patch("kanamemory.practice_worker.run_in_background", return_value=(summary, None)),
              patch("kanamemory.native_ui.refresh")):
            await _load_practice_header(app, 1, store, None)
        self.assertIn("9 题", app.subtitle_label.text)
        self.assertNotIn("7 项", app.subtitle_label.text)
