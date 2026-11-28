"""C4 page-contract tests for kanamemory.materials.ui.pages (design 13, S7.3 A3/A4).

Constructs ONLY hand-written display models — no app, no store, no service.
Verifies the shared page-module contract (assert_page_module_holds_no_app_store_or_service)
and pure-import guards.
"""
from __future__ import annotations

import ast
import pathlib
from types import SimpleNamespace

import pytest

from kanamemory import ui_components as u
from kanamemory.materials.model import (
    AdmissionAbilityOption,
    AdmissionItemModel,
    AdmissionPageModel,
    CandidateFactsModel,
    EnrollmentAbilityOption,
    EnrollmentActionModel,
    EnrollmentPageModel,
    EnrollmentTargetModel,
    LessonRevisionModel,
    MaterialActionsModel,
    ReferenceCheckField,
    ReferenceClaimFormModel,
    ReferenceClaimRow,
    ReferenceSourceFormModel,
    ReferencesPageModel,
    SelectionPageModel,
    SelectionParagraph,
    SenseCandidateGroup,
    SenseOptionItem,
    SensesPageModel,
    ShareInboxItem,
    ShareInboxModel,
    StudyLessonModel,
)
from kanamemory.materials.ui import pages
from support.fake_ui import View, descendants, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    def box(kind):
        def make(*children, **style):
            return View(*children, style=(kind, style))
        return make

    fake_toga = SimpleNamespace(
        Switch=lambda text="", value=False, on_change=None, **kw: View(
            text=text, value=value, on_change=on_change, **kw
        ),
        TextInput=lambda placeholder="", value="", on_change=None, **kw: View(
            placeholder=placeholder, value=value, on_change=on_change, **kw
        ),
        MultilineTextInput=lambda placeholder="", value="", on_change=None, **kw: View(
            placeholder=placeholder, value=value, on_change=on_change, **kw
        ),
    )
    monkeypatch.setattr(u, "toga", fake_toga)
    monkeypatch.setattr(u, "Pack", lambda **style: style)
    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "speaker_button", lambda handler, **style: View(text="🔊", on_press=handler, style=("speaker", style)))
    monkeypatch.setattr(u, "switch", lambda text, value=False, on_change=None, **style: View(text=text, value=value, on_change=on_change, enabled=True, style=("switch", style)))
    monkeypatch.setattr(u, "selection", lambda items, value=None, on_change=None, **style: View(items=list(items), value=value, on_change=on_change, style=("selection", style)))
    monkeypatch.setattr(u, "row", box("row"))
    monkeypatch.setattr(u, "col", box("col"))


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


