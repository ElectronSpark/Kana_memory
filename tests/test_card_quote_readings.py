"""Readings for the Japanese inside 「」 of teaching cards: the pure insertion rule and the card pages.

Original made-up content only: no course text is read (design 02, teaching cards; card_quote_readings).
"""
import json
from types import SimpleNamespace

import pytest

from kanamemory import card_quote_readings as cards
from kanamemory import card_reading_options
from kanamemory import content_pack
from kanamemory import ui_components as component_ui
from kanamemory.question_readings import hides_card_reading
from kanamemory.structured_lesson_ui import block_widget, original_notes, teaching_block
from support.fake_ui import descendants

GAKKOU_WORD, IKU_WORD = ["学校", "がっこう"], ["行く", "いく"]
GAKKOU = {"学校へ行く": [[0, 2, "がっこう", "course", GAKKOU_WORD], [3, 4, "い", "course", IKU_WORD]]}


def test_optional_teaching_words_use_exact_senses_and_public_japanese_nodes(monkeypatch):
    from kanamemory import learning_content, question_readings
    from kanamemory.question_support import grammar_quote_words

    item = dict(id="grammar:destination")
    fields = [("focus", "例「学校へ行く」")]
    words = {tuple(GAKKOU_WORD): {"place"}, tuple(IKU_WORD): {"go"}}
    entries = {"place": dict(id="place", title="学校", family="word", reading="がっこう", meaning="学校"),
               "go": dict(id="go", title="行く", family="word", reading="いく", meaning="去")}
    monkeypatch.setattr(question_readings, "course_words", lambda: words)
    monkeypatch.setattr(cards, "quotes_for", lambda *_: GAKKOU)
    monkeypatch.setattr(learning_content, "get_learning_item", entries.get)
    def missing(ids):
        return {cid: {"reading"} for cid in ids}

    school, go = ("学校", "がっこう", "学校"), ("行く", "いく", "去")
    assert grammar_quote_words(item, fields, set()) == (school, go)
    assert grammar_quote_words(item, fields, {"place"}) == (go,)
    assert grammar_quote_words(item, fields, {"place"}, word_answers=missing) == (school, go)
    assert grammar_quote_words(item, fields, {"place"}, word_answers=missing, limit=1) == (go,)
    assert not grammar_quote_words(item, fields, {"place", "go"},
                                   word_answers=lambda ids: {cid: {"reading", "understanding"} for cid in ids})
    diagram = dict(nodes=[dict(text="学校", text_role="ui"), dict(text="行く", text_role="study")])
    assert grammar_quote_words(item, fields, set(), diagram=diagram) == (go,)
    assert not grammar_quote_words(item, fields, set(), diagram={"nodes": [dict(text="学校へ", text_role="study")]})
    words[("行く", "ゆく")] = {"alt"}
    assert not grammar_quote_words(item, fields, set(), diagram=diagram)
    assert not grammar_quote_words(dict(item, personal_revision=1), fields, set())
    assert not grammar_quote_words(dict(item, ai_generated=True), fields, set())
    assert not grammar_quote_words(item, [("focus", "学校へ行く")], set())
    words[tuple(GAKKOU_WORD)].add("other")
    entries["go"]["reading"] = "ゆく"
    assert not grammar_quote_words(item, fields, set())


def test_each_annotated_kanji_part_gets_its_reading_inside_the_quotation():
    text = "「学校へ行く」表示去学校。"
    assert cards.insert_readings(text, GAKKOU) == "「学校（がっこう）へ行（い）く」表示去学校。"


def test_a_text_without_data_or_without_a_quotation_is_unchanged():
    text = "「学校へ行く」表示去学校。"
    assert cards.insert_readings(text, None) == text
    assert cards.insert_readings(text, {}) == text
    assert cards.insert_readings("学校的意思", GAKKOU) == "学校的意思"
    assert cards.insert_readings(text, {"学校で": [[0, 2, "がっこう", "course", None]]}) == text  # another quotation


