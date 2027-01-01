"""Synthetic source and review databases only."""
import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.content import ContentRepository
from kanamemory.lexical_review import LexicalReview, fingerprint, word_fingerprint


class ReviewFallbackTests(unittest.TestCase):
    def setUp(self):
        self.repo = ContentRepository.__new__(ContentRepository)
        source = self.repo._db = sqlite3.connect(":memory:")
        self.addCleanup(source.close)
        source.row_factory = sqlite3.Row
        source.executescript("""
            CREATE TABLE example(id, text, payload);
            CREATE TABLE word_example(word_id, example_id, sense_id);
            CREATE TABLE word(id, payload);
            CREATE TABLE word_collection(word_id, collection);
            INSERT INTO word VALUES ('a','{}'), ('b','{}');
            INSERT INTO example VALUES ('00','current','{}');
            INSERT INTO word_example VALUES ('a','00','sa'), ('b','00','sb');
        """)
        review = self.repo.lexical_review = LexicalReview.__new__(LexicalReview)
        review.source_db = source
        review._valid = {}
        review._valid_words = {}
        db = review.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE review(id, state, fingerprint, payload);
            CREATE TABLE association(example_id, entry_id, status);
            CREATE TABLE reviewed_word(id, fingerprint);
            INSERT INTO association VALUES ('00','a','rejected'), ('00','b','confirmed');
        """)
        db.execute("INSERT INTO reviewed_word VALUES ('b',?)", (word_fingerprint({}),))
        decision = dict(id="00", text="approved", state="confirmed",
                        chinese_translation={"text": "translation"}, associations=[
                            dict(entry_id="a", status="rejected", active=False, sense_ids=["sa"]),
                            dict(entry_id="b", status="confirmed", active=True, sense_ids=["sb"])])
        db.execute("INSERT INTO review VALUES ('00','confirmed',?,?)",
                   (fingerprint("00", "old", {}), json.dumps(decision)))

    def test_stale_review_does_not_fill_word_slots(self):
        for n in range(1, 13):
            key = f"{n:02}"
            self.repo._db.execute("INSERT INTO example VALUES (?,?,'{}')", (key, key))
            self.repo._db.execute("INSERT INTO word_example VALUES ('a',?,'sa')", (key,))
        expected = [f"{n:02}" for n in range(1, 13)]
        self.assertEqual([e["id"] for e in self.repo.get_word("a")["examples"]], expected[:10])
        self.assertEqual([e["id"] for e in self.repo.word_examples("a", 20)], expected)
        self.assertEqual(self.repo.get_example("01")["text"], "01")

    def test_stale_single(self):
        self.assertIsNone(self.repo.get_example("00"))

    def test_matching_review_preserves_other_word(self):
        self.repo._db.execute("UPDATE example SET text='old'")
        self.assertEqual(self.repo.word_examples("a"), [])
        row, = self.repo.word_examples("b")
        self.assertEqual(row["matched_sense_ids"], ["sb"])
        self.assertEqual(row["chinese_translation"], "translation")
        self.assertEqual(self.repo.get_example("00")["text"], "approved")
        self.assertEqual(self.effective_links(), [("b", "sb")])

    def effective_links(self):
        return [(row["word_id"], row["sense_id"]) for row in self.repo.example_links("00")
                if row["active"] is not False and row.get("status") != "rejected"]

    def test_stale_reverse_links_after_reopen(self):
        saved = self.repo._db.serialize()
        for attempt in range(2):
            with self.subTest(attempt=attempt):
                self.assertEqual(self.effective_links(), [])
                self.assertEqual(self.repo.word_examples("a"), [])
                self.assertIsNone(self.repo.get_example("00"))
                self.assertEqual(len(self.repo.example_links("00")), 2)
            if not attempt:
                self.doCleanups()
                self.setUp()
                self.repo._db.deserialize(saved)
