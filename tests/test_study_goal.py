import unittest

from kanamemory.question_presentation import typed_gap_parts
from kanamemory.spelling_display import correction_credit
from kanamemory.study_goal import Goal, displayed_choices, reading_recall


class StudyGoalTests(unittest.TestCase):
    def test_finish_once_per_initial_unit(self):
        goal = Goal(frozenset({("a", "use"), ("a", "reading")}))
        for key in ("1", "1", "2"):
            goal.complete(dict(id=key, target_id="a", ability="use"))
        goal.complete(dict(id="3", target_id="b", ability="reading"))
        self.assertFalse(goal.done)
        self.assertEqual(goal.caption(), "本轮已完成 1 / 2 项 · 回访等 2 题")
        goal.complete(dict(id="4", target_id="a", ability="reading"))
        self.assertTrue(goal.done)

    def test_alternation_stays_in_tier(self):
        rows = [dict(question_id=i, content_id=i, ability="use", result_json=None, instruction_ready=1,
                     review_count=2, draft_json="{}") for i in range(3)]
        goal = Goal(frozenset((i, "use") for i in range(3)), {0: "text", 1: "choice"}, streak=3, last="text")
        self.assertEqual(list(goal.order(rows, lambda r: 3)), [rows[1], rows[0], rows[2]])
        self.assertEqual(list(goal.order(rows, lambda r: r["content_id"])), rows)
        rows[0]["draft_json"] = '{"presented":true}'
        self.assertEqual(list(goal.order(rows, lambda r: 3)), rows)

    def test_first_checks_can_mix_but_not_displace_corrections(self):
        goal = Goal(frozenset({("a", "use"), ("b", "use")}), seen={"1", "2"})
        rows = [dict(question_id=c, content_id=c, ability="use", result_json=None, instruction_ready=1,
                     review_count=count, draft_json="{}") for c, count in (("a", 3), ("b", 0))]
        goal.first_units = {("b", "use"): "new"}
        self.assertEqual(goal.first_checks(), ("new",))
        goal.recent.append("b")
        self.assertEqual(goal.first_checks(), ())
        self.assertEqual(list(goal.order(rows, lambda r: 2 if r["review_count"] else 4)), rows)

    def test_choice_display_only(self):
        q = dict(kind="vocab_audio_meaning", choices=list("abcd"))
        self.assertEqual(displayed_choices(q, 1), list("bcda"))
        self.assertEqual(q["choices"], list("abcd"))
        self.assertEqual(displayed_choices(dict(q, task="选项A"), 1), list("abcd"))

    def test_independent_evidence(self):
        from kanamemory.learning_practice_policy import stable_evidence
        ok = dict(role="primary", scheduled=True, outcome="correct", rating=3)
        self.assertTrue(stable_evidence([ok, ok]))
        for weak in (dict(assisted=True), dict(rating=2), dict(reading_uncertain=True), dict(retracted=True)):
            self.assertFalse(stable_evidence([ok, dict(ok, **weak)]))

    def test_credit(self):
        q = {"prompt": "誰が来ましたか。"}
        self.assertIn("用对", correction_credit(q, "せんせいがきました", "せんせいがきましか"))
        self.assertIsNone(correction_credit(q, "せんせいがきました", "せんせいはきましか"))
        self.assertIn("n'", correction_credit({}, "おにいさんおはよう", "おにいさんのはよう"))
        self.assertTrue(reading_recall(dict(kind="vocab_recall", practice=dict(task_family="kana_reading_recall"))))

    def test_gap_contract(self):
        q = dict(kind="vocab_usage", input_mode="text", prompt="田中さんは（　）か。", task="做（礼貌非过去，用假名）",
                 practice=dict(target_spans=[dict(start=5, end=8, quote="（　）")]))
        self.assertEqual(typed_gap_parts(q), ("田中さんは", "（　）", "か。"))
        self.assertIsNone(typed_gap_parts(dict(q, task="用假名重写整句")))
        self.assertIsNone(typed_gap_parts(dict(q, prompt="（　）さんは（　）か。")))
