"""Unit tests for records display builders and RecordsService (Design 13 S7.6b)."""
from __future__ import annotations

from datetime import timezone
import json

from kanamemory.content_availability import AVAILABLE
from kanamemory.records import display
from kanamemory.records.service import RecordsService
from support.learning_store_fixtures import START, item, question, stores


def test_short_reply_in_archive_uses_only_the_original_sound_first_choice():
    from kanamemory.records.service import archive_answer_text

    q = dict(id="q", target_id="g", kind="grammar_audio_meaning", input_mode="choice",
             audio_text="本です。", choices=["书", "水"])
    presentation = dict(audio_used=True, options_before_audio=False, reply_before_choices="unlisted")
    result = dict(answered_text="水", outcome="incorrect", presentation=presentation)
    row = dict(question=q, lane="course", question_id="q", content_id="g", answered_text="水", result=result)
    assert archive_answer_text(row) == "水"
    assert "说法未收录，不判对错" in archive_answer_text(row, include_short_reply=True)
    for invalid in (dict(row, question_id="other"), dict(row, content_id="other"),
                    dict(row, result=None), dict(row, result=dict(result, answered_text="书")),
                    dict(row, question=dict(q, choices=["书"])), dict(row, result=dict(result, outcome="revealed")),
                    dict(row, result=dict(result, presentation=dict(presentation, options_before_audio=True))),
                    dict(row, result=dict(result, presentation=dict(presentation, audio_used=1)))):
        assert archive_answer_text(invalid, include_short_reply=True) == "水"


def test_archive_projection_does_not_substitute_an_answer_or_grade_when_history_is_incomplete(monkeypatch):
    from kanamemory import pitch_practice as pitch
    from kanamemory.records.service import archive_answer_text
    from support.pitch_practice_support import question as pitch_question

    q = pitch_question(mode="pitch_identify")
    draft = pitch.set_selection(q, pitch.initial_draft(q), "mora_count", 2)
    entered = pitch.set_selection(q, draft, "accent", 0)["answer"]

    def unexpected_grade(*args):
        raise AssertionError("Archive must not be regraded")

    monkeypatch.setattr(pitch, "grade_answer", unexpected_grade)
    row = dict(lane="course", question=q, answered_text=entered, correct=None)
    assert archive_answer_text(row) == "2 拍 · 0 型"
    assert row["correct"] is None and row["answered_text"] == entered
    assert archive_answer_text(dict(row, answered_text=None)) == "没有保存作答内容。"
    for invalid in (dict(row, answered_text=entered[:-1]), dict(row, question={})):
        assert "无法还原" in archive_answer_text(invalid)
    assert archive_answer_text(dict(row, lane="main", answered_text="a")) == "a"
    assert archive_answer_text(dict(row, question=dict(input_mode="text"), answered_text="きょう")) == "きょう"

    from kanamemory.records.service import course_history_response
    snapshot = dict(q, id="frozen")
    event = dict(answered_text=entered, snapshot_json=json.dumps(snapshot), question_id="frozen",
                 content_id=q["target_id"], ability=q["ability"], kind=q["kind"], outcome="incorrect")
    assert course_history_response(event) == "2 拍 · 0 型"
    assert not course_history_response(dict(event, answered_text=entered[:-1]))
    for key in ("question_id", "content_id", "ability", "kind", "snapshot_json"):
        assert not course_history_response(dict(event, **{key: "other"}))
    for outcome in ("revealed", "cancelled", "invalid", "device_failure"):
        assert not course_history_response(dict(event, outcome=outcome))


def test_build_records_page_model_empty_and_populated():
    empty = display.build_records_page_model(
        {"items": [], "total": 0, "reviewed": 0, "due": 0, "offset": 0, "limit": 12, "has_previous": False, "has_next": False},
        [],
        tz=timezone.utc,
    )
    assert empty.empty_text == "还没有加入课程学习。"
    assert empty.pagination is None

    populated = display.build_records_page_model(
        {
            "items": [
                {
                    "id": "grammar:1",
                    "title": "〜ている",
                    "family": "grammar",
                    "stage": "done",
                    "availability": AVAILABLE,
                    "units": [
                        {
                            "ability": "understanding",
                            "suspended": 0,
                            "has_pending": True,
                            "question_enabled": True,
                            "prerequisite_blocked": False,
                            "awaiting_rating": False,
                            "due": True,
                            "review_count": 1,
                            "practice_due_at_utc": "2026-11-28T01:02:03+00:00",
                            "due_at_utc": "2026-11-29T01:02:03+00:00",
                            "latest_rating": {"rating": 3, "occurred_at_utc": "2026-11-27T01:02:03+00:00"},
                        }
                    ],
                }
            ],
            "total": 13,
            "reviewed": 1,
            "due": 1,
            "offset": 0,
            "limit": 12,
            "has_previous": False,
            "has_next": True,
        },
        [{"content_id": "grammar:1", "question": {"prompt": "题干"}, "answered_text": "答", "at": "2026-11-28T00:00:00+00:00"}],
        tz=timezone.utc,
    )
    assert populated.empty_text is None
    assert len(populated.observations) == 1 and populated.observations[0].title == "题干"
    assert populated.items[0].units[0].title_line == "理解 · 现在可练"
    assert populated.items[0].units[0].action_label == "暂停"
    assert populated.pagination is not None and populated.pagination.next_offset == 12


def test_records_service_load_and_suspend(stores):
    store, learning = stores
    learning.enroll(item(title="〜ている"), now=START)
    learning.append_questions(question(), now=START)
    svc = RecordsService(store, learning)
    offset, model = svc.load_page(0)
    assert offset == 0 and len(model.items) == 1
    svc.set_suspended(item()["id"], "understanding", True)
    _, model2 = svc.load_page(0)
    assert "已暂停" in model2.items[0].units[0].title_line
