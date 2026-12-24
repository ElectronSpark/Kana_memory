"""答题 (answering one course question, up to the submit): what is written when, what each control does.

The course line shows one question at a time (app.show_learning_question), keeps a draft of what the learner
typed, chose or put together, records the aids used (再看讲解, 显示答案, the tutor) and whether the question's
audio played, and hands the answer to the submit. This file pins that behaviour as it is today, so that moving
the answering state out of the app object cannot change it unseen:

  a. a question whose skip (换一道题) was interrupted between its two writes is finished when it is shown again:
     finalize(rating=None) once, the hand-back to the line, no result page;
  b. the draft's "presented" mark is written after the page is drawn, once per question, and not when drawing
     fails;
  c. the draft: typing is saved at most once per pause, forced out before a submit, on leaving and on Back,
     retried after a locked database with its status text; a block edit is saved at once and leaves the page
     when the saved question is no longer pending;
  d. the aids: 再看讲解 and 显示答案 mark the draft assisted before anything is shown, and the mark stays; the
     audio mark is saved before the page counts the audio as heard, and a failing save leaves it unheard with
     its status text;
  e. a control of an earlier drawing of the same question does nothing (a gap choice, the text field, a block
     edit); the audio button is the app's own and still plays;
  f. Back from 作答设置 to the kept question page, and back from the tutor, shows and saves the current draft,
     the tutor's mark included;
  g. a problem report taken on the question page captures the question state under the same keys and values;
  h. for each input mode a synthetic lesson can reach (choice, typed text, blocks, gaps, the pitch editor, a
     heard question): the page's controls with their texts and style arguments, what each control calls, and
     how often one drawing reads the prompt preferences, the learner's known ids and the enabled kinds.

The answering state is read only through tests/support/course_support.py. Expected values are what the code
does, including what looks odd (each such test says so). Public: synthetic lessons only (ids
"grammar:s5-answer:*", the synthetic pitch and gap lessons of the shared support modules).
"""
import asyncio
import sqlite3
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import feedback_context
from kanamemory import question_readings
from kanamemory import ui_components as u
from kanamemory.app import KanaMemory
from kanamemory.pitch_practice import editor_draft as pitch_editor_draft
from support import course_support as course_line
from support.app_fixtures import elapse_draft_delay, question_app, setup_app  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app, use_real_detail_back  # noqa: F401
from support.native_answer_screen import native_course_screen  # noqa: F401
from support.learning_pitch_controls_support import prepare as prepare_pitch
from support.learning_store_fixtures import item, question
from support.multi_cloze_integration_support import KIND as GAP_KIND, cloze_case, enqueue  # noqa: F401

PREFS = "learning_preferences_v1"
BUSY = "草稿暂未保存（数据库正忙），继续输入或提交时会重试。"
BLOCKS_UNSAVED = "输入未保存，请重试。"
AUDIO_UNSAVED = "语音已播放，但播放状态未保存。请重试；本题尚未评分。"
AUDIO_FAILED = "播放失败，请检查日语语音后重试；本题尚未评分。"
EMPTY_BLOCKS = "按顺序点选词块"
NEEDS_INPUT = "这道旧题需要额外的日文输入。可换题，草稿保留且不计错。"
PROMPT = "今、本を読んでいます。"
CHOICES = ["正在读书", "已经结束"]
HELP = ["再看讲解", "问 AI", "显示答案"]
STATUS_MADE = ("label", "", {"size": 12, "color": u.MUTED})
HELP_MADE = [("row", "", {})] + [("button", caption, {"compact": True, "font_size": 12, "flex": 1})
                                 for caption in HELP]
# The hand-backs to the line a question page can make (the app here has no study path).
HAND_BACKS = ("continue_learning", "continue_added_learning")
SPEAKER = {"compact": True, "width": 52, "height": 52, "font_size": 16, "margin_left": 6, "margin_bottom": 0}


# --- states -----------------------------------------------------------------------------------------------

@pytest.fixture
def app(learning_app):
    return learning_app


def course(app, suffix, kind="grammar_meaning", *, draft=None, **fields):
    """A taught synthetic lesson with one due question of ``kind`` (the kind switched on); returns the question
    as the learner store keeps it."""
    now = app._test_clock[0]
    cid, qid = "grammar:s5-answer:" + suffix, "s5-answer:" + suffix
    app.store.set_setting(PREFS, {"enabled": [kind]})
    learning = app.learning_store
    learning.enroll(item(cid, title="合成" + suffix, abilities=["understanding"]), now=now - timedelta(days=2))
    learning.advance_instruction(cid, "intro_done", now=now - timedelta(days=2))
    learning.advance_instruction(cid, "guide_correct", now=now - timedelta(days=2))
    fields.setdefault("choices", list(CHOICES))
    fields.setdefault("feedback", "合成结果")
    learning.append_questions(question(cid, qid, kind=kind, family="grammar", **fields),
                              now=now - timedelta(days=1))
    if draft is not None:
        learning.save_draft(qid, draft)
    return learning.get_question(qid)


def typed_course(app, suffix="text", **fields):
    """A question answered by typing into a plain text field (a Chinese meaning)."""
    return course(app, suffix, input_mode="text", choices=[], **fields)


def blocks_course(app, suffix="blocks"):
    """A question answered by putting three blocks together."""
    return course(app, suffix, "grammar_reorder", input_mode="reorder", prompt="正在读书",
                  choices=["本を", "読んで", "います"], answer="本を読んでいます")


def heard_course(app, suffix="heard"):
    """A heard-word question: its audio plays first, then one of two written words is chosen."""
    return course(app, suffix, "vocab_audio_word", audio_text="ほん", choices=["本", "日"], answer="本")


def needs_input_course(app, suffix="needs-input", *, draft=None):
    """A typed Japanese question this device cannot complete with its keypad (the answer's kanji are not
    offered): the page offers 换一道题 and 作答设置 instead of 提交."""
    return course(app, suffix, "grammar_cloze", input_mode="text", prompt="（　）へ行きます。", answer="学校",
                  choices=[], draft=draft)


def ask(app, kind="grammar_meaning"):
    """Show the question the learner store answers as the course head for ``kind``, as the line does."""
    head = app.learning_store.current([kind])
    assert head["type"] == "question"
    app.show_learning_question(head)
    return head


def stored_draft(app, qid):
    return app.learning_store.get_question(qid)["draft"]


def test_native_first_listen_unlocks_reorder_and_restores_repeated_blocks(app, native_course_screen, monkeypatch):
    """Use saved listening evidence, UI actions and a remounted draft, never a fabricated pass."""
    from kanamemory import bridge_tasks, course_answer_runtime as runtime, learning_ui, native_answer_ui
    from kanamemory.dispatch_state import recent_rows
    from support.learning_store_fixtures import ready

    port = native_course_screen
    monkeypatch.setattr(learning_ui, "autoplay_prompt", lambda *a, **kw: None)
    monkeypatch.setattr(u, "describe_android", lambda w, name: setattr(w, "description", name))
    monkeypatch.setattr(native_answer_ui, "_description", lambda w: getattr(w, "description", ""))
    app.continue_learning = Mock()
    cid = "grammar:s5-answer:listen"
    lesson = item(cid, abilities=["understanding"])
    order = dict(target=cid, ability="understanding", id="order", facet="repetition", background=[],
                 holdout=False, lines=["またまた来た。"], focus=0, intent="sequence", mode="order",
                 options=["来た。", "また", "また"], solutions=[[1, 2, 0]], why="两次重复。")
    bank = [order, dict(order, id="choice", mode="choice", options=["来了", "没来"],
                        intent="meaning", solutions=[[0]])]
    app.store.set_setting(PREFS, {"enabled": ["grammar_audio_meaning"]})
    when = app._test_clock[0] - timedelta(days=2)
    learning = app.learning_store
    learning.enroll(lesson, now=when)
    ready(learning, cid, when)
    uid = learning.get_unit(cid, "understanding")["unit_id"]

    def cancel_report():
        token = port.screen["token"]
        assert port.bridge.dispatch(token, "@feedback", "click", "")
        assert app.page == "report_editor"
        app.return_from_feedback()
        assert port.screen["token"] != token
        assert not port.bridge.dispatch(token, "@feedback", "click", "")

    def open_audio(attempt, mode):
        history = recent_rows(app.store._db, uid, 5)
        clip = bridge_tasks.select(bank, set(), history, lesson["revision"], attempt)
        assert clip["mode"] == mode, history
        q = bridge_tasks.build(lesson, clip, attempt)
        learning.append_questions(q, now=app._test_clock[0] - timedelta(hours=1))
        ask(app, q["kind"])
        shown = runtime.answer_session(app).question
        assert shown["id"] == q["id"]
        failed = app._learning_listening_options
        failed(shown, failed=True)
        port.bridge.refresh()
        for part in [q["audio_text"], *q["choices"]]:
            assert part not in str(port.screen)
        assert learning.get_question(q["id"])["result"] is None
        runtime.audio_played(app, shown)
        port.bridge.refresh()
        assert all(part in str(port.screen) for part in q["choices"])
        return q

    choice = open_audio(0, "choice")
    assert port.press("来了")
    cancel_report()
    assert port.press("记住了")
    history = recent_rows(app.store._db, uid, 5)
    assert len(history) == 1 and history[0]["bridge_plays"] == 1 and history[0]["question_id"] == choice["id"]
    app._test_clock[0] += timedelta(days=14)
    q = open_audio(1, "order")
    duplicates = [i for i, value in enumerate(q["choices"], 1) if value == "また"]

    def click_description(name):
        node = next(n for n in port.controls() if n.get("description") == name)
        assert port.bridge.dispatch(port.screen["token"], node["id"], "click", "")
        port.bridge.refresh()

    def place(i):
        click_description(f"第 {i} 个词块，また")

    place(duplicates[1])
    cancel_report()
    assert stored_draft(app, q["id"])["parts"] == ["また"]
    ask(app, q["kind"])
    port.bridge.refresh()
    assert any(n.get("description") == f"第 {duplicates[1]} 个词块，已移入句子" for n in port.controls())
    place(duplicates[0])
    click_description("第 1 个位置，また，点按放回")
    place(duplicates[1])
    assert port.press("更多")
    port.bridge.refresh()
    assert port.press("重置")
    port.bridge.refresh()
    place(duplicates[0])
    place(duplicates[1])
    assert port.press("来た。")
    port.bridge.refresh()
    assert port.press("提交")
    assert learning.get_question(q["id"])["result"]["correct"]
    cancel_report()
    assert port.press("记住了")
    assert [r["question_id"] for r in recent_rows(app.store._db, uid, 5)] == [choice["id"], q["id"]]


@pytest.mark.parametrize("mode", ["choice", "tap", "keyboard", "reorder", "multi_cloze"])
def test_android_unknown_is_in_dock_and_records_reveal(app, native_course_screen, mode, request):
    from kanamemory.learning.service import LearningViewService
    from kanamemory.spelling_input import TAP

    port = native_course_screen
    if mode == "tap":
        LearningViewService(app.store, app.learning_store).set_spelling_mode(TAP)
        q = course(app, "tap-recall", "vocab_recall", input_mode="text", prompt="打扰了；告辞了",
                   task="写本课单词。", answer="しつれいします", choices=[])
    elif mode == "keyboard":
        q = typed_course(app, "keyboard-reveal")
    elif mode == "reorder":
        q = blocks_course(app, "blocks-reveal")
    elif mode == "multi_cloze":
        case = request.getfixturevalue("cloze_case")
        app.store, app.learning_store = case.store, case.learning
        app.store.set_setting(PREFS, {"enabled": [GAP_KIND]})
        q = enqueue(case, "gap-reveal")
    else:
        q = course(app, "choice-reveal")
    ask(app, q["kind"])

    def dock_buttons(nodes):
        for node in nodes:
            if node["kind"] == "button":
                yield node
            yield from dock_buttons(node.get("children", ()))

    token = port.screen["token"]
    pinned = [node for node in port.screen["dock"] if node.get("pin")]
    buttons = list(dock_buttons(pinned))
    reveal, = [node for node in buttons if node["text"] == "不知道"]
    assert reveal["enabled"] and reveal["style"] != "primary"
    if mode == "tap":
        assert [node["text"] for node in buttons][-3:] == ["更多", "不知道", "提交"]
        toolbar, = [row for row in port.screen["dock"]
                    if any(b["text"] == "换一组" for b in dock_buttons([row]))]
        assert [b["text"] for b in dock_buttons([toolbar])] == ["点选拼写 ▾", "换一组", "清空", "退格"]
        assert port.press("し")
    if mode == "keyboard":
        assert port.press("更多")
    port.bridge.refresh()
    labels = [node.get("text") for node in port.controls()]
    assert labels.count("不知道") == 1 and "显示答案" not in labels
    assert port.press("不知道")
    assert app.page == "learning_feedback"
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["assisted"] and result["outcome"] == "revealed"
    assert not port.bridge.dispatch(token, reveal["id"], "click", "")


@pytest.mark.parametrize("entered", ["", "ど"])
def test_native_reveal_shows_the_completed_dialogue_and_keeps_unscored_recall(
        app, native_course_screen, entered, monkeypatch):
    from json import dumps

    port = native_course_screen
    prompt = "A：ありがとうございます。\nB：（　）いたしまして。"
    explanation = prompt.replace("（　）", "どう") + "\n开头是带长音的两拍「どう」。"
    start = prompt.index("（　）")
    meta = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="partial_segment_completion",
                context_id="thanks", background_ids=[], target_spans=[dict(start=start, end=start+3, quote="（　）")])
    q = course(app, "thanks", "vocab_usage", input_mode="text", prompt=prompt, choices=[], practice=meta,
               task="按「どう｜いたし｜まして」三段结构，只填入开头缺失的 2 个平假名（注意长音）。",
               answer="どう", accepted_answers=["どう"], feedback=explanation)

    def texts():
        port.bridge.refresh()
        return [node["text"] for node in port.controls() if node.get("text")]

    ask(app, q["kind"])
    assert explanation not in texts()
    if entered:
        field = next(n for n in port.controls() if n["kind"] == "field" and n.get("answer"))
        assert port.bridge.dispatch(port.screen["token"], field["id"], "edit",
                                    dumps({"text": entered, "composing_start": -1}))
    assert port.press("不知道")
    saved = app.learning_store.get_question(q["id"])
    assert saved["result"]["outcome"] == "revealed" and saved["result"]["answered_text"] == entered
    for reopened in (False, True):
        if reopened:
            ask(app, q["kind"])
        shown = texts()
        assert "已显示答案" in shown[0] and "回答错误" not in "".join(shown)
        assert shown.index("参考答案") < shown.index("どう") < shown.index(explanation) < shown.index("收起讲解")
        assert shown.count(explanation) == 1 and "听整句" in shown
        assert ("我的回答：" in shown) == bool(entered)
        assert not entered or entered in shown
        assert port.press("收起讲解") and explanation not in texts()
        assert port.press("展开讲解") and texts().count(explanation) == 1
        assert port.press("遮住答案再想一次")
        hidden = texts()
        assert prompt in hidden and "どう" not in "".join(hidden) and "保存并继续" not in hidden
        assert port.press("核对并返回结果") and texts() == shown
        assert app.learning_store.get_question(q["id"]) == saved and not app.learning_store.history()
    course_line.record_entries(app, monkeypatch, real=False, names=("_queue_learning_questions", "continue_learning"))
    assert port.press("保存并继续")
    assert len(app.learning_store.history()) == 1


@pytest.mark.parametrize("mode", ["text", "reorder", "multi_cloze"])
def test_real_native_answer_round_trip_and_report_cancel(app, native_course_screen, mode, request):
    import json

    port = native_course_screen
    if mode == "text":
        row = typed_course(app, "native-typing")
    elif mode == "reorder":
        row = blocks_course(app, "native-reorder")
    else:
        case = request.getfixturevalue("cloze_case")
        app.store, app.learning_store = case.store, case.learning
        app.store.set_setting(PREFS, {"enabled": [GAP_KIND]})
        row = enqueue(case, "native")
    ask(app, row["kind"])
    assert port.screen["route"] == "learning_question"
    showing = port.screen["token"]
    if mode == "text":
        field = next(node for node in port.controls() if node["kind"] == "field")
        assert field["answer"] is True
        assert port.bridge.dispatch(showing, field["id"], "edit", json.dumps({"text": "正在", "composing_start": 0}))
        assert port.press("提交")
        assert app.learning_store.get_question(row["id"])["result"] is None
        assert port.bridge.dispatch(showing, field["id"], "edit", json.dumps({"text": "正在", "composing_start": -1}))
    elif mode == "reorder":
        assert port.press("本を")
    else:
        assert port.press("は")
    assert port.bridge.dispatch(showing, "@feedback", "click", "")
    assert app.page == "report_editor"
    app.return_from_feedback()
    assert port.restores == [port.frame] and port.screen["route"] == "learning_question"
    assert port.screen["token"] != showing
    assert not port.bridge.dispatch(showing, "@feedback", "click", "")
    if mode == "text":
        kept = next(node for node in port.controls() if node["kind"] == "field")
        assert kept["id"] == field["id"] and kept["text"] == "正在"
        assert port.bridge.dispatch(port.screen["token"], kept["id"], "edit", json.dumps({"text": "正在读书"}))
    elif mode == "reorder":
        assert stored_draft(app, row["id"])["parts"] == ["本を"]
        assert port.press("読んで") and port.press("います")
    else:
        assert stored_draft(app, row["id"])["cloze_state"]["values"] == {"slot1": "は"}
        assert port.press("へ")
    assert port.press("提交")
    result = app.learning_store.get_question(row["id"])["result"]
    assert result["correct"] and port.screen["route"] == "learning_feedback"
    ratings = [(node["text"], node["style"]) for node in port.controls()
               if node.get("style") in {"again", "hard", "good", "easy"}]
    assert ratings == [("很轻松", "easy"), ("记住了", "good"), ("再学一次", "again"), ("有些困难", "hard")]
    assert any(node.get("style") == "result_correct" for node in port.controls())
    app.continue_learning = Mock()
    assert port.press("记住了")
    assert app.learning_store.get_question(row["id"])["status"] == "completed"


@pytest.mark.parametrize("kind", ["vocab_usage", "grammar_cloze"])
def test_native_typed_gap_shares_the_inline_editor_and_compact_help(app, native_course_screen, monkeypatch, kind):
    from json import dumps

    from kanamemory import inline_gap_ui
    from kanamemory.answer_input import SETTING

    port = native_course_screen
    app.store.set_setting(SETTING, {"system_japanese": False})
    vocab = kind == "vocab_usage"
    task = "用本课表示“来”的单词补全，用词典形，可写汉字或假名。" if vocab else "用假名补全句子。"
    practice = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family=kind, context_id="station",
                    background_ids=[], target_spans=[dict(start=4, end=7, quote="（　）")])
    q = course(app, "native-gap-cue", kind, input_mode="text", prompt="姉が駅に（　）。", task=task, choices=[],
               answer="来る", accepted_answers=["来る", "くる"], practice=practice)
    ask(app, kind)
    port.bridge.refresh()

    nodes = list(port.controls())
    assert all("补一处" not in node.get("text", "") for node in nodes)
    field = next(node for node in nodes if node["kind"] == "field")
    assert field["answer"] and field["inline"] and field["latin"]
    assert field["hint"] == "罗马音" and field["focus"] == "editor"
    flow = next(node for node in nodes if field in node.get("children", ()))
    assert flow["kind"] == "flow"
    assert "".join(cell["text"] for cell in flow["children"] if cell is not field) == "姉が駅に。"
    assert all(cell["size"] >= 24 for cell in flow["children"] if cell is not field)
    if vocab:
        cue = next(node for node in nodes if node.get("text") == "来 · 用词典形")
        format_cue = next(node for node in nodes if node.get("text") == "本课写法或假名")
        assert cue["bold"] and cue["size"] > format_cue["size"]
        assert nodes.index(cue) < nodes.index(format_cue)
    for caption in ("怎么答", "收起说明"):
        help_button = next(node for node in port.controls() if node.get("text") == caption)
        assert help_button["style"] == "answer_help" and help_button["size"] == 12
        assert port.press(caption)
        assert any(node.get("id") == field["id"] for node in port.controls())
        assert all("来る" not in node.get("text", "") for node in port.controls())
    assert app.learning_store.get_question(q["id"])["task"] == task
    monkeypatch.setattr(inline_gap_ui, "selection", Mock(side_effect=AssertionError("hidden editor selection")))
    monkeypatch.setattr(inline_gap_ui, "replace_edit", Mock(side_effect=AssertionError("hidden editor replacement")))

    def visible_field():
        port.bridge.refresh()
        return next(node for node in port.controls() if node.get("id") == field["id"])

    def edit(text, start, end):
        assert port.bridge.dispatch(port.screen["token"], field["id"], "edit",
                                    dumps({"text": text, "start": start, "end": end}))
        return visible_field()

    # Full-buffer bursts and incremental native edits must converge.
    for prefix in ("oy", "oyasu", "oyasumina", "oyasuminasai"):
        burst = edit(prefix, len(prefix), len(prefix))
    assert burst["text"] == "おやすみなさい"
    assert port.press("清空")
    assert edit("ku", 2, 2)["text"] == "く"
    converted = edit("くru", 3, 3)
    assert (converted["text"], converted["selectionStart"], converted["selectionEnd"]) == ("くる", 2, 2)
    assert port.press("⌫")
    assert visible_field()["text"] == "く"
    assert edit("😀くru。", 5, 5)["text"] == "😀くる。"
    edit("😀くる。", 2, 3)
    assert port.press("⌫")
    deleted = visible_field()
    assert (deleted["text"], deleted["selectionStart"], deleted["selectionEnd"]) == ("😀る。", 2, 2)
    assert port.press("⌫")
    assert visible_field()["text"] == "る。"
    assert port.press("清空")
    cleared = visible_field()
    assert (cleared["text"], cleared["selectionStart"], cleared["selectionEnd"]) == ("", 0, 0)

    def composing(raw, first=0):
        end = len(raw.encode("utf-16-le")) // 2
        assert port.bridge.dispatch(port.screen["token"], field["id"], "edit", dumps(
            dict(text=raw, start=end, end=end, composing_start=first, composing_end=end)))
        return visible_field()

    for length in range(1, 11):
        raw = "shirimasen"[:length]
        current = composing(raw)
        assert current["romajiSource"] == raw
    assert current["text"] == "しりません"
    assert composing("shirimasena")["text"] == "しりませな"
    assert edit("shirimasena", 11, 11)["text"] == "しりませな"
    assert port.press("清空")
    assert composing("😀shi", 2)["text"] == "😀し"
    assert composing("😀sh", 2)["text"] == "😀"
    assert port.press("清空")
    assert composing("ku")["text"] == "く"
    assert port.press("⌫")
    assert visible_field()["text"] == ""
    assert "romajiSource" not in composing("くる")
    assert port.press("提交")
    assert app.page == "learning_question"
    assert port.press("清空")
    assert composing("kuru")["text"] == "くる"
    assert port.press("提交")
    assert app.page == "learning_feedback"
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


@pytest.mark.parametrize("action", ["提交", "done", "固定假名"])
def test_native_transform_uses_complete_romaji_while_keyboard_is_composing(app, native_course_screen, action):
    from json import dumps

    port = native_course_screen
    q = course(app, "ime-transform", "grammar_transform", input_mode="text", prompt="もう食べる。",
               task="只把「食べる」改为礼貌非过去，写出动词即可。", choices=[],
               answer="食べます", accepted_answers=["食べます", "たべます"])
    ask(app, q["kind"])
    token = port.screen["token"]

    def editor():
        return next(node for node in port.controls() if node["kind"] == "field")

    field = editor()
    assert not field["inline"] and not field["readonly"]

    def compose(text, first=0, **changes):
        end = len(text)
        event = dict(text=text, start=end, end=end, composing_start=first, composing_end=end)
        event.update(changes)
        assert port.bridge.dispatch(token, field["id"], "edit", dumps(event))
        port.bridge.refresh()

    # A full word can still be selected for a candidate. A change of selection
    # without a change of spelling must invalidate the previous preview.
    compose("tabemasu")
    for text, changes in [("tabemasu", {"start": 0}), ("tabemasu", {"composing_end": -1}),
                          ("たべます", {}), ("食べmasu", {}), ("tabemas", {}), ("tabemsj", {})]:
        compose(text, **changes)
        assert port.press("提交")
        assert app.learning_store.get_question(q["id"])["result"] is None
        assert stored_draft(app, q["id"])["answer"] == text

    compose("tabemasu")
    assert editor()["text"] == "tabemasu"
    assert any(node.get("text") == "たべます" for node in port.controls())
    if action == "固定假名":
        course_line.answer_field(app)._impl = SimpleNamespace(native=Mock())
        assert port.press("固定假名")
        assert editor()["text"] == "たべます" and editor()["forceText"]
        assert app.learning_store.get_question(q["id"])["result"] is None
        assert port.press("提交")
    elif action == "done":
        assert port.bridge.dispatch(token, field["submit"], "click", "")
    else:
        assert port.press("提交")

    assert app.page == "learning_feedback"
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and result["answered_text"] == "たべます"
    assert not port.bridge.dispatch(token, field["id"], "edit", dumps({"text": "tabemasu"}))
    assert not port.bridge.dispatch(token, field["submit"], "click", "")


@pytest.mark.parametrize("surface", ["kana", "practice_deck"])
@pytest.mark.parametrize("use_done", [False, True])
def test_native_romaji_runs_the_judge_only_after_ime_commit(app, native_course_screen, monkeypatch, surface, use_done):
    from json import dumps

    from kanamemory.answer_input_ui import INCOMPLETE_IME
    from kanamemory.arrangement.model import Credit, DeckItem, PracticeEffect, StateRef
    from kanamemory.arrangement.services.practice_deck import PracticeDeck
    from kanamemory.arrangement.sources.deck_kana import KanaDeckLane
    from kanamemory.domain import Question
    from support import kana_support as kana

    port = native_course_screen
    question = Question("kana:synthetic:shi", "kana_romaji", "hiragana", "し", "shi",
                        metadata={"kana_symbol": "し", "romaji": "shi", "content_version": "test"})
    if surface == "kana":
        monkeypatch.setattr(View, "_impl", Mock(), raising=False)
        monkeypatch.setattr("kanamemory.app.current_platform", "android")
        kana.set_session_id(app, app.store.start_session([question]))
        kana.set_questions(app, [question])
        app.show_question()
        expected = kana.question(app).answer
        caption = "提交答案"
    else:
        item = DeckItem(StateRef.kana(question.content_id, "kana_romaji", "hiragana"), question.to_dict())
        exposure = Mock()
        deck = PracticeDeck([item], questions=KanaDeckLane(app.store), exposure=exposure,
                            credit=Mock(classify=Mock(return_value=Credit.PRACTICE)),
                            sitting=Mock(record=Mock(return_value=PracticeEffect.NONE)))
        assert KanaMemory.show_practice_deck(app, deck)
        expected = question.answer
        caption = "提交"

    field = next(item for item in port.controls() if item["kind"] == "field")
    bridge, token = port.bridge, port.screen["token"]
    button = next(item["id"] for item in port.controls() if item.get("text") == caption)
    submit = field["submit"] if use_done else button
    assert bridge.dispatch(token, field["id"], "edit", dumps({"text": expected, "composing_start": 0}))
    assert bridge.dispatch(token, submit, "click", "")
    assert port.screen["token"] == token
    assert any(item.get("text") == INCOMPLETE_IME for item in port.controls())
    if surface == "practice_deck":
        exposure.record.assert_not_called()
    assert bridge.dispatch(token, field["id"], "edit", dumps({"text": expected, "composing_start": -1}))
    assert not any(item.get("text") == INCOMPLETE_IME for item in port.controls())
    assert bridge.dispatch(token, submit, "click", "")
    assert not bridge.dispatch(token, submit, "click", "")
    if surface == "kana":
        assert port.screen["route"] == "feedback"
    else:
        assert deck.correct == 1
        exposure.record.assert_called_once()


def with_loop(app):
    """The app gets an event loop that can arm timers (a Mock): typing then waits for a pause."""
    app.loop.call_later = Mock()


def draft_timers(app):
    from kanamemory.draft_debounce import DEFAULT_DELAY
    return [call for call in app.loop.call_later.call_args_list if call.args and call.args[0] == DEFAULT_DELAY]


def made(app, *kinds):
    """(kind, text, keyword arguments) of the page's recorded controls, only ``kinds`` when given."""
    return [entry for entry in course_line.page_made_with(app) if not kinds or entry[0] in kinds]


def gap_app(app, case, monkeypatch):
    """The app on the synthetic gap lesson's stores, its buttons carrying a style as native ones do."""
    button = u.button
    monkeypatch.setattr(u, "button", lambda text, handler, **kw: button(text, handler, **dict(kw, style=SimpleNamespace())))
    monkeypatch.setattr(app, "store", case.store)
    monkeypatch.setattr(app, "learning_store", case.learning)
    app._test_clock[0] = case.when
    case.store.set_setting(PREFS, {"enabled": [GAP_KIND]})
    return enqueue(case)


def ask_gap(app, case):
    head = case.learning.current([GAP_KIND], now=case.when)
    app.show_learning_question(head)
    return head


def old_controls(app):
    """The pressable controls of the page drawn now, by caption (kept before the page is drawn again)."""
    return {view.text: view for view in course_line.controls(app)}


# --- a. an interrupted skip -----------------------------------------------------------------------------

def test_a_question_whose_skip_was_interrupted_is_finished_when_shown_and_no_result_page_opens(app, monkeypatch):
    """A skip (换一道题) writes submit(outcome cancelled) and then finalize; when only the first write happened,
    showing the question again finishes it with finalize(rating=None) once and hands back to the line with
    continue_added_learning(); nothing is drawn, no result page is asked for; the history row has no rating and
    is not scheduled, and the lesson's due time stays as it was."""
    q = course(app, "skip")
    due = app.learning_store.get_unit(q["target_id"], "understanding")["due_at_utc"]
    app.learning_store.submit(q["id"], "", correct=None, outcome="cancelled")
    row = app.learning_store.get_question(q["id"])
    head = {"type": "question", "question": row, "draft": row["draft"], "result": row["result"]}
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=HAND_BACKS + ("show_learning_feedback",), log=log)
    app.show_learning_question(head)
    assert course_line.calls(log) == [("finalize", (q["id"],), {"rating": None}), ("continue_added_learning", (), {})]
    assert app.learning_store.get_question(q["id"])["status"] == "completed"
    [event] = app.learning_store.history()
    assert (event["question_id"], event["rating"], event["scheduled"], event["answer"]["outcome"]) == (
        q["id"], None, False, "cancelled")
    assert app.learning_store.get_unit(q["target_id"], "understanding")["due_at_utc"] == due
    assert course_line.course_question(app) is row
    assert course_line.answer_draft(app) == row["draft"] and course_line.answer_draft(app) is not row["draft"]


