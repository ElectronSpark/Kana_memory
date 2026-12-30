"""Exercise study progress with synthetic answers and a headless control adapter."""
import datetime
import json
import sys
import unittest
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import study_goal_ui
from kanamemory.number_drill import bank, ui
from kanamemory.study_goal import Goal


def control(text, callback=None, **kwargs):
    return SimpleNamespace(text=text, click=callback, **kwargs)


class PauseTests(unittest.TestCase):
    def labels(self, goal, seconds=None):
        original = deepcopy(goal)
        clicks = []
        controls = SimpleNamespace(label=control, button=control)
        with patch.object(study_goal_ui, "u", controls):
            rows = study_goal_ui.pause_rows(goal, seconds, clicks.append, clicks.append)
        self.assertEqual([c.text for c in rows[-2:]], ["继续本轮", "结束本轮"])
        self.assertTrue(rows[-1].primary)
        for c in rows[-2:]:
            c.click(c.text)
        self.assertEqual(clicks, ["继续本轮", "结束本轮"])
        self.assertEqual(goal, original)
        return [c.text for c in rows[:-2]]

    def test_pending_counts_by_lesson_and_ability(self):
        targets = frozenset({("a", "reading"), ("a", "spelling"), ("b", "reading")})
        goal = Goal(targets, new_cards=(targets, {("c", "reading")}), carried=(2, 4))
        for i in (1, 2, 3, 3):
            goal.complete(dict(id=str(i), target_id="a", ability="reading"), pending_step=True)
        rows = self.labels(goal, 60)
        self.assertIn("本轮已完成 2 / 5 项 · 累计作答 7 题", rows)
        self.assertIn("本轮新卡 3 张 · 下轮新增 1 张", rows)
        self.assertIn("本轮还剩 3 项 · 待回访 1 张", rows)
        self.assertIn("约 60 秒后自动继续。", rows)
        self.assertIn("读法：2 项", rows)
        self.assertIn("拼写：1 项", rows)
        self.assertNotIn("间隔", "".join(rows))
        goal.complete(dict(id="4", target_id="a", ability="spelling"), pending_step=True)
        self.assertIn("本轮还剩 3 项 · 待回访 2 张", self.labels(goal))
        goal.complete(dict(id="5", target_id="a", ability="reading"))
        goal.revisits.update({("a", "reading"), ("outside", "reading")})
        rows = self.labels(goal, 61)
        self.assertIn("本轮已完成 3 / 5 项 · 累计作答 9 题", rows)
        self.assertIn("本轮还剩 2 项 · 待回访 1 张", rows)
        self.assertIn("已保存进度，可以重新检查剩余题目。", rows)

    def test_empty_and_unclassified(self):
        self.assertIn("本轮还剩 0 项 · 待回访 0 张", self.labels(Goal(frozenset())))
        rows = self.labels(Goal(frozenset({("a", "extra"), ("b", None)})))
        self.assertIn("其他能力（extra）：1 项", rows)
        self.assertIn("未标记能力：1 项", rows)


MODE = sorted(bank.MODES)[0]


def count(unit, outcome="correct", n=1, cue="plain"):
    aid = "hint" if cue == "text" else "normal"
    return f"quantity|{unit}|whole|{cue}|{aid}|{MODE}|{outcome}", n


