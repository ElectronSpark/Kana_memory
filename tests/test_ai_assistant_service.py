"""Headless service & display tests for kanamemory.ai_assistant (Design 13 S7.5b A3).

Tests AIAssistantAppService and pure display builders without Toga or UI widgets.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory.ai_assistant import display
from kanamemory.ai_assistant.model import AI_DRAFT_BUSY_STATUS
from kanamemory.ai_assistant.service import AIAssistantAppService
from kanamemory.ai_ui_state import AI_FORM_SETTING, AI_PREVIEW_SETTING


class _FakeStore:
    def __init__(self, initial=None):
        self._data = dict(initial or {})

    def get_setting(self, key, default=None):
        return self._data.get(key, default)

    def set_setting(self, key, value):
        self._data[key] = value


def test_display_formatting_catalog_ranking_and_error_classification():
    assert display.material_field_text(None) == "待核"
    assert display.material_field_text(["a", {"k": "b"}]) == "a\nb"
    assert display.material_task_status({"request": {"mode": "analyze"}, "status": "running"}) == "文本解析 · 正在生成"
    assert display.material_task_status({"request": {"mode": "examples"}, "status": "completed"}) == "生成例句 · 核验已记录"

    line = display.format_budget_line(
        {"limits": {"tokens": 10000, "microusd": 1000000}},
        {"tokens": 1200, "microusd": 250000, "unknown": 1},
    )
    assert "1,200/10,000" in line and "$0.250/$1.00" in line and "含预留" in line

    ranked = display.rank_analyze_catalog(
        [
            {"id": "w:2", "title": "水", "reading": "みず", "family": "word"},
            {"id": "w:1", "title": "先生", "reading": "せんせい", "family": "word"},
            {"id": "w:3", "title": "本", "reading": "ほん", "family": "word"},
        ],
        "先生です。",
        enrolled_ids={"w:3"},
    )
    assert [row["id"] for row in ranked] == ["w:1", "w:3", "w:2"]

    filtered = display.filter_target_items(
        [
            {"id": "w:1", "title": "先生", "reading": "せんせい", "meaning": "老师"},
            {"id": "w:2", "title": "水", "reading": "みず", "meaning": "水"},
        ],
        "sensei",
    )
    assert [row["id"] for row in filtered] == ["w:1"]

    evidence, msg, is_val = display.classify_generation_error(ValueError("bad field"), {"mode": "analyze"}, {"x": 1})
    assert is_val is True and evidence["error_code"] == "validation_error" and "未通过检查" in msg
    detailed = display.format_validation_detail_message(msg, evidence, is_validation=True, has_response=True)
    assert "bad field" in detailed

    assert display.build_practice_done_model({"remaining": 2}).message.startswith("其余题目")
    assert display.build_practice_done_model({"remaining": 0, "retired": 1}).message.startswith("内容修订")
    assert display.build_practice_done_model({"remaining": 0}).message == "这一批已完成。"


def test_retained_target_actions_states():
    enrolled = display.build_retained_target_actions(
        "w:1", {"retained_example_count": 10, "minimum_examples": 10, "instruction_missing": False},
        is_enrolled=True, can_teach=True,
    )
    assert any(a.text == "已加入学习计划。" for a in enrolled)

    ready = display.build_retained_target_actions(
        "w:1", {"retained_example_count": 10, "minimum_examples": 10, "instruction_missing": False},
        is_enrolled=False, can_teach=True,
    )
    assert any(a.kind == "enroll" for a in ready)

    pending_verify = display.build_retained_target_actions(
        "w:1", {"retained_example_count": 10, "minimum_examples": 10, "instruction_missing": False},
        is_enrolled=False, can_teach=False,
    )
    assert any("仍待核验" in a.text for a in pending_verify)

    need_more = display.build_retained_target_actions(
        "w:1",
        {"retained_example_count": 2, "retained_body_example_count": 2, "pending_example_count": 1, "minimum_examples": 5, "instruction_missing": True},
        is_enrolled=False,
        can_teach=False,
    )
    assert any("1 条关联待核" in a.text for a in need_more)
    assert any(a.kind == "more_examples" for a in need_more)


def test_service_form_draft_preview_and_target_stripping():
    saved_item = {
        "id": "w:1",
        "title": "先生",
        "family": "word",
        "stage": "introduced",
        "units": [{"id": "u1"}],
        "checkpoint": {"x": 1},
    }
    learning_store = SimpleNamespace(
        get_item=lambda cid: dict(saved_item) if cid == "w:1" else None,
        list_items=lambda: [dict(saved_item)],
    )
    store = _FakeStore()
    svc = AIAssistantAppService(store, learning_store)

    target = svc.load_target("w:1", fallback_items=lambda _ids: [])
    assert target == {"id": "w:1", "title": "先生", "family": "word"}
    assert svc.enrolled_item_ids() == {"w:1"}

    notices = []
    ctx = {"mode": "questions", "target_id": None, "key": "questions:"}
    ok = svc.persist_form_draft(
        ctx,
        {"count": "3", "topic": "旅行"},
        debouncer=None,
        on_notice=notices.append,
        busy_status=AI_DRAFT_BUSY_STATUS,
    )
    assert ok is True and not notices
    assert svc.has_unfinished_input() is True
    assert svc.last_form_target() == ctx

    # Over-length source_text is rejected before writing.
    bad = svc.persist_form_draft(
        {"mode": "analyze", "target_id": None, "key": "analyze:"},
        {"source_text": "あ" * 4001, "count": "2", "topic": ""},
        debouncer=None,
        on_notice=notices.append,
        busy_status=AI_DRAFT_BUSY_STATUS,
    )
    assert bad is False and any("4000" in n for n in notices)

    # Preview read/write/clear & related_targets recovery.
    svc.write_question_preview({"request_id": "r1", "questions": []})
    assert svc.read_question_preview() == {"request_id": "r1", "questions": []}
    svc.write_question_preview(None)
    assert svc.read_question_preview() is None

    store.set_setting(AI_FORM_SETTING, {"drafts": {"examples:w:2": {"request_id": "req-x"}}})
    proposal = {
        "request_id": "req-x",
        "items": [{"id": "w:1"}],
        "example_pack": {"references": [{"target_id": "w:1"}, {"target_id": "w:2"}, {"target_id": "w:3"}]},
    }
    assert svc.related_targets(proposal, {}) == ["w:2"]


def test_focused_generation_scope_draft_and_current_evidence(tmp_path):
    from kanamemory.ai_questions import AI_CHOICE_KINDS, validate_question_proposals
    from kanamemory.ai_ui_state import focused_form_key, validate_ai_form_value
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from support.ai_question_fixtures import CID, teach, score, proposal
    with StudyStore(tmp_path / "scope", time_zone="UTC") as store:
        learning = LearningStore(store)
        svc = AIAssistantAppService(store, learning)
        item = teach(learning)
        revision = str(item["revision"])
        ctx = dict(mode="questions", target_id=CID, ability="understanding", revision=revision,
                   key=focused_form_key(CID, "understanding", revision))
        with pytest.raises(ValueError):
            svc.focused_question_scope(AI_CHOICE_KINDS, ctx)
        score(learning)
        scope = svc.focused_question_scope(AI_CHOICE_KINDS, ctx)
        assert [target["id"] for target in scope["targets"]] == [CID]
        assert scope["targets"][0]["allowed_kinds"] == ["grammar_meaning"]
        assert all(row["family"] == "word" for row in scope["background"])
        assert validate_question_proposals([proposal(learning)], scope, AI_CHOICE_KINDS)
        with pytest.raises(ValueError):
            validate_question_proposals([proposal(learning, kind="grammar_cloze")], scope, AI_CHOICE_KINDS)
        with pytest.raises(ValueError):
            svc.focused_question_scope([], ctx)
        assert svc.persist_form_draft(ctx, {"topic": "买东西", "count": "2"}, debouncer=None,
                                      on_notice=pytest.fail, busy_status=AI_DRAFT_BUSY_STATUS)
        assert svc.last_form_target() == ctx
        bad = store.get_setting(AI_FORM_SETTING, {})
        bad["last"]["ability"] = "reading"
        with pytest.raises(ValueError):
            validate_ai_form_value(bad)


def test_focused_reading_questions_use_exact_lesson_answer_and_only_known_background():
    from kanamemory.ai_questions import (SCOPE_FORMAT, focused_scope, unique_reading,
                                         validate_ai_question_snapshot, validate_question_proposals)
    kind = "vocab_reading_choice"
    target = dict(id="word:letter", family="word", title="手紙", reading="てがみ", revision="1",
                  abilities=["reading", "understanding"], allowed_kinds=[kind, "vocab_meaning"])
    assert not unique_reading(dict(target, alternative_readings=["てかみ"]))
    assert not unique_reading(dict(target, title="てがみ"))
    other = [dict(target, id=f"word:{i}") for i in range(15)]
    source = dict(format=SCOPE_FORMAT, version=1, targets=[target, *other], background=[target, *other])
    scope = focused_scope(source, target["id"], "reading", "1")
    assert len(scope["background"]) == 12 and target not in scope["background"]
    assert scope["targets"] == [dict(target, abilities=["reading"], allowed_kinds=[kind])]
    with pytest.raises(ValueError):
        focused_scope(source, target["id"], "reading", "2")
    data = dict(target_id=target["id"], revision="1", kind=kind, prompt="「手紙」を書いた。",
                choices=["てがみ", "てかみ"], answer="てがみ", explanation="紙在这里读がみ。")
    with pytest.raises(ValueError, match="熟词"):
        validate_question_proposals([data], scope, [kind], focused=True)
    context = dict(scope, background=[dict(other[0], title="書く")])
    [q] = validate_question_proposals([data], context, [kind], focused=True)
    for prompt in ("「手紙」を図書館で書いた。", "「手紙」をﾎﾃﾙで書いた。", "「手紙」を図書で見た。"):
        with pytest.raises(ValueError, match="熟词"):
            validate_question_proposals([dict(data, prompt=prompt)], context, [kind], focused=True)
    assert validate_question_proposals([data], scope, [kind]) == [q]
    assert not q["scheduled"] and not q["optional_audio_text"] and q["ability"] == "reading"
    assert validate_ai_question_snapshot(q) == q
    for change in (dict(target_id=other[0]["id"]), dict(prompt="「紙」を見た。"), dict(answer="てかみ"),
                   dict(prompt="「手紙」（テガミ）を見た。"), dict(choices=["てがみ", "テガミ"]),
                   dict(choices=["てがみ", "手紙"]), dict(choices=["てがみ", "じ", "ぢ"])):
        with pytest.raises(ValueError):
            validate_question_proposals([dict(data, **change)], scope, [kind])


def test_only_completed_focused_drafts_can_be_reclaimed_at_capacity(monkeypatch):
    from kanamemory.ai_ui_state import focused_form_key
    monkeypatch.setattr("kanamemory.ai_assistant.service.MAX_FORM_DRAFTS", 2)
    complete = focused_form_key("a", "reading", "1")
    pending = focused_form_key("b", "reading", "1")
    ctx = dict(mode="questions", target_id=None, key="questions:")
    values = dict(topic="旅行", count="2")
    store = _FakeStore({AI_FORM_SETTING: {"drafts": {
        pending: values.copy(),
        complete: dict(values, request_id="x"*32, request_finished=True, request_fingerprint="f"*64)}}})
    svc = AIAssistantAppService(store)
    assert svc.persist_form_draft(ctx, values, debouncer=None, on_notice=pytest.fail,
                                  busy_status=AI_DRAFT_BUSY_STATUS)
    assert svc.last_form_target() == ctx
    assert set(store.get_setting(AI_FORM_SETTING)["drafts"]) == {pending, ctx["key"]}


def test_build_generation_request_validation_and_fingerprint():
    store = _FakeStore()
    learning_store = SimpleNamespace(list_items=lambda: [], get_item=lambda _cid: None)
    svc = AIAssistantAppService(store, learning_store)
    ctx = {"mode": "questions", "target_id": None, "key": "questions:"}
    store.set_setting(AI_FORM_SETTING, {"last": ctx, "drafts": {"questions:": {"count": "3", "topic": ""}}})

    with pytest.raises(ValueError, match="1—10"):
        svc.build_generation_request(
            ctx, count_raw="0", source_raw="", topic_raw="", target=None, scope={"targets": [{"id": "a"}]},
            analyze_items=lambda _s: [], save_form=lambda: True, workflow_for_request=lambda _r: None,
        )

    store.set_setting(AI_PREVIEW_SETTING, {"request_id": "old", "questions": [{}]})
    with pytest.raises(ValueError, match="尚待确认"):
        svc.build_generation_request(
            ctx, count_raw="3", source_raw="", topic_raw="", target=None, scope={"targets": [{"id": "a"}]},
            analyze_items=lambda _s: [], save_form=lambda: True, workflow_for_request=lambda _r: None,
        )
    store.set_setting(AI_PREVIEW_SETTING, None)

    save_mock = Mock(return_value=True)
    req1 = svc.build_generation_request(
        ctx, count_raw="3", source_raw="", topic_raw="日常", target=None, scope={"targets": [{"id": "a"}]},
        analyze_items=lambda _s: [], save_form=save_mock, workflow_for_request=lambda _r: None,
    )
    req2 = svc.build_generation_request(
        ctx, count_raw="3", source_raw="", topic_raw="日常", target=None, scope={"targets": [{"id": "a"}]},
        analyze_items=lambda _s: [], save_form=save_mock, workflow_for_request=lambda _r: None,
    )
    assert req1["request_id"] == req2["request_id"]
    svc.mark_form_request_finished(req1["request_id"])
    req3 = svc.build_generation_request(
        ctx, count_raw="3", source_raw="", topic_raw="日常", target=None, scope={"targets": [{"id": "a"}]},
        analyze_items=lambda _s: [], save_form=save_mock, workflow_for_request=lambda _r: None,
    )
    assert req3["request_id"] != req1["request_id"]
