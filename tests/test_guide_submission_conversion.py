"""Guided reading converts only at submission, retaining resumable draft state.

Synthetic controls exercise the production answer controller and temporary
SQLite store. Native keyboard/layout behavior is a separate verification layer.
"""
from copy import deepcopy
from types import MethodType
from unittest.mock import Mock

import pytest

from kanamemory import ui_components
from kanamemory.app import KanaMemory
from kanamemory.feedback_lifecycle import FeedbackLifecycleMixin
from kanamemory.learning_questions import build_learning_question
from kanamemory.learning_store import LearningStore, validate_backup_rows
from support.app_fixtures import question_app, setup_app
from support.fake_ui import View, descendants, text_of
from support.learning_fixtures import LEARNING_PREFS, NOW, click, learning_app
from support import course_support as _cs


def synthetic_lesson():
    def template(prompt, answer, context, mode, choices):
        return {
            "prompt": prompt,
            "task": "写出目标词读音。" if mode == "text" else "选出目标词写法。",
            "answer": answer, "accepted_answers": [answer], "input_mode": mode,
            "choices": choices, "strict": True, "feedback": "合成测试说明。",
            "practice": {
                "schema_version": 1,
                "task_family": "contextual_reading" if mode == "text" else "contextual_orthography",
                "context_id": context,
                "scaffold": "retrieval" if mode == "text" else "recognition",
                "target_spans": [{"start": 0, "end": 1, "quote": prompt[:1]}],
                "background_ids": [], "reviewed": True,
            },
        }

    return {
        "id": "word:synthetic-guide-conversion", "revision": "synthetic-conversion-v1",
        "family": "word", "title": "猫", "reading": "ねこ", "meaning": "猫",
        "abilities": ["use", "reading"], "depends_on": [],
        "instruction": {"rule": "合成词汇说明。", "example": "猫がいます。"},
        "question_templates": {
            "vocab_orthography": [template("ねこがいます。", "猫", "synthetic-a", "choice", ["猫", "犬"])],
            "vocab_reading": [template("猫が寝ています。", "ねこ", "synthetic-b", "text", [])],
        },
    }


def mount_saved_guide(app, content_id):
    """Use the real controller without loading the whole course presentation."""
    _cs.set_taught_item(app, app.learning_store.get_item(content_id))
    checkpoint = _cs.taught_item(app)["checkpoint"]
    _cs.set_guide_question(app, checkpoint["guide_question"])
    app._learning_guide_result = ui_components.col()
    app._page_scroll = None
    app.screen("learning_guide", "跟着做")
    app.body.add(*app._learning_guide_controls(_cs.guide_question(app), checkpoint["guide_draft"]),
                 app._learning_guide_result)
    if checkpoint.get("guide_answer") is not None:
        app.render_learning_guide_result(checkpoint["guide_correct"])
    return app._learning_guide_context


@pytest.fixture
def guided(learning_app):
    app = learning_app
    item = synthetic_lesson()
    app.store.set_setting(LEARNING_PREFS, {"enabled": list(item["question_templates"])})
    app.learning_store.enroll(item, now=NOW)
    app.learning_store.set_initial_familiarity(item["id"], {"use": "new", "reading": "new"})
    app.learning_store.advance_instruction(item["id"], "intro_done", now=NOW)
    sequence = [build_learning_question(item, kind, guided=True)
                for kind in ("vocab_orthography", "vocab_reading")]
    app.learning_store.advance_instruction(item["id"], "guide", now=NOW, state={
        "guide_sequence": sequence, "guide_index": 1,
        "guide_completed_ids": [sequence[0]["id"]], "guide_question": sequence[1],
        "guide_draft": {"demonstration_open": True, "custom_note": "synthetic-note"},
    })
    mount_saved_guide(app, item["id"])
    return app, item


