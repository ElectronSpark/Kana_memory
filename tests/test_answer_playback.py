"""Result audio is derived from the reference, never the attempted answer."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from kanamemory.answer_playback import AnswerPlayback, answer_playback
from kanamemory.question_support import course_answer_audio_text
from support.multi_cloze_support import question as two_blanks


def speech(q, item=None):
    before = deepcopy(q)
    standard = course_answer_audio_text(q, lookup_item=lambda cid: item)
    result = answer_playback(q, standard)
    assert q == before
    return result


def gap(prompt, answer, **kwargs):
    return dict(kind="grammar_cloze", input_mode="text", prompt=prompt, answer=answer,
                result={"answered_text": "まちがい"}, **kwargs)


def reviewed(q, family, quote="（　）"):
    start = q["prompt"].index(quote)
    return dict(q, practice=dict(schema_version=1, task_family=family, context_id="short-voice",
                                target_spans=[dict(start=start, end=start + len(quote), quote=quote)],
                                reviewed=True, scaffold="retrieval", background_ids=[]))


@pytest.mark.parametrize("prompt,answer,keyword", [
    ("李さんは食べ（　）。", "ます", "食べます"),
    ("パンを食べ（　）。", "た", "食べた"),
    ("母は本を読み（　）。", "ませんでした", "読みませんでした"),
    ("友達と京都へ行（　）。", "きます", "行きます"),
    ("明日も（　）ます。", "働き", "働きます"),
    ("明日は（　）ません。", "たべ", "たべません"),
    ("朝はパンを（　）。", "食べます", "食べます"),
    ("先に駅へ（　）ください。", "行って", "行って"),
    ("公園（　）行きます。", "へ", "え"),
    ("昨日（　）ありがとうございます。", "は", "わ"),
    ("映画（　）見ます。", "を", "お"),
    ("友達（　）名前です。", "の", "の"),
])
def test_one_blank_speaks_the_whole_answer_word_and_keeps_the_context(prompt, answer, keyword):
    assert speech(gap(prompt, answer)) == (keyword, prompt.replace("（　）", answer))


@pytest.mark.parametrize("position,left,mid,right", [
    ("开头", "", "どう", "いたしまして"), ("中间", "どう", "いたし", "まして"), ("末尾", "どういたし", "まして", ""),
])
def test_three_part_completion_uses_verified_pieces_only(position, left, mid, right):
    task = f"按「どう｜いたし｜まして」三段结构，只填入{position}缺失的 {len(mid)} 个平假名。"
    q = reviewed(gap(f"B：はい、{left}（　）{right}。", mid, task=task), "partial_segment_completion")
    assert speech(q) == ("どういたしまして", "はい、どういたしまして。")
    label = reviewed(gap(f"こちら：{left}（　）{right}。", mid, task=task), "partial_segment_completion")
    assert speech(label) == ("どういたしまして", "")
    assert speech(dict(q, task=task.replace("どう", "とう"), answer="ほか")).keyword == "ほか"


def test_reviewed_prefix_and_legacy_tail_read_the_literal_expression_in_a_dialogue():
    q = gap("A：先生のですか。\nB：いいえ、（　）います。", "ちが",
            task="用平假名补全「違います（ちがいます）」前面缺失的 2 个假名（后面的「います」已给出）。")
    expected = ("ちがいます", "先生のですか。 いいえ、ちがいます。")
    assert speech(reviewed(q, "initial_mora_completion")) == expected
    assert speech(dict(q, task="用平假名补全表示“不对、不是”的礼貌表达前半部分（词尾「います」已给出，勿重复输入）。")) == expected


def test_compound_uses_only_the_anchored_stem_reading_and_a_declared_partial_answer(monkeypatch):
    from kanamemory import question_readings

    q = reviewed(gap("ゆっくり煮（　）ください。", "こんで", task="请补全动词后半部分（て形）。"),
                 "contextual_completion")
    fields = {"prompt": (q["prompt"], ((4, 5, "に", 0),))}
    monkeypatch.setattr(question_readings, "question_entry", lambda _: {"fields": fields})
    assert speech(q) == ("にこんで", "ゆっくり煮こんでください。")
    assert speech(dict(q, task="填空。")).keyword == "こんで"
    fields["prompt"] = ("别的句子", ((4, 5, "あ", 0),))
    assert speech(q).keyword == "煮こんで"


def test_legacy_unquoted_middle_requires_an_exact_gap_and_a_bounded_kana_expression():
    task = "只填中间缺失的 3 个假名（前后已给出）。"
    q = reviewed(gap("B：どう（　）まして。", "いたし", task=task), "partial_segment_completion")
    assert speech(q).keyword == "どういたしまして"
    assert speech(dict(q, practice=None)).keyword == "いたし"


def test_exact_annotation_can_expand_an_interior_fragment_but_stale_data_cannot(monkeypatch):
    from kanamemory import sentence_annotations
    q = gap("友達と待（　）せる。", "ち合わ")
    plan = dict(text="友達と待ち合わせる。", status="precomputed", word_boundaries=[[3, 9]])
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda text: plan)
    assert speech(q).keyword == "待ち合わせる"
    plan["text"] = "別の文。"
    assert speech(q).keyword == "ち合わ"


def test_multigap_uses_the_first_complete_combination_in_slot_order():
    assert speech(two_blanks()) == ("わ、え", "私は学校へ行きます。")


@pytest.mark.parametrize("family", ["grammar_transform", "form_transformation"])
def test_marked_transform_plays_the_corrected_sentence_never_the_original(family):
    q = dict(kind="grammar_transform", prompt="毎朝、パンを食べる。", answer="食べます", input_mode="text")
    assert speech(reviewed(q, family, "食べる")) == ("食べます", "毎朝、パンを食べます。")
    mixed = dict(q, prompt="改写动词：食べる。")
    assert speech(reviewed(mixed, family, "食べる")) == ("食べます", "")
    assert speech(q) == ("食べます", "")


def test_no_extended_playback_for_hidden_or_pending_context_or_chinese_recall():
    q = dict(kind="vocab_meaning", family="word", prompt="駅で友達を待つ。", answer="车站", input_mode="choice")
    word = dict(reading="えき")
    assert speech(q, word) == ("えき", q["prompt"])
    assert speech(dict(q, prompt_visible=False), word) == ("えき", "")
    assert speech(q, dict(word, personal_reading={"pending": True})) == ("", "")
    assert speech(dict(q, kind="vocab_recall", prompt="车站。", answer="駅"), word) == ("えき", "")
    assert speech(dict(q, prompt="駅"), word) == ("えき", "")


def test_sentence_only_answers_are_manual_even_if_a_bank_omits_punctuation():
    assert speech(dict(kind="grammar_reorder", answer="本を読んでいます", input_mode="reorder")) == ("", "本を読んでいます")
    q = dict(kind="grammar_audio_meaning", audio_text="A：元気ですか。\nB：はい。", answer="是的。")
    assert speech(q) == ("", "元気ですか。 はい。")
    assert speech(dict(q, kind="vocab_audio_word", audio_text="でんしゃ")) == ("でんしゃ", "")
    assert answer_playback(q, "") == AnswerPlayback()


def test_practice_deck_separates_automatic_from_manual_speech():
    from kanamemory.arrangement.sources.deck_course import CourseDeckLane
    from kanamemory.arrangement.ui.practice_deck_flow import DeckFlow

    q = gap("朝、パンを食べ（　）。", "ます")
    texts = CourseDeckLane(None, None).texts(None, q)
    assert texts.result_audio_text == "朝、パンを食べます。"
    plays = []
    model = SimpleNamespace(scored=True, audio_text=texts.result_audio_text, header="练习")
    flow = DeckFlow(SimpleNamespace(pending=1), SimpleNamespace(result=lambda *a, **k: model),
                    show=None, failed=None, speak=None, now=None, leave=None,
                    autoplay_answer=lambda text, key: plays.append(text))
    flow._page = lambda *a: None
    flow._result(SimpleNamespace(card=SimpleNamespace(texts=texts, number=1)))
    assert plays == ["食べます"]
