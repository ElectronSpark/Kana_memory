"""Answering a course question without a page (design 13, C1): the service on real stores with a synthetic
lesson, and the session the app side keeps.

Opening a question (a fresh one, one whose skip was interrupted, one already answered), the mark that it was
seen, the drafts, a change of the chosen blocks (saved, nothing to change, a failing save, a question no longer
waiting), the aids, the audio mark, probe decline, the release of a question this device cannot answer, the
submit, the result page model (including probe-first reduced result, known-wrong note, option notes), the
rating, and the reads of a question page — each asked of CourseAnswering built from a StudyStore, a
LearningStore and callables.
"""
import ast
import sqlite3
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from kanamemory import answer_input, course_answer_runtime, course_planning
from kanamemory.course_line import answer as answer_module
from kanamemory.course_line.answer import PROMPT_PREFS, CourseAnswering
from kanamemory.course_line.answer_model import (AnswerAction, AnswerActionKind, AnswerSession, Busy, EditFailed,
                                                 EditKept, EditLeft, Edited, Graded, OpenAnswered, OpenAsk,
                                                 OpenCancelled, Rated, Recorded, Refused)
from kanamemory.question_support import clean_prompt_preferences
from support.learning_store_fixtures import START, item, question, ready, stores  # noqa: F401
from support.multi_cloze_integration_support import cloze_case, enqueue, scheduling_state  # noqa: F401

CID = "grammar:synthetic-answering:one"
KINDS = ["grammar_meaning"]
RIGHT, WRONG = "正在读书", "已经结束"
BLOCKS = ["本を", "読んで", "います"]


def answering(stores, *, fair=False, early=None, enabled_kinds=None):
    """The service over the two stores, and the list its noted errors go to."""
    store, learning = stores
    noted = []
    return CourseAnswering(learning, store, fair_new=lambda: fair,
                           early_submit=lambda question_id: dict(early or {}),
                           record_error=lambda *args: noted.append(args),
                           enabled_kinds=enabled_kinds), noted


def head(stores, qid="q1", **question_fields):
    """A synthetic lesson taught a minute ago with one question queued: the course head of that question, and
    the moment it is due."""
    store, learning = stores
    learning.enroll(item(CID, abilities=["understanding"]), now=START)
    due = ready(learning, CID)
    learning.append_questions(question(CID, qid, **{"choices": [RIGHT, WRONG], "feedback": "说明", **question_fields}))
    return learning.current(KINDS, now=due), due


def record(target, *names, failing=()):
    """Record the calls of these methods of ``target``: [(name, args, kwargs), ...]. They still run, except
    the ``failing`` ones, which raise RuntimeError(name)."""
    log = []
    for name in names:
        original = getattr(target, name)

        def call(*args, _name=name, _original=original, **kwargs):
            log.append((_name, args, kwargs))
            if _name in failing:
                raise RuntimeError(_name)
            return _original(*args, **kwargs)
        setattr(target, name, call)
    return log


WRITES = ("save_draft", "submit", "finalize")


# --- opening a question -------------------------------------------------------------------------------------

def test_a_question_is_opened_with_a_copy_of_its_saved_draft_and_nothing_is_written(stores):
    current, _ = head(stores)
    current = dict(current, draft={"answer": "ab"})
    service, _ = answering(stores)
    writes = record(stores[1], *WRITES)
    before = AnswerSession(used=[1], prompt_known=("another", None), feedback_view=("q0", {"correct": True}))
    session = service.begin(before, current)
    assert session is not before and session.question is current["question"]
    assert session.state == {"answer": "ab"} and session.state is not current["draft"]
    assert (session.used, session.prompt_known, session.feedback_view) == (
        before.used, before.prompt_known, before.feedback_view)
    assert (before.question, before.state) == (None, None) and writes == []


def test_a_fresh_question_starts_from_what_its_draft_holds(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    drafted = dict(current, draft={"audio_ok": True, "answer": "ab", "parts": ["a", "b"]})
    session = service.begin(AnswerSession(), drafted)
    writes = record(stores[1], *WRITES)
    opened = service.settle_open(session, drafted)
    assert isinstance(opened, OpenAsk) and opened.session is not session and writes == []
    assert (opened.session.audio_ok, opened.session.answer, opened.session.parts) == (True, "ab", ["a", "b"])
    assert opened.session.parts is not session.state["parts"] and opened.session.state is session.state
    empty = service.settle_open(service.begin(AnswerSession(), current), current).session
    assert (empty.audio_ok, empty.answer, empty.parts, empty.used) == (False, "", [], None)


def test_a_skip_interrupted_between_its_two_writes_is_finished_when_the_question_is_opened(stores):
    _, due = head(stores)
    store, learning = stores
    learning.submit("q1", "", correct=None, outcome="cancelled")
    current = learning.current(KINDS, now=due)
    assert current["type"] == "question" and current["result"]["outcome"] == "cancelled"
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), current)
    writes = record(learning, *WRITES)
    assert service.settle_open(session, current) == OpenCancelled()
    assert writes == [("finalize", ("q1",), {"rating": None})]
    assert (session.audio_ok, session.parts) == (None, None)
    after = learning.current(KINDS, now=due)
    assert not (after and after.get("type") == "question" and after["question"]["id"] == "q1")


def test_a_question_already_answered_leads_to_its_result_and_writes_nothing(stores):
    _, due = head(stores)
    store, learning = stores
    learning.submit("q1", RIGHT, True, assisted=False, outcome="correct", presentation={
        "prompt_furigana_visible": False, "prompt_accent_visible": False, "audio_used": False})
    current = learning.current(KINDS, now=due)
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), current)
    writes = record(learning, *WRITES)
    opened = service.settle_open(session, current)
    assert opened == OpenAnswered(current["result"]) and opened.result["outcome"] == "correct" and writes == []


# --- seen, drafts ---------------------------------------------------------------------------------------------

def test_a_drawn_question_is_noted_as_seen_once(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), dict(current, draft={"answer": "ab"}))
    state = session.state
    stores[1].save_draft("q1", {"answer": "ab"})
    writes = record(stores[1], *WRITES)
    service.presented(session)
    assert writes == [("save_draft", ("q1", {"presented": True}), {"return_question": False})]
    assert session.state is state and state == {"answer": "ab", "presented": True}
    assert stores[1].get_question("q1")["draft"] == {"answer": "ab", "presented": True}
    service.presented(session)
    assert len(writes) == 1


def test_a_draft_is_saved_as_the_store_saves_it(stores):
    head(stores)
    service, _ = answering(stores)
    saved = service.save_draft("q1", {"answer": "ab", "assisted": True})
    assert (saved["status"], saved["draft"]) == ("pending", {"answer": "ab", "assisted": True})
    assert stores[1].get_question("q1")["draft"] == saved["draft"]


def test_declining_a_probe_delegates_to_the_store(stores):
    head(stores)
    service, _ = answering(stores)
    seen = []
    stores[1].decline_probe = lambda qid: seen.append(qid) or "declined"
    assert service.decline_probe("q1") == "declined"
    assert seen == ["q1"]


# --- the chosen blocks ---------------------------------------------------------------------------------------

def blocks_session(stores):
    current, due = head(stores, input_mode="reorder", choices=BLOCKS, answer="".join(BLOCKS))
    service, noted = answering(stores)
    opened = service.settle_open(service.begin(AnswerSession(), current), current)
    return service, noted, opened.session, due


def test_a_block_is_added_and_taken_back_and_each_change_is_saved_at_once(stores):
    service, noted, session, _ = blocks_session(stores)
    writes = record(stores[1], *WRITES)
    added = service.edit_parts(session, 1)
    assert added == Edited({"used": [1], "parts": ["読んで"], "answer": "読んで"})
    assert writes == [("save_draft", ("q1", {"used": [1], "parts": ["読んで"], "answer": "読んで"}), {})]
    assert session.state == {} and session.parts == [] and noted == []      # the session is the caller's to renew
    session.state.update(added.draft)
    assert service.edit_parts(session, 1) == EditKept()                     # that block is already used
    second = service.edit_parts(session, 0)
    assert second.draft["parts"] == ["読んで", "本を"] and second.draft["used"] == [1, 0]
    session.state.update(second.draft)
    back = service.edit_parts(session, None)
    assert back.draft["parts"] == ["読んで"] and stores[1].get_question("q1")["draft"] == back.draft
    assert len(writes) == 3


def test_taking_back_with_nothing_chosen_changes_nothing(stores):
    service, _, session, _ = blocks_session(stores)
    writes = record(stores[1], *WRITES)
    assert service.edit_parts(session, None) == EditKept() and writes == []


def test_a_block_change_that_cannot_be_saved_is_noted_and_reported(stores):
    service, noted, session, _ = blocks_session(stores)
    record(stores[1], "save_draft", failing=("save_draft",))
    failed = service.edit_parts(session, 0)
    assert isinstance(failed, EditFailed) and str(failed.error) == "save_draft"
    assert noted == [("learning_word_blocks", "save", failed.error)]
    assert session.state == {}


def test_a_block_change_on_a_question_that_was_answered_meanwhile_leaves_the_page(stores):
    service, _, session, _ = blocks_session(stores)
    stores[1].submit("q1", "".join(BLOCKS), True, assisted=False, outcome="correct", presentation={
        "prompt_furigana_visible": False, "prompt_accent_visible": False, "audio_used": False})
    assert service.edit_parts(session, 0) == EditLeft()


# --- aids, audio, release ---------------------------------------------------------------------------------------

def test_an_aid_marks_the_same_draft_and_writes_nothing_by_itself(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), dict(current, draft={"answer": "ab"}))
    state = session.state
    writes = record(stores[1], *WRITES)
    assert service.mark_assisted(session) is session
    assert session.state is state and state == {"answer": "ab", "assisted": True} and writes == []


def test_an_aid_on_a_pitch_question_goes_on_with_the_editors_draft(stores, monkeypatch):
    current, _ = head(stores)
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), dict(current, draft={"answer": "ab"}))
    old_state = session.state
    drafts = []
    monkeypatch.setattr(answer_module, "is_pitch_question", lambda question: True)
    monkeypatch.setattr(answer_module, "pitch_editor_draft",
                        lambda question, draft: drafts.append((question, draft)) or {"editor": True})
    marked = service.mark_assisted(session)
    assert marked is not session and marked.question is session.question
    assert marked.state == {"editor": True, "assisted": True} and drafts == [(session.question, old_state)]
    assert session.state is old_state and old_state == {"answer": "ab"}


