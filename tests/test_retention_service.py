"""Headless A3 unit tests for kanamemory.retention.display and RetentionService (design 13, S7.1).

Calls display rules and RetentionService directly with zero Toga or fake UI.
"""
from __future__ import annotations

from kanamemory.retention.display import (
    build_center_model,
    build_check_done_model,
    build_diagnostic_summary_model,
    build_diagnostic_wait_model,
    classify_diagnostic_target,
    format_budget_line,
    group_scope_items,
    result_view,
    sample_scope_recommendations,
    scope_group_mark,
    suggestion_exposures,
    visible_scope_exposures,
)
from kanamemory.retention.model import CenterMode
from kanamemory.retention.service import RetentionService
from kanamemory.retention_schedule import ACTIVITY
from kanamemory.domain import StudyStore


def test_sample_scope_recommendations_alternates_strength_and_family():
    items = [
        {"content_id": "w1", "family": "word", "reviews": 0, "stability": 0.0},
        {"content_id": "w2", "family": "word", "reviews": 2, "stability": 5.0},
        {"content_id": "w3", "family": "word", "reviews": 2, "stability": 20.0},
        {"content_id": "g1", "family": "grammar", "reviews": 0, "stability": 0.0},
        {"content_id": "g2", "family": "grammar", "reviews": 1, "stability": 10.0},
    ]
    # word ordered: w3 (strongest), w1 (weakest), w2; grammar ordered: g2, g1
    assert sample_scope_recommendations(items) == ["w3", "g2", "w1", "g1", "w2"]


def test_group_scope_items_marks_and_visible_exposures():
    items = [
        {"content_id": "w-kana", "family": "word", "domain": "vocab", "title": "ありがとう"},
        {"content_id": "w-kanji", "family": "word", "domain": "vocab", "title": "先生"},
        {"content_id": "g-1", "family": "grammar", "domain": "grammar", "title": "〜です"},
        {"content_id": "p-1", "family": "grammar", "domain": "pronunciation", "title": "長音"},
    ]
    grouped = group_scope_items(items)
    assert [title for title, _ in grouped] == ["单词", "语法", "读音规则"]
    assert scope_group_mark(0, 2) == "☐"
    assert scope_group_mark(1, 2) == "◩"
    assert scope_group_mark(2, 2) == "☑"

    exposed = visible_scope_exposures(items)
    assert ("w-kana", "use") in exposed and ("w-kana", "reading") in exposed
    assert ("w-kanji", "use") in exposed and ("w-kanji", "reading") not in exposed
    assert ("g-1", "understanding") in exposed and ("g-1", "application") in exposed

    sug = suggestion_exposures(
        ["w-kana", "w-kanji", "g-1"],
        {row["content_id"]: row for row in items},
    )
    assert sug == {("w-kana", "reading"), ("g-1", "understanding"), ("g-1", "application")}


def test_result_view_budget_line_and_target_classifications():
    raw = {
        "correct": False,
        "assisted": False,
        "assessment": {"assessment_eligible": True},
        "observed_judgement": {"correct": True, "outcome": "correct"},
    }
    assert result_view(raw)["correct"] is True
    assert format_budget_line(
        [{"result": {}}, {"result": None}],
        cap=6,
        limit_ms=300000,
        used_ms=65000,
        purpose="check_only",
    ) == "1/6 · 3:55 · 只检查"
    assert format_budget_line(
        [],
        cap=12,
        limit_ms=600000,
        used_ms=600000,
        purpose="check_and_adjust",
    ) == "0/12 · 0:00 · 允许调整复习"

    assert classify_diagnostic_target([]) == "尚未检查"
    assert classify_diagnostic_target([{
        "question": {"input_mode": "choice"},
        "result": {"assisted": False, "assessment": {"assessment_eligible": False}},
    }]) == "暂不确定"
    assert classify_diagnostic_target([{
        "question": {"input_mode": "choice"},
        "result": {
            "assisted": True,
            "assessment": {"assessment_eligible": True},
            "observed_judgement": {"outcome": "revealed", "correct": False},
        },
    }]) == "已看答案，掌握待确认"
    assert classify_diagnostic_target([{
        "question": {"input_mode": "choice"},
        "result": {
            "assisted": False,
            "assessment": {"assessment_eligible": True},
            "observed_judgement": {"correct": True},
        },
    }]) == "认识，产出待确认"
    assert classify_diagnostic_target([{
        "question": {"input_mode": "text"},
        "result": {
            "assisted": False,
            "assessment": {"assessment_eligible": True},
            "observed_judgement": {"correct": True},
        },
    }]) == "能独立应用"
    assert classify_diagnostic_target([
        {
            "question": {"input_mode": "text"},
            "result": {
                "assisted": False,
                "assessment": {"assessment_eligible": True},
                "observed_judgement": {"correct": False},
            },
        },
        {
            "question": {"input_mode": "text"},
            "result": {
                "assisted": True,
                "assessment": {"assessment_eligible": True},
                "observed_judgement": {"correct": True},
            },
        },
    ]) == "帮助后完成"
    assert classify_diagnostic_target([{
        "question": {"input_mode": "text"},
        "result": {
            "assisted": False,
            "assessment": {"assessment_eligible": True},
            "observed_judgement": {"correct": False},
        },
    }]) == "需要补学"


