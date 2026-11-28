"""Headless service, display and runtime tests for kanamemory.materials (design 13, S7.3 A3).

Imports neither Toga nor fake UI widgets: exercises pure display builders,
``MaterialAppService`` backed by ``StudyStore(tmp_path)``, and read-only
``material_runtime`` guards directly.
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from kanamemory import material_runtime as rt
from kanamemory.ai_ui_state import AI_FORM_SETTING
from kanamemory.learning_store import LearningStore
from kanamemory.materials import display
from kanamemory.materials.model import (
    MaterialPageBinding,
    MaterialRuntimeState,
    REFERENCE_BUSY_STATUS,
)
from kanamemory.materials.service import (
    MaterialAppService,
    classify_reference_commit_lock,
    classify_selection_lock,
)
from kanamemory.domain import StudyStore


def test_share_inbox_display_model_and_pagination():
    rows = [
        {"id": f"id-{i}", "text": f"段落 {i} " + ("あ" * 120), "status": "opened" if i == 0 else "pending"}
        for i in range(15)
    ]
    assert display.pending_share_count(rows) == 14

    first_page = display.build_share_inbox_model(rows, offset=0, sync_error=True)
    assert first_page.sync_error is True
    assert len(first_page.items) == 12
    assert first_page.items[0].action_label == "继续编辑"
    assert first_page.items[1].action_label == "编辑并解析"
    assert len(first_page.items[0].preview) == 100
    assert first_page.has_prev is False and first_page.has_next is True

    second_page = display.build_share_inbox_model(rows, offset=12, sync_error=False)
    assert len(second_page.items) == 3
    assert second_page.has_prev is True and second_page.has_next is False


def test_selection_scope_caption_and_page_model():
    full = "第一段。\n\n第二段。"
    assert display.selection_scope_caption(full, {"spans": [{"start": 0, "end": len(full)}]}, full) == "发送全文"
    partial = display.selection_scope_caption(full, {"spans": [{"start": 0, "end": 4}]}, "第一段。")
    assert partial == "只发送所选 1 段，共 4 字"

    model = display.build_selection_page_model(
        full,
        paragraph_ranges=[(0, 4), (6, 10)],
        saved_spans=[{"start": 6, "end": 10}],
    )
    assert [p.checked for p in model.paragraphs] == [False, True]
    assert [p.text for p in model.paragraphs] == ["第一段。", "第二段。"]


def test_enrollment_classification_and_actions_display_models():
    assert display.classify_enrollment_action({"ready": True, "target_ids": ["a"], "blocked": []}, None).kind == "enroll"
    assert (
        display.classify_enrollment_action(
            {"ready": False, "target_ids": [], "blocked": [{"reason": "not_retained"}]},
            None,
            proposal_id="prop-1",
        ).proposal_id
        == "prop-1"
    )
    assert (
        display.classify_enrollment_action(
            {"ready": False, "target_ids": [], "blocked": []},
            None,
            has_admission_options=True,
        ).kind
        == "admission"
    )
    assert (
        display.classify_enrollment_action({"ready": False, "target_ids": [], "blocked": []}, None).kind == "blocked"
    )

    actions = display.build_material_actions_model(
        has_sense_options=True,
        has_targets=True,
        check_count=3,
        has_state=True,
        episode={"status": "completed"},
        extension_count=2,
        extra_check_count=1,
    )
    assert actions.check_label == "查看检查结果"
    assert actions.study_label == "继续看讲解"
    assert actions.extension_count == 2 and actions.extra_check_count == 1

    active_actions = display.build_material_actions_model(
        has_sense_options=False,
        has_targets=False,
        check_count=1,
        has_state=False,
        episode={"status": "active"},
        extension_count=0,
        extra_check_count=0,
    )
    assert active_actions.check_label == "继续材料检查"


def test_enrollment_admission_and_reference_claim_display_models():
    enroll_model = display.build_enrollment_page_model(
        {"to_enroll": [], "target_ids": ["w1"]},
        [({"id": "w1", "title": "学校", "family": "word", "abilities": ["understanding", "reading"]}, True, frozenset({"understanding"}))],
    )
    assert enroll_model.message == "选择要补充学习的能力。"
    assert enroll_model.confirm_label == "确认并继续学习"
    assert [(a.ability, a.checked, a.enabled) for a in enroll_model.items[0].abilities] == [
        ("understanding", True, False),
        ("reading", False, True),
    ]

    status = display.format_admission_status(
        {"to_enroll": ["c1", "pre1"], "mappings": [{"canonical_id": "c1"}]}
    )
    assert status.startswith("会先学习所需前置内容。")

    claim = {"id": "cl1", "facet": "meaning", "value": "学校"}
    expected = {"proposal_id": "p1", "claim": claim, "revision": 2}
    sources = [{"id": "s1", "label": "大辞林", "text": "がっこう：学校のこと。"}]
    form = display.build_reference_claim_form_model(
        expected=expected,
        claim=claim,
        sources=sources,
        old=None,
        draft={
            "expected": {"proposal_id": "p1", "revision": 1},
            "source_id": "s1",
            "excerpt": "学校のこと",
            "status": "supported",
            "reason": "明确一致",
            "comparison": "一致",
            "checks": {"c1": "ok"},
        },
        check_items={"c1": "核对项"},
        model_note="模型说明",
    )
    assert form.initial_source_index == 0
    assert form.initial_reference_text == "がっこう：学校のこと。"
    assert form.initial_state_label == "所列参考支持本项"
    assert form.stale_draft_notice is not None
    assert form.model_note == "模型说明"
    assert display.build_claim_citations(sources, 0, "学校のこと") == [
        {"source_id": "s1", "start": 5, "end": 10, "quote": "学校のこと"}
    ]


def test_material_service_share_and_selection_persistence(tmp_path):
    store = StudyStore(tmp_path)
    learning = LearningStore(store)
    svc = MaterialAppService(store, learning)

    incoming = [{"id": "a" * 32, "text": "今日は晴れています。", "received_ms": 1793570000000}]
    assert svc.ingest_shared_materials(incoming) == ["a" * 32]
    active = svc.list_active_shared_materials()
    assert len(active) == 1 and active[0]["id"] == "a" * 32

    svc.discard_shared_material("a" * 32)
    assert svc.list_active_shared_materials() == []

    text = "第一段。\n\n第二段。"
    draft_key = "analyze:test"
    store.set_setting(AI_FORM_SETTING, {"drafts": {draft_key: {"source_text": text}}})
    full = svc.validate_full_selection(text)
    assert svc.selection_scope_caption(text, draft_key=draft_key) == "发送全文"

    ranges = svc.paragraph_ranges(text)
    svc.save_selection(draft_key, expected_text=text, full_selection=full, chosen_ranges=[ranges[0]])
    assert svc.selection_scope_caption(text, draft_key=draft_key) == f"只发送所选 1 段，共 {len(text[ranges[0][0]:ranges[0][1]])} 字"

    # Mutating the draft invalidates stale selection saves
    store.set_setting(AI_FORM_SETTING, {"drafts": {draft_key: {"source_text": "已改写。"}}})
    with pytest.raises(ValueError, match="原文已修改"):
        svc.save_selection(draft_key, expected_text=text, full_selection=full, chosen_ranges=[ranges[0]])


def test_material_service_reference_draft_and_lock_classification(tmp_path):
    store = StudyStore(tmp_path)
    svc = MaterialAppService(store)

    key, initial = svc.load_reference_source_draft("prop-1")
    assert key == "material_reference_form_v1:prop-1" and initial == {}

    assert svc.persist_reference_draft(key, {"label": "国语辞典", "locator": "p.3", "text": "例文"}) is True
    assert store.get_setting(key) == {"label": "国语辞典", "locator": "p.3", "text": "例文"}

    svc.clear_reference_draft(key)
    assert store.get_setting(key) == {}

    locked = sqlite3.OperationalError("database is locked")
    other = sqlite3.OperationalError("disk I/O error")
    assert classify_selection_lock(locked) is True
    assert classify_selection_lock(other) is False
    assert classify_reference_commit_lock(locked) is True
    assert classify_reference_commit_lock(other) is False
    assert REFERENCE_BUSY_STATUS


def test_material_runtime_peek_helpers_do_not_mutate_bare_objects():
    bare = SimpleNamespace()
    assert rt.peek_page_binding(bare) is None
    assert rt.peek_runtime(bare) is None
    assert rt.selection_context(bare) is None
    assert rt.study_id(bare) is None
    assert rt.reference_owner(bare) is None
    assert rt.reference_save(bare) is None
    assert rt.reference_feedback(bare) is None
    assert rt.sense_owner(bare) is None
    assert rt.file_busy(bare) is False
    assert rt.share_sync_error(bare) is False
    assert rt.peek_reference_draft(bare) is None
    assert rt.ensure_reference_draft_debouncer(bare, lambda: None) is None
    assert vars(bare) == {}

    # Mutations use explicit typed containers
    owner = rt.begin_reference_form(bare, key="k1", note=object(), saved_text="ok", save_draft=lambda: True)
    assert isinstance(bare._material_page, MaterialPageBinding)
    assert rt.reference_owner(bare) is owner
    rt.clear_reference_save(bare)
    assert rt.reference_save(bare) is None

    rt.set_file_busy(bare, True)
    assert isinstance(bare._material_runtime, MaterialRuntimeState)
    assert rt.file_busy(bare) is True
