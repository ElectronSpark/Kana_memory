"""Speech must not change answer display, grading, or Japanese phonemes."""
from copy import deepcopy

import pytest

from kanamemory.answer_speech import (answer_replay_segments, clean_utterance, pronunciation_utterance,
                                      tts_speech_segments)
from kanamemory.question_support import entered_reading_utterance


def test_marked_spelling_speaks_the_inflection_only_when_both_reviewed_sources_agree(monkeypatch):
    from kanamemory import question_readings
    from kanamemory.question_support import course_answer_audio_text

    item = {"reading": "よむ"}
    span = dict(start=2, end=5, quote="よんで")
    meta = dict(reviewed=True, schema_version=1, task_family="contextual_orthography", target_spans=[span])
    q = dict(family="word", kind="vocab_orthography", input_mode="choice", task="选出标记词的写法。",
             prompt="本をよんで。", answer="読んで", choices=["読んで", "呼んで"], practice=meta)
    options = {"読んで": ((0, 1, "よ", -1),)}
    monkeypatch.setattr(question_readings, "question_entry", lambda _: {"options": options})

    def audio(**change):
        return course_answer_audio_text(dict(q, **change), lookup_item=lambda _: item)

    assert audio() == "よんで"
    assert audio(prompt_visible=False) == audio(practice=None) == audio(prompt="本を読んで。") == "よむ"
    item["personal_reading"] = {"pending": True}
    assert audio() == ""
    item["personal_reading"] = {"pending": False}
    assert audio() == "よむ"
    item.pop("personal_reading")
    options["読んで"] = ((0, 1, "どく", -1),)
    assert audio() == "よむ"
    options.clear()
    assert audio() == "よむ"


@pytest.mark.parametrize("text", ["", "おはようございます。", "こんにちは。春です。", "お元気ですか。 はい",
                                 "わかります。 （　）です。", "いいえ。 中文说明。",
                                 "あ。 い。 う。 え。 お。"])
def test_replay_only_exposes_existing_complete_turns(text):
    assert answer_replay_segments(text) == ()


def test_replay_uses_the_same_turns_as_the_whole_standard_reading():
    text = clean_utterance("A：学生ですか。\nB：はい、そうです。\nA：よろしくお願いします。")
    assert answer_replay_segments(text) == ("学生ですか？", "はい、そうです。", "よろしくお願いします。")
    assert tuple(tts_speech_segments(text)) == answer_replay_segments(text)


@pytest.mark.parametrize("prompt", [
    "ありがとうございます。\nどういたしまして。", "A：ありがとうございます。\nA：どういたしまして。",
    "A：ありがとうございます。\nB：不用客气。", "A：ありがとう。\nB：（　）。",
    "A：ありがとう。\nB：どういたしまして。\n説明。", "A：お元気ですか。\n是的。",
])
def test_word_replay_never_infers_a_dialogue_from_unlabeled_or_incomplete_text(prompt):
    from kanamemory.answer_speech import word_dialogue_segments
    assert word_dialogue_segments(prompt) == ()


def test_word_replay_requires_a_visible_reviewed_dialogue_and_a_standard_reading():
    from kanamemory.question_support import course_replay_segments
    from support.learning_practice_policy_support import raw

    question = dict(raw("A", family="word_in_context"), kind="vocab_meaning", family="word",
                    prompt="A：学生ですか。\nB：はい、学生です。")
    assert course_replay_segments(question, "がくせい") == ("学生ですか？", "はい、学生です。")
    assert course_replay_segments(question, "") == ()
    for fields in ({"guided": True}, {"prompt_visible": False}, {"has_hidden_transcript": True},
                   {"requires_audio": True}, {"practice": None}, {"audio_text": "がくせい"},
                   {"practice": dict(question["practice"], reviewed=False)},
                   {"practice": dict(question["practice"], task_family="choose_context")}):
        assert course_replay_segments(dict(question, **fields), "がくせい") == ()


