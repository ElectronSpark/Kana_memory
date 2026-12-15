from copy import deepcopy

import pytest

from kanamemory import content_pack, listening_replies as replies


def sample():
    return {"question": "拿了哪两样？", "accepted": ["ノートと本", "本和笔记本"],
            "partial": ["本"], "indeterminate": ["昨日"], "wrong": ["新聞"]}


@pytest.mark.parametrize(("text", "expected"), [
    ("  ﾉｰﾄと本。 ", "accepted"), ("本和笔记本！", "accepted"),
    ("本", "partial"), ("昨日", "indeterminate"), ("新聞。", "wrong"),
    ("本和笔记本？", None), ("没拿本和笔记本", None), ("ノトと本", None),
    ("本\n和笔记本", None), ("", None), (None, None), ("别的说法", None),
])
def test_reviewed_forms_only(text, expected):
    assert replies.classify(sample(), text) == expected


def test_replay_matches_frozen_listening_question_except_for_choice_order(monkeypatch):
    from kanamemory import learning_content, learning_questions

    cid, kind = "grammar:sample", "listening_comprehension"
    raw = dict(prompt="本とノート。", task="听后选择", answer="本和笔记本", audio_text="ほんとノート",
               choices=["本和笔记本", "报纸"])
    q = dict(raw, content_id=cid, target_id=cid, variant=0, kind=kind, input_mode="choice")
    digest = learning_questions.dependency_fingerprint(kind, raw)[1]
    items = {cid: {kind: {digest: sample()}}}
    monkeypatch.setattr(learning_content, "get_learning_item", lambda _: {"id": cid})
    monkeypatch.setattr(learning_questions, "practice_templates", lambda _: {kind: [raw]})
    assert replies.find_row(dict(q, choices=raw["choices"][::-1]), items=items) == sample()
    for change in (dict(target_id="grammar:another"), dict(prompt="別の文。"), dict(task="选择时间"),
                   dict(choices=None), dict(choices=[42, "报纸"]), dict(choices=["报纸", "报纸"]),
                   dict(audio_text="changed"), dict(answer="报纸"), dict(guided=True)):
        assert replies.find_row({**q, **change}, items=items) is None


@pytest.mark.parametrize("namespace", [[], {"items": None}, {"items": ["bad"]}])
def test_invalid_supplement_still_fails_validation_but_cannot_block_playback(monkeypatch, namespace):
    q = dict(kind="grammar_audio_meaning", input_mode="choice", audio_text="雨", content_id="grammar:sample")
    monkeypatch.setattr(content_pack, "load_namespace", lambda *_: namespace)
    with pytest.raises(ValueError):
        replies.validate_namespace(namespace)
    with pytest.raises(ValueError):
        replies.find_row(q)
    assert replies.optional_row(q) is None


def test_show_only_a_reviewed_kana_example_for_the_same_short_reply(monkeypatch):
    row = dict(sample(), accepted=["本和笔记本", "笔记本和书", "ノートと本", "ほんとノート"])
    monkeypatch.setattr(replies, "find_row", lambda _: row)
    presentation = dict(audio_used=True, options_before_audio=False, reply_before_choices="partial",
                        reply_identity=replies.reply_identity(row))
    check = replies.feedback_check({}, presentation)
    assert check.example[1] == "本和笔记本" and check.alternate == "ノートと本"
    row["accepted"] = ["本和笔记本"]
    row["partial"] = ["ノート"]
    assert replies.feedback_check({}, presentation) is None
    presentation.update(reply_identity=replies.reply_identity(row))
    assert not replies.feedback_check({}, presentation).alternate