def test_the_skip_writes_the_cancelled_answer_then_finishes_it_then_hands_back(app, monkeypatch):
    """换一道题 on a question this device cannot answer: submit(id, the draft's answer, correct=None,
    outcome="cancelled"), then finalize(id, rating=None), then continue_added_learning(); nothing is drawn."""
    q = needs_input_course(app, draft={"answer": "がっ"})
    ask(app, "grammar_cloze")
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=HAND_BACKS, log=log)
    course_line.press(app, "换一道题")
    assert course_line.calls(log) == [("submit", (q["id"], "がっ"), {"correct": None, "outcome": "cancelled"}),
                                      ("finalize", (q["id"],), {"rating": None}), ("continue_added_learning", (), {})]


def test_the_skip_does_nothing_once_the_device_can_answer_the_question(app, monkeypatch):
    """When the system Japanese keyboard was switched on after the page was drawn (for a question passing
    rule T9), 换一道题 writes nothing."""
    from kanamemory.answer_input import SETTING
    from kanamemory.answer_policy import kana_answer
    monkeypatch.setattr(kana_answer, "has_kana_answer", lambda q, policy=None: True)
    needs_input_course(app)
    ask(app, "grammar_cloze")
    app.store.set_setting(SETTING, {"system_japanese": True})
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=HAND_BACKS, log=log)
    course_line.press(app, "换一道题")
    assert log == []


@pytest.mark.parametrize("prompt,task,marked,family,scope", [
    ("A：誰が来ますか。\nB：［山田さんは］来ます。",
     "请把方括号里的「山田さんは」改成焦点主语写法，只输出改后的「山田さん＋助词」。",
     "［山田さんは］", "focus_subject_particle_rewrite", "只写主语和助词"),
    ("駅に本があります。", "换一个名词，写出改后的“名词＋が＋动词”部分。",
     "駅に本があります。", "form_transformation", "写名词、が和动词"),
    ("水を買います。", "只把动词改成礼貌否定。", "買います", "form_transformation", "只写改后的动词"),
    ("昨日は勉強しません。", "改成过去否定，只写「する」对应的部分。",
     "しません", "grammar_transform", "只写改后的动词"),
    ("猫ではありません。", "改为礼貌过去否定，只写「ではありません」部分。",
     "猫ではありません。", "form_transformation", "只写改后的部分"),
])
def test_reviewed_rewrite_keeps_source_and_only_uses_the_declared_range(prompt, task, marked, family, scope):
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.question_control_help import control_help, instruction_view
    from kanamemory.question_presentation import marked_rewrite_scope
    from support.learning_practice_policy_support import raw

    q = dict(raw("rewrite", mode="text", scaffold="retrieval", family=family),
             kind="grammar_transform", prompt=prompt, task=task, family="grammar")
    at = prompt.index(marked)
    q["practice"]["target_spans"] = [dict(start=at, end=at + len(marked), quote=marked)]
    assert instruction_view(q)[0] == task and _field_scope(q) == scope
    assert control_help(q, task) == marked_rewrite_scope(q)[1]
    assert _field_scope(dict(q, answer="別", accepted_answers=[])) == scope
    for change in (dict(task=task + "也可写整句。"), dict(prompt_visible=False), dict(guided=True),
                   dict(practice=dict(q["practice"], reviewed=False)), dict(practice=None)):
        assert marked_rewrite_scope({**q, **change}) is None


@pytest.mark.parametrize("task,prompt,expected", [
    ("把「高い山」改成表示“山有多高”的名词短语。", "高い山", "写整个名词短语"),
    ("把两句连成一句，只写出「近いです」改后的形式。", "近いです。静かです。", "只写改后的部分"),
    ("把第二句改成推测，写出改后的第二句。", "雨です。寒いです。", "只写改后的第二句"),
    ("加上比较基准「昨日」，只写出加在「暑い」前面的部分。", "今日は暑いです。", "只写引文前面的部分"),
    ("改写句子，写出「本を」后面改好的部分。", "本を買います。", "只写引文后面的部分"),
    ("把「早い」变成修饰「走る」的形式，写出这个形式。", "私は走る。", "只写修饰语"),
    ("换一种说法（只写改后部分，用假名）。", "水を飲む。", "只写改后的部分 · 假名"),
])
def test_local_rewrite_bounds_preserve_task_and_do_not_consult_answer(task, prompt, expected):
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.question_control_help import control_help, instruction_view
    from kanamemory.question_presentation import marked_rewrite_scope
    from support.learning_practice_policy_support import raw

    q = dict(raw("portion", mode="text", scaffold="retrieval", family="form_transformation"),
             kind="grammar_transform", prompt=prompt, task=task, family="grammar")
    q["practice"]["target_spans"] = [dict(start=0, end=len(prompt), quote=prompt)]
    assert instruction_view(q)[0] == task and _field_scope(q) == expected
    assert control_help(q, task) and _field_scope(dict(q, answer="", accepted_answers=[])) == expected
    for change in (dict(task="可以写整句或" + task), dict(prompt_visible=False), dict(personal_rubric=True),
                   dict(practice=dict(q["practice"], reviewed=False)), dict(practice=None)):
        assert marked_rewrite_scope({**q, **change}) is None


def test_tail_rewrite_requires_a_marked_final_term():
    from kanamemory.question_presentation import marked_rewrite_scope
    from support.learning_practice_policy_support import raw

    prompt = "これを聞きます。"
    q = dict(raw("tail", mode="text", scaffold="cued", family="form_transformation"),
             kind="grammar_transform", prompt=prompt, task="用请求的说法，只写「聞く」到句尾的部分。", family="grammar")
    for term in (prompt, "これ", "聞きます"):
        at = prompt.index(term)
        q["practice"]["target_spans"] = [dict(start=at, end=at + len(term), quote=term)]
        if term == "聞きます":
            assert marked_rewrite_scope(q)[0] == "只写指定处到句尾"
        else:
            assert marked_rewrite_scope(q) is None


def test_complete_frame_requires_a_matching_source_and_retains_the_original_instructions():
    from kanamemory.question_control_help import instruction_view
    from kanamemory.question_presentation import response_operation
    from support.learning_practice_policy_support import raw

    prompt = "この庭は静かです。"
    task = "用「静か」修饰「庭」，改「ここは…庭です」。"
    q = dict(raw("frame", mode="text", scaffold="retrieval", family="form_transformation"),
             kind="grammar_transform", prompt=prompt, task=task, family="grammar")
    q["practice"]["target_spans"] = [dict(start=0, end=len(prompt), quote=prompt)]
    assert response_operation(q) == "write_sentence"
    assert instruction_view(q)[0] == "整句 · " + task
    for change in (dict(task=task.replace("庭", "部屋")), dict(prompt_visible=False), dict(guided=True),
                   dict(task="只需改一个词或写整句。"), dict(task="不用改写整句。"),
                   dict(practice=dict(q["practice"], reviewed=False)), dict(practice=None)):
        assert response_operation({**q, **change}) is None


def test_single_arrow_gap_keeps_the_unchanged_part_of_a_compound_in_the_answer(app):
    from kanamemory.question_presentation import typed_gap_parts
    from support.learning_practice_policy_support import raw

    prompt = "運動する → （　）"
    task = "只把する部分变成て形，写完整表达。"
    meta = raw("movement", mode="text", scaffold="cued", family="form_transformation")["practice"]
    meta["target_spans"] = [dict(start=0, end=4, quote="運動する")]
    q = course(app, "movement", "grammar_transform", prompt=prompt, task=task, choices=[],
               input_mode="text", answer="うんどうして", accepted_answers=["うんどうして"], practice=meta)
    ask(app, q["kind"])
    assert typed_gap_parts(q) == ("運動する → ", "（　）", "")
    assert "补一处 · " + task in course_line.texts(app)
    assert "怎么答" in course_line.captions(app)
    for change in (dict(task=task + "也可写整句。"), dict(prompt="運動する → （　）（　）"),
                   dict(practice=dict(meta, reviewed=False)), dict(requires_audio=True)):
        assert not typed_gap_parts({**q, **change})
    course_line.type_into(course_line.answer_field(app), "undoushite")
    course_line.press(app, "提交")
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


@pytest.mark.parametrize("kind,prompt,task,answer", [
    ("vocab_usage", "私は電車の（　）を買いました。", "用本课表示“车票”的单词补全，用假名作答。", "きっぷ"),
    ("grammar_cloze", "佐藤さんは学生（　）。", "用假名补全句子。", "ではありません"),
    ("grammar_transform", "本を（　）。", "补全句子：打算读", "よもうとおもいます"),
    ("grammar_cloze", "A：先生のですか。\nB：いいえ、（　）います。",
     "用平假名补全表示“不对、不是”的礼貌表达前半部分（词尾「います」已给出，勿重复输入）。", "ちが"),
])
def test_inline_gap_switches_back_to_romaji_and_accepts_tap_spelling(
        app, native_course_screen, kind, prompt, task, answer):
    from json import dumps

    from kanamemory.spelling_input import beats, course_readings

    port = native_course_screen
    start = prompt.index("（　）")
    practice = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family=kind, context_id="gap",
                    background_ids=[], target_spans=[dict(start=start, end=start + 3, quote="（　）")])
    q = course(app, "gap-modes", kind, input_mode="text", prompt=prompt, task=task, choices=[],
               answer=answer, accepted_answers=[answer], practice=practice)
    assert course_readings(q) == course_readings(q, inline=True)
    for change in (dict(choices=["あ", "い"]), dict(prompt=prompt + "（　）"), dict(requires_audio=True),
                   dict(answer="123", accepted_answers=["123"])):
        assert course_readings({**q, **change}, inline=True) is None
    ask(app, kind)

    def field():
        return next(n for n in port.controls() if n["kind"] == "field")

    def tap(label):
        assert port.press(label), label
        port.bridge.refresh()

    editor = field()["id"]
    assert field()["inline"]
    for _ in range(2):
        for label in ("键盘输入 ▾", "假名表", "浊音", "小字", "符号", "假名表 ▾", "点选拼写"):
            tap(label)
        assert field()["readonly"] and field()["focus"] == "none"
        assert editor not in port.screen["inputs"]
        tap("点选拼写 ▾")
        tap("键盘输入")
        assert not field()["readonly"] and field()["focus"] == "editor" and field()["id"] == editor
        assert port.bridge.dispatch(port.screen["token"], editor, "edit",
                                    dumps(dict(text="ki", start=2, end=2, composing_start=0, composing_end=2)))
        port.bridge.refresh()
        assert field()["text"] == "き"
        tap("清空")
        assert field()["text"] == "" and "romajiSource" not in field()
    tap("键盘输入 ▾")
    tap("点选拼写")
    for key in beats(answer):
        if not any(n["kind"] == "button" and n.get("text") == key for n in port.controls()):
            tap("换一组")
        tap(key)
    assert field()["text"] == answer
    tap("提交")
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


@pytest.mark.parametrize("default_tap", [False, True])
def test_controlled_dialogue_inline_spelling_switch_resume_and_submit(app, native_course_screen, default_tap):
    from json import dumps

    from kanamemory.learning.service import LearningViewService
    from kanamemory.spelling_input import TAP, course_readings

    port = native_course_screen
    if default_tap:
        LearningViewService(app.store, app.learning_store).set_spelling_mode(TAP)
    kind = "controlled_sentence_production"
    prompt = "A：もう帰るね。\nB：（　）。"
    meta = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family=kind,
                context_id="bye", background_ids=[], target_spans=[dict(start=0, end=len(prompt), quote=prompt)])
    q = course(app, "dialogue-tap", kind, prompt=prompt, task="补全句子：回头见", choices=[],
               input_mode="text", answer="じゃあ、また", accepted_answers=["じゃあ、また", "じゃ、また", "またね"],
               strict=True, practice=meta)
    assert course_readings(q, inline=True)[0] == ["じゃあまた", "じゃまた", "またね"]
    for change in (dict(requires_audio=True), dict(prompt="（　）と（　）"), dict(prompt="挨拶"),
                   dict(answer="123", accepted_answers=["123"]), dict(input_mode="choice")):
        assert course_readings({**q, **change}, inline=True) is None
    ask(app, kind)

    def field():
        return next(node for node in port.controls() if node["kind"] == "field")

    def tap(label):
        assert port.press(label)
        port.bridge.refresh()

    def enter(key):
        if not any(node.get("text") == key and node["kind"] == "button" for node in port.controls()):
            tap("换一组")
        tap(key)

    assert field()["inline"] and field()["readonly"] == default_tap
    if not default_tap:
        tap("键盘输入 ▾")
        tap("点选拼写")
    assert field()["readonly"] and field()["focus"] == "none"
    enter("じゃ")
    assert field()["text"] == "じゃ"
    tap("退格")
    assert field()["text"] == ""
    enter("じゃ")
    tap("清空")
    tap("点选拼写 ▾")
    tap("键盘输入")
    assert not field()["readonly"] and field()["hint"] == "罗马音"
    assert port.bridge.dispatch(port.screen["token"], field()["id"], "edit",
                                dumps(dict(text="ja", start=2, end=2, composing_start=0, composing_end=2)))
    port.bridge.refresh()
    assert field()["text"] == "じゃ"
    tap("清空")
    assert not field()["text"]
    tap("键盘输入 ▾")
    tap("点选拼写")
    enter("じゃ")
    assert field()["text"] == "じゃ"
    assert app.flush_learning_draft() is not False
    draft = stored_draft(app, q["id"])
    assert draft.get("spelling_mode") == TAP and draft["answer"] == "じゃ", draft
    ask(app, kind)
    assert field()["readonly"] and field()["text"] == "じゃ"
    assert "不知道" in [n.get("text") for n in port.controls()]
    for key in ("あ", "ま", "た"):
        enter(key)
    assert field()["text"] == "じゃあまた"
    tap("提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and result["answered_text"] == "じゃあまた"


def test_controlled_gap_preserves_legacy_keyboard_draft_under_tap_default(app, native_course_screen):
    from kanamemory.learning.service import LearningViewService
    from kanamemory.spelling_input import TAP

    LearningViewService(app.store, app.learning_store).set_spelling_mode(TAP)
    kind = "controlled_sentence_production"
    course(app, "gap-old-keyboard", kind, prompt="A：帰るね。\nB：（　）。", task="补全句子：回头见",
           input_mode="text", choices=[], answer="またね", draft={"answer": "mata"})
    ask(app, kind)
    field = next(node for node in native_course_screen.controls() if node["kind"] == "field")
    assert field["inline"] and not field["readonly"] and field["text"] == "また"
    assert any(node.get("text") == "键盘输入" for node in native_course_screen.controls())


def test_dialogue_scope_preserves_the_greeting_and_only_submits_the_marked_blank(app):
    from kanamemory.question_presentation import typed_gap_parts

    prompt = "A：すみません、このバスですか。\nB：いいえ、（　）。"
    task = "乘客问错了车，请用本课表达礼貌回答“不是的”（可用汉字或平假名）。"
    at = prompt.index("（　）")
    meta = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="novel_dialogue_application",
                context_id="bus", background_ids=[], target_spans=[dict(start=at, end=at + 3, quote="（　）")])
    q = course(app, "bus", "controlled_sentence_production", prompt=prompt, task=task, choices=[],
               input_mode="text", answer="ちがいます", accepted_answers=["ちがいます"], practice=meta)
    ask(app, q["kind"])
    assert typed_gap_parts(q) == (prompt[:at], "（　）", "。")
    assert "补一处 · " + task in course_line.texts(app)
    assert "怎么答" in course_line.captions(app)
    for change in (dict(prompt=prompt.replace("すみません", "（　）")), dict(task=task + "请写整句。"),
                   dict(practice=dict(meta, target_spans=[dict(start=0, end=1, quote="A")])),
                   dict(practice=dict(meta, reviewed=False)), dict(requires_audio=True)):
        assert not typed_gap_parts({**q, **change})
    course_line.type_into(course_line.answer_field(app), "chigaimasu")
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and result["answered_text"] == "ちがいます"


def test_dialogue_subject_uses_only_the_reply_gap_and_keeps_the_source_sentence(app):
    from kanamemory.course_line.gap_feedback import scope_feedback, whole_gap_response
    from kanamemory.question_presentation import typed_gap_parts

    prompt = "A：誰が読みますか。\nB：（　）読みます。\n（原句：友達は読みます。）"
    task = "按 A 的提问改写原句的「友達は」填入（　）（只写主语＋助词）。"
    start = prompt.index("（　）")
    practice = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="form_transformation",
                    context_id="friends", background_ids=[],
                    target_spans=[dict(start=start, end=start + 3, quote="（　）")])
    q = course(app, "dialogue-subject", "grammar_transform", prompt=prompt, task=task, choices=[],
               input_mode="text", answer="ともだちが", accepted_answers=["ともだちが", "友達が"], practice=practice)
    ask(app, "grammar_transform")
    assert "补一处 · 按 A 的提问改写主语和助词" in course_line.texts(app)
    course_line.press(app, "怎么答")
    assert any("只填「○」" in text for text in course_line.texts(app))
    assert "ともだちが" not in course_line.texts(app)
    for changes in (dict(prompt=prompt.replace("友達は", "先生は")), dict(task=task + "也可写整句。"),
                    dict(requires_audio=True), dict(prompt_visible=False), dict(practice=dict(practice, reviewed=False))):
        assert typed_gap_parts({**q, **changes}) is None
    for sentence in ("ともだちが読みます。", "友達が読みます"):
        assert whole_gap_response(q, sentence)
        assert "整句" in scope_feedback(q, dict(answered_text=sentence, outcome="incorrect", correct=False))
    assert not whole_gap_response(q, "友達は読みます。")
    course_line.type_into(course_line.answer_field(app), "tomodachiga")
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted")


@pytest.mark.parametrize("entered", ["anohitoga", "anohitogamitsukemashita"])
def test_dialogue_focus_accepts_either_a_phrase_or_the_full_reply(app, entered):
    from kanamemory.course_line.gap_feedback import scope_feedback, whole_gap_response
    from kanamemory.question_presentation import local_transform_cue, typed_gap_parts

    prompt = "A：この鞄を見つけた人は誰ですか。\nB：あの人は見つけました。"
    task = ("B 在回答 A 的提问，指出“是那个人（找到的）”。请把 B 句中的话题助词「は」改成标出答案焦点的助词"
            "（写「あの人…」部分或完整 B 句均可）。")
    practice = dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="form_transformation",
                    context_id="bag", background_ids=[], target_spans=[dict(start=0, end=len(prompt), quote=prompt)])
    q = course(app, "focus-reply", "grammar_transform", prompt=prompt, task=task, input_mode="text", choices=[],
               answer="あのひとが", accepted_answers=["あのひとが", "あのひとがみつけました"], practice=practice)
    ask(app, "grammar_transform")
    assert not typed_gap_parts(q) and "怎么答" in course_line.captions(app)
    course_line.press(app, "怎么答")
    assert any("不用输入 A 的话" in t for t in course_line.texts(app))
    assert "短语或完整 B 句均可" in course_line.answer_field(app).placeholder
    assert any("写「あの人」加助词或完整 B 句" in text for text in course_line.texts(app))
    assert local_transform_cue(q) == local_transform_cue(dict(q, answer="別", accepted_answers=[]))
    for changes in (dict(task=task.replace("均可", "不可")), dict(prompt=prompt.replace("あの人は", "先生は")),
                    dict(prompt_visible=False), dict(choices=["あの人が"]), dict(requires_audio=True)):
        assert local_transform_cue({**q, **changes}) is None
    assert not whole_gap_response(q, "あのひとがみつけました")
    assert not scope_feedback(q, dict(answered_text="あの人は見つけました。", outcome="incorrect", correct=False))
    course_line.type_into(course_line.answer_field(app), entered)
    course_line.press(app, "提交")
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


def test_a_question_with_a_saved_answer_opens_its_result_page_and_writes_nothing(app, monkeypatch):
    """A shown question that already has a saved (not cancelled) answer goes straight to its result page with
    that result; the draft is the one handed in, nothing is written."""
    q = course(app, "answered")
    app.learning_store.submit(q["id"], CHOICES[0], True)
    row = app.learning_store.get_question(q["id"])
    head = {"type": "question", "question": row, "draft": row["draft"], "result": row["result"]}
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=HAND_BACKS + ("show_learning_feedback",), log=log)
    app.show_learning_question(head)
    assert course_line.calls(log) == [("show_learning_feedback", (row["result"],), {})]
    assert course_line.course_question(app) is row


# --- b. the "presented" mark ----------------------------------------------------------------------------

def test_the_presented_mark_is_written_after_the_page_is_drawn_and_only_the_mark(app, monkeypatch):
    """The first drawing of a question writes save_draft(id, {"presented": True}) after screen(); the draft in
    memory keeps what was saved before and gains the mark; the text field starts with the saved answer."""
    q = typed_course(app, draft={"answer": "正在"})
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=(), log=log)
    head = ask(app)
    assert course_line.calls(log) == [("screen", ("learning_question", "语法含义"), {"answer_id": q["id"], "subtitle": "可答剩 1 题"}),
                                      ("save_draft", (q["id"], {"presented": True}), {"return_question": False})]
    # The line works on its own copy of the draft handed in: the head's draft is left as it was.
    assert course_line.answer_draft(app) is not head["draft"] and head["draft"] == {"answer": "正在"}
    assert course_line.answer_draft(app) == {"answer": "正在", "presented": True}
    assert course_line.typed_answer(app) == "正在" and course_line.answer_field(app).value == "正在"
    assert stored_draft(app, q["id"]) == {"answer": "正在", "presented": True}


def test_a_question_drawn_again_does_not_write_the_mark_a_second_time(app, monkeypatch):
    """Drawing the same question again from what the store keeps writes nothing."""
    q = course(app, "again")
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=(), log=log)
    ask(app)
    assert course_line.calls(log) == [("screen", ("learning_question", "语法含义"), {"answer_id": q["id"], "subtitle": "可答剩 1 题"})]


