"""Introduction page controls and retired-guide auto-bridging characterisation.

Verifies the live primary and secondary controls of the introduction page (开始练习, 稍后再学, 还不熟悉接续？,
展开讲解 / 收起讲解) and verifies that legacy lessons persisted in stage=guide (word, practice sequence, typed,
reorder blocks, pitch, or reopened mid-guide with saved draft/answer) auto-bridge directly to stage=bridge
without opening learning_guide or fabricating FSRS reviews.

Public: synthetic lessons only (ids "<family>:synthetic-guide:*") and the synthetic pitch lesson of
support.learning_pitch_controls_support.
"""
from copy import deepcopy

import pytest

from kanamemory.learning_store import LearningStore
from kanamemory.learning_ui import LEARNING_PREFS
from support import course_support as course_line
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import NOW, learning_app, use_real_detail_back  # noqa: F401
from support.learning_pitch_controls_support import synthetic_item as pitch_lesson

EXPLANATION = "合成说明。"
REQUEST = "相手への丁寧な依頼です。"


# --- synthetic lessons ------------------------------------------------------------------------------------

def word_lesson(cid="word:synthetic-guide:cat", **fields):
    """A word lesson with one plain meaning question (猫 -> 猫咪, not 小狗)."""
    return {"id": cid, "revision": "v1", "family": "word", "title": "猫", "reading": "ねこ", "meaning": "猫",
            "abilities": ["understanding"], "depends_on": [],
            "instruction": {"rule": "合成词汇说明。", "example": "猫がいます。"},
            "question_templates": {"vocab_meaning": [
                {"prompt": "猫", "answer": "猫咪", "choices": ["猫咪", "小狗"], "input_mode": "choice",
                 "task": "选出意思。", "feedback": EXPLANATION}]}, **fields}


def practice(prompt, answer, *, context, mode="choice", task="空白を埋めてください。", choices=(), accepted=()):
    """A reviewed practice template."""
    quote = "（　）" if "（　）" in prompt else prompt[:1]
    start = prompt.index(quote)
    row = {"prompt": prompt, "answer": answer, "task": task, "input_mode": mode,
           "choices": list(choices) if mode != "text" else [], "strict": True, "feedback": REQUEST,
           "practice": {"schema_version": 1,
                        "task_family": "contextual_completion" if mode == "choice" else "form_transformation",
                        "context_id": context, "scaffold": "recognition" if mode == "choice" else "cued",
                        "target_spans": [{"start": start, "end": start + len(quote), "quote": quote}],
                        "background_ids": [], "reviewed": True}}
    if accepted:
        row["accepted_answers"] = list(accepted)
    return row


def grammar_lesson(templates, cid):
    return {"id": cid, "revision": "v1", "family": "grammar", "title": "请求", "abilities": ["application"],
            "depends_on": [], "instruction": {"rule": "向对方提出请求。", "example": "窓を開けてください。"},
            "question_templates": templates}


def two_steps():
    """A grammar lesson with two reviewed practice templates."""
    return grammar_lesson({
        "grammar_cloze": [practice("窓を開けて（　）。", "ください", context="window", choices=["ください", "います"])],
        "grammar_transform": [practice("ドアを閉める → 丁寧な依頼", "ドアを閉めてください。", context="door",
                                       mode="text", task="只写变换后的请求句。",
                                       accepted=["ドアをしめてください。"])]}, "grammar:synthetic-guide:steps")


def typed(answer="ドアを閉めてください。", *, accepted=None):
    if accepted is None:
        accepted = ["ドアをしめてください。"] if answer == "ドアを閉めてください。" else []
    return grammar_lesson({"grammar_transform": [practice("ドアを閉める → 丁寧な依頼", answer, context="door",
                                                          mode="text", task="只写变换后的请求句。",
                                                          accepted=accepted)]},
                          "grammar:synthetic-guide:typed")


def blocks():
    return grammar_lesson({"grammar_reorder": [practice("ドアを閉める → 丁寧な依頼", "ドアを閉めてください。",
                                                        context="door", mode="reorder", task="组成请求句。",
                                                        choices=["ドアを", "閉めて", "ください。"])]},
                          "grammar:synthetic-guide:blocks")


# --- states -----------------------------------------------------------------------------------------------

@pytest.fixture
def app(learning_app):
    return learning_app


def enrol(app, lesson, *, orientation=None, familiar=True):
    if orientation is not None:
        course_line.set_orientation(app, orientation)
    app.store.set_setting(LEARNING_PREFS, {"enabled": list(lesson["question_templates"])})
    app.learning_store.enroll(lesson, now=NOW)
    if familiar:
        app.learning_store.set_initial_familiarity(lesson["id"], {a: "new" for a in lesson["abilities"]})


