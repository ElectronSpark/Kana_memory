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
from support.learning_pitch_controls_support import prepare as prepare_pitch
from support.learning_store_fixtures import item, question
from support.multi_cloze_integration_support import KIND as GAP_KIND, cloze_case, enqueue  # noqa: F401

PREFS = "learning_preferences_v1"
BUSY = "草稿暂未保存（数据库正忙），继续输入或提交时会重试。"
BLOCKS_UNSAVED = "输入未保存，请重试。"
AUDIO_UNSAVED = "语音已播放，但播放状态未保存。请重试；本题尚未评分。"
AUDIO_FAILED = "播放失败，请检查日语语音后重试；本题尚未评分。"
EMPTY_BLOCKS = "点击词块组成句子"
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
    learning.append_questions(question(cid, qid, kind=kind, family="grammar", feedback="合成结果", **fields),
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
    assert course_line.calls(log) == [("screen", ("learning_question", "语法含义"), {"subtitle": "可答剩 1 题"}),
                                      ("save_draft", (q["id"], {"presented": True}), {})]
    # The line works on its own copy of the draft handed in: the head's draft is left as it was.
    assert course_line.answer_draft(app) is not head["draft"] and head["draft"] == {"answer": "正在"}
    assert course_line.answer_draft(app) == {"answer": "正在", "presented": True}
    assert course_line.typed_answer(app) == "正在" and course_line.answer_field(app).value == "正在"
    assert stored_draft(app, q["id"]) == {"answer": "正在", "presented": True}


def test_a_question_drawn_again_does_not_write_the_mark_a_second_time(app, monkeypatch):
    """Drawing the same question again from what the store keeps writes nothing."""
    course(app, "again")
    ask(app)
    log = course_line.record_answer_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=(), log=log)
    ask(app)
    assert course_line.calls(log) == [("screen", ("learning_question", "语法含义"), {"subtitle": "可答剩 1 题"})]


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
    for reason, cue in (("cued_step", "一点提示"), ("after_cue", "独立回想"),
                        ("context_retrieval", "换个句子"), ("segment_followup", "那一段"),
                        ("kana_recovery", "和本课的整词读音不同"),
                        ("word_sentence_change", "同一词形"),
                        ("meaning_in_context", "放进句子"), ("meaning_alone", "这次单独看词")):
        current = {"question": {"selection_reason": reason, "answer": "正解"}, "dispatch_priority": (3, 0)}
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


def test_reason_does_not_expose_contents_or_use_a_hint(app, monkeypatch):
    course_line.disable_prompt_autoplay(monkeypatch)
    q = heard_course(app)
    head = app.learning_store.current(["vocab_audio_word"])
    head.update(dispatch_priority=(3, 10), recent_review=True)
    app.show_learning_question(head)
    before = stored_draft(app, q["id"])
    old = course_line.press(app, "为什么练这题")
    assert any("最近才开始复习" in line for line in course_line.texts(app))
    assert not {"本", "日", "ほん"} & set(course_line.texts(app))
    course_line.press(app, "收起排题说明")
    assert stored_draft(app, q["id"]) == before and not before.get("assisted")
    app.show_learning_question(head)
    old.on_press(old)
    assert old.text == "为什么练这题"
    assert not any("最近才开始复习" in line for line in course_line.texts(app))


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


def _short_prompt(app, monkeypatch, *, typing=True):
    from kanamemory import listening_replies
    from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION

    course_line.disable_prompt_autoplay(monkeypatch)
    kind = "grammar_audio_meaning"
    q = course(app, "heard-trial", kind, audio_text="ほんとみず", choices=["本と水", "日"], answer="本と水")
    app.store.set_setting(PREFS, {"enabled": [kind] + (["vocab_reading"] if typing else []),
                                  SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    row = {"question": "拿了哪两样？", "accepted": ["书和水"], "partial": ["书"],
           "indeterminate": ["昨天"], "wrong": ["没拿"]}
    monkeypatch.setattr(listening_replies, "find_row", lambda q: row)
    ask(app, kind)
    return q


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
    assert any(v.text == "拿了哪两样？" for v in descendants(app.body))
    course_line.press(app, "收起短答示例")
    assert not any(v.text == "书和水" for v in descendants(app.body))
    assert app.learning_store.get_question(q["id"])["result"] == result
    now = app._test_clock[0] + timedelta(minutes=1)
    app.learning_store.finalize(q["id"], 3, now=now)
    rows = app.store.queries.course_answer_history(q["target_id"])
    stats, = _formal_answer_progress(rows, app.store.study_day, now).values()
    assert stats["actions"] == {"短答后选择": (1, 1)}
    assert stats["reply_choices"] == {tier: (1, 1)}
    assert stats["built_in_cues"]


@pytest.mark.parametrize("change", ["replaced", "removed", "disabled", "unreadable", "locked"])
def test_stale_short_reply_can_still_continue_without_saving_a_false_observation(app, monkeypatch, change):
    from kanamemory import listening_replies
    from kanamemory.answer_input import COURSE_NON_TYPING

    q = _short_prompt(app, monkeypatch)
    course_line.press(app, "🔊")
    field = next(n for n in descendants(app.body) if n.placeholder == "中文或日文均可")
    field.value = "书和水"
    if change == "disabled":
        app.store.set_setting(COURSE_NON_TYPING, True)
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
    course_line.press(app, "本と水")
    result = app.learning_store.get_question(q["id"])["result"]
    assert result["correct"] is True and "reply_before_choices" not in result["presentation"]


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


def test_invisible_reorder_chip_has_a_caption_but_saves_only_the_original_separator(app):
    q = course(app, "separator", "grammar_reorder", input_mode="reorder", prompt="五段 → 一段 → 不規則",
               choices=["なる", "いる　", "する", "　"], answer="なる　いる　する")
    ask(app, q["kind"])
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


def test_diagnostic_blocks_keep_prefill_out_of_draft_and_wait_for_save(app, monkeypatch):
    from kanamemory import retention_runtime
    q = dict(input_mode="reorder", prompt="はい、 ＿＿ ＿＿", choices=["はい、", "はい、", "どうぞ。"])
    context = dict(row=dict(id="entry", question=q, draft={}), episode="episode", status=u.label(""))
    app.page = "diagnostic_question"
    retention_runtime.set_diagnostic_context(app, context)
    diagnostics = Mock()
    monkeypatch.setattr(app, "diagnostics", lambda: diagnostics)
    send = Mock()
    monkeypatch.setattr(app, "submit_diagnostic", send)
    tree = app.diagnostic_word_blocks(context, fragment={"kind": "diagnostic"})
    buttons = [v for v in descendants(tree) if v.on_press]
    assert [w.text for w in buttons] == ["はい、", "どうぞ。", "撤回末项", "提交（还差 2 块）"]
    first, second, undo, submit = buttons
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
    assert course_line.calls(hand_backs) == [("continue_learning", (), {})]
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
                         ("label", "听音 · 选词", {"size": 15, "bold": True, "color": u.INK, "text_role": "ui"}),
                         STATUS_MADE, ("col", "", {}), ("button", "显示选项", {"compact": True}),
                         ("button", "跳过听力", {"compact": True}), *HELP_MADE]
    assert reads(log) == {"prompt_preferences": 0, "known_ids": 1, "enabled_kinds": 1}
    speaker = course_line.press(app, "🔊")
    assert course_line.calls(pressed) == [("play_learning_audio", (speaker,), {})]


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