def test_short_reply_feedback_requires_original_prompt_and_tiers(monkeypatch):
    row = sample()
    presentation = dict(audio_used=True, options_before_audio=False, reply_before_choices="unlisted")
    monkeypatch.setattr(replies, "find_row", lambda _: row)
    assert replies.feedback_example({}, presentation) is None
    presentation["reply_identity"] = replies.reply_identity(row)
    assert replies.feedback_example({}, presentation) == ("拿了哪两样？", "ノートと本")
    check = replies.feedback_check({}, presentation)
    for tier in replies.TIERS:
        for reply in row[tier]:
            assert check.label(reply + "。") == replies.LABELS[tier]
    assert check.label("没拿本和笔记本") == replies.LABELS["unlisted"]
    for invalid in ("", "！", "本" * 65, "一\n二"):
        assert check.label(invalid) is None
    row["question"] = "改过的问题"
    assert replies.feedback_example({}, presentation) is None
    row = sample()
    row["partial"].append("新说法")
    assert replies.feedback_example({}, presentation) is None
    row = None
    assert replies.feedback_example({}, presentation) is None
    assert replies.report(presentation) == replies.LABELS["unlisted"]


def test_choice_cue_preserves_requested_scope_without_claiming_first_exposure():
    from kanamemory.question_instruction_ui import instruction_view, listening_choice_cue

    q = dict(kind="listening_comprehension", audio_text="うちへいきます", prompt="家へ行きます。",
             input_mode="choice", task="听未练过的新短句回答：什么时候谁来了家里？")
    assert "未练过" not in instruction_view(q)[0]
    assert listening_choice_cue(q) == "请选择 · 什么时候谁来了家里？"
    assert "未练过" in q["task"]
    q.update(kind="grammar_audio_meaning", task="听录音，选出句中关键表达的作用。")
    assert listening_choice_cue(q) == "现在选关键表达的作用。"
    q.update(task="听录音，选出句中关键表达的意思。")
    assert listening_choice_cue(q) == "现在选关键表达的意思。"
    q.update(task="不要直接复述家へ行きます。")
    assert "家へ行きます" not in listening_choice_cue(q)


def test_short_reply_returns_to_the_word_or_speaker_the_choice_actually_tests():
    from kanamemory.question_instruction_ui import instruction_view, listening_choice_cue

    q = dict(kind="listening_comprehension", audio_text="あの店で安い靴を買いました。",
             prompt="音声", input_mode="choice")
    for task in ("词义", "意味"):
        q["task"] = task
        assert instruction_view(q)[0] == "听句 · 选词义"
        assert listening_choice_cue(q) == "现在选句中关键词的意思。"
    q.update(kind="grammar_audio_meaning", prompt="このパン、いくらですか。")
    for task, goal in (
        ("在超市。听录音，A 想知道什么？", "A 想知道什么"),
        ("在餐厅。听录音，A 想做什么？", "A 想做什么"),
        ("听录音，B 的回答是什么意思？", "B 的回答"),
        ("听对话，选出第二句中关键表达的意思。", "第二句"),
    ):
        q["task"] = task
        cue = listening_choice_cue(q)
        assert goal in cue and "超市" not in cue and "パン" not in cue
    q["task"] = "听录音，A 想知道什么时间？"
    assert listening_choice_cue(q) == "现在按原题选答案。"


@pytest.mark.parametrize("kind,task,cue", [
    ("vocab_audio_word", "请听ﾎﾝ选词", "听音 · 选词"),
    ("vocab_audio_meaning", "「本」是什么意思？", "听音 · 选义"),
    ("listening_comprehension", "听未练过的新短句回答：听到「ほん」了吗？", "听句 · 选答案"),
    ("grammar_audio_meaning", "这里的「ホン」是什么意思？", "听句 · 选义"),
])
def test_hidden_listening_cue_compares_written_and_played_forms(kind, task, cue):
    from kanamemory.question_instruction_ui import instruction_view, listening_choice_cue
    from kanamemory.question_kinds.grammar_audio_meaning import shown_before_answer

    question = dict(kind=kind, prompt="本", audio_text="ほん", task=task, input_mode="choice",
                    choices=["本", "日"], answer="本")
    original = deepcopy(question)
    assert instruction_view(question, set()) == (cue, "ui", "", False)
    assert instruction_view(dict(question, answer="日"))[0] == cue
    assert not shown_before_answer(question, "提示", "本：书")
    assert shown_before_answer(question, "这本书是谁的？")
    assert all(word not in listening_choice_cue(question) for word in ("ほん", "ﾎﾝ", "本", "ホン"))
    assert question == original


