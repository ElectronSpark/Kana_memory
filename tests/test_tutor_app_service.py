"""Headless service, display and runtime tests for kanamemory.tutor (design 13, S7.4 A3).

Imports neither Toga nor fake UI widgets: exercises pure display helpers,
``TutorAppService`` backed by ``StudyStore(tmp_path)``, and read-only
``tutor_runtime`` guards directly.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import tutor_runtime as rt
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore
from kanamemory.tutor import display
from kanamemory.tutor.model import (
    TUTOR_BUSY_STATUS,
    TUTOR_CHAT_INVALID_STATUS,
    TUTOR_PAGES,
    TutorPageBinding,
    TutorRuntimeState,
)
from kanamemory.tutor.service import TutorAppService, presented_attempt, profile_target_ids
from kanamemory.tutor_memory import TutorMemoryStore
from kanamemory.tutor_store import AITutorStore


@pytest.mark.parametrize("source", ["ai", "tutor"])
def test_chat_assistance_checks_the_origin_and_the_saved_flags_before_exposure(source):
    tutor, practice = Mock(), Mock()
    service = TutorAppService(None, tutor_store_getter=lambda: tutor, ai_practice_store_getter=lambda: practice)
    origin = dict(source=source, question_id="row", target_id="word:book", after_answer=False)
    row = dict(id="row", question={"target_id": "word:book"}, status="pending", draft={"answer": "ほ"})
    store = practice if source == "ai" else tutor
    for stale in (None, dict(row, id="other"), dict(row, status="retired"),
                  dict(row, question={"target_id": "word:day"}), dict(row, result={"correct": True})):
        with pytest.raises(ValueError):
            service.mark_origin_assisted(origin, stale)
    store.save_draft.assert_not_called()
    store.save_draft.return_value = {"hint_used": True}
    with pytest.raises(ValueError):
        service.mark_origin_assisted(origin, row)
    tutor.mark_exposed.assert_not_called()
    store.save_draft.return_value = {"hint_used": True, "assisted": True}
    service.mark_origin_assisted(origin, row)
    store.save_draft.assert_called_with("row", {"answer": "ほ", "assisted": True, "hint_used": True})
    tutor.mark_exposed.assert_called_once_with("word:book")
    service.mark_origin_assisted(dict(origin, after_answer=True), dict(row, result={"correct": True}))
    service.mark_origin_assisted({"source": "general"}, None)
    tutor.mark_exposed.assert_called_once()


def test_structured_feedback_uses_only_frozen_display_labels_and_handles_missing_history():
    from kanamemory import pitch_practice as pitch
    from kanamemory.tutor.service import _profile_error_text
    from support.pitch_practice_support import perform, question

    q = question(mode="pitch_identify")
    draft = pitch.set_selection(q, pitch.initial_draft(q), "mora_count", 2)
    entered = pitch.set_selection(q, draft, "accent", 0)["answer"]
    evidence = SimpleNamespace(frozen_error_question=lambda *_: q)
    event = dict(prompt=q["prompt"], answered_text=entered, answer=q["answer"])
    shown = _profile_error_text(evidence, q["target_id"], event)
    assert "2 拍 · 0 型" in shown and "2 拍 · 1 型" in shown and "pp1:" not in shown
    q = question()
    attempted = perform(q, ["H", "H", "H"])["answer"]
    event = dict(prompt=q["prompt"], answered_text=attempted, answer=q["answer"])
    shown = _profile_error_text(evidence, q["target_id"], event)
    assert "きょ 高" in shown and "う 低" in shown and "pp1:" not in shown
    assert "无法显示对照" in _profile_error_text(evidence, "w", dict(event, answered_text=attempted[:-1]))
    missing = SimpleNamespace(frozen_error_question=lambda *_: None)
    for tag in ("cloze1:", "pp1:", "pp2:", "pp3:"):
        event = dict(prompt="例题", answered_text=tag + "broken", answer=tag + "broken")
        text = _profile_error_text(missing, "w", event)
        assert text.startswith("例题") and "无法显示对照" in text and tag not in text
    assert _profile_error_text(None, "w", dict(prompt="雨", answered_text="あむ", answer="あめ")) == "雨\nあむ → あめ"


def test_split_history_center_wait_and_loading_models():
    messages = [
        {"id": f"m{i}", "role": "user" if i % 2 == 0 else "assistant", "target_id": "word:a",
         "turn_id": f"t{i // 2}:{'user' if i % 2 == 0 else 'assistant'}"}
        for i in range(10)
    ]
    latest, previous = display.split_tutor_history(messages)
    assert len(latest) == 2 and len(previous) == 6
    assert display.tutor_message_targets({"target_id": "word:a", "related_target_ids": ["word:b"]}) == {"word:a", "word:b"}

    center_new = display.build_center_model({"entries": [], "chat_draft": "", "chat_context": None})
    assert center_new.primary_caption == "开始针对性练习" and center_new.show_resume_chat is False

    center_res = display.build_center_model({"entries": [{"status": "pending"}], "chat_draft": "问", "chat_context": None})
    assert center_res.primary_caption == "继续针对性练习" and center_res.show_resume_chat is True

    assert "休息" in display.build_wait_model({"wait_until": "2026-11-28T12:00:00Z"}).message
    assert "可用题目" in display.build_wait_model({}).message

    loading_next = display.build_loading_model("next")
    assert loading_next.title == "针对性练习" and loading_next.show_local_button is True
    loading_ask = display.build_loading_model("ask")
    assert loading_ask.title == "问 AI" and loading_ask.show_local_button is False
    assert "tutor_question" in TUTOR_PAGES and TUTOR_BUSY_STATUS and TUTOR_CHAT_INVALID_STATUS


def test_background_gloss_reorder_chat_and_model_routing_display():
    gloss = display.build_background_gloss_model(
        [
            {"target_id": "w1", "surface": "学生", "meaning": "学生"},
            {"target_id": "w2", "surface": "先生", "meaning": "老师"},
        ],
        known_ids={"w1"},
    )
    assert gloss is not None and gloss.text == "先生：老师" and gloss.study_ranges == ((0, 2),)
    assert display.build_background_gloss_model([{"target_id": "w1", "surface": "学生", "meaning": "学生"}], {"w1"}) is None

    reorder = display.build_reorder_model(["私", "は", "学生"], [0, 1], {"私": "私（わたし）"})
    assert reorder.composed_text == "私（わたし）は" and reorder.submit_text == "私は"
    assert [opt.enabled for opt in reorder.options] == [False, False, True]

    chat = display.build_chat_model(
        state={"chat_draft": "草稿"},
        origin={"source": "general", "question_id": ""},
        row=None,
        latest_messages=[],
        has_previous_history=False,
        memory_notice="已保存这次画像更新。",
    )
    assert chat.initial_draft == "草稿" and chat.initial_status == "已保存这次画像更新。"
    assert chat.show_diagnostic_button is True and chat.back_caption == "返回练习"

    needs, corr, native = display.should_request_model(
        {"harness": {"mode": "independent_check"}, "candidates": [{"candidate_id": "c1"}]},
        {"entries": [], "completed_count": 3},
        force_ai=False,
    )
    assert needs is False and corr is False and native is False

    exposed = display.collect_exposed_targets(
        {"target_id": "word:r"},
        {
            "target": {"id": "word:t"},
            "question": {"target_id": "word:q"},
            "learner_context": {
                "facts": [{"id": "word:f"}],
                "retrieval": [{"source": "saved_learning_content", "target_id": "word:f"}],
            },
        },
        {"target_id": "word:o"},
        "word:p",
    )
    assert exposed == {"word:r", "word:t", "word:q", "word:f", "word:o", "word:p"}


def test_tutor_service_unanswered_profile_and_notes(tmp_path):
    store = StudyStore(tmp_path)
    learning = LearningStore(store)
    tutor = AITutorStore(store)
    svc = TutorAppService(store, learning, tutor_store_getter=lambda: tutor)

    memory = TutorMemoryStore(store)
    eid = memory.record_message("req-1", "先给例子")
    memory.apply(
        "req-1",
        [{"operation": "upsert", "kind": "preference", "text": "先给简短例子", "target_ids": [], "evidence_ids": [eid], "replaces": []}],
        allowed_evidence=[eid],
        allowed_targets=[],
    )
    claim_id = memory.current()[0]["claim_id"]

    profile_model, exposed = svc.load_profile({"scope": {"targets": []}}, tutor.snapshot())
    assert len(profile_model.notes) == 1
    assert profile_model.notes[0].text == "先给简短例子"
    assert profile_model.notes[0].source_label == "待确认的观察"
    assert exposed == {}

    svc.correct_note(claim_id, "改正后的说明")
    profile_after, _ = svc.load_profile({"scope": {"targets": []}}, tutor.snapshot())
    assert profile_after.notes[0].text == "改正后的说明"
    assert profile_after.notes[0].source_label == "你的说明"

    assert profile_target_ids(store, {"scope": {"targets": [{"id": "word:x"}]}}, {"entries": []}) == ["word:x"]
    assert presented_attempt("tutor", {"id": "r1", "draft": {}}, {"tutor": "other"}) is True
    assert presented_attempt("learning", {"id": "r1", "draft": {}}, {"learning": "other"}) is False
    assert presented_attempt("learning", {"id": "r1", "draft": {}}, {"learning": "r1"}) is True
    assert svc.unanswered_rows() == []


def test_tutor_runtime_peek_helpers_do_not_mutate_bare_objects_and_cache_invalidates(tmp_path):
    bare = SimpleNamespace()
    assert rt.peek_page_binding(bare) is None
    assert rt.peek_runtime(bare) is None
    assert rt.current(bare) is None
    assert rt.answer_input(bare) is None
    assert rt.answer_state(bare) is None
    assert rt.status(bare) is None
    assert rt.chat_origin(bare) is None
    assert rt.chat_input(bare) is None
    assert rt.chat_status(bare) is None
    assert rt.loading_status(bare) is None
    assert rt.busy(bare) is False
    assert rt.request_id(bare) is None
    assert rt.request_intent(bare) is None
    assert rt.memory_notice(bare) == ""
    assert rt.peek_answer_draft(bare) is None
    assert rt.peek_chat_draft(bare) is None
    assert rt.ensure_answer_draft_debouncer(bare, lambda: None) is None
    assert rt.ensure_chat_draft_debouncer(bare, lambda: None) is None
    assert rt.clear_request_for_cancel(bare) == (None, None, None)
    assert rt.current_question_ids(bare) == {"learning": None, "ai": None, "tutor": None}
    assert vars(bare) == {}

    # Preserve in-place dict identity for answer_state
    draft = {"answer": "途中"}
    rt.set_answer_state(bare, draft)
    assert isinstance(bare._tutor_page, TutorPageBinding)
    assert rt.answer_state(bare) is draft

    # Store cache invalidates cleanly when app.store changes
    first = StudyStore(tmp_path / "one")
    second = StudyStore(tmp_path / "two")
    bare.store = first
    s1 = rt.tutor_store(bare)
    assert isinstance(bare._tutor_runtime, TutorRuntimeState)
    assert rt.tutor_store(bare) is s1
    bare.store = second
    s2 = rt.tutor_store(bare)
    assert s2 is not s1 and s2.store is second