def test_the_audio_mark_is_saved_before_the_session_carries_it(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    session = service.settle_open(service.begin(AnswerSession(), dict(current, draft={"answer": "ab"})),
                                  dict(current, draft={"answer": "ab"})).session
    state = session.state
    seen = []
    original = stores[1].save_draft

    def save_draft(question_id, draft):
        seen.append((question_id, dict(draft), dict(state), session.audio_ok))
        return original(question_id, draft)
    stores[1].save_draft = save_draft
    heard = service.audio_played(session, session.question)
    assert seen == [("q1", {"answer": "ab", "audio_ok": True}, {"answer": "ab"}, False)]
    assert heard is not session and heard.audio_ok is True and heard.state is state
    assert state == {"answer": "ab", "audio_ok": True} and session.audio_ok is False


def test_an_audio_mark_that_cannot_be_saved_leaves_the_session_as_it_was(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    session = service.settle_open(service.begin(AnswerSession(), current), current).session
    record(stores[1], "save_draft", failing=("save_draft",))
    with pytest.raises(RuntimeError):
        service.audio_played(session, session.question)
    assert session.state == {} and session.audio_ok is False


def test_a_question_this_device_can_answer_is_not_released(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), current)
    writes = record(stores[1], *WRITES)
    assert service.skip(session) is False and writes == []


def test_a_question_this_device_cannot_answer_is_released_with_its_two_writes_in_order(stores, monkeypatch):
    current, due = head(stores)
    service, _ = answering(stores)
    session = service.begin(AnswerSession(), dict(current, draft={"answer": "半"}))
    asked = []
    monkeypatch.setattr(answer_input, "available",
                        lambda question, *, system_japanese=False: asked.append((question, system_japanese)) and False)
    writes = record(stores[1], *WRITES)
    assert service.skip(session) is True
    assert asked == [(session.question, False)]
    assert writes == [("submit", ("q1", "半"), {"correct": None, "outcome": "cancelled"}),
                      ("finalize", ("q1",), {"rating": None})]
    after = stores[1].current(KINDS, now=due)
    assert not (after and after.get("type") == "question" and after["question"]["id"] == "q1")


# --- what a question page reads ---------------------------------------------------------------------------------

def test_the_known_ids_are_read_through_the_planning_module_at_the_moment_of_the_call(stores, monkeypatch):
    head(stores)
    service, _ = answering(stores)
    assert service.known_ids() == course_planning.known_ids(stores[0].queries)
    asked = []
    monkeypatch.setattr(course_planning, "known_ids", lambda queries: asked.append(queries) or {"word:known"})
    assert service.known_ids() == {"word:known"}
    assert [type(queries) for queries in asked] == [type(stores[0].queries)]


def test_the_prompt_preferences_and_the_keyboard_setting_are_read_as_saved_now(stores):
    service, _ = answering(stores)
    assert PROMPT_PREFS == "prompt_display_v1"
    assert service.prompt_preferences() == clean_prompt_preferences({})
    stores[0].set_setting(PROMPT_PREFS, {"furigana": False, "number": True})
    assert service.prompt_preferences() == clean_prompt_preferences({"furigana": False, "number": True})
    assert service.system_japanese() is False
    stores[0].set_setting(answer_input.SETTING, {"system_japanese": True})
    assert service.system_japanese() is True


def test_the_replaced_question_and_the_lesson_of_the_question(stores):
    current, _ = head(stores)
    service, _ = answering(stores)
    reads = record(stores[1], "get_question", "get_item")
    assert service.replaced(current["question"]) is None and reads == []
    old = service.replaced(dict(current["question"], replacement_of="q1"))
    assert old["id"] == "q1" and reads == [("get_question", ("q1",), {})]
    assert service.replaced(dict(current["question"], replacement_of="gone")) is None
    session = service.begin(AnswerSession(), current)
    assert service.hint_item(session) == stores[1].get_item(CID)
    assert reads[-1] == ("get_item", (CID,), {})


# --- the session the app keeps ------------------------------------------------------------------------------------

def test_a_session_starts_empty_and_its_fields_that_pages_set_are_none_until_then():
    assert [(field.name, getattr(AnswerSession(), field.name)) for field in fields(AnswerSession)] == [
        ("question", None), ("state", None), ("answer", ""), ("parts", None), ("used", None), ("audio_ok", None),
        ("prompt_known", (None, None)), ("feedback_view", (None, {})), ("started_at", None)]
    assert AnswerSession() != AnswerSession()      # compared by identity: a page holds ITS session


def test_course_answering_records_elapsed_duration_ms(stores):
    store, learning = stores
    _, _, session, _ = opened(stores)
    current = {"question": session.question, "draft": {}}
    ticks = iter([10.0, 14.25])
    service = CourseAnswering(learning, store, fair_new=lambda: False, early_submit=lambda qid: {},
                              record_error=lambda *a: None, monotonic_fn=lambda: next(ticks))
    ask = service.settle_open(service.begin(AnswerSession(), current), current)
    assert ask.session.started_at == 10.0
    graded = service.grade(ask.session, RIGHT, revealed=False)
    calls = record(learning, "submit")
    recorded = service.record(ask.session, RIGHT, graded)
    assert isinstance(recorded, Recorded)
    assert calls and calls[-1][2]["duration_ms"] == 4250
    assert recorded.result["duration_ms"] == 4250


def test_assigning_a_field_gives_the_app_a_new_session_and_leaves_the_old_one_alone():
    app = SimpleNamespace()
    empty = course_answer_runtime.answer_session(app)
    assert isinstance(empty, AnswerSession) and not hasattr(app, "_course_answer")
    draft = {"answer": "ab"}
    course_answer_runtime.assign(app, question={"id": "q1"}, state=draft)
    first = course_answer_runtime.answer_session(app)
    assert first is course_answer_runtime.answer_session(app) and first.state is draft
    course_answer_runtime.set_draft(app, {"answer": "cd"})
    second = course_answer_runtime.answer_session(app)
    assert second is not first and second.question is first.question
    assert (first.state, second.state) == ({"answer": "ab"}, {"answer": "cd"})
    kept = first
    course_answer_runtime.set_session(app, kept)           # what Back does with the session a page was left with
    assert course_answer_runtime.answer_session(app) is kept


def test_the_question_an_answer_control_belongs_to():
    from support import course_support as _cs
    question, guide = {"id": "q1"}, {"id": "g1"}
    app = SimpleNamespace()
    _cs.set_guide_question(app, guide)
    course_answer_runtime.assign(app, question=question)
    assert course_answer_runtime.shown_question(app) is question
    assert course_answer_runtime.shown_question(app, guided=True) is guide
    assert course_answer_runtime.shown_question(SimpleNamespace(), guided=True) is None
    assert course_answer_runtime.shown_question(SimpleNamespace()) is None


def line_app(stores, log):
    """An object with what opening a question reads of the app: the two stores and the two line entries."""
    store, learning = stores
    return SimpleNamespace(
        store=store, learning_store=learning, _learning_input="an old field",
        continue_added_learning=lambda: log.append(("continue_added_learning", course_answer_runtime.answer_session(app_holder[0]).question["id"])),
        show_learning_feedback=lambda result: log.append(("show_learning_feedback", result["outcome"])))


app_holder = [None]


def test_opening_a_question_assigns_the_session_before_the_interrupted_skip_is_finished(stores):
    _, due = head(stores)
    store, learning = stores
    learning.submit("q1", "", correct=None, outcome="cancelled")
    current = learning.current(KINDS, now=due)
    log = []
    app = app_holder[0] = line_app(stores, log)
    original = learning.finalize

    def finalize(question_id, **kwargs):
        session = course_answer_runtime.answer_session(app)
        log.append(("finalize", question_id, kwargs, session.question["id"], session.state, app._learning_input))
        return original(question_id, **kwargs)
    learning.finalize = finalize
    assert course_answer_runtime.open_question(app, current) is False
    assert log == [("finalize", "q1", {"rating": None}, "q1", {}, None), ("continue_added_learning", "q1")]


def test_opening_an_answered_question_shows_its_result_and_a_fresh_one_is_left_to_the_page(stores):
    _, due = head(stores)
    store, learning = stores
    log = []
    app = app_holder[0] = line_app(stores, log)
    fresh = learning.current(KINDS, now=due)
    assert course_answer_runtime.open_question(app, fresh) is True and log == []
    session = course_answer_runtime.answer_session(app)
    assert (session.question["id"], session.state, session.answer, session.parts, session.audio_ok) == (
        "q1", {}, "", [], False)
    assert app._learning_input is None
    learning.submit("q1", RIGHT, True, assisted=False, outcome="correct", presentation={
        "prompt_furigana_visible": False, "prompt_accent_visible": False, "audio_used": False})
    assert course_answer_runtime.open_question(app, learning.current(KINDS, now=due)) is False
    assert log == [("show_learning_feedback", "correct")]


def test_an_aid_saves_then_assigns_and_the_pitch_editors_draft_is_saved_then_kept(stores):
    current, _ = head(stores)
    log = []
    app = app_holder[0] = line_app(stores, log)
    course_answer_runtime.open_question(app, current)
    state = course_answer_runtime.answer_session(app).state
    writes = record(stores[1], *WRITES)
    course_answer_runtime.assist(app)
    assert writes == [("save_draft", ("q1", {"assisted": True}), {})]
    assert course_answer_runtime.answer_session(app).state is state and state == {"assisted": True}
    editor = {"cells": [1], "assisted": True}
    course_answer_runtime.keep_draft(app, "q1", editor)
    assert writes[-1] == ("save_draft", ("q1", editor), {})
    assert course_answer_runtime.answer_session(app).state is editor
    course_answer_runtime.audio_played(app, current["question"])
    assert course_answer_runtime.answer_session(app).audio_ok is True and editor["audio_ok"] is True


# --- the submit ---------------------------------------------------------------------------------------------------

PLAIN = {"prompt_furigana_visible": False, "prompt_accent_visible": False, "audio_used": False}


def opened(stores, *, enabled_kinds=None, **question_fields):
    """The service, its noted errors and the session of a fresh synthetic question."""
    current, due = head(stores, **question_fields)
    service, noted = answering(stores, enabled_kinds=enabled_kinds)
    session = service.settle_open(service.begin(AnswerSession(), current), current).session
    return service, noted, session, due


@pytest.mark.parametrize("fields", [dict(kind="vocab_audio_word"), dict(kind="grammar_audio_meaning", audio_text="　"),
                                    dict(requires_audio=True, audio_text=None), dict(audio_only=True, audio_text="")])
def test_missing_listening_audio_blocks_grading_even_with_stale_heard_flag(stores, fields):
    from kanamemory.retention_session import DiagnosticStore

    service, _, session, _ = opened(stores)
    question = {**session.question, **fields}
    broken = replace(session, question=question, audio_ok=True)
    writes = record(stores[1], *WRITES)
    assert service.grade(broken, RIGHT, revealed=False) == Refused("题目缺少录音，无法评分。")
    assert service.grade(broken, "", revealed=True) == Refused("题目缺少录音，无法评分。")
    assert not DiagnosticStore.presentable(None, {"question": question})
    assert not writes


def test_a_submit_is_refused_before_anything_is_judged_or_written(stores, monkeypatch):
    service, _, session, _ = opened(stores, audio_text="今、本を読んでいます。")
    writes = record(stores[1], *WRITES)
    judged = []
    monkeypatch.setattr(answer_module, "grade_learning_answer",
                        lambda question, answer: judged.append(answer) or {"status": "correct"})
    assert service.grade(session, RIGHT, revealed=False) == Refused("请先成功播放题目。")
    heard = replace(session, audio_ok=True)
    assert service.grade(heard, "   ", revealed=False) == Refused("请先作答。")
    assert judged == [] and writes == []
    assert service.grade(heard, RIGHT, revealed=False) == Graded({"status": "correct"}, "correct")
    # The learner asked for the answer: neither refusal applies; a question never heard is a device failure.
    assert service.grade(heard, "", revealed=True) == Graded({"status": "correct"}, "revealed")
    assert service.grade(session, "", revealed=True) == Graded({"status": "correct"}, "device_failure")
    assert writes == []


def test_an_unfinished_pitch_answer_is_refused_with_the_judges_words(stores, monkeypatch):
    service, _, session, _ = opened(stores)
    monkeypatch.setattr(answer_module, "is_pitch_question", lambda question: True)
    verdicts = iter([{"status": "empty", "message": "请完成这道题再检查。"}, {"status": "invalid"},
                     {"status": "invalid", "message": "无法读取"}])
    monkeypatch.setattr(answer_module, "grade_learning_answer", lambda question, answer: next(verdicts))
    assert service.grade(session, "x", revealed=False) == Refused("请完成这道题再检查。")
    assert service.grade(session, "x", revealed=False) == Refused("请完成作答。")
    assert service.grade(session, "x", revealed=True) == Graded({"status": "invalid", "message": "无法读取"}, "revealed")


def test_the_real_judge_calls_a_right_choice_correct(stores):
    service, _, session, _ = opened(stores)
    graded = service.grade(session, RIGHT, revealed=False)
    assert isinstance(graded, Graded) and graded.outcome == "correct" and graded.result["status"] == "correct"
    assert service.grade(session, WRONG, revealed=False).outcome == service.grade(session, WRONG, revealed=False).result["status"]


@pytest.mark.parametrize("outcome, status, correct", [
    ("correct", "correct", True), ("incorrect", "incorrect", False), ("unresolved", "unresolved", None),
    ("revealed", "correct", True), ("revealed", "incorrect", False), ("device_failure", "correct", None)])
def test_the_record_of_an_answer(stores, monkeypatch, outcome, status, correct):
    service, _, session, _ = opened(stores)
    session.state["assisted"] = outcome == "revealed"
    plans = []
    monkeypatch.setattr(answer_module, "answering_prompt_support", lambda question, preferences, known: plans.append(
        (question, preferences, known)) or {"furigana_visible": True, "accent_visible": False})
    writes = record(stores[1], *WRITES)
    recorded = service.record(session, RIGHT, Graded({"status": status}, outcome))
    assert isinstance(recorded, Recorded) and recorded.result["outcome"] == outcome
    assert len(writes) == 1 and writes[0][0] == "submit" and writes[0][1] == ("q1", RIGHT, correct)
    kwargs = dict(writes[0][2])
    duration_ms = kwargs.pop("duration_ms")
    assert type(duration_ms) is int and duration_ms >= 0
    assert kwargs == {
        "assisted": outcome == "revealed", "outcome": outcome,
        "presentation": {"prompt_furigana_visible": True, "prompt_accent_visible": False, "audio_used": False}}
    assert plans == [(session.question, service.prompt_preferences(), None)]


def test_the_record_uses_the_plan_of_the_prompt_that_was_drawn_for_this_very_question(stores, monkeypatch):
    service, _, session, _ = opened(stores, qid="q1")
    asked = []
    monkeypatch.setattr(answer_module, "answering_prompt_support", lambda question, preferences, known: asked.append(known) or {
        "furigana_visible": False, "accent_visible": True})
    known = {"word:known"}
    drawn = replace(session, prompt_known=(session.question, known), audio_ok=True)
    stores[1].submit = lambda *args, **kwargs: {"args": args, "kwargs": kwargs}
    recorded = service.record(drawn, 12, Graded({"status": "correct"}, "correct"))
    assert asked == [known]
    assert recorded.result["args"] == ("q1", "12", True)             # the answer is recorded as text
    assert recorded.result["kwargs"]["presentation"] == {
        "prompt_furigana_visible": False, "prompt_accent_visible": True, "audio_used": True}
    other = replace(session, prompt_known=(dict(session.question), known))      # an equal question, another object
    service.record(other, RIGHT, Graded({"status": "correct"}, "correct"))
    assert asked == [known, None]


def test_a_question_handed_out_early_is_recorded_with_its_permit(stores):
    current, _ = head(stores)
    store, learning = stores
    asked = []
    service = CourseAnswering(learning, store, fair_new=lambda: False,
                              early_submit=lambda question_id: asked.append(question_id) or {"early": True},
                              record_error=lambda *args: None)
    session = service.settle_open(service.begin(AnswerSession(), current), current).session
    seen = {}
    learning.submit = lambda *args, **kwargs: seen.update(kwargs) or {"outcome": "correct"}
    service.record(session, RIGHT, Graded({"status": "correct"}, "correct"))
    assert asked == ["q1"] and seen["early"] is True


def test_a_locked_database_records_nothing_and_any_other_error_is_raised(stores):
    service, noted, session, _ = opened(stores)
    locked = sqlite3.OperationalError("database is locked")

    def submit(*args, **kwargs):
        raise locked
    stores[1].submit = submit
    assert service.record(session, RIGHT, Graded({"status": "correct"}, "correct")) == Busy()
    assert noted == [("learning_submit", "save", locked)]
    assert stores[1].get_question("q1")["result"] is None

    def broken(*args, **kwargs):
        raise ValueError("another failure")
    stores[1].submit = broken
    with pytest.raises(ValueError):
        service.record(session, RIGHT, Graded({"status": "correct"}, "correct"))
    assert len(noted) == 1


# --- the result and the rating ---------------------------------------------------------------------------------------

def answered(stores, answer=RIGHT, *, enabled_kinds=None, **question_fields):
    service, noted, session, due = opened(stores, enabled_kinds=enabled_kinds, **question_fields)
    recorded = service.record(session, answer, service.grade(session, answer, revealed=False))
    return service, noted, session, recorded.result, due


def test_reordered_sentence_feedback_names_the_end_block_without_grading_a_word(stores):
    from kanamemory.word_blocks import SENTENCE_END_ERROR
    service, _ = answering(stores)
    learning = stores[1]
    learning.enroll(item(CID, abilities=["application"]), now=START)
    due = ready(learning, CID)
    q = question(CID, kind="grammar_reorder", ability="application", prompt="私は ＿＿ ＿＿", input_mode="reorder",
                 choices=["本を", "読みます。", "私は"], answer="私は本を読みます。",
                 practice=dict(schema_version=1, scaffold="cued", reviewed=True, task_family="sentence_reconstruction"))
    learning.append_questions(q, now=due)
    session = AnswerSession(question=learning.get_question(q["id"]), state={})
    result = learning.submit(q["id"], "読みます。本を", None, outcome="unresolved", now=due)
    before = record(stores[1], *WRITES)
    for outcome, value in (("unresolved", None), ("incorrect", False)):
        shown = dict(result, outcome=outcome, correct=value, answered_text="読みます。本を")
        if outcome == "incorrect":
            shown.pop("unresolved_reason", None)
        _, page = service.feedback(session, shown)
        assert page.structure_error == SENTENCE_END_ERROR
        assert page.order_recall.prefix == "私は"
        assert page.order_recall.pieces == ("本を", "読みます。")
        assert page.order_recall.examples == ("私は本を読みます。",)
        assert bool(page.practice_hint) == (outcome == "incorrect")
        assert "把带句号「。」的词块放在最后。" in (page.practice_hint or page.unresolved)
        assert page.result == shown and not page.ratings
        for patch in (dict(assisted=True), dict(revealed=True), dict(answered_text="本を読みます。"),
                      dict(unresolved_reason="retired_ambiguous"), dict(initial_diagnostic=True)):
            _, other = service.feedback(session, dict(shown, **patch))
            assert not other.structure_error and "带句号" not in (other.practice_hint or other.unresolved or "")
    assert not before


def test_saved_correct_order_can_try_a_reviewed_different_start_without_another_grade(stores):
    service, _ = answering(stores)
    learning = stores[1]
    learning.enroll(item(CID, abilities=["application"]), now=START)
    due = ready(learning, CID)
    q = question(CID, kind="grammar_reorder", ability="application", prompt="私は ＿＿ ＿＿ ＿＿",
                 input_mode="reorder", choices=["本を", "よく", "読みます。", "私は"], answer="私はよく本を読みます。",
                 accepted_answers=["私は本をよく読みます。", "よく私は本を読みます。", "別の文です。"],
                 practice=dict(schema_version=1, scaffold="cued", reviewed=True, task_family="sentence_reconstruction"))
    learning.append_questions(q, now=due)
    session = AnswerSession(question=learning.get_question(q["id"]), state={})
    result = learning.submit(q["id"], "よく本を読みます。", True, now=due)
    before = record(learning, *WRITES)
    _, page = service.feedback(session, result)
    assert page.order_recall.other_starts == ("よく私は本を読みます。",)
    assert page.order_recall.full_bank == tuple(q["choices"])
    assert len(page.ratings) == 4 and not before


def test_reorder_rehearsal_requires_a_closed_reviewed_bank_and_complete_examples():
    from kanamemory.course_line.gap_feedback import order_recall

    q = question(CID, kind="grammar_reorder", ability="application", prompt="私は ＿＿ ＿＿ ＿＿",
                 input_mode="reorder", choices=["本を", "よく", "読みます。", "私は"], answer="私はよく本を読みます。",
                 accepted_answers=["私は本をよく読みます。", "よく私は本を読みます。", "別の文です。"],
                 practice=dict(schema_version=1, scaffold="cued", reviewed=True, task_family="sentence_reconstruction"))
    result = dict(outcome="revealed", revealed=True, correct=False)
    check = order_recall(q, result, None)
    assert check.prefix == "私は" and check.examples == (q["answer"], q["accepted_answers"][0])
    assert check.other_starts == ("よく私は本を読みます。",)
    right = dict(outcome="correct", correct=True)
    assert not order_recall(dict(q, accepted_answers=q["accepted_answers"][:1]), right, None)
    assert not order_recall(q, dict(right, assisted=True), None)
    assert not order_recall(q, dict(right, revealed=True), None)
    assert not order_recall(dict(q, accepted_answers=["よく私も本を読みます。"]), right, None)
    for changes in (dict(practice={}), dict(guided=True), dict(prompt_visible=False), dict(audio_text="音"),
                    dict(choices=["私は", "読みます。", "よく", "よく"]), dict(answer="私は読みます。"),
                    dict(choices=q["choices"] + ["余計"]), dict(prompt="組み立て")):
        assert not order_recall({**q, **changes}, result, None)
    for invalid in (dict(initial_diagnostic=True), dict(outcome="unresolved"), dict(outcome="correct"),
                    dict(outcome="incorrect", assisted=True)):
        assert not order_recall(q, {**result, **invalid}, None)


def test_distinct_cloze_completion_needs_a_public_independent_correct_attempt():
    from kanamemory.course_line.gap_feedback import accepted_gap

    q = dict(family="grammar", kind="grammar_cloze", input_mode="text", prompt="忙しく（　）、来ます。",
             answer="ても", accepted_answers=["ても", "たって"])
    result = dict(correct=True, outcome="correct", answered_text="たって")
    assert accepted_gap(q, result) == "たって"
    for override in (dict(assisted=True), dict(revealed=True), dict(hint_used=True), dict(day0_practice=True),
                     dict(presentation={"translation_opened": True}), dict(initial_diagnostic=True),
                     dict(outcome="unresolved", correct=None), dict(outcome="incorrect", correct=False),
                     dict(outcome="revealed"), dict(correct=None), dict(answered_text=""), dict(answered_text=None)):
        assert accepted_gap(q, {**result, **override}) is None
    assert accepted_gap(q, dict(correct=True, outcome="correct", answer="たって")) is None
    for override in (dict(kind="grammar_transform"), dict(kind="vocab_usage"), dict(kind="grammar_reorder"),
                     dict(input_mode="choice"), dict(input_mode="multi_cloze"), dict(domain="pronunciation"),
                     dict(prompt_visible=False), dict(guided=True), dict(requires_audio=True), dict(ai_generated=True)):
        assert accepted_gap({**q, **override}, result) is None


@pytest.mark.parametrize(("sample", "entered"), [
    ("ても", "ても"), ("ても", " て も！"), ("ても", "「テモ」"), ("ても", "ﾃﾓ"),
    ("三回", "３回"), ("食べる", "たべる"), ("学校へ行く", "がっこうへ行く"),
    ("をつうじて", "を通じて"), ("がっこうへいく", "学校へ行く"),
])
def test_notation_alone_adds_no_cloze_comparison(sample, entered, monkeypatch):
    from kanamemory import answer_furigana
    from kanamemory.course_line.gap_feedback import accepted_gap

    form = {"answer_reading": "がっこうへいく", "answer_display": sample} if sample == "学校へ行く" else {}
    monkeypatch.setattr(answer_furigana, "lookup_answer_form", lambda q: form)
    q = dict(family="grammar", kind="grammar_cloze", input_mode="text", answer=sample,
             accepted_answers=[sample, entered])
    assert accepted_gap(q, dict(correct=True, outcome="correct", answered_text=entered)) is None


def test_kana_reference_does_not_hide_a_different_ending_or_a_known_distinct_reading(monkeypatch):
    from kanamemory import answer_furigana
    from kanamemory.course_line.gap_feedback import accepted_gap

    monkeypatch.setattr(answer_furigana, "annotation_spans",
                        lambda q, text: [(0, 2, "たぶん")] if text == "多分" else [])
    for sample, entered in [("をつうじて", "を通して"), ("おそらく", "多分")]:
        q = dict(family="grammar", kind="grammar_cloze", input_mode="text", answer=sample)
        assert accepted_gap(q, dict(correct=True, outcome="correct", answered_text=entered)) == entered


def test_accepted_order_keeps_the_cued_prefix_and_the_frozen_verdict(stores):
    from kanamemory.course_line.gap_feedback import accepted_order

    service, _ = answering(stores)
    learning = stores[1]
    learning.enroll(item(CID, abilities=["application"]), now=START)
    due = ready(learning, CID)
    q = question(CID, kind="grammar_reorder", ability="application", prompt="わたしは ＿＿ ＿＿ ＿＿",
                 input_mode="reorder", choices=["わたしは", "よく", "ははと", "はなします。"],
                 answer="わたしはははとよくはなします。", accepted_answers=["わたしはよくははとはなします。"])
    learning.append_questions(q, now=due)
    session = AnswerSession(question=learning.get_question(q["id"]), state={})
    result = learning.submit(q["id"], "よくははとはなします。", True, now=due)
    before = record(learning, *WRITES)
    _, page = service.feedback(session, result)
    assert page.accepted_order == "わたしはよくははとはなします。"
    assert page.entered_shown is None and page.answer_text == q["answer"] and len(page.ratings) == 4
    assert accepted_order(q, dict(result, answered_text=page.accepted_order)) == page.accepted_order
    for override in (dict(assisted=True), dict(outcome="unresolved"), dict(correct=False), dict(revealed=True)):
        assert not accepted_order(q, {**result, **override})
    assert not accepted_order(dict(q, prompt_visible=False), result)
    correction = dict(q, kind="targeted_correction", input_mode="text", answer="私は昨日読みました")
    for entered in ("読みました", "私は昨日、読みました。", "わたしはきのうよみました", "昨日、私は読みます"):
        assert not accepted_order(correction, dict(result, answered_text=entered))
    assert accepted_order(correction, dict(result, answered_text="昨日、私は読みました。")) == "昨日、私は読みました。"
    assert not before


def test_the_result_of_a_right_answer_offers_the_four_ratings(stores):
    service, _, session, result, _ = answered(stores)
    reads = record(stores[1], "get_item", *WRITES)
    shown, page = service.feedback(session, result)
    assert reads == [("get_item", (CID,), {})]                         # the lesson is read once; nothing is written
    assert shown is not session and shown.feedback_view == ("q1", result) and shown.feedback_view[1] is not result
    assert session.feedback_view == (None, {})
    assert (page.page, page.title, page.question, page.result) == ("learning_feedback", "作答结果", session.question, result)
    assert (page.answer_kind, page.answer_text, page.entered) == ("label", RIGHT, RIGHT)
    assert (page.structure_error, page.needs_teaching, page.entered_shown, page.diagnosis,
            page.known_wrong, page.option_notes, page.unresolved, page.reduced) == (
        None, None, None, None, None, None, None, False)
    assert page.explanation == "说明" and page.save is None
    assert [(button.caption, button.action.rating, button.action.question_id) for button in page.ratings] == [
        ("再学一次", "again", "q1"), ("有些困难", "hard", "q1"), ("记住了", "good", "q1"), ("很轻松", "easy", "q1")]
    assert all(button.action.kind is AnswerActionKind.RATE for button in page.ratings)
    assert (page.tutor.caption, page.tutor.action) == ("问 AI", AnswerAction(AnswerActionKind.TUTOR, question_id="q1"))
    assert (page.detail.caption, page.detail.action) == ("详细", AnswerAction(AnswerActionKind.DETAIL))


def test_the_result_carries_option_notes_and_known_wrong_note(stores, monkeypatch):
    from kanamemory.answer_policy import source
    monkeypatch.setattr(source, "known_wrong_feedback", lambda q, entered: "常见误选")
    service, _, session, result, _ = answered(stores, WRONG, strict=True,
                                              option_notes={WRONG: "对应完成态。"})
    _, page = service.feedback(session, result)
    assert page.known_wrong == "常见误选"
    assert page.option_notes == "「已经结束」（所选）：对应完成态。"


def test_feedback_model_preserves_target_highlights_dedups_dialogue_and_passes_unresolved_reason(stores, monkeypatch):
    from kanamemory import result_readings as rr
    from kanamemory.assessment_policy import UNRESOLVED_REASON_MESSAGES
    # 1. Focused grammar_meaning echoed in explanation line 0 gets explanation_highlights and no duplicate asked.
    prompt = "今、本を読んでいます。"
    monkeypatch.setattr(rr, "stimulus", lambda q: prompt if q.get("prompt") == prompt else rr.stimulus(q))
    practice = {
        "schema_version": 1, "task_family": "grammar_in_context", "context_id": "ctx:1",
        "scaffold": "recognition", "target_spans": [{"start": 4, "end": 10, "quote": "読んでいます"}],
        "background_ids": [], "reviewed": True,
    }
    service, _, session, result, _ = answered(
        stores, RIGHT, prompt=prompt, practice=practice,
        feedback="今、本を読んでいます。\n现在正在读书。\nている表示正在进行。",
    )
    _, page = service.feedback(session, result)
    assert page.asked is None and page.asked_highlights == ()
    assert len(page.explanation_highlights) == 1
    assert "読" in page.explanation_highlights[0]["quote"] and page.explanation_highlights[0]["quote"].endswith("でいます")

    # 2. Dialogue echo differing only by newline vs fullwidth space is suppressed in asked.
    dialogue_prompt = "A：学生ですか。\nB：はい、学生です。"
    monkeypatch.setattr(rr, "stimulus", lambda q: dialogue_prompt)
    _, page_dup = service.feedback(
        replace(session, question={**session.question, "prompt": dialogue_prompt,
                                   "feedback": "A：学生ですか。\u3000B：はい、学生です。\nA：是学生吗？"}),
        result,
    )
    assert page_dup.asked is None

    # 3. Concrete alternative_reading unresolved_reason passes through to page.unresolved.
    _, page_unres = service.feedback(
        session, {**result, "correct": None, "outcome": "unresolved", "unresolved_reason": "alternative_reading"},
    )
    assert page_unres.unresolved == UNRESOLVED_REASON_MESSAGES["alternative_reading"]


def test_probe_first_reduced_result_shows_plain_answer_and_note_but_omits_explanation(stores, monkeypatch):
    service, _, session, result, _ = answered(stores, RIGHT, enabled_kinds=lambda: list(KINDS),
                                              option_notes={RIGHT: "不会显示"})
    asked = []
    monkeypatch.setattr(stores[1], "probe_result_reduced",
                        lambda qid, enabled_kinds=None: asked.append((qid, enabled_kinds)) or True)
    shown, page = service.feedback(session, result)
    assert asked == [("q1", list(KINDS))]
    assert page.reduced is True
    assert page.answer_text == RIGHT and page.reduced_note == "还有待测项，暂不展开讲解。"
    assert (page.explanation, page.option_notes, page.known_wrong, page.save) == (None, None, None, None)
    assert len(page.ratings) == 4 and shown.feedback_view == ("q1", result)


def test_the_result_of_an_answer_that_does_not_count_offers_only_save(stores):
    service, _, session, result, _ = answered(stores, WRONG)
    _, page = service.feedback(session, result)
    assert page.ratings is None
    assert (page.save.caption, page.save.action) == (
        "保存并继续", AnswerAction(AnswerActionKind.RATE, rating="again", question_id="q1"))
    assert page.entered_shown == WRONG and page.entered == WRONG
    assert (page.unresolved is not None) == (result["outcome"] in {"unresolved", "device_failure", "invalid"})


@pytest.mark.parametrize("values, assisted, expected", [
    (["は", "へ"], False, None),
    (["は", "に"], False, "你的填法也正确。这里展示的是另一种填法。"),
    (["は", "に"], True, None),
    (["を", "に"], False, "核对第 1 空。第 2 空可以保留你的选择。"),
    (["を", "へ"], False, "第 1 空是本题要练的空。先对照示范核对这里的用法。"),
    (["は", "で"], False, "目标空已填对。对照示范，看看第 2 空在句中的用法。"),
    (["を", "で"], False, "先核对第 1 空，再看第 2 空。"),
    (["は", "で"], True, None),
])
def test_course_multi_gap_feedback_uses_frozen_slots(cloze_case, values, assisted, expected):
    from kanamemory.multi_cloze import encode_answer
    case = cloze_case
    frozen = enqueue(case)
    service, _ = answering((case.store, case.learning))
    session = AnswerSession(question=frozen, state={})
    answer = encode_answer(values)
    before = scheduling_state(case.learning)
    result = case.learning.submit(frozen["id"], answer, False, assisted=assisted, now=case.when)
    writes = record(case.learning, *WRITES)

    _, page = service.feedback(session, result)
    assert page.practice_hint == expected
    checks = page.substitution_checks
    missed = [] if assisted else [i for i, value in enumerate(values, 1) if value in ("を", "で")]
    assert [c.title for c in checks] == [f"选第 {i} 空" for i in missed]
    if missed:
        assert checks[-1].solution == ("私は学校に行きます。" if values[1] == "に" else "私は学校へ行きます。")
        assert all(c.focus == "多空" and c.sentence.count("（　）") == 1 for c in checks)
        for index, c in zip(missed, checks):
            assert set(c.options) == {values[index-1], c.answer}
        if len(missed) == 2:
            assert checks[0].sentence == "私（　）学校（…）行きます。"
            assert checks[1].sentence == "私は学校（　）行きます。"
    assert case.learning.get_question(frozen["id"])["result"] == result
    assert scheduling_state(case.learning) == before and writes == []

    legacy = {key: value for key, value in result.items() if key != "slot_results"}
    _, legacy_page = service.feedback(session, legacy)
    assert legacy_page.practice_hint is None
    assert not legacy_page.substitution_checks


def test_multi_gap_recheck_never_labels_an_unverified_combination_as_a_mistake():
    from support.multi_cloze_support import question
    from kanamemory.course_line.gap_feedback import multi_gap_checks
    from kanamemory.multi_cloze import encode_answer, grade_answer
    q = question()
    q["multi_cloze"]["accepted_combinations"][1] = ["も", "に"]

    def judged(values):
        text = encode_answer(values)
        grade = grade_answer(q, text)
        return dict(grade, answered_text=text, outcome=grade["status"])

    assert not multi_gap_checks(q, judged(["は", "に"]))
    assert not multi_gap_checks(q, judged(["も", "に"]))
    answer = judged(["を", "に"])
    check, = multi_gap_checks(q, answer)
    assert check.answer == "も" and check.solution == "私も学校に行きます。"
    assert set(check.options) == {"も", "を"}
    for flag in ("initial_diagnostic", "assisted", "revealed"):
        assert not multi_gap_checks(q, dict(answer, **{flag: True}))
    assert not multi_gap_checks(q, dict(answer, presentation=dict(translation_opened=True)))
    assert not multi_gap_checks(dict(q, prompt_visible=False), answer)
    answer["slot_results"][0]["answered_text"] = "も"
    assert not multi_gap_checks(q, answer)


@pytest.mark.parametrize(("entered", "expected"), [
    ("かったです", "空后已有「です」"), ("大きかった", "空前的词干"),
    ("おおきかったです", "空前的词干和空后的句尾"), ("昨日は大きかったです。", "你写了整句"),
    ("おかったです", None), ("かったら", None), ("小さかった", None), ("かった", None),
])
def test_scope_feedback_requires_both_exact_answer_and_supplied_material(monkeypatch, entered, expected):
    from kanamemory import question_readings
    from kanamemory.course_line.gap_feedback import scope_feedback

    q = dict(kind="grammar_cloze", input_mode="text", prompt="昨日は大き（　）です。",
             task="用假名补全句子。", answer="かった")
    monkeypatch.setattr(question_readings, "prompt_readings", lambda q, ids: [(3, 4, "おお")])
    result = dict(answered_text=entered, outcome="incorrect", correct=False)
    hint = scope_feedback(q, result)
    if expected is None:
        assert hint is None
    else:
        assert hint.startswith(expected)
    assert scope_feedback(q, dict(result, correct=True)) is None
    assert scope_feedback(dict(q, audio_text="こえ"), result) is None
    assert scope_feedback(dict(q, prompt="昨日は（　）（　）です。"), result) is None


@pytest.mark.parametrize(("entered", "answer", "other", "hint"), [
    ("買て", "買って", "かって", "小「っ」"),
    ("かて", "買って", "かって", "て → って"),
    ("買うて", "買って", "かって", "うて → って"),
    ("待つて", "待って", "まって", "小「っ」"),
    ("聞って", "聞いて", "きいて", "って → いて"),
    ("よんて", "読んで", "よんで", "浊音「で」"),
    ("飲みて", "飲んで", "のんで", "みて → んで"),
    ("買って", "買って", "かって", None),
    ("かて", "買って", None, None),
    ("買て", "買って", "買て", None),
    ("買ってください", "買って", "かって", None),
    ("本を買て", "買って", "かって", None),
    ("売て", "買って", "かって", None),
    ("かって", "かいて", "かって", None),
    ("いって", "いって", "いて", None),
])
def test_te_form_contrast_is_only_an_exact_local_edit(entered, answer, other, hint):
    from kanamemory.course_line.gap_feedback import scope_feedback

    original = {"買って": "買う", "待って": "待つ", "聞いて": "聞く", "読んで": "読む",
                "飲んで": "飲む", "かいて": "かく", "いって": "いく"}[answer]
    question = dict(kind="grammar_transform", input_mode="text", prompt=f"ここで{original}。",
                    task=f"把「{original}」改成て形，只写动词。", answer=answer, accepted_answers=[other] if other else [])
    result = dict(answered_text=entered, outcome="incorrect", correct=False)
    gap = dict(question, kind="grammar_cloze", prompt="駅で（　）ください。", task="用假名补全句子。",
               target_id="grammar:te_form:demo")
    gap_transform = dict(question, prompt="駅で（　）、家に帰りました。", task=f"补全句子：动词（{original}→て形）")
    for q in (question, gap, gap_transform):
        actual = scope_feedback(q, result)
        if hint is None:
            assert actual is None
        else:
            assert actual and hint in actual, (q, actual)
        assert scope_feedback(q, dict(result, outcome="unresolved")) is None
        assert scope_feedback(q, dict(result, correct=True)) is None
        assert scope_feedback(dict(q, input_mode="choice"), result) is None
        assert scope_feedback(dict(q, requires_audio=True), result) is None
        assert scope_feedback(dict(q, task="改成过去形，只写动词。", target_id="grammar:verb:past"), result) is None
    assert scope_feedback(dict(gap, target_id="grammar:verb:past"), result) is None
    assert scope_feedback(dict(question, task="用て形改写整句。"), result) is None
    assert scope_feedback(dict(gap, prompt="（　）と（　）"), result) is None


def test_marked_te_form_keeps_the_source_verb_through_retry_without_the_answer():
    from kanamemory.course_line.gap_feedback import recall_prompt, scope_feedback
    from kanamemory.question_instruction_ui import instruction_view
    from kanamemory.question_presentation import local_transform_cue

    span = dict(start=3, end=5, quote="見る")
    practice = dict(schema_version=1, task_family="grammar_transform", context_id="context:test",
                    reviewed=True, background_ids=[], scaffold="retrieval", target_spans=[span])
    q = dict(kind="grammar_transform", target_id="grammar:te_form:ichidan_irregular", input_mode="text",
             prompt="地図を見る道を探します。", task="て形；只写标出的动词。", practice=practice,
             answer="見て", accepted_answers=["見て", "みて"])
    public = "只写动词 · 「見る」的て形"
    assert instruction_view(q)[0] == public
    assert recall_prompt(q) == (public, q["prompt"])
    assert recall_prompt(dict(q, answer="別", accepted_answers=[])) == recall_prompt(q)
    for text, contrast in (("見って", "って → て"), ("見るて", "るて → て"), ("みって", "って → て"),
                           ("見いて", None), ("見て", None), ("食べって", None)):
        result = dict(outcome="incorrect", correct=False, answered_text=text)
        actual = scope_feedback(q, result)
        if contrast:
            assert actual and contrast in actual
        else:
            assert actual is None
    for changed in (dict(prompt="地図を見る道を見る。"), dict(prompt="地図を読む道を探します。"),
                    dict(practice=None), dict(practice=dict(practice, reviewed=False)),
                    dict(practice=dict(practice, task_family="vocab_reading")),
                    dict(practice=dict(practice, target_spans=[span, dict(start=5, end=6, quote="道")])),
                    dict(input_mode="choice"), dict(requires_audio=True), dict(prompt_visible=False)):
        altered = dict(q, **changed)
        assert local_transform_cue(altered) is None
        assert recall_prompt(altered) is None


@pytest.mark.parametrize(("entered", "hint"), [
    ("買う", "原来的形式"), ("かうます", "直接加了"), ("買うます", "直接加了"),
    ("かう", "原来的形式"), ("かいます", None), ("かえます", None), ("買いました", None),
    ("店でパンを買います。", "整句"), ("店でパンを買うます。", None),
])
def test_transform_ending_contrast_needs_a_literal_edit(monkeypatch, entered, hint):
    from kanamemory import question_readings
    from kanamemory.course_line.gap_feedback import scope_feedback

    q = dict(kind="grammar_transform", input_mode="text", prompt="店でパンを買う。", answer="買います",
             task="把「買う」改成礼貌非过去形，只写动词。", accepted_answers=["買います", "かいます"])
    result = dict(answered_text=entered, outcome="incorrect", correct=False)
    monkeypatch.setattr(question_readings, "prompt_readings", lambda q, ids: [(5, 6, "か")])
    for task in (q["task"], "礼貌非过去，只写动词。"):
        actual = scope_feedback(dict(q, task=task), result)
        if hint:
            assert hint in actual
            if hint != "整句":
                assert "う → います" in actual
        else:
            assert actual is None
    assert scope_feedback(dict(q, task="请改写整句。"), result) is None
    assert scope_feedback(dict(q, prompt="買うか買う。"), result) is None
    if entered.startswith("か"):
        assert scope_feedback(dict(q, accepted_answers=[]), result) is None
        monkeypatch.setattr(question_readings, "prompt_readings", lambda q, ids: [(0, 1, "か")])
        assert scope_feedback(q, result) is None


def test_ending_contrast_can_use_an_exact_hidden_reading_after_grading(monkeypatch):
    from kanamemory import question_readings
    from kanamemory.course_line.gap_feedback import scope_feedback

    q = dict(kind="grammar_transform", input_mode="text", prompt="店でパンを買う。", answer="買います",
             task="把「買う」改成礼貌非过去形，只写动词。", accepted_answers=["買います", "かいます"])
    result = dict(answered_text="かうます", outcome="incorrect", correct=False)
    fields = {"prompt": (q["prompt"], ((5, 6, "か", 1),))}
    monkeypatch.setattr(question_readings, "question_entry", lambda q: {"fields": fields})
    monkeypatch.setattr(question_readings, "prompt_readings", lambda q, ids: [])
    assert "直接加" in scope_feedback(q, result)
    assert scope_feedback(dict(q, prompt="駅でパンを買う。"), result) is None
    assert scope_feedback(dict(q, accepted_answers=[]), result) is None
    fields["prompt"] = (q["prompt"], ((0, 1, "か", 0),))
    assert scope_feedback(q, result) is None


@pytest.mark.parametrize("report", ["typo", "forgot", "confused", None])
def test_kana_recall_optional_reading_check_keeps_its_report_bound_to_the_miss(stores, monkeypatch, report):
    from datetime import timedelta
    from kanamemory import learning_evidence
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.course_line import reading_recheck
    from kanamemory.reading_reflection import REPORTS

    store, learning = stores
    cid = "word:station:recall"
    lesson = item(cid, family="word", abilities=["reading", "use"], title="駅", reading="えき", meaning="车站")
    learning.enroll(lesson, now=START)
    when = ready(learning, cid)
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda _: True)
    meta = dict(schema_version=1, task_family="kana_reading_recall", context_id="station",
                scaffold="retrieval", target_spans=[dict(start=0, end=2, quote="车站")],
                background_ids=[], reviewed=True)
    q = question(cid, "source", family="word", kind="vocab_recall", ability="use", input_mode="text",
                 task="写出该词的平假名读音（只写平假名）。", prompt="车站", answer="えき", strict=True,
                 choices=[], accepted_answers=["えき"], practice=meta)
    learning.append_questions(q, now=when)
    result = learning.submit("source", "えぎ", False, now=when)
    assert reading_recheck.reason_for(q, result)
    for patch in (dict(assisted=True), dict(error_category="spelling"), dict(reading_correct=True),
                  dict(presentation={"translation_opened": True}), dict(initial_diagnostic=True)):
        assert not reading_recheck.reason_for(q, dict(result, **patch))
    for patch in (dict(guided=True), dict(day0_practice=True), dict(practice={}), dict(prompt_visible=False)):
        assert not reading_recheck.reason_for(dict(q, **patch), result)
    saved = learning.get_question("source")
    session = AnswerSession(question=saved)
    service, _ = answering(stores)
    learning.set_suspended(cid, "reading", True)
    assert not service.feedback(session, result)[1].reading_recheck
    assert not reading_recheck.start(store, learning, "source")
    learning.set_suspended(cid, "reading", False)
    unit = learning.get_unit(cid, "reading")
    assert service.feedback(session, result)[1].reading_recheck
    choice = reading_recheck.start(store, learning, "source", writing=False)
    assert choice and choice.question["input_mode"] == "choice"
    typed = reading_recheck.start(store, learning, "source", writing=True)
    assert typed.question["input_mode"] == "text" and typed.question["prompt"] == "駅"
    assert dict(typed.report_options).keys() == {"typo", "forgot", "confused"}
    checked = reading_recheck.submit(store, learning, typed, "えき", self_report=report, now=when)
    assert checked.correct and checked.self_report == report
    if report == "typo":
        assert checked.original_contrast is None
    else:
        contrast = checked.original_contrast
        assert contrast.prompt == "え（　）" and contrast.answer == "き"
        assert set(contrast.options) == {"き", "ぎ"} and not contrast.segment
        for patch in (dict(guided=True), dict(day0_practice=True), dict(practice={}), dict(prompt_visible=False),
                      dict(result=dict(saved["result"], presentation={"translation_opened": True}))):
            assert reading_recheck._original_contrast(dict(saved, **patch), checked) is None
    assert reading_recheck.start(store, learning, "source") == checked
    from kanamemory.answer_input import COURSE_NON_TYPING
    store.set_setting(COURSE_NON_TYPING, True)
    assert not service.writing_enabled()
    restored_page = service.feedback(session, result)[1]
    assert restored_page.reading_recheck.caption == "查看读音短练"
    assert bool(restored_page.substitution_checks) is (report != "typo")
    assert reading_recheck.start(store, learning, "source", writing=False) == checked
    store.set_setting(COURSE_NON_TYPING, False)
    assert learning.get_question("source") == saved and not learning.history()
    assert learning.get_unit(cid, "reading") == unit
    key = ("source", cid, "v1")
    keys = [key, ("another", cid, "v1"), ("source", cid, "stale"), ("source", "word:other", "v1")]
    assert store.queries.reading_reports(keys, when) == ({key: report} if report else {})
    assert not store.queries.reading_reports(keys, when - timedelta(seconds=1))
    learning.finalize("source", 1, now=when)
    records = ReadOnlyRecordsService(store, learning, None)
    label = "假名回忆待确认"
    expected = () if report == "typo" else ((label, 1),)
    assert records.word_check_counts(now=when) == expected
    if report in ("forgot", "confused"):
        detail = records.course_item_detail(cid, now=when, status_filter=label, browse_ids=(cid,))
        assert REPORTS[report] in detail.progress_lines[0]
    for n in (1, 2):
        when += timedelta(days=90)
        task = question(cid, f"support-{n}", family="word", ability="use", kind="vocab_orthography",
                        prompt="えき", answer="駅", choices=["駅", "川"])
        learning.append_questions(task, now=when)
        learning.submit(task["id"], "駅", True, now=when)
        learning.finalize(task["id"], 3, now=when)
        assert records.word_check_counts(now=when) == expected
    ids = [row["event_id"] for row in learning.practice_history(cid, "use")]
    assert len(ids) == 3 and learning.get_unit(cid, "reading") == unit
    assert bool(store.queries.word_recovery_attempts(cid, "v1", ids)) is (report != "typo")
    assert not reading_recheck.start(store, learning, "source")


