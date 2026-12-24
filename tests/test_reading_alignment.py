"""Speech has to follow the attested reading for the current task."""
from copy import deepcopy

import pytest

from kanamemory.answer_playback import answer_cue, answer_playback
from kanamemory.question_support import course_answer_audio_text
from kanamemory.reading_alignment import accepted_reading, example_speech
from kanamemory.result_readings import marked_feedback


def question(prompt, quote, kind="vocab_meaning", answer="七"):
    start = prompt.index(quote)
    return dict(kind=kind, family="word", prompt=prompt, answer=answer, input_mode="text",
                practice={"target_spans": [{"start": start, "end": start + len(quote), "quote": quote}]})


@pytest.mark.parametrize("word,base,other", [
    ("七", "なな", "しち"), ("日本", "にほん", "にっぽん"), ("日本人", "にほんじん", "にっぽんじん"),
])
def test_marked_reading_in_prompt_and_feedback(word, base, other):
    item = dict(title=word, reading=base, accepted_readings=[base, other])
    q = question(f"A：何ですか。\nB：{other}です。", other, answer=word)
    audio = course_answer_audio_text(q, lookup_item=lambda _: item)
    assert audio == other
    assert answer_playback(q, audio).keyword == other
    assert marked_feedback(q, item, f"B：{word}です。") == [(2, 2 + len(word), other)]
    assert not marked_feedback(q, item, f"次は{word}です。")
    q["practice"]["target_spans"][0]["start"] = 0
    assert course_answer_audio_text(q, lookup_item=lambda _: item) == base
    assert not course_answer_audio_text(q, lookup_item=lambda _: dict(item, personal_reading={"pending": True}))


@pytest.mark.parametrize("word,base,other,entered", [
    ("七", "なな", "しち", "しち"), ("七", "なな", "しち", "シチ"), ("四", "よん", "し", "し"),
])
def test_only_replay_exact_accepted_kana(word, base, other, entered):
    q = question(f"これは{word}です。", word, "vocab_reading", base)
    q["accepted_answers"] = [base, other]
    result = {"correct": True, "answered_text": entered}
    before = deepcopy((q, result))
    assert answer_playback(q, base, result=result) == (other, f"これは{other}です。")
    assert (q, result) == before
    for changes in ({"answered_text": "はは"}, {"answered_text": "しち。"}, {"correct": False},
                    {"revealed": True}, {"answered_text": None}, {"correct": None}):
        assert not accepted_reading(q, {**result, **changes})
    assert not accepted_reading(dict(q, guided=True), result)
    assert answer_playback(q, "", result=result).keyword == ""


def test_wrong_inflection_is_not_an_alternate_pronunciation():
    q = question("試合を行ってください。", "行って", "vocab_reading", "おこなって")
    q["accepted_answers"] = ["おこなって", "おこなう"]
    assert not accepted_reading(q, {"correct": True, "answered_text": "おこなう"})


@pytest.mark.parametrize("surface,reading", [
    ("十分", "じゅうぶん"), ("十分", "じゅっぷん"), ("一日", "ついたち"), ("一日", "いちにち"),
    ("七つ", "ななつ"), ("七月", "しちがつ"),
])
def test_contextual_numbers_follow_exact_sentence(surface, reading):
    text = surface + "です。"
    segment = dict(start=0, end=len(surface), surface=surface, reading=reading)
    plan = dict(text=text, status="precomputed", segments=[segment])
    assert example_speech(text, plan) == reading + "です。"
    assert example_speech(text, dict(plan, status="fallback")) == text
    assert example_speech(text, dict(plan, text="別の文です。")) == text
    segment["review_status"] = "pending"
    assert example_speech(text, plan) == text


def test_do_not_convert_a_partial_number_or_unreviewed_analysis():
    text = "七月に専門家に聞きます。"
    segment = dict(start=0, end=1, surface="七", reading="なな")
    expert = dict(start=3, end=6, surface="専門家", reading="せんもんか")
    plan = dict(text=text, status="candidate", segments=[segment, expert])
    assert example_speech(text, plan) == text
    expert.update(reading_source_id="curated-reading-reference", speak_reading=True)
    assert example_speech(text, plan) == "七月にせんもんかに聞きます。"