def test_a_quotation_all_in_kana_is_never_touched():
    data = {"いく": [[0, 2, "いく", "course", None]]}
    assert cards.insert_readings("「いく」", data) == "「いく」"


def test_a_reading_the_text_already_gives_is_not_doubled():
    data = {"学校（がっこう）へ行く": [[0, 2, "がっこう", "course", None], [9, 10, "い", "course", None]]}
    assert cards.insert_readings("「学校（がっこう）へ行く」", data) == "「学校（がっこう）へ行（い）く」"
    after = {"学校": [[0, 2, "がっこう", "course", None]]}
    assert cards.insert_readings("「学校」（がっこう）", after) == "「学校」（がっこう）"
    assert cards.insert_readings("「学校」(がっこう)", after) == "「学校」(がっこう)"
    tail = {"来る → 来よう（こよう）": [[0, 1, "く", "course", None], [5, 6, "こ", "course", None]]}
    assert cards.insert_readings("「来る → 来よう（こよう）」", tail) == "「来（く）る → 来よう（こよう）」"


def test_a_written_compound_reading_covers_only_its_own_prefixes():
    first = "入院患者（にゅういんかんじゃ）"
    second = "批判的思考(ヒハンテキシコウ)"
    third = "見直（みなお）す"
    quote = "病院で" + first + "・" + second + "を" + third + "人"
    start = quote.index(second)
    tail = quote.index(third)
    spans = [[0, 2, "びょういん", "course", None], [3, 5, "にゅういん", "analyser", None],
             [start, start + 2, "ひはん", "course", ["批判", "ひはん"]],
             [start + 2, start + 3, "てき", "analyser", None],
             [tail, tail + 1, "み", "course", None], [len(quote) - 1, len(quote), "ひと", "course", None]]
    data = {quote: spans}
    original = json.dumps(data)
    text = f"「{quote}」"
    expected = f"「病院（びょういん）で{first}・{second}を{third}人（ひと）」"
    assert cards.insert_readings(text, data) == expected
    assert cards.insert_readings(text, data, furigana=False, learned=lambda _: True) == expected
    assert cards.insert_readings(text, data, hidden=lambda s, _: s in {"人", "的"}) == expected.replace("（ひと）", "")
    assert json.dumps(data) == original


@pytest.mark.parametrize("quote, parts, expected", [
    ("誕生日（び）", [(0, 2, "たんじょう")], "誕生（たんじょう）日（び）"),
    ("ご苦労様（でした）", [(1, 3, "くろう")], "ご苦労（くろう）様（でした）"),
    ("国立市（くにたちし）", [(0, 2, "こくりつ")], "国立（こくりつ）市（くにたちし）"),
    ("三月一日現在（さんがついたちげんざい）", [(0, 2, "さんがつ"), (2, 4, "いちにち")],
     "三月（さんがつ）一日（いちにち）現在（さんがついたちげんざい）"),
    ("出番（です）", [(0, 1, "で")], "出（で）番（です）"),
    ("入院患者（にゅういん）", [(0, 2, "にゅういん")], "入院（にゅういん）患者（にゅういん）"),
    ("新入院患者（にゅういんかんじゃ）", [(1, 3, "にゅういん")], "新入院（にゅういん）患者（にゅういんかんじゃ）"),
    ("大学図書館（だいとしょかん）", [(0, 1, "だい"), (2, 4, "としょ")], "大（だい）学図書（としょ）館（だいとしょかん）"),
    ("入院・患者（にゅういんかんじゃ）", [(0, 2, "にゅういん")], "入院（にゅういん）・患者（にゅういんかんじゃ）"),
    ("入院患者（にゅういんかんじゃ)", [(0, 2, "にゅういん")], "入院（にゅういん）患者（にゅういんかんじゃ)"),
])
def test_only_an_exact_uninterrupted_prefix_can_defer_to_a_compound_reading(quote, parts, expected):
    data = {quote: [[a, b, reading, "analyser", None] for a, b, reading in parts]}
    assert cards.insert_readings(f"「{quote}」", data) == f"「{expected}」"