def test_recovered_reading_compares_only_the_confirmed_original_miss():
    from kanamemory.course_line.reading_recheck import ReadingRecheck, _original_contrast

    source = dict(kind="vocab_reading_choice", choices=["いもと", "いもうと"], answer="いもうと",
                  result=dict(answered_text="いもと", correct=False, outcome="incorrect"))
    checked = ReadingRecheck("s", "e", "", source, answered="いもうと", correct=True)
    contrast = _original_contrast(source, checked)
    assert contrast.segment and contrast.answer == "もう" and set(contrast.options) == {"も", "もう"}
    assert contrast == replace(checked, answered="いもと", correct=False).contrast
    assert _original_contrast(dict(source, choices=[]), checked) is None
    assert _original_contrast(source, replace(checked, self_report="typo")) is None
    assert _original_contrast(source, replace(checked, correct=False)) is None
    for fields in (dict(outcome="unresolved"), dict(assisted=True), dict(revealed=True),
                   dict(reading_correct=True), dict(error_category="spelling"), dict(correct=True)):
        assert _original_contrast(dict(source, result={**source["result"], **fields}), checked) is None


def test_meaning_recheck_keeps_only_the_actual_confusion_without_recording_a_second_attempt(stores):
    service, _, session, _, _ = answered(stores, WRONG)
    meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning",
                target_spans=[dict(start=3, end=5, quote="くる")])
    q = dict(session.question, kind="vocab_meaning", task="句中「くる」在本课中的意思是？",
             prompt="先生がくる。", practice=meta, choices=["来", "去", "回家", "跑"], answer="来", strict=True)
    wrong = dict(correct=False, outcome="incorrect", answered_text="去")
    reads = record(stores[1], "get_item", *WRITES)

    def show(question=q, **fields):
        return service.feedback(replace(session, question=question), {**wrong, **fields})[1]

    page = show()
    assert reads == [("get_item", (CID,), {})]
    assert page.save and not page.ratings
    check = page.meaning_recheck
    assert check.sentence == "先生がくる。" and check.answer == "来" and set(check.options) == {"来", "去"}
    correct = show(correct=True, outcome="correct", answered_text="来")
    assert set(correct.meaning_recheck.options) == set(q["choices"]) and len(correct.ratings) == 4
    for fields in (dict(initial_diagnostic=True), dict(assisted=True), dict(revealed=True),
                   dict(day0_practice=True), dict(answered_text="来"), dict(answered_text="别的答案"),
                   dict(correct=None, outcome="unresolved")):
        assert show(**fields).meaning_recheck is None
    for change in (dict(strict=False), dict(retired_ambiguous_answers=["回家"]),
                   dict(choices=["来", "来", "去"]), dict(guided=True), dict(practice=dict(meta, reviewed=False)),
                   dict(prompt_visible=False), dict(task=q["task"] + "请注意用法。"), dict(requires_audio=True)):
        assert show({**q, **change}).meaning_recheck is None


