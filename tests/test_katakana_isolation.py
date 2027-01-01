"""Synthetic same-word checks for independent katakana scheduling."""
import json
import sys
import unittest
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.katakana_drill import practice
from kanamemory.katakana_drill.entry import _has_tasks
from kanamemory.katakana_drill.mainline import Mainline
from kanamemory.katakana_drill.runtime import Practice


NOW = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
CID = "word:synthetic"
ROW = dict(course_id=CID, sense_id="s", entry_id="e", reading_id="e/\u30a2",
           reading="\u30a2", mora=["\u30a2"], rule_ids=[],
           drills=[dict(axis="spelling", task_id="test", prompt="input")])


class Profile:
    def recent_course_events(self, limit, *, category):
        self.reads += 1
        return self.events


class MixedPracticeTests(unittest.TestCase):
    def setUp(self):
        self.lesson = dict(id=CID, revision="1", family="word", instruction_status="ready",
                           sense_id="s", reading="\u30a2")
        self.settings = {}
        self.store = store = Profile()
        store.get_setting = lambda key, default: deepcopy(self.settings.get(key, default))
        store.set_setting = self.settings.__setitem__
        store.study_day = lambda now: now.date()
        store.library_unavailable_ids = lambda: frozenset()
        store.is_content_available = lambda cid, now: True
        store.unavailable_content_ids = lambda now: frozenset()
        store.reads = 0
        store.events = []
        saved = dict(revision="1", content_json=json.dumps(self.lesson))
        store.queries = SimpleNamespace(
            learning_schema_present=lambda: True, queue_lesson=lambda cid: saved,
            course_suspensions=lambda cid: {"spelling": False},
            recent_course_events=store.recent_course_events)
        self.options = practice.Options()

    def open_drill(self):
        host = Mainline(self.store, {CID: "1"}, lookup=lambda cid: self.lesson, require_enrolled=True)
        self.bank = host.catalog([ROW], [], listening=True, now=NOW)
        return Practice(self.store, self.bank, clock=lambda: NOW)

    def test_mainline_first_answer_and_retraction_leave_mixed_plan_intact(self):
        drill = self.open_drill()
        expected = drill.plan(self.options)
        self.assertEqual([c.entry.course_id for c in expected], [CID])
        snapshot = dict(target_id=CID, id="q", revision="1", sense_id="s")
        event = dict(content_id=CID, question_id="q", snapshot_json=json.dumps(snapshot),
                     occurred_at_utc=NOW.isoformat(), role="primary", rating=3, outcome="correct", retracted=0)
        self.store.events = [event]
        self.assertTrue(_has_tasks(self.store, self.bank, {}))
        self.assertEqual(drill.plan(self.options), expected)
        event["retracted"] = 1
        self.assertEqual(drill.plan(self.options), expected)
        self.assertEqual(self.store.reads, 0)
        self.assertEqual(self.settings, {})

    def test_mainline_controls_do_not_interrupt_saved_answer(self):
        drill = self.open_drill()
        drill.begin(self.options)
        token = drill.current()["token"]
        self.store.is_content_available = lambda cid, now: False
        self.store.queries.course_suspensions = lambda cid: {"spelling": True}
        resumed = self.open_drill()
        self.assertEqual(resumed.current(), drill.current())
        self.assertTrue(resumed.played(token))
        self.assertEqual(resumed.answer(token, "\u30a2")["result"], "correct")
        self.assertIsNone(resumed.answer(token, "\u30a2"))
        self.assertEqual(len(resumed.observations()), 1)
        resumed.advance(token)
        saved = self.open_drill().load()
        self.assertEqual(saved["round"]["pos"], 1)
        self.assertEqual(next(iter(saved["progress"].values()))["attempts"], 1)
        self.assertEqual(set(self.settings), {practice.KEY})

    def test_unit_pause_is_separate_from_lesson_retirement(self):
        self.store.queries.course_suspensions = lambda cid: {"spelling": True}
        drill = self.open_drill()
        self.assertEqual(len(drill.plan(self.options)), 1)
        self.lesson["retired"] = True
        self.assertEqual(drill.plan(self.options), [])

    def test_local_exclusions_and_revision_pins_still_apply(self):
        drill = self.open_drill()
        self.assertEqual(drill.plan(self.options, exclude={CID}), [])
        self.assertEqual(len(drill.plan(self.options)), 1)
        self.lesson["revision"] = "2"
        self.assertEqual(drill.plan(self.options), [])
        self.assertEqual(self.settings, {})

    def test_unbound_cards_still_respect_library_removal(self):
        cards = self.open_drill().plan(self.options)
        drill = Practice(self.store, cards, clock=lambda: NOW)
        self.store.unavailable_content_ids = lambda now: frozenset({CID})
        self.assertEqual(drill.plan(self.options), cards)
        self.store.library_unavailable_ids = lambda: frozenset({CID})
        self.assertEqual(drill.plan(self.options), [])


if __name__ == "__main__":
    unittest.main()