def test_a_drawing_that_fails_writes_no_presented_mark(app, monkeypatch):
    """When drawing the page raises, the error goes up and nothing is written."""
    q = course(app, "broken")
    log = course_line.record_answer_writes(app, monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError("drawing failed")
    monkeypatch.setattr(app, "screen", broken)
    with pytest.raises(RuntimeError, match="drawing failed"):
        ask(app)
    assert log == [] and stored_draft(app, q["id"]) == {}


# --- c. the draft ---------------------------------------------------------------------------------------

def test_typing_is_saved_once_after_a_pause(app, monkeypatch):
    """With an event loop, each change updates the draft in memory at once and arms one pause timer; when the
    pause elapses the draft is written once (the mark and the last text)."""
    q = typed_course(app)
    with_loop(app)
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    field = course_line.answer_field(app)
    for text in ("正", "正在", "正在读书"):
        course_line.type_into(field, text)
    assert course_line.answer_draft(app)["answer"] == "正在读书"
    assert log == [] and len(draft_timers(app)) == 1
    elapse_draft_delay(app)
    assert course_line.calls(log) == [("save_draft", (q["id"], {"presented": True, "answer": "正在读书"}), {})]


def test_without_an_event_loop_every_change_is_saved_at_once(app, monkeypatch):
    """Without a loop that can arm timers, each change is written straight away."""
    q = typed_course(app)
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    field = course_line.answer_field(app)
    course_line.type_into(field, "正")
    course_line.type_into(field, "正在")
    assert course_line.calls(log) == [("save_draft", (q["id"], {"presented": True, "answer": "正"}), {}),
                                      ("save_draft", (q["id"], {"presented": True, "answer": "正在"}), {})]


def test_the_typed_draft_is_saved_before_the_submit(app, monkeypatch):
    """提交 first forces out the waiting draft, then submits the field's text."""
    q = typed_course(app)
    with_loop(app)
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.type_into(course_line.answer_field(app), "正在读书")
    course_line.press(app, "提交")
    assert [(call.name, call.args[:2]) for call in course_line.own_calls(log)] == [
        ("save_draft", (q["id"], {"presented": True, "answer": "正在读书"})), ("submit", (q["id"], "正在读书"))]


@pytest.mark.parametrize("paused", [True, False])
def test_review_becoming_unavailable_before_submit_keeps_the_pending_answer(app, paused):
    q = typed_course(app)
    ask(app)
    field = course_line.answer_field(app)
    course_line.type_into(field, "正在读书")
    later = (app._test_clock[0] + timedelta(days=2)).isoformat()
    with app.store._db:
        if paused:
            app.store._db.execute("UPDATE learning_unit SET suspended=1 WHERE content_id=?", (q["target_id"],))
        else:
            app.store._db.execute("UPDATE learning_question SET not_before_utc=? WHERE question_id=?", (later, q["id"]))
    before = app.learning_store.history()
    course_line.press(app, "提交")
    assert ("已暂停" if paused else "还没到复习时间") in course_line.status_text(app)
    assert course_line.answer_field(app).value == "正在读书"
    row = app.learning_store.get_question(q["id"])
    assert row["result"] is None and row["draft"]["answer"] == "正在读书"
    assert app.learning_store.history() == before


def test_leaving_forces_out_the_draft_once(app, monkeypatch):
    """The app's shared flush (what every page change, Back, exit and backgrounding call first) writes the
    waiting draft once; a second flush finds nothing."""
    q = typed_course(app)
    with_loop(app)
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.type_into(course_line.answer_field(app), "正在")
    KanaMemory.flush_drafts(app)
    assert app.flush_learning_draft() is None
    assert course_line.calls(log) == [("save_draft", (q["id"], {"presented": True, "answer": "正在"}), {})]


def test_a_forced_flush_on_the_page_writes_the_live_draft_and_after_leaving_the_last_one_shown(app, monkeypatch):
    """On the question page the flush writes the draft as it is now (flags saved by other paths included);
    once another page is shown it writes the copy taken at the last change instead."""
    q = typed_course(app)
    with_loop(app)
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.type_into(course_line.answer_field(app), "正在")
    course_line.answer_draft(app)["audio_ok"] = True
    app.flush_learning_draft()
    course_line.type_into(course_line.answer_field(app), "正在读")
    app.screen("home", "今日")
    course_line.answer_draft(app)["answer"] = "后来"
    app.flush_learning_draft()
    assert course_line.calls(log) == [
        ("save_draft", (q["id"], {"presented": True, "answer": "正在", "audio_ok": True}), {}),
        ("save_draft", (q["id"], {"presented": True, "answer": "正在读", "audio_ok": True}), {})]


def test_a_locked_database_keeps_the_draft_waiting_says_so_and_the_next_flush_writes_it(app, monkeypatch):
    """A lock timeout while writing the draft: the flush answers False, the status line says the draft is not
    saved yet, the error is reported, the draft in memory is kept; the next forced flush writes it and clears
    the status line."""
    q = typed_course(app)
    with_loop(app)
    ask(app)
    locked = sqlite3.OperationalError("database is locked")
    failing = {}

    def fail(*args, **kwargs):
        if failing:
            raise locked
    log = course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    errors = course_line.record_diagnostic_errors(monkeypatch)
    course_line.type_into(course_line.answer_field(app), "正在")
    failing["on"] = True
    assert app.flush_learning_draft() is False
    assert course_line.status_text(app) == BUSY
    assert course_line.calls(errors) == [("record_error", ("learning_draft", "save", locked), {})]
    assert course_line.answer_draft(app)["answer"] == "正在" and stored_draft(app, q["id"]) == {"presented": True}
    failing.clear()
    saved = app.flush_learning_draft()
    assert saved["draft"] == {"presented": True, "answer": "正在"}
    assert course_line.status_text(app) == ""
    assert [call.name for call in log] == ["save_draft", "save_draft"]


def test_typed_drafts_of_distinct_questions_survive_switching_during_a_failed_save(app, monkeypatch):
    a = typed_course(app, "first")
    b = typed_course(app, "second", draft={"presented": True})
    with_loop(app)
    assert ask(app)["question"]["id"] == a["id"]
    course_line.type_into(course_line.answer_field(app), "最初")
    failing = True
    locked = sqlite3.OperationalError("database is locked")

    def fail(question_id, _state):
        if failing and question_id == a["id"]:
            raise locked

    course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    assert app.flush_learning_draft() is False
    head = app.learning_store.current(["grammar_meaning"], only_contents={b["target_id"]})
    app.show_learning_question(head)
    course_line.type_into(course_line.answer_field(app), "次")
    course_line.type_into(course_line.answer_field(app), "次回")
    failing = False
    elapse_draft_delay(app)
    assert stored_draft(app, a["id"])["answer"] == "最初"
    assert stored_draft(app, b["id"])["answer"] == "次回"
    assert app.flush_learning_draft() is None


@pytest.mark.parametrize("system", [False, True])
def test_android_freeze_complete_runs_to_continue_in_another_script(app, monkeypatch, system):
    from kanamemory.answer_input import SETTING
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    app.store.set_setting(SETTING, {"system_japanese": system})
    course_line.record_controls(monkeypatch)
    q = course(app, "freeze-script", "grammar_transform", input_mode="text", prompt="私はカメラを買う。",
               task="改为礼貌体，写出整句。", choices=[], answer="私はカメラを買います",
               accepted_answers=["私はカメラを買います", "わたしはカメラをかいます"])
    ask(app, q["kind"])
    field = course_line.answer_field(app)
    assert course_line.captions(app).count("提交") == 1
    if not system:
        submit = course_line.control(app, "提交")
        for group in ("清音", "小字", "浊音", "符号", "罗马音"):
            course_line.press(app, group)
            captions = course_line.captions(app)
            assert captions.count("提交") == 1 and captions.index("提交") < captions.index("清音")
            assert course_line.control(app, "提交") is submit
            assert app.learning_store.get_question(q["id"])["result"] is None
    course_line.type_into(field, "私はkamer")
    course_line.press(app, "あいう")
    stale = course_line.control(app, "固定假名")
    style = next(kw for kind, name, kw in course_line.page_made_with(app) if name == "固定假名")
    assert style["width"] >= 80 and style["height"] >= 48
    assert not stale.enabled
    stale.on_press(stale)
    assert stored_draft(app, q["id"])["answer"] == "私はkamer"
    course_line.type_into(field, "私はkamera")
    assert "私はカメラ" in course_line.texts(app)
    ask(app, q["kind"])
    stale.on_press(stale)
    field = course_line.answer_field(app)
    assert field.value == "私はkamera"
    cursor = field._impl.native
    cursor.length.return_value = 5
    saved = course_line.press(app, "固定假名")
    cursor.setSelection.assert_called_with(5)
    assert field.value == "私はカメラ" and "固定假名" not in course_line.captions(app)
    saved.on_press(saved)
    assert stored_draft(app, q["id"])["answer"] == "私はカメラ"
    assert app.learning_store.get_question(q["id"])["result"] is None
    course_line.type_into(field, "私はカメラwo買imasu")
    course_line.press(app, "アイウ")
    assert "私はカメラを買います" in course_line.texts(app)
    ask(app, q["kind"])
    assert course_line.answer_field(app).value == "私はカメラwo買imasu"
    assert "私はカメラを買います" in course_line.texts(app)
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["answered_text"] == "私はカメラを買います" and result["correct"]


@pytest.mark.parametrize("initial", ["", "kam"])
def test_system_keyboard_switch_appears_for_first_latin_run_and_persists(app, initial):
    from kanamemory.answer_input import SETTING
    app.store.set_setting(SETTING, {"system_japanese": True})
    q = course(app, "system-script", "grammar_cloze", input_mode="text", prompt="（　）です。",
               task="用假名补全句子。", choices=[], answer="カメラ",
               draft={"answer": initial, "presented": True})
    ask(app, q["kind"])
    field = course_line.answer_field(app)
    assert ("あいう" in old_controls(app)) == bool(initial)
    course_line.type_into(field, "kamera")
    assert "かめら" in course_line.texts(app)
    switch = old_controls(app)["あいう"]
    course_line.type_into(field, "かめら")
    assert "あいう" not in old_controls(app)
    switch.on_press(switch)
    assert field.kana_script == "hiragana"
    course_line.type_into(field, "kamer")
    course_line.press(app, "あいう")
    assert "カメ" in course_line.texts(app)
    course_line.press(app, "提交")
    assert app.learning_store.get_question(q["id"])["result"] is None
    assert stored_draft(app, q["id"])["answer"] == "kamer"
    assert stored_draft(app, q["id"])["kana_script"] == "katakana"
    ask(app, q["kind"])
    switch.on_press(switch)
    field = course_line.answer_field(app)
    assert field.value == "kamer" and field.kana_script == "katakana"
    course_line.type_into(field, "kamera")
    assert "カメラ" in course_line.texts(app)
    assert "アイウ" in old_controls(app)
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["answered_text"] == "カメラ" and result["correct"]


@pytest.mark.parametrize("system_on_return", [False, True])
def test_explicit_script_survives_reentry_even_with_system_keyboard(app, system_on_return):
    from kanamemory.answer_input import SETTING
    q = course(app, "keep-script", "grammar_cloze", input_mode="text", prompt="（　）です。",
               task="用假名补全句子。", choices=[], answer="カメラ")
    ask(app, q["kind"])
    old = old_controls(app)["あいう"]
    course_line.press(app, "罗马音")
    course_line.type_into(course_line.answer_field(app), "kamera")
    assert "kana_script" not in stored_draft(app, q["id"])
    course_line.press(app, "あいう")
    assert stored_draft(app, q["id"])["kana_script"] == "katakana"
    app.store.set_setting(SETTING, {"system_japanese": system_on_return})
    ask(app, q["kind"])
    assert course_line.answer_field(app).value == "kamera"
    assert "カメラ" in course_line.texts(app)
    old.on_press(old)
    assert stored_draft(app, q["id"])["kana_script"] == "katakana"
    course_line.press(app, "アイウ")
    assert "かめら" in course_line.texts(app)
    assert stored_draft(app, q["id"])["kana_script"] == "hiragana"
    course_line.press(app, "あいう")
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["answered_text"] == "カメラ" and result["correct"]


@pytest.mark.parametrize(("raw", "preview", "submitted"), [
    ("わたしはkameraを買います", "わたしはカメラを買います", "わたしはカメラを買います"),
    ("これはkameraでpanを", "これはカメラでパンを", "これはカメラでパンを"),
    ("わたしはＫＡＭＥＲＡを買います", "わたしはカメラを買います", "わたしはカメラを買います"),
    ("これはkamer", "これはカメ", None),
    ("これはkamesjです", "これはカメ", "これはカメsjです"),
])
def test_script_switch_only_converts_latin_runs_and_preserves_typed_japanese(app, raw, preview, submitted):
    q = course(app, "mixed-script", "grammar_transform", input_mode="text", prompt="わたしはカメラを買う。",
               task="改写句子。", choices=[], answer="わたしはカメラを買います",
               accepted_answers=["わたしはカメラを買います", "わたしはカメラをかいます"])
    ask(app, q["kind"])
    course_line.type_into(course_line.answer_field(app), raw)
    course_line.press(app, "あいう")
    assert preview in course_line.texts(app)
    assert stored_draft(app, q["id"])["answer"] == raw
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    if submitted is None:
        assert result is None and course_line.answer_field(app).value == raw
    else:
        assert result["answered_text"] == submitted


def test_locked_conversion_choice_reopens_with_the_raw_draft(app, monkeypatch):
    q = course(app, "locked-script", "grammar_cloze", input_mode="text", prompt="（　）です。",
               task="用假名补全句子。", choices=[], answer="カメラ",
               draft={"answer": "ka", "kana_script": "hiragana", "presented": True})
    with_loop(app)
    ask(app, q["kind"])

    def fail(*args):
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        course_line.record_answer_writes(app, patch, before={"save_draft": fail})
        course_line.type_into(course_line.answer_field(app), "kamer")
        course_line.press(app, "あいう")
        assert app.flush_learning_draft() is False
        ask(app, q["kind"])
        field = course_line.answer_field(app)
        assert field.value == "kamer" and field.kana_script == "katakana"
        assert stored_draft(app, q["id"])["kana_script"] == "hiragana"
    course_line.type_into(field, "kamera")
    app.flush_learning_draft()
    draft = stored_draft(app, q["id"])
    assert draft["answer"] == "kamera" and draft["kana_script"] == "katakana"


@pytest.mark.parametrize("previous", [None, {"answer": "ba"}, {"answer": "", "kana_script": "hiragana"}])
def test_fresh_explicit_katakana_gap_uses_that_keyboard_without_reinterpreting_older_answers(app, previous):
    q = course(app, "word-script", "vocab_usage", input_mode="text", prompt="パンに（　）をぬる。",
               task="用本课表示“黄油”的片假名单词补全。", choices=[], answer="バター", draft=previous,
               practice=dict(task_family="vocab_usage", schema_version=1, reviewed=True))
    ask(app, q["kind"])
    field = course_line.answer_field(app)
    assert field.kana_script == ("katakana" if previous is None else "hiragana")
    if previous is None:
        course_line.press(app, "罗马音")
        course_line.type_into(field, "bata-")
        assert stored_draft(app, q["id"])["kana_script"] == "katakana"
        ask(app, q["kind"])
        assert "バター" in course_line.texts(app)


def test_reopening_a_locked_question_keeps_the_newest_text_and_blocks_early_grading(app, monkeypatch):
    first = typed_course(app, "return-first")
    second = typed_course(app, "return-second", draft={"presented": True})
    with_loop(app)
    ask(app)
    locked = True

    def fail(*args):
        if locked:
            raise sqlite3.OperationalError("database is locked")

    course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    course_line.type_into(course_line.answer_field(app), "最初")
    assert app.flush_learning_draft() is False

    def reopen(q):
        head = app.learning_store.current(["grammar_meaning"], only_contents={q["target_id"]})
        app.show_learning_question(head)

    reopen(second)
    course_line.type_into(course_line.answer_field(app), "另外一题")
    assert app.flush_learning_draft() is False
    scope = course_line.status_text(app)
    assert "2 道课程题（本题、语法含义 × 1）" in scope
    assert "最初" not in scope and "另外一题" not in scope and first["id"] not in scope
    reopen(first)
    assert course_line.answer_field(app).value == "最初"
    course_line.type_into(course_line.answer_field(app), "最后修改")
    app.submit_learning_answer("最后修改")
    assert app.page == "learning_question" and app._learning_draft.pending_count == 2
    from kanamemory.app import KanaMemory
    assert "2 道课程题" in KanaMemory._unsaved_notice(app, exiting=True)
    assert app.learning_store.get_question(first["id"])["result"] is None
    locked = False
    app.flush_learning_draft()
    assert stored_draft(app, first["id"])["answer"] == "最后修改"
    assert stored_draft(app, second["id"])["answer"] == "另外一题"
    assert app._learning_draft.pending_count == 0
    assert course_line.status_text(app) == ""


def test_partial_retry_only_warns_about_the_other_question_and_keeps_existing_feedback(app, monkeypatch):
    first = typed_course(app, "retry-a")
    second = typed_course(app, "retry-b", draft={"presented": True})
    with_loop(app)
    ask(app)
    blocked = {first["id"], second["id"]}

    def fail(key, state):
        if key in blocked:
            raise sqlite3.OperationalError("database is locked")

    course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    course_line.type_into(course_line.answer_field(app), "甲")
    assert app.flush_learning_draft() is False
    for q, answer in [(second, "乙"), (first, "甲改")]:
        app.show_learning_question(app.learning_store.current(["grammar_meaning"], only_contents={q["target_id"]}))
        course_line.type_into(course_line.answer_field(app), answer)
        assert app.flush_learning_draft() is False
    from kanamemory import course_answer_runtime
    status = course_answer_runtime.status_label(app)
    status.text = "请检查输入"
    blocked.remove(first["id"])
    assert app.flush_learning_draft() is False
    assert "1 道课程题（语法含义 × 1）" in status.text and "本题" not in status.text
    assert status.text.startswith("请检查输入\n") and status.text.count("暂未保存") == 1
    assert stored_draft(app, first["id"])["answer"] == "甲改"
    assert "answer" not in stored_draft(app, second["id"])
    blocked.clear()
    app.flush_learning_draft()
    assert status.text == "请检查输入"
    assert stored_draft(app, second["id"])["answer"] == "乙"


@pytest.mark.parametrize("timer_first", [False, True])
def test_background_retry_and_resume_only_write_the_outstanding_input_once(app, monkeypatch, timer_first):
    question = typed_course(app, "background")
    with_loop(app)
    ask(app)
    locked = True

    def fail(*args):
        if locked:
            raise sqlite3.OperationalError("database is locked")

    log = course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    app.activity_visibility = Mock()
    app._refresh_course_banner = lambda: KanaMemory._refresh_course_banner(app)
    course_line.type_into(course_line.answer_field(app), "最后一次输入")
    KanaMemory._visibility_changed(app, False)
    timer, = [call.args[1] for call in app.loop.call_later.call_args_list
              if call.args[0] == KanaMemory.DRAFT_RETRY_DELAY]
    app.page = "home"
    app._draft_notice_label = SimpleNamespace(text=KanaMemory._unsaved_notice(app))
    assert "语法含义 × 1" in app._draft_notice_label.text
    if timer_first:
        timer()  # Still locked. No recurring loop.
        assert "暂未保存" in app._draft_notice_label.text
    locked = False
    KanaMemory._visibility_changed(app, True)
    assert stored_draft(app, question["id"])["answer"] == "最后一次输入"
    assert app._draft_notice_label.text == ""
    if not timer_first:
        timer()  # Android dispatches the suspended callback after resume.
    KanaMemory._visibility_changed(app, True)
    assert len([call for call in log if call.name == "save_draft"]) == (3 if timer_first else 2)
    assert app._learning_draft.pending_count == 0


def test_background_flush_restores_mixed_ime_draft_from_reopened_database(app, monkeypatch, tmp_path):
    from kanamemory import course_answer_runtime
    from kanamemory.answer_input import SETTING
    from kanamemory.course_line.answer_model import AnswerSession
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    app.store.set_setting(SETTING, {"system_japanese": True})
    q = typed_course(app, "process-restore", prompt="（　）です。", answer="カメラ")
    app.activity_visibility = Mock()
    with_loop(app)
    ask(app)
    old_field = course_line.answer_field(app)
    course_line.type_into(old_field, "相機kamera")
    assert "answer" not in stored_draft(app, q["id"])
    KanaMemory._visibility_changed(app, False)
    app.store.close()
    app.store = StudyStore(tmp_path / "native-learning", time_zone="UTC")
    app.learning_store = LearningStore(app.store)
    course_answer_runtime.set_session(app, AnswerSession())
    course_answer_runtime.set_input_control(app, None)
    app._learning_draft = None
    app.page = "home"
    seen = ask(app)
    new_field = course_line.answer_field(app)
    assert seen["question"]["id"] == q["id"]
    assert new_field is not old_field and new_field.value == "相機kamera"
    course_line.type_into(old_field, "stale input")
    assert stored_draft(app, q["id"])["answer"] == "相機kamera"
    assert app.learning_store.get_question(q["id"])["result"] is None


def test_course_recovery_does_not_hide_an_unrelated_failed_draft(app, monkeypatch):
    typed_course(app, "other-unsaved")
    with_loop(app)
    ask(app)
    locked = True

    def fail(*args):
        if locked:
            raise sqlite3.OperationalError("database is locked")

    course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    app._refresh_course_banner = lambda: KanaMemory._refresh_course_banner(app)
    app.flush_ai_drafts = Mock(return_value=False)
    course_line.type_into(course_line.answer_field(app), "未提交")
    app.page = "home"
    app._draft_notice_label = SimpleNamespace(text="")
    assert KanaMemory.flush_drafts(app) is False
    assert "其他更改也未保存" in app._draft_notice_label.text
    locked = False
    app.flush_learning_draft()
    assert app._draft_notice_label.text == KanaMemory.DRAFT_UNSAVED_NOTICE
    app.flush_ai_drafts.return_value = None
    KanaMemory.flush_drafts(app)
    assert app._draft_notice_label.text == ""


@pytest.mark.parametrize("outcome", ["released", "locked", "background", "new_store"])
def test_real_writer_lock_cannot_abort_foreground_visit_or_repeat_its_timer(app, outcome):
    from kanamemory import retention_runtime as runtime
    from kanamemory.retention_schedule import ACTIVITY
    from kanamemory.retention_session_ui import DiagnosticUIMixin

    with_loop(app)
    app.page = "learning_question"
    store = app.store
    before = store.get_setting(ACTIVITY, None)
    timeout = store._db.execute("PRAGMA busy_timeout").fetchone()[0]
    blocker = sqlite3.connect(store.path)
    try:
        store._db.execute("PRAGMA busy_timeout=5")
        blocker.execute("BEGIN IMMEDIATE")
        DiagnosticUIMixin.diagnostic_visibility(app, True)
        assert not runtime.diagnostic_background(app)
        assert store.get_setting(ACTIVITY, None) == before
        timer = runtime.runtime(app).visit_retry
        assert timer is not None
        callback = app.loop.call_later.call_args.args[1]
        count = app.loop.call_later.call_count
        if outcome == "background":
            DiagnosticUIMixin.diagnostic_visibility(app, False)
            timer.cancel.assert_called_once()
        if outcome != "locked":
            blocker.rollback()
        if outcome == "new_store":
            app.store = Mock()
        callback()
        callback()
        if outcome == "new_store":
            assert not app.store.mock_calls
        assert runtime.runtime(app).visit_retry is None
        assert app.loop.call_later.call_count == count
        assert (store.get_setting(ACTIVITY, None) != before) == (outcome == "released")
    finally:
        app.store = store
        blocker.close()
        store._db.execute(f"PRAGMA busy_timeout={timeout}")


def test_foreground_visit_does_not_swallow_non_lock_failures(app, monkeypatch):
    from kanamemory import retention_runtime as runtime
    fake = Mock()
    fake.record_visit.side_effect = sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(runtime, "service", lambda app: fake)
    with pytest.raises(sqlite3.OperationalError, match="disk I/O"):
        runtime.record_foreground_visit(app)
    assert runtime.runtime(app).visit_retry is None


@pytest.mark.parametrize("system_input", [False, True])
def test_native_single_gap_cue_preserves_the_prompt_and_local_answer(app, system_input):
    from kanamemory.answer_input import SETTING

    app.store.set_setting(SETTING, {"system_japanese": system_input})
    q = course(app, "gap-boundary", "grammar_cloze", input_mode="text", prompt="買（　）ます。",
               task="用一个假名补全句子。", choices=[], answer="い")
    assert ask(app, "grammar_cloze")["question"]["id"] == q["id"]
    assert any(("补一处 · 一个假名" in line) for line in course_line.texts(app))
    field = course_line.answer_field(app)
    assert field.placeholder.startswith("空缺") and not field.value
    row = next(widget for widget in descendants(app.body) if field in widget.children)
    assert len(row.children) == 3 and row.children[1] is field
    assert (row.children[0].text, row.children[-1].text) == ("買", "ます。")
    assert "買（　）ます。" not in course_line.texts(app)
    assert row._feedback_fragment["plan"]["prompt"] == q["prompt"]
    assert app.learning_store.get_question(q["id"])["task"] == "用一个假名补全句子。"
    raw = "い" if system_input else "i"
    course_line.type_into(field, raw)
    assert stored_draft(app, q["id"])["answer"] == raw
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] is True and result["answered_text"] == "い"


@pytest.mark.parametrize(("task", "answer", "example"), [
    ("把「です」改为礼貌过去式，只写改后的部分。", "でした", "只输入「◇」"),
    ("将「花」替换为「本」，改写并输入完整日语句子。", "本です。", "输入「○◇□」"),
])
def test_rewrite_help_keeps_original_and_input_without_giving_away_the_answer(app, task, answer, example):
    # The whole-sentence example also needs an accepted kana spelling.
    # Otherwise this exercises the unavailable-input screen instead of help.
    spellings = [answer, "ほんです。"] if answer == "本です。" else [answer]
    q = course(app, "rewrite-help", "grammar_transform", input_mode="text", prompt="花です。",
               task=task, choices=[], answer=answer, accepted_answers=spellings)
    ask(app, "grammar_transform")
    field = course_line.answer_field(app)
    course_line.type_into(field, "de")
    before = stored_draft(app, q["id"])
    assert not any(example in text for text in course_line.texts(app))
    old = course_line.press(app, "怎么答")
    assert "花です。" in course_line.texts(app)
    assert any(example in text and answer not in text for text in course_line.texts(app))
    assert course_line.answer_field(app) is field and field.value == "de"
    course_line.press(app, "收起说明")
    assert stored_draft(app, q["id"]) == before
    ask(app, "grammar_transform")
    old.on_press(old)
    assert not any(example in text for text in course_line.texts(app))


@pytest.mark.parametrize(("prompt", "example", "missing"), [
    ("（　）に行きます。", "（　）△□", "○"),
    ("買（　）ます。", "○（　）□", "△"),
    ("ここに（　）。", "○△（　）", "□"),
    ("A：何を食べますか。\nB：（　）を食べます。", "（　）△□", "○"),
    ("A：ここに（　）。\nB：はい。", "○△（　）", "□"),
    ("先生：何をしますか。\n学生：買（　）ます。", "○（　）□", "△"),
])
def test_single_gap_help_tracks_only_the_visible_boundary_without_using_an_answer(app, prompt, example, missing):
    from kanamemory import practice_round
    from kanamemory.course_operation_group import Review

    q = course(app, "gap-help", "grammar_cloze", input_mode="text", prompt=prompt,
               task="用一个假名补全句子。", choices=[], answer="い")
    practice_round.enable(app.store)
    practice_round.begin(app.store)
    sample = practice_round.operation_sample(app.store, create=True)
    sample.show(Review("prior", "lesson", "choice", "grammar", 0), True)
    sample.complete("prior")
    sample.show(Review(q["id"], q["target_id"], "fill_gap", "grammar", 1), True)
    ask(app, "grammar_cloze")
    field = course_line.answer_field(app)
    course_line.type_into(field, "i")
    before = stored_draft(app, q["id"])
    assert sample.help_opened is False and not any(example in s for s in course_line.texts(app))
    old = course_line.press(app, "怎么答")
    help_text = f"只输入空缺部分。例如把「{example}」补成「○△□」，只填「{missing}」。"
    assert help_text in course_line.texts(app) and sample.help_opened
    assert course_line.answer_field(app) is field and field.value == "i"
    course_line.press(app, "收起说明")
    assert help_text not in course_line.texts(app) and stored_draft(app, q["id"]) == before
    ask(app, "grammar_cloze")
    old.on_press(old)
    assert help_text not in course_line.texts(app)
    course_line.press(app, "怎么答")
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted") and "translation_opened" not in result["presentation"]
    sample.complete(q["id"], result=result)
    assert sample.instructions == {(True, True): (1, 1)}


@pytest.mark.parametrize("prompt,speaker", [
    ("A：（　）！\nB：はい。", "A"),
    ("A：ありがとう。\nB：（　）。", "B"),
    ("A：学生ですか。\nB：はい。\nA：（　）。", "A"),
])
def test_dialogue_input_identifies_the_turn_before_and_after_a_draft(app, prompt, speaker):
    q = course(app, "gap-turn", "grammar_cloze", input_mode="text", prompt=prompt,
               task="用假名补全句子。", choices=[], answer="そうですか")
    ask(app, "grammar_cloze")
    field = course_line.answer_field(app)
    assert field.placeholder.startswith(f"只填 {speaker} 的空缺")
    course_line.press(app, "怎么答")
    assert any("不用抄说话人" in line for line in course_line.texts(app))
    course_line.type_into(field, "そう")
    ask(app, "grammar_cloze")
    field = course_line.answer_field(app)
    assert field.placeholder.startswith(f"只填 {speaker} 的空缺") and field.value == "そう"
    assert stored_draft(app, q["id"])["answer"] == "そう"


def test_unavailable_single_gap_cannot_suggest_submitting_a_missing_input(app, monkeypatch):
    from kanamemory import answer_input
    from kanamemory.question_instruction_ui import single_gap_help

    assert single_gap_help(None, "补一处") is None
    assert single_gap_help(("（", "　", "）"), "写整句") is None
    assert single_gap_help(("「", "（　）", "」。"), "补一处") is None
    course(app, "gap-no-input", "grammar_cloze", input_mode="text", prompt="買（　）ます。",
           task="用一个假名补全句子。", choices=[], answer="い")
    monkeypatch.setattr(answer_input, "available", lambda *args, **kwargs: False)
    ask(app, "grammar_cloze")
    assert "换一道题" in course_line.captions(app) and "怎么答" not in course_line.captions(app)


@pytest.mark.parametrize(("text", "answer", "romaji", "large_font"), [
    ("駅で切符を買（　）、電車で京都へ行きました。", "って", "tte", False),
    ("買（　）ます。", "い", "i", True),
])
def test_native_single_gap_keeps_one_public_prompt_near_the_keyboard(app, monkeypatch, text, answer, romaji, large_font):
    from kanamemory import answer_input_ui, text_layout

    registered = []
    monkeypatch.setattr(answer_input_ui, "bind_keyboard_companion", lambda field, *widgets: registered.extend(widgets))
    if large_font:
        monkeypatch.setattr(text_layout, "font_scale", lambda: 1.6)
    q = course(app, "long-gap", "grammar_cloze", input_mode="text", prompt=text,
               task="用假名补全句子。", choices=[], answer=answer)
    ask(app, "grammar_cloze")
    widgets = list(descendants(app.body))
    field = course_line.answer_field(app)
    prompts = [widget for widget in widgets if getattr(widget, "_feedback_fragment", {}).get("kind") == "question_prompt"]
    assert len(prompts) == 1 and prompts[0]._feedback_fragment["plan"]["prompt"] == text
    assert widgets.index(field) < widgets.index(prompts[0]) and prompts[0] in registered
    assert answer not in course_line.texts(app)
    course_line.type_into(field, romaji)
    course_line.press(app, "提交")
    assert app.learning_store.get_question(q["id"])["result"]["answered_text"] == answer


@pytest.mark.parametrize(("kind", "task", "cue"), [
    ("grammar_transform", "补全句子：喝（て形）", "补一处"),
    ("controlled_sentence_production", "用假名补全句子：喝（て形）", "补一处 · 假名"),
])
def test_native_production_gap_preserves_the_fixed_sentence_and_grades_only_the_missing_form(app, kind, task, cue):
    prompt = "朝、お茶を（　）、駅へ行きます。"
    q = course(app, "production-gap", kind, input_mode="text", prompt=prompt, task=task, choices=[], answer="のんで")
    ask(app, kind)
    texts = course_line.texts(app)
    assert cue in texts and "喝（て形）" in texts
    field = course_line.answer_field(app)
    assert field.placeholder.startswith("空缺") and not field.value
    prompts = [widget for widget in descendants(app.body)
               if getattr(widget, "_feedback_fragment", {}).get("kind") == "question_prompt"]
    assert len(prompts) == 1 and prompts[0]._feedback_fragment["plan"]["prompt"] == prompt
    course_line.type_into(field, "nonde")
    draft = stored_draft(app, q["id"])
    assert draft["answer"] == "nonde" and not draft.get("assisted")
    course_line.press(app, "提交")
    after = app.learning_store.get_question(q["id"])
    assert after["prompt"] == prompt and after["task"] == task
    assert after["result"]["correct"] and after["result"]["answered_text"] == "のんで"


def test_opening_a_folded_translation_leaves_assistance_unchanged(app, monkeypatch):
    from kanamemory.answer_policy import source
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.browse_bank.display import _answer_lines

    q = course(app, "read-context", "grammar_cloze", input_mode="text", prompt="これは本（　）。",
               task="补全句子：这是一本书。", choices=[], answer="です")
    monkeypatch.setattr(source, "question_row", lambda _question: {"fold": True})
    ask(app, "grammar_cloze")
    old = course_line.control(app, "中文提示")
    ask(app, "grammar_cloze")
    old.on_press(old)
    app.learning_store.save_draft(q["id"], {"translation_opened": True})
    before = stored_draft(app, q["id"])
    assert "translation_opened" not in before and "这是一本书。" not in course_line.texts(app)
    course_line.press(app, "怎么答")
    assert stored_draft(app, q["id"]) == before and "这是一本书。" not in course_line.texts(app)
    course_line.press(app, "收起说明")
    course_line.press(app, "中文提示")
    assert "这是一本书。" in course_line.texts(app)
    assert stored_draft(app, q["id"]) == {**before, "translation_opened": True} and not before.get("assisted")
    course_line.press(app, "收起提示")
    app.learning_store.save_draft(q["id"], {"translation_opened": False})
    ask(app, "grammar_cloze")
    assert course_line.control(app, "显示答案") is not None
    assert "这是一本书。" not in course_line.texts(app)
    course_line.type_into(course_line.answer_field(app), "desu")
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result["assisted"]
    assert result["presentation"]["translation_opened"] is True
    assert "已展开中文提示" in course_line.texts(app)
    assert "已显示答案" not in course_line.texts(app)
    now = app._test_clock[0] + timedelta(minutes=1)
    app.learning_store.finalize(q["id"], 3, now=now)
    rows = app.store.queries.course_answer_history(q["target_id"])
    stats, = _formal_answer_progress(rows, app.store.study_day, now).values()
    assert stats["translations"] == 1 and not stats["independent"] and not stats["reveals"]
    assert "展开中文提示后答对 1/1 次" in _answer_lines(stats)[0]
    [event] = app.learning_store.practice_history(q["target_id"], q["ability"])
    assert event["translation_opened"] is True and event["correct"] and not event["assisted"]


def test_busy_translation_stays_folded_and_can_retry_without_losing_input(app, monkeypatch):
    import sqlite3
    from kanamemory.answer_policy import source

    q = course(app, "translation-retry", "grammar_cloze", input_mode="text", prompt="これは本（　）。",
               task="补全句子：这是一本书。", choices=[], answer="です")
    monkeypatch.setattr(source, "question_row", lambda _: {"fold": True})
    ask(app, "grammar_cloze")
    field = course_line.answer_field(app)
    course_line.type_into(field, "de")
    before = stored_draft(app, q["id"])
    def busy(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", busy)
        course_line.press(app, "中文提示")
        assert any("中文提示尚未展开" in text for text in course_line.texts(app))
        assert "这是一本书。" not in course_line.texts(app)
        assert stored_draft(app, q["id"]) == before
    course_line.press(app, "中文提示")
    assert not any("中文提示尚未展开" in text for text in course_line.texts(app))
    assert "这是一本书。" in course_line.texts(app)
    assert stored_draft(app, q["id"]) == {**before, "translation_opened": True}


def test_optional_wordbank_translation_preserves_chips_and_survives_reopen(app, monkeypatch):
    from kanamemory import question_support
    q = blocks_course(app)
    monkeypatch.setattr(question_support, "wordbank_glosses", lambda *_: (("本", "ほん", "书"),))
    ask(app, "grammar_reorder")
    stale = course_line.control(app, "查词块里的生词")
    ask(app, "grammar_reorder")
    stale.on_press(stale)
    assert "translation_opened" not in stored_draft(app, q["id"])
    course_line.press(app, "本を")
    earlier = stored_draft(app, q["id"])
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(return_value={"status": "answered"}))
        course_line.press(app, "查词块里的生词")
        assert "收起生词" not in course_line.captions(app)
        assert earlier == stored_draft(app, q["id"])
    course_line.press(app, "查词块里的生词")
    assert any(w.text == "本（ほん） · 书" for w in descendants(app.body))
    assert stored_draft(app, q["id"]) == dict(earlier, translation_opened=True)
    course_line.press(app, "收起生词")
    assert not any(w.text == "本（ほん） · 书" for w in descendants(app.body))
    ask(app, "grammar_reorder")
    assert course_line.chosen_blocks(app) == ["本を"]
    assert stored_draft(app, q["id"])["translation_opened"] is True
    assert not any(w.text == "本（ほん） · 书" for w in descendants(app.body))