@pytest.mark.parametrize("locked", [False, True])
def test_guide_reorder_uses_only_movable_positions_and_waits_for_checkpoint(guided, monkeypatch, locked):
    import sqlite3
    from kanamemory import course_teaching_runtime as teaching
    app, _ = guided
    q = dict(_cs.guide_question(app), kind="grammar_reorder", input_mode="reorder",
             prompt="はい、 ＿＿ ＿＿", choices=["わかりました。", "はい、", "はい、"])
    _cs.set_guide_question(app, q)
    writer = Mock()
    monkeypatch.setattr(teaching.CourseTeaching, "checkpoint_guide", writer)
    def mount(draft):
        app._learning_guide_controls(q, draft)
        return app._learning_guide_context
    old = mount({})
    assert old["composition"].text == "はい、 ＿＿ ＿＿" and not old["submit"].enabled
    end, same = old["choices"]
    writer.side_effect = sqlite3.OperationalError("database is locked") if locked else ValueError("busy")
    same.on_press(same)
    writer.assert_called_once()
    assert ("这一步尚未保存" if locked else "暂未保存") in old["status"].text
    assert not old["draft"] and same.enabled
    writer.side_effect = None
    same.on_press(same)
    assert old["draft"]["used"] == [2] and not same.enabled and end.enabled
    saved = writer.call_args.args[1]["guide_draft"]
    current = mount(saved)
    end.on_press(end)
    assert writer.call_count == 2
    assert current["composition"].text == "はい、 はい、 ＿＿" and not current["submit"].enabled
    last = current["choices"][0]
    last.on_press(last)
    assert current["draft"]["used"] == [2, 0] and current["submit"].enabled
    undo = current["undo"]
    undo.on_press(undo)
    assert current["draft"]["used"] == [2] and not current["submit"].enabled


def enter(app, value):
    context = app._learning_guide_context
    click(app, "罗马音")
    context["input"].value = value
    context["input"].on_change(context["input"])
    return context


def checkpoint(app, item):
    return app.learning_store.get_item(item["id"])["checkpoint"]


def assert_exposure_only(app, item, before_units):
    assert app.learning_store.get_item(item["id"])["units"] == before_units
    assert app.learning_store.history() == []
    assert app.learning_store.get_item(item["id"])["stage"] == "guide"
    validate_backup_rows(app.store._db)


@pytest.mark.parametrize("raw,normalized,correct", [
    ("neko", "ねこ", True),
    ("NEKO", "ねこ", True),
    ("ねko", "ねこ", True),
    ("inu", "いぬ", False),
    ("ねこ", "ねこ", True),
])
def test_complete_answer_saves_one_consistent_submission_without_formal_scoring(guided, raw, normalized, correct):
    app, item = guided
    before_units = deepcopy(app.learning_store.get_item(item["id"])["units"])
    frozen = deepcopy(_cs.guide_question(app))
    context = enter(app, raw)
    assert checkpoint(app, item)["guide_draft"]["answer"] == raw
    assert context["submit"].enabled
    click(app, "提交")
    saved = checkpoint(app, item)
    assert saved["guide_answer"] == saved["guide_draft"]["answer"] == normalized
    assert saved["guide_correct"] is correct
    assert saved["guide_question"] == frozen
    assert saved["guide_draft"]["demonstration_open"] is True
    assert saved["guide_draft"]["custom_note"] == "synthetic-note"
    assert context["draft"] == saved["guide_draft"]
    assert context["locked"] is correct
    assert context["input"].enabled is not correct
    assert_exposure_only(app, item, before_units)


@pytest.mark.parametrize("first", ["", "inu"])
def test_guide_retries_current_input_after_lock_instead_of_grading_previous_text(guided, monkeypatch, first):
    import sqlite3
    from kanamemory import course_teaching_runtime as teaching
    app, item = guided
    if first:
        enter(app, first)
    before = deepcopy(checkpoint(app, item))
    with monkeypatch.context() as patch:
        patch.setattr(teaching.CourseTeaching, "checkpoint_guide",
                      Mock(side_effect=sqlite3.OperationalError("database is locked")))
        context = enter(app, "neko")
        assert context["submit"].enabled
        click(app, "提交")
        assert "这一步尚未保存" in context["status"].text
        assert checkpoint(app, item) == before and context["input"].value == "neko"
    click(app, "提交")
    assert checkpoint(app, item)["guide_answer"] == "ねこ"
    assert "pending_input" not in context