def test_case_1_a_bracket_that_ends_with_the_reading_and_the_tail_is_given():
    given = cards.reading_given
    assert given("学校（がっこう）", 2, reading="がっこう")
    assert given("来よう（こよう）", 1, reading="こ")
    assert given("食べ物（たべもの）", 3, reading="もの")  # the last part of the word
    assert given("学校（ガッコウ）", 2, reading="がっこう") and given("東京（とう・きょう）", 2, reading="とうきょう")
    data = {"食べ物（たべもの）": [[0, 1, "た", "course", None], [2, 3, "もの", "course", None]]}
    assert cards.insert_readings("「食べ物（たべもの）」", data) == "「食（た）べ物（たべもの）」"


def test_case_2_after_a_kana_tail_only_a_bracket_ending_with_the_tail_is_given():
    given = cards.reading_given
    assert given("行った（おこなった）", 1, reading="い")  # the author's own reading of the inflected word
    for quote, reading in (("高かった（です）", "たか"), ("食べましょう（か）", "た"), ("思いつつ（も）", "おも")):
        assert not given(quote, 1, reading=reading), quote
    data = {"高い→高かった（です）": [[0, 1, "たか", "course", None], [3, 4, "たか", "course", None]]}
    assert cards.insert_readings("「高い→高かった（です）」", data) == "「高（たか）い→高（たか）かった（です）」"


def test_case_3_right_after_the_kanji_an_optional_piece_is_not_a_reading():
    given = cards.reading_given
    assert not given("〜場合（は）", 3, reading="ばあい") and not given("十分（に）", 2, reading="じゅうぶん")
    assert given("歯（は）", 1, reading="は")  # the piece is the reading itself
    assert given("明日（あした）", 2, reading="あす")  # an author's different reading stays given
    data = {"〜場合（は）": [[1, 3, "ばあい", "course", None]]}
    assert cards.insert_readings("「〜場合（は）」", data) == "「〜場合（ばあい）（は）」"


def test_case_4_after_the_closing_bracket_the_same_steps_with_the_tail_to_the_end():
    given = cards.reading_given
    assert given("学校", 2, "（がっこう）", reading="がっこう")
    assert given("行った", 1, "（おこなった）", reading="い")
    assert not given("高かった", 1, "（です）", reading="たか")
    assert not given("十分", 2, "（に）", reading="じゅうぶん") and given("歯", 1, "（は）", reading="は")
    assert cards.insert_readings("「十分」（に）", {"十分": [[0, 2, "じゅうぶん", "course", None]]}) == (
        "「十分（じゅうぶん）」（に）")


def test_without_a_reading_any_bracket_after_the_word_counts_as_before():
    given = cards.reading_given
    assert given("高かった（です）", 1) and given("十分（に）", 2) and given("十分", 2, "（に）")
    assert not given("十分です", 2) and not given("学校へ行", 2, "（がっこう）")


def test_the_kana_echo_rule_still_applies_after_the_new_bracket_rule(monkeypatch):
    text = "「こちらこそ（こちらこそ）、十分（に）」"
    data = {"こちらこそ（こちらこそ）、十分（に）": [[13, 15, "じゅうぶん", "course", None]]}
    monkeypatch.setattr(cards, "quotes_for", lambda content_id, field: data)
    assert cards.CardReadings("x").text("f", text) == "「こちらこそ、十分（じゅうぶん）（に）」"


def test_a_malformed_entry_leaves_its_quotation_as_it_is():
    text = "「学校へ行く」与「学校」"
    broken = {"学校へ行く": [[0, 3, "がっこう", "course", None]],  # 学校へ: not only kanji
              "学校": [[0, 2, "がっこう", "course", None]]}
    assert cards.insert_readings(text, broken) == "「学校へ行く」与「学校（がっこう）」"
    for spans in ([[2, 1, "が", "x", None]], [[0, 2, "ガッコウ", "x", None]], [[0, 2, "がっこう", "", None]],
                  [[0, 9, "が", "x", None]], [[0, 2, "がっこう", "x"]], [[0, 2, "がっこう"]], "x",
                  [[0, 2, "がっこう", "x", None], [1, 2, "こう", "x", None]]):
        assert cards.insert_readings("「学校」", {"学校": spans}) == "「学校」"