@pytest.mark.parametrize(("prompt", "answer", "expected"), [
    ("先生：誰か読みますか。\n学生：はい、私（　）読みます。", "が", "誰か読みますか。 はい、私が読みます。"),
    ("（会議の後、友達に）\nA：明日、どこで会う？\nB：公園（　）会おう。", "で", "明日、どこで会う？ 公園で会おう。"),
    ("（ホテルで）A：ここに住所も書きますか。\nB：いいえ、（　）。", "書かなくてもいいです",
     "ここに住所も書きますか。 いいえ、書かなくてもいいです。"),
])
def test_reviewed_dialogue_speaks_the_completed_turns_without_labels_or_stage_direction(prompt, answer, expected):
    from kanamemory.question_support import course_answer_audio_text
    from support.learning_practice_policy_support import raw

    question = dict(raw("dialogue", mode="text", scaffold="retrieval", family="dialogue_response"),
                    kind="grammar_cloze", family="grammar", prompt=prompt, answer=answer,
                    text_roles={"prompt": "study", "answer": "study"})
    gap = prompt.index("（　）")
    question["practice"]["target_spans"] = [{"start": gap, "end": gap + 3, "quote": "（　）"}]
    original = deepcopy(question)
    assert course_answer_audio_text(question) == expected
    assert len(answer_replay_segments(expected)) == 2 and question == original
    question["practice"]["reviewed"] = False
    assert course_answer_audio_text(question) == answer
    question.pop("practice")
    assert course_answer_audio_text(question) == answer


@pytest.mark.parametrize("prompt", [
    "先生：誰ですか。\n学生：（　）。\n未标注的说明。",
    "先生：誰ですか。\n先生：（　）。", "先生：誰ですか。\n学生：（　）",
    "解説：誰ですか。\n学生：（　）。", "先生：谁在教室？\n学生：（　）。",
    "先生：（　）ですか。\n学生：（　）。", "（　）A：誰ですか。\nB：私です。",
])
def test_dialogue_fallback_requires_a_single_spoken_gap_and_complete_known_turns(prompt):
    from kanamemory.answer_speech import completed_dialogue_utterance
    assert not completed_dialogue_utterance(prompt, "私です")


@pytest.mark.parametrize("family,prompt,target,expected", [
    ("grammar_in_context", "（友達に）好きな映画だ。", "映画だ", "好きな映画だ。"),
    ("information_extraction", "先生：テストは明日ではありません。来週です。", "来週です",
     "テストは明日ではありません。来週です。"),
    ("information_extraction", "（電話で）学生A：来ますか。\n学生B：行きます。", "行きます",
     "来ますか。 行きます。"),
    ("grammar_in_context", "田中：駅からですか。\n李：家からです。", "家から", "駅からですか。 家からです。"),
])
def test_meaning_replay_keeps_target_and_skips_stage_directions(family, prompt, target, expected):
    from kanamemory.question_support import course_answer_audio_text
    from support.learning_practice_policy_support import raw

    question = dict(raw("scene", family=family), family="grammar", kind="grammar_meaning", prompt=prompt,
                    text_roles={"prompt": "study", "answer": "ui"})
    start = prompt.index(target)
    question["practice"]["target_spans"] = [dict(start=start, end=start + len(target), quote=target)]
    before = deepcopy(question)
    assert course_answer_audio_text(question) == expected
    assert question == before
    for changes in (dict(guided=True), dict(prompt_visible=False), dict(requires_audio=True),
                    dict(ai_generated=True), dict(personal_rubric=True), dict(practice=None),
                    dict(practice=dict(question["practice"], reviewed=False)),
                    dict(practice=dict(question["practice"], task_family="dialogue_response"))):
        assert course_answer_audio_text(dict(question, **changes)) == ""


def test_information_question_can_target_the_entire_passage_but_not_a_label_or_partial_turn():
    from kanamemory.question_support import course_answer_audio_text
    from support.learning_practice_policy_support import raw

    prompt = "店員：お金は出口で払います。\n学生：分かりました。"
    question = dict(raw("fact", family="information_extraction"), family="grammar", kind="grammar_meaning",
                    prompt=prompt, text_roles={"prompt": "study", "answer": "ui"})
    for quote in ("店員", prompt[:-2], prompt):
        question["practice"]["target_spans"] = [dict(start=0, end=len(quote), quote=quote)]
        expected = "お金は出口で払います。 分かりました。" if quote == prompt else ""
        assert course_answer_audio_text(question) == expected
    question["practice"]["task_family"] = "grammar_in_context"
    assert not course_answer_audio_text(question)