def test_reading_after_reorder_requires_an_enabled_independent_success(stores, monkeypatch):
    from kanamemory.course_line import expression_reading
    from kanamemory.course_line.answer_display import LocalChoice

    enabled = ["grammar_meaning", "grammar_reorder"]
    service, _, session, result, _ = answered(stores, enabled_kinds=lambda: enabled)
    check = LocalChoice("选读音", "違います", "ちがいます", ("ちかいます", "ちがいます"), "違います（ちがいます）")
    monkeypatch.setattr(expression_reading, "after_reorder", lambda store, question: check)
    attempt = replace(session, question=dict(session.question, kind="grammar_reorder", input_mode="reorder"))
    # The original choice contract cannot authorise a different question shape.
    assert not service.feedback(attempt, result)[1].expression_reading
    result = dict(answered_text=RIGHT, correct=True, outcome="correct")
    _, page = service.feedback(attempt, result)
    assert page.expression_reading == check and len(page.ratings) == 4
    for fields in (dict(assisted=True), dict(revealed=True), dict(day0_practice=True),
                   dict(initial_diagnostic=True), dict(correct=False, outcome="incorrect")):
        assert not service.feedback(attempt, {**result, **fields})[1].expression_reading
    enabled.remove("grammar_meaning")
    assert not service.feedback(attempt, result)[1].expression_reading