class Settings:
    def __init__(self):
        self.saved = "{}"
        self.writes = 0

    def study_day(self, now):
        return datetime.date(2026, 1, 1)

    def get_setting(self, key, default=None):
        return json.loads(self.saved).get(key, default)

    def set_setting(self, key, value, related=None):
        self.writes += 1
        self.saved = json.dumps({key: value, **(related or {})})


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.store = Settings()
        self.app = SimpleNamespace(store=self.store)
        self.drill = ui.NumberDrill(self.app, MODE)

    def test_independent_coverage(self):
        def coverage(*events):
            return ui.group_unit_coverage(bank.unit_results(dict(events)))

        self.assertEqual(coverage(count("piece", n=2))["objects"][:2], (1, 5))
        self.assertEqual(coverage(count("piece"), count("sheet"))["objects"][:2], (2, 5))
        self.assertEqual(coverage(count("piece", cue="audio"))["objects"][:2], (1, 5))
        for key, hit, miss in [("date", "calendar", "length"), ("days", "length", "calendar")]:
            results = coverage(count(key))
            self.assertEqual(results[hit][0], 1)
            self.assertEqual(results[miss][0], 0)
        all_done = coverage(*(count(unit, n=3) for unit in ui.UNITS))
        self.assertEqual(sum(row[1] for row in all_done.values()), len(ui.UNITS))
        for done, total, remaining in all_done.values():
            self.assertEqual(done, total)
            self.assertFalse(remaining)

    def test_detail_and_return_are_read_only(self):
        drill = self.drill
        drill.state["counts"] = dict([
            count("native"), count("piece", "unknown", 2), count("sheet", "wrong", 2),
            count("volume", cue="text"), count("machine", "wrong", cue="text"),
        ])
        original = deepcopy(drill.state)

        def capture(page, *widgets, **opts):
            self.rows = list(widgets)
            self.back = opts.get("on_back")

        drill.screen = capture
        with patch.multiple(ui, u=SimpleNamespace(label=control), button=control, pinned=lambda c: c):
            drill.records("age")
            summary = [w.text for w in self.rows]
            for group in ui.GROUPS.values():
                pos = next(i for i, text in enumerate(summary) if text.startswith(group + "　答对 "))
                self.rows[pos + 1].click()
                details = [w.text for w in self.rows]
                self.assertTrue(details[1].startswith(group + "　独立答对过 "))
                if group == ui.GROUPS["objects"]:
                    self.assertIn("1/5", details[1])
                    self.assertEqual(details[2:-1], [
                        "個（个数）　只查看", "枚（薄片）　独答全错",
                        "冊（书册）　无独答及查看记录", "台（机器）　无独答及查看记录",
                    ])
                self.back()
                self.assertEqual([w.text for w in self.rows], summary)
                self.rows[pos + 1].click()
                self.rows[-1].click()
                self.assertEqual([w.text for w in self.rows], summary)
            for action, expected in [("只查看未作答", "查看 2 次"), ("易错单位", "错 2 次")]:
                next(w for w in self.rows if w.text.startswith(action)).click()
                self.assertTrue(any(expected in w.text for w in self.rows))
                self.back()
        self.assertEqual(drill.state, original)
        self.assertEqual(self.store.writes, 0)

    def test_first_correct_survives_reload_with_errors_and_partial_round(self):
        drill = self.drill
        options = bank.Options(groups=("objects",), direction="read", count=5)
        cards = list(drill.bank.cards(options))
        first = next(c for c in cards if c.rule == "piece" and c.prompt == "1個")
        selected = [first] + [c for c in cards if c.rule == "sheet"][:4]
        drill.state["counts"] = dict([count("piece", "wrong", 2)])
        drill.state["options"] = asdict(options)
        drill.state = ui.session.start(drill.state, selected, MODE, options)
        drill.index = drill.bank.resume_index(drill.state["round"])
        result = ui.session.submit(drill.state, drill.index, "いっこ")
        self.assertTrue(drill.save(result))
        loaded = ui.NumberDrill(self.app, MODE)
        self.assertEqual(loaded.state["round"]["results"], ["correct"])
        self.assertEqual(loaded.state, json.loads(json.dumps(result)))
        units = bank.unit_results(loaded.state["counts"])
        self.assertEqual(units["piece"], [1, 3, 0])
        self.assertEqual(ui.group_unit_coverage(units)["objects"][:2], (1, 5))
        self.assertEqual(self.store.writes, 1)


if __name__ == "__main__":
    unittest.main()
