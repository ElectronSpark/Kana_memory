"""Regression cases from the nine-screen walkthrough, using synthetic evidence."""
from random import Random

import pytest

from kanamemory.free_drill import bank as mixed
from kanamemory.verb_drill import contrast, insights, lesson_ui, mastery, route, session
from kanamemory.verb_drill.bank import Bank, Options
from kanamemory.verb_drill.forms import LABELS, Verb


def test_contact_is_not_an_impossible_goal():
    rules = {"verb|masu|base|shared|audio": mastery.Evidence(attempts=1, helped=1),
             "verb|masu|base|つ|audio": mastery.Evidence(errors=1, attempts=2),
             "verb|masu|base|く|text": mastery.Evidence(proof_day=3, independent=1, attempts=1),
             "verb|base|te|むぶぬ|text": mastery.Evidence(errors=1, attempts=3)}
    plan = mastery.Plan(mastery.empty(), "verb", 4)
    plan.rules = rules
    rows = list(insights.records(plan, route.Step("verb", "base")))
    assert len(rows) == 3 and insights.counts(rows) == (1, 2, 1)
    assert insights.focus(rows, 4).caption == "五段 · ～ちます → ～つ"
    assert insights.focus([rows[0]], 4) is None
    assert set(lesson_ui.RULES) == set(LABELS)


def test_reflection_needs_a_different_word_and_evidence():
    bank = Bank((Verb("待つ", "まつ", "godan"), Verb("持つ", "もつ", "godan")))
    a, b = list(bank.cards(Options(sources=("masu",), targets=("base",), blank="whole")))
    assert insights.reflection([(a, "wrong"), (a, "correct")], "verb", {1: True}) is None
    rows = [(a, "wrong"), (b, "correct")]
    assert insights.reflection(rows, "verb", {1: False}) is None
    assert "独立答对" in insights.reflection(rows, "verb", {1: True})[0]
    assert "同一条" in insights.reflection([(a, "wrong"), (b, "unknown")], "verb", {})[0]


@pytest.mark.parametrize("wrong,answer,expected", [
    ("きた", "きった", "少写"), ("きった", "きた", "多写"),
    ("よんて", "よんで", "浊点"), ("よみない", "よまない", "あ段"),
    ("やる", "まつ", "再听一次"),
])
def test_reason(wrong, answer, expected):
    assert expected in contrast.reason(wrong, answer, "再听一次")


def test_capacity_counts_variants_only_once(monkeypatch):
    b = Bank((Verb("読む", "よむ", "godan"), Verb("持つ", "もつ", "godan")))
    cards = list(b.cards(Options(medium="mixed", targets=("te",), blank="whole")))
    monkeypatch.setattr(mixed, "stream", lambda section, options: iter(cards * 40))
    opts = mixed.Options(("verb",), count=100)
    capacity = mixed.capacity(opts, {})
    rng = Random(4)
    actual = mixed.balanced(mixed.Bank().candidates(opts, rng), opts.count, rng)
    assert capacity == len(actual) == len(set(map(session.signature, actual))) == 2


@pytest.mark.parametrize("item,start,roman", [
    (Verb("する", "する", "suru"), 0, 0),
    (Verb("食べる", "たべる", "ichidan"), 2, 4),
    (Verb("来る", "くる", "kuru"), 0, 0),
])
def test_ending_marks_follow_morphology(item, start, roman):
    from kanamemory.verb_drill.forms import inflect
    from kanamemory.romanization import romanize_kana
    forms = [inflect(item, key) for key in ("masu", "base")]
    for f, kana_marks, letter_marks in zip(forms, contrast.tail_marks(forms), contrast.tail_marks(forms, True)):
        assert kana_marks[0][:2] == [start, len(f.written)]
        assert letter_marks[0][:2] == [roman, len(romanize_kana(f.kana))]