@pytest.mark.parametrize("prompt,target", [
    ("先生：来ます。", "先生"), ("（友達に）来ます。", "友達"), ("説明：来ます。", "来ます"),
    ("先生：来ます。\n答えを選んでください。", "来ます"), ("先生：来ます。\n学生：明天到达。", "来ます"),
    ("（　）先生：来ます。", "来ます"), ("先生：来ます。\n学生：（　）です。", "来ます"),
    ("先生：来ます。 · 作者说明", "来ます"), ("先生：来ます", "来ます"),
    ("先生：来ます。\n学生：行きます。", "ます。\n学生"),
])
def test_meaning_scene_rejects_partial_or_ambiguous_speech(prompt, target):
    from kanamemory.answer_speech import meaning_scene_utterance

    start = prompt.index(target)
    assert not meaning_scene_utterance(prompt, [dict(start=start, end=start + len(target), quote=target)])


@pytest.mark.parametrize("entered,fields,spoken", [
    ("はなち", {}, "はなち"),
    ("はなじ", {}, ""),
    ("っはなち", {}, ""),
    ("はなち♪", {}, ""),
    ("hanachi", {}, ""),
    ("鼻血", {}, ""),
    ("はなち", {"reading_correct": None}, ""),
    ("はなち", {"assisted": True}, ""),
    ("はなち", {"outcome": "revealed"}, ""),
])
def test_user_reading_speech_requires_a_saved_safe_kana_comparison(entered, fields, spoken):
    question = {"kind": "vocab_reading", "input_mode": "text", "answer": "はなぢ"}
    answer = {"outcome": "incorrect", "reading_correct": False, "answered_text": entered, **fields}
    assert entered_reading_utterance(question, answer) == spoken


@pytest.mark.parametrize("entered,standard,expected", [
    ("てかみ", "てがみ", "てかみ"), ("きて", "きって", "きて"), ("コーヒ", "コーヒー", "コーヒ"),
    ("はなじ", "はなぢ", ""), ("ハナヂ", "はなぢ", ""), ("テガミ", "てがみ", ""),
    ("手紙", "てがみ", ""), ("てかみ", "字", ""), ("てかみ", "っかみ", ""),
    ("っかみ", "てがみ", ""), ("きっ", "きって", ""), ("きっゃ", "きって", ""),
    ("きーー", "きって", ""), ("う" * 33, "きって", ""), ("てかみ", "う" * 33, ""),
    ("きっーて", "きって", ""), ("ハンー", "パン", ""), ("あっあ", "あった", ""),
    ("てっん", "てん", ""), ("きて", "きっーて", ""), ("バッグ", "バック", "バッグ"),
    ("サッカー", "サッカ", "サッカー"), ("マッチ", "マチ", "マッチ"),
])
def test_choice_audio_only_compares_the_two_distinct_playable_saved_readings(entered, standard, expected):
    q = dict(family="word", ability="reading", kind="vocab_reading_choice", input_mode="choice",
             choices=[entered, standard], answer=standard)
    result = dict(outcome="incorrect", correct=False, answered_text=entered)
    assert entered_reading_utterance(q, result) == expected
    for fields in (dict(choices=[entered]), dict(choices=[standard]), dict(family="grammar"), dict(guided=True),
                   dict(input_mode="text"), dict(ability="use"), dict(kind="vocab_audio_word")):
        assert not entered_reading_utterance(dict(q, **fields), result)
    for fields in (dict(correct=True), dict(assisted=True), dict(outcome="revealed"), dict(reading_correct=True),
                   dict(error_category="spelling"), dict(initial_diagnostic=True), dict(answered_text="かに")):
        assert not entered_reading_utterance(q, dict(result, **fields))