def test_substitution_checks_only_split_reviewed_contrasts(stores, monkeypatch):
    from kanamemory.answer_policy import source
    from kanamemory.course_line.gap_feedback import substitution_checks

    service, _, session, _, _ = answered(stores, WRONG)
    q = dict(session.question, kind="grammar_transform", input_mode="text", choices=[],
             task="把句中的「朝に」换成昨天「昨日」，保持原有的礼貌过去时态，写出改后的完整日语句子（注意助词去留）。",
             prompt="朝ににほんごを読みました。", answer="昨日にほんごを読みました。",
             accepted_answers=["昨日にほんごを読みました。"])
    tense, time, both = "昨日にほんごを読みます。", "昨日ににほんごを読みました。", "昨日ににほんごを読みます。"
    table = dict(known_wrong=[dict(answer=a, feedback="重看原句。") for a in (tense, time, both)])
    monkeypatch.setattr(source, "question_row", lambda question: table)
    result = dict(answered_text=both, outcome="incorrect", correct=False)
    for changes in ({}, dict(assisted=True), dict(revealed=True), dict(outcome="unresolved", correct=None),
                    dict(day0_practice=True), dict(diagnostic_needs_teaching=True)):
        _, page = service.feedback(replace(session, question=q), {**result, **changes})
        if changes:
            assert not page.substitution_checks
            continue
        first, second = page.substitution_checks
        assert first.sentence == "（　）にほんごを読み…" and first.answer == "昨日"
        assert second.sentence == "昨日にほんごを読み（　）。" and second.answer == "ました"
        assert set(first.options) == {"昨日", "昨日に"} and set(second.options) == {"ます", "ました"}
        assert page.substitution_checks == substitution_checks(q, both)
        assert page.known_wrong == "重看原句。"
    assert [c.answer for c in substitution_checks(q, tense)] == ["ました"]
    assert [c.answer for c in substitution_checks(q, time)] == ["昨日"]
    for invalid in (q["answer"], "昨日に", None, "昨日" + both, "昨日\nにほんごを読みます"):
        assert not substitution_checks(q, invalid)
    for changes in (dict(accepted_answers=[q["answer"], time]), dict(known_wrong=[q["answer"]]),
                    dict(prompt_visible=False), dict(requires_audio=True),
                    dict(task="将「朝」替换为「昨日」，改写并输入完整日语句子。")):
        assert not substitution_checks(dict(q, **changes), both)
    table["known_wrong"].pop(0)
    _, page = service.feedback(replace(session, question=q), result)
    assert page.recall_prompt and not page.substitution_checks


def test_specific_error_note_allows_covering_the_answer_without_regrading(stores, monkeypatch):
    from kanamemory.answer_policy import source
    from kanamemory.course_line.gap_feedback import reviewed_error_retry

    service, _, session, _, _ = answered(stores, WRONG)
    q = dict(session.question, kind="grammar_cloze", input_mode="text", choices=[],
             practice=dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="contextual_completion"),
             task="补全句子：不好（“好”的否定）。", prompt="今日の魚は（　）です。", answer="よくない")
    note = "先核对否定形式。"
    monkeypatch.setattr(source, "known_wrong_feedback", lambda question, entered: note)
    result = dict(answered_text="いくない", outcome="incorrect", correct=False)
    before = record(stores[1], *WRITES)
    _, page = service.feedback(replace(session, question=q), result)
    assert page.known_wrong == note and page.recall_prompt == (q["task"], q["prompt"])
    for changes in (dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                    dict(outcome="unresolved", correct=None)):
        _, page = service.feedback(replace(session, question=q), {**result, **changes})
        assert not page.recall_prompt
    for changes in (dict(prompt_visible=False), dict(guided=True), dict(practice=None),
                    dict(prompt="よくない：今日の魚は（　）です。"), dict(personal_rubric=True)):
        assert not reviewed_error_retry({**q, **changes})
    assert not before


@pytest.mark.parametrize("cid,prompt,right,wrong,focus", [
    ("grammar:existence:aru_iru", "入口（　）傘があります。", "に", "で", "助词"),
    ("grammar:particle_ga:object", "料理（　）好きです。", "が", "を", "助词"),
    ("grammar:ability:potential", "日本語が（　）。", "読めます", "読めれます", "可能形"),
    ("grammar:usage:rareru_potential", "今日は（　）。", "食べられない", "食べれない", "可能形"),
    ("grammar:volitional:form", "明日は早く（　）。", "起きよう", "起きろう", "意志形"),
])
def test_wrong_gap_rehearsal_uses_only_reviewed_contrasts(stores, monkeypatch, cid, prompt, right, wrong, focus):
    from kanamemory.answer_policy import source

    service, _ = answering(stores)
    stores[1].enroll(item(cid, abilities=["application"]), now=START)
    due = ready(stores[1], cid)
    q = question(cid, kind="grammar_cloze", input_mode="text", choices=[], family="grammar",
                 ability="application", strict=True, task="补全句子。", prompt=prompt,
                 practice=dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="contextual_completion"),
                 answer=right, accepted_answers=[right])
    stores[1].append_questions(q, now=due)
    session = AnswerSession(question=q, state={})
    policy = dict(known_wrong=[dict(answer=wrong, feedback="再看这个空的用法。")])
    monkeypatch.setattr(source, "question_row", lambda question: policy)
    result = dict(answered_text=wrong, outcome="incorrect", correct=False)
    writes = record(stores[1], *WRITES)
    _, page = service.feedback(session, result)
    check, = page.substitution_checks
    assert check.focus == focus and check.sentence == prompt and check.answer == right
    assert set(check.options) == {right, wrong} and check.solution == prompt.replace("（　）", right)
    for changes in (dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                    dict(presentation={"translation_opened": True}), dict(answered_text="未审核")):
        assert not service.feedback(session, {**result, **changes})[1].substitution_checks
    for changes in (dict(prompt="（　）も（　）。"), dict(guided=True), dict(practice={}), dict(audio_text="音")):
        assert not service.feedback(replace(session, question={**q, **changes}), result)[1].substitution_checks
    policy["accepted"] = [wrong]
    assert not service.feedback(session, result)[1].substitution_checks
    assert not writes


def test_te_ending_local_choice_is_bound_to_an_explicit_wrong_row_and_current_result(stores, monkeypatch):
    from kanamemory.answer_policy import source

    service, _ = answering(stores)
    cid = "grammar:te_form:godan_mu"
    stores[1].enroll(item(cid, abilities=["application"]), now=START)
    due = ready(stores[1], cid)
    q = question(cid, kind="grammar_cloze", input_mode="text", choices=[],
             family="grammar", ability="application", strict=True,
             practice=dict(schema_version=1, reviewed=True, scaffold="retrieval", task_family="contextual_completion"),
             task="补全句子。", prompt="水を（　）ください。", answer="飲んで", accepted_answers=["飲んで"])
    stores[1].append_questions(q, now=due)
    session = AnswerSession(question=stores[1].get_question(q["id"]), state={})
    note = "留意「で」的浊音。"
    policy = dict(known_wrong=[dict(answer="飲んて", feedback=note)])
    monkeypatch.setattr(source, "question_row", lambda question: policy)
    result = dict(answered_text="飲んて", outcome="incorrect", correct=False)
    before = record(stores[1], *WRITES)
    _, page = service.feedback(replace(session, question=q), result)
    check, = page.substitution_checks
    assert check.sentence == "水を飲（　）ください。" and check.solution == "水を飲んでください。"
    assert check.answer == "んで" and set(check.options) == {"んて", "んで"}
    assert page.recall_prompt == (q["task"], q["prompt"])
    for changes in (dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                    dict(presentation={"translation_opened": True}), dict(answered_text="飲みて")):
        _, page = service.feedback(replace(session, question=q), {**result, **changes})
        assert not page.substitution_checks
    policy["accepted"] = ["飲んて"]
    assert not service.feedback(replace(session, question=q), result)[1].substitution_checks
    assert not before


@pytest.mark.parametrize("cid,answer,wrong,gap", [
    ("grammar:verb:ta", "読んだ", "読んた", "読（　）"),
    ("grammar:te_iru:progressive", "読んでいます", "読みています", "読（　）います"),
    ("grammar:request:te_kudasai", "書いてください", "書きてください", "書（　）ください"),
    ("grammar:te_iru:progressive", "読んでいます", "読みていました", None),
    ("grammar:verb:ta", "来た", "くった", None),
    ("grammar:verb:ta", "見た", "見って", None),
    ("grammar:other", "読んだ", "読んた", None),
])
def test_reviewed_ending_choice_keeps_the_stem_and_rest_of_the_answer(monkeypatch, cid, answer, wrong, gap):
    from kanamemory.answer_policy import source
    from kanamemory.course_line.gap_feedback import verb_ending_check

    q = question(cid, kind="grammar_transform", input_mode="text", family="grammar", ability="application",
                 answer=answer, strict=True, accepted_answers=[answer])
    policy = dict(known_wrong=[dict(answer=wrong, feedback="对照词尾。")])
    monkeypatch.setattr(source, "question_row", lambda question: policy)
    checks = verb_ending_check(q, wrong, ("按要求改写", "用原文"))
    if gap:
        check, = checks
        assert check.solution == answer and check.sentence == gap
        assert {gap.replace("（　）", s) for s in check.options} == {answer, wrong}
    else:
        assert not checks


def test_unlisted_form_can_be_recalled_without_treating_it_as_a_mistake(stores, monkeypatch):
    from kanamemory.answer_policy import source

    service, _, session, _, _ = answered(stores, WRONG)
    q = dict(session.question, kind="controlled_sentence_production", input_mode="text", choices=[],
             task="用假名补全句子：喝（て形）", prompt="水を（　）ください。", answer="のんで",
             accepted_answers=["のんで", "飲んで"], strict=False)
    result = dict(answered_text="のんできて", outcome="unresolved", correct=None, unresolved_reason="other_form")
    monkeypatch.setattr(source, "question_row", lambda question: {"fold": True})
    writes = record(stores[1], *WRITES)
    shown, page = service.feedback(replace(session, question=q), result)
    assert page.recall_prompt == ("补一处 · 假名", q["prompt"])
    assert "暂时无法判断" in page.unresolved and not page.ratings
    assert not page.diagnosis and not page.substitution_checks and not page.practice_hint
    assert shown.feedback_view == (q["id"], result)
    for extra in (dict(assisted=True), dict(revealed=True), dict(initial_diagnostic=True),
                  dict(presentation={"translation_opened": True}), dict(answered_text="飲んで"),
                  dict(unresolved_reason="retired_ambiguous"), dict(unresolved_reason=None)):
        _, other = service.feedback(replace(session, question=q), {**result, **extra})
        assert not other.recall_prompt
    for extra in (dict(strict=True), dict(guided=True), dict(prompt_visible=False),
                  dict(prompt="（　）を（　）ください。")):
        _, other = service.feedback(replace(session, question={**q, **extra}), result)
        assert not other.recall_prompt
    assert not writes