@pytest.mark.parametrize("tail,goal", [
    ("A 最后说的表达是什么意思？", "A 最后一句是什么意思？"),
    ("B 说的表达表达什么？", "B 是什么意思？"),
    ("你最自然的反应是？", "你最自然的反应是？"),
    ("你该怎么做？", "你该怎么做？"),
    ("整个句子有几个字？", None),
    ("整句话在问什么？", "整句话在问什么？"),
    ("这里的表达在这里是什么意思？", "选义"),
    ("这里的表达起什么作用？", "选作用"),
])
def test_listening_scene_keeps_the_goal_across_a_short_reply(tail, goal):
    from kanamemory.question_instruction_ui import instruction_view, listening_choice_cue
    scene = "在商店门口。"
    q = dict(kind="grammar_audio_meaning", input_mode="choice", prompt="いくらですか。",
             audio_text="いくらですか。", task=scene + "听录音，" + tail)
    if goal is None:
        assert instruction_view(q)[0] == q["task"]
        assert listening_choice_cue(q) == "现在按原题选答案。"
        return
    assert instruction_view(q)[0] == "听句 · " + goal + " · " + scene
    short = listening_choice_cue(q)
    assert scene not in short
    assert (goal if goal.endswith("？") else "作用" if goal == "选作用" else "意思") in short
    q["task"] = "店员说「いくらですか」。听录音，" + tail
    assert instruction_view(q)[0] == "听句 · " + goal
    assert listening_choice_cue(q) == short


def test_only_a_saved_listening_reply_owns_the_unfinished_question():
    from kanamemory.learning_dependencies import has_started_answer
    from kanamemory.learning_replacement import untouched_queued_draft

    heard = dict(presented=True, audio_ok=True, options_before_audio=False, reply_prompt_seen=True)
    for patch in ({}, {"reply_before_choices": None}, {"reply_before_choices": "unknown"},
                  {"reply_before_choices": []}, {"reply_before_choices": "partial", "audio_ok": False},
                  {"reply_before_choices": "partial", "options_before_audio": True}):
        assert not has_started_answer(dict(heard, **patch))
        assert untouched_queued_draft(dict(heard, **patch))
    for tier in replies.LABELS:
        saved = dict(heard, reply_before_choices=tier)
        assert has_started_answer(saved)
        assert not untouched_queued_draft(saved)


def test_deep_shard_and_whole_pack_checks():
    kind = "listening_comprehension"
    row = sample()
    entry = {kind: {"a" * 64: row}}
    value = {"schema_version": 1, "items": {"word:a": entry}}
    assert replies.validate_namespace(value) == value
    for invalid in ({"wrong": ["ﾉｰﾄと本。"]}, {"accepted": []}, {"partial": ["—"]},
                    {"wrong": ["本。"]}, {"question": ""}, {"unknown": []}):
        bad = deepcopy(value)
        bad["items"]["word:a"][kind]["a" * 64].update(invalid)
        with pytest.raises(content_pack.ContentPackError):
            content_pack._validate_shard_value(replies.NAMESPACE, content_pack.WHOLE_KEY, bad)
        with pytest.raises(content_pack.ContentPackError):
            content_pack._validate_shard_value(replies.NAMESPACE, content_pack.ITEM_PREFIX + "word:a",
                                               bad["items"]["word:a"])
    assert replies.find_row({"kind": kind, "audio_text": "本", "input_mode": "choice"}, items={}) is None

