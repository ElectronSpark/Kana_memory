"""Unit tests for records display builders and RecordsService (Design 13 S7.6b)."""
from __future__ import annotations

from datetime import timezone

from kanamemory.content_availability import AVAILABLE
from kanamemory.records import display
from kanamemory.records.service import RecordsService
from support.learning_store_fixtures import START, item, question, stores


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