def test_production_gap_review_uses_only_the_original_visible_requirements(stores, monkeypatch):
    from kanamemory.answer_policy import source

    service, _, session, _, _ = answered(stores, WRONG)
    q = dict(session.question, kind="controlled_sentence_production", input_mode="text", choices=[],
             task="用假名补全句子：喝（て形）", prompt="水を（　）ください。", answer="のんで",
             accepted_answers=["のんで", "飲んで"])
    result = dict(answered_text="水を飲んでください。", outcome="incorrect", correct=False)
    for folded in (False, True):
        monkeypatch.setattr(source, "question_row", lambda question: {"fold": folded})
        _, page = service.feedback(replace(session, question=q), result)
        assert page.practice_hint == "你写了整句。这题只输入括号里的部分。"
        assert page.recall_prompt == ("补一处 · 假名" if folded else q["task"], q["prompt"])
        for changes in (dict(assisted=True), dict(revealed=True), dict(outcome="unresolved", correct=None)):
            _, page = service.feedback(replace(session, question=q), {**result, **changes})
            assert not page.recall_prompt


@pytest.mark.parametrize(("prompt", "full", "labelled"), [
    ("A：何を読みますか。\nB：（　）を読みます。", "ほんを読みます。", "B：ほんを読みます。"),
    ("A：これは（　）ですか。\nB：いいえ。\nA：そうですか。", "これはほんですか。", "A：これはほんですか。"),
    ("先生：何を買いましたか。\n学生：昨日（　）を買いました。", "昨日ほんを買いました。", "学生：昨日ほんを買いました。"),
    ("先週は新聞を読みました。\n→ 今週は（　）を読みます。", "今週はほんを読みます。", "→ 今週はほんを読みます。"),
])
def test_one_complete_line_of_a_multiline_gap_is_explained_only_on_an_exact_match(prompt, full, labelled):
    from kanamemory.course_line.gap_feedback import scope_feedback, whole_gap_response

    q = dict(kind="grammar_cloze", input_mode="text", task="用假名补全句子。", prompt=prompt,
             answer="本", accepted_answers=["本", "ほん"])
    result = dict(outcome="incorrect", correct=False)
    for response in (full, labelled, prompt.replace("（　）", "ほん")):
        assert whole_gap_response(q, response)
        assert "整句" in scope_feedback(q, dict(result, answered_text=response))
        assert not whole_gap_response(dict(q, accepted_answers=[response]), response)
    for response in ("本", "ほん", full.replace("ほん", "ぼん"), full + "ね", "C：" + full):
        assert not whole_gap_response(q, response)
    assert not whole_gap_response(dict(q, prompt_visible=False), full)
    assert not whole_gap_response(dict(q, prompt=prompt + "\n（　）"), full)


@pytest.mark.parametrize("punctuation", ["！", "？", "……。", "!", "。"])
def test_only_copying_sentence_punctuation_is_not_copying_the_dialogue(punctuation):
    from kanamemory.course_line.gap_feedback import scope_feedback, whole_gap_response

    answer = "じゃあね"
    response = answer + punctuation
    for prefix in ("", "A：また明日。\nB："):
        q = dict(kind="grammar_cloze", input_mode="text", task="用假名补全句子。",
                 prompt=prefix + "（　）" + punctuation, answer=answer)
        assert not whole_gap_response(q, response)
        assert not scope_feedback(q, dict(outcome="incorrect", correct=False, answered_text=response))


def test_archived_gap_scope_never_infers_missing_context_or_overrides_an_allowed_answer():
    from kanamemory.course_line.gap_feedback import whole_gap_response

    q = dict(kind="controlled_sentence_production", input_mode="typing", prompt="水を（　）ください。",
             task="用假名补全句子：喝（て形）", answer="のんで")
    full = "水をのんでください。"
    assert whole_gap_response(q, full)
    assert not whole_gap_response(None, full)
    for changes in (dict(prompt_visible=False), dict(guided=True), dict(audio_text=full), dict(ai_generated=True),
                    dict(personal_rubric=True), dict(prompt="（　）を（　）ください。"),
                    dict(task="请写完整句子。"), dict(accepted_answers=[full]), dict(answer=None)):
        assert not whole_gap_response({**q, **changes}, full)
    assert not whole_gap_response(q, q["answer"])
    assert not whole_gap_response(q, "水をのんで")


def test_production_gap_scope_is_limited_to_one_public_typed_blank():
    from kanamemory.course_line.gap_feedback import recall_prompt, scope_feedback

    q = dict(kind="controlled_sentence_production", input_mode="typing", prompt="これ（　）です。",
             task="补全对话：这是什么？", answer="はなん", accepted_answers=["はなん", "は何"])
    result = dict(answered_text="これは何です。", outcome="incorrect", correct=False)
    assert "整句" in scope_feedback(q, result)
    assert "空后已有" in scope_feedback(q, dict(result, answered_text="はなんです"))
    for changes in (dict(task="补全对话：请写完整句子。"), dict(prompt="これ（　）（　）です。"),
                    dict(prompt_visible=False), dict(requires_audio=True), dict(audio_text=q["prompt"]),
                    dict(choices=["は何"]), dict(options=["は何"]), dict(input_mode="choice")):
        assert scope_feedback({**q, **changes}, result) is None
        assert recall_prompt({**q, **changes}) is None
    for changes in (dict(answered_text="は何"), dict(answered_text="これは何ですか"),
                    dict(correct=True), dict(outcome="correct")):
        assert scope_feedback(q, {**result, **changes}) is None


def test_sentence_substitution_recall_keeps_the_full_task_and_only_the_reviewed_note(stores, monkeypatch):
    from kanamemory.answer_policy import source
    from kanamemory.question_instruction_ui import instruction_view
    from kanamemory.question_presentation import response_operation, sentence_substitution_cue

    note = "这里的时间表达正确，再看句尾时态。"
    monkeypatch.setattr(source, "known_wrong_feedback", lambda q, entered: note if entered == "昨日読みます" else "")
    service, _, session, _, _ = answered(stores, WRONG)
    q = dict(session.question, kind="grammar_transform", input_mode="text", choices=[],
             task="将「朝」替换为「昨日」，改写并输入完整日语句子。", prompt="朝に読みました。",
             answer="昨日読みました。", accepted_answers=["昨日読みました。"])
    cue = "整句 · 把「朝」换成「昨日」"
    assert instruction_view(q)[0] == cue and response_operation(q) == "write_sentence"
    assert sentence_substitution_cue(q, annotated=q["task"].replace("朝", "朝（あさ）")) == cue.replace("朝", "朝（あさ）")
    assert sentence_substitution_cue(q, annotated=q["task"].replace("朝", "毎朝")) == cue
    assert sentence_substitution_cue(dict(q, answer="ほか")) == cue
    specific = dict(q, task="把句中的「朝に」换成昨天「昨日」，保持原有的礼貌过去时态，写出改后的完整日语句子（注意助词去留）。")
    assert instruction_view(specific)[0] == "整句 · 把「朝に」换成昨天「昨日」\n保留礼貌过去式，注意助词去留。"
    assert response_operation(specific) == "write_sentence"
    assert sentence_substitution_cue(dict(specific, task=specific["task"].replace("过去", "非过去"))) is None
    for changes in (dict(prompt="朝と朝"), dict(prompt="ここ"), dict(prompt="朝（　）"), dict(prompt_visible=False),
                    dict(prompt="昨日と朝"), dict(choices=["朝", "昼"]), dict(input_mode="choice"),
                    dict(task=q["task"].replace("完整日语句子", "改动处")), dict(requires_audio=True)):
        assert sentence_substitution_cue(dict(q, **changes)) is None
    result = dict(answered_text="昨日読みます", outcome="incorrect", correct=False)
    for changes in ({}, dict(assisted=True), dict(revealed=True), dict(answered_text="昨日")):
        _, page = service.feedback(replace(session, question=q), {**result, **changes})
        assert page.practice_hint is None
        if not changes:
            assert page.known_wrong == note and page.recall_prompt == (cue, q["prompt"])
            assert q["answer"] not in "".join(page.recall_prompt)
        else:
            assert page.recall_prompt is None


def test_local_transform_feedback_does_not_regrade_or_attribute_other_errors(stores):
    service, _, session, _, _ = answered(stores, WRONG)
    q = dict(session.question, kind="grammar_transform", input_mode="text", choices=[],
             task="用て形把两句连成一句。只写「買う」改成的形式。", prompt="店で地図を買う。駅へ行きます。",
             answer="買って", accepted_answers=["買って", "かって"])
    result = dict(answered_text="店で地図をかって、駅へ行きます。", outcome="incorrect", correct=False)
    for changes, show in [({}, True), (dict(assisted=True), False), (dict(revealed=True), False),
                          (dict(answered_text="店で地図を買いて、駅へ行きます。"), False)]:
        _, page = service.feedback(replace(session, question=q), {**result, **changes})
        assert bool(page.practice_hint) == show
        assert bool(page.recall_prompt) == show
        if show:
            assert "整句" in page.practice_hint
            task, prompt = page.recall_prompt
            assert "只写动词" in task and prompt == q["prompt"]
            assert q["answer"] not in task + prompt
        assert page.result["correct"] is False


def test_course_multi_gap_feedback_leaves_unattributed_combinations_unknown(stores):
    from kanamemory.multi_cloze import encode_answer, grade_answer
    from support.multi_cloze_support import question as cloze_question

    service, _, session, _, _ = answered(stores, WRONG)
    q = cloze_question()
    q["multi_cloze"]["accepted_combinations"].append(["も", "で"])
    attempted = encode_answer(["は", "で"])
    q = {**q, "id": session.question["id"], "target_id": CID, "revision": session.question["revision"]}
    for slot in q["multi_cloze"]["slots"]:
        if slot["role"] == "primary":
            slot["target_id"] = CID
    judgement = grade_answer(q, attempted)
    assert {row["correct"] for row in judgement["slot_results"]} == {None}
    _, page = service.feedback(replace(session, question=q),
                               {**judgement, "answered_text": attempted, "outcome": "unresolved"})
    assert page.practice_hint == "这次无法定位到某一空。把整句和示范对照。"


def test_course_pitch_feedback_uses_frozen_component_without_rejudging_legacy_answers(stores, monkeypatch):
    from support.pitch_practice_support import item as pitch_item, perform, question as pitch_question

    service, _ = answering(stores)
    _, learning = stores
    lesson, q = pitch_item(), pitch_question()
    learning.enroll(lesson, now=START)
    learning.append_questions(q, now=START)
    when = ready(learning, lesson["id"])
    draft = perform(q, ["H", "H", "H"])
    result = learning.submit(q["id"], draft["answer"], True, now=when)
    assert result["pitch_errors"] == ["levels"]
    session = AnswerSession(question=q, state=draft)
    writes = record(learning, *WRITES)

    _, page = service.feedback(session, result)
    assert page.answer_kind == answer_module.ANSWER_PITCH
    assert page.practice_hint == "从第一拍开始，对照音高图找出第一处高低不同的地方。"
    assert page.diagnosis
    assert not page.substitution_checks  # Two wrong levels, no unique beat to isolate.
    one = perform(q, ["H", "H", "L"])["answer"]
    _, single = service.feedback(session, {**result, "answered_text": one})
    check, = single.substitution_checks
    assert check.sentence.endswith("きょ 高 · 【う ？】 · が 低")
    assert check.solution == "きょ 高 · う 低 · が 低"
    assert check.options == ("高", "低") and check.answer == "低"
    for extra in ({"pitch_errors": ["boundaries"]}, {"assisted": True},
                  {"presentation": {"translation_opened": True}}, {"initial_diagnostic": True}):
        _, skip = service.feedback(session, {**result, "answered_text": one, **extra})
        assert not skip.substitution_checks
    _, conflict = service.feedback(session, {**result, "pitch_errors": ["boundaries"]})
    assert conflict.practice_hint is None and conflict.diagnosis is None

    def fail_on_rejudging(*args, **kwargs):
        pytest.fail("A result without saved component evidence should not be rejudged")

    monkeypatch.setattr(answer_module, "grade_learning_answer", fail_on_rejudging)
    legacy = {key: value for key, value in result.items() if key != "pitch_errors"}
    _, legacy_page = service.feedback(session, legacy)
    assert not legacy_page.substitution_checks
    assert legacy_page.practice_hint is None and legacy_page.diagnosis is None and writes == []
    _, mismatch = service.feedback(session, {**result, "pitch_errors": ["accent"]})
    assert mismatch.practice_hint is None and mismatch.diagnosis is None and writes == []


def test_pitch_identification_feedback_refers_to_the_visible_diagram_without_a_speaker(stores):
    from kanamemory import pitch_practice as pitch
    from kanamemory.learning_questions import build_learning_question
    from kanamemory.question_support import course_answer_audio_text
    from support.pitch_practice_support import item as pitch_item

    service, _ = answering(stores)
    _, learning = stores
    lesson = pitch_item()
    q = build_learning_question(lesson, "pronunciation_rule")
    learning.enroll(lesson, now=START)
    learning.append_questions(q, now=START)
    when = ready(learning, lesson["id"])
    draft = pitch.set_selection(q, pitch.initial_draft(q), "mora_count", 2)
    draft = pitch.set_selection(q, draft, "accent", 0)
    result = learning.submit(q["id"], draft["answer"], True, now=when)
    assert result["pitch_errors"] == ["accent"]
    _, page = service.feedback(AnswerSession(question=q, state=draft), result)
    assert page.answer_kind == answer_module.ANSWER_PITCH and course_answer_audio_text(q) == ""
    assert page.practice_hint == "看音高图，找出在哪一拍后下降。没有下降就选 0 型。"
    assert page.diagnosis and "第 1 拍后下降" in page.diagnosis


@pytest.mark.parametrize("entered, expected, outcome", [
    ("はなじ", "对照示范核对这个词的假名写法。", "unresolved"),
    ("はなち", "对照示范核对这个词在本题里的读音。", "incorrect"),
    ("はなぢ", None, "correct"),
])
def test_course_reading_feedback_distinguishes_spelling_from_reading(stores, entered, expected, outcome):
    _, learning = stores
    cid = "word:orthography:nosebleed"
    learning.enroll(item(cid, family="word", abilities=["reading"], title="鼻血",
                         reading="はなぢ", meaning="鼻血"), now=START)
    q = question(cid, "reading-1", ability="reading", kind="vocab_reading",
                 prompt="鼻血", answer="はなぢ", input_mode="text", strict=True, family="word")
    when = ready(learning, cid)
    learning.append_questions(q, now=START)
    result = learning.submit(q["id"], entered, True, now=when)
    assert result["outcome"] == outcome

    service, _ = answering(stores)
    _, page = service.feedback(AnswerSession(question=q, state={}), result)
    assert page.practice_hint == expected
    assert bool(page.reading_recheck) is (outcome == "incorrect")