def test_checked_spans_reads_version_two_and_rejects_a_malformed_word():
    assert cards.VERSION == 2
    assert cards.checked_spans("学校へ行く", GAKKOU["学校へ行く"]) == (
        (0, 2, "がっこう", ("学校", "がっこう")), (3, 4, "い", ("行く", "いく")))
    assert cards.checked_spans("学校", [[0, 2, "がっこう", "course", None]]) == ((0, 2, "がっこう", None),)
    for word in (["学校"], ["学校", ""], ["", "がっこう"], ["学校", 1], "学校", ["学校", "がっこう", "x"],
                 ["学" * 65, "がっこう"], {"t": "学校"}, 0, False):
        assert cards.checked_spans("学校", [[0, 2, "がっこう", "course", word]]) is None, word
    # One malformed span rejects the whole quotation entry, also the well-formed span beside it.
    entry = [[0, 2, "がっこう", "course", GAKKOU_WORD], [3, 4, "い", "course", ["行く"]]]
    assert cards.checked_spans("学校へ行く", entry) is None
    assert cards.insert_readings("「学校へ行く」", {"学校へ行く": entry}) == "「学校へ行く」"


def _learned(*words):
    return lambda word: list(word) in [list(w) for w in words]


def test_a_learned_word_loses_its_reading_only_while_the_switch_is_off():
    text = "「学校へ行く」"
    learned = _learned(GAKKOU_WORD)
    assert cards.insert_readings(text, GAKKOU, furigana=False, learned=learned) == "「学校へ行（い）く」"
    assert cards.insert_readings(text, GAKKOU, furigana=True, learned=learned) == "「学校（がっこう）へ行（い）く」"
    # Without a learned rule (no learner) the switch changes nothing; a span without a course word is never learned.
    assert cards.insert_readings(text, GAKKOU, furigana=False) == "「学校（がっこう）へ行（い）く」"
    plain = {"学校へ行く": [[0, 2, "がっこう", "analyser", None], [3, 4, "い", "course", IKU_WORD]]}
    assert cards.insert_readings(text, plain, furigana=False, learned=lambda word: True) == "「学校（がっこう）へ行く」"


def test_the_learned_rule_comes_after_hidden_and_reading_given():
    def hidden(surface, reading):
        return surface == "行"  # the question on the page hides 行
    shown = cards.insert_readings("「学校へ行く」", GAKKOU, hidden, furigana=True, learned=_learned(GAKKOU_WORD))
    assert shown == "「学校（がっこう）へ行く」"
    shown = cards.insert_readings("「学校へ行く」", GAKKOU, hidden, furigana=False, learned=_learned())
    assert shown == "「学校（がっこう）へ行く」"  # unlearned: keeps its reading; the hidden word stays hidden
    given = {"学校（がっこう）へ行く": [[0, 2, "がっこう", "course", GAKKOU_WORD], [9, 10, "い", "course", IKU_WORD]]}
    for furigana in (True, False):
        assert cards.insert_readings("「学校（がっこう）へ行く」", given, furigana=furigana,
                                     learned=_learned(IKU_WORD)) == (
            "「学校（がっこう）へ行（い）く」" if furigana else "「学校（がっこう）へ行く」")