def test_wordbank_glosses_only_use_declared_visible_unassessed_senses(monkeypatch):
    from kanamemory import learning_content, question_support
    target, other, third = "word:a", "word:b", "word:c"
    items = {target: dict(title="先生", reading="せんせい", family="word"),
             other: dict(title="質問", reading="しつもん", meaning="提问"),
             third: dict(title="明日", reading="あした", meaning="明天")}
    monkeypatch.setattr(learning_content, "get_learning_item", items.get)
    monkeypatch.setattr(question_support, "_declared_requirements", lambda _: frozenset(items))
    prompt = "明天向老师提问。"
    meta = dict(schema_version=1, scaffold="cued", reviewed=True, task_family="translation_wordbank",
                target_spans=[dict(start=0, end=len(prompt), quote=prompt)], assessed_ids=[target],
                background_ids=[third, other])
    q = dict(kind="vocab_usage", ability="use", target_id=target, prompt=prompt, input_mode="reorder",
             practice=meta, choices=["質問します。", "先生", "に", "明日"])
    read = question_support.wordbank_glosses
    assert read(q, set()) == (("質問", "しつもん", "提问"), ("明日", "あした", "明天"))
    assert read(q, {other, third}) == ()
    evidence = {other: {"reading", "understanding"}, third: {"understanding"}}
    assert read(q, {other, third}, lambda _: evidence) == (("明日", "あした", "明天"),)
    evidence[third].add("reading")
    assert read(q, {other, third}, lambda _: evidence) == ()
    evidence[other].remove("understanding")
    assert read(q, {other, third}, lambda _: evidence) == (("質問", "しつもん", "提问"),)
    items["word:d"] = dict(title="駅", reading="えき", meaning="车站")
    crowded = dict(q, choices=["質問します。", "駅", "先生", "に", "明日"],
                   practice=dict(meta, background_ids=[third, other, "word:d"]))
    assert read(crowded, {other}, lambda _: evidence) == (("駅", "えき", "车站"), ("明日", "あした", "明天"))
    assert read(crowded, {other, third}, lambda _: evidence) == (("質問", "しつもん", "提问"), ("駅", "えき", "车站"))
    assert read(dict(q, choices=["質問者", "先生"]), set()) == ()
    for changed in (dict(audio_text="質問"), dict(tests_reading=True), dict(prompt_visible=False),
                    dict(practice=dict(meta, assessed_ids=[target, other])),
                    dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, background_ids=[]))):
        assert read(dict(q, **changed), set()) == ()
    items[other]["reading"] = "センセイ"
    assert not read(q, {third})
    items[other].update(reading="しつもん", meaning="向先生提问")
    assert not read(q, {third})


def test_background_review_on_a_gap_requires_the_declared_sense_and_a_missing_direction(monkeypatch):
    from kanamemory import learning_content, question_support

    target, other = "word:teacher", "word:school"
    items = {target: dict(title="先生", reading="せんせい", family="word"),
             other: dict(title="学校", reading="がっこう", meaning="学校", family="word")}
    monkeypatch.setattr(learning_content, "get_learning_item", items.get)
    monkeypatch.setattr(question_support, "_declared_requirements", lambda _: frozenset(items))
    meta = dict(schema_version=1, reviewed=True, assessed_ids=[target], background_ids=[other],
                target_spans=[dict(start=3, end=6, quote="（　）")])
    q = dict(kind="vocab_usage", ability="use", target_id=target, prompt="学校の（　）です。", input_mode="text",
             practice=meta, answer="先生", accepted_answers=["せんせい"])
    read = question_support.gap_review_words
    lookup = Mock(return_value={other: {"understanding"}})
    assert not read(q, set(), lookup)
    lookup.assert_not_called()
    assert read(q, {other}, lookup) == (("学校", "がっこう", ""),)
    lookup.assert_called_once_with({other})
    assert not read(q, {other}, lambda ids: {other: {"understanding", "reading"}})
    for change in (dict(accepted_answers=["がっこう"]), dict(tests_reading=True), dict(prompt_visible=False),
                   dict(audio_text="声"), dict(practice=dict(meta, assessed_ids=[target, other])),
                   dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, background_ids=[])),
                   dict(practice=dict(meta, target_spans=[dict(start=0, end=2, quote="学校")]))):
        assert not read(dict(q, **change), {other}, lookup)
    items["word:another"] = dict(items[other])
    assert not read(q, {other}, lookup)


def test_optional_gap_review_marks_translation_before_showing_and_keeps_typed_answer(app, monkeypatch):
    from kanamemory import question_support

    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    q = course(app, "look-back", "grammar_cloze", input_mode="text", prompt="学校（　）行きます。",
               task="用假名补全句子。", choices=[], answer="に")
    monkeypatch.setattr(question_support, "gap_review_words", lambda *_: (("学校", "がっこう", ""),))
    ask(app, q["kind"])
    assert "回看背景词" not in course_line.captions(app)
    assert "提交" in course_line.captions(app)
    course_line.press(app, "更多")
    old = course_line.control(app, "回看背景词")
    ask(app, q["kind"])
    old.on_press(old)
    assert "学校（がっこう）" not in course_line.texts(app)
    course_line.type_into(course_line.answer_field(app), "ni")
    course_line.press(app, "更多")
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        course_line.press(app, "回看背景词")
        assert "学校（がっこう）" not in course_line.texts(app)
    course_line.press(app, "回看背景词")
    assert "学校（がっこう）" in course_line.texts(app)
    assert stored_draft(app, q["id"])["translation_opened"]
    course_line.press(app, "收起背景词")
    assert course_line.answer_field(app).value == "に" and "学校（がっこう）" not in course_line.texts(app)
    assert stored_draft(app, q["id"])["answer"] == "ni"
    assert app.learning_store.get_question(q["id"])["result"] is None


def test_android_inline_misspelling_survives_restoring_until_erased(app, monkeypatch):
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    q = course(app, "inline-bad", "grammar_cloze", input_mode="text", prompt="学校（　）行きます。",
               task="用假名补全句子。", choices=[], answer="に")
    ask(app, q["kind"])
    field = course_line.answer_field(app)
    course_line.type_into(field, "nisj")
    assert field.value == "にsj"
    course_line.press(app, "提交")
    assert app.learning_store.get_question(q["id"])["result"] is None
    assert stored_draft(app, q["id"])["answer"] == "nisj"
    ask(app, q["kind"])
    field = course_line.answer_field(app)
    assert field.value == "にsj"
    course_line.press(app, "⌫")
    assert field.value == "に"
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["answered_text"] == "に" and result["correct"]


def test_a_block_edit_is_saved_at_once_and_updates_the_page_in_place(app, monkeypatch):
    """Pressing a block writes the proposed draft at once (no pause timer); the composition, the blocks' and
    撤回末项's enabled states and the status line change in place; 撤回末项 takes the block back the same way."""
    q = blocks_course(app)
    with_loop(app)
    ask(app, "grammar_reorder")
    log = course_line.record_answer_writes(app, monkeypatch)
    composition = next(view for view in descendants(app.body) if view.text == EMPTY_BLOCKS)
    undo = course_line.control(app, "撤回末项")
    block = course_line.press(app, "本を")
    assert course_line.calls(log) == [
        ("save_draft", (q["id"], {"presented": True, "answer": "本を", "parts": ["本を"], "used": [0]}), {})]
    assert draft_timers(app) == []
    assert (composition.text, block.enabled, undo.enabled) == ("本を", False, True)
    assert course_line.chosen_blocks(app) == ["本を"] and course_line.used_blocks(app) == [0]
    assert course_line.answer_draft(app) == stored_draft(app, q["id"])
    assert course_line.status_text(app) == ""
    course_line.press(app, "撤回末项")
    assert (composition.text, block.enabled, undo.enabled) == (EMPTY_BLOCKS, True, False)
    assert course_line.chosen_blocks(app) == [] and course_line.used_blocks(app) == []
    assert log[-1].args == (q["id"], {"presented": True, "answer": "", "parts": [], "used": []})


def test_a_block_edit_that_cannot_be_saved_changes_nothing_and_says_so(app, monkeypatch):
    """A failing write of a block edit: the status line says 输入未保存，请重试。, the error is reported, the
    blocks chosen and the composition stay as they were."""
    blocks_course(app)
    ask(app, "grammar_reorder")
    error = RuntimeError("disk")

    def fail(*args, **kwargs):
        raise error
    course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    errors = course_line.record_diagnostic_errors(monkeypatch)
    course_line.press(app, "本を")
    assert course_line.status_text(app) == BLOCKS_UNSAVED
    assert course_line.calls(errors) == [("record_error", ("learning_word_blocks", "save", error), {})]
    assert course_line.chosen_blocks(app) == [] and EMPTY_BLOCKS in course_line.texts(app)


def test_a_block_edit_leaves_the_page_when_the_question_was_answered_meanwhile(app, monkeypatch):
    """When the saved question already has an answer (answered elsewhere), a block edit hands back to the line
    with continue_learning() and changes nothing on the page."""
    q = blocks_course(app)
    ask(app, "grammar_reorder")
    app.learning_store.submit(q["id"], "本を読んでいます", True)
    log = course_line.watch(app, monkeypatch, names=HAND_BACKS)
    course_line.press(app, "本を")
    assert course_line.calls(log) == [("continue_learning", (), {})]
    assert course_line.chosen_blocks(app) == [] and EMPTY_BLOCKS in course_line.texts(app)