def test_reading_feedback_only_offers_a_short_check_when_the_current_mode_has_one(stores, monkeypatch):
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory.course_line import reading_recheck

    store, learning = stores
    cid = "word:reading:text-only"
    learning.enroll(item(cid, family="word", abilities=["reading"], title="手紙",
                         reading="てがみ", meaning="信"), now=START)
    q = question(cid, "reading-written", ability="reading", kind="vocab_reading", family="word",
                 prompt="手紙", answer="てがみ", input_mode="text", strict=True)
    when = ready(learning, cid)
    learning.append_questions(q, now=START)
    result = learning.submit(q["id"], "てかみ", False, now=when)
    service, _ = answering(stores)
    session = AnswerSession(question=q, state={})
    original = reading_recheck._question

    def text_only(store, item, source, kind, templates, retired):
        if kind == "vocab_reading":
            return original(store, item, source, kind, templates, retired)

    monkeypatch.setattr(reading_recheck, "_question", text_only)
    assert service.feedback(session, result)[1].reading_recheck
    store.set_setting(COURSE_NON_TYPING, True)
    assert not service.feedback(session, result)[1].reading_recheck
    assert not learning.history()


@pytest.mark.parametrize(("answer", "given", "prompt", "part"), [
    ("りょこう", "りょごう", "りょ（　）う", "こ"),
    ("きょう", "きゅう", "（　）う", "きょ"),
    ("きって", "きんて", "き（　）て", "っ"),
    ("コーヒー", "コーヒイ", "コーヒ（　）", "ー"),
])
def test_short_reading_contrast_uses_exactly_one_whole_mora(answer, given, prompt, part):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "answer": answer},
                           answered=given, correct=False, self_report="confused")
    assert check.contrast.prompt == prompt and check.contrast.answer == part
    assert len(set(check.contrast.options)) == 2 and part in check.contrast.options


@pytest.mark.parametrize(("answer", "given", "prompt", "part", "other"), [
    ("きって", "きて", "（　）て", "きっ", "き"),
    ("きて", "きって", "（　）て", "き", "きっ"),
    ("りょこう", "りょこ", "りょ（　）", "こう", "こ"),
    ("きょうと", "きょと", "（　）と", "きょう", "きょ"),
    ("コーヒー", "コヒー", "（　）ヒー", "コー", "コ"),
    ("てんき", "てき", "（　）き", "てん", "て"),
])
def test_typed_reading_length_contrast_preserves_mora_boundaries(answer, given, prompt, part, other):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "answer": answer},
                           answered=given, correct=False, error_category="reading")
    result = check.contrast
    assert result.segment and result.prompt == prompt and result.answer == part
    assert set(result.options) == {part, other}
    assert prompt.replace("（　）", part) == answer and prompt.replace("（　）", other) == given


@pytest.mark.parametrize(("answer", "given", "prompt", "part", "other"), [
    ("としょかん", "としゃきん", "と（　）ん", "しょか", "しゃき"),
    ("きょうと", "きゅあと", "（　）と", "きょう", "きゅあ"),
    ("ともだち", "ともかし", "とも（　）", "だち", "かし"),
    ("カメラ", "カラス", "カ（　）", "メラ", "ラス"),
])
@pytest.mark.parametrize("kind", ["vocab_reading", "vocab_reading_choice"])
def test_adjacent_misses_use_only_the_given_and_expected_segments(answer, given, prompt, part, other, kind):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": kind, "answer": answer, "choices": [answer, given]},
                           answered=given, correct=False, error_category="reading")
    result = check.contrast
    assert result.segment and result.prompt == prompt and result.answer == part
    assert set(result.options) == {part, other}
    assert {prompt.replace("（　）", x) for x in result.options} == {answer, given}


@pytest.mark.parametrize(("answer", "given"), [
    ("とも", "かし"), ("てがみ", "でがき"), ("はなみ", "はカシ"), ("てんき", "てかみ"),
    ("カメラ", "カーキ"), ("かがみ", "はなび"), ("てがみ", "手紙"),
])
def test_segment_comparison_needs_a_readable_contiguous_pair_with_context(answer, given):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "answer": answer},
                           answered=given, correct=False, error_category="reading")
    assert check.contrast is None


def test_two_mora_comparison_requires_an_actual_miss_and_respects_typo_report():
    from dataclasses import replace
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    q = {"kind": "vocab_reading", "answer": "ともだち"}
    check = ReadingRecheck("s", "e", "", q, answered="ともかし", correct=False)
    assert check.contrast is None
    assert replace(check, question=dict(q, kind="vocab_reading_choice", choices=["ともだち"])).contrast is None
    assert replace(check, error_category="reading", self_report="typo").contrast is None


@pytest.mark.parametrize(("answer", "given"), [
    ("おおきい", "おきい"), ("きって", "きッて"), ("きて", "きッて"), ("きて", "あきて"),
    ("おちゃ", "ちゃ"), ("りょこう", "りご"), ("コーヒー", "コヒ"), ("てんき", "てんっき"),
])
def test_reading_length_contrast_skips_unclear_or_unusable_options(answer, given):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "answer": answer},
                           answered=given, correct=False, error_category="reading")
    assert check.contrast is None


@pytest.mark.parametrize(("given", "correct", "error", "report"), [
    ("てかみ", None, None, None), ("てかみ", False, "spelling", None), ("てかみ", True, None, None),
    ("てかみ", False, "reading", "typo"), ("てか", False, None, None), ("テカミ", False, None, None),
    ("てかめ", False, None, None), ("手紙", False, None, None), ("てがみ", False, None, None),
])
def test_short_reading_contrast_skips_ambiguous_and_ungraded_inputs(given, correct, error, report):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "answer": "てがみ"},
                           answered=given, correct=correct, error_category=error, self_report=report)
    assert check.contrast is None


@pytest.mark.parametrize("answer, given, category, report, expected", [
    ("きょうしつ", "ともだち", "reading", None, ("きょ", "う", "し", "つ")),
    ("きって", "きて", "reading", "forgot", ("き", "っ", "て")),
    ("きって", "きて", "reading", "typo", ()),
    ("はなぢ", "はなじ", "spelling", None, ()),
    ("かさ", "かし", "reading", None, ()),
    ("こうこう", "コウコウ", "reading", None, ()),
    ("漢字", "かんじ", "reading", None, ()),
    ("こうこう", "答え", "reading", None, ()),
    ("こうこう", "あいう", None, None, ()),
])
def test_whole_word_hints_need_definite_miss(answer, given, category, report, expected):
    from kanamemory.course_line.reading_recheck import ReadingRecheck
    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "answer": answer},
                           answered=given, correct=False, error_category=category, self_report=report)
    assert check.recall_beats == expected


def test_ambiguous_saved_choice_does_not_teach_another_valid_reading_as_a_miss(monkeypatch):
    from kanamemory import learning_questions, word_sound_questions
    from kanamemory.course_line import reading_recheck as checks
    from kanamemory.question_support import entered_reading_utterance

    q = dict(kind="vocab_reading_choice", family="word", ability="reading", input_mode="choice",
             prompt="空く", answer="あく", choices=["あく", "すく", "いく"])
    result = dict(correct=False, outcome="incorrect", answered_text="すく")
    check = checks.ReadingRecheck("s", "e", "", q, answered="すく", correct=False)
    items = [dict(id="a", title="空く", reading="あく")]
    monkeypatch.setattr(learning_questions, "_word_pool", lambda: word_sound_questions.word_pool(items))
    assert entered_reading_utterance(q, result) == "すく" and check.contrast
    assert checks.reason_for(q, result)
    items.append(dict(id="b", title="空く", reading="すく"))
    assert not checks.reason_for(q, result)
    assert not check.contrast and not check.entered_audio and check.standard_audio == "あく"
    assert result == dict(correct=False, outcome="incorrect", answered_text="すく")
    assert checks.reason_for(dict(q, choices=["あく", "いく"]), dict(result, answered_text="いく"))


@pytest.mark.parametrize("report", [None, "guessed", "unsure"])
def test_correct_reading_choice_can_be_voluntarily_rechecked_without_assigning_a_guess(
        stores, report, tmp_path, monkeypatch):
    from kanamemory.course_line import reading_recheck as checks
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.reading_reflection import REPORTS

    store, learning = stores
    cid = "word:reading-choice-check"
    learning.enroll(item(cid, family="word", abilities=["reading"], title="鼻血",
                         reading="はなぢ", meaning="鼻血", instruction={"rule": "读音", "example": "鼻血"}),
                    now=START)
    q = question(cid, "reading-choice-1", ability="reading", kind="vocab_reading_choice",
                 prompt="鼻血", answer="はなぢ", input_mode="choice", choices=["はなぢ", "はなち"], family="word")
    when = ready(learning, cid)
    learning.append_questions(q, now=START)
    outcome = learning.submit(q["id"], "はなぢ", True, now=when)
    before = learning.get_question(q["id"])
    assert checks.reason_for(q, outcome)
    assert not checks.reason_for(q, dict(outcome, assisted=True))
    assert not checks.reason_for(dict(q, guided=True), outcome)
    assert not checks.reason_for(dict(q, kind="vocab_reading", input_mode="text"), outcome)
    check = checks.start(store, learning, q["id"], writing=True)
    assert check.selected_correctly and check.self_report is None
    assert set(dict(check.report_options)) == {"guessed", "unsure"}
    with pytest.raises(ValueError):
        checks.submit(store, learning, check, "はなぢ", now=when, self_report="typo")
    assert LearningEvidenceStore(store).practice_exposure(check.event_id) is None
    result = checks.submit(store, learning, check, "はなち", now=when, self_report=report)
    assert result.self_report == report and result.correct is False
    assert checks.start(store, learning, q["id"]) == result
    assert before == learning.get_question(q["id"]) and not learning.history()
    assert not store.queries.word_background_answers([cid])
    monkeypatch.setattr("kanamemory.learning_evidence.reviewed_question", lambda _q: True)
    exposure = LearningEvidenceStore(store).practice_exposure(check.event_id)
    lines = lesson_progress(learning.get_item(cid), [exposure], when)
    if report:
        assert lines[-1] == f"原题自评 · {REPORTS[report]} 1 次"
    else:
        assert not any("自评" in line for line in lines)
    if report:
        from kanamemory.domain import StudyStore
        from kanamemory.learning_store import LearningStore
        from kanamemory.progress_backup import export_backup, import_backup
        with StudyStore(tmp_path / "restored-choice", time_zone="UTC") as restored:
            import_backup(restored, export_backup(store))
            opened = LearningStore(restored)
            assert checks.start(restored, opened, q["id"]) == result
            assert opened.get_question(q["id"]) == before
            event = opened.finalize(q["id"], 3, now=when)
            assert event["scheduled"] and len(opened.history()) == 1
            last, = opened.practice_history(cid, "reading")
            assert last["reading_uncertain"] and last["correct"] and not last["assisted"] and last["rating"] == 3
            from kanamemory.browse_bank.display import _answer_lines
            from kanamemory.browse_bank.service import _formal_answer_progress
            progress = _formal_answer_progress(
                restored.queries.course_answer_history(cid), restored.study_day, when,
                rechecks=restored.queries.course_reading_rechecks(cid))
            stats, = progress.values()
            assert stats["correct"] == stats["independent"] == stats["uncertain"] == 1
            assert f"自评「{REPORTS[report]}」" in _answer_lines(stats)[-1]
            from kanamemory.browse_bank.service import ReadOnlyRecordsService
            records = ReadOnlyRecordsService(restored, opened, None)
            before_read = restored.read_revision()
            filtered = records.load_page(status_filter="读音待确认", query="鼻", now=when)
            assert filtered.matched_course_ids == (cid,)
            assert f"上次读音 · 自评{REPORTS[report]}" in filtered.course_rows[0].button_text
            detail = records.course_item_detail(
                cid, now=when, browse_ids=filtered.matched_course_ids, status_filter="读音待确认")
            assert detail.progress_lines[0] == f"上次读音 · 自评{REPORTS[report]}"
            assert "先在心里读" in detail.progress_lines[1]
            assert not records.load_page(status_filter="词义待确认", now=when).course_rows
            assert not records.load_page(status_filter="读音待确认", query="手紙", now=when).course_rows
            assert restored.read_revision() == before_read
            assert len(opened.history()) == 1
            assert checks.start(restored, opened, q["id"]) is None
            assert not restored.queries.word_background_answers([cid])
    learning.finalize(q["id"], 3, now=when)
    assert store.queries.word_background_answers([cid]) == ({} if report else {cid: {"reading"}})