@pytest.mark.parametrize("label,spoken", [
    ("り｜ん｜ご｜が · _---", "りんごが"),
    ("りんごが [0]", "りんごが"),
    ("たか↓い②", "たかい"),
    ("いく→", "いく"),
    ("わかりました↘", "わかりました"),
    ("わたしは(wa)｜がっこうへ(e)｜いきます。", "わたしはがっこうへいきます。"),
    ("火山（かざん）", "かざん"),
    ("食べる（たべる）", "たべる"),
    ("学校（がっこう）へ行きます。", "がっこうへ行きます。"),
    ("私は学校（がっこう）", "私はがっこう"),
    ("か\u3099っこう", "がっこう"),
    ("パ｜ー｜ティ｜ー", "パーティー"),
    ("きゅ｜う｜り", "きゅうり"),
    ("✓ がっこう", "がっこう"),
    ("本を3冊買いました。", "本を3冊買いました。"),
    ("三百", "三百"),
    ("１人でコーヒーを飲む。", "１人でコーヒーを飲む。"),
    ("ジュース・ケーキ", "ジュース・ケーキ"),
    ("A：田中さん？\nB：山田です。", "田中さん？ 山田です。"),
    ("Ａ: 誰？\nＢ: 友達です。", "誰？ 友達です。"),
    ("/koː/", ""),
    ("[e] · 2", ""),
    ("_---", ""),
    ("2", ""),
    ("寝る → 一段動詞", ""),
    ("漢字＋漢字", ""),
    ("学校（　）行きます。", ""),
    ("（1）に行きます。", ""),
    ("A：学生（　）。\nB：先生です。", ""),
    ("これはA：です。", ""),
    ("行く（解释不能朗读）", ""),
])
def test_known_notation_is_removed_without_stripping_lexical_content(label, spoken):
    assert clean_utterance(label) == spoken


@pytest.mark.parametrize("answer,prompt,expected", [
    ("延长 /s/ 的摩擦", "さっそく", "さっそく"),
    ("舌根软腭", "まんが", "まんが"),
    ("词的读法整体记忆", "七夕（たなばた）", "たなばた"),
    ("てがみ", "手紙", "てがみ"),
    ("さんびゃく", "三百", "さんびゃく"),
    ("摩擦延长 · 4", "いっしゅん", "いっしゅん"),
    ("ス・ー・パ・ー", "スーパー", "スーパー"),
    ("シャ・ツ", "シャツ", "シャツ"),
    ("た↓かかった ／ たか↓かった", "たかかった", "たかかった"),
    ("先闭住，再发プ", "コップ", "コップ"),
    ("疑问", "本当？", "本当？"),
    ("は", "これ（　）", "これは"),
    ("不确定", "漢字＋漢字", ""),
    ("双唇", "", ""),
])
def test_pronunciation_uses_current_stimulus_when_the_label_is_analysis(answer, prompt, expected):
    q = {"answer": answer, "prompt": prompt, "text_roles": {"answer": "study"}}
    frozen = deepcopy(q)
    assert pronunciation_utterance(q, prompt) == expected
    assert q == frozen


@pytest.mark.parametrize("answer,prompt", [("食べてしまう", "食べちゃう"), ("読んじゃう", "読んでしまう")])
def test_conversion_answer_is_not_replaced_by_the_opposite_prompt(answer, prompt):
    q = dict(target_id="pronunciation:contraction_chau", answer=answer,
             text_roles={"answer": "study"})
    assert pronunciation_utterance(q, prompt) == answer


@pytest.mark.parametrize("text,language,expected", [
    ("リンさん、学生ですか。 はい、学生です。", "ja", ["リンさん、学生ですか？", "はい、学生です。"]),
    ("A：リンさん、学生ですか。\nB：はい、学生です。", "ja", ["リンさん、学生ですか？", "はい、学生です。"]),
    ("大丈夫ですか。", "ja", ["大丈夫ですか？"]),
    ("一緒に行きませんか。", "ja", ["一緒に行きませんか？"]),
    ("わかりましたか。", "ja", ["わかりましたか？"]),
    ("雨でしょうか。", "ja", ["雨でしょうか？"]),
    ("始めましょうか。", "ja", ["始めましょうか？"]),
    ("元気でしたか。", "ja", ["元気でしたか？"]),
    ("はい、学生です。", "ja", ["はい、学生です。"]),
    ("ここは静か。", "ja", ["ここは静か。"]),
    ("今日はありがとう。おやすみ。", "ja", ["今日はありがとう。おやすみ。"]),
    ("もう寝るよ。\nうん、おやすみ。", "ja", ["もう寝るよ。", "うん、おやすみ。"]),
    ("かな", "ja", ["かな"]),
    ("中国", "cmn", ["中国"]),
    ("香港", "yue", ["香港"]),
    ("   ", "ja", []),
])
def test_tts_speech_segments_separates_dialogue_turns_and_polite_questions(text, language, expected):
    assert tts_speech_segments(text, language) == expected
    # clean_utterance stays unchanged for the single-line projection contract.
    if text == "A：リンさん、学生ですか。\nB：はい、学生です。":
        assert clean_utterance(text) == "リンさん、学生ですか。 はい、学生です。"
