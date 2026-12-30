"""Synthetic grammar recommendations over a previously taught word."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory import material_review
from kanamemory.arrangement.settings import GRAMMAR_FIRST_KEY
from kanamemory.study_path import CORE_ROUTE_ID, StudyPathService


class GrammarBackgroundTests(unittest.TestCase):
    def setUp(self):
        paths = self.paths = StudyPathService.__new__(StudyPathService)
        self.settings = {GRAMMAR_FIRST_KEY: True}
        paths.store = SimpleNamespace(get_setting=self.settings.get)
        paths._route_key = lambda rid: CORE_ROUTE_ID
        paths.active_route_id = lambda: CORE_ROUTE_ID
        paths._route_catalogue = {}
        paths.unavailable_ids = set()
        self.saved = dict(id="word:w", family="word", revision="v1", meaning="first",
                          reading="r", title="W", stage="done", abilities=["understanding", "reading"],
                          enrolled_abilities=["understanding", "reading"])
        self.current = dict(self.saved)
        paths._base_items = {"word:w": self.current}
        paths.items = {"word:w": self.saved, "grammar:g": dict(id="grammar:g", family="grammar")}
        paths.learning_entries = {"word:w": "w"}
        paths.entries = {"w": dict(id="w", title="W")}
        queries = SimpleNamespace(instruction_ready_ids=lambda: {"word:w"}, course_ids=lambda: ["word:w"],
                                  word_background_answers=lambda ids: {cid: self.saved["abilities"] for cid in ids})
        paths.learning = SimpleNamespace(queries=queries, get_item=lambda cid: self.saved)
        paths.preview_entries = lambda ids: dict(entry_ids=ids)
        entry = dict(id="g", content_id="grammar:g", state="new", kind="learning", family="grammar", title="G")
        section = dict(id="s", new_count=1, line="grammar", entries=[entry])
        self.overview = dict(next_section=section, stages=[dict(units=[dict(sections=[section])])])
        self.direct = 2
        for name, value in (
            ("learning_dependencies.independent_ready_ids", lambda *_: set()),
            ("learning_dependencies.prerequisite_status", lambda *a, **kw: dict(ready=True, dependencies=[])),
            ("material_review.reviewed_item", lambda item: item),
            ("learning_questions._practice_binding", lambda item: self.binding),
            ("learning_questions.practice_templates", lambda item: ()),
            ("learning_questions.variant_template", lambda item, kind, variant, templates: variant),
            ("learning_questions.template_requires", lambda item, kind, raw: {"word:w"} if raw == 0 else set()),
            ("learning_practice_policy.practice_candidates", self.candidates),
        ):
            self.enterContext(patch("kanamemory." + name, value))
        self.binding = None

    def candidates(self, item, kinds, *, known_background_ids, admit, **kwargs):
        for i in range(self.direct + 1):
            row = dict(kind=kinds[0], fingerprint=str(i), variant=i, input_mode="choice",
                       relaxed=int(i == 0 and "word:w" not in known_background_ids))
            if admit(row, i):
                yield row

    def recommend(self):
        return self.paths.recommend_new(self.overview, kinds=lambda: ["grammar_meaning"])

    def test_round_trip_and_reviewed_revision_reuse_both_abilities(self):
        self.assertEqual(self.recommend().background.both, 1)
        self.settings[GRAMMAR_FIRST_KEY] = False
        self.assertIsNone(self.recommend())
        self.settings[GRAMMAR_FIRST_KEY] = True
        self.assertEqual(self.recommend().background.both, 1)
        self.current.update(revision="v2")
        key = material_review.item_fingerprint(self.saved)
        self.binding = dict(item_revision="v2", history={key: dict(item_revision="v1", item_fingerprint=key)})
        self.assertEqual(self.recommend().background.both, 1)

    def test_reviewed_revision_cannot_credit_word_missing_new_ability(self):
        self.saved.update(abilities=["understanding"], enrolled_abilities=["understanding"])
        self.current.update(revision="v2")
        key = material_review.item_fingerprint(self.saved)
        self.binding = dict(item_revision="v2", history={key: dict(item_revision="v1", item_fingerprint=key)})
        self.assertIsNone(self.recommend())
        self.direct = 3
        result = self.recommend()
        self.assertEqual(result.ready_questions, 3)
        self.assertIsNone(result.background)
        self.assertFalse(result.pending_words or result.optional_words or result.review_words)
        self.paths.learning.queries.instruction_ready_ids = lambda: set()
        self.assertFalse(self.recommend().pending_words)

    def test_changed_sense_cannot_unlock_or_be_offered_as_old_word(self):
        self.current.update(revision="v2", meaning="second")
        self.assertIsNone(self.recommend())
        self.direct = 3
        result = self.recommend()
        self.assertEqual(result.ready_questions, 3)
        self.assertIsNone(result.background)
        self.assertFalse(result.pending_words or result.optional_words)

    def test_same_revision_cannot_credit_removed_reading(self):
        self.current.update(abilities=["understanding"])
        self.assertIsNone(self.recommend())
        self.direct = 3
        result = self.recommend()
        self.assertEqual(result.ready_questions, 3)
        self.assertIsNone(result.background)
        self.assertFalse(result.pending_words or result.optional_words)

    def test_same_revision_ability_order_does_not_affect_credit(self):
        self.current.update(abilities=["reading", "understanding"])
        self.assertEqual(self.recommend().background.both, 1)

    def test_meaning_does_not_cover_reading(self):
        self.paths.learning.queries.word_background_answers = lambda ids: {cid: {"understanding"} for cid in ids}
        result = self.recommend()
        self.assertEqual((result.background.meaning, result.background.reading, result.background.both), (1, 0, 0))
        self.assertEqual(result.review_words[0].missing, ("读音",))

    def test_only_compatible_pending_word_can_add_a_question(self):
        self.direct = 3
        self.paths.learning.queries.instruction_ready_ids = lambda: set()
        result = self.recommend()
        self.assertEqual([word.entry_id for word in result.pending_words], ["w"])
        self.current.update(reading="other")
        self.assertFalse(self.recommend().pending_words)
        self.current.update(reading="r", revision="v2")
        self.assertFalse(self.recommend().pending_words)