def test_card_readings_with_and_without_known_lessons(monkeypatch):
    from kanamemory import question_readings
    monkeypatch.setattr(question_readings, "course_words", lambda: {
        ("学校", "がっこう"): frozenset({"word:test:gakkou"}), ("行く", "いく"): frozenset({"word:test:iku"})})
    monkeypatch.setattr(cards, "quotes_for", lambda content_id, field: GAKKOU)
    text = "「学校へ行く」"
    assert cards.CardReadings("x").text("f", text) == "「学校（がっこう）へ行（い）く」"
    assert cards.CardReadings("x", furigana=False).text("f", text) == "「学校（がっこう）へ行（い）く」"  # no learner
    known = {"word:test:gakkou"}
    assert cards.CardReadings("x", furigana=False, known_ids=known).text("f", text) == "「学校へ行（い）く」"
    assert cards.CardReadings("x", furigana=True, known_ids=known).text("f", text) == "「学校（がっこう）へ行（い）く」"
    assert cards.CardReadings("x", furigana=False, known_ids=set()).text("f", text) == "「学校（がっこう）へ行（い）く」"


def test_the_course_page_options_read_the_switch_and_the_known_lessons(monkeypatch):
    from kanamemory import course_planning
    reads = []
    monkeypatch.setattr(course_planning, "known_ids", lambda queries: reads.append(queries) or frozenset({"a"}))
    settings = {}
    store = SimpleNamespace(queries="Q", get_setting=lambda key, default: settings.get(key, default))
    app = SimpleNamespace(store=store)
    assert card_reading_options.course_page(app) == {"furigana": True, "known_ids": frozenset({"a"})}
    settings["prompt_display_v1"] = {"furigana": False}
    assert card_reading_options.course_page(app, {"b"}) == {"furigana": False, "known_ids": frozenset({"b"})}
    assert reads == ["Q"]  # the page's own set is used when it has one


def test_drop_kana_echo_removes_only_a_bracket_that_repeats_the_whole_kana_run():
    echo = cards.drop_kana_echo
    assert echo("こちらこそ（こちらこそ）：我才是") == "こちらこそ：我才是"
    assert echo("ああ(ああ)：那样") == "ああ：那样"
    assert echo("テレビ（テレビ）") == "テレビ" and echo("コーヒー(コーヒー)") == "コーヒー"
    assert echo("あ（あ）") == "あ（あ）"  # a single kana stays
    assert echo("ここ（そこ）") == "ここ（そこ）" and echo("テレビ（てれび）") == "テレビ（てれび）"  # a different reading
    assert echo("食べる（たべる）") == "食べる（たべる）" and echo("来る（る）") == "来る（る）"  # kanji before the bracket
    assert echo("そこここ（ここ）") == "そこここ（ここ）"  # the run is the whole kana run before the bracket
    assert echo("あげる→あげました（あげました）：x；ここ（ここ）、そこ（そこ）") == "あげる→あげました：x；ここ、そこ"
    assert echo("「学校（がっこう）」") == "「学校（がっこう）」" and echo(None) is None and echo("") == ""


def test_a_word_the_question_hides_keeps_no_reading():
    hidden = {"学校"}
    shown = cards.insert_readings("「学校へ行く」", GAKKOU, hidden=lambda surface, reading: surface in hidden)
    assert shown == "「学校へ行（い）く」"


def test_a_reading_question_hides_its_target_and_answers_a_meaning_question_hides_nothing(monkeypatch):
    from kanamemory import question_readings
    monkeypatch.setattr(question_readings, "_lesson_forms", lambda cid: (frozenset("学校"), frozenset({"がっこう"})))
    reading = {"kind": "vocab_reading", "target_id": "word:test:gakkou", "answer": "がっこう", "family": "word"}
    hides = hides_card_reading(reading)
    assert hides("学校", "がっこう") and hides("校", "こう") and not hides("行", "い")
    meaning = {"kind": "vocab_meaning", "target_id": "word:test:gakkou", "answer": "学校", "family": "word",
               "domain": "vocabulary", "ability": "understanding", "input_mode": "choice"}
    assert hides_card_reading(meaning) is None
    pitch = {"kind": "pronunciation_rule", "target_id": "pronunciation:test", "domain": "pronunciation"}
    assert hides_card_reading(pitch)("行", "い")


