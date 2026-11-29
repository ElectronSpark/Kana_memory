"""Unit tests for CourseQueueService and context_support (Design 13 S7.7c)."""
from __future__ import annotations

from kanamemory.course_line.context_support import build_context_support_data
from kanamemory.course_line.queue import CourseQueueService
from support.learning_store_fixtures import START, item, question, stores


def test_course_queue_service_plans_queues_and_replaces(stores):
    store, learning = stores
    lesson = item(title="〜ている")
    learning.enroll(lesson, now=START)
    svc = CourseQueueService(store, learning)
    # No withdrawn items yet -> 0 exchanged
    assert svc.replace_withdrawn_questions() == 0
    # Prepare replacement returns None when nothing is blocked
    assert svc.prepare_replacement(question_ids=()) is None
    # Queueing with an explicit prebuilt plan appends to learning_store
    q = question(qid="q-svc-1")
    svc.queue_questions(
        lesson,
        plans_fn=lambda _item: [(None, q)],
    )
    assert learning.get_question("q-svc-1") is not None


def test_build_context_support_data_filters_probe_and_formats_glosses(stores, monkeypatch):
    from kanamemory import question_support

    store, learning = stores
    q = {
        "id": "q1",
        "kind": "grammar_meaning",
        "target_id": "word:target",
        "prompt": "本を読む",
        "context_hint": "日常对话",
        "background_glosses": [
            {"target_id": "word:target", "surface": "本", "meaning": "书", "start": 0, "end": 1},
            {"target_id": "word:other", "surface": "読む", "meaning": "读", "start": 2, "end": 4},
        ],
    }
    monkeypatch.setattr(question_support, "learning_question_display", lambda question: question)
    normal = build_context_support_data(store, learning, q, known=set(), probe=False)
    assert normal.context_hint == "日常对话"
    assert normal.gloss_text == "本：书 · 読む：读"
    assert normal.gloss_study_ranges == ((0, 1), (6, 8))

    probed = build_context_support_data(store, learning, q, known=set(), probe=True)
    assert probed.gloss_text == "読む：读"
    assert probed.gloss_study_ranges == ((0, 2),)