def show(app, cid):
    """Draw the lesson's teaching step from what is saved, as the line does."""
    app.show_learning_instruction(app.learning_store.get_item(cid))
    return course_line.guide_question(app)


def saved(app, cid):
    return app.learning_store.get_item(cid)


def writes(log):
    """The teaching writes of a store-call log."""
    return course_line.calls(log, "advance_instruction", "advance_guided_sequence")


def record_writes(app, monkeypatch, log=None, fail=None):
    log = [] if log is None else log
    real = app.learning_store.advance_instruction
    seen = []

    def advance(*args, **kwargs):
        seen.append(deepcopy(course_line.guide_draft(app)))
        if fail is not None:
            raise fail
        return real(*args, **kwargs)
    course_line.record_store_calls(app, monkeypatch, "advance_instruction", "advance_guided_sequence",
                                   "instruction_item", log=log, answers={"advance_instruction": advance})
    return log, seen


# --- the introduction page's buttons ------------------------------------------------------------------------

def test_old_intro_controls_cannot_start_another_lesson_or_replay_after_a_redraw(app, monkeypatch):
    first, second = word_lesson(), word_lesson("word:synthetic-guide:other")
    for lesson in (first, second):
        enrol(app, lesson)
    show(app, first["id"])
    start = course_line.control(app, "开始练习")
    later = course_line.control(app, "稍后再学")
    show(app, first["id"])
    replaced = course_line.control(app, "开始练习")
    log = course_line.record_entries(app, monkeypatch, real=False, names=("continue_added_learning", "leave_learning"))
    start.on_press(start)
    assert saved(app, first["id"])["stage"] == "intro"
    show(app, second["id"])
    for old in (start, later, replaced):
        old.on_press(old)
    assert not log and saved(app, second["id"])["stage"] == "intro"
    current = course_line.press(app, "开始练习")
    current.on_press(current)
    assert len(log) == 1 and saved(app, second["id"])["stage"] == "bridge"
    assert not app.learning_store.history()


