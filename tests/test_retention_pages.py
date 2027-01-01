"""C4 page-contract tests for kanamemory.retention.ui.pages (design 13, S7.1 A3/A4).

Constructs ONLY hand-written display models — no app, no store, no service.
Verifies the shared page-module contract (assert_page_module_holds_no_app_store_or_service)
and pure-import guards.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from kanamemory import ui_components as u
from kanamemory.retention.model import (
    CenterMode,
    CheckDoneItem,
    CheckDoneModel,
    CheckResultModel,
    DiagnosticResultModel,
    DiagnosticSummaryModel,
    DiagnosticSummaryRow,
    DiagnosticWaitModel,
    RetentionCenterModel,
    ScopeFormSummary,
)
from kanamemory.retention.ui import pages
from support.fake_ui import View, descendants, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    def box(kind):
        def make(*children, **style):
            return View(*children, style=(kind, style))
        return make

    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "speaker_button", lambda handler, desc="", **style: View(text="🔊 " + desc, on_press=handler, style=("speaker", style)))
    monkeypatch.setattr(u, "row", box("row"))
    monkeypatch.setattr(u, "col", box("col"))
    monkeypatch.setattr(pages.answer_feedback, "build_answer_feedback", lambda info: View(text="判定", style=("verdict", info)))
    monkeypatch.setattr(pages.answer_result_ui, "entered_answer_row", lambda _u, text, **kw: View(text="你的回答：" + text))


def _imported_names(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text("utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (node.module or "")
            names.add(prefix)
            for alias in node.names:
                names.add(f"{prefix}.{alias.name}")
    return names


def _click_in(widgets: list, caption: str) -> None:
    root = View(*widgets)
    for node in descendants(root):
        if getattr(node, "text", None) == caption and callable(getattr(node, "on_press", None)):
            node.on_press(node)
            return
    raise AssertionError(f"button {caption!r} not found in {text_of(root)!r}")


def test_retention_ui_modules_are_c4_pure():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "retention" / "ui" / "pages.py")
    forbidden = {
        "app",
        "domain",
        "learning_store",
        "sqlite3",
        "service",
        "retention_runtime",
        "retention_check",
        "retention_session",
    }
    for rel in ("retention/ui/__init__.py", "retention/ui/pages.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            assert not (set(name.split(".")) & forbidden), f"{rel} must not import {name}"


def test_center_page_renders_all_modes_and_invokes_callbacks(fake_ui):
    events = []
    cb = pages.CenterCallbacks(
        on_continue_diagnostic=lambda eid: events.append(("diag", eid)),
        on_continue_check=lambda eid: events.append(("check", eid)),
        on_open_scope=lambda w=None: events.append(("scope",)),
        on_reentry_scope=lambda: events.append(("reentry",)),
        on_dismiss_reentry=lambda: events.append(("dismiss",)),
        on_start_check=lambda fam: events.append(("start", fam)),
        on_restore_ai_plan=lambda pid: events.append(("ai", pid)),
        on_open_scope_form=lambda fid: events.append(("form", fid)),
        on_open_settings=lambda w=None: events.append(("settings",)),
    )

    # Idle with reentry, previous results, AI plan and recent form
    idle_model = RetentionCenterModel(
        mode=CenterMode.IDLE,
        show_reentry=True,
        latest_diagnostic_id="d-old",
        latest_check_id="c-old",
        saved_ai_plan_id="ai-1",
        recent_forms=(ScopeFormSummary("f-1", "检查词汇 · 2 项"),),
    )
    widgets = pages.build_center_page(idle_model, cb)
    assert widgets[0].text == "检查已学内容"
    _click_in(widgets, "由浅到深检查")
    _click_in(widgets, "继续原计划")
    _click_in(widgets, "上次掌握检查结果")
    _click_in(widgets, "上次检查结果")
    _click_in(widgets, "试做 3 项新单词")
    _click_in(widgets, "上次 AI 检查建议")
    _click_in(widgets, "检查词汇 · 2 项")
    _click_in(widgets, "练习设置")
    assert events == [
        ("reentry",),
        ("dismiss",),
        ("diag", "d-old"),
        ("check", "c-old"),
        ("start", "word"),
        ("ai", "ai-1"),
        ("form", "f-1"),
        ("settings",),
    ]

    # Active diagnostic replaces idle actions
    diag_widgets = pages.build_center_page(
        RetentionCenterModel(mode=CenterMode.ACTIVE_DIAGNOSTIC, active_id="d-live"),
        cb,
    )
    body = text_of(View(*diag_widgets))
    assert "继续掌握检查" in body and "试做 3 项新单词" not in body


def test_diagnostic_gap_advice_is_visible_once_without_extra_rating(fake_ui):
    from kanamemory import multi_cloze
    from kanamemory.retention.display import build_diagnostic_result_model
    from support.multi_cloze_support import question

    q = question()
    answer = multi_cloze.encode_answer(["は", "で"])
    result = dict(multi_cloze.grade_answer(q, answer), outcome="unresolved", answered_text=answer,
                  assisted=False, assessment=dict(assessment_eligible=True, settlement_channel="formal"))
    row = dict(question=q, result=result, credit_revoked=False)
    model = build_diagnostic_result_model(dict(purpose="check_and_adjust"), row, audio_text="", is_pitch=False,
                                          pitch_entered_label=None, answer_text_role="study", prompt_text_role="study")
    events = []
    widgets = pages.build_diagnostic_result_page(
        model, budget_widget=u.label("1/6"), permission_widget=u.col(), answer_widget=u.label("私は学校へ行きます。"),
        near_widget=None, help_widget=u.col(), mid_widgets=[], status_widget=u.label(""),
        cb=pages.DiagnosticResultCallbacks(on_play_answer=None, on_detail=lambda w: None,
                                          on_advance=events.append, on_pause=lambda w: None))
    body = text_of(View(*widgets))
    assert body.count("目标空已填对") == 1 and "第 2 空" in body and "间隔不变" in body
    assert "记住了" not in body and "cloze1:" not in body
    _click_in(widgets, "继续")
    assert events == [None]


def test_check_and_diagnostic_result_wait_done_and_summary_pages(fake_ui):
    events = []
    done_widgets = pages.build_check_done_page(
        CheckDoneModel("本次检查已保存，学习计划未改变。", (CheckDoneItem("w1", "先生 · 查看与加入"),)),
        on_open_detail=lambda cid: events.append(("detail", cid)),
        on_retry=lambda w=None: events.append(("retry",)),
        on_home=lambda w=None: events.append(("home",)),
    )
    _click_in(done_widgets, "先生 · 查看与加入")
    _click_in(done_widgets, "再试一组")
    _click_in(done_widgets, "回到今日")
    assert events == [("detail", "w1"), ("retry",), ("home",)]

    check_res_widgets = pages.build_check_result_page(
        CheckResultModel(
            feedback_result={"correct": False, "assisted": False},
            audio_text="せんせい",
            entered_wrong_text="がくせい",
            asked="老师",
            known_wrong_note="注意区分",
            explanation="先生表示老师",
            option_notes="选项说明",
            footer_note="本次只作检查，不调整复习。",
            answer_text_role="study",
            prompt_text_role="ui",
        ),
        answer_widget=u.label("先生"),
        near_widget=None,
        on_speak=lambda w=None: events.append(("speak",)),
        on_advance=lambda w=None: events.append(("adv",)),
    )
    body = text_of(View(*check_res_widgets))
    assert "你的回答：がくせい" in body and "先生表示老师" in body and "选项说明" in body

    ratings = []
    diag_res_widgets = pages.build_diagnostic_result_page(
        DiagnosticResultModel(
            viewed_result={"correct": True, "assisted": False},
            audio_text="",
            entered_wrong_text=None,
            asked=None,
            known_wrong_note=None,
            explanation="语法说明",
            option_notes=None,
            footer_note="按本次作答调整此项复习。",
            formal_correct=True,
            answer_text_role="study",
            prompt_text_role="ui",
        ),
        budget_widget=u.label("1/6"),
        permission_widget=u.col(),
        answer_widget=u.label("です"),
        near_widget=None,
        help_widget=u.button("问 AI", lambda w: None),
        mid_widgets=[],
        status_widget=u.label(""),
        cb=pages.DiagnosticResultCallbacks(
            on_play_answer=None,
            on_detail=lambda w=None: ratings.append("detail"),
            on_advance=lambda r: ratings.append(r),
            on_pause=lambda w=None: ratings.append("pause"),
        ),
    )
    _click_in(diag_res_widgets, "记住了")
    _click_in(diag_res_widgets, "详细")
    assert ratings == [3, "detail"]

    wait_widgets = pages.build_diagnostic_wait_page(
        DiagnosticWaitModel("内容修订涉及的未答题已保留", has_retired=True),
        on_replace=lambda w=None: None,
        on_settings=lambda w=None: None,
        on_pause=lambda w=None: None,
        on_finish=lambda w=None: None,
    )
    assert "替换待核题并继续" in text_of(View(*wait_widgets))

    summary_events = []
    summary_widgets = pages.build_diagnostic_summary_page(
        DiagnosticSummaryModel(
            heading="本次检查了 1/2 项",
            adjusted_note="复习间隔未改变。",
            rows=(
                DiagnosticSummaryRow("w1", "先生 · 独立输入答对", "entry-1"),
                DiagnosticSummaryRow("w2", "学生 · 尚未检查", None),
            ),
            unavailable_note="有 1 项这次没有可用的检查题，未计入本次检查。",
            continue_original_count=1,
            material_id="mat-1",
            has_material_teaching=True,
        ),
        pages.DiagnosticSummaryCallbacks(
            on_open_dialogue=lambda eid: summary_events.append(("dlg", eid)),
            on_continue_learning=lambda w=None: summary_events.append(("cont",)),
            on_open_material_task=lambda mid: summary_events.append(("task", mid)),
            on_open_material_study=lambda mid: summary_events.append(("study", mid)),
            on_open_center=lambda w=None: summary_events.append(("center",)),
            on_home=lambda w=None: summary_events.append(("home",)),
        ),
    )
    _click_in(summary_widgets, "问 AI")
    _click_in(summary_widgets, "回到这批材料")
    _click_in(summary_widgets, "看相关讲解")
    assert summary_events == [("dlg", "entry-1"), ("task", "mat-1"), ("study", "mat-1")]
