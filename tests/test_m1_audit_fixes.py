"""Regression tests for M1 visual-audit fixes (0.36.47).

Synthetic / demo-safe fixtures only — never depends on personal content packs.
Covers:
1. Pronunciation / whitespace-distinguished choice grading (_space_normal).
2. Incomplete block-reorder grading (omitted blocks -> incorrect, while preserving full-block non-strict behavior).
3. Result-page furigana:
   - Chinese distractor options never receive Japanese false-friend readings (「丈夫」).
   - 1-kanji affix compounds merge cleanly (小学校（しょうがっこう）, 閉館後（へいかんご）) while 2+2 compounds stay split.
   - Double inline furigana after okurigana (待つ（まつ） -> never 待（ま）つ（まつ）) is prevented.
   - listening_comprehension stimulus surfaces audio_text; targeted_correction stimulus is suppressed.
4. Dialogue vocab_context_choice speech (inline B： speaker stripping & multi-line completion).
5. Unmet gloss kanji-boundary matching, cognate-ruby deduplication, and sub-word gloss deduplication.
6. Above-the-fold layout density:
   - >=3 unmet rule hints collapse into one compact group toggle (<=2 stay individual rows).
   - Non-selected/non-correct option notes collapse behind a toggle on course result pages.
7. tools/preview_question_card.py PNG fallback, target_spans highlighting, multi-line non-overlap, and @wrong fixtures.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import preview_question_card as preview
import pytest

from kanamemory import learning_content, learning_questions as lq, question_support, result_readings as rr
from kanamemory.answer_speech import clean_utterance
from kanamemory.course_line.context_support import build_context_support_data
from kanamemory.result_explanations import option_notes_parts, option_notes_text, shown_option_notes_parts
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import NOW, learning_app  # noqa: F401
from support.learning_store_fixtures import item as make_item, question as make_question
from support import course_support as course_line


# ------------------------------------------------------------------ 1. P0 whitespace-distinguished choice grading

def test_pronunciation_boundary_choices_preserve_whitespace_and_grade_wrong():
    q = {
        "id": "pron:boundary:1",
        "target_id": "pronunciation:synthetic:liaison",
        "family": "grammar",
        "domain": "pronunciation",
        "kind": "pronunciation_application",
        "ability": "application",
        "input_mode": "choice",
        "prompt": "本は",
        "answer": "hon wa",
        "accepted_answers": ["hon wa"],
        "choices": ["hon wa", "ho nwa", "hon o", "ho wa"],
        "strict": True,
        "feedback": "拨音独立成拍，应切分为 hon wa。",
    }
    assert lq.grade_learning_answer(q, "hon wa")["status"] == "correct"
    wrong = lq.grade_learning_answer(q, "ho nwa")
    assert wrong["status"] == "incorrect" and wrong["correct"] is False

    q2 = {
        **q,
        "id": "pron:boundary:2",
        "prompt": "日本へ",
        "answer": "nihon e",
        "accepted_answers": ["nihon e"],
        "choices": ["nihon e", "niho ne", "nihon he"],
    }
    assert lq.grade_learning_answer(q2, "nihon e")["status"] == "correct"
    assert lq.grade_learning_answer(q2, "niho ne")["status"] == "incorrect"


def test_generic_choice_question_with_whitespace_colliding_options_preserves_spaces():
    q = {
        "id": "choice:ws:1",
        "target_id": "grammar:synthetic:ws",
        "family": "grammar",
        "kind": "grammar_meaning",
        "ability": "understanding",
        "input_mode": "choice",
        "prompt": "test",
        "answer": "a bc",
        "accepted_answers": ["a bc"],
        "choices": ["a bc", "ab c"],
        "strict": True,
    }
    assert lq.grade_learning_answer(q, "a bc")["status"] == "correct"
    assert lq.grade_learning_answer(q, "ab c")["status"] == "incorrect"


# ------------------------------------------------------------------ 2. P1 incomplete reorder grading

def test_incomplete_reorder_submission_grades_incorrect_while_full_block_non_strict_stays_unresolved():
    q = {
        "id": "reorder:inc:1",
        "target_id": "grammar:synthetic:reorder",
        "family": "grammar",
        "kind": "grammar_reorder",
        "ability": "application",
        "input_mode": "reorder",
        "prompt": "李さんは ＿＿ ＿＿",
        "answer": "李さんは先生ではありません。",
        "accepted_answers": ["李さんは先生ではありません。"],
        "choices": ["李さんは", "先生", "ではありません。"],
        "strict": False,
        "feedback": "李さんは先生ではありません。",
    }
    # Omitting a required block can never be a valid alternate word order -> incorrect.
    single = lq.grade_learning_answer(q, ["先生"])
    assert single["status"] == "incorrect" and single["correct"] is False
    assert "词块未选完整" in single["message"]

    # Using all remaining blocks in the right order -> correct.
    assert lq.grade_learning_answer(q, ["先生", "ではありません。"])["status"] == "correct"

    # Using all remaining blocks in an alternate order on a non-strict reorder still leaves unresolved
    # (so structure_diagnostic or alternate-order protection keeps working).
    full_wrong = lq.grade_learning_answer(q, ["ではありません。", "先生"])
    assert full_wrong["status"] == "unresolved" and full_wrong["correct"] is None


# ------------------------------------------------------------------ 3. P1 result_readings furigana & stimulus

def test_chinese_distractor_options_never_receive_japanese_false_friend_furigana(monkeypatch):
    words = {("丈夫", "じょうぶ"): frozenset({"word:s:joubu"}), ("主人", "しゅじん"): frozenset({"word:s:shujin"})}
    monkeypatch.setattr(rr, "course_words", lambda: words)
    monkeypatch.setattr(rr, "question_entry", lambda q: {
        "ids": (),
        "fields": {"prompt": ("田中先生", [(0, 2, "たなか", -1), (2, 4, "せんせい", -1)])},
        "options": {"夫": [(0, 1, "おっと", -1)], "丈夫": [(0, 2, "じょうぶ", -1)]},
    })
    q = {
        "target_id": "word:s:sensei",
        "family": "word",
        "kind": "vocab_meaning",
        "ability": "understanding",
        "input_mode": "choice",
        "prompt": "田中先生",
        "answer": "老师",
        "choices": ["老师", "丈夫", "学生", "朋友"],
    }
    line = "「丈夫」（所选）：日语里“丈夫”说「夫」或「主人」。"
    annotated = rr.annotate_explanation(q, line)
    assert "「丈夫」（所选）" in annotated
    assert "丈夫（じょうぶ）" not in annotated
    assert "「夫（おっと）」" in annotated
    assert "「主人（しゅじん）」" in annotated


def test_affix_compounds_merge_while_adjacent_multi_kanji_words_stay_distinct(monkeypatch):
    spans = {
        "prompt": (
            "姉は小学校で閉館後に田中先生と話す。",
            [
                (0, 1, "あね", -1),
                (2, 3, "しょう", -1),
                (3, 5, "がっこう", -1),
                (6, 8, "へいかん", -1),
                (8, 9, "ご", -1),
                (10, 12, "たなか", -1),
                (12, 14, "せんせい", -1),
                (15, 16, "はな", -1),
            ],
        )
    }
    monkeypatch.setattr(rr, "question_entry", lambda q: {"ids": (), "fields": spans, "options": {}})
    monkeypatch.setattr(rr, "_course_word", lambda text, start: None)
    q = {"target_id": "none", "kind": "vocab_context_choice", "ability": "use", "prompt": spans["prompt"][0], "answer": "先生"}
    result = rr.annotate(q, spans["prompt"][0])
    assert "小学校（しょうがっこう）" in result
    assert "閉館後（へいかんご）" in result
    assert "田中（たなか）先生（せんせい）" in result


def test_okurigana_noted_words_never_get_double_inline_furigana(monkeypatch):
    monkeypatch.setattr(rr, "question_entry", lambda q: None)
    words = {
        ("待つ", "まつ"): frozenset({"word:s:matsu"}),
        ("長い", "ながい"): frozenset({"word:s:nagai"}),
        ("始まる", "はじまる"): frozenset({"word:s:hajimaru"}),
        ("捨てる", "すてる"): frozenset({"word:s:suteru"}),
        ("取り消す", "とりけす"): frozenset({"word:s:torikesu"}),
    }
    monkeypatch.setattr(rr, "course_words", lambda: words)
    q = {"target_id": "none", "kind": "grammar_cloze", "ability": "application", "answer": "を"}
    text = "「待つ（まつ）」「長い（ながい）」「始まる（はじまる）」「捨てる（すてる）」「取り消す（とりけす）」"
    out = rr.annotate_explanation(q, text)
    assert out == text


def test_kuru_and_eru_conjugated_stems_follow_okurigana_and_suppress_explicit_reading_glosses(monkeypatch):
    monkeypatch.setattr(rr, "question_entry", lambda q: {
        "ids": (),
        "fields": {"prompt": ("あり得る", [(2, 3, "う", -1)])},
        "options": {},
    } if q.get("target_id") == "grammar:possibility:eru_enai" else None)
    monkeypatch.setattr(rr, "_lesson", lambda cid: (
        {"family": "word", "title": "来る", "reading": "くる"}
        if cid == "word:s:kuru"
        else {}
    ))
    words = {
        ("来る", "くる"): frozenset({"word:s:kuru"}),
        ("出来る", "できる"): frozenset({"word:s:dekiru"}),
        ("来年", "らいねん"): frozenset({"word:s:rainen"}),
        ("教室", "きょうしつ"): frozenset({"word:s:kyoushitsu"}),
    }
    monkeypatch.setattr(rr, "course_words", lambda: words)

    kuru_q = {"target_id": "word:s:kuru", "kind": "vocab_meaning", "ability": "understanding", "answer": "来"}
    # Explicit Chinese reading glosses must never get redundant inline furigana or wrong 来（く）ます.
    gloss = "不规则自动词。来る读くる，来ます读きます，来て读きて；表示朝说话者移动。"
    assert rr.annotate_explanation(kuru_q, gloss) == gloss
    assert rr.annotate_explanation(kuru_q, "「来ない」读作「こない」，「来い」读こい。") == "「来ない」读作「こない」，「来い」读こい。"

    # Unannotated inflected forms in explanations/sentences must carry the matching conjugated stem reading.
    assert rr.annotate_explanation(kuru_q, "教室に来ます。") == "教室（きょうしつ）に来（き）ます。"
    assert rr.annotate_explanation(kuru_q, "「来ている」「来たばかり」「来たい」") == "「来（き）ている」「来（き）たばかり」「来（き）たい」"
    assert rr.annotate_explanation(kuru_q, "「来ない」「来よう」「来られる」「来い！」") == "「来（こ）ない」「来（こ）よう」「来（こ）られる」「来（こ）い！」"
    assert rr.annotate_explanation(kuru_q, "「来る」「来れば」「持って来ます」") == "「来（く）る」「来（く）れば」「持って来（き）ます」"
    # Non-ka-hen words containing 来 keep their own readings intact.
    assert rr.annotate_explanation(kuru_q, "来年は出来る。") == "来年（らいねん）は出来（でき）る。"

    # 得る / 得ない: dictionary form may read うる, while non-る inflections must read え (never う).
    eru_q = {"target_id": "grammar:possibility:eru_enai", "kind": "grammar_cloze", "ability": "application", "answer": "得ない"}
    eru_gloss = "动词ます词干＋得る可读える／うる，表示事态可能；否定得ない读えない。"
    assert rr.annotate_explanation(eru_q, eru_gloss) == eru_gloss
    eru_register = "偏书面，不是会游泳等个人技能的通用说法；活用时如得ます通常读えます。"
    assert rr.annotate_explanation(eru_q, eru_register) == eru_register
    assert rr.annotate_explanation(eru_q, "「得ない」「得ます」「得て」「得た」「得れば」「得よう」") == (
        "「得（え）ない」「得（え）ます」「得（え）て」「得（え）た」「得（え）れば」「得（え）よう」"
    )
    assert rr.annotate_explanation(eru_q, "「あり得る」") == "「あり得（う）る」"


def test_after_answer_stems_are_local_to_each_example_and_never_enter_the_judge(monkeypatch):
    monkeypatch.setattr(rr, "question_entry", lambda q: None)
    monkeypatch.setattr(rr, "course_words", lambda: {})
    question = {"ability": "application", "answer": "入る"}
    for stem, borrowed, text, expected in (
        ("入", "い", "部屋に入った。", "部屋に入（はい）った。"),
        ("入", "はい", "本を入れます。", "本を入（い）れます。"),
        ("入", "はい", "気に入った。", "気に入（い）った。"),
        ("入", "はい", "入り口に入ります。", "入（い）り口に入（はい）ります。"),
        ("入", "い", "入り＋口（いり＋くち）", "入（い）り＋口（いり＋くち）"),
        ("入", "はい", "入り（いり）", "入り（いり）"),
        ("入", "はい", "部屋に入れる。", "部屋に入（はい）れる。"),
        ("出", "で", "手紙を出した。", "手紙を出（だ）した。"),
        ("出", "だ", "駅を出てすぐ。", "駅を出（で）てすぐ。"),
        ("行", "い", "試験を行います。", "試験を行（おこな）います。"),
        ("行", "おこな", "駅へ行った。", "駅へ行（い）った。"),
        ("行", "い", "会議を行った。", "会議を行（おこな）った。"),
        ("行", "ゆ", "道を行く。", "道を行（ゆ）く。"),
        ("父", "ちち", "お父さんと父。", "お父（とう）さんと父（ちち）。"),
        ("父", "とう", "父の本です。", "父（ちち）の本です。"),
        ("母", "はは", "お母さんの母。", "お母（かあ）さんの母（はは）。"),
    ):
        monkeypatch.setattr(rr, "known_pairs", lambda q, s=stem, k=borrowed: {s: k})
        assert rr.annotate(question, text) == expected
        assert rr.annotate_explanation(question, f"例句：「{text}」") == f"例句：「{expected}」"
        assert rr.annotation_reader(question)(text)[0][2] == borrowed
        assert rr.annotate_explanation(question, expected) == expected
    assert question == {"ability": "application", "answer": "入る"}


def test_mixed_explanations_separate_transitive_verbs_from_potential_and_compound_forms(monkeypatch):
    monkeypatch.setattr(rr, "known_pairs", lambda q: {"入": "はい", "出": "で"})
    monkeypatch.setattr(rr, "question_entry", lambda q: None)
    monkeypatch.setattr(rr, "course_words", lambda: {})
    text = "“放进去”是一段动词入れる，礼貌形是入れます。\n他动词出す，词干接出す。\n「入れてください」「中に入れません」「立ち入る」"
    assert rr.annotate_explanation({}, text) == (
        "“放进去”是一段动词入（い）れる，礼貌形是入（い）れます。\n他动词出（だ）す，词干接出（だ）す。\n"
        "「入（い）れてください」「中に入（はい）れません」「立ち入（い）る」")
    monkeypatch.setattr(rr, "known_pairs", lambda q: {"入": "い"})
    assert rr.annotate_explanation({}, "自动词入る。") == "自动词入（はい）る。"
    line = "意見を受け入れる。"
    entry = {"fields": {"prompt": (line, [(3, 6, "うけい", -1)])}, "options": {}}
    monkeypatch.setattr(rr, "question_entry", lambda q: entry)
    assert rr.annotate_explanation({}, line) == "意見を受（う）け入（い）れる。"


def test_completed_prompt_keeps_both_occurrences_and_the_options_own_reading(monkeypatch):
    raw = "行った人が□を行った。"
    entry = {"fields": {"prompt": (raw, [(0, 1, "い", -1), (7, 8, "おこな", -1)])},
             "options": {"行事": [(0, 2, "ぎょうじ", -1)]}}
    monkeypatch.setattr(rr, "question_entry", lambda q: entry)
    monkeypatch.setattr(rr, "course_words", lambda: {})
    monkeypatch.setattr(rr, "_lesson", lambda cid: {})
    q = {"ability": "application", "prompt": raw, "answer": "行事"}
    sentence = "行った人が行事を行った。"
    expected = "行（い）った人が行事（ぎょうじ）を行（おこな）った。"
    assert rr.annotate(q, sentence) == expected
    assert rr.annotate_explanation(q, sentence) == expected
    assert rr.annotate_explanation(q, f"原句：「{sentence}」") == f"原句：「{expected}」"
    assert rr.annotate_explanation(q, "「行事」") == "「行事（ぎょうじ）」"
    assert rr.annotate_explanation(q, raw) == "行（い）った人が□を行（おこな）った。"


def test_shortened_choice_does_not_borrow_the_reading_or_identity_of_a_hidden_word(monkeypatch):
    from kanamemory import question_readings as qr
    raw = "父とお父さん"
    spans = [(0, 1, "ちち", 0), (3, 4, "とう", 1)]
    assert qr.transfer_spans(raw, spans, "お父さん") == [(1, 2, "とう", 1)]
    assert qr.transfer_spans(raw, spans, "父") == []
    assert qr.transfer_spans("父と父", [(0, 1, "ちち", 0), (2, 3, "ちち", 1)], "父") == []
    assert qr.transfer_spans("父と父", [(0, 1, "ちち", 0), (2, 3, "ちち", 0)], "父") == [(0, 1, "ちち", 0)]
    assert qr.transfer_spans("学校へ", [(0, 2, "がっこう", 0)], "校へ") == []
    monkeypatch.setattr(qr, "_active", lambda: True)
    monkeypatch.setattr(qr, "question_entry", lambda q: {"ids": ("a", "b"), "fields": {}, "options": {raw: spans}})
    q = {"kind": "grammar_cloze", "ability": "application", "input_mode": "choice"}
    assert qr.option_labels(q, set(), shown={raw: "お父さん"}) == {raw: "お父（とう）さん"}
    assert qr.option_labels({**q, "tests_reading": True}, set(), shown={raw: "お父さん"}) == {}


def test_option_labels_do_not_single_out_an_incompletely_annotated_choice(monkeypatch):
    from kanamemory import question_readings as qr

    options = {"続けていく": [(0, 1, "つづ", -1)], "続け終わる": [(2, 3, "お", -1)]}
    entry = {"ids": (), "fields": {}, "options": options}
    monkeypatch.setattr(qr, "_active", lambda: True)
    monkeypatch.setattr(qr, "question_entry", lambda q: entry)
    choices = ["続けていく", "続け終わる", "やめる"]
    q = dict(kind="grammar_cloze", ability="application", input_mode="choice", choices=choices)
    for answer in choices:
        assert qr.option_labels(dict(q, answer=answer), set()) == {}
    options["続け終わる"].insert(0, (0, 1, "つづ", -1))
    assert qr.option_labels(q, set()) == {"続けていく": "続（つづ）けていく", "続け終わる": "続（つづ）け終（お）わる"}
    assert not qr.option_labels(dict(q, choices=choices + ["止める"]), set())
    assert not qr.option_labels(dict(q, choices=1), set())
    assert not qr.option_labels(dict(q, tests_reading=True), set())
    assert qr.option_labels(dict(q, choices=["やめる", "続けていく"]), set()) == {"続けていく": "続（つづ）けていく"}
    assert choices == ["続けていく", "続け終わる", "やめる"]


def test_visible_fragment_readings_are_all_or_none_for_the_current_buttons(monkeypatch):
    from kanamemory import question_readings as qr

    raw = "父とお父さん"
    options = {raw: [(0, 1, "ちち", -1), (3, 4, "とう", -1)], "母": [(0, 1, "はは", -1)]}
    monkeypatch.setattr(qr, "_active", lambda: True)
    monkeypatch.setattr(qr, "question_entry", lambda q: {"ids": (), "fields": {}, "options": options})
    q = dict(kind="grammar_cloze", ability="application", input_mode="multi_cloze")
    assert not qr.option_labels(q, set(), shown={raw: "父", "母": "母"})
    assert not qr.option_labels(q, set(), shown={raw: "お父さん", "兄": "兄"})
    assert not qr.option_labels(q, set(), shown={raw: "父さんと父", "母": "母"})
    assert qr.option_labels(q, set(), shown={raw: "お父さん", "母": "母", "の": "∅"}) == {
        raw: "お父（とう）さん", "母": "母（はは）"}
    assert qr.option_labels(q, set(), shown={"母": "母"}) == {"母": "母（はは）"}


def test_chinese_option_quote_survives_a_japanese_explanation_and_sentence_record(monkeypatch):
    q = {"ability": "understanding", "answer": "学校", "choices": ["学校", "大学"]}
    monkeypatch.setattr(rr, "known_pairs", lambda question: {"学校": "がっこう"})
    monkeypatch.setattr(rr, "question_entry", lambda question: None)
    monkeypatch.setattr(rr, "course_words", lambda: {})
    line = "「学校」は学校です。"
    assert rr.annotate_explanation(q, line, line_record=lambda _: [
        {"start": 1, "end": 3, "surface": "学校", "reading": "がっこう"}]) == "「学校」は学校（がっこう）です。"


def test_stimulus_shows_listening_transcript_and_suppresses_targeted_correction(monkeypatch):
    monkeypatch.setattr(rr, "question_entry", lambda q: None)
    monkeypatch.setattr(rr, "_lesson", lambda cid: {"family": "word", "title": "安い", "reading": "やすい"})
    listening_q = {
        "target_id": "word:s:yasui",
        "family": "word",
        "kind": "listening_comprehension",
        "ability": "listening",
        "prompt": "听短句，选择所学单词在句中的意思。",
        "audio_text": "この店のパンは安いです。",
        "answer": "便宜",
    }
    assert rr.stimulus(listening_q) == "この店のパンは安いです。"

    corr_q = {
        "target_id": "grammar:s:corr",
        "family": "grammar",
        "kind": "targeted_correction",
        "ability": "application",
        "prompt": "私は日本語が勉強します。",
        "answer": "私は日本語を勉強します。",
    }
    assert rr.stimulus(corr_q) is None


# ------------------------------------------------------------------ 4. P1 dialogue vocab_context_choice speech

def test_dialogue_context_choice_produces_spoken_utterance_and_keeps_lexical_A_colon_silent():
    assert clean_utterance("A：彼は誰ですか。B：田中さんです。") == "彼は誰ですか。 田中さんです。"
    assert clean_utterance("これはA：です。") == ""

    single_line_q = {
        "target_id": "word:s:dare",
        "family": "word",
        "kind": "vocab_context_choice",
        "input_mode": "choice",
        "prompt": "A：彼は（　）ですか。B：田中さんです。",
        "answer": "誰",
        "choices": ["誰", "何"],
    }
    assert question_support.course_answer_audio_text(single_line_q) == "彼は誰ですか。 田中さんです。"

    multi_line_q = {
        **single_line_q,
        "prompt": "A：名前は（　）でしたか。\nB：田中です。",
        "answer": "何",
    }
    assert question_support.course_answer_audio_text(multi_line_q) == "名前は何でしたか。 田中です。"


# ------------------------------------------------------------------ 5. P1 gloss boundary & deduplication

def test_unmet_glosses_respect_kanji_boundaries_and_deduplicate_cognate_ruby_and_subwords(monkeypatch):
    lessons = {
        "word:s:gakkou": {"id": "word:s:gakkou", "family": "word", "title": "学校", "reading": "がっこう", "meaning": "学校"},
        "word:s:gakusei": {"id": "word:s:gakusei", "family": "word", "title": "学生", "reading": "がくせい", "meaning": "学生"},
        "word:s:kaisha": {"id": "word:s:kaisha", "family": "word", "title": "会社", "reading": "かいしゃ", "meaning": "公司"},
        "word:s:kaishain": {"id": "word:s:kaishain", "family": "word", "title": "会社員", "reading": "かいしゃいん", "meaning": "公司职员"},
        "word:s:sensei": {"id": "word:s:sensei", "family": "word", "title": "先生", "reading": "せんせい", "meaning": "老师"},
    }
    monkeypatch.setattr(learning_content, "get_learning_item", lambda cid: lessons.get(cid))

    # 学校 must NOT match inside 小学校!
    q = {
        "target_id": "word:s:sensei",
        "family": "word",
        "kind": "vocab_context_choice",
        "ability": "use",
        "prompt": "姉は小学校で子供を教える（　）です。",
        "answer": "先生",
    }
    reqs = lambda: frozenset({"word:s:gakkou"})  # noqa: E731
    assert question_support.unmet_requirement_glosses(q, set(), requires=reqs) == []

    # Cognate reading-only gloss (学生：がくせい) is dropped when prompt already shows ruby over 学生,
    # and sub-word gloss (会社：公司) is dropped when 会社員：公司职员 covers the only occurrence.
    q2 = {
        "target_id": "word:s:sensei",
        "family": "word",
        "kind": "vocab_context_choice",
        "ability": "use",
        "prompt": "学生と会社員が話す（　）です。",
        "answer": "先生",
    }
    monkeypatch.setattr(
        question_support,
        "learning_question_display",
        lambda _q: {
            "context_hint": None,
            "background_glosses": [
                {"target_id": "word:s:kaishain", "surface": "会社員", "meaning": "公司职员", "start": 3, "end": 6},
                {"target_id": "word:s:kaisha", "surface": "会社", "meaning": "公司", "start": 3, "end": 5},
            ],
        },
    )
    monkeypatch.setattr(
        question_support,
        "unmet_requirement_glosses",
        lambda _q, _known, requires=None: [
            {"target_id": "word:s:gakusei", "surface": "学生", "reading": "がくせい", "meaning": "がくせい", "start": 0, "end": 2}
        ],
    )
    monkeypatch.setattr(question_support, "unmet_rule_hints", lambda _q, _known, requires=None: [])
    monkeypatch.setattr(
        question_support,
        "prompt_support",
        lambda _q, _prefs, _known=None: {
            "furigana_visible": True,
            "segments": [{"start": 0, "end": 2, "surface": "学生", "reading": "がくせい"}],
        },
    )
    fake_store = SimpleNamespace(get_setting=lambda key, default=None: {})
    fake_ls = SimpleNamespace(independent_ready_ids=lambda: set())
    monkeypatch.setattr("kanamemory.learning_dependencies.independent_ready_ids", lambda _ls: set())
    data = build_context_support_data(fake_store, fake_ls, q2, known=set())
    assert data.gloss_text == "会社員：公司职员"

    drawn_plan = question_support.prompt_support(q2, {}, set())

    def redundant_plan(*args, **kwargs):
        pytest.fail("Context support should reuse the prompt's drawn annotation plan")

    monkeypatch.setattr(question_support, "answering_prompt_support", redundant_plan)
    assert build_context_support_data(fake_store, fake_ls, q2, known=set(), prompt_plan=drawn_plan) == data


# ------------------------------------------------------------------ 6. P1 above-the-fold layout density

def test_three_unmet_rules_collapse_into_one_group_row_while_two_stay_individual(monkeypatch, learning_app):
    hints_3 = [
        {"id": "grammar:s:r1", "title": "规则一", "lines": ["说明一"]},
        {"id": "grammar:s:r2", "title": "规则二", "lines": ["说明二"]},
        {"id": "grammar:s:r3", "title": "规则三", "lines": ["说明三"]},
    ]
    q = {"target_id": "grammar:s:main", "kind": "grammar_cloze", "prompt": "テスト", "answer": "は"}
    monkeypatch.setattr(question_support, "learning_question_display", lambda _q: {})
    monkeypatch.setattr(question_support, "unmet_requirement_glosses", lambda _q, _k, requires=None: [])
    monkeypatch.setattr(question_support, "unmet_rule_hints", lambda _q, _k, requires=None: hints_3)

    rows = learning_app._learning_context_support(q, set())
    group_rows = [r for r in rows if getattr(r, "_unmet_rule_hints", None)]
    assert len(group_rows) == 1
    assert group_rows[0]._unmet_rule_hints == ["grammar:s:r1", "grammar:s:r2", "grammar:s:r3"]
    trigger, body = group_rows[0].children
    assert trigger.text == "还没学的规则（3 项） ▸" and body.children == []
    trigger.on_press(trigger)
    assert trigger.text == "还没学的规则（3 项） ▾"
    assert any("规则三" in str(lbl.text) for lbl in body.children)


def test_result_page_collapses_unchosen_distractor_option_notes_behind_toggle(learning_app):
    q_dict = {
        "kind": "grammar_meaning",
        "input_mode": "choice",
        "answer": "正在读书",
        "choices": ["正在读书", "已经结束", "将要读书", "不能读书"],
        "option_notes": {
            "正在读书": "ている 表示正在进行。",
            "已经结束": "完成态不适用本句。",
            "将要读书": "将来计划不用ている。",
            "不能读书": "否定可能不是ている。",
        },
    }
    primary, extra = option_notes_parts(q_dict, answered_text="已经结束")
    assert "「已经结束」（所选）" in primary and "「正在读书」（正解）" in primary
    assert "「将要读书」" in extra and "「不能读书」" in extra
    # Legacy option_notes_text stays full and backward-compatible.
    full = option_notes_text(q_dict, answered_text="已经结束")
    assert all(opt in full for opt in q_dict["choices"])

    # On course result page, primary is shown and the 2 remaining distractors are collapsed until toggled.
    app = learning_app
    cid = "grammar:s-m1:opt-collapse"
    when = NOW - timedelta(minutes=2)
    app.store.set_setting("learning_preferences_v1", {"enabled": ["grammar_meaning"]})
    app.learning_store.enroll(make_item(cid, family="grammar", title="正在", abilities=["understanding"]), now=when)
    app.learning_store.advance_instruction(cid, "intro_done", now=when)
    app.learning_store.advance_instruction(cid, "guide_correct", now=when)
    snap = make_question(
        cid,
        "s-m1:opt-1",
        kind="grammar_meaning",
        family="grammar",
        strict=True,
        choices=q_dict["choices"],
        answer=q_dict["answer"],
        option_notes=q_dict["option_notes"],
        feedback="正在读书。",
    )
    app.learning_store.append_questions(snap)
    app.show_learning_question({"question": app.learning_store.get_question(snap["id"]), "draft": {}})
    course_line.press(app, "已经结束")
    assert app.page == "learning_feedback"
    shown_texts = text_of(app.body)
    assert "「已经结束」（所选）" in shown_texts and "「正在读书」（正解）" in shown_texts
    assert "其他选项说明（2 项） ▸" in shown_texts
    assert "将要读书" not in shown_texts
    course_line.press(app, "其他选项说明（2 项） ▸")
    expanded_texts = text_of(app.body)
    assert "其他选项说明（2 项） ▾" in expanded_texts
    assert "将要读书" in expanded_texts and "不能读书" in expanded_texts


# ------------------------------------------------------------------ 7. preview_question_card PNG & @wrong fixture fixes

def test_preview_wrong_fixture_avoids_chigaimasu_collision_and_dialogue_prefix_refusal():
    q_chigau = {
        "id": "prev:chigau",
        "target_id": "word:s:chigaimasu",
        "family": "word",
        "kind": "vocab_recall",
        "ability": "use",
        "input_mode": "text",
        "prompt": "不是；不对",
        "answer": "違います",
        "accepted_answers": ["違います", "ちがいます"],
        "strict": True,
        "feedback": "違います。",
    }
    _, res = preview._grade_hypothetical(q_chigau, "@wrong", {})
    assert res["outcome"] != "correct" and res["answered_text"] != "ちがいます"

    q_corr = {
        "id": "prev:corr",
        "target_id": "grammar:s:masen",
        "family": "grammar",
        "kind": "targeted_correction",
        "ability": "application",
        "input_mode": "text",
        "prompt": "A：明日、図書館に行きますか。\nB：いいえ、明日は行きます。",
        "answer": "いいえ、明日は行きません",
        "accepted_answers": ["いいえ、明日は行きません"],
        "known_wrong": ["A：明日、図書館に行きますか。\nB：いいえ、明日は行きます。"],
        "strict": True,
        "feedback": "应使用否定形行きません。",
    }
    _, corr_res = preview._grade_hypothetical(q_corr, "@wrong", {})
    assert corr_res["outcome"] != "refused"
    assert not str(corr_res["answered_text"]).startswith("A：")


def test_preview_png_handles_chinese_ipa_spans_and_multiline_answers(tmp_path: Path):
    q = {
        "id": "prev:png:1",
        "target_id": "grammar:s:png",
        "family": "grammar",
        "kind": "grammar_meaning",
        "ability": "understanding",
        "input_mode": "choice",
        "prompt": "すし の [ɕ] / [ɾ] 発音",
        "task": "选出正确说明。",
        "answer": "这是一个较长的中文释义答案，用于验证大号中文多行折行不会与下方控件纵向重叠。",
        "choices": [
            "这是一个较长的中文释义答案，用于验证大号中文多行折行不会与下方控件纵向重叠。",
            "选项二",
            "选项三",
            "选项四",
        ],
        "option_notes": {
            "这是一个较长的中文释义答案，用于验证大号中文多行折行不会与下方控件纵向重叠。": "正确项说明。",
            "选项二": "干扰项二。",
            "选项三": "干扰项三。",
            "选项四": "干扰项四。",
        },
        "practice": {"target_spans": [{"start": 0, "end": 2, "quote": "すし"}]},
        "feedback": "包含 IPA [ɾ] [ɕ] [ɸ] 与中文解释。",
        "strict": True,
    }
    q_frame = preview.simulate_course_question(q, {}, known_ids=frozenset())
    r_frame = preview.simulate_course_result(q, {}, "@wrong")
    assert any(n.kind == "option_notes_toggle" and "2 项" in n.text for n in r_frame.nodes)
    ans_node = next(n for n in r_frame.nodes if n.kind == "answer_ruby")
    assert ans_node.text_role == "ui"
    assert ans_node.lines >= 2 and ans_node.height_dp >= 50.0

    q_png = preview.render_png(q_frame, tmp_path / "q.png")
    r_png = preview.render_png(r_frame, tmp_path / "r.png")
    assert q_png.is_file() and q_png.stat().st_size > 1000
    assert r_png.is_file() and r_png.stat().st_size > 1000