@pytest.mark.parametrize("answer,reading,kana", [("三つ", "みっ", "みっつ"), ("七", "なな", "なな")])
def test_gap_word_speaks_ruby_and_okurigana(monkeypatch, answer, reading, kana):
    from kanamemory import answer_furigana
    q = question("答えは（　）です。", "（　）", "vocab_usage", answer)
    monkeypatch.setattr(answer_furigana, "answer_form", lambda _: (answer, [(0, 1, reading)]))
    assert answer_playback(q, f"答えは{answer}です。") == (kana, f"答えは{kana}です。")


def test_bound_voiced_number_beats_the_standalone_digit(monkeypatch):
    from kanamemory import answer_furigana, sentence_annotations
    q = question("六（　）人です。", "（　）", "vocab_context_choice", "百")
    monkeypatch.setattr(answer_furigana, "answer_form", lambda _: ("百", [(0, 1, "ひゃく")]))
    row = dict(start=0, end=3, surface="六百人", reading="ろっぴゃくにん")
    plan = dict(text="六百人です。", status="precomputed", segments=[row], word_boundaries=[[0, 3]])
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda text: plan)
    assert answer_playback(q, plan["text"]) == ("ろっぴゃくにん", "ろっぴゃくにんです。")


@pytest.mark.parametrize("group,part,reading,connected", [
    ("三百六十五日", "百", "ひゃく", "さんびゃくろくじゅうごにち"),
    ("八百人", "百", "ひゃく", "はっぴゃくにん"),
    ("一本", "本", "ほん", "いっぽん"),
    ("四月", "月", "がつ", "しがつ"),
    ("九時", "時", "じ", "くじ"),
    ("二分", "分", "ふん", "にふん"),
    ("四人", "人", "にん", "よにん"),
    ("二十日", "日", "にち", "はつか"),
])
def test_quantity_caption_and_replays_use_only_the_gap_occurrence(monkeypatch, group, part, reading, connected):
    from kanamemory import answer_furigana, sentence_annotations
    prefix = "前は四日、今は"
    text = prefix + group + "です。"
    q = question(prefix + group.replace(part, "（　）") + "です。", "（　）", "vocab_usage", part)
    monkeypatch.setattr(answer_furigana, "answer_form", lambda _: (part, [(0, 1, reading)]))
    row = dict(start=len(prefix), end=len(prefix) + len(group), surface=group, reading=connected)
    first = dict(start=2, end=4, surface="四日", reading="よっか")
    plan = dict(text=text, status="precomputed", segments=[first, row])
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: plan)
    cue = answer_cue(q, text)
    assert cue.group == group and cue.playback == (connected, prefix + connected + "です。")
    assert not answer_cue(q, "").group
    for invalid in (dict(review_status="pending"), dict(start=0), dict(surface="別"), dict(reading="")):
        plan["segments"] = [first, dict(row, **invalid)]
        assert not answer_cue(q, text).group
    plan.update(segments=[row], status="fallback")
    assert not answer_cue(q, text).group
    plan.update(status="precomputed", text="別の文。")
    assert not answer_cue(q, text).group


def test_marked_day_keeps_its_answer_but_does_not_break_the_whole_date(monkeypatch):
    from kanamemory import sentence_annotations
    q = question("十七日です。", "日", "vocab_reading", "にち")
    row = dict(start=0, end=3, surface="十七日", reading="じゅうしちにち")
    plan = dict(text=q["prompt"], status="precomputed", segments=[row])
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: plan)
    assert answer_cue(q, "にち").group == ""
    assert answer_playback(q, "にち") == ("にち", "じゅうしちにちです。")
    plan["status"] = "fallback"
    assert answer_playback(q, "にち") == ("にち", q["prompt"])


