"""Headless service & display tests for study_path_views (Design 13 S7.6c A3)."""
from __future__ import annotations

from types import SimpleNamespace

from kanamemory.study_path_views import display
from kanamemory.study_path_views.service import StudyPathViewService
from kanamemory.study_routes import CORE_ROUTE_ID


def test_display_progress_caption_route_list_and_section_models():
    assert display.progress_text({"total": 10, "added": 4, "completed": 2, "partial": 1}) == (
        "初学完成 2/10 节 · 未加入 5 节 · 部分加入 1 节"
    )
    assert display.progress_text({"total": 5, "added": 3, "completed": 1}, sections=False) == (
        "初学完成 1/5 项 · 未加入 2 项"
    )
    ref_sec = {
        "id": "s-ref",
        "title": "参考假名",
        "state": "completed",
        "progress": {"total": 2, "added": 2, "completed": 2},
        "entries": [{"kind": "reference", "state": "completed", "title": "ゐ", "content_id": "kana-wi"}],
    }
    assert "已读" in display.section_caption(ref_sec)

    # Single route yields empty route list; two routes renders list.
    assert display.build_route_list_model([{"route_id": "core"}], "core", {}).rows == ()
    rows = [
        {
            "route_id": CORE_ROUTE_ID,
            "title": "核心路线",
            "library_id": "kanamemory.core",
            "active": True,
            "available": True,
            "enabled": True,
            "status": "ready",
            "source": "bundled",
            "progress": None,
        },
        {
            "route_id": "local:custom",
            "title": "自定义路线",
            "library_id": "local",
            "active": False,
            "available": True,
            "enabled": True,
            "status": "ready",
            "source": "local",
            "progress": {
                "required_total_sections": 4,
                "required_added_sections": 1,
                "required_completed_sections": 0,
                "required_partial_sections": 0,
            },
        },
    ]
    model = display.build_route_list_model(rows, CORE_ROUTE_ID, {"kanamemory.core": "核心库"})
    assert len(model.rows) == 2
    assert model.rows[0].show_enable_switch is False and model.rows[0].can_view is False
    assert model.rows[1].show_enable_switch is True and model.rows[1].is_local is True and model.rows[1].can_activate is True

    sec_model = display.build_section_page_model(
        "s-ref",
        {
            "title": "参考小节",
            "state": "added",
            "optional": True,
            "progress": {"total": 2, "added": 1, "completed": 0},
            "entries": [
                {"kind": "reference", "state": "added", "title": "ゐ", "content_id": "kana-wi"},
                {"kind": "reference", "state": "new", "title": "ゑ", "content_id": "kana-we"},
            ],
        },
        external_lines=["前置在：核心路线（1 项）"],
        following_section_id=None,
    )
    assert sec_model.reference_only is True and sec_model.mark_read_label == "已读已加入的参考内容"


def test_view_service_reference_model():
    repo = SimpleNamespace(
        get_kana=lambda cid: {
            "id": cid,
            "hiragana": "ゐ",
            "romaji": "wi",
            "special_context": ["历史假名"],
        }
    )
    svc = StudyPathViewService(store=None, repo=repo)
    model = svc.build_reference_model("e1", {"id": "e1", "content_id": "kana-wi", "script": "hiragana", "title": "ゐ"})
    assert model.script_label == "平假名" and model.symbol == "ゐ" and "历史假名" in model.notes