def test_center_wait_done_and_summary_display_models():
    active_diag = build_center_model(
        active_diagnostic={"id": "d1"},
        active_check={"id": "c1", "entries": [{"completed": False}]},
        activity=None,
        latest_finished_diagnostic=None,
        latest_completed_check=None,
        saved_ai_plan=None,
        recent_forms=[],
    )
    assert active_diag.mode is CenterMode.ACTIVE_DIAGNOSTIC and active_diag.active_id == "d1"

    active_chk = build_center_model(
        active_diagnostic=None,
        active_check={"id": "c1", "entries": [{"completed": False}, {"completed": True}]},
        activity=None,
        latest_finished_diagnostic=None,
        latest_completed_check=None,
        saved_ai_plan=None,
        recent_forms=[],
    )
    assert active_chk.mode is CenterMode.ACTIVE_CHECK and active_chk.active_remaining == 1

    idle = build_center_model(
        active_diagnostic=None,
        active_check=None,
        activity={"cycle_id": "x", "dismissed": False},
        latest_finished_diagnostic={"id": "df"},
        latest_completed_check={"id": "cc"},
        saved_ai_plan={"id": "ai1", "status": "completed"},
        recent_forms=[{"id": "f1", "message": "", "selected": ["a", "b"]}],
    )
    assert idle.mode is CenterMode.IDLE
    assert idle.show_reentry is True
    assert idle.latest_diagnostic_id == "df"
    assert idle.latest_check_id == "cc"
    assert idle.saved_ai_plan_id == "ai1"
    assert idle.recent_forms[0].title == "检查已加入内容 · 2 项"

    wait = build_diagnostic_wait_model([{"content_retirement": {"reason": "retired"}}])
    assert wait.has_retired is True and "内容修订" in wait.message

    done = build_check_done_model([{"question": {"target_id": "w1"}}], {"w1": "先生"})
    assert len(done.items) == 1 and done.items[0].button_label == "先生 · 查看与加入"

    summary = build_diagnostic_summary_model(
        {
            "scope_ids": ["w1", "w2"],
            "entries": [
                {
                    "id": "e1",
                    "question": {"target_id": "w1", "input_mode": "text"},
                    "result": {
                        "assisted": False,
                        "assessment": {"assessment_eligible": True},
                        "observed_judgement": {"correct": True},
                    },
                    "settlement": {"scheduled": True},
                }
            ],
            "blocked": [{"reason": "no_eligible_question"}, {"reason": "continue_original"}],
        },
        {"w1": "先生", "w2": "学生"},
        material_id=None,
        has_material_teaching=False,
    )
    assert summary.heading == "本次检查了 1/2 项"
    assert summary.adjusted_note == "已按有效首答调整 1 项复习。"
    assert [(r.caption, r.last_entry_id) for r in summary.rows] == [
        ("先生 · 能独立应用", "e1"),
        ("学生 · 尚未检查", None),
    ]
    assert summary.unavailable_note is not None
    assert summary.continue_original_count == 1


def test_retention_service_headless_active_flag_and_reentry_dismiss(tmp_path):
    store = StudyStore(tmp_path)
    svc = RetentionService(store)
    assert svc.has_active_diagnostic() is False
    store.set_setting("retention_active_v2", "ep-1")
    assert svc.has_active_diagnostic() is True

    store.set_setting(
        ACTIVITY,
        {
            "version": 1,
            "last_seen": "2026-11-28T00:00:00+00:00",
            "previous_seen": "2026-10-01T00:00:00+00:00",
            "cycle_id": "a" * 64,
            "cycle_started": "2026-11-28T00:00:00+00:00",
            "dismissed": False,
        },
    )
    svc.dismiss_reentry()
    assert store.get_setting(ACTIVITY, {}).get("dismissed") is True
    store.close()
