"""Exercise the offline form banks and their mixed-round wrappers, without a profile."""
from itertools import permutations
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "src"))
from kanamemory.free_drill import bank as mixed, extensions
from kanamemory.number_drill import bank as numbers
from kanamemory.predicate_drill import bank as predicates
from kanamemory.predicate_drill.forms import Term
from kanamemory.verb_drill import bank as verbs, lexicon
from kanamemory.verb_drill.cue import target_label, visible_category


class FormsCueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        words = "読む 食べる ある 飲む する 来る 行く 話す 待つ 泳ぐ 死ぬ 飛ぶ 買う 帰る 書く".split()
        cls.bank = verbs.Bank(v for v in lexicon.paradigms() if v.word in words)

    def check_cue(self, section, card):
        text = target_label(card)
        self.assertIsInstance(text, str, card.key)
        self.assertTrue(text.strip(), card.key)
        wrapped = mixed.Ticket(section, card)
        self.assertEqual(target_label(wrapped), text, card.key)
        self.assertEqual(visible_category(wrapped), visible_category(card), card.key)
        self.assertNotRegex(text, r"→|->|形|动词|一段|五段|特殊|[a-zA-Z]", card.key)
        for slot in card.slots:
            self.assertNotIn(slot, text, card.key)
        return text

    def test_only_requested_form_follows_the_source(self):
        for script in verbs.SCRIPTS:
            opts = verbs.Options(script=script, blank="whole", hints=True,
                                 targets=("masu", "te", "nai", "ba"))
            cards = {(c.item.word, c.target): c for c in self.bank.cards(opts)}
            # かえる has competing readings in kana-only practice.
            if script != "kana":
                self.assertEqual("ます", self.check_cue("verb", cards["帰る", "masu"]))
            for word, target, expected in (
                ("食べる", "masu", "ます"),
                ("読む", "te", "て"),
                ("書く", "nai", "ない"),
                ("待つ", "ba", "ば"),
            ):
                with self.subTest(script=script, word=word, target=target):
                    card = cards[word, target]
                    self.assertEqual(expected, self.check_cue("verb", card))
                    self.assertFalse(visible_category(card))
                    if script != "kana":
                        self.assertEqual(card.prompt, word)
        opts = verbs.Options(sources=("masu",), targets=("base",), blank="whole")
        reverse = list(self.bank.cards(opts))
        self.assertIn("書きます", {c.prompt for c in reverse})
        for card in reverse:
            self.assertEqual("辞书", self.check_cue("verb", card))

    def test_category_visibility_without_an_item(self):
        for hint, expected in (("", False), ("一段", False), ("五段", False),
                               ("特殊", False), ("名词", True), ("な形容词", True)):
            card = SimpleNamespace(hint=hint)
            self.assertIs(visible_category(card), expected)
            self.assertIs(visible_category(mixed.Ticket("adjective", card)), expected)
        self.assertFalse(visible_category(SimpleNamespace()))

    def test_all_verb_directions_and_fill_modes(self):
        forms = tuple(verbs.LABELS)
        directions = set()
        for blank in verbs.FILL_MODES:
            opts = verbs.Options(sources=forms, targets=forms, blank=blank, hints=True)
            cards = list(self.bank.cards(opts))
            self.assertTrue(cards, blank)
            for card in cards:
                directions.add((card.source, card.target))
                self.check_cue("verb", card)
        self.assertEqual(directions, set(permutations(forms, 2)))

    def test_head_and_audio_do_not_disclose_the_verb(self):
        for opts in (verbs.Options(cue="head", targets=("masu",), blank="whole"),
                     verbs.Options(medium="audio", targets=("masu",), blank="whole")):
            cards = list(self.bank.cards(opts))
            self.assertIn("読む", {c.item.word for c in cards})
            for card in cards:
                text = self.check_cue("verb", card)
                self.assertEqual(text, "ます")
                self.assertNotIn(card.item.word, text)
                self.assertNotIn(card.item.kana, text)

    def test_irregular_negative_does_not_print_the_answer(self):
        opts = verbs.Options(medium="mixed", blank="whole", targets=("nai", "nakatta"))
        cards = [c for c in self.bank.cards(opts) if c.item.word == "ある"]
        self.assertEqual({c.target for c in cards}, {"nai", "nakatta"})
        for card in cards:
            text = self.check_cue("verb", card)
            self.assertIn(card.label, text)
            self.assertNotIn(card.answer, text)
            self.assertNotIn(card.target, text.lower())

    def test_predicate_labels_hints_and_ambiguous_roles(self):
        opts = predicates.Options(groups=("i", "na", "n"), targets=tuple(predicates.LABELS),
                                  hints=True, medium="mixed")
        bank = predicates.Bank(predicates.TERMS)
        targets = set()
        labels = {}
        for card in bank.cards(opts):
            section = "noun" if card.item.group == "n" else "adjective"
            text = self.check_cue(section, card)
            self.assertTrue(visible_category(card))
            self.assertEqual(labels.setdefault(text, card.target), card.target, card.key)
            targets.add(card.target)
        self.assertEqual(targets, set(predicates.LABELS))

        # Same visible prompt. Only distinguishing tasks may disclose the role.
        dual = predicates.Bank([Term("元気", "げんき", g) for g in ("na", "n")])
        opts = predicates.Options(groups=("na", "n"), targets=("before", "neg"))
        cards = list(dual.cards(opts))
        self.assertEqual({c.hint for c in cards if c.target == "before"}, {"な形容词", "名词"})
        self.assertEqual({target_label(c) for c in cards if c.target == "before"},
                         {"名词前·基本·な类", "名词前·基本·名词"})
        for card in cards:
            section = "noun" if card.item.group == "n" else "adjective"
            text = self.check_cue(section, card)
            if card.target == "neg":
                self.assertTrue(card.shared)
                self.assertFalse(visible_category(card))
                self.assertEqual(text, "普通否定")
        self.assertTrue(any(c.target == "neg" for c in cards))

    def test_partial_predicates_never_print_the_missing_ending_or_connector(self):
        bank = predicates.Bank(predicates.TERMS)
        for blank in ("tail", "change"):
            opts = predicates.Options(groups=("i", "na", "n"), targets=tuple(predicates.LABELS),
                                      blank=blank, hints=True, medium="mixed")
            seen = {}
            for card in bank.cards(opts):
                section = "noun" if card.item.group == "n" else "adjective"
                text = self.check_cue(section, card)
                self.assertEqual(seen.setdefault(text, card.target), card.target, card.key)
            self.assertIn("temo", seen.values())

    def test_bidirectional_drills_preserve_distinct_requests(self):
        for section, module in mixed.PAIRED.items():
            opts = module.Options(medium="mixed")
            cues = {}
            for card in module.Bank().cards(opts):
                text = self.check_cue(section, card)
                cues.setdefault(card.source, set()).add(text)
                if section == "compound" and card.source == "restore":
                    self.assertIn("前项" if card.side == "left" else "后项", text)
                if section == "honorific":
                    self.assertIn(card.label.split(" → ")[0].split(" · ")[0], text)
                    self.assertTrue(text.endswith(("普通体", "ます系", "です系")))
                if section == "auxiliary" and card.source == "split":
                    self.assertEqual(text, "原词＋变化")
            self.assertEqual(set(cues), set(opts.directions) - {"mixed"}, section)
            for a, b in permutations(cues, 2):
                self.assertTrue(cues[a].isdisjoint(cues[b]), (section, a, b))

    def test_extension_targets_and_reverse_cards(self):
        targets = set()
        for section in ("verb", "adjective", "noun"):
            cards = (extensions.cards("mixed", complete=True) if section == "verb" else
                     extensions.formal_cards(section, "mixed", complete=True))
            directions = set()
            for card in cards:
                text = self.check_cue(section, card)
                if card.source == "restore":
                    self.assertIn("辞书" if section == "verb" else "词条", text)
                if card.hint:
                    self.assertFalse(visible_category(card))
                directions.add((card.source, card.script))
                targets.add(card.target)
            self.assertEqual(directions, {(d, s) for d in ("convert", "restore")
                                          for s in ("audio", "ruby")})
        self.assertEqual(targets, set(extensions.LABELS))

    def test_reverse_same_prompt_with_different_accepted_bases_is_distinct(self):
        cards = [c for c in mixed.topic_cards("verb", "mixed", complete=True)
                 if c.given.kana == "しんじます" and c.source in ("masu", "restore")]
        for script in ("ruby", "audio"):
            labels = {target_label(c): set(c.slots) for c in cards if c.script == script}
            self.assertEqual(labels, {"辞书": {"しんじる"}, "辞书·任一": {"しんじる", "しんずる"}})

    def test_number_prompts_keep_unit_and_direction_without_answer(self):
        seen = set()
        for card in numbers.Bank().cards(numbers.Options()):
            text = self.check_cue("number", card)
            seen.add((card.rule, card.script))
            if card.script == "audio":
                self.assertIn("时和分" if card.rule == "time" else "数字", text)
                self.assertNotIn(card.answer, text)
            else:
                self.assertIn("假名", text)
        self.assertEqual(seen, {(unit, s) for unit in numbers.UNITS for s in ("audio", "plain")})
