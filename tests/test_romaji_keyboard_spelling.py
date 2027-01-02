"""Common keyboard spellings of the same kana must reach the learner's answer."""
import pytest

from kanamemory.romaji_input import InlineKana, convert_romaji

# (what is typed, hiragana, katakana): the short spelling and the textbook spelling of each kana.
SPELLINGS = [
    ("si", "し", "シ"), ("shi", "し", "シ"), ("ti", "ち", "チ"), ("chi", "ち", "チ"),
    ("tu", "つ", "ツ"), ("tsu", "つ", "ツ"), ("hu", "ふ", "フ"), ("fu", "ふ", "フ"),
    ("zi", "じ", "ジ"), ("ji", "じ", "ジ"), ("di", "ぢ", "ヂ"), ("du", "づ", "ヅ"),
    ("sya", "しゃ", "シャ"), ("sha", "しゃ", "シャ"), ("tya", "ちゃ", "チャ"), ("jya", "じゃ", "ジャ"),
    ("zya", "じゃ", "ジャ"), ("zyu", "じゅ", "ジュ"), ("zyo", "じょ", "ジョ"),
    ("zyama", "じゃま", "ジャマ"), ("kazzyo", "かっじょ", "カッジョ"),
    ("sushi", "すし", "スシ"), ("susi", "すし", "スシ"), ("assi", "あっし", "アッシ"),
]


@pytest.mark.parametrize("typed,hiragana,katakana", SPELLINGS)
def test_keyboard_spelling_becomes_the_kana(typed, hiragana, katakana):
    for script, expected in (("hiragana", hiragana), ("katakana", katakana)):
        assert convert_romaji(typed, script=script) == {"text": expected, "pending": "", "complete": True}
        assert InlineKana(typed, script).text == expected


def test_si_appears_while_typing_letter_by_letter():
    field = InlineKana("", "hiragana")
    shown = []
    for letter in "sisi":
        edited = field.text + letter
        field.update(edited, len(edited), "hiragana")
        shown.append(field.text)
    assert shown == ["s", "し", "しs", "しし"]


@pytest.mark.parametrize("script,shown", [
    ("hiragana", ["z", "zy", "じゃ", "じゃz", "じゃzy", "じゃじゅ", "じゃじゅz", "じゃじゅzy", "じゃじゅじょ"]),
    ("katakana", ["z", "zy", "ジャ", "ジャz", "ジャzy", "ジャジュ", "ジャジュz", "ジャジュzy", "ジャジュジョ"]),
])
def test_zy_spellings_appear_while_typing_letter_by_letter(script, shown):
    field = InlineKana("", script)
    for letter, expected in zip("zyazyuzyo", shown, strict=True):
        edited = field.text + letter
        field.update(edited, len(edited), script)
        assert field.text == expected
        assert not list(field.errors())
