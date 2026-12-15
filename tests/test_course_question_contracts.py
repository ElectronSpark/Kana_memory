"""State and draft contracts independent of native controls and the learner's store."""
from types import SimpleNamespace

import pytest

from kanamemory.course_line.listening import ListeningView, Recovery, Stage


@pytest.mark.parametrize("preview", [False, True])
def test_only_saved_audio_unlocks_a_choice_and_write_retry_wins_over_reading(preview):
    view = ListeningView.restore({}, heard=False)
    assert view.stage is Stage.HIDDEN
    assert view.failed(save=True, day0=True) is view
    assert view.failed(save=False, day0=True, reading_available=True) is view
    view = view.failed(save=False, day0=False, reading_available=True)
    assert view.recovery is Recovery.READING
    if preview:
        view = view.preview_saved()
        assert view.stage is Stage.PREVIEW and view.recovery is Recovery.READING
    waiting = view.failed(save=True, day0=False)
    assert waiting.stage is (Stage.PREVIEW if preview else Stage.SAVING)
    assert waiting.recovery is Recovery.RETRY
    assert waiting.preview_saved() is waiting
    assert waiting.failed(save=False, day0=False, reading_available=True) is waiting
    heard = waiting.playback_saved(reply_prompt="听到了什么？")
    assert heard.recovery is Recovery.NONE
    assert heard.stage is (Stage.CHOICE if preview else Stage.REPLY)
    assert heard.playback_saved() is heard
    assert heard.failed(save=True, day0=False) is heard
    ready = heard.finish_reply()
    assert ready.stage is Stage.CHOICE and ready.cue == (not preview)
    assert ready.playback_saved(reply_prompt="again") is ready


def test_restore_never_infers_a_hearing_from_preview_or_a_new_first_play_from_a_legacy_mark():
    assert ListeningView.restore({"options_before_audio": True}, heard=False).stage is Stage.PREVIEW
    for draft in ({"options_before_audio": False}, {"reply_prompt_seen": True}):
        view = ListeningView.restore(draft, heard=False)
        assert not view.first_play
        assert view.playback_saved(reply_prompt="again").stage is Stage.CHOICE
    for draft in ({}, {"reply_before_choices": {}}, {"reply_prompt_seen": True}):
        saved = ListeningView.restore(draft, heard=True)
        assert saved.stage is Stage.CHOICE and saved.cue == bool(draft)
        assert saved.playback_saved() is saved


def bound_question(monkeypatch, store):
    from kanamemory import course_answer_runtime as answers
    from kanamemory.course_line.answer_model import AnswerSession

    question = {"id": "test", "kind": "test"}
    app = SimpleNamespace(page="learning_question")
    answers.set_status_label(app, object())
    answers.set_session(app, AnswerSession(question=question, state={"answer": "a"}, parts=["日"], used=[1]))
    monkeypatch.setattr(answers, "service", lambda app: store)
    return app, answers.QuestionBinding(app, question, answers.status_label(app))


def test_redrawing_the_same_object_invalidates_every_old_editor(monkeypatch):
    from kanamemory import course_answer_runtime as answers, course_draft_runtime as drafts
    from kanamemory.course_line.answer_model import EditKept

    app, old = bound_question(monkeypatch, object())
    field = SimpleNamespace(value="lost", kana_script="katakana")
    answers.set_input_control(app, field)
    answers.set_status_label(app, object())
    old.save_script(field)
    old.submit_blocks(enabled=True)
    assert isinstance(old.edit_blocks(None), EditKept)
    assert not old.save_cloze({"answer": "lost"})
    assert not old.submit("lost")
    old.guard(lambda w: pytest.fail("stale tap"))()
    answers.set_input_control(app, object())
    drafts.save_input(app, field, labels={}, notice=lambda busy: pytest.fail("stale field"))
    assert answers.answer_session(app).state == {"answer": "a"}


@pytest.mark.parametrize("receipt", [False, {"status": "answered"}, {"result": {"correct": True}}])
def test_cloze_rejects_unsaved_or_already_graded_edits(monkeypatch, receipt):
    from kanamemory import course_answer_runtime as answers

    store = SimpleNamespace(save_draft=lambda *args: receipt)
    app, bound = bound_question(monkeypatch, store)
    updated = {"answer": "b", "slots": ["b", ""]}
    assert not bound.save_cloze(updated)
    assert answers.answer_session(app).state == {"answer": "a"}
    store.save_draft = lambda *args: {"status": "pending"}
    assert bound.save_cloze(updated)
    updated["slots"].clear()
    assert answers.answer_session(app).state["slots"] == ["b", ""]


def test_block_submission_reads_the_latest_durable_positions(monkeypatch):
    from kanamemory import course_answer_runtime as answers
    from kanamemory.course_line.answer_model import Edited, EditFailed

    saved = {"parts": ["日", "日"], "used": [1, 0]}
    store = SimpleNamespace(edit_parts=lambda *args: Edited(saved))
    app, bound = bound_question(monkeypatch, store)
    sent = []
    app.submit_learning_answer = lambda value, question_id: sent.append((value, question_id))
    bound.submit_blocks(enabled=False)
    bound.edit_blocks(0)
    store.edit_parts = lambda *args: EditFailed(ValueError())
    bound.edit_blocks(None)
    assert answers.answer_session(app).used == [1, 0]
    bound.submit_blocks(enabled=True)
    assert sent == [("日日", "test")]