def test_card_fields_name_every_prose_text_of_a_view():
    view = {"focus": "「学校」", "blocks": [
        {"kind": "points", "label": "L", "items": ["a", "b"], "caption": "c"},
        {"kind": "compare", "label": "L", "rows": [["t", "x"], ["u", "y"]]},
        {"kind": "pattern", "label": "L", "text": "p"}]}
    fields = cards.card_fields(view, [("用法", ["n0"]), ("步骤", ["n1", "n2"])])
    assert fields == [("focus", "「学校」"), ("blocks.0.caption", "c"), ("blocks.0.items.0", "a"),
                      ("blocks.0.items.1", "b"), ("blocks.1.rows.0.0", "t"), ("blocks.1.rows.0.1", "x"),
                      ("blocks.1.rows.1.0", "u"), ("blocks.1.rows.1.1", "y"), ("blocks.2.text", "p"),
                      ("notes.0.0", "n0"), ("notes.1.0", "n1"), ("notes.1.1", "n2")]


ITEM = {"id": "word:test:card", "revision": 1, "family": "word", "domain": "vocabulary", "title": "学校",
        "reading": "がっこう", "meaning": "学校",
        "instruction": {"summary": "「学校」是上学的地方。", "rule": "「学校へ行く」表示去学校。",
                        "steps": ["说「学校で勉強する」。"]}}


@pytest.fixture
def card_data(tmp_path, monkeypatch):
    path = tmp_path / cards.FILE
    path.write_text(json.dumps({"format": cards.FORMAT, "version": cards.VERSION, "items": {ITEM["id"]: {
        "focus": {"学校": [[0, 2, "がっこう", "course", GAKKOU_WORD]]},
        "blocks.0.items.0": GAKKOU,
        "notes.1.0": {"学校で勉強する": [[0, 2, "がっこう", "course", GAKKOU_WORD],
                                     [3, 5, "べんきょう", "course", ["勉強", "べんきょう"]]]}}}},
        ensure_ascii=False), "utf-8")
    real = content_pack.side_file_path
    monkeypatch.setattr(content_pack, "side_file_path", lambda name: path if name == cards.FILE else real(name))
    cards._items.cache_clear()
    yield path
    cards._items.cache_clear()


def _texts(node):
    return [str(n.text) for n in descendants(node) if isinstance(getattr(n, "text", None), str)]


@pytest.mark.filterwarnings("error:Pack.*deprecated:DeprecationWarning")
@pytest.mark.parametrize("scale,columns", [(1.0, 2), (1.3, 2), (1.5, 1)])
def test_beat_columns_fit_the_actual_annotated_text_and_preserve_the_original_block(monkeypatch, scale, columns):
    monkeypatch.setattr(component_ui, "font_scale", lambda: scale)
    block = {"kind": "beats", "label": "分拍", "cells": ["「学校へ行く」", "きゃ", "っ", "と"]}
    monkeypatch.setattr(cards, "quotes_for", lambda cid, key: GAKKOU if key == "blocks.3.cells.0" else None)
    widget = block_widget(component_ui, block, index=3, readings=cards.CardReadings(ITEM["id"]))
    assert len(widget.children[1].children) == columns
    assert len(widget.children) == 1 + len(block["cells"]) // columns
    assert "「学校（がっこう）へ行（い）く」" in _texts(widget)
    assert "きゃ" in _texts(widget)
    assert block["cells"][0] == "「学校へ行く」" and widget._feedback_fragment["block"] == block
    assert widget.style.margin_bottom == 12
    assert widget.children[1].children[0].style.margin_right == 5
    plain = block_widget(component_ui, block)
    assert len(plain.children[1].children) == columns + 1
    assert "「学校へ行く」" in _texts(plain)


@pytest.mark.filterwarnings("error:Pack.*deprecated:DeprecationWarning")
def test_compare_block_keeps_the_row_indent_and_separation():
    block = {"kind": "compare", "label": "对比", "rows": [["一", "甲"], ["二", "乙"]]}
    widget = block_widget(component_ui, block)
    assert [(row.style.margin_left, row.style.margin_top) for row in widget.children[1:]] == [(8, 0), (8, 5)]


