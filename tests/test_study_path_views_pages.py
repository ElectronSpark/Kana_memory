"""C4 page-contract tests for next_step.ui.wait_pages and study_path_views.ui.pages (Design 13 S7.6c A4)."""
from __future__ import annotations

import pathlib

import pytest

from kanamemory import ui_components as u
from kanamemory.next_step.ui import wait_pages
from kanamemory.study_path_views.model import (
    NextControlsModel,
    QueueRecomputeModel,
    ReferencePageModel,
    RouteListModel,
    RouteRowModel,
    SectionEntryRowModel,
    SectionPageModel,
    StageRowModel,
)
from kanamemory.study_path_views.ui import pages
from support.fake_ui import View, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "switch", lambda text, value=False, **style: View(text=text, value=value, style=("switch", style)))
    monkeypatch.setattr(u, "col", lambda *children, **style: View(*children, style=("col", style)))
    monkeypatch.setattr(u, "row", lambda *children, **style: View(*children, style=("row", style)))
    monkeypatch.setattr(u, "speaker_button", lambda handler, label="朗读": View(text=label, on_press=handler))


def test_c4_modules_hold_no_app_store_or_service():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "next_step" / "ui" / "wait_pages.py")
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "study_path_views" / "ui" / "pages.py")


def test_wait_pages_builders(fake_ui):
    children, late = wait_pages.build_continue_wait_page(on_home=lambda _w: None)
    assert "正在准备题目…" in text_of(View(*children))
    wait_pages.populate_continue_wait_overdue(late, on_retry=lambda _w: None)
    assert "重试" in text_of(late)
    err = wait_pages.build_continue_error_page(
        "disk", title="标题", on_retry=lambda _w: None, on_home=lambda _w: None, on_feedback=lambda _w: None
    )
    assert "原因：disk" in text_of(View(*err)) and "反馈" in text_of(View(*err))
    assert wait_pages.enrollment_notice_label("已加入").text == "已加入"


def test_study_path_view_pages_builders(fake_ui):
    recomp = pages.build_queue_recompute_controls(
        QueueRecomputeModel(show_recompute_button=True, show_recomputed_notice=True),
        on_recompute=lambda _w: None,
    )
    assert "重新计算今日队列" in text_of(View(*recomp))

    nxt = pages.build_next_controls(
        NextControlsModel(
            can_continue=True,
            next_section_id="s1",
            next_section_title="第一小节",
            next_section_location="阶段1 · 单元1",
            next_section_snapshot={"kind": "study_path_section"},
            all_added_message=None,
            others=(),
        ),
        on_continue=lambda _w: None,
        on_add_section=lambda _s: None,
        on_add_other_section=lambda _s, _r: None,
        on_open_add=lambda _w: None,
    )
    assert "接下来：第一小节" in text_of(View(*nxt))

    rlist = pages.build_route_list(
        RouteListModel(
            rows=(
                RouteRowModel(
                    route_id="local:1",
                    body_text="自定义",
                    available=True,
                    can_view=True,
                    can_activate=True,
                    show_enable_switch=True,
                    enabled=True,
                    is_local=True,
                    feedback_fragment={"kind": "study_route"},
                ),
            )
        ),
        on_view=lambda _r: None,
        on_activate=lambda _r: None,
        on_toggle_enabled=lambda _r, _v: None,
        on_ask_delete=lambda _r, _c: None,
    )
    assert "同一进度，不同路线" in text_of(View(*rlist))

    route_page = pages.build_route_page(
        notice="已创建",
        route_list_widgets=rlist,
        next_widgets=nxt,
        focus_widgets=(),
        queue_widgets=recomp,
        stage_rows=(StageRowModel(stage_id="st1", label="阶段一", feedback_fragment={"kind": "study_path_stage"}),),
        on_open_stage=lambda _s: None,
        on_open_library=lambda _w: None,
        on_open_notes=lambda _w: None,
    )
    assert "自由查阅学习库" in text_of(View(*route_page))

    sec = pages.build_section_page(
        SectionPageModel(
            section_id="s1",
            title="小节一",
            progress_line="初学完成 0/1 项",
            is_optional=False,
            external_prerequisite_lines=(),
            reference_only=False,
            is_completed=False,
            following_section_id=None,
            has_new_entries=True,
            entries=(
                SectionEntryRowModel(
                    kind="item",
                    title="先生",
                    status="未加入",
                    content_id="w1",
                    text_role="study",
                    index=0,
                    feedback_fragment={"kind": "study_path_entry"},
                ),
            ),
            mark_read_label=None,
        ),
        focus_widgets=(),
        on_continue=lambda _w: None,
        on_add_following=lambda _s: None,
        on_open_section_add=lambda _w: None,
        on_open_kana_detail=lambda _c: None,
        on_mark_read=lambda _w: None,
    )
    assert "选择本节内容" in text_of(View(*sec))

    ref = pages.build_reference_page(
        ReferencePageModel(
            entry_id="e1",
            script_label="平假名",
            symbol="ゐ",
            feedback_fragment={"kind": "study_path_reference"},
            playable_audio_label=None,
            playable_audio_text=None,
            romaji="wi",
            diagram=None,
            notes=("历史假名",),
        ),
        on_play_audio=lambda _t: None,
        on_finish=lambda _w: None,
    )
    assert "已了解，继续" in text_of(View(*ref))

    notes = pages.build_notes_page(on_open_url=lambda _u, _t, _s: None)
    assert "先会用，再逐步扩展" in text_of(View(*notes))


