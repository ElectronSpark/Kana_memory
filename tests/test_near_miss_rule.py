"""Which typed kana answers are called a near miss: the length rule, on made-up words."""
import pytest

from kanamemory.answer_policy import near_miss, source


@pytest.mark.parametrize("target,typed,distance", [
    ("ぬ", "ね", None),
    ("ぬこ", "ぬか", None),            # 2 kana: never, whichever way the one kana differs
    ("ぬこ", "ぬ", None),
    ("ぬこ", "ぬこう", None),
    ("ヌコ", "ヌカ", None),
    ("ぬこた", "ぬこ", 1),             # 3 kana: distance 1
    ("ぬこた", "ぬ", None),
    ("ぬこたま", "ぬこた", 1),         # 4 kana: still distance 1 only
    ("ぬこたま", "ぬこ", None),
    ("ぬこたまり", "ぬこたま", 1),     # 5 kana: distance 1 or 2
    ("ぬこたまり", "ぬこた", 2),
    ("ぬこたまり", "ぬこ", None),
    ("ぬこた", "ヌコタ", None),        # the same kana in the other script is not a slip
])
def test_the_distance_allowed_follows_the_length_of_the_accepted_answer(target, typed, distance):
    found = near_miss.find(typed, [target])
    assert (found.distance if found else None) == distance


def test_a_short_answer_gets_no_hint_even_next_to_a_longer_accepted_answer():
    assert near_miss.find("ぬか", ["ぬこ", "ぬこたまり"]) is None
    assert near_miss.find("ぬこたま", ["ぬこ", "ぬこたまり"]).target == "ぬこたまり"


@pytest.mark.parametrize("target,typed,lines", [
    ("ぬこ", "ぬか", None),
    ("ぬこた", "ぬかた", ("「か」应为「こ」",)),
])
def test_the_result_page_shows_the_hint_only_from_three_kana(monkeypatch, target, typed, lines):
    monkeypatch.setattr(source, "question_row", lambda question: None)
    question = {"id": "q", "target_id": "word:test:made-up", "family": "word", "kind": "vocab_usage",
                "input_mode": "text", "prompt": "（　）", "answer": target, "accepted_answers": [target],
                "strict": False}
    found = source.shown_near_miss(question, typed)
    assert (found.lines if found else None) == lines