def test_the_card_page_shows_the_readings_from_the_data(card_data):
    texts = _texts(teaching_block(component_ui, ITEM))
    assert "「学校（がっこう）」是上学的地方。" in texts
    assert "• 「学校（がっこう）へ行（い）く」表示去学校。" in texts
    notes = original_notes(component_ui, ITEM)
    notes.children[0].on_press()  # 补充说明
    assert "说「学校（がっこう）で勉強（べんきょう）する」。" in _texts(notes)


def test_a_version_one_file_is_ignored_like_a_malformed_file(card_data):
    data = json.loads(card_data.read_text("utf-8"))
    data["version"] = 1
    data["items"][ITEM["id"]]["focus"] = {"学校": [[0, 2, "がっこう", "course"]]}
    card_data.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    cards._items.cache_clear()
    texts = _texts(teaching_block(component_ui, ITEM))
    assert "「学校」是上学的地方。" in texts and "• 「学校へ行く」表示去学校。" in texts


def test_the_card_page_hides_what_the_question_on_it_tests(card_data, monkeypatch):
    from kanamemory import question_readings
    monkeypatch.setattr(question_readings, "_lesson_forms", lambda cid: (frozenset("学校"), frozenset({"がっこう"})))
    question = {"kind": "vocab_reading", "target_id": ITEM["id"], "answer": "がっこう", "family": "word"}
    texts = _texts(teaching_block(component_ui, ITEM, question=question))
    assert "「学校」是上学的地方。" in texts
    assert "• 「学校へ行（い）く」表示去学校。" in texts


def test_without_data_the_card_page_shows_the_text_as_it_is(tmp_path, monkeypatch):
    real = content_pack.side_file_path
    monkeypatch.setattr(content_pack, "side_file_path",
                        lambda name: tmp_path / "absent.json" if name == cards.FILE else real(name))
    cards._items.cache_clear()
    try:
        texts = _texts(teaching_block(component_ui, ITEM))
    finally:
        cards._items.cache_clear()
    assert "「学校」是上学的地方。" in texts and "• 「学校へ行く」表示去学校。" in texts
    block = teaching_block(component_ui, ITEM)
    assert block._feedback_fragment["plan"]["focus"] == "「学校」是上学的地方。"  # the stored text never changes


def test_a_card_quotation_with_an_inserted_reading_and_a_kana_echo(tmp_path, monkeypatch):
    item = {"id": "word:test:echo", "revision": 1, "family": "word", "domain": "vocabulary", "title": "こちらこそ",
            "reading": "こちらこそ", "meaning": "我才是",
            "instruction": {"summary": "「こちらこそ（こちらこそ）：我才是」", "rule": "「学校へ行く」与「ああ(ああ)」。"}}
    path = tmp_path / cards.FILE
    path.write_text(json.dumps({"format": cards.FORMAT, "version": cards.VERSION, "items": {item["id"]: {
        "blocks.0.items.0": GAKKOU}}}, ensure_ascii=False), "utf-8")
    real = content_pack.side_file_path
    monkeypatch.setattr(content_pack, "side_file_path", lambda name: path if name == cards.FILE else real(name))
    cards._items.cache_clear()
    try:
        block = teaching_block(component_ui, item)
    finally:
        cards._items.cache_clear()
    texts = _texts(block)
    assert "「こちらこそ：我才是」" in texts
    assert "• 「学校（がっこう）へ行（い）く」与「ああ」。" in texts
    assert block._feedback_fragment["plan"]["focus"] == "「こちらこそ（こちらこそ）：我才是」"  # stored text unchanged
    # A block drawn without card readings (a page's own block) drops the echo as well.
    assert "• ああ" in _texts(block_widget(component_ui, {"kind": "points", "label": "L", "items": ["ああ（ああ）"]}))