def test_do_not_infer_number_readings_in_non_numbers(monkeypatch):
    from kanamemory import answer_furigana, sentence_annotations
    q = question("日（　）語です。", "（　）", "vocab_usage", "本")
    monkeypatch.setattr(answer_furigana, "answer_form", lambda _: ("本", [(0, 1, "ほん")]))
    row = dict(start=0, end=3, surface="日本語", reading="にほんご")
    plan = dict(text="日本語です。", status="precomputed", segments=[row], word_boundaries=[[0, 3]])
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: plan)
    cue = answer_cue(q, plan["text"])
    assert not cue.group and cue.playback.keyword == "日本語"


@pytest.fixture
def dialogue_clock(monkeypatch):
    from kanamemory import learning_content, learning_questions, question_readings, sentence_annotations
    from kanamemory.material_review import item_fingerprint

    text = "A：十時ですか。\nB：いいえ、十一時です。"
    q = question(text, "時", "vocab_reading", "じ")
    q["practice"]["reviewed"] = True
    lesson = dict(id="clock", title="時", reading="じ", revision="r1", family="word")
    raw = deepcopy({k: q[k] for k in ("prompt", "answer", "practice", "input_mode")})
    key = learning_questions.template_fingerprint(raw)
    q.update(target_id="clock", content_id="clock", revision="r1", content_revision="r1", variant=0,
             practice_source=dict(schema_version=1, item_fingerprint=item_fingerprint(lesson), template_sha256=key))
    spans = [[2, 4, "じゅうじ", 0], [15, 18, "じゅういちじ", 0]]
    entry = dict(ids=["clock", "other"], fields={"prompt": spans})
    plan = dict(text=text, status="precomputed", segments=[
        dict(start=a, end=b, surface=text[a:b], reading=kana) for a, b, kana, _ in spans])
    monkeypatch.setattr(learning_content, "learning_item_view", lambda _: lesson)
    monkeypatch.setattr(learning_content, "get_learning_item", lambda _: lesson)
    monkeypatch.setattr(learning_questions, "practice_templates", lambda _: {q["kind"]: [raw]})
    monkeypatch.setattr(question_readings, "_READINGS",
                        dict(schema_version=1, items={"clock": {q["kind"]: {key: entry}}}))
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: plan)
    return q, spans, plan


def test_other_turn_uses_same_counter_without_changing_the_short_answer(dialogue_clock):
    q, _, _ = dialogue_clock
    before = deepcopy(q)
    cue = answer_cue(q, "じ")
    assert cue.playback == ("じ", "じゅうじですか。 いいえ、じゅういちじです。")
    assert not cue.group and q == before
    assert answer_playback(q, "") == ("", "")


@pytest.mark.parametrize("case", [
    "revision", "content_revision", "content_id", "item_fingerprint", "template_sha256", "local_edit",
    "prompt", "focus_reading", "other_reading", "other_lesson", "unbound", "offset", "missing", "pending",
])
def test_uncertain_other_turn_keeps_the_original_text(dialogue_clock, case):
    q, spans, plan = dialogue_clock
    if case in ("revision", "content_revision", "content_id", "local_edit"):
        q[case] = "other"
    elif case in ("item_fingerprint", "template_sha256"):
        q["practice_source"][case] = "0" * 64
    elif case == "prompt":
        q["prompt"] = plan["text"] = q["prompt"].replace("いいえ", "たぶん")
    elif case in ("focus_reading", "other_reading"):
        spans[int(case == "other_reading")][2] = "じ"
    elif case in ("other_lesson", "unbound"):
        spans[1][3] = 1 if case == "other_lesson" else -1
    elif case == "offset":
        spans[1][0] += 1
    elif case == "missing":
        plan["segments"].pop()
    elif case == "pending":
        plan["segments"][1]["review_status"] = "pending"
    first = "たぶん" if case == "prompt" else "いいえ"
    assert answer_playback(q, "じ") == ("じ", f"じゅうじですか。 {first}、十一時です。")