# --- d. aids --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("action", ["再看讲解", "显示答案"])
def test_failed_assistance_save_does_not_expose_answers_or_mark_an_independent_answer(app, monkeypatch, action):
    import sqlite3

    q = course(app, "locked-aid")
    ask(app)
    draft = course_line.answer_draft(app)
    before = stored_draft(app, q["id"])
    with monkeypatch.context() as locked:
        def busy(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")
        locked.setattr(app.learning_store, "save_draft", busy)
        course_line.press(app, action)
    assert app.page == "learning_question" and "数据库正忙" in course_line.status_text(app)
    assert course_line.answer_draft(app) is draft and not draft.get("assisted")
    assert stored_draft(app, q["id"]) == before and not app.learning_store.get_question(q["id"])["result"]
    course_line.press(app, CHOICES[0])
    assert not app.learning_store.get_question(q["id"])["result"]["assisted"]


def test_an_ended_question_cannot_open_the_card_and_hint_retry_requires_a_saved_receipt(app, monkeypatch):
    q = course(app, "aid-receipt")
    ask(app)
    with monkeypatch.context() as refused:
        for receipt in ({"id": q["id"], "status": "completed", "draft": {"assisted": True}},
                        {"id": q["id"], "status": "pending", "draft": {}},
                        {"id": "other", "status": "pending", "draft": {"assisted": True}}):
            refused.setattr(app.learning_store, "save_draft", lambda *args, saved=receipt: saved)
            app.learning_hint(card=True)
            assert not course_line.answer_draft(app).get("assisted")
            assert app.page == "learning_question" and "重新打开" in course_line.status_text(app)
    course_line.press(app, "再看讲解")
    assert stored_draft(app, q["id"])["assisted"] and app.page == "learning_prerequisite"
    back = course_line.control(app, "返回题目")
    ask(app)
    course_line.press(app, "再看讲解")
    log = course_line.record_presses(app, "continue_learning")
    back.on_press(back)
    assert not log
    course_line.press(app, "返回题目")
    assert len(log) == 1


def test_the_hint_marks_the_draft_assisted_before_the_teaching_page_is_shown(app, monkeypatch):
    """再看讲解 writes the draft with assisted=True (the same draft object, changed in place), then shows the
    teaching page 回看讲解 with 返回题目, which hands back with continue_learning(widget)."""
    q = course(app, "hint")
    ask(app)
    draft = course_line.answer_draft(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=HAND_BACKS, log=log)
    course_line.press(app, "再看讲解")
    assert course_line.calls(log) == [("save_draft", (q["id"], {"presented": True, "assisted": True}), {}),
                                      ("screen", ("learning_prerequisite", "回看讲解"), {})]
    assert course_line.answer_draft(app) is draft and draft["assisted"] is True
    widget = course_line.press(app, "返回题目")
    assert course_line.calls(log)[2:] == [("continue_learning", (widget,), {})]


def test_the_assisted_mark_stays_when_the_question_is_shown_again_and_is_submitted(app, monkeypatch):
    """After the hint the question shown again keeps the mark, and the answer submitted is recorded assisted."""
    q = course(app, "sticky")
    ask(app)
    course_line.press(app, "再看讲解")
    ask(app)
    assert course_line.answer_draft(app)["assisted"] is True
    course_line.press(app, CHOICES[0])
    assert app.learning_store.get_question(q["id"])["result"]["assisted"] is True


def test_the_hint_of_an_unverified_material_shows_the_material_page_and_marks_nothing(app, monkeypatch):
    """When the lesson's teaching may not be shown, 再看讲解 draws 材料待核验 and writes nothing."""
    from kanamemory import assessment_policy
    q = course(app, "unverified")
    ask(app)
    monkeypatch.setattr(assessment_policy, "teaching_allowed", lambda item, store=None: False)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.press(app, "再看讲解")
    assert log == [] and course_line.page(app) == ("learning_prerequisite", "材料待核验")
    assert "assisted" not in course_line.answer_draft(app) and stored_draft(app, q["id"]) == {"presented": True}


def test_only_actual_material_preview_saves_help_and_busy_retry_cannot_leak(app, monkeypatch):
    from kanamemory import assessment_policy

    q = course(app, "preview-aid")
    monkeypatch.setattr(assessment_policy, "teaching_allowed", lambda item, store=None: False)
    preview = Mock()
    monkeypatch.setattr(app, "show_learning_detail", preview)
    ask(app)
    course_line.press(app, "再看讲解")
    stale = course_line.control(app, "预览草稿")
    ask(app)
    course_line.press(app, "再看讲解")
    stale.on_press(stale)
    preview.assert_not_called()
    with monkeypatch.context() as locked:
        locked.setattr(app.learning_store, "save_draft", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        course_line.press(app, "预览草稿")
    assert any("数据库正忙" in t for t in course_line.texts(app))
    assert not stored_draft(app, q["id"]).get("assisted")
    preview.assert_not_called()
    course_line.press(app, "预览草稿")
    preview.assert_called_once()
    assert stored_draft(app, q["id"])["assisted"] is True
    ask(app)
    course_line.press(app, CHOICES[0])
    assert app.learning_store.get_question(q["id"])["result"]["assisted"] is True


def test_show_answer_marks_the_draft_assisted_before_the_submit_and_the_result_page(app, monkeypatch):
    """显示答案 writes the assisted draft first, then submits as revealed, then draws the result page."""
    q = course(app, "reveal")
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=(), log=log)
    course_line.press(app, "显示答案")
    made_calls = course_line.calls(log)
    assert [name for name, _, _ in made_calls] == ["save_draft", "submit", "screen"]
    assert made_calls[0] == ("save_draft", (q["id"], {"presented": True, "assisted": True}), {})
    assert made_calls[1][2]["outcome"] == "revealed" and made_calls[1][2]["assisted"] is True
    assert made_calls[2][1] == ("learning_feedback", "作答结果")


def test_the_hint_on_a_pitch_question_replaces_the_draft_with_the_editor_draft_marked_assisted(app, monkeypatch):
    """On a pitch question the hint first completes the draft as the pitch editor keeps it (a NEW draft object),
    then marks it assisted and writes it."""
    _, q = prepare_pitch(app)
    before = course_line.answer_draft(app)
    expected = {**pitch_editor_draft(q, deepcopy(before)), "assisted": True}
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.press(app, "再看讲解")
    assert course_line.calls(log) == [("save_draft", (q["id"], expected), {})]
    assert course_line.answer_draft(app) is not before and course_line.answer_draft(app) == expected


def test_a_pitch_edit_is_saved_and_becomes_the_draft_the_line_holds(app, monkeypatch):
    """A key of the pitch editor writes the edited draft at once and the line then holds that draft (the editor
    replaces the line's draft); the next hint marks that draft assisted."""
    _, q = prepare_pitch(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.press(app, "▔")
    [write] = course_line.own_calls(log)
    assert write.name == "save_draft" and write.args[0] == q["id"]
    assert write.args[1]["pitch_state"]["actions"] == ["H"]
    assert course_line.answer_draft(app) == write.args[1]
    assert stored_draft(app, q["id"])["pitch_state"]["actions"] == ["H"]
    course_line.press(app, "再看讲解")
    assert log[-1].args[1]["pitch_state"]["actions"] == ["H"] and log[-1].args[1]["assisted"] is True


@pytest.mark.parametrize("early", [False, True])
def test_listening_instructions_neither_reveal_choices_nor_change_their_order(app, monkeypatch, early):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")
    before = stored_draft(app, q["id"]).copy()
    old = course_line.press(app, "怎么答")
    note = "点喇叭可以重听。「显示选项」可提前看，听完后点一项就提交。"
    assert note in course_line.texts(app)
    assert not {q["audio_text"], *q["choices"]}.intersection(course_line.texts(app))
    assert stored_draft(app, q["id"]) == before
    if early:
        course_line.press(app, "显示选项")
    course_line.press(app, "🔊")
    assert set(q["choices"]) <= set(course_line.captions(app))
    course_line.press(app, "收起说明")
    assert note not in course_line.texts(app)
    ask(app, q["kind"])
    old.on_press(old)
    assert note not in course_line.texts(app)
    draft = stored_draft(app, q["id"])
    assert draft["audio_ok"] and draft["options_before_audio"] is early
    assert not draft.get("assisted") and not draft.get("translation_opened")


def test_the_audio_mark_is_saved_before_the_page_counts_the_audio_as_heard(app, monkeypatch):
    """播放题目 plays the question's audio; then the draft is written with audio_ok=True while the page still
    counts the audio as unheard; after the write the page counts it heard and the draft carries the flag."""
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")
    heard_at_write = []
    log = course_line.record_answer_writes(app, monkeypatch, before={
        "save_draft": lambda *args, **kwargs: heard_at_write.append(course_line.audio_heard(app))})
    course_line.press(app, "🔊")
    app.platform.play.assert_awaited_once_with("ほん")
    assert course_line.calls(log) == [
        ("save_draft", (q["id"], {"presented": True, "audio_ok": True, "options_before_audio": False}), {})]
    assert heard_at_write == [False]
    assert course_line.audio_heard(app) is True and course_line.answer_draft(app)["audio_ok"] is True


def test_a_heard_question_resumed_after_its_audio_played_counts_the_audio_as_heard(app, monkeypatch):
    """A heard question drawn again from a draft that carries audio_ok counts its audio as heard at once (no
    write), so it can be answered without playing again; without the flag it starts unheard."""
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")
    assert course_line.audio_heard(app) is False
    app.learning_store.save_draft(q["id"], {"audio_ok": True})
    log = course_line.record_answer_writes(app, monkeypatch)
    ask(app, "vocab_audio_word")
    assert log == [] and course_line.audio_heard(app) is True


def test_an_audio_mark_that_cannot_be_saved_leaves_the_audio_unheard_and_says_so(app, monkeypatch):
    """The audio played but its mark could not be written: the page keeps it unheard, the draft has no flag,
    the status line says so and the error is reported."""
    course_line.disable_prompt_autoplay(monkeypatch)
    heard_course(app)
    ask(app, "vocab_audio_word")
    error = RuntimeError("disk")

    def fail(*args, **kwargs):
        raise error
    course_line.record_answer_writes(app, monkeypatch, before={"save_draft": fail})
    errors = course_line.record_diagnostic_errors(monkeypatch)
    course_line.press(app, "🔊")
    assert course_line.audio_heard(app) is False and "audio_ok" not in course_line.answer_draft(app)
    assert "options_before_audio" not in course_line.answer_draft(app)
    assert course_line.status_text(app) == AUDIO_UNSAVED
    assert course_line.calls(errors) == [("record_error", ("learning_audio", "save", error), {})]


@pytest.mark.parametrize("early", [False, True])
def test_a_completed_listen_can_retry_only_the_write_and_preserves_actual_choice_order(app, monkeypatch, early):
    q = _short_prompt(app, monkeypatch)
    display = course_line.control(app, "显示选项")
    if early:
        display.on_press(display)
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        course_line.press(app, "🔊")
        retry = course_line.control(app, "重试保存播放状态")
        retry.on_press(retry)
        assert course_line.status_text(app) == AUDIO_UNSAVED
        assert not course_line.audio_heard(app)
        assert "拿了哪两样？" not in course_line.texts(app)
        if early:
            assert not course_line.control(app, "本と水").enabled
        else:
            assert not {"本と水", "显示选项"} & set(course_line.captions(app))
    display.on_press(display)
    assert not stored_draft(app, q["id"]).get("audio_ok")
    retry.on_press(retry)
    assert course_line.status_text(app) == ""
    assert "重试保存播放状态" not in course_line.captions(app)
    if not early:
        assert "拿了哪两样？" in course_line.texts(app)
        course_line.press(app, "直接看选项")
    assert course_line.control(app, "本と水").enabled
    assert stored_draft(app, q["id"])["audio_ok"] is True
    assert stored_draft(app, q["id"])["options_before_audio"] is early
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", lambda *_: pytest.fail("stale retry"))
        retry.on_press(retry)
    app.platform.play.assert_awaited_once_with(q["audio_text"])
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["outcome"] == "correct" and result["presentation"]["options_before_audio"] is early


def test_audio_retry_cannot_credit_a_redrawn_question_or_an_unsuccessful_play(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, q["kind"])
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        course_line.press(app, "🔊")
        retry = course_line.control(app, "重试保存播放状态")
    ask(app, q["kind"])
    retry.on_press(retry)
    app.platform.play = AsyncMock(side_effect=RuntimeError("no voice"))
    course_line.press(app, "🔊")
    assert "重试保存播放状态" not in course_line.captions(app)
    assert not stored_draft(app, q["id"]).get("audio_ok")
    assert "显示选项" in course_line.captions(app)
    assert not course_line.audio_heard(app)


@pytest.mark.parametrize("stage", ["create", "wake"])
def test_rejected_manual_audio_start_never_plays_late_or_marks_a_draft_heard(app, monkeypatch, stage):
    course_line.disable_prompt_autoplay(monkeypatch)
    heard_course(app)
    ask(app, "vocab_audio_word")
    log = course_line.record_answer_writes(app, monkeypatch)
    errors = course_line.record_diagnostic_errors(monkeypatch)
    error = RuntimeError("loop not available")
    pending = []

    def reject(*_):
        raise error

    def schedule(coroutine):
        pending.append(coroutine)
        if stage == "create":
            reject()

    with monkeypatch.context() as patch:
        patch.setattr(app.loop, "create_task", schedule)
        patch.setattr(app.loop, "call_soon", reject, raising=False)
        course_line.press(app, "🔊")
    assert course_line.calls(errors) == [("record_error", ("learning_audio", "schedule", error), {})]
    assert course_line.status_text(app) == AUDIO_FAILED
    if stage == "create":
        assert pending[0].cr_frame is None
    else:
        asyncio.run(pending.pop())
    app.platform.play.assert_not_awaited()
    assert log == [] and not course_line.audio_heard(app)
    course_line.press(app, "🔊")
    app.platform.play.assert_awaited_once_with("ほん")
    assert course_line.audio_heard(app) and course_line.status_text(app) == ""


def test_audio_focus_retry_is_not_a_voice_installation_failure(app, monkeypatch):
    from kanamemory.platform_android import AudioFocusDenied

    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")
    app.platform.play = AsyncMock(side_effect=[AudioFocusDenied("denied"), None])
    course_line.press(app, "🔊")
    assert "回到本题" in course_line.status_text(app) and "检查日语" not in course_line.status_text(app)
    assert not course_line.audio_heard(app) and not stored_draft(app, q["id"]).get("audio_ok")
    assert not set(q["choices"]).intersection(course_line.captions(app))
    course_line.press(app, "🔊")
    assert not course_line.status_text(app) and course_line.audio_heard(app)
    assert stored_draft(app, q["id"])["options_before_audio"] is False
    assert app.learning_store.get_question(q["id"])["result"] is None


def test_audio_that_fails_to_play_writes_nothing_and_says_so(app, monkeypatch):
    """A failing playback writes nothing, keeps the audio unheard and says so in the status line."""
    course_line.disable_prompt_autoplay(monkeypatch)
    heard_course(app)
    ask(app, "vocab_audio_word")
    error = RuntimeError("no voice")
    app.platform.play = AsyncMock(side_effect=error)
    log = course_line.record_answer_writes(app, monkeypatch)
    errors = course_line.record_diagnostic_errors(monkeypatch)
    course_line.press(app, "🔊")
    assert log == [] and course_line.audio_heard(app) is False
    assert course_line.status_text(app) == AUDIO_FAILED
    assert course_line.calls(errors) == [("record_error", ("learning_audio", "play", error), {})]


@pytest.mark.parametrize("retry", [True, False])
def test_failed_audio_can_turn_into_local_reading_only_after_saved_skip(app, monkeypatch, retry):
    from kanamemory import word_sound_questions as sound

    course_line.disable_prompt_autoplay(monkeypatch)
    q = course(app, "read-instead", "vocab_audio_word", prompt=sound.AUDIO_PROMPT, task=sound.AUDIO_TASK,
               choices=["本", "日"], answer="本", audio_text="ほん", requires_audio=True, strict=True)
    ask(app, q["kind"])
    learning = app.learning_store
    before = learning.get_unit(q["target_id"], q["ability"])
    action = "跳过听力，改做阅读（不计分）"
    assert action not in course_line.captions(app)
    app.platform.play = AsyncMock(side_effect=RuntimeError("no voice"))
    leave = Mock()
    monkeypatch.setattr(app, "continue_added_learning", leave)
    course_line.press(app, "🔊")
    course_line.press(app, "🔊")
    assert course_line.captions(app).count(action) == 1
    assert not {"ほん", "本", "日"}.intersection(course_line.texts(app))
    old = course_line.control(app, action)
    if retry:
        app.platform.play = AsyncMock()
        course_line.press(app, "🔊")
        old.on_press(old)
        assert app.page == "learning_question" and action not in course_line.captions(app)
        assert course_line.audio_heard(app) is True and learning.get_question(q["id"])["result"] is None
        return
    with monkeypatch.context() as patch:
        patch.setattr(learning, "submit", Mock(side_effect=ValueError("stale")))
        course_line.press(app, action)
        assert app.page == "learning_question" and "ほん" not in course_line.texts(app)
    course_line.press(app, action)
    assert course_line.page(app) == ("learning_wait", "阅读自测")
    assert "ほん" in course_line.texts(app)
    old.on_press(old)
    stale_choice = course_line.control(app, "本")
    course_line.press(app, "日")
    stale_choice.on_press(stale_choice)
    assert "再看一下正确选项" in course_line.texts(app)
    assert "选对了" not in course_line.texts(app)
    course_line.press(app, "继续学习")
    leave.assert_called_once_with()
    event, = learning.history(q["target_id"])
    assert event["rating"] is None and not event["scheduled"]
    assert learning.get_question(q["id"])["result"]["outcome"] == "cancelled"
    from kanamemory.course_line.sentence_history import compare
    match, = compare(app.store.queries, [dict(audio_text="ほん", target_id="word:another")])
    assert match.sources == {"阅读自测"} and match.other_lesson
    after = learning.get_unit(q["target_id"], q["ability"])
    assert all(after[k] == before[k] for k in ("due_at_utc", "review_count", "scheduler_state_json"))


@pytest.mark.parametrize("recover", [True, False])
def test_reading_instead_keeps_comparison_and_offers_exit_when_database_stays_busy(app, monkeypatch, recover):
    from kanamemory import word_sound_questions as sound
    from kanamemory.learning_evidence import LearningEvidenceStore

    course_line.disable_prompt_autoplay(monkeypatch)
    q = course(app, "busy-read", "vocab_audio_word", prompt=sound.AUDIO_PROMPT, task=sound.AUDIO_TASK,
               choices=["本", "日"], answer="本", audio_text="ほん", requires_audio=True, strict=True)
    ask(app, q["kind"])
    app.platform.play = AsyncMock(side_effect=RuntimeError("no voice"))
    leave = Mock()
    monkeypatch.setattr(app, "continue_added_learning", leave)
    course_line.press(app, "🔊")
    with monkeypatch.context() as patch:
        busy = Mock(side_effect=sqlite3.OperationalError("database is locked"))
        patch.setattr(LearningEvidenceStore, "record_reading_instead", busy)
        course_line.press(app, "跳过听力，改做阅读（不计分）")
        old = course_line.control(app, "不保存阅读记录，继续")
        course_line.press(app, "本")
        course_line.press(app, "继续学习")
        leave.assert_not_called()
        old.on_press(old)
        leave.assert_not_called()
        assert "选对了" in course_line.texts(app) and busy.call_count == 2
        bypass = course_line.control(app, "不保存阅读记录，继续")
        if not recover:
            bypass.on_press(bypass)
    if recover:
        course_line.press(app, "重试保存阅读记录")
        assert "选对了" in course_line.texts(app) and "重试保存阅读记录" not in course_line.captions(app)
        bypass.on_press(bypass)
        leave.assert_not_called()
        course_line.press(app, "继续学习")
    leave.assert_called_once_with()
    saved = app.learning_store.get_question(q["id"])
    assert bool(saved["draft"].get("transcript_shown")) is recover
    assert saved["result"]["outcome"] == "cancelled" and not saved["draft"].get("audio_ok")
    event, = app.learning_store.history(q["target_id"])
    assert not event["scheduled"] and event["rating"] is None


@pytest.mark.parametrize("locked", [False, True])
def test_displayed_dialogue_after_audio_failure_is_read_not_heard(app, monkeypatch, tmp_path, locked):
    from sqlite3 import OperationalError
    from kanamemory.course_line.sentence_history import compare
    from kanamemory.domain import StudyStore
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.question_kinds.grammar_audio_meaning import HEARD_REPLY_TASK
    from kanamemory.progress_backup import export_backup, import_backup

    course_line.disable_prompt_autoplay(monkeypatch)
    audio = "明日も行きますか。\nいいえ、行きません。"
    shown = "A：明日も行きますか。\nB：いいえ、行きません。"
    q = course(app, "read-dialogue", "grammar_audio_meaning", prompt=shown, task=HEARD_REPLY_TASK,
               choices=["不去", "去"], answer="不去", audio_text=audio, requires_audio=True, strict=True)
    ask(app, q["kind"])
    candidates = [dict(audio_text=audio, target_id="grammar:other")]
    evidence = LearningEvidenceStore(app.store)
    assert not evidence.record_reading_instead(q["id"], shown)
    app.platform.play = AsyncMock(side_effect=RuntimeError("no voice"))
    monkeypatch.setattr(app, "continue_added_learning", Mock())
    course_line.press(app, "🔊")
    assert not compare(app.store.queries, candidates)[0].sources
    with monkeypatch.context() as patch:
        if locked:
            patch.setattr(LearningEvidenceStore, "record_reading_instead",
                          Mock(side_effect=OperationalError("database is locked")))
        course_line.press(app, "跳过听力，改做阅读（不计分）")
    assert shown in course_line.texts(app)
    assert not evidence.record_reading_instead(q["id"], audio)
    assert bool(compare(app.store.queries, candidates)[0].sources) is not locked
    course_line.press(app, "继续学习")
    assert compare(app.store.queries, candidates)[0].sources == {"阅读自测"}
    assert not compare(app.store.queries, candidates, exclude_id=q["id"])[0].sources
    saved = app.learning_store.get_question(q["id"])
    assert saved["result"]["outcome"] == "cancelled" and not saved["draft"].get("audio_ok")
    event, = app.learning_store.history(q["target_id"])
    assert not event["scheduled"] and event["rating"] is None
    with StudyStore(tmp_path / "read-dialogue", time_zone="UTC") as restored:
        import_backup(restored, export_backup(app.store))
        match, = compare(restored.queries, candidates)
        assert match.lines() == ("相同原句（含其他课） · 阅读自测",)


def test_reading_alternative_rejects_unknown_or_ambiguous_prompts():
    from kanamemory.course_line.gap_feedback import reading_instead
    from kanamemory.question_kinds.vocab_choice import AUDIO_MEANING_PROMPT

    q = dict(kind="vocab_audio_meaning", prompt=AUDIO_MEANING_PROMPT, task="先播放，再选择。",
             choices=["书", "太阳"], answer="书", input_mode="choice", audio_text="ほん", requires_audio=True,
             strict=True, practice=dict(schema_version=1, reviewed=True, scaffold="recognition",
                                        task_family="audio_meaning_choice"))
    assert reading_instead(q).sentence == "ほん"
    legacy = dict(q, prompt="听音", task="听到的亲属词是什么意思？", audio_text="あね", practice=None)
    assert reading_instead(legacy).title == "选择这个亲属词的意思"
    assert reading_instead(dict(legacy, task="听到什么？")) is None
    for change in (dict(guided=True), dict(audio_text=""), dict(practice={}), dict(choices=["书", "书"]),
                   dict(personal_rubric=True), dict(accepted_answers=["书", "太阳"]), dict(day0_practice=True)):
        assert reading_instead(dict(q, **change)) is None


def test_reason_only_uses_confirmed_dispatch_flags():
    from kanamemory.course_line.answer_display import practice_reason

    assert practice_reason({}) is None
    assert practice_reason({"dispatch_priority": (4, 0)}) is None
    assert practice_reason({"service_reason": "first_ability_check"}) is None
    first = {"service_reason": "first_ability_check", "protected_unassessed_ability": True}
    assert "还没有正式评分" in practice_reason(first)
    assert "今天学过" in practice_reason(first, day0=True)
    assert "加练" in practice_reason(first, early=True)
    assert "短间隔" in practice_reason({"dispatch_priority": (2, 0)})
    assert "即使上次答对" in practice_reason({"dispatch_priority": (3, 0)})
    from kanamemory.course_planning import carry_selection_reason
    for reason, cue in (("cued_step", "一点提示"), ("after_cue", "独立回想"),
                        ("requested_again", "你选了「再学一次」"),
                        ("reading_uncertain", "换组选项"),
                        ("listening_background_wait", "先练另一题"),
                        ("listening_background_practice", "先听大意"),
                        ("context_retrieval", "换个句子"), ("segment_followup", "那一段"),
                        ("kana_recovery", "和本课的整词读音不同"),
                        ("word_sentence_change", "同一词形"),
                        ("listening_sentence_change", "换一句听"),
                        ("background_reading", "读音待确认"),
                        ("background_word", "待确认的词义"),
                        ("meaning_in_context", "放进句子"), ("meaning_alone", "这次单独看词")):
        question = {"answer": "正解"}
        carry_selection_reason({"selection_reason": reason, "history": "隐私"}, question)
        assert question == {"selection_reason": reason, "answer": "正解"}
        current = {"question": question, "dispatch_priority": (3, 0)}
        assert cue in practice_reason(current) and "正解" not in practice_reason(current)
        assert "今天学过" in practice_reason(current, day0=True)
        assert "加练" in practice_reason(current, early=True)
        assert "还没有正式评分" in practice_reason({**first, **current})


def test_resume_and_group_reasons_only_describe_actual_dispatch_evidence():
    from kanamemory.course_line.answer_display import TRANSFER_REASON, practice_reason
    draft = {"answer": "未公开输入"}
    saved = {"dispatch_priority": (1, 0), "draft": draft}
    assert "输入已保留" in practice_reason(saved, started=True)
    assert "未公开输入" not in practice_reason(saved, started=True)
    assert practice_reason(dict(saved, draft={"presented": True})) is None
    assert practice_reason(dict(saved, result={"correct": True}), started=True) is None
    shown = {"dispatch_priority": (3, 0), "question": {"id": "current"},
             "operation_group_anchor_id": "first", "operation_group_resume": False}
    assert "操作相同" in practice_reason(shown)
    assert "操作相同" not in practice_reason(dict(shown, operation_group_anchor_id="current"))
    assert "已经打开" in practice_reason(dict(shown, operation_group_resume=True))
    assert "加练" in practice_reason(shown, early=True)
    assert practice_reason(dict(saved, question={"selection_reason": "grammar_transfer"})) == TRANSFER_REASON


@pytest.mark.parametrize("hidden", [False, True])
def test_previous_question_and_draft_wait_until_the_listening_choice_is_final(app, monkeypatch, hidden):
    from kanamemory.course_line.answer import CourseAnswering

    course_line.disable_prompt_autoplay(monkeypatch)
    old = dict(prompt="本を買った。", kind="vocab_meaning", draft={"parts": ["ほ", "ん"]}, answer="旧答案")
    if hidden:
        old.update(kind="listening_comprehension", audio_text="ほんをかった")
    monkeypatch.setattr(CourseAnswering, "replaced", lambda service, question: old)
    q = course(app, "replacement", "vocab_audio_word", audio_text="ほん", choices=["本", "日"], answer="本")
    ask(app, q["kind"])
    for heard in (False, True):
        if heard:
            course_line.press(app, "🔊")
        assert "原题与草稿" not in course_line.captions(app)
        assert not {"本を買った。", "ほん", "旧答案"} & set(course_line.texts(app))
        assert not stored_draft(app, q["id"]).get("assisted")
    course_line.press(app, "本")
    before = app.learning_store.get_question(q["id"])
    course_line.press(app, "原题与草稿")
    texts = course_line.texts(app)
    assert "ほん" in texts and "旧答案" not in texts
    assert ("本を買った。" in texts) is not hidden
    assert ("原题的题干已隐藏。" in texts) is hidden
    course_line.press(app, "收起原题与草稿")
    assert app.learning_store.get_question(q["id"]) == before


def test_archive_of_a_hidden_old_prompt_stays_hidden_on_an_ordinary_question(app, monkeypatch):
    from kanamemory.course_line.answer import CourseAnswering

    old = dict(prompt="隐藏的句子", prompt_visible=False, draft={"answer": "旧稿"}, answer="旧答案")
    monkeypatch.setattr(CourseAnswering, "replaced", lambda service, question: old)
    q = course(app, "replacement-public")
    ask(app)
    stale = course_line.control(app, "原题与草稿")
    ask(app)
    stale.on_press(stale)
    assert stale.text == "原题与草稿"
    before = stored_draft(app, q["id"])
    course_line.press(app, "原题与草稿")
    assert "旧稿" in course_line.texts(app)
    assert not {"旧答案", "隐藏的句子"} & set(course_line.texts(app))
    course_line.press(app, "收起原题与草稿")
    assert "旧稿" not in course_line.texts(app)
    assert stored_draft(app, q["id"]) == before


@pytest.mark.parametrize(("kind", "family", "mode", "goal"), [
    ("grammar_meaning", "information_extraction", "choice", "细节"),
    ("grammar_meaning", "grammar_in_context", "choice", "用法"),
    ("grammar_meaning", "usage_judgment", "choice", "是否合适"),
    ("grammar_meaning", "nuance_contrast", "choice", "语气"),
    ("grammar_cloze", "contextual_completion", "choice", "认出"),
    ("grammar_cloze", "contextual_completion", "text", "自己想起"),
    ("targeted_correction", "targeted_correction", "text", "用法问题"),
    ("controlled_sentence_production", "controlled_sentence_production", "text", "组织表达"),
    ("reading_comprehension", "sentence_interpretation", "choice", "整句的意思"),
    ("vocab_usage", "contextual_completion", "text", "词形"),
    ("vocab_reading", "contextual_reading", "text", "自己想起读音"),
    ("vocab_reading", "vocab_reading", "text", "自己想起读音"),
    ("vocab_meaning", "meaning_choice", "choice", "本课的词义"),
    ("vocab_orthography", "orthography_choice", "choice", "对应的写法"),
])
def test_practice_goal_uses_reviewed_task_only_and_never_quotes_answers(kind, family, mode, goal):
    from kanamemory.question_presentation import practice_goal

    meta = dict(schema_version=1, reviewed=True, task_family=family,
                scaffold="recognition" if mode == "choice" else "retrieval")
    q = dict(kind=kind, input_mode=mode, practice=meta, answer="正解", feedback="反馈", prompt="原题")
    assert goal in practice_goal(q)
    assert not any(field in practice_goal(q) for field in ("正解", "反馈", "原题"))
    for change in (dict(guided=True), dict(prompt_visible=False), dict(practice=dict(meta, reviewed=False)),
                   dict(practice=dict(meta, scaffold="cued")), dict(ai_generated=True), dict(practice=None)):
        assert not practice_goal(dict(q, **change))


@pytest.mark.parametrize("kind, family, mode", [
    ("grammar_reorder", "sentence_reconstruction", "reorder"),
    ("vocab_usage", "translation_wordbank", "reorder"),
    ("grammar_cloze", "multi_gap", "multi_cloze"),
    ("grammar_transform", "form_transformation", "text"),
])
def test_guided_controls_have_a_goal_without_claiming_independent_recall(kind, family, mode):
    from kanamemory.question_presentation import practice_goal

    meta = dict(schema_version=1, reviewed=True, task_family=family, scaffold="cued")
    q = dict(kind=kind, input_mode=mode, practice=meta, answer="正解", task="原题", prompt="原文")
    assert practice_goal(q) and not any(s in practice_goal(q) for s in ("正解", "原题", "原文", "独立"))
    for changes in (dict(input_mode="choice"), dict(practice=dict(meta, task_family=[])),
                    dict(practice=dict(meta, reviewed=False)), dict(has_hidden_transcript=True)):
        assert not practice_goal(dict(q, **changes))


def test_reason_does_not_expose_contents_or_use_a_hint(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    head = app.learning_store.current(["vocab_audio_word"])
    head.update(dispatch_priority=(3, 10), recent_review=True)
    app.show_learning_question(head)
    before = stored_draft(app, q["id"])
    assert not any("这题练什么" in line for line in course_line.texts(app))
    old = course_line.press(app, "为什么练这题")
    assert any("最近才开始复习" in line for line in course_line.texts(app))
    assert "这题练什么 · 听到词音，能否认出对应的写法？" in course_line.texts(app)
    assert not {"本", "日", "ほん"} & set(course_line.texts(app))
    course_line.press(app, "收起排题说明")
    assert stored_draft(app, q["id"]) == before and not before.get("assisted")
    app.show_learning_question(head)
    old.on_press(old)
    assert old.text == "为什么练这题"
    assert not any("这题练什么" in line for line in course_line.texts(app))
    assert not any("最近才开始复习" in line for line in course_line.texts(app))


def test_why_a_correct_answer_returned_does_not_disclose_or_change_the_draft(app):
    q = typed_course(app, selection_reason="requested_again", draft={"answer": "途中"})
    ask(app)
    before = stored_draft(app, q["id"])
    assert not any("上次答对后" in t for t in course_line.texts(app))
    course_line.press(app, "为什么练这题")
    assert any("你选了「再学一次」" in t for t in course_line.texts(app))
    assert q["answer"] not in course_line.texts(app)
    course_line.press(app, "收起排题说明")
    assert stored_draft(app, q["id"]) == before and not before.get("assisted")


def test_cross_word_explanation_allows_one_correction_without_exposing_answers_or_grading(app, monkeypatch):
    import sqlite3
    from kanamemory.course_line.answer_display import TRANSFER_DISPUTED, TRANSFER_REASON
    q = typed_course(app, selection_reason="grammar_transfer", draft={"answer": "未写完"})
    ask(app)
    original = stored_draft(app, q["id"])
    assert original.get("answer") == "未写完" and original.get("presented") and not original.get("assisted")
    schedule = app.learning_store.get_unit(q["target_id"], q["ability"])
    assert TRANSFER_REASON not in course_line.texts(app)
    course_line.press(app, "为什么练这题")
    assert TRANSFER_REASON in course_line.texts(app) and q["answer"] not in course_line.texts(app)
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(side_effect=sqlite3.OperationalError("database is locked")))
        old = course_line.press(app, "这两次错因不同")
        assert "重试" in old.text and TRANSFER_DISPUTED not in course_line.texts(app)
    assert stored_draft(app, q["id"]) == original
    course_line.press(app, "收起排题说明")
    old.on_press(old)
    assert stored_draft(app, q["id"]) == original
    course_line.press(app, "为什么练这题")
    button = course_line.press(app, "这两次错因不同")
    assert TRANSFER_DISPUTED in course_line.texts(app)
    assert stored_draft(app, q["id"]) == dict(original, transfer_disputed=True)
    ask(app)
    course_line.press(app, "为什么练这题")
    assert TRANSFER_DISPUTED in course_line.texts(app) and "这两次错因不同" not in course_line.texts(app)
    before = app.store._db.total_changes
    button.on_press(button)
    assert app.store._db.total_changes == before
    assert app.learning_store.get_unit(q["target_id"], q["ability"]) == schedule
    assert not app.learning_store.practice_history(q["target_id"], q["ability"])


@pytest.mark.parametrize("retry", ["empty", "romaji", "busy", "reveal", "wrong", "unknown"])
def test_prefill_refusals_are_observed_without_regrading_the_typed_answer(app, monkeypatch, retry):
    from kanamemory import practice_round
    from kanamemory.course_operation_group import Review
    from kanamemory.course_line.answer import CourseAnswering
    from kanamemory.course_line.answer_model import Busy

    q = course(app, "input-check", "grammar_cloze", input_mode="text", prompt="買（　）ます。",
               task="用假名补全句子。", choices=[], answer="い", strict=retry != "unknown")
    qid = q["id"]
    practice_round.enable(app.store)
    practice_round.begin(app.store)
    sample = practice_round.operation_sample(app.store, create=True)
    sample.show(Review("first", "prior", "choice", "grammar", 0), False)
    sample.complete("first")
    sample.show(Review(qid, q["target_id"], "fill_gap", "grammar", 0), False)
    ask(app, "grammar_cloze")
    app.submit_learning_answer("", question_id="old")
    assert sample.input_returned is None
    if retry == "busy":
        with monkeypatch.context() as scoped:
            scoped.setattr(CourseAnswering, "record", lambda *_: Busy())
            app.submit_learning_answer("い", question_id=qid)
        assert sample.input_returned is None
    if retry in {"empty", "romaji"}:
        field = course_line.answer_field(app)
        if retry == "romaji":
            course_line.type_into(field, "k")
        for _ in range(2):
            course_line.press(app, "提交")
            assert sample.input_returned is True and not sample.input_checks
            assert app.learning_store.get_question(qid)["result"] is None
        ask(app, "grammar_cloze")
    if retry == "reveal":
        app.submit_learning_answer("", revealed=True, question_id=qid)
    else:
        course_line.type_into(course_line.answer_field(app), "あ" if retry in {"wrong", "unknown"} else "い")
        course_line.press(app, "提交")
    result = app.learning_store.get_question(qid)["result"]
    assert result and not sample.input_checks
    sample.complete(qid, result=result)
    if retry == "reveal":
        assert not sample.input_checks
    else:
        assert sample.input_checks == {(False, True): (int(retry in {"empty", "romaji"}), 1)}
        assert result["correct"] is {"wrong": False, "unknown": None}.get(retry, True)
        assert not result.get("assisted")
    assert "input_returned" not in result["presentation"] and sample.input_returned is None


def test_context_choice_help_only_explains_controls_and_leaves_answer_independent(app):
    from kanamemory import practice_round
    from kanamemory.course_operation_group import Review

    kind = "vocab_context_choice"
    q = course(app, "context-operation", kind, prompt="（　）を買います。", task="文脈で選ぶ",
               choices=["切符", "切手"], answer="切符")
    practice_round.enable(app.store)
    practice_round.begin(app.store)
    sample = practice_round.operation_sample(app.store, create=True)
    sample.show(Review("before", "prior", "choice", "word", 0), False)
    sample.complete("before")
    sample.show(Review(q["id"], q["target_id"], "choice", "word", 0), False)
    ask(app, kind)
    assert sample.help_opened is False
    before = stored_draft(app, q["id"])
    assert not any("直接提交" in line for line in course_line.texts(app))
    old = course_line.press(app, "怎么答")
    assert sample.help_opened is True and not sample.instructions
    assert any("点选后直接提交" in line for line in course_line.texts(app))
    course_line.press(app, "收起说明")
    assert stored_draft(app, q["id"]) == before and not before.get("assisted")
    ask(app, kind)
    assert sample.help_opened is True
    old.on_press(old)
    assert old.text == "怎么答" and "怎么答" in course_line.captions(app)
    course_line.press(app, "怎么答")
    course_line.press(app, "切符")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted")
    assert "translation_opened" not in result["presentation"]
    assert not sample.instructions
    sample.complete(q["id"], result=result)
    assert sample.instructions == {(False, False): (1, 1)}
    assert sample.responses == {(False, False): (1, 0, 0, 0)}


def _short_prompt(app, monkeypatch, *, typing=True, strict=False):
    from kanamemory import listening_replies
    from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION

    course_line.disable_prompt_autoplay(monkeypatch)
    kind = "grammar_audio_meaning"
    q = course(app, "heard-trial", kind, audio_text="ほんとみず", choices=["本と水", "日"], answer="本と水", strict=strict)
    app.store.set_setting(PREFS, {"enabled": [kind] + (["vocab_reading"] if typing else []),
                                  SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    row = {"question": "拿了哪两样？", "accepted": ["书和水", "水と本"], "partial": ["书"],
           "indeterminate": ["昨天"], "wrong": ["没拿"]}
    monkeypatch.setattr(listening_replies, "find_row", lambda q: row)
    ask(app, kind)
    return q


def test_short_reply_quoting_audio_falls_through_without_recording_a_prompt(app, monkeypatch):
    from kanamemory import listening_replies

    q = _short_prompt(app, monkeypatch)
    monkeypatch.setattr(listening_replies, "find_row", lambda q: {"question": "「ホントミズ」是什么意思？"})
    course_line.press(app, "🔊")
    assert "记下短答" not in course_line.captions(app)
    assert "本と水" in course_line.captions(app)
    assert not any("ホントミズ" in line for line in course_line.texts(app))
    assert "reply_prompt_seen" not in stored_draft(app, q["id"])


def test_saved_short_reply_blocks_automatic_content_exchange_and_resumes_ungraded(app, monkeypatch):
    from kanamemory.learning_replacement import LearningReplacementStore, question_receipt

    q = _short_prompt(app, monkeypatch)
    course_line.press(app, "🔊")
    field = next(v for v in descendants(app.body) if v.placeholder == "中文或日文均可")
    field.value = "没拿"
    course_line.press(app, "记下短答")
    learning = app.learning_store
    before = learning.get_question(q["id"])
    assert before["draft"]["reply_before_choices"] == "wrong"
    assert before["result"] is None and "没拿" not in str(before["draft"])
    replacement = LearningReplacementStore(learning)
    with pytest.raises(ValueError, match="原草稿"):
        replacement.prepare_question(q["id"], retired=True, now=app._test_clock[0])
    with app.store._db:
        app.store._db.execute("BEGIN IMMEDIATE")
        with pytest.raises(ValueError, match="只能替换尚未作答"):
            replacement.exchange_in_transaction(q["id"], q, now=app._test_clock[0])
    assert question_receipt(app.store, q["id"]) is None
    assert learning.get_question(q["id"]) == before
    ask(app, q["kind"])
    assert "记下短答" not in course_line.captions(app)
    course_line.press(app, "本と水")
    result = learning.get_question(q["id"])["result"]
    assert result["correct"] and result["presentation"]["reply_before_choices"] == "wrong"


def test_short_reply_done_retries_and_never_confirms_a_formal_choice(app, monkeypatch):
    import sqlite3
    from kanamemory import ui_components

    companion = []
    monkeypatch.setattr(ui_components, "bind_keyboard_companion", lambda *controls: companion.append(controls))
    q = _short_prompt(app, monkeypatch)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    assert any(group[0] is field and len(group) == 3 for group in companion)
    field.value = "书和水"
    for error in (KeyError("old"), sqlite3.OperationalError("database is locked")):
        with monkeypatch.context() as failed:
            def refuse(*args, **kwargs):
                raise error
            failed.setattr(app.learning_store, "record_listening_reply", refuse)
            field.on_confirm(field)
        assert field.value == "书和水" and "本と水" not in course_line.captions(app)
        assert "reply_before_choices" not in stored_draft(app, q["id"])
    field.on_confirm(field)
    assert "本と水" in course_line.captions(app)
    field.value = "没拿"
    field.on_confirm(field)
    saved = app.learning_store.get_question(q["id"])
    assert saved["draft"]["reply_before_choices"] == "accepted" and not saved["result"]
    assert "书和水" not in str(saved["draft"])
    course_line.press(app, "本と水")
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


def test_short_reply_done_from_a_dismissed_field_cannot_replace_skip_or_write_another_answer(app, monkeypatch):
    q = _short_prompt(app, monkeypatch)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书"
    course_line.press(app, "直接看选项")
    field.on_confirm(field)
    ask(app, q["kind"])
    field.on_confirm(field)
    saved = app.learning_store.get_question(q["id"])
    assert "reply_before_choices" not in saved["draft"] and not saved["result"]


@pytest.mark.parametrize("action", ["button", "done", "skip"])
def test_native_listening_reply_does_not_record_composing_text(app, native_course_screen, monkeypatch, action):
    from json import dumps

    from kanamemory.answer_input_ui import INCOMPLETE_IME

    port = native_course_screen
    q = _short_prompt(app, monkeypatch)
    assert port.press("🔊")
    field = next(item for item in port.controls() if item["kind"] == "field")
    bridge, token = port.bridge, port.screen["token"]
    assert bridge.dispatch(token, field["id"], "edit", dumps({"text": "书", "composing_start": 0}))
    if action == "skip":
        assert port.press("直接看选项")
        assert "reply_before_choices" not in stored_draft(app, q["id"])
    else:
        def submit():
            return (port.press("记下短答") if action == "button"
                    else bridge.dispatch(token, field["submit"], "click", ""))

        assert submit()
        assert "reply_before_choices" not in stored_draft(app, q["id"])
        assert any(item.get("text") == INCOMPLETE_IME for item in port.controls())
        assert not any(item.get("text") == "本と水" for item in port.controls())
        assert bridge.dispatch(token, field["id"], "edit", dumps({"text": "书", "composing_start": -1}))
        assert any(item.get("text") == "可跳过。只有接下来的选择题计分。" for item in port.controls())
        assert not any(item.get("text") == INCOMPLETE_IME for item in port.controls())
        assert submit()
        assert stored_draft(app, q["id"])["reply_before_choices"] == "partial"
    assert app.learning_store.get_question(q["id"])["result"] is None
    assert not bridge.dispatch(token, field["submit"], "click", "")
    assert port.press("本と水")
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


@pytest.mark.parametrize("text,tier", [("书", "partial"), ("书和水", "accepted"), ("其他", "unlisted")])
def test_first_reply_survives_replay_and_result_without_becoming_grade(app, monkeypatch, text, tier):
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.listening_replies import LABELS

    q = _short_prompt(app, monkeypatch)
    with pytest.raises(ValueError):
        app.learning_store.record_listening_reply(q["id"], "accepted")
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    assert "本と水" not in course_line.captions(app)
    old = course_line.control(app, "记下短答")
    course_line.press(app, "记下短答")
    assert "reply_before_choices" not in stored_draft(app, q["id"])
    field.value = text
    course_line.press(app, "🔊")
    assert field in list(descendants(app.body))
    course_line.press(app, "记下短答")
    assert stored_draft(app, q["id"])["reply_before_choices"] == tier
    identity = stored_draft(app, q["id"])["reply_identity"]
    assert len(identity) == 64
    from kanamemory.question_instruction_ui import listening_choice_cue
    assert any(listening_choice_cue(q) == v.text for v in descendants(app.body))
    assert "查看短答示例" not in course_line.captions(app)
    assert text not in str(stored_draft(app, q["id"]))
    assert app.learning_store.get_question(q["id"])["result"] is None
    field.value = "没拿"
    old.on_press(old)
    app.learning_store.save_draft(q["id"], {"reply_before_choices": "wrong", "reply_identity": "x"})
    assert stored_draft(app, q["id"])["reply_identity"] == identity
    with pytest.raises(ValueError):
        app.learning_store.record_listening_reply(q["id"], "wrong")
    ask(app, q["kind"])
    assert "记下短答" not in course_line.captions(app)
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["presentation"]["reply_before_choices"] == tier
    assert result["presentation"]["reply_identity"] == identity
    assert result["assessment_contract"]["scaffold"] == "recognition" and result["correct"]
    assert any(LABELS[tier] in (v.text or "") for v in descendants(app.body))
    assert not any(v.text == "书和水" for v in descendants(app.body))
    course_line.press(app, "查看短答示例")
    assert any(v.text == "书和水" for v in descendants(app.body))
    assert any(v.text == "水と本" for v in descendants(app.body))
    assert any(v.text == "拿了哪两样？" for v in descendants(app.body))
    course_line.press(app, "收起短答示例")
    assert not any(v.text == "水と本" for v in descendants(app.body))
    assert not any(v.text == "书和水" for v in descendants(app.body))
    assert app.learning_store.get_question(q["id"])["result"] == result
    now = app._test_clock[0] + timedelta(minutes=1)
    app.learning_store.finalize(q["id"], 3, now=now)
    rows = app.store.queries.course_answer_history(q["target_id"])
    stats, = _formal_answer_progress(rows, app.store.study_day, now).values()
    assert stats["actions"] == {"短答后选择": (1, 1)}
    assert stats["reply_choices"] == {tier: (1, 1)}
    assert stats["built_in_cues"]
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    svc = ReadOnlyRecordsService(app.store, app.learning_store, None, include_course_responses=True)
    before = app.store.read_revision()
    entry, = svc.load_page(active_tab="history", status_filter="短答后选择").history_rows
    assert "选项前短答 · " + LABELS[tier] + " · 随后选对" in entry.detail_line
    assert entry.final_choice and entry.response == "本と水" and text not in entry.response
    assert not svc.load_page(active_tab="history", status_filter="课程错答").history_rows
    assert not svc.load_page(active_tab="history", query=text).history_rows
    assert app.store.read_revision() == before


@pytest.mark.parametrize("submitted", [False, True])
def test_startup_archive_keeps_the_short_reply_distinct_from_an_unrated_choice(app, monkeypatch, submitted):
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.practice_archive import archive_previous_rounds, archived_question
    from kanamemory.records.service import RecordsService

    q = _short_prompt(app, monkeypatch, strict=True)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书"
    course_line.press(app, "记下短答")
    if submitted:
        course_line.press(app, "日")
    units = app.learning_store.get_item(q["target_id"])["units"]
    now = app._test_clock[0] + timedelta(minutes=1)
    assert archive_previous_rounds(app.store, now=now)["course"] == 1
    assert not archive_previous_rounds(app.store, now=now)["course"]
    receipt = archived_question(app.store, q["id"])
    assert receipt["evidence"]["draft"]["reply_before_choices"] == "partial"
    assert "书" not in str(receipt["evidence"]["draft"])
    svc = ReadOnlyRecordsService(app.store, app.learning_store, None, include_course_responses=True)
    before = app.store.read_revision()
    _, model = RecordsService(app.store, app.learning_store).load_page()
    rows = svc.load_page(active_tab="history", status_filter="未评级作答", now=now).history_rows
    if submitted:
        note = "选项前短答 · 只答了一部分（不计分）\n最终选择　日"
        assert len(rows) == len(model.observations) == 1
        assert model.observations[0].answered_text == note and note in rows[0].detail_line
        assert not rows[0].reply_recall and "本と水" not in rows[0].detail_line
    else:
        assert not rows and not model.observations
    for label in ("短答后选择", "课程评分", "课程错答"):
        assert not svc.load_page(active_tab="history", status_filter=label, now=now).history_rows
    assert not app.learning_store.history() and app.learning_store.get_item(q["target_id"])["units"] == units
    assert app.store.read_revision() == before


def test_backup_preserves_only_the_short_observation_then_one_final_choice(app, monkeypatch, tmp_path):
    from kanamemory import listening_replies
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from kanamemory.progress_backup import export_backup, import_backup, inspect_backup

    q = _short_prompt(app, monkeypatch, strict=True)
    qid, cid = q["id"], q["target_id"]
    private = "我临时编的短答不要保存"
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = private
    course_line.press(app, "记下短答")
    original = app.learning_store.get_question(qid)
    assert original["draft"]["reply_before_choices"] == "unlisted"
    assert private not in str(original)
    now = app._test_clock[0] + timedelta(minutes=1)
    dest = tmp_path / "short-reply-restore"
    payload = export_backup(app.store)
    with StudyStore(dest, time_zone="UTC") as restored:
        inspect_backup(restored, payload)
        import_backup(restored, payload)
    with StudyStore(dest, time_zone="UTC") as restored:
        learning = LearningStore(restored)
        assert learning.get_question(qid) == original and not learning.history(cid)
        learning.submit(qid, "本と水", True, presentation=dict(audio_used=True, options_before_audio=False), now=now)
        learning.finalize(qid, 3, now=now)
        event, = learning.history(cid)
        result = learning.get_question(qid)["result"]
        assert result["presentation"]["reply_identity"] == original["draft"]["reply_identity"]
        assert result["presentation"]["reply_before_choices"] == "unlisted"
        assert private not in str(result)
        units = learning.get_item(cid)["units"]
        payload = export_backup(restored)
    with StudyStore(tmp_path / "after-final-choice", time_zone="UTC") as restored:
        import_backup(restored, payload)
        import_backup(restored, payload)
        learning = LearningStore(restored)
        svc = ReadOnlyRecordsService(restored, learning, None, include_course_responses=True)

        def read():
            row, = svc.load_page(active_tab="history", status_filter="短答后选择", now=now).history_rows
            assert row.response == "本と水" and "说法未收录，不判对错" in row.detail_line
            assert "随后选对" in row.detail_line and private not in str(row)
            return row

        before = restored.read_revision()
        row = read()
        assert row.reply_recall == ("拿了哪两样？", "书和水") and not row.revisit_reply
        changed = dict(listening_replies.find_row(q), question="换一个问题")
        monkeypatch.setattr(listening_replies, "find_row", lambda _: changed)
        row = read()
        assert not row.reply_recall and not row.recall_voice
        assert learning.history(cid) == [event] and learning.get_item(cid)["units"] == units
        assert learning.get_question(qid)["result"] == result
        assert restored.read_revision() == before


@pytest.mark.parametrize("strict", [True, False])
def test_short_reply_can_reach_the_point_before_an_incorrect_or_unrated_choice(app, monkeypatch, strict):
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.browse_bank.ui.pages import _history_rows
    from kanamemory import ui_components as u
    from support.fake_ui import text_of

    q = _short_prompt(app, monkeypatch, strict=strict)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书和水"
    course_line.press(app, "记下短答")
    course_line.press(app, "日")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["answered_text"] == "日" and result["outcome"] == ("incorrect" if strict else "unresolved")
    assert result["presentation"].get("reply_before_choices") == "accepted", result["presentation"]
    saved = app.learning_store.finalize(q["id"], 1, now=app._test_clock[0] + timedelta(minutes=1))
    assert saved["scheduled"] is strict
    history = ReadOnlyRecordsService(app.store, app.learning_store, None, include_course_responses=True)
    model = history.load_page(active_tab="history", status_filter="短答后选择", query="日")
    assert model.history_rows, history.load_page(active_tab="history").history_rows
    entry, = model.history_rows
    errors = history.load_page(active_tab="history", status_filter="课程错答").history_rows
    assert entry.reply_recall == ("拿了哪两样？", "书和水") and entry.recall_voice == q["audio_text"]
    assert entry.reply_note == "答到要点" and not entry.revisit_reply
    assert entry.reply_check.label("书和水") == "答到要点"
    assert entry.reply_alternate == "水と本"
    plain = replace(entry, reply_recall=None, recall_voice="", reply_note="", reply_check=None, reply_alternate="")
    assert errors == ((plain,) if strict else ())
    visible = text_of(u.col(*_history_rows(model, lambda: True)))
    assert "选项前短答 · 答到要点 · " + ("随后选错" if strict else "随后选择未计分") in visible
    assert "短答不参与评分" in visible and "最终选择　日" in visible
    assert "书和水" not in visible and "本と水" not in visible and "水と本" not in visible


@pytest.mark.parametrize("change", ["replaced", "removed", "disabled", "listening_off", "unreadable", "locked"])
def test_stale_short_reply_can_still_continue_without_saving_a_false_observation(app, monkeypatch, change):
    from kanamemory import listening_replies
    from kanamemory.answer_input import COURSE_NON_TYPING

    q = _short_prompt(app, monkeypatch)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书和水"
    if change == "disabled":
        app.store.set_setting(COURSE_NON_TYPING, True)
    elif change == "listening_off":
        app.store.set_setting(PREFS, {**app.store.get_setting(PREFS), "enabled": ["vocab_reading"]})
    elif change in {"unreadable", "locked"}:
        def unavailable(_):
            if change == "locked":
                import sqlite3
                raise sqlite3.OperationalError("database is locked")
            raise OSError("missing content")
        monkeypatch.setattr(listening_replies, "find_row", unavailable)
    else:
        original = listening_replies.find_row(q)
        replacement = dict(original, question="换了一个问题？") if change == "replaced" else None
        monkeypatch.setattr(listening_replies, "find_row", lambda _: replacement)
    course_line.press(app, "记下短答")
    assert any("请直接看选项" in (v.text or "") for v in descendants(app.body))
    assert "reply_before_choices" not in stored_draft(app, q["id"])
    assert field.value == "书和水"
    course_line.press(app, "直接看选项")
    if change == "listening_off":
        course_line.press(app, "本と水")
        assert "此题型已关闭" in course_line.status_text(app)
        assert app.learning_store.get_question(q["id"])["result"] is None
        app.store.set_setting(PREFS, {**app.store.get_setting(PREFS), "enabled": [q["kind"], "vocab_reading"]})
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] is True and "reply_before_choices" not in result["presentation"]


@pytest.mark.parametrize("change", ["choices", "hint", "translation", "listening_off", "no_text", "voice_lost",
                                    "earlier_prompt", "earlier_answer"])
def test_mid_play_changes_preserve_what_preceded_the_choice(app, monkeypatch, change):
    from kanamemory.answer_input import COURSE_NON_TYPING

    q = _short_prompt(app, monkeypatch)
    pending = []
    run_task = app.loop.create_task
    app.loop.create_task = pending.append
    early = course_line.control(app, "显示选项")
    course_line.press(app, "🔊")

    async def during(_text):
        if change == "choices":
            early.on_press(early)
            assert not course_line.control(app, "本と水").enabled
        elif change == "hint":
            course_line.press(app, "再看讲解")
        elif change == "translation":
            app.learning_store.save_draft(q["id"], {}, translation_opened=True)
        elif change == "listening_off":
            app.store.set_setting(PREFS, {**app.store.get_setting(PREFS), "enabled": ["vocab_reading"]})
        elif change == "no_text":
            app.store.set_setting(COURSE_NON_TYPING, True)
        elif change in {"earlier_prompt", "earlier_answer"}:
            app.learning_store.save_draft(q["id"], {"audio_ok": True, "options_before_audio": False})
            app.learning_store.record_listening_prompt(q["id"])
            if change == "earlier_answer":
                app.learning_store.record_listening_reply(q["id"], "partial", identity="c" * 64)
        else:
            app.platform.tts_ready = False

    app.platform.play.side_effect = during
    asyncio.run(pending.pop())
    if change == "hint":
        assert not stored_draft(app, q["id"]).get("audio_ok")
        assert app.page == "learning_prerequisite"
        ask(app, q["kind"])
        app.platform.play.side_effect = None
        course_line.press(app, "🔊")
        asyncio.run(pending.pop())
    draft = stored_draft(app, q["id"])
    assert draft["audio_ok"] is True and draft["options_before_audio"] is (change == "choices")
    assert bool(draft.get("reply_prompt_seen")) is (change in {"voice_lost", "earlier_prompt", "earlier_answer"})
    if change == "voice_lost":
        course_line.press(app, "直接看选项")
    assert "记下短答" not in course_line.captions(app)
    assert course_line.control(app, "本と水").enabled
    early.on_press(early)
    assert course_line.control(app, "本と水").enabled
    app.loop.create_task = run_task
    if change == "listening_off":
        course_line.press(app, "本と水")
        assert "此题型已关闭" in course_line.status_text(app)
        assert stored_draft(app, q["id"]) == draft
        app.store.set_setting(PREFS, {**app.store.get_setting(PREFS), "enabled": [q["kind"], "vocab_reading"]})
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    view = result["presentation"]
    assert view["options_before_audio"] is (change == "choices")
    if change == "earlier_answer":
        assert view["reply_before_choices"] == "partial" and view["reply_identity"] == "c" * 64
    else:
        assert "reply_before_choices" not in view and "reply_identity" not in view
    assert bool(result.get("assisted")) is (change == "hint")
    assert bool(view.get("translation_opened")) is (change == "translation")


def test_disabled_after_reply_keeps_its_observation_and_does_not_record_a_reveal(app, monkeypatch):
    q = _short_prompt(app, monkeypatch, strict=True)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书和水"
    course_line.press(app, "记下短答")
    draft = stored_draft(app, q["id"])
    prefs = app.store.get_setting(PREFS)
    app.store.set_setting(PREFS, {**prefs, "enabled": ["vocab_reading"]})
    for caption in ("显示答案", "本と水"):
        course_line.press(app, caption)
        assert app.page == "learning_question" and "此题型已关闭" in course_line.status_text(app)
        assert app.learning_store.get_question(q["id"])["result"] is None
        assert stored_draft(app, q["id"]) == draft
    app.store.set_setting(PREFS, prefs)
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted")
    assert result["presentation"]["reply_before_choices"] == "accepted"
    assert result["presentation"]["reply_identity"] == draft["reply_identity"]


def test_switching_to_no_text_keeps_the_typed_draft_and_blocks_reveal_until_reenabled(app):
    from kanamemory.answer_input import COURSE_NON_TYPING
    q = typed_course(app, "paused-input")
    ask(app)
    course_line.type_into(course_line.answer_field(app), "途中")
    app.store.set_setting(COURSE_NON_TYPING, True)
    for caption in ("提交", "显示答案"):
        course_line.press(app, caption)
        assert "免键入" in course_line.status_text(app) and app.page == "learning_question"
        saved = app.learning_store.get_question(q["id"])
        assert saved["result"] is None and not saved["draft"].get("assisted")
        assert saved["draft"]["answer"] == "途中"
    app.store.set_setting(COURSE_NON_TYPING, False)
    course_line.type_into(course_line.answer_field(app), q["answer"])
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted")


@pytest.mark.parametrize("path", ["no_text", "skip", "early", "old"])
def test_no_false_reply_for_skipped_legacy_and_no_text(app, monkeypatch, path):
    q = _short_prompt(app, monkeypatch, typing=path != "no_text")
    if path == "early":
        course_line.press(app, "显示选项")
    if path == "old":
        app.learning_store.save_draft(q["id"], {"audio_ok": True})
        ask(app, q["kind"])
    course_line.press(app, "🔊")
    if path == "skip":
        course_line.press(app, "直接看选项")
    course_line.press(app, "🔊")
    course_line.press(app, "本と水")
    presentation = app.learning_store.get_question(q["id"])["result"]["presentation"]
    assert "reply_before_choices" not in presentation
    assert ("reply_prompt_seen" in presentation) == (path == "skip")


@pytest.mark.parametrize("save", [True, False])
def test_replay_keeps_choice_cue_in_place_and_only_confirms_a_saved_reply(app, monkeypatch, save):
    from kanamemory.question_instruction_ui import listening_choice_cue
    from kanamemory.listening_replies import LABELS

    q = _short_prompt(app, monkeypatch)
    course_line.press(app, "🔊")
    field = next(v for v in descendants(app.body) if v.placeholder == "中文或日文均可")
    field.value = "没拿"
    course_line.press(app, "记下短答" if save else "直接看选项")
    confirmation = "短答已记下，本题按选择计分。"
    for restored in (False, True):
        if restored:
            ask(app, q["kind"])
        cue = next(v for v in descendants(app.body) if v.text == listening_choice_cue(q))
        assert (confirmation in course_line.texts(app)) is save
        app.platform.play = AsyncMock(side_effect=[RuntimeError("no audio"), None])
        course_line.press(app, "🔊")
        assert confirmation not in course_line.texts(app)
        course_line.press(app, "🔊")
        assert any(v is cue for v in descendants(app.body))
        assert (confirmation in course_line.texts(app)) is save
        assert not any("没拿" in line or LABELS["wrong"] in line for line in course_line.texts(app))
        assert app.learning_store.get_question(q["id"])["result"] is None


def test_prompt_only_survives_reopening_without_fabricating_a_short_answer(app, monkeypatch):
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.browse_bank.display import _answer_lines
    from kanamemory.question_instruction_ui import listening_choice_cue

    q = _short_prompt(app, monkeypatch)
    store = app.learning_store
    with pytest.raises(ValueError):
        store.record_listening_prompt(q["id"])
    store.save_draft(q["id"], {"reply_prompt_seen": True})
    assert "reply_prompt_seen" not in stored_draft(app, q["id"])
    course_line.press(app, "🔊")
    assert stored_draft(app, q["id"])["reply_prompt_seen"] is True
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "未提交内容"
    store.save_draft(q["id"], {"reply_prompt_seen": False})
    ask(app, q["kind"])
    assert "记下短答" not in course_line.captions(app)
    assert any(v.text == listening_choice_cue(q) for v in descendants(app.body))
    course_line.press(app, "本と水")
    saved = store.get_question(q["id"])
    assert "未提交内容" not in str(saved)
    assert saved["result"]["presentation"]["reply_prompt_seen"] is True
    assert "reply_before_choices" not in saved["result"]["presentation"]
    assert "查看短答示例" not in course_line.captions(app)
    now = app._test_clock[0] + timedelta(minutes=1)
    store.finalize(q["id"], 3, now=now)
    rows = app.store.queries.course_answer_history(q["target_id"])
    stats, = _formal_answer_progress(rows, app.store.study_day, now).values()
    assert stats["actions"] == {"看过短答提问后选择": (1, 1)}
    assert "reply_choices" not in stats and "未另用提示" in _answer_lines(stats)[0]
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    svc = ReadOnlyRecordsService(app.store, store, None, include_course_responses=True)
    assert not svc.load_page(active_tab="history", status_filter="短答后选择").history_rows
    entry, = svc.load_page(active_tab="history", status_filter="课程评分").history_rows
    assert "看过短答提问 · 随后选对" in entry.detail_line
    assert entry.final_choice and entry.response == "本と水" and "未提交内容" not in str(entry)


def test_busy_optional_prompt_mark_cannot_block_the_choice_or_forge_a_reply(app, monkeypatch):
    import sqlite3

    q = _short_prompt(app, monkeypatch)
    def busy(qid):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(app.learning_store, "record_listening_prompt", busy)
    course_line.press(app, "🔊")
    assert "直接看选项" not in course_line.captions(app)
    assert not any(v.text == "拿了哪两样？" for v in descendants(app.body))
    assert not any(v.placeholder == "中文或日文均可" for v in descendants(app.body))
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and "reply_before_choices" not in result["presentation"]
    assert "reply_prompt_seen" not in result["presentation"]


@pytest.mark.parametrize("stage", ["before_audio", "after_reply"])
def test_unavailable_reply_library_keeps_frozen_choice_and_original_observation(app, monkeypatch, stage):
    import sqlite3
    from kanamemory import listening_replies

    q = _short_prompt(app, monkeypatch)
    def unavailable(_):
        raise sqlite3.OperationalError("unable to open database file")

    if stage == "before_audio":
        monkeypatch.setattr(listening_replies, "find_row", unavailable)
    course_line.press(app, "🔊")
    if stage == "after_reply":
        next(v for v in descendants(app.body) if v.placeholder == "中文或日文均可").value = "书和水"
        course_line.press(app, "记下短答")
        original = stored_draft(app, q["id"])["reply_identity"]
        monkeypatch.setattr(listening_replies, "find_row", unavailable)
        ask(app, q["kind"])
    assert "记下短答" not in course_line.captions(app)
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"]
    presentation = result["presentation"]
    if stage == "after_reply":
        assert presentation["reply_before_choices"] == "accepted"
        assert presentation["reply_identity"] == original
    else:
        assert "reply_prompt_seen" not in presentation and "reply_before_choices" not in presentation
    assert not any(v.text == "书和水" for v in descendants(app.body))


def test_listening_options_are_hidden_then_optional_and_unlock_only_after_saved_audio(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    kind = "vocab_audio_word"
    ask(app, kind)
    assert {"显示选项", "跳过听力"} <= set(course_line.captions(app))
    assert not {"本", "日"} & set(course_line.captions(app))

    course_line.press(app, "显示选项")
    assert "显示选项" not in course_line.captions(app)
    assert all(not course_line.control(app, caption).enabled for caption in ("本", "日"))
    assert stored_draft(app, q["id"])["options_before_audio"] is True
    assert not stored_draft(app, q["id"]).get("assisted")
    app.submit_learning_answer("本", question_id=q["id"])
    assert app.learning_store.get_question(q["id"])["result"] is None

    ask(app, kind)
    assert all(not course_line.control(app, caption).enabled for caption in ("本", "日"))
    app.platform.play = AsyncMock(side_effect=[RuntimeError("no voice"), None])
    course_line.press(app, "🔊")
    assert course_line.status_text(app) == AUDIO_FAILED
    assert all(not course_line.control(app, caption).enabled for caption in ("本", "日"))
    course_line.press(app, "🔊")
    assert stored_draft(app, q["id"])["audio_ok"] is True
    assert course_line.status_text(app) == ""
    assert all(course_line.control(app, caption).enabled for caption in ("本", "日"))
    course_line.press(app, "本")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["outcome"] == "correct" and not result["assisted"]
    assert result["presentation"]["options_before_audio"] is True and result["presentation"]["audio_used"] is True
    assert result["assessment_contract"]["scaffold"] == "recognition"


@pytest.mark.parametrize("early,caption", [
    (True, "提前看选项"), (False, "听完再看选项"), (None, "听力选择"),
])
def test_option_order_survives_replay_and_resuming_without_inventing_legacy_order(app, monkeypatch, early, caption):
    from kanamemory.browse_bank.service import _formal_answer_progress
    from kanamemory.learning_evidence import LearningEvidenceStore

    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    kind = "vocab_audio_word"
    if early is None:
        app.learning_store.save_draft(q["id"], {"presented": True, "audio_ok": True})
    ask(app, kind)
    if early:
        course_line.press(app, "显示选项")
    course_line.press(app, "🔊")
    assert stored_draft(app, q["id"]).get("options_before_audio") is early
    ask(app, kind)
    course_line.press(app, "🔊")
    course_line.press(app, "本")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["presentation"].get("options_before_audio") is early
    assert result["assessment_contract"]["scaffold"] == "recognition"
    assert not result["assisted"] and result["correct"]
    now = app._test_clock[0] + timedelta(minutes=1)
    app.learning_store.finalize(q["id"], 3, now=now)
    rows = app.store.queries.course_answer_history(q["target_id"])
    stats, = _formal_answer_progress(rows, app.store.study_day, now).values()
    assert stats["actions"] == {caption: (1, 1)} and stats["total"] == 1
    event_id = app.store._db.execute("SELECT event_id FROM learning_event WHERE question_id=?", (q["id"],)).fetchone()[0]
    assert LearningEvidenceStore(app.store).retract("course:" + event_id, "test withdrawal", now=now)
    assert not list(app.store.queries.course_answer_history(q["target_id"]))


@pytest.mark.parametrize("order", [None, True, False])
def test_a_stale_draft_or_submit_cannot_change_the_first_option_order(app, order):
    q = heard_course(app)
    learning = app.learning_store
    draft = {"audio_ok": True}
    if order is not None:
        draft["options_before_audio"] = order
    learning.save_draft(q["id"], draft)
    after = learning.save_draft(q["id"], {"audio_ok": False, "options_before_audio": not order})["draft"]
    assert after["audio_ok"] is True and after.get("options_before_audio") is order
    stale = {"audio_used": True, "options_before_audio": not order}
    result = learning.submit(q["id"], "本", True, presentation=stale)
    assert result["presentation"].get("options_before_audio") is order
    assert stale["options_before_audio"] is (not order)


@pytest.mark.parametrize("listening", [False, True])
@pytest.mark.parametrize("interruption", ["paused", "submit", "finalize", "answered"])
def test_skip_retries_only_an_unfinished_cancellation(app, monkeypatch, listening, interruption):
    import sqlite3
    from kanamemory.answer_input import COURSE_NON_TYPING

    if listening:
        q = _short_prompt(app, monkeypatch)
        caption = "跳过听力"
    else:
        q = needs_input_course(app, draft={"answer": "がっ"})
        ask(app, "grammar_cloze")
        caption = "换一道题"
    learning = app.learning_store
    leave = Mock()
    monkeypatch.setattr(app, "continue_added_learning", leave)
    old = stored_draft(app, q["id"])
    if interruption == "paused":
        if listening:
            prefs = app.store.get_setting(PREFS)
            app.store.set_setting(PREFS, {**prefs, "enabled": ["vocab_reading"]})
        else:
            app.store.set_setting(COURSE_NON_TYPING, True)
        course_line.press(app, caption)
        assert ("此题型已关闭" if listening else "免键入") in course_line.status_text(app)
        if listening:
            app.store.set_setting(PREFS, prefs)
        else:
            app.store.set_setting(COURSE_NON_TYPING, False)
    elif interruption == "answered":
        with monkeypatch.context() as other:
            other.setattr(learning, "submit", Mock(return_value={"outcome": "incorrect", "correct": False}))
            finish = Mock()
            other.setattr(learning, "finalize", finish)
            course_line.press(app, caption)
            finish.assert_not_called()
            assert "这题已变化" in course_line.status_text(app)
            leave.assert_not_called()
            return
    else:
        with monkeypatch.context() as locked:
            locked.setattr(learning, interruption, Mock(side_effect=sqlite3.OperationalError("database is locked")))
            course_line.press(app, caption)
            assert "数据库正忙" in course_line.status_text(app)
    leave.assert_not_called()
    assert stored_draft(app, q["id"]) == old
    pending = learning.get_question(q["id"])["result"]
    if interruption == "finalize":
        assert pending["outcome"] == "cancelled"
    else:
        assert pending is None
    course_line.press(app, caption)
    leave.assert_called_once_with()
    saved = learning.get_question(q["id"])
    assert saved["status"] == "completed" and saved["result"]["outcome"] == "cancelled"
    event, = learning.history(q["target_id"])
    assert event["rating"] is None and not event["scheduled"]


@pytest.mark.parametrize("audio", ["", "　", None])
def test_missing_audio_keeps_transcript_and_answers_hidden_and_can_skip(app, monkeypatch, audio):
    q = course(app, "silent", "vocab_audio_word", prompt="本を買いました。", audio_text=audio,
               choices=["本", "日"], answer="本", requires_audio=True)
    app.platform.play = AsyncMock()
    leave = Mock()
    monkeypatch.setattr(app, "continue_added_learning", leave)
    learning = app.learning_store
    before = learning.get_unit(q["target_id"], q["ability"])
    ask(app, q["kind"])
    assert "这道题缺少录音，本题不计分。" in course_line.texts(app)
    assert not {q["prompt"], "本", "日", "🔊", "显示答案"} & set(course_line.texts(app))
    assert not learning.get_question(q["id"])["result"]
    assert not app._autoplay_learning_prompt(q)
    app.play_learning_audio()
    app.platform.play.assert_not_awaited()
    stale = course_line.control(app, "跳过听力")
    ask(app, q["kind"])
    stale.on_press(stale)
    leave.assert_not_called()
    course_line.press(app, "跳过听力")
    leave.assert_called_once_with()
    event, = learning.history(q["target_id"])
    assert event["rating"] is None and not event["scheduled"]
    assert learning.get_question(q["id"])["result"]["outcome"] == "cancelled"
    after = learning.get_unit(q["target_id"], q["ability"])
    assert all(before[key] == after[key] for key in ("due_at_utc", "review_count", "scheduler_state_json"))


def test_skipping_unheard_course_stimulus_records_no_listening_grade(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")
    learning = app.learning_store
    before = learning.get_unit(q["target_id"], q["ability"])
    checkpoint = learning.get_item(q["target_id"])["checkpoint"]
    leave = Mock()
    monkeypatch.setattr(app, "continue_added_learning", leave)
    course_line.press(app, "跳过听力")
    leave.assert_called_once_with()
    completed = learning.get_question(q["id"])
    assert completed["status"] == "completed" and completed["result"]["outcome"] == "cancelled"
    assert completed["result"]["correct"] is None
    event, = learning.history(q["target_id"])
    assert event["scheduled"] is False and event["rating"] is None
    after = learning.get_unit(q["target_id"], q["ability"])
    assert {key: after[key] for key in ("due_at_utc", "review_count", "scheduler_state_json")} == {
        key: before[key] for key in ("due_at_utc", "review_count", "scheduler_state_json")}
    assert learning.get_item(q["target_id"])["checkpoint"] == checkpoint


@pytest.mark.parametrize("queued", [False, True])
def test_background_interrupts_a_short_listening_prompt_even_if_the_page_survives(app, monkeypatch, queued):
    q = _short_prompt(app, monkeypatch)
    app.activity_visibility = Mock()
    pending = []
    app.loop.create_task = pending.append
    before = stored_draft(app, q["id"])

    def interrupt():
        KanaMemory._visibility_changed(app, False)
        KanaMemory._visibility_changed(app, True)

    async def late(_text):
        interrupt()

    app.platform.play = AsyncMock(side_effect=late)
    course_line.press(app, "🔊")
    if queued:
        interrupt()
    asyncio.run(pending.pop())
    assert app.platform.play.await_count == (0 if queued else 1)
    assert stored_draft(app, q["id"]) == before and not course_line.audio_heard(app)
    assert "记下短答" not in course_line.captions(app) and "本と水" not in course_line.captions(app)
    app.platform.play.side_effect = None
    course_line.press(app, "🔊")
    asyncio.run(pending.pop())
    assert course_line.audio_heard(app) and "记下短答" in course_line.captions(app)
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书和水"
    course_line.press(app, "记下短答")
    saved = stored_draft(app, q["id"])
    interrupt()
    assert saved["reply_before_choices"] == "accepted" and saved["audio_ok"] is True
    assert stored_draft(app, q["id"]) == saved


def test_last_listening_playback_owns_the_audio_result_after_repeated_taps(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")

    async def scenario():
        first = asyncio.get_running_loop().create_future()
        second = asyncio.get_running_loop().create_future()
        plays = iter((first, second))

        async def play(_text):
            await next(plays)

        tasks = []

        def create_task(coro):
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

        app.platform.play = play
        app.loop.create_task = create_task
        course_line.press(app, "🔊")
        await asyncio.sleep(0)
        course_line.press(app, "🔊")
        await asyncio.sleep(0)
        first.set_result(None)
        await tasks[0]
        assert not stored_draft(app, q["id"]).get("audio_ok")
        assert "显示选项" in course_line.captions(app)
        second.set_result(None)
        await tasks[1]
        assert stored_draft(app, q["id"])["audio_ok"] is True
        assert course_line.control(app, "本").enabled
        assert course_line.status_text(app) == ""

    asyncio.run(scenario())


def test_audio_whose_page_was_drawn_again_while_playing_writes_nothing(app, monkeypatch):
    """When the page is drawn anew while the audio plays, the finished playback writes no mark."""
    course_line.disable_prompt_autoplay(monkeypatch)
    heard_course(app)
    ask(app, "vocab_audio_word")
    app.platform.play = AsyncMock(side_effect=lambda text: ask(app, "vocab_audio_word"))
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.press(app, "🔊")
    assert log == [] and course_line.audio_heard(app) is False


def test_a_heard_question_autoplays_its_prompt_once_when_shown(app, monkeypatch):
    """A listening question's prompt plays automatically once when shown, marking audio_ok=True."""
    q = heard_course(app)
    autoplays = course_line.record_prompt_autoplay(monkeypatch)
    ask(app, "vocab_audio_word")
    assert [call.args for call in autoplays] == [(("learning", q["id"]),)]
    assert course_line.audio_heard(app) is True
    assert stored_draft(app, q["id"]).get("audio_ok") is True
    app.platform.play.assert_awaited_once_with("ほん")


def test_question_page_ignores_legacy_probe_flag_and_keeps_normal_actions_and_autoplay(app, monkeypatch):
    """Probe-first UI is retired: even if a legacy head carries probe=True, the question page shows normal help
    actions (再看讲解/问 AI/显示答案), never 还不会, and plays prompt audio normally."""
    q = heard_course(app, "probe")
    course_line.record_controls(monkeypatch)
    autoplays = course_line.record_prompt_autoplay(monkeypatch)
    head = {"type": "question", "question": q, "draft": {}, "result": None, "probe": True}
    app.show_learning_question(head)
    assert [call.args for call in autoplays] == [(("learning", q["id"]),)]
    assert "还不会" not in course_line.captions(app)
    assert {"再看讲解", "问 AI", "显示答案"} <= set(course_line.captions(app))


# --- e. controls of an earlier drawing ------------------------------------------------------------------

@pytest.mark.parametrize("width,scale,docked", [(320, 1.8, False), (412, 1, True)])
def test_android_multi_gap_taps_edit_the_sentence_and_keep_actions_together(
        app, cloze_case, monkeypatch, width, scale, docked):
    from kanamemory import text_layout

    q = gap_app(app, cloze_case, monkeypatch)
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    monkeypatch.setattr(u, "narrow_controls", lambda: not docked)
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: docked)
    monkeypatch.setattr(u, "font_scale", lambda: scale)
    app.main_window.size = SimpleNamespace(width=width)
    ask_gap(app, cloze_case)

    def context():
        return next(w._multi_cloze_context for w in descendants(app.body) if hasattr(w, "_multi_cloze_context"))

    ctx = context()
    assert not ({"显示答案", "怎么答", "重置", "填 ①", "问 AI"} & set(course_line.captions(app)))
    assert [w.text for w in ctx["actions"].children] == ["更多", "撤销", "不知道", "还差 2 空"]
    assert not ctx["submit"].enabled and not ctx["reset"].enabled
    assert all(slot in list(descendants(ctx["prompt"])) for slot in ctx["slots"].values())
    assert not ctx["prompt"]._prompt_support["furigana_visible"]
    course_line.press(app, "更多")
    assert {"问 AI", "不知道"} <= set(course_line.captions(app))
    assert "显示答案" not in course_line.captions(app)
    course_line.press(app, "收起")
    first = ctx["choices"][0]
    first.on_press(first)
    assert ctx["slots"]["slot1"].text == "は"
    assert ctx["choices"][0].text == "へ"
    second = ctx["choices"][0]
    second.on_press(second)
    assert ctx["submit"].enabled
    slot = ctx["slots"]["slot1"]
    slot.on_press(slot)
    first.on_press(first)
    assert not ctx["submit"].enabled
    assert ctx["prompt"]._prompt_support["prompt"] == "私（①）学校へ行きます。"
    assert cloze_case.learning.get_question(q["id"])["draft"]["cloze_state"]["values"] == {"slot2": "へ"}
    ask_gap(app, cloze_case)
    ctx = context()
    assert ctx["slots"]["slot2"].text == "へ"
    ctx["reset"].on_press(ctx["reset"])
    assert not ctx["reset"].enabled and not ctx["submit"].enabled
    assert cloze_case.learning.get_question(q["id"])["draft"]["cloze_state"]["values"] == {}


def test_a_gap_choice_of_an_earlier_drawing_of_the_same_question_does_nothing(app, cloze_case, monkeypatch):
    """The gap page drawn again (from the store): a choice pressed on the earlier drawing writes nothing; the
    same choice on the current drawing writes the gap."""
    q = gap_app(app, cloze_case, monkeypatch)
    ask_gap(app, cloze_case)
    old = old_controls(app)
    ask_gap(app, cloze_case)
    log = course_line.record_answer_writes(app, monkeypatch)
    old["怎么答"].on_press(old["怎么答"])
    assert not any("只清空" in line for line in course_line.texts(app))
    course_line.press(app, "怎么答")
    assert any("只清空第 ② 处" in line for line in course_line.texts(app))
    course_line.press(app, "收起说明")
    old["は"].on_press(old["は"])
    assert log == [] and cloze_case.learning.get_question(q["id"])["draft"] == {"presented": True}
    course_line.press(app, "は")
    assert [call.name for call in log] == ["save_draft"]
    assert cloze_case.learning.get_question(q["id"])["draft"]["cloze_state"]["values"] == {"slot1": "は"}


def test_the_text_field_of_an_earlier_drawing_of_the_same_question_does_nothing(app, monkeypatch):
    """The text field kept from an earlier drawing changes neither the draft nor arms a timer."""
    typed_course(app)
    with_loop(app)
    ask(app)
    old = course_line.answer_field(app)
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.type_into(old, "旧")
    assert log == [] and draft_timers(app) == []
    assert "answer" not in course_line.answer_draft(app)


@pytest.mark.parametrize("mode", ["choice", "text", "reorder"])
def test_old_submit_reveal_and_assistance_cannot_affect_reopened_draft(app, monkeypatch, mode):
    q = (blocks_course(app) if mode == "reorder" else typed_course(app) if mode == "text"
         else course(app, "delayed-choice"))
    head = ask(app, q["kind"])
    old = old_controls(app)
    app.show_learning_question(head)
    if mode == "reorder":
        for part in ("本を", "読んで", "います"):
            course_line.press(app, part)
    if mode == "text":
        course_line.type_into(course_line.answer_field(app), "正在读书")
    before = stored_draft(app, q["id"])
    caption = CHOICES[0] if mode == "choice" else "提交"
    with monkeypatch.context() as patch:
        log = course_line.record_answer_writes(app, patch)
        for label in ("显示答案", "再看讲解", "问 AI", caption):
            old[label].on_press(old[label])
        assert app.page == "learning_question" and not log
    assert stored_draft(app, q["id"]) == before
    assert app.learning_store.get_question(q["id"])["result"] is None
    course_line.press(app, caption)
    result = app.learning_store.get_question(q["id"])["result"]
    assert result and not result["assisted"]


def test_a_block_of_an_earlier_drawing_of_the_same_question_does_nothing(app, monkeypatch):
    """A block or 撤回末项 of an earlier drawing writes nothing and leaves the blocks chosen as they are."""
    blocks_course(app)
    ask(app, "grammar_reorder")
    course_line.press(app, "本を")
    old = old_controls(app)
    ask(app, "grammar_reorder")
    log = course_line.record_answer_writes(app, monkeypatch)
    old["読んで"].on_press(old["読んで"])
    old["撤回末项"].on_press(old["撤回末项"])
    assert log == [] and course_line.chosen_blocks(app) == ["本を"]


def test_reviewed_example_reorder_keeps_the_prompt_and_refuses_a_partial_answer(app):
    prompt = "例：犬が来た。"
    practice = dict(schema_version=1, scaffold="cued", task_family="sentence_reconstruction",
                    target_spans=[dict(start=0, end=len(prompt), quote=prompt)],
                    context_id="context:example", background_ids=[], reviewed=True)
    q = course(app, "reorder-example", "grammar_reorder", input_mode="reorder", practice=practice,
               prompt=prompt, task="排成一句话。", choices=["来た。", "猫が"], answer="猫が来た。")
    ask(app, q["kind"])
    course_line.press(app, "怎么答")
    assert any("另组一句" in s and "每块用一次" in s for s in course_line.texts(app))
    course_line.press(app, "收起说明")
    assert not course_line.control(app, "提交（还差 2 块）").enabled
    course_line.press(app, "猫が")
    submit = course_line.control(app, "提交（还差 1 块）")
    submit.on_press(submit)
    assert app.learning_store.get_question(q["id"])["result"] is None
    assert stored_draft(app, q["id"])["used"] == [1]
    ask(app, q["kind"])
    assert not course_line.control(app, "提交（还差 1 块）").enabled
    course_line.press(app, "撤回末项")
    assert not course_line.control(app, "提交（还差 2 块）").enabled
    for label in ("猫が", "来た。", "提交"):
        course_line.press(app, label)
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


@pytest.mark.parametrize("picked", ["ます", "ません"])
def test_native_choice_autoplays_the_completed_word_and_replays_the_sentence_on_request(
        app, native_course_screen, picked, monkeypatch):
    port = native_course_screen
    q = course(app, "ending", "grammar_cloze", prompt="李さんは食べ（　）。",
               choices=["ます", "ません"], answer="ます", strict=True)
    replay = []
    monkeypatch.setattr(app, "speak_text", replay.append)
    plays = course_line.record_answer_autoplay(monkeypatch)
    ask(app, q["kind"])
    assert not plays and not any(n.get("text") == "听整句" for n in port.controls())
    assert port.press(picked)
    port.bridge.refresh()
    assert port.screen["route"] == "learning_feedback"
    assert [call.args[0] for call in plays] == ["食べます"]
    saved = app.learning_store.get_question(q["id"])
    assert saved["result"]["correct"] == (picked == "ます")
    assert port.press("朗读答案对应的日语")
    assert port.press("听整句")
    assert replay == ["食べます", "李さんは食べます。"]
    assert app.learning_store.get_question(q["id"]) == saved


@pytest.mark.parametrize("picked", ["百", "千"])
def test_native_quantity_keeps_answer_ruby_and_binds_replay_to_its_context(
        app, native_course_screen, monkeypatch, picked):
    from kanamemory import answer_furigana, sentence_annotations
    port = native_course_screen
    q = course(app, "number", "vocab_context_choice", prompt="六（　）人です。",
               choices=["百", "千"], answer="百", strict=True)
    monkeypatch.setattr(answer_furigana, "answer_form", lambda *a, **kw: ("百", [(0, 1, "ひゃく")]))
    row = dict(start=0, end=3, surface="六百人", reading="ろっぴゃくにん")
    plan = dict(text="六百人です。", status="precomputed", segments=[row])
    original = sentence_annotations.sentence_annotation_plan
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan",
                        lambda text: plan if text == plan["text"] else original(text))
    replays = []
    monkeypatch.setattr(app, "speak_text", replays.append)
    plays = course_line.record_answer_autoplay(monkeypatch)
    ask(app, q["kind"])
    caption = "六百人・ろっぴゃくにん"
    assert caption not in str(port.screen) and port.press(picked)
    port.bridge.refresh()
    saved = app.learning_store.get_question(q["id"])
    assert saved["result"]["correct"] == (picked == "百")
    assert [call.args[0] for call in plays] == ["ろっぴゃくにん"]
    for reopened in (False, True):
        if reopened:
            ask(app, q["kind"])
            port.bridge.refresh()
        assert "ひゃく" in str(port.screen["body"])
        pair, = [n for n in port.screen["body"] if caption in str(n)]
        label, speaker = pair["children"]
        assert label["text"] == caption and speaker["kind"] == "button"
        assert speaker["compact"] and speaker["text"] == "朗读答案对应的日语"
        assert port.press("朗读答案对应的日语") and port.press("听整句")
        assert replays[-2:] == ["ろっぴゃくにん", "ろっぴゃくにんです。"]
        assert app.learning_store.get_question(q["id"]) == saved


@pytest.mark.parametrize("entered", ["たって", "ても"])
def test_native_cloze_feedback_keeps_a_distinct_completion_on_reopen(app, native_course_screen, entered, monkeypatch):
    import json

    port = native_course_screen
    q = course(app, "completion", "grammar_cloze", input_mode="text", prompt="忙しく（　）、来ます。",
               choices=[], answer="ても", accepted_answers=["ても", "たって"])
    spoken = []
    monkeypatch.setattr(app, "speak_text", spoken.append)
    ask(app, q["kind"])
    port.bridge.refresh()
    field = next(n for n in port.controls() if n["kind"] == "field" and n.get("answer"))
    assert port.bridge.dispatch(port.screen["token"], field["id"], "edit",
                                json.dumps({"text": entered, "composing_start": -1}))
    assert port.press("提交")
    saved = app.learning_store.get_question(q["id"])
    assert saved["result"]["correct"] is True and saved["result"]["answered_text"] == entered
    for reopened in (False, True):
        if reopened:
            ask(app, q["kind"])
        port.bridge.refresh()
        assert port.screen["route"] == "learning_feedback"
        texts = [n["text"] for n in port.controls() if n.get("text")]
        if entered == "たって":
            assert texts[1:4] == ["你的答案已接受", entered, "参考答案"]
            assert texts.count(entered) == texts.count("你的答案已接受") == 1
        else:
            assert "你的答案已接受" not in texts and "参考答案" not in texts
        assert port.press("朗读答案对应的日语")
        assert spoken[-1] == "ても"
        assert port.press("听整句")
        assert spoken[-1] == app._learning_answer_audio_text(q) and "たって" not in spoken[-1]
        assert app.learning_store.get_question(q["id"]) == saved


@pytest.mark.parametrize("reveal", [False, True])
def test_native_closed_bank_refuses_a_partial_submit_without_losing_the_draft(app, native_course_screen, reveal):
    port = native_course_screen
    prompt = "＿＿ ＿＿ ＿＿"
    meta = dict(schema_version=1, scaffold="cued", task_family="sentence_reconstruction", reviewed=True,
                target_spans=[dict(start=0, end=len(prompt), quote=prompt)], coverage_scope="focused",
                context_id="context:closed", background_ids=[])
    q = course(app, "complete", "grammar_reorder", input_mode="reorder", choices=["本を", "よく", "読みます。"],
               prompt=prompt, practice=meta, task="排成一句话。", answer="よく本を読みます。")
    ask(app, q["kind"])
    assert port.press("よく")
    port.bridge.refresh()
    assert any(n.get("text") == "还差 2 块" and not n.get("enabled") for n in port.controls())
    saved = app.learning_store.get_question(q["id"])
    assert saved["draft"]["used"] == [1]
    app.submit_learning_answer("よく", question_id=q["id"])
    assert app.page == "learning_question" and app.learning_store.get_question(q["id"]) == saved
    if reveal:
        assert port.press("不知道")
    else:
        for caption in ("更多", "重置", "收起", "よく", "本を", "読みます。", "提交"):
            assert port.press(caption)
            port.bridge.refresh()
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["outcome"] == ("revealed" if reveal else "correct")
    if reveal:
        port.bridge.refresh()
        assert port.press("遮住答案再排一次")
        port.bridge.refresh()
        assert port.press("返回结果")
        assert app.learning_store.get_question(q["id"])["result"] == result


@pytest.mark.parametrize("legacy", [False, True])
def test_android_direct_reorder_preserves_holes_after_durable_save(app, monkeypatch, legacy):
    from support.fake_ui import text_of

    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    first = {"parts": ["はい、"], "used": [1], "answer": "はい、"} if legacy else {}
    # The normal option helper would add kana to every choice. Sorting must
    # never consult it for either the fixed word or the tray.
    monkeypatch.setattr("kanamemory.learning_ui.option_labels", Mock(side_effect=AssertionError("inline kana")))
    q = course(app, "move-slots", "grammar_reorder", input_mode="reorder",
               prompt="はい、 ＿＿ ＿＿ ＿＿", task="按自然语序排成一句话。",
               choices=["わかりました。", "はい、", "はい、", "よく"], answer="はい、はい、よくわかりました。", draft=first)
    ask(app, q["kind"])
    from kanamemory.course_answer_runtime import blocks_context

    def sentence():
        return [item.text for item in descendants(blocks_context(app)["slot_panel"]) if item.text]

    prefix = [1] if legacy else []
    panel = blocks_context(app)["slot_panel"]
    rows = app.body.children
    first_option = blocks_context(app)["buttons"][0]
    bank_index = next(i for i, row in enumerate(rows) if first_option in list(descendants(row)))
    assert rows.index(panel) + 2 < bank_index  # flexible space and collapsed tools follow the sentence
    assert sentence() == ["はい、", "＿＿", "＿＿", "＿＿"]
    assert not {"调整顺序", "怎么答", "再看讲解", "问 AI", "为什么练这题", "显示答案"} & set(course_line.captions(app))
    assert "重排 · 第一个词块已给出" not in course_line.texts(app)
    assert not course_line.control(app, "撤回末项").enabled
    tray = blocks_context(app)["buttons"]
    for value in ("はい、", "わかりました。", "よく"):
        course_line.press(app, value)
    assert not any(w.enabled or w.text.strip() for w in tray)
    submit = course_line.control(app, "提交")
    assert submit.enabled
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(side_effect=ValueError("busy")))
        course_line.press(app, "わかりました。")
        course_line.press(app, "更多")
        course_line.press(app, "重置")
        assert "输入未保存" in text_of(app.body)
        assert submit.enabled and not tray[0].enabled
        assert submit.style.background_color == u.GREEN
        assert stored_draft(app, q["id"])["used"] == prefix + [2, 0, 3]
    stale = course_line.press(app, "わかりました。")
    assert tray[0].enabled and tray[0].text == "わかりました。"
    assert sentence() == ["はい、", "はい、", "＿＿", "よく"]
    assert not submit.enabled and submit.style.background_color == u.NEUTRAL
    submit.on_press(submit)
    assert app.learning_store.get_question(q["id"])["result"] is None
    ask(app, q["kind"])
    assert sentence() == ["はい、", "はい、", "＿＿", "よく"]
    course_line.press(app, "わかりました。")
    stale.on_press(stale)
    assert sentence() == ["はい、", "はい、", "わかりました。", "よく"]
    course_line.press(app, "更多")
    course_line.press(app, "重置")
    assert sentence() == ["はい、", "＿＿", "＿＿", "＿＿"]
    assert stored_draft(app, q["id"])["used"] == prefix
    assert all(w.enabled for w in blocks_context(app)["buttons"])
    for value in ("わかりました。", "よく", "わかりました。", "はい、"):
        course_line.press(app, value)
    assert sentence() == ["はい、", "はい、", "よく", "＿＿"]
    course_line.press(app, "わかりました。")
    assert stored_draft(app, q["id"])["used"] == prefix + [2, 3, 0]
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted")
    assert result["answered_text"] == ("はい、" if legacy else "") + "はい、よくわかりました。"


@pytest.mark.parametrize("width,scale,docked", [(320, 2.0, False), (412, 1.0, True)])
def test_android_reorder_keeps_named_duplicate_chips_and_reachable_actions(app, monkeypatch, width, scale, docked):
    from kanamemory import text_layout

    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    monkeypatch.setattr(u, "narrow_controls", lambda: not docked)
    monkeypatch.setattr(text_layout, "font_scale", lambda: scale)
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: docked)
    names = {}
    monkeypatch.setattr(u, "describe_android", lambda widget, name: names.update({widget: name}))
    app.main_window.size = SimpleNamespace(width=width)
    choices = ["よくわかりましたので先へ進みます。", "はい、", "はい、"]
    prompt = "例：犬が来た。"
    practice = dict(schema_version=1, scaffold="cued", task_family="sentence_reconstruction",
                    target_spans=[dict(start=0, end=len(prompt), quote=prompt)],
                    context_id="context:adaptive", background_ids=[], reviewed=True)
    q = course(app, "adaptive-reorder", "grammar_reorder", input_mode="reorder", choices=choices,
               practice=practice, prompt=prompt, task="排成一句话。",
               answer="はい、はい、よくわかりましたので先へ進みます。")
    ask(app, q["kind"])
    options = [button for button in descendants(app.body) if button.text in choices and button.on_press]
    assert [button.text for button in options] == choices
    assert [names[button] for button in options[1:]] == ["第 2 个词块，はい、", "第 3 个词块，はい、"]
    more, undo, submit = [course_line.control(app, name) for name in ("更多", "撤回末项", "还差 3 块")]
    group = next(child for child in app.body.children if getattr(child, "_answer_dock", None) is not None)
    assert group._answer_dock is docked
    assert group.children[0].children == [more, undo, course_line.control(app, "不知道"), submit]
    assert not undo.enabled and not submit.enabled
    before = stored_draft(app, q["id"])
    for _ in range(2):
        course_line.press(app, "更多")
        assert {"再看讲解", "问 AI", "不知道", "撤回末项", "重置"} <= set(course_line.captions(app))
        assert "显示答案" not in course_line.captions(app)
        course_line.press(app, "收起")
        assert "显示答案" not in course_line.captions(app)
    assert stored_draft(app, q["id"]) == before
    options[1].on_press(options[1])
    options[2].on_press(options[2])
    assert stored_draft(app, q["id"])["used"] == [1, 2]
    assert not submit.enabled and submit.text == "还差 1 块" and undo.enabled
    filled = [w for w in descendants(app.body) if w.text == "はい、" and w.on_press]
    filled[0].on_press(filled[0])
    assert options[1].enabled and not options[2].enabled
    assert stored_draft(app, q["id"])["block_slots"] == [None, 2, None]
    assert submit.text == "还差 2 块" and not submit.enabled
    app.submit_learning_answer("はい、", question_id=q["id"])
    assert app.learning_store.get_question(q["id"])["result"] is None
    assert stored_draft(app, q["id"])["block_slots"] == [None, 2, None]


@pytest.mark.parametrize("legacy", [False, True])
def test_cued_reorder_reopening_and_undo_preserve_the_second_identical_block(app, legacy):
    first = {"parts": ["はい、"], "used": [1], "answer": "はい、"} if legacy else {}
    q = course(app, "reorder-slot", "grammar_reorder", input_mode="reorder",
               prompt="はい、 ＿＿ ＿＿", task="按自然语序排成一句话。",
               choices=["わかりました。", "はい、", "はい、"], answer="はい、はい、わかりました。", draft=first)
    ask(app, q["kind"])
    assert course_line.captions(app).count("はい、") == 1
    before = stored_draft(app, q["id"])
    course_line.press(app, "怎么答")
    assert any("句首已固定" in s and "各用一次" in s for s in course_line.texts(app))
    course_line.press(app, "收起说明")
    assert stored_draft(app, q["id"]) == before
    waiting = course_line.control(app, "提交（还差 2 块）")
    assert not waiting.enabled
    course_line.press(app, "はい、")
    assert stored_draft(app, q["id"])["used"] == ([1, 2] if legacy else [2])
    assert "はい、 はい、 ＿＿" in course_line.texts(app)
    waiting.on_press(waiting)
    assert app.learning_store.get_question(q["id"])["result"] is None
    ask(app, q["kind"])
    assert not course_line.control(app, "提交（还差 1 块）").enabled
    course_line.press(app, "撤回末项")
    assert "はい、 ＿＿ ＿＿" in course_line.texts(app)
    course_line.press(app, "はい、")
    course_line.press(app, "わかりました。")
    assert course_line.control(app, "提交").enabled
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and not result.get("assisted")
    assert "translation_opened" not in result["presentation"]
    assert result["answered_text"] == ("はい、" if legacy else "") + "はい、わかりました。"


def test_android_swapped_identical_prefix_can_move_and_undo_without_duplicating_it(app, monkeypatch):
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    draft = dict(parts=["はい、", "わかりました。", "はい、"], used=[2, 0, 1], answer="はい、わかりました。はい、")
    q = course(app, "swapped-blocks", "grammar_reorder", input_mode="reorder",
               prompt="はい、 ＿＿ ＿＿", task="按自然语序排成一句话。",
               choices=["わかりました。", "はい、", "はい、"], answer="はい、はい、わかりました。", draft=draft)
    ask(app, q["kind"])
    with monkeypatch.context() as patch:
        patch.setattr(app.learning_store, "save_draft", Mock(side_effect=ValueError("busy")))
        course_line.press(app, "わかりました。")
        assert stored_draft(app, q["id"])["used"] == [2, 0, 1]
    course_line.press(app, "わかりました。")
    assert stored_draft(app, q["id"])["used"] == [1, 2]
    ask(app, q["kind"])
    course_line.press(app, "更多")
    course_line.press(app, "撤回末项")
    assert stored_draft(app, q["id"])["used"] == [1]
    assert not course_line.control(app, "撤回末项").enabled
    course_line.press(app, "收起")
    for label in ("はい、", "わかりました。", "提交"):
        course_line.press(app, label)
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


def test_old_reorder_with_a_misplaced_fixed_block_stays_visible_until_explicit_undo(app):
    draft = {"used": [2, 1, 0], "parts": ["よく", "はい、", "わかりました。"], "answer": "よくはい、わかりました。"}
    q = course(app, "old-order", "grammar_reorder", input_mode="reorder", prompt="はい、 ＿＿ ＿＿",
               task="排成一句话。", choices=["わかりました。", "はい、", "よく"], answer="はい、よくわかりました。", draft=draft)
    ask(app, q["kind"])
    assert "原草稿 · よくはい、わかりました。" in course_line.texts(app)
    waiting = course_line.control(app, "句首已固定，请撤回 2 块")
    assert not waiting.enabled
    waiting.on_press(waiting)
    assert app.learning_store.get_question(q["id"])["result"] is None
    assert stored_draft(app, q["id"])["used"] == [2, 1, 0]
    course_line.press(app, "撤回末项")
    ask(app, q["kind"])
    assert not course_line.control(app, "句首已固定，请撤回 1 块").enabled
    course_line.press(app, "撤回末项")
    assert stored_draft(app, q["id"])["used"] == [2]
    assert "はい、 よく ＿＿" in course_line.texts(app)
    course_line.press(app, "わかりました。")
    course_line.press(app, "提交")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] and result["answered_text"] == "よくわかりました。"


def test_invisible_reorder_chip_has_a_caption_but_saves_only_the_original_separator(app):
    q = course(app, "separator", "grammar_reorder", input_mode="reorder", prompt="五段 → 一段 → 不規則",
               choices=["なる", "いる　", "する", "　"], answer="なる　いる　する")
    ask(app, q["kind"])
    assert EMPTY_BLOCKS in course_line.texts(app)
    assert not any("组成句子" in line for line in course_line.texts(app))
    course_line.press(app, "なる")
    course_line.press(app, "〔空格〕")
    assert "なる〔空格〕" in course_line.texts(app)
    assert stored_draft(app, q["id"])["parts"] == ["なる", "　"]
    ask(app, q["kind"])
    assert not course_line.control(app, "〔空格〕").enabled
    course_line.press(app, "撤回末项")
    assert course_line.control(app, "〔空格〕").enabled
    for token in ("〔空格〕", "いる　", "する", "提交"):
        course_line.press(app, token)
    assert app.learning_store.get_question(q["id"])["result"]["correct"]


def diagnostic_audio_page(app, monkeypatch):
    from kanamemory import answer_autoplay, retention_runtime
    monkeypatch.setattr(answer_autoplay, "autoplay_prompt", Mock(return_value=False))
    service = Mock()
    service.present.return_value = service.current.return_value = dict(
        id="entry", question=heard_course(app), purpose="check_only", result=None, draft={})
    monkeypatch.setattr(app, "diagnostics", lambda: service)
    for name in ("_flush_diagnostic_time", "_arm_diagnostic_timer", "_diagnostic_budget_label"):
        monkeypatch.setattr(app, name, Mock(return_value=None))
    for name in ("diagnostic_permission_control", "diagnostic_help_controls"):
        monkeypatch.setattr(app, name, lambda context: u.label(""))
    app.continue_diagnostic("episode")
    return service, retention_runtime.diagnostic_context(app)


def test_diagnostic_choice_waits_for_saved_audio_and_can_resume(app, monkeypatch):
    service, context = diagnostic_audio_page(app, monkeypatch)
    assert context["row"]["question"]["prompt"] not in course_line.texts(app)
    reveal = course_line.control(app, "显示答案")
    assert not reveal.enabled
    reveal.on_press(reveal)
    app.submit_diagnostic(context, "本")
    service.submit.assert_not_called()
    app.platform.play = AsyncMock(side_effect=[RuntimeError("no voice"), None, None])
    speaker = course_line.control(app, "🔊")
    asyncio.run(speaker.on_press(speaker))
    assert "播放未完成" in context["status"].text
    assert not {"本", "日"} & set(course_line.captions(app))
    service.save_draft.side_effect = sqlite3.OperationalError("database is locked")
    asyncio.run(speaker.on_press(speaker))
    assert "播放记录未保存" in context["status"].text
    assert not {"本", "日"} & set(course_line.captions(app))
    service.save_draft.side_effect = None
    asyncio.run(speaker.on_press(speaker))
    assert not context["status"].text and context["audio_ok"] and reveal.enabled
    service.save_draft.assert_called_with("episode", "entry", {"audio_ok": True})
    old = course_line.control(app, "本")
    service.present.return_value["draft"] = {"audio_ok": True}
    app.continue_diagnostic("episode")
    old.on_press(old)
    service.submit.assert_not_called()
    course_line.press(app, "本")
    service.submit.assert_called_once()
    assert service.submit.call_args.args[:3] == ("episode", "entry", "本")


def test_backgrounded_diagnostic_never_unlocks_from_a_late_play(app, monkeypatch):
    from kanamemory import retention_runtime
    service, context = diagnostic_audio_page(app, monkeypatch)

    async def interrupted(_text):
        app.diagnostic_visibility(False)
        assert retention_runtime.diagnostic_background(app)
        # The same controls may remain mounted while a pause is retried.
        retention_runtime.set_diagnostic_background(app, False)

    speaker = course_line.control(app, "🔊")
    app.platform.play = interrupted
    asyncio.run(speaker.on_press(speaker))
    service.save_draft.assert_not_called()
    assert "本" not in course_line.captions(app)
    assert not context.get("audio_ok")
    app.platform.play = AsyncMock()
    asyncio.run(speaker.on_press(speaker))
    assert "本" in course_line.captions(app)
    course_line.press(app, "显示答案")
    service.submit.assert_called_once()
    assert service.submit.call_args.kwargs["revealed"] is True


def test_diagnostic_only_latest_playback_can_unlock_choices(app, monkeypatch):
    service, context = diagnostic_audio_page(app, monkeypatch)

    async def scenario():
        first, second = (asyncio.get_running_loop().create_future() for _ in range(2))
        plays = iter((first, second))
        tasks = []

        async def play(_text):
            await next(plays)

        app.platform.play = play
        speaker = course_line.control(app, "🔊")
        for _ in range(2):
            tasks.append(asyncio.create_task(speaker.on_press(speaker)))
            await asyncio.sleep(0)
        first.set_result(None)
        await tasks[0]
        service.save_draft.assert_not_called()
        assert "本" not in course_line.captions(app)
        second.set_result(None)
        await tasks[1]
        assert context["audio_ok"] and "本" in course_line.captions(app)

    asyncio.run(scenario())


def test_diagnostic_translation_stays_folded_until_saved_and_restores_the_script(app, monkeypatch):
    from kanamemory import retention_runtime
    from kanamemory.answer_policy import source
    q = course(app, "check-script", "grammar_cloze", input_mode="text", prompt="これは（　）です。",
               task="补全句子：这是相机。", choices=[], answer="カメラ")
    monkeypatch.setattr(source, "question_row", lambda _question: {"fold": True})
    service = Mock()
    service.present.return_value = service.current.return_value = dict(
        id="entry", question=q, purpose="check_only", result=None,
        draft={"answer": "kamera", "kana_script": "katakana"})
    monkeypatch.setattr(app, "diagnostics", lambda: service)
    for name in ("_flush_diagnostic_time", "_arm_diagnostic_timer", "_diagnostic_budget_label"):
        monkeypatch.setattr(app, name, Mock())
    for name in ("diagnostic_permission_control", "diagnostic_help_controls"):
        monkeypatch.setattr(app, name, lambda context: u.label(""))
    app.continue_diagnostic("episode")
    old = old_controls(app)
    app.continue_diagnostic("episode")
    service.save_draft.reset_mock()
    for label in ("中文提示", "アイウ"):
        old[label].on_press(old[label])
    service.save_draft.assert_not_called()
    context = retention_runtime.diagnostic_context(app)
    assert context["field"].value == "kamera" and "カメラ" in course_line.texts(app)
    service.save_draft.side_effect = sqlite3.OperationalError("database is locked")
    course_line.press(app, "中文提示")
    assert "这是相机。" not in course_line.texts(app) and "尚未展开" in context["status"].text
    service.save_draft.side_effect = None
    course_line.press(app, "中文提示")
    assert "这是相机。" in course_line.texts(app) and not context["status"].text
    service.save_draft.assert_called_with("episode", "entry", {}, translation_opened=True)
    course_line.press(app, "アイウ")
    service.save_draft.assert_called_with("episode", "entry", {"answer": "kamera", "kana_script": "hiragana"})


@pytest.mark.parametrize("fixed", [True, False])
def test_diagnostic_blocks_keep_prefill_out_of_draft_and_wait_for_save(app, monkeypatch, fixed):
    from kanamemory import retention_runtime
    q = dict(input_mode="reorder", prompt="はい、 ＿＿ ＿＿", choices=["はい、", "はい、", "どうぞ。"])
    if not fixed:
        prompt = "好的，请。"
        q.update(kind="vocab_usage", prompt=prompt, choices=["どうぞ。", "はい、"],
                 practice=dict(schema_version=1, scaffold="cued", reviewed=True, task_family="translation_wordbank",
                               target_spans=[dict(start=0, end=len(prompt), quote=prompt)]))
    context = dict(row=dict(id="entry", question=q, draft={}), episode="episode", status=u.label(""))
    app.page = "diagnostic_question"
    retention_runtime.set_diagnostic_context(app, context)
    diagnostics = Mock()
    monkeypatch.setattr(app, "diagnostics", lambda: diagnostics)
    send = Mock()
    monkeypatch.setattr(app, "submit_diagnostic", send)
    tree = app.diagnostic_word_blocks(context, fragment={"kind": "diagnostic"})
    buttons = [v for v in descendants(tree) if v.on_press]
    assert [w.text for w in buttons] == [*q["choices"][int(fixed):], "撤回末项", "提交（还差 2 块）"]
    undo, submit = buttons[-2:]
    first, second = buttons[:2] if fixed else buttons[1::-1]
    diagnostics.save_draft.side_effect = ValueError("busy")
    first.on_press(first)
    assert first.enabled and not undo.enabled and "输入未保存" in context["status"].text
    diagnostics.save_draft.side_effect = None
    first.on_press(first)
    diagnostics.save_draft.assert_called_with("episode", "entry", {"used": [1], "answer": "はい、"})
    assert not first.enabled and undo.enabled and not context["status"].text
    submit.on_press(submit)
    send.assert_not_called()
    second.on_press(second)
    assert submit.enabled and submit.text == "提交"
    submit.on_press(submit)
    send.assert_called_once_with(context, "はい、どうぞ。")


def test_audio_and_option_buttons_of_an_earlier_drawing_cannot_touch_the_current_question(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    ask(app, "vocab_audio_word")
    old = old_controls(app)
    ask(app, "vocab_audio_word")
    log = course_line.record_answer_writes(app, monkeypatch)
    old["🔊"].on_press(old["🔊"])
    old["显示选项"].on_press(old["显示选项"])
    old["跳过听力"].on_press(old["跳过听力"])
    assert not log and not course_line.audio_heard(app)
    app.platform.play.assert_not_awaited()
    assert stored_draft(app, q["id"]) == {"presented": True}
    course_line.press(app, "🔊")
    assert course_line.audio_heard(app) is True


# --- f. Back to the kept question page and from the tutor ----------------------------------------------

def test_back_from_the_answer_settings_shows_and_saves_the_current_draft(app, monkeypatch):
    """作答设置 keeps the question page (the waiting draft is written on leaving); Back restores that page with
    the same draft, field and question; typing there goes on from it and is written on the next flush."""
    from types import MethodType
    from kanamemory.learning_ui import LearningUIMixin
    app = use_real_detail_back(app)
    app.show_learning_settings = MethodType(LearningUIMixin.show_learning_settings, app)
    q = needs_input_course(app)
    ask(app, "grammar_cloze")
    shown, draft, field = course_line.course_question(app), course_line.answer_draft(app), course_line.answer_field(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.type_into(field, "がっ")
    course_line.press(app, "作答设置")
    assert course_line.page(app)[0] == "learning_settings"
    assert stored_draft(app, q["id"]) == {"presented": True, "answer": "がっ"}
    app.go_back()
    assert course_line.page(app)[0] == "learning_question"
    assert course_line.course_question(app) is shown and course_line.answer_draft(app) is draft
    assert course_line.answer_field(app) is field and field.value == "がっ"
    assert NEEDS_INPUT in course_line.texts(app)
    course_line.type_into(field, "がっこう")
    app.flush_learning_draft()
    assert stored_draft(app, q["id"]) == {"presented": True, "answer": "がっこう"}
    assert [call.name for call in log] == ["save_draft", "save_draft"]


def test_opening_tutor_waits_for_current_input_and_keeps_old_chat_on_lock(app, monkeypatch):
    q = course(app, "tutor-open")
    ask(app)
    opened = Mock()
    monkeypatch.setattr(app, "show_tutor_chat", opened)
    notice = Mock()
    monkeypatch.setattr(app, "alert", notice)
    with monkeypatch.context() as blocked:
        blocked.setattr(app, "flush_learning_draft", Mock(return_value=False))
        course_line.press(app, "问 AI")
    assert app.page == "learning_question"
    opened.assert_not_called()
    with monkeypatch.context() as locked:
        locked.setattr(type(app.tutor_store()), "save_chat_draft",
                       Mock(side_effect=sqlite3.OperationalError("database is locked")))
        course_line.press(app, "问 AI")
    notice.assert_called_once()
    opened.assert_not_called()
    app.open_tutor_question(source="learning", question_id="stale")
    opened.assert_not_called()
    course_line.press(app, "问 AI")
    opened.assert_called_once()
    assert not stored_draft(app, q["id"]).get("assisted")


def test_stale_chat_and_failed_help_receipt_never_send_the_current_question(app, monkeypatch):
    from kanamemory import tutor_runtime

    q = course(app, "tutor-lock")
    ready = {"ready": False}
    monkeypatch.setattr(app, "ai_connection_status", lambda: dict(ready))
    requests = course_line.record_presses(app, "start_tutor_request")
    monkeypatch.setattr(u.toga, "MultilineTextInput", lambda **kw: View(**kw))
    ask(app)
    course_line.press(app, "问 AI")
    stale = course_line.control(app, "发送")
    app.show_tutor_chat()
    chat = tutor_runtime.chat_input(app)
    chat.value = "这个词念什么？"
    ready["ready"] = True
    stale.on_press(stale)
    assert not requests and not stored_draft(app, q["id"]).get("assisted")
    with monkeypatch.context() as failed:
        failed.setattr(app.learning_store, "save_draft", Mock(side_effect=[
            sqlite3.OperationalError("database is locked"), {"status": "completed", "id": q["id"]},
            {"status": "pending", "id": q["id"], "draft": {"assisted": True}},
        ]))
        for reason in ("数据库正忙", "题目已变化", "题目已变化"):
            course_line.press(app, "发送")
            assert reason in tutor_runtime.chat_status(app).text and not requests
            assert not course_line.answer_draft(app).get("assisted")
            assert not stored_draft(app, q["id"]).get("assisted")
            assert app.tutor_store().snapshot()["chat_draft"] == chat.value
    course_line.press(app, "发送")
    assert len(requests) == 1
    assert stored_draft(app, q["id"])["hint_used"]


def test_question_review_is_local_until_sent_and_only_offered_after_answer(app, monkeypatch):
    from kanamemory import tutor_runtime as rt
    from kanamemory.tutor_review import ASK, SETTING

    q = course(app, "tutor-review")
    monkeypatch.setattr(app, "ai_connection_status", lambda: {"ready": True})
    monkeypatch.setattr(u.toga, "MultilineTextInput", lambda **kw: View(**kw))
    client = Mock()
    monkeypatch.setattr(app, "tutor_client", client, raising=False)
    ask(app)
    course_line.press(app, "问 AI")
    assert "最近总卡在哪？" not in course_line.captions(app)
    ask(app)
    course_line.press(app, q["choices"][0])
    course_line.press(app, "问 AI")
    course_line.press(app, "最近总卡在哪？")
    assert any("暂不建议加强" in label for label in course_line.texts(app))
    assert "确认优先复习 3 天" not in course_line.captions(app)
    course_line.press(app, "原题自测 · 不计分")
    course_line.press(app, "核对参考答案")
    assert q["answer"] in course_line.texts(app)
    course_line.press(app, "填入问题 · 请 AI 分析")
    assert rt.chat_input(app).value.startswith(ASK)
    assert not app.store.get_setting(SETTING)
    client.assert_not_called()


def test_tutor_redraw_keeps_pending_text_on_lock_and_ignores_old_suggestion(app, monkeypatch):
    from kanamemory import tutor_runtime as rt
    from kanamemory.draft_debounce import DraftDebouncer
    from kanamemory.tutor.model import TUTOR_BUSY_STATUS

    q = course(app, "tutor-repaint")
    monkeypatch.setattr(app, "ai_connection_status", lambda: {"ready": False})
    monkeypatch.setattr(u.toga, "MultilineTextInput", lambda **kw: View(**kw))
    ask(app)
    course_line.press(app, "问 AI")
    origin = rt.chat_origin(app)
    key = ("learning", q["id"], False, q["kind"], q["target_id"])
    rt.put_cached_suggestions(app, key, ["先给我一个提示。"])
    asyncio.run(app._load_tutor_suggestions(origin, {"question": q}, app._page_token, rt.suggestions_box(app)))
    old = course_line.control(app, "先给我一个提示。")
    app.show_tutor_chat()
    old.on_press(old)
    current = rt.chat_input(app)
    assert not current.value and not stored_draft(app, q["id"]).get("assisted")

    draft = DraftDebouncer(Mock(), app.flush_tutor_chat_draft)
    rt.runtime(app).chat_draft = draft
    current.value = "句尾怎么理解？"
    current.on_change(current)
    assert draft.pending == (origin, current.value)
    with monkeypatch.context() as locked:
        locked.setattr(type(app.tutor_store()), "save_chat_draft",
                       Mock(side_effect=sqlite3.OperationalError("database is locked")))
        app.show_tutor_chat(general=True)
    assert rt.chat_input(app) is current and rt.chat_status(app).text == TUTOR_BUSY_STATUS
    assert rt.chat_origin(app) == origin and draft.pending == (origin, current.value)
    app.show_tutor_chat()
    assert rt.chat_input(app).value == current.value and not draft.pending
    assert app.tutor_store().snapshot()["chat_draft"] == current.value
    assert not stored_draft(app, q["id"]).get("assisted")


def test_asking_the_tutor_marks_the_draft_assisted_and_back_shows_the_question_with_that_mark(app, monkeypatch):
    """问 AI opens the tutor chat for this question; sending a question writes the draft with assisted and
    hint_used and replaces the draft the line holds with that one; 返回题目 hands back with continue_learning(),
    and the question shown again carries the tutor's mark into the submit."""
    q = course(app, "tutor")
    ready = {"ready": False}
    monkeypatch.setattr(app, "ai_connection_status", lambda: dict(ready))
    requests = course_line.record_presses(app, "start_tutor_request")
    monkeypatch.setattr(u.toga, "MultilineTextInput", lambda **kw: View(**kw))
    ask(app)
    course_line.press(app, "问 AI")
    assert course_line.page(app) == ("tutor_chat", "问 AI")
    chat = next(view for view in descendants(app.body) if view.value is not None and view.on_press is None
                and view.on_change is not None)
    chat.value = "为什么？"
    ready["ready"] = True
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.press(app, "发送")
    marked = {"presented": True, "assisted": True, "hint_used": True}
    assert course_line.calls(log) == [("save_draft", (q["id"], marked), {})]
    assert course_line.answer_draft(app) == marked
    assert [call.name for call in requests] == ["start_tutor_request"]
    hand_backs = course_line.watch(app, monkeypatch, names=HAND_BACKS)
    course_line.press(app, "返回题目")
    [(action, args, kwargs)] = course_line.calls(hand_backs)
    assert action == "continue_learning" and args == ()
    assert kwargs["_selected_current"]["question"]["id"] == q["id"]
    ask(app)
    assert course_line.answer_draft(app) == marked
    course_line.press(app, CHOICES[1])
    assert app.learning_store.get_question(q["id"])["result"]["assisted"] is True


# --- g. the problem report's capture ---------------------------------------------------------------------

def test_a_report_on_a_blocks_question_captures_the_draft_the_blocks_and_the_audio_flag(app, monkeypatch):
    """The report's practice part of the question page: the question, the draft, the blocks chosen and used,
    the audio flag and the saved row, under these keys; the content part names the lesson."""
    q = blocks_course(app)
    ask(app, "grammar_reorder")
    course_line.press(app, "本を")
    report = feedback_context.capture_feedback_context(app)
    practice = report["practice"]
    assert set(practice) == {"question", "maintainer_only", "learning_question_state", "learning_parts",
                             "learning_used", "learning_audio_ok", "saved_state"}
    assert practice["learning_question_state"] == course_line.answer_draft(app)
    assert (practice["learning_parts"], practice["learning_used"], practice["learning_audio_ok"]) == (
        ["本を"], [0], False)
    saved = app.learning_store.get_question(q["id"])
    assert practice["saved_state"] == {key: saved.get(key)
                                       for key in ("question_id", "status", "draft", "result", "not_before_utc")}
    assert practice["question"]["id"] == q["id"] and "answer" not in practice["question"]
    assert practice["maintainer_only"]["hidden_solution_and_metadata"]["answer"] == "本を読んでいます"
    assert report["content"]["learning_item"]["id"] == q["target_id"]


def test_a_report_on_a_first_choice_question_has_no_blocks_used_key(app):
    """Odd but today's behaviour: the blocks used are kept only once a blocks question was drawn, so a report on
    the first question of a run, a choice question, has no learning_used key (the blocks chosen are [])."""
    course(app, "report")
    ask(app)
    practice = feedback_context.capture_feedback_context(app)["practice"]
    assert set(practice) == {"question", "maintainer_only", "learning_question_state", "learning_parts",
                             "learning_audio_ok", "saved_state"}
    assert (practice["learning_question_state"], practice["learning_parts"], practice["learning_audio_ok"]) == (
        {"presented": True}, [], False)


# --- h. each input mode: controls, what they call, what one drawing reads -----------------------------------

def reads(log):
    names = [call.name for call in log]
    return {name: names.count(name) for name in ("prompt_preferences", "known_ids", "enabled_kinds")}


@pytest.mark.parametrize("system", [False, True])
def test_android_reading_focus_keeps_editor_with_prompt(app, monkeypatch, system):
    from kanamemory.answer_input import SETTING

    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    focus = Mock()
    monkeypatch.setattr(u, "focus_answer", focus)
    app.store.set_setting(SETTING, {"system_japanese": system})
    kind = "vocab_reading"
    cid = "word:s5-answer:stable-reading"
    now = app._test_clock[0] - timedelta(days=2)
    app.store.set_setting(PREFS, {"enabled": [kind]})
    learning = app.learning_store
    learning.enroll(item(cid, family="word", title="お母さん", reading="おかあさん", abilities=["reading"]), now=now)
    learning.advance_instruction(cid, "intro_done", now=now)
    learning.advance_instruction(cid, "guide_correct", now=now)
    learning.append_questions(question(cid, "stable-reading", kind=kind, family="word", ability="reading",
        input_mode="text", prompt="友達のお母さんは先生です。", task="标记部分怎么读？", answer="おかあさん",
        choices=[], strict=True, feedback="合成结果"), now=now + timedelta(days=1))
    ask(app, kind)
    field = course_line.answer_field(app)
    focus.assert_called_once()
    assert focus.call_args.args[0] is field and not field.readonly
    assert not any(hasattr(child, "_answer_targets") for child in app.body.children)
    assert {"提交", "不知道", "更多"} <= set(course_line.captions(app))


@pytest.mark.parametrize("correct_index", range(4))
def test_android_thumb_placement_keeps_each_original_choice_position(app, monkeypatch, correct_index):
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    choices = ["已经结束", "正在看报", "还没开始"]
    choices.insert(correct_index, "正在读书")
    course(app, "right-hand", choices=choices, answer="正在读书")
    ask(app)
    targets, = [child._answer_targets for child in app.body.children if hasattr(child, "_answer_targets")]
    assert [b.text for b in targets] == choices
    assert [b for b in app.body.children if b.text in choices] == list(targets)
    assert "不知道" in course_line.captions(app)
    assert "显示答案" not in course_line.captions(app)
    course_line.press(app, "更多")
    assert {"再看讲解", "问 AI", "不知道"} <= set(course_line.captions(app))
    assert "显示答案" not in course_line.captions(app)
    course_line.press(app, "收起")
    assert "显示答案" not in course_line.captions(app)
    assert [b for b in app.body.children if b.text in choices] == list(targets)


def test_a_choice_question_page(app, monkeypatch):
    """A choice question: the prompt (size 20, study role, no wrap), the task column, one button per option
    (multiline, the option's text role) submitting that option for this question, the status line (12,
    MUTED), then the help row 再看讲解 / 问 AI / 显示答案 (compact, 12, flex 1). One drawing reads the prompt
    preferences once and the known ids once, and not the enabled kinds."""
    q = course(app, "choice")
    course_line.record_controls(monkeypatch)
    pressed = course_line.record_presses(app, "submit_learning_answer", "learning_hint", "reveal_learning_answer",
                                         "open_tutor_question")
    log = course_line.record_question_page_reads(app, monkeypatch)
    ask(app)
    assert course_line.page(app) == ("learning_question", "语法含义")
    assert made(app) == [("label", PROMPT, {"size": 20, "text_role": "study", "wrap": False}), ("col", "", {}),
                         *[("button", choice, {"multiline": True, "text_role": "ui"}) for choice in CHOICES],
                         STATUS_MADE, *HELP_MADE]
    assert course_line.texts(app) == [PROMPT, *CHOICES, *HELP]
    assert reads(log) == {"prompt_preferences": 1, "known_ids": 1, "enabled_kinds": 1}
    hint = course_line.press(app, "再看讲解")
    course_line.press(app, "问 AI")
    reveal = course_line.press(app, "显示答案")
    course_line.press(app, CHOICES[1])
    assert course_line.calls(pressed) == [
        ("learning_hint", (hint,), {}), ("open_tutor_question", (), {"source": "learning", "question_id": q["id"]}),
        ("reveal_learning_answer", (reveal,), {}),
        ("submit_learning_answer", (CHOICES[1],), {"question_id": q["id"]})]


def test_a_typed_question_page(app, monkeypatch):
    """A typed question: the prompt, the task column, the text field (starting with the saved answer, its
    change going to save_learning_input), 提交 (primary) submitting the field's text for this question, the
    status line and the help row. Reads: prompt preferences once, known ids once, enabled kinds never."""
    q = typed_course(app, draft={"answer": "正在"})
    course_line.record_controls(monkeypatch)
    pressed = course_line.record_presses(app, "submit_learning_answer", "save_learning_input")
    log = course_line.record_question_page_reads(app, monkeypatch)
    ask(app)
    assert made(app) == [("label", PROMPT, {"size": 20, "text_role": "study", "wrap": False}), ("col", "", {}),
                         ("button", "提交", {"primary": True}), STATUS_MADE, *HELP_MADE,
                         ("button", "为什么练这题", {"compact": True, "font_size": 12}), ("col", "", {})]
    assert course_line.texts(app) == [PROMPT, "提交", *HELP, "为什么练这题"]
    assert reads(log) == {"prompt_preferences": 1, "known_ids": 1, "enabled_kinds": 1}
    field = course_line.answer_field(app)
    assert field.value == "正在" and course_line.typed_answer(app) == "正在"
    course_line.type_into(field, "正在读书")
    course_line.press(app, "提交")
    assert course_line.calls(pressed) == [("save_learning_input", (field,), {}),
                                          ("submit_learning_answer", ("正在读书",), {"question_id": q["id"]})]


def test_a_typed_question_this_device_cannot_answer(app, monkeypatch):
    """A typed Japanese question the keypad cannot complete: after the keypad, the notice (13, MUTED), 换一道题
    (primary) asking to skip this question, 作答设置 (compact) opening the answer settings; no 提交."""
    q = needs_input_course(app)
    course_line.record_controls(monkeypatch)
    pressed = course_line.record_presses(app, "skip_unavailable_learning_input", "show_learning_settings")
    ask(app, "grammar_cloze")
    tail = made(app)[-8:]
    assert tail == [("label", NEEDS_INPUT, {"size": 13, "color": u.MUTED}), ("button", "换一道题", {"primary": True}),
                    ("button", "作答设置", {"compact": True}), STATUS_MADE, *HELP_MADE]
    assert "提交" not in course_line.captions(app)
    course_line.press(app, "换一道题")
    settings = course_line.press(app, "作答设置")
    assert course_line.calls(pressed) == [("skip_unavailable_learning_input", (q["id"],), {}),
                                          ("show_learning_settings", (settings,), {})]


def test_a_blocks_question_page(app, monkeypatch):
    """A blocks question: the prompt (ui role here), the task column, the composition (20, ui role while
    empty), one button per block (multiline, study role) adding that position for THIS drawing's question,
    撤回末项 (disabled while empty) and 提交 (primary) submitting the blocks joined, the status line and the
    help row. Reads: prompt preferences once, known ids once."""
    q = blocks_course(app)
    course_line.record_controls(monkeypatch)
    pressed = course_line.record_presses(app, "add_learning_part", "delete_learning_part", "submit_learning_answer")
    log = course_line.record_question_page_reads(app, monkeypatch)
    ask(app, "grammar_reorder")
    assert course_line.page(app) == ("learning_question", "句子重组")
    blocks = ["本を", "読んで", "います"]
    assert made(app) == [
        ("label", "正在读书", {"size": 20, "text_role": "ui", "wrap": False}), ("col", "", {}),
        ("label", EMPTY_BLOCKS, {"size": 20, "text_role": "ui"}),
        ("row", "", {}),
        ("button", "本を", {"flex": 69, "compact": True, "multiline": True, "text_role": "study", "margin_right": 6}),
        ("button", "読んで", {"flex": 88, "compact": True, "multiline": True, "text_role": "study", "margin_right": 6}),
        ("button", "います", {"flex": 88, "compact": True, "multiline": True, "text_role": "study"}),
        ("col", "", {"flex": 151}),
        ("button", "撤回末项", {}), ("button", "提交", {"primary": True}), STATUS_MADE, *HELP_MADE]
    assert reads(log) == {"prompt_preferences": 1, "known_ids": 1, "enabled_kinds": 1}
    assert course_line.control(app, "撤回末项").enabled is False
    assert [course_line.control(app, block).enabled for block in blocks] == [True, True, True]
    shown = course_line.course_question(app)
    course_line.press(app, "読んで")
    course_line.press(app, "撤回末项")
    course_line.press(app, "提交")
    made_calls = course_line.calls(pressed)
    assert made_calls == [("add_learning_part", (1,), {"expected_question": shown}),
                          ("delete_learning_part", (), {"expected_question": shown}),
                          ("submit_learning_answer", ("",), {"question_id": q["id"]})]
    assert made_calls[0][2]["expected_question"] is shown


def test_a_heard_question_page(app, monkeypatch):
    """A heard question offers optional choices and skip before audio, with no written prompt."""
    heard_course(app)
    course_line.disable_prompt_autoplay(monkeypatch)
    course_line.record_controls(monkeypatch)
    pressed = course_line.record_presses(app, "play_learning_audio", "submit_learning_answer")
    log = course_line.record_question_page_reads(app, monkeypatch)
    ask(app, "vocab_audio_word")
    assert course_line.page(app) == ("learning_question", "听词选词")
    assert made(app) == [("button", "🔊", SPEAKER), ("col", "", {}),
                         ("row", "", {}),
                         ("label", "听音 · 选词", {"size": 15, "bold": True, "color": u.INK, "text_role": "ui", "flex": 1}),
                         ("button", "怎么答", {"compact": True, "font_size": 12}), ("col", "", {}),
                         STATUS_MADE, ("col", "", {}), ("button", "显示选项", {"compact": True}), ("col", "", {}),
                         ("button", "跳过听力", {"compact": True}), *HELP_MADE]
    assert reads(log) == {"prompt_preferences": 0, "known_ids": 1, "enabled_kinds": 1}
    speaker = course_line.press(app, "🔊")
    assert course_line.calls(pressed) == [("play_learning_audio", (speaker,), {})]


def test_course_ignores_unbound_gloss_even_on_a_public_prompt(app, monkeypatch):
    secret = "答前不显示的旧快照释义"
    course(app, "public-gloss", prompt="田中さんは先生です。", gloss=secret)
    course_line.disable_prompt_autoplay(monkeypatch)
    head = ask(app)
    assert head["question"]["gloss"] == secret
    assert all(secret not in line for line in course_line.texts(app))


def test_heard_prompt_has_no_written_transcript_gloss_or_optional_speaker(app, monkeypatch):
    secret = "壊れた時計を見つけました"
    course(app, "heard-transcript", "vocab_audio_word", audio_text="とけい", prompt=secret,
           gloss=secret, choices=["時計", "日"], answer="時計")
    course_line.disable_prompt_autoplay(monkeypatch)
    ask(app, "vocab_audio_word")
    texts = course_line.texts(app)
    assert "听音 · 选词" in texts
    assert all(secret not in line for line in texts)
    assert texts.count("🔊") == 1


def test_a_gap_question_page(app, cloze_case, monkeypatch):
    """A gap question: the sentence with its numbered gaps (20, study role) above the task, the gap tabs (the
    selected one marked 填), the choices, 撤销 and 提交, then the status lines and the help row.
    Reads: prompt preferences once, known ids once."""
    # Independent of the content installed: the readings are on, and the course has no word.
    monkeypatch.setattr(question_readings, "_READINGS", {"schema_version": 1, "items": {}})
    monkeypatch.setattr(question_readings, "course_words", lambda: {})
    course_line.record_controls(monkeypatch)
    gap_app(app, cloze_case, monkeypatch)
    log = course_line.record_question_page_reads(app, monkeypatch)
    ask_gap(app, cloze_case)
    assert course_line.texts(app) == ["私（①）学校（②）行きます。", "选填空 · 2 处", "怎么答", "填 ①", "②",
                                      "は", "を", "も", "撤销", "提交", *HELP]
    assert made(app, "label", "button") == [
        ("label", "私（①）学校（②）行きます。", {"size": 20, "text_role": "study", "wrap": False}),
        ("label", "选填空 · 2 处", {"size": 15, "bold": True, "color": u.INK, "text_role": "ui", "flex": 1}),
        ("button", "怎么答", {"compact": True, "font_size": 12, "style": SimpleNamespace()}),
        ("button", "填 ①", {"flex": 1, "compact": True, "multiline": True, "text_role": "study",
                         "style": SimpleNamespace(font_weight="bold", background_color="#185C50", color="#FFFFFF")}),
        ("button", "②", {"flex": 1, "compact": True, "multiline": True, "text_role": "study",
                         "style": SimpleNamespace(font_weight="normal", background_color="#E4EEE8", color="#185C50")}),
        *[("button", choice, {"flex": 1, "multiline": True, "text_role": "study", "style": SimpleNamespace()})
          for choice in ("は", "を", "も")],
        ("button", "撤销", {"compact": True, "flex": 1, "multiline": True, "style": SimpleNamespace()}),
        ("button", "提交", {"primary": True, "flex": 2, "style": SimpleNamespace()}),
        STATUS_MADE, STATUS_MADE,
        *[("button", caption, {"compact": True, "font_size": 12, "flex": 1, "style": SimpleNamespace()})
          for caption in HELP]]
    assert reads(log) == {"prompt_preferences": 1, "known_ids": 1, "enabled_kinds": 1}


def test_a_pitch_question_page(app, monkeypatch):
    """A pitch question: the task line (13, MUTED) instead of a prompt, the diagram, the editor's keys ▔ ▁ ⌫
    (flex 1, compact, 22) and 提交 (primary), two status lines (the editor's and the page's) and the help row.
    Reads: the prompt preferences never, the known ids once."""
    course_line.record_controls(monkeypatch)
    log = course_line.record_question_page_reads(app, monkeypatch)
    prepare_pitch(app)
    labels_and_buttons = made(app, "label", "button")
    assert labels_and_buttons[0] == ("label", "試験用の入力", {"size": 13, "color": u.MUTED})
    keys = [("button", key, {"flex": 1, "compact": True, "font_size": 22}) for key in ("▔", "▁", "⌫")]
    assert labels_and_buttons[-9:] == [*keys, ("button", "提交", {"primary": True}), STATUS_MADE, STATUS_MADE,
                                        *HELP_MADE[1:]]
    assert course_line.texts(app)[-7:] == ["▔", "▁", "⌫", "提交", *HELP]
    assert reads(log) == {"prompt_preferences": 0, "known_ids": 1, "enabled_kinds": 1}


@pytest.mark.parametrize("position", range(4))
def test_phone_choice_order_is_independent_of_correct_position(app, monkeypatch, position):
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(View, "_impl", Mock(), raising=False)
    monkeypatch.setattr(u, "speaker_button", lambda handler, description="播放读音": u.button(description, handler))
    choices = ["第一项", "第二项", "第三项", "第四项"]
    q = course(app, "fixed-order", choices=choices, answer=choices[position])
    ask(app)
    assert [label for label in course_line.captions(app) if label in choices] == choices
    assert app.learning_store.get_question(q["id"])["choices"] == choices


@pytest.mark.parametrize("index,strict,expected", [(0, True, True), (1, True, False), (1, False, None)])
def test_native_choice_verdict_is_single_and_preserves_order(app, native_course_screen, index, strict, expected):
    port = native_course_screen
    row = course(app, "single-tap", input_mode="choice", answer=CHOICES[0], strict=strict)
    effects = []
    port.bridge.host.verdictTouch = effects.append
    port.bridge.verdict_touch = True
    ask(app, row["kind"])
    bank = next(n for n in port.screen["dock"] if n.get("choiceBank"))
    assert bank["columns"] == 1 and bank["immediate"]
    assert not effects and all(n["style"] == "secondary" for n in bank["children"])
    token = port.screen["token"]
    assert port.press(CHOICES[index])
    port.bridge.refresh()
    assert port.screen["route"] == "learning_feedback"
    assert not port.bridge.dispatch(token, bank["children"][0]["id"], "click", "")
    assert app.learning_store.get_question(row["id"])["result"]["correct"] is expected
    if expected is None:
        assert effects == []
        assert any(n.get("style") == "result_ungraded" for n in port.controls())
        assert not any(n.get("style") == "review_incorrect" for n in port.controls())
    else:
        assert effects == [expected]
        review = next(n for n in port.screen["dock"] if n.get("choiceBank"))
        assert [n["text"] for n in review["children"]] == [n["text"] for n in bank["children"]]
        assert not any(n.get("enabled") for n in review["children"])
        assert any(n["text"] == CHOICES[0] and n["style"] == "review_correct" for n in review["children"])