def test_intro_busy_keeps_explanation_and_allows_one_retry(app, monkeypatch):
    import sqlite3

    lesson = word_lesson()
    enrol(app, lesson)
    show(app, lesson["id"])
    alerts = []
    monkeypatch.setattr(app, "alert", alerts.append)
    log = course_line.record_entries(app, monkeypatch, real=False, names=("continue_added_learning",))
    with monkeypatch.context() as busy:
        def locked(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")
        busy.setattr(app.learning_store, "advance_instruction", locked)
        start = course_line.press(app, "开始练习")
    assert "数据库正忙" in alerts[-1] and not log and saved(app, lesson["id"])["stage"] == "intro"
    start.on_press(start)
    assert len(log) == 1 and saved(app, lesson["id"])["stage"] == "bridge"


def test_start_practice_bridges_plain_lesson_directly_without_guide(app, monkeypatch):
    """开始练习 (plain lesson, primary): writes bridge (skip_guide=True) and hands back without learning_guide."""
    course_line.record_controls(monkeypatch)
    lesson = word_lesson()
    enrol(app, lesson)
    show(app, lesson["id"])
    assert course_line.page(app) == ("learning_intro", "初次学习")
    assert ("button", "开始练习", {"primary": True}) in course_line.page_made_with(app)
    log, _ = record_writes(app, monkeypatch)
    course_line.record_entries(app, monkeypatch, real=False, log=log, names=("continue_added_learning",))
    course_line.press(app, "开始练习")
    assert course_line.calls(log, "advance_instruction", "continue_added_learning") == [
        ("advance_instruction", (lesson["id"], "bridge"),
         {"fair_new": False, "instruction_scope": None, "skip_guide": True,
          "expected_introduction_id": saved(app, lesson["id"])["introduction_id"]}),
        ("continue_added_learning", (), {})]
    assert saved(app, lesson["id"])["stage"] == "bridge"
    assert app.page != "learning_guide"
    assert app.learning_store.history() == []


def test_start_practice_bridges_practice_lesson_directly_without_freezing_guide_sequence(app, monkeypatch):
    """开始练习 (practice templates, primary): bridges directly without entering learning_guide or freezing
    guide_sequence."""
    course_line.record_controls(monkeypatch)
    lesson = two_steps()
    enrol(app, lesson)
    show(app, lesson["id"])
    assert ("button", "开始练习", {"primary": True}) in course_line.page_made_with(app)
    log, _ = record_writes(app, monkeypatch)
    course_line.record_entries(app, monkeypatch, real=False, log=log, names=("continue_added_learning",))
    course_line.press(app, "开始练习")
    assert [(name, args[1]) for name, args, _ in writes(log)] == [("advance_instruction", "bridge")]
    assert saved(app, lesson["id"])["stage"] == "bridge"
    assert "guide_sequence" not in saved(app, lesson["id"])["checkpoint"]
    assert course_line.calls(log, "continue_added_learning") == [("continue_added_learning", (), {})]


def test_later_leaves_the_line_and_writes_nothing(app, monkeypatch):
    """稍后再学 calls leave_learning with the button; nothing is written."""
    lesson = word_lesson()
    enrol(app, lesson)
    log, _ = record_writes(app, monkeypatch)
    course_line.watch(app, monkeypatch, names=("leave_learning",), log=log)
    show(app, lesson["id"])
    del log[:]
    widget = course_line.press(app, "稍后再学")
    assert course_line.calls(log, "leave_learning", "advance_instruction") == [("leave_learning", (widget,), {})]


def test_the_prerequisite_note_opens_its_page_and_back_to_teaching_draws_the_same_lesson(app, monkeypatch):
    """还不熟悉接续？ (compact) opens 接续说明 with each line of the note as a point; 返回讲解 (primary) draws the
    teaching step of the lesson the pages are about."""
    course_line.record_controls(monkeypatch)
    lesson = word_lesson(instruction={"rule": "合成词汇说明。", "example": "猫がいます。",
                                      "prerequisite": "先学甲\n先学乙"})
    enrol(app, lesson)
    show(app, lesson["id"])
    assert ("button", "还不熟悉接续？", {"compact": True}) in course_line.page_made_with(app)
    course_line.press(app, "还不熟悉接续？")
    assert course_line.page(app) == ("learning_prerequisite", "接续说明")
    assert {"先学甲", "先学乙"} <= {text.lstrip("• ") for text in course_line.texts(app)}
    assert ("button", "返回讲解", {"primary": True}) in course_line.page_made_with(app)
    log = course_line.watch(app, monkeypatch, names=("show_learning_instruction",), real=False)
    course_line.press(app, "返回讲解")
    assert course_line.calls(log, "show_learning_instruction") == [
        ("show_learning_instruction", (course_line.taught_item(app),), {})]


def test_a_focused_reading_lesson_folds_its_explanation_and_the_toggle_writes_nothing(app, monkeypatch):
    """A word taught for its reading only: the explanation is folded behind 展开讲解 (compact); pressing shows
    it and names the button 收起讲解, pressing again folds it; nothing is written."""
    course_line.record_controls(monkeypatch)
    lesson = word_lesson(abilities=["reading"], question_templates={"vocab_reading": [
        {"prompt": "猫", "answer": "ねこ", "choices": [], "input_mode": "text", "task": "写出读音。",
         "feedback": EXPLANATION}]})
    enrol(app, lesson)
    show(app, lesson["id"])
    assert app.page == "learning_intro"
    assert ("button", "展开讲解", {"compact": True}) in course_line.page_made_with(app)
    folded = course_line.texts(app)
    log, _ = record_writes(app, monkeypatch)
    toggle = course_line.press(app, "展开讲解")
    assert toggle.text == "收起讲解" and "• 合成词汇说明。" in course_line.texts(app)
    toggle.on_press(toggle)
    assert toggle.text == "展开讲解" and course_line.texts(app) == folded
    assert writes(log) == []


# --- legacy persisted stage=guide records auto-bridge seamlessly -------------------------------------------

@pytest.mark.parametrize("make", [word_lesson, two_steps, typed, blocks],
                         ids=["word", "two_steps", "typed", "blocks"])
def test_legacy_guide_lessons_auto_bridge_without_opening_guide_page(app, monkeypatch, make):
    lesson = make()
    enrol(app, lesson)
    app.learning_store.advance_instruction(lesson["id"], "intro_done", now=NOW)
    assert saved(app, lesson["id"])["stage"] == "guide"
    log = course_line.record_entries(app, monkeypatch, real=False, names=("continue_added_learning",))
    show(app, lesson["id"])
    assert saved(app, lesson["id"])["stage"] == "bridge"
    assert app.page != "learning_guide"
    assert course_line.calls(log, "continue_added_learning") == [("continue_added_learning", (), {})]
    assert app.learning_store.history() == []


def test_legacy_guide_pitch_and_reopened_draft_auto_bridge_with_zero_fake_reviews(app, monkeypatch):
    lesson = pitch_lesson()
    app.learning_store.enroll(lesson, now=NOW)
    app.learning_store.advance_instruction(lesson["id"], "intro_done", now=NOW)
    app.learning_store = LearningStore(app.store)
    log = course_line.record_entries(app, monkeypatch, real=False, names=("continue_added_learning",))
    show(app, lesson["id"])
    assert saved(app, lesson["id"])["stage"] == "bridge"
    assert app.page != "learning_guide"
    assert course_line.calls(log, "continue_added_learning") == [("continue_added_learning", (), {})]
    assert app.learning_store.history() == []
    assert not any(unit["review_count"] for unit in saved(app, lesson["id"])["units"])