@pytest.mark.parametrize("writing,entered,correct,outcome,error_category,report", [
    (False, "はなぢ", True, "correct", None, None),
    (True, "はなぢ", True, "correct", None, None),
    (True, "はなじ", None, "unresolved", "spelling", None),
    (True, "はなち", False, "incorrect", "reading", None),
    (False, "はなぢ", True, "correct", None, "forgot"),
    (True, "はなぢ", True, "correct", None, "typo"),
    (True, "はなじ", None, "unresolved", "spelling", "confused"),
    (True, "はなち", False, "incorrect", "reading", "typo"),
])
def test_reading_short_check_preserves_pending_formal_result_and_restores_its_receipt(
        stores, tmp_path, writing, entered, correct, outcome, error_category, report):
    import json
    from kanamemory.browse_bank.progress import lesson_progress
    from kanamemory.reading_reflection import REPORTS
    from kanamemory.course_line import reading_recheck
    from kanamemory.domain import StudyStore
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.learning_store import LearningStore
    from kanamemory.progress_backup import export_backup, import_backup

    store, learning = stores
    cid = "word:orthography:nosebleed"
    reading = "はなぢ"
    learning.enroll(item(cid, family="word", abilities=["reading"], title="鼻血",
                         reading=reading, meaning="鼻血", instruction={"rule": "读音", "example": "鼻血"}),
                    now=START)
    q = question(cid, "reading-1", ability="reading", kind="vocab_reading",
                 prompt="鼻血", answer=reading, input_mode="text", strict=True, family="word")
    when = ready(learning, cid)
    learning.append_questions(q, now=START)
    result = learning.submit(q["id"], "はなち", False, now=when)
    formal = learning.get_question(q["id"])
    unit_before = learning.get_unit(cid, "reading")
    lesson_before = learning.get_item(cid)

    short = reading_recheck.start(store, learning, q["id"], writing=writing)
    assert short and short.question["target_id"] == cid
    assert short.question["prompt"] == "鼻血" and short.question["answer"] == reading
    assert short.question["kind"] == ("vocab_reading" if writing else "vocab_reading_choice")
    assert short.answered is None
    assert reading_recheck.start(store, learning, q["id"], writing=writing) == short
    if writing:
        for incomplete in ("hana", "はなqxx", ""):
            with pytest.raises(ValueError, match="假名"):
                reading_recheck.submit(store, learning, short, incomplete, now=when)
        assert reading_recheck.switch_to_recognition(short).question["kind"] == "vocab_reading_choice"
    else:
        assert reading_recheck.submit(store, learning, short, "x", now=when) is None
    assert LearningEvidenceStore(store).practice_exposure(short.event_id) is None

    with pytest.raises(ValueError, match="自评"):
        reading_recheck.submit(store, learning, short, entered, now=when, self_report="unsupported")
    assert LearningEvidenceStore(store).practice_exposure(short.event_id) is None
    checked = reading_recheck.submit(store, learning, short, entered, now=when, self_report=report)
    assert checked.self_report == report
    assert checked.correct is correct and checked.answered == entered and checked.error_category == error_category
    assert not short.standard_audio and not short.entered_audio
    assert checked.standard_audio == reading
    assert checked.entered_audio == (entered if writing and error_category == "reading" else "")
    assert reading_recheck.start(store, learning, q["id"]) == checked    # Open the saved check.
    retry = (reading_recheck.switch_to_recognition(short) if writing else short)
    other_choice = next(choice for choice in retry.question["choices"] if choice != reading)
    assert reading_recheck.submit(store, learning, retry, other_choice, now=when, self_report="confused") == checked
    exposure = LearningEvidenceStore(store).practice_exposure(short.event_id)
    snapshot = json.loads(exposure["snapshot_json"])
    assert snapshot.get("reading_self_report") == report
    assert "reading_self_report" not in snapshot["assessment_question"]
    lines = lesson_progress(lesson_before, [exposure], when)
    if report:
        assert lines[-1] == f"原题自评 · {REPORTS[report]} 1 次"
    else:
        assert "reading_self_report" not in snapshot and len(lines) == 1
    assert (exposure["role"], exposure["eligible"], exposure["outcome"]) == ("exposure", 0, outcome)
    assert learning.history() == [] and learning.get_question(q["id"]) == formal
    assert learning.get_item(cid) == lesson_before and learning.get_unit(cid, "reading") == unit_before

    backup = export_backup(store)
    with StudyStore(tmp_path / "restored-check", time_zone="UTC") as restored:
        import_backup(restored, backup)
        restored_learning = LearningStore(restored)
        assert restored_learning.get_question(q["id"]) == formal and formal["result"] == result
        assert reading_recheck.start(restored, restored_learning, q["id"]) == checked
        assert restored_learning.get_unit(cid, "reading") == unit_before
        event = restored_learning.finalize(q["id"], 1, now=when)
        assert restored_learning.finalize(q["id"], 4, now=when) == event
        assert len(restored_learning.history()) == 1 and event["scheduled"] is True
        assert reading_recheck.start(restored, restored_learning, q["id"]) is None


@pytest.mark.parametrize("finish", ["recheck", "rate", "recognition"])
def test_interrupted_reading_draft_is_not_an_answer_and_survives_reopening(tmp_path, finish):
    from kanamemory.course_line import reading_recheck as checks
    from kanamemory.domain import StudyStore
    from kanamemory.learning_evidence import LearningEvidenceStore, recheck_draft_key
    from kanamemory.learning_store import LearningStore
    from kanamemory.progress_backup import export_backup, import_backup

    path = tmp_path / "reading-draft"
    cid = "word:orthography:nosebleed"
    qid = "pending-reading"
    with StudyStore(path, time_zone="UTC") as store:
        learning = LearningStore(store)
        learning.enroll(item(cid, family="word", abilities=["reading"], title="鼻血", reading="はなぢ",
                             meaning="鼻血", instruction={"rule": "读音", "example": "鼻血"}), now=START)
        q = question(cid, qid, ability="reading", kind="vocab_reading", prompt="鼻血",
                     answer="はなぢ", input_mode="text", strict=True, family="word")
        when = ready(learning, cid)
        learning.append_questions(q, now=START)
        learning.submit(qid, "はなち", False, now=when)
        formal = learning.get_question(qid)
        unit = learning.get_unit(cid, "reading")
        check = checks.start(store, learning, qid, writing=True)
        key = recheck_draft_key(check.event_id)
        assert checks.save_draft(store, check, "han", "katakana", "confused")
        draft = store.get_setting(key)
        assert not checks.save_draft(store, check, "a" * 481, "katakana", None)
        assert not checks.save_draft(store, check, "han", None, "guessed")
        assert store.get_setting(key) == draft
        assert checks.start(store, learning, qid, writing=False).draft is None
        for patch in ({"identity": "another"}, {"script": "unknown"}, {"report": []}, {"text": 1}):
            store.set_setting(key, {**draft, **patch})
            assert checks.start(store, learning, qid, writing=True).draft is None
        store.set_setting(key, draft)
        if finish == "recognition":
            check = checks.switch_to_recognition(check)
            assert checks.save_draft(store, check, "", None, "forgot")
        backup = export_backup(store)

    with StudyStore(tmp_path / "imported-reading", time_zone="UTC") as restored:
        import_backup(restored, backup)
        resumed = checks.start(restored, LearningStore(restored), qid, writing=True)
        assert resumed.draft["report"] == ("forgot" if finish == "recognition" else "confused")
        assert resumed.self_report is None and resumed.answered is None
    with StudyStore(path, time_zone="UTC") as store:
        learning = LearningStore(store)
        evidence = LearningEvidenceStore(store)
        resumed = checks.start(store, learning, qid, writing=True)
        if finish == "recognition":
            assert resumed.draft["report"] == "forgot" and resumed.question["input_mode"] == "choice"
        else:
            assert resumed.draft == draft and resumed.draft["text"] == "han"
        assert learning.get_question(qid) == formal and learning.get_unit(cid, "reading") == unit
        assert evidence.practice_exposure(check.event_id) is None
        if finish != "rate":
            receipt = checks.submit(store, learning, resumed, "はなぢ", self_report=resumed.draft["report"], now=when)
            assert receipt.correct and receipt.self_report == resumed.draft["report"] and not receipt.draft
            assert learning.get_question(qid) == formal and learning.get_unit(cid, "reading") == unit
            assert store.get_setting(key) is None
            assert not checks.save_draft(store, check, "", None, "confused")
        first = learning.finalize(qid, 1, now=when)
        assert first["scheduled"] and learning.finalize(qid, 4, now=when) == first
        assert len(learning.history()) == 1 and store.get_setting(key) is None
        assert not checks.save_draft(store, check, "", None, "confused")
        assert checks.start(store, learning, qid, writing=True) is None


@pytest.mark.parametrize("change", [
    {"source": "word"}, {"role": "primary"}, {"event_id": "formal:1"}, {"ability": "understanding"},
    {"kind": "vocab_usage"}, {"selection_reason": "normal"}, {"value": "unknown"}, {"value": []},
])
def test_reading_self_report_requires_a_voluntary_reading_exposure(change):
    from kanamemory.reading_reflection import check_report

    valid = dict(value="forgot", source="course", role="exposure", event_id="reading-recheck:abc",
                 ability="reading", kind="vocab_reading", selection_reason="post_answer_reading_recheck")
    check_report(**valid)
    with pytest.raises(ValueError, match="reading self-report"):
        check_report(**{**valid, **change})


def test_an_old_result_that_no_longer_settles_formally_is_shown_as_unresolved_and_stays_as_stored(stores, monkeypatch):
    from kanamemory import assessment_policy
    service, _, session, result, _ = answered(stores)
    stored = dict(result)
    decision = {"settlement_channel": "observation", "assessment_eligible": False, "reason": "合成原因"}
    asked = []
    monkeypatch.setattr(assessment_policy, "settlement_decision", lambda item, question, submitted, **kwargs:
                        asked.append((item["id"], question["id"], submitted, kwargs)) or decision)
    shown, page = service.feedback(session, result)
    assert asked == [(CID, "q1", result.get("assessment"), {"store": stores[0]})]
    assert (page.result["correct"], page.result["outcome"], page.result["assessment"]) == (None, "unresolved", decision)
    assert shown.feedback_view == ("q1", page.result) and page.ratings is None and page.unresolved is not None
    assert result == stored and stores[1].get_question("q1")["result"]["outcome"] == "correct"


@pytest.mark.parametrize("rating, number", [("again", 1), ("hard", 2), ("good", 3), ("easy", 4)])
def test_a_rating_finishes_the_question_and_reads_its_lesson(stores, rating, number):
    current, _ = head(stores)
    store, learning = stores
    service = CourseAnswering(learning, store, fair_new=lambda: True, early_submit=lambda question_id: {},
                              record_error=lambda *args: None)
    session = service.settle_open(service.begin(AnswerSession(), current), current).session
    service.record(session, RIGHT, service.grade(session, RIGHT, revealed=False))
    calls = record(learning, "finalize", "get_item")
    rated = service.rate(session, rating)
    assert calls == [("finalize", ("q1", number), {"fair_new": True}), ("get_item", (CID,), {})]
    assert rated == Rated(learning.get_item(CID))


def test_a_locked_database_keeps_the_rating_for_another_press(stores):
    service, noted, session, _, _ = answered(stores)
    locked = sqlite3.OperationalError("database is locked")
    original = stores[1].finalize

    def finalize(*args, **kwargs):
        raise locked
    stores[1].finalize = finalize
    assert service.rate(session, "good") == Busy() and noted == [("learning_submit", "commit", locked)]
    stores[1].finalize = original
    assert isinstance(service.rate(session, "good"), Rated)
    with pytest.raises(KeyError):
        service.rate(session, "splendid")


# --- the app side of the submit, the result and the rating -------------------------------------------------------------

def result_app(stores, log):
    store, learning = stores
    app = SimpleNamespace(store=store, learning_store=learning, page="learning_question", _learning_input=None)
    app.platform = SimpleNamespace(stop=lambda: log.append("stop"))
    app.show_learning_feedback = lambda result: log.append(("feedback", result["outcome"]))
    app.alert = lambda text: log.append(("alert", text))
    app._queue_learning_questions = lambda item, **kwargs: log.append(("queue", item["id"], kwargs))
    app.continue_learning = lambda: log.append("continue_learning")
    return app


def test_the_app_side_stops_speech_between_the_judgment_and_the_record_and_then_shows_the_result(stores):
    current, _ = head(stores)
    log = []
    app = result_app(stores, log)
    course_answer_runtime.open_question(app, current)
    assert course_answer_runtime.submit(app, "  ", revealed=False) == "请先作答。" and log == []
    original = stores[1].submit
    stores[1].submit = lambda *args, **kwargs: log.append("submit") or original(*args, **kwargs)
    assert course_answer_runtime.submit(app, RIGHT, revealed=False) is None
    assert log == ["stop", "submit", ("feedback", "correct")]


def test_the_app_side_says_when_the_database_is_busy(stores):
    current, _ = head(stores)
    log = []
    app = result_app(stores, log)
    course_answer_runtime.open_question(app, current)

    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")
    original_submit, stores[1].submit = stores[1].submit, locked
    assert course_answer_runtime.submit(app, RIGHT, revealed=False) == "数据库正忙，答案尚未提交，请稍后再点提交。"
    assert log == ["stop"]
    stores[1].submit = original_submit
    assert course_answer_runtime.submit(app, RIGHT, revealed=False) is None
    original_finalize, stores[1].finalize = stores[1].finalize, locked
    course_answer_runtime.rate(app, "good")
    assert log[-1] == ("alert", "数据库正忙，评级尚未保存。请稍后再点一次。")
    stores[1].finalize = original_finalize
    course_answer_runtime.rate(app, "good")
    assert log[-2:] == [("queue", CID, {}), "continue_learning"]


def test_a_pressed_button_of_the_result_pages_makes_its_call():
    log = []
    app = SimpleNamespace(
        finish_learning_question=lambda rating, *, question_id=None: log.append(("finish", rating, question_id)),
        open_tutor_question=lambda **kwargs: log.append(("tutor", kwargs)),
        learning_feedback_detail=lambda: log.append("detail"),
        show_learning_reading_recheck=lambda qid: log.append(("recheck", qid)),
        go_back=lambda widget: log.append(("back", widget)))
    for action in (AnswerAction(AnswerActionKind.RATE, rating="hard", question_id="q1"),
                   AnswerAction(AnswerActionKind.TUTOR, question_id="q1"), AnswerAction(AnswerActionKind.DETAIL),
                   AnswerAction(AnswerActionKind.BACK), AnswerAction(AnswerActionKind.RECHECK_READING, question_id="q1")):
        course_answer_runtime.run_answer_action(app, action, "the button")
    assert log == [("finish", "hard", "q1"),
                   ("tutor", {"source": "learning", "question_id": "q1", "after_answer": True}),
                   "detail", ("back", "the button"), ("recheck", "q1")]


# --- the imports -----------------------------------------------------------------------------------------------

SOURCE_DIR = Path(course_answer_runtime.__file__).parent
OUTER = ("toga", "travertino", "kanamemory.app", "kanamemory.ui_components")


def _imports(path, package):
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package.split(".")[:len(package.split(".")) - node.level + 1] if node.level else []
            names.add(".".join([*base, node.module] if node.module else base))
    return names


def _within(module, names):
    return any(module == name or module.startswith(name + ".") for name in names)


def test_the_session_module_is_pure_and_the_service_and_the_app_side_module_import_no_controls_or_app():
    assert _imports(SOURCE_DIR / "course_line/answer_model.py", "kanamemory.course_line") == {
        "__future__", "dataclasses", "enum"}
    service_imports = _imports(SOURCE_DIR / "course_line/answer.py", "kanamemory.course_line")
    assert not [module for module in service_imports if _within(module, (*OUTER, "kanamemory.course_line.ui"))]
    # answer_result_ui holds the shared result typography only (pure); no other page module is imported.
    assert [module for module in service_imports if module.endswith("_ui")] == ["kanamemory.answer_result_ui"]
    path = SOURCE_DIR / "course_answer_runtime.py"
    assert not [module for module in _imports(path, "kanamemory") if _within(module, OUTER) or module.endswith("_ui")]
    module_level = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ImportFrom):
            module_level.add(node.module)
    assert "course_line.ui" not in module_level      # the page module is imported only when a page is drawn


def test_the_services_note_their_errors_through_calls_a_source_check_can_read():
    """A check of the source reads every call named ``record_error`` with two literal names and holds them against
    the registered operations and stages: both services keep that shape, and their names are registered."""
    from kanamemory import diagnostic_events
    found = set()
    for path in (SOURCE_DIR / "course_line/answer.py", SOURCE_DIR / "course_line/teaching.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "record_error"
                    and len(node.args) >= 2 and all(isinstance(arg, ast.Constant) for arg in node.args[:2])):
                found.add((node.args[0].value, node.args[1].value))
    assert found == {("learning_word_blocks", "save"), ("learning_submit", "save"), ("learning_submit", "commit"),
                     ("learning_guide", "submit")}
    assert all(operation in diagnostic_events.OPERATIONS and stage in diagnostic_events.STAGES
               for operation, stage in found)