def test_stage_and_unit_pages_render_optional_line_progress_lines(fake_ui):
    stage = pages.build_stage_page(
        "初学完成 1/4 节 · 未加入 2 节",
        line_progress_lines=(
            "语法：初学完成 2/10 项（20%）· 已加入 4/10 项",
            "词汇表达：初学完成 5/20 项（25%）· 已加入 8/20 项",
        ),
        focus_widgets=(),
        unit_rows=(),
        on_open_unit=lambda _u: None,
    )
    stage_texts = [line for line in text_of(View(*stage)).splitlines() if line]
    assert stage_texts[:3] == [
        "初学完成 1/4 节 · 未加入 2 节",
        "语法：初学完成 2/10 项（20%）· 已加入 4/10 项",
        "词汇表达：初学完成 5/20 项（25%）· 已加入 8/20 项",
    ]

    unit = pages.build_unit_page(
        "初学完成 1/2 节 · 未加入 1 节",
        line_progress_lines=("语法：初学完成 1/2 项（50%）· 已加入 1/2 项",),
        focus_widgets=(),
        has_remaining=True,
        section_rows=(),
        on_open_unit_add=lambda _w: None,
        on_open_section=lambda _s: None,
    )
    unit_texts = [line for line in text_of(View(*unit)).splitlines() if line]
    assert unit_texts[:2] == [
        "初学完成 1/2 节 · 未加入 1 节",
        "语法：初学完成 1/2 项（50%）· 已加入 1/2 项",
    ]


def test_study_path_detail_pages_use_compact_dense_rows(fake_ui):
    from kanamemory.study_path_views.model import SectionRowModel, UnitRowModel

    stage = pages.build_stage_page(
        "初学完成 1/4 节 · 未加入 2 节",
        focus_widgets=(),
        unit_rows=(UnitRowModel(unit_id="u1", label="单元一  完1/2节 · 未加1", feedback_fragment={}),),
        on_open_unit=lambda _u: None,
    )
    unit_btn = stage[-1]
    assert unit_btn.style[0] == "button"
    assert unit_btn.style[1]["dense"] is True and unit_btn.style[1]["start_aligned"] is True

    unit = pages.build_unit_page(
        "初学完成 1/2 节 · 未加入 1 节",
        focus_widgets=(),
        has_remaining=False,
        section_rows=(SectionRowModel(section_id="s1", label="小节一  学习中 · 完0/2项 · 未加1", feedback_fragment={}),),
        on_open_unit_add=lambda _w: None,
        on_open_section=lambda _s: None,
    )
    sec_btn = unit[-1]
    assert sec_btn.style[0] == "button" and sec_btn.style[1]["dense"] is True

    sec = pages.build_section_page(
        SectionPageModel(
            section_id="s1",
            title="小节一",
            progress_line="初学完成 0/1 项",
            is_optional=False,
            external_prerequisite_lines=(),
            reference_only=False,
            is_completed=False,
            following_section_id=None,
            has_new_entries=False,
            entries=(
                SectionEntryRowModel(
                    kind="item",
                    title="先生",
                    status="已加入",
                    content_id="w1",
                    text_role="study",
                    index=0,
                    feedback_fragment={"kind": "study_path_entry"},
                ),
            ),
            mark_read_label=None,
        ),
        focus_widgets=(),
        on_continue=lambda _w: None,
        on_add_following=lambda _s: None,
        on_open_section_add=lambda _w: None,
        on_open_kana_detail=lambda _c: None,
        on_mark_read=lambda _w: None,
    )
    entry_row = sec[-1]
    assert entry_row.style[0] == "row" and entry_row.style[1]["padding"] == 6