def test_materials_ui_modules_are_c4_pure():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "materials" / "ui" / "pages.py")
    forbidden = {
        "app",
        "domain",
        "learning_store",
        "sqlite3",
        "service",
        "material_runtime",
        "material_study",
        "material_reference",
        "material_share",
        "material_senses",
        "material_admission",
    }
    for rel in ("materials/ui/__init__.py", "materials/ui/pages.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            assert not (set(name.split(".")) & forbidden), f"{rel} must not import {name}"


def test_share_inbox_and_selection_pages_render_and_dispatch(fake_ui):
    events = []
    inbox = ShareInboxModel(
        sync_error=True,
        items=(ShareInboxItem(identity="s1", preview="今日は晴れ", action_label="编辑并解析"),),
        offset=12,
        total=30,
        has_prev=True,
        has_next=True,
    )
    widgets = pages.build_share_inbox_page(
        inbox,
        on_open=lambda sid: events.append(("open", sid)),
        on_discard=lambda sid: events.append(("discard", sid)),
        on_page=lambda off: events.append(("page", off)),
        on_refresh=lambda w: events.append(("refresh",)),
        on_back=lambda w: events.append(("back",)),
    )
    rendered = text_of(View(*widgets))
    assert "部分系统分享尚未取回" in rendered and "今日は晴れ" in rendered
    _click_in(widgets, "编辑并解析")
    _click_in(widgets, "舍弃草稿")
    _click_in(widgets, "上一页")
    _click_in(widgets, "下一页")
    assert events == [("open", "s1"), ("discard", "s1"), ("page", 0), ("page", 24)]

    sel_model = SelectionPageModel(
        paragraphs=(SelectionParagraph(text="第一段。", start=0, end=4, checked=True),)
    )
    sel_widgets, controls, status = pages.build_selection_page(
        sel_model,
        on_apply_selected=lambda: events.append(("selected",)),
        on_apply_full=lambda: events.append(("full",)),
    )
    assert len(controls) == 1 and controls[0][0].value is True and status.text == ""
    _click_in(sel_widgets, "使用所选段落")
    _click_in(sel_widgets, "使用全文")
    assert events[-2:] == [("selected",), ("full",)]


def test_study_enrollment_admission_and_actions_pages(fake_ui):
    events = []
    enroll_widgets = pages.build_enrollment_action_widgets(
        EnrollmentActionModel(kind="retain", proposal_id="p9"),
        on_enroll=lambda: events.append("enroll"),
        on_retain=lambda pid: events.append(("retain", pid)),
        on_admission=lambda: events.append("admission"),
    )
    _click_in(enroll_widgets, "选择保留材料")
    assert events == [("retain", "p9")]

    action_widgets = pages.build_material_actions_widgets(
        MaterialActionsModel(
            show_sense_button=True,
            has_study_or_check=True,
            check_count=2,
            check_label="先检查，再决定",
            has_targets=True,
            study_label="先看讲解",
            extension_count=1,
            extra_check_count=3,
        ),
        enrollment_widgets=[],
        on_senses=lambda: events.append("senses"),
        on_pretest=lambda: events.append("pretest"),
        on_study=lambda: events.append("study"),
        on_extend=lambda: events.append("extend"),
        on_pretest_added=lambda: events.append("added"),
    )
    _click_in(action_widgets, "选择对应词义")
    _click_in(action_widgets, "先看讲解")
    _click_in(action_widgets, "追加新核实内容（1 项）")
    _click_in(action_widgets, "只检查新增内容（3 项）")
    assert events[1:] == ["senses", "study", "extend", "added"]

    lesson_widgets = pages.build_study_lesson_page(
        StudyLessonModel(
            progress_text="1/3",
            feedback_fragment={"kind": "material_prelearn", "target_id": "t1"},
            dictionary_only=True,
            title="学校",
            reading="がっこう",
            meaning="学校",
            show_dictionary_note=True,
        ),
        on_speak=lambda text: events.append(("speak", text)),
        on_advance=lambda: events.append("advance"),
        on_later=lambda: events.append("later"),
    )
    assert lesson_widgets[0]._feedback_fragment == {"kind": "material_prelearn", "target_id": "t1"}
    _click_in(lesson_widgets, "🔊")
    _click_in(lesson_widgets, "继续")
    assert events[-2:] == [("speak", "がっこう"), "advance"]

    facts = pages.build_candidate_facts_page(
        CandidateFactsModel(title="学校", meaning="学校", reading="がっこう"),
        on_speak=lambda: events.append("fact_speak"),
        on_back=lambda: events.append("fact_back"),
    )
    _click_in(facts, "🔊")
    _click_in(facts, "回到材料")
    assert events[-2:] == ["fact_speak", "fact_back"]

    rev = pages.build_lesson_revision_page(
        LessonRevisionModel(title="学校"),
        on_refresh=lambda: events.append("rev_refresh"),
        on_later=lambda: events.append("rev_later"),
    )
    _click_in(rev, "使用已核实的新讲解")
    assert events[-1] == "rev_refresh"

    adm_widgets, adm_controls, _status, _confirm = pages.build_admission_page(
        AdmissionPageModel(
            items=(
                AdmissionItemModel(
                    candidate_id="c1",
                    title="学校",
                    meaning="学校",
                    abilities=(AdmissionAbilityOption(ability="understanding", label="词义"),),
                    waiting_text="读音暂不加入",
                ),
            )
        ),
        on_toggle=lambda w: events.append("toggle"),
        on_confirm=lambda: events.append("adm_confirm"),
        on_cancel=lambda: events.append("adm_cancel"),
    )
    assert "c1" in adm_controls and "读音暂不加入" in text_of(View(*adm_widgets))
    _click_in(adm_widgets, "加入并继续学习")
    assert events[-1] == "adm_confirm"

    enr_widgets, enr_controls, _estatus = pages.build_enrollment_page(
        EnrollmentPageModel(
            message="将加入 1 项。",
            items=(
                EnrollmentTargetModel(
                    target_id="w1",
                    title="学校",
                    text_role="study",
                    abilities=(EnrollmentAbilityOption(ability="understanding", label="理解", checked=True, enabled=True),),
                ),
            ),
            confirm_label="加入并继续学习",
        ),
        on_confirm=lambda: events.append("enr_confirm"),
        on_cancel=lambda: events.append("enr_cancel"),
    )
    assert enr_controls["w1"]["understanding"].enabled is True
    _click_in(enr_widgets, "加入并继续学习")
    assert events[-1] == "enr_confirm"


def test_senses_references_and_claim_form_pages(fake_ui):
    events = []
    sense_widgets, _status = pages.build_senses_page(
        SensesPageModel(
            groups=(
                SenseCandidateGroup(
                    row_index=0,
                    title="橋",
                    meaning="桥",
                    options=(SenseOptionItem(source_id="src1", caption="1. はし · 桥"),),
                ),
            )
        ),
        on_choose=lambda idx, sid: events.append(("choose", idx, sid)),
        on_cancel=lambda: events.append("cancel"),
    )
    _click_in(sense_widgets, "1. はし · 桥")
    assert events == [("choose", 0, "src1")]

    ref_widgets = pages.build_references_page(
        ReferencesPageModel(
            show_sense_button=True,
            source_count_text="1 份参考 · 逐项核对后才用于学习",
            rows=(ReferenceClaimRow(claim_id="cl1", caption="○ 学校 · 词义"),),
            offset=0,
            has_prev=False,
            has_next=False,
        ),
        on_senses=lambda: events.append("senses"),
        on_add_source=lambda: events.append("add"),
        on_open_claim=lambda cid: events.append(("claim", cid)),
        on_page=lambda off: events.append(("page", off)),
        on_back=lambda: events.append("back"),
    )
    _click_in(ref_widgets, "○ 学校 · 词义")
    assert events[-1] == ("claim", "cl1")

    src_widgets, src_controls = pages.build_reference_source_page(
        ReferenceSourceFormModel(label="辞典", locator="p.1", text="摘录"),
        on_change=lambda w: events.append("src_change"),
        on_save=lambda: events.append("src_save"),
        on_save_draft=lambda: events.append("src_draft"),
        on_back=lambda: events.append("src_back"),
    )
    src_controls.label.on_change(src_controls.label)
    _click_in(src_widgets, "保存参考")
    assert events[-2:] == ["src_change", "src_save"]

    claim_widgets, claim_controls = pages.build_reference_claim_page(
        ReferenceClaimFormModel(
            facet_label="词义",
            claim_value_text="学校",
            source_labels=("请选择参考", "1. 辞典"),
            source_texts=("原文摘录",),
            initial_source_index=-1,
            initial_reference_text="",
            initial_excerpt="",
            initial_state_label="仍待核实",
            initial_reason="",
            initial_comparison="",
            check_fields=(ReferenceCheckField(key="c1", label="核对项", value=""),),
            model_note="复核说明",
            stale_draft_notice=None,
        ),
        on_change=lambda w: events.append("claim_change"),
        on_save=lambda: events.append("claim_save"),
        on_back=lambda: events.append("claim_back"),
    )
    claim_controls.source.value = "1. 辞典"
    claim_controls.source.on_change(claim_controls.source)
    assert claim_controls.reference_text.text == "原文摘录"
    _click_in(claim_widgets, "保存本项核据")
    assert events[-2:] == ["claim_change", "claim_save"]