def test_guide_restores_script_and_raw_text_together(guided):
    app, item = guided
    enter(app, "neko")
    click(app, "あいう")
    saved = checkpoint(app, item)["guide_draft"]
    assert saved["kana_script"] == "katakana" and saved["answer"] == "neko"
    validate_backup_rows(app.store._db)
    context = mount_saved_guide(app, item["id"])
    assert context["input"].kana_script == "katakana"
    click(app, "提交")
    assert checkpoint(app, item)["guide_answer"] == "ネコ"


def test_wrong_romaji_can_be_edited_and_resubmitted_after_reopening(guided):
    app, item = guided
    before_units = deepcopy(app.learning_store.get_item(item["id"])["units"])
    enter(app, "inu")
    click(app, "提交")
    app.learning_store = LearningStore(app.store)
    context = mount_saved_guide(app, item["id"])
    assert context["input"].value == "いぬ"
    assert not context["locked"]
    assert "合成测试说明。" in text_of(app._learning_guide_result)
    enter(app, "neko")
    assert checkpoint(app, item)["guide_answer"] is None
    click(app, "提交")
    assert checkpoint(app, item)["guide_correct"] is True
    assert checkpoint(app, item)["guide_answer"] == checkpoint(app, item)["guide_draft"]["answer"] == "ねこ"
    assert_exposure_only(app, item, before_units)


@pytest.mark.parametrize("raw", ["nek", "neko"])
def test_unsent_raw_draft_and_question_survive_reopening(guided, raw):
    app, item = guided
    before_units = deepcopy(app.learning_store.get_item(item["id"])["units"])
    old = enter(app, raw)
    before = deepcopy(checkpoint(app, item))
    app.learning_store = LearningStore(app.store)
    current = mount_saved_guide(app, item["id"])
    assert current["input"].value == raw
    assert current["input"].readonly is False
    assert checkpoint(app, item) == before
    old["input"].value = "stale"
    old["input"].on_change(old["input"])
    old["submit"].on_press(old["submit"])
    assert checkpoint(app, item) == before
    click(app, "提交")
    if raw == "nek":
        assert "请补全罗马音" in current["status"].text
        assert checkpoint(app, item) == before
    else:
        assert checkpoint(app, item)["guide_correct"] is True
        assert checkpoint(app, item)["guide_draft"]["answer"] == "ねこ"
    assert_exposure_only(app, item, before_units)


@pytest.mark.parametrize("raw", ["nek", "neko"])
def test_feedback_round_trip_keeps_raw_draft_and_live_submission_controls(guided, raw):
    app, item = guided
    context = enter(app, raw)
    before = deepcopy(checkpoint(app, item))
    before_units = deepcopy(app.learning_store.get_item(item["id"])["units"])
    original = app.body
    app.content_slot = View(original)
    app.title_label = View(text="跟着做")
    app._view_key = ("continue_learning", None)
    app._feedback_return_stack = []
    app._ink_revision = app._audio_serial = 0
    app._sync_back_handler = Mock()
    app._capture_page = MethodType(KanaMemory._capture_page, app)
    for name in ("begin_page_feedback", "return_from_feedback", "_restore_feedback_page"):
        setattr(app, name, MethodType(getattr(FeedbackLifecycleMixin, name), app))

    def render_editor(*args):
        app.screen("report_editor", "记录反馈", View())
        app.content_slot.clear()
        app.content_slot.add(app.body)

    app.render_feedback_editor = render_editor
    app.begin_page_feedback(screenshot=b"synthetic-screenshot")
    assert app.page == "report_editor"
    _cs.set_guide_question(app, {"id": "unrelated-report-view"})
    app.return_from_feedback()
    assert app.page == "learning_guide"
    assert app.content_slot.children == [original]
    assert context["input"] in list(descendants(app.content_slot))
    assert context["input"].value == raw
    assert checkpoint(app, item) == before
    assert app._feedback_return_stack == []
    context["submit"].on_press(context["submit"])
    if raw == "nek":
        assert "请补全罗马音" in context["status"].text
        assert checkpoint(app, item) == before
    else:
        assert checkpoint(app, item)["guide_correct"] is True
        assert checkpoint(app, item)["guide_draft"]["answer"] == "ねこ"
    assert_exposure_only(app, item, before_units)
