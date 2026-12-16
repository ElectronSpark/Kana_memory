"""C4 page-contract tests for kanamemory.ai_assistant.ui.* (Design 13 S7.5b A4).

Constructs ONLY hand-written display models — no app, no store, no service.
"""
from __future__ import annotations

import pathlib
from types import SimpleNamespace

import pytest

from kanamemory import ui_components as u
from kanamemory.ai_assistant.model import (
    AICandidatePageModel,
    AICenterPageModel,
    AIFeedbackPageModel,
    AIFormPageModel,
    AIInboxPageModel,
    AIInboxRowModel,
    AIPracticeDonePageModel,
    AIProposalPageModel,
    AIQuestionChoiceModel,
    AIQuestionPageModel,
    AIQuestionPreviewPageModel,
    AITargetPickerPageModel,
    AITargetRowModel,
    CandidateKindSectionModel,
    CandidateQuestionCardModel,
    MaterialRevisionPageModel,
    MaterialSourceCopiesPageModel,
    MaterialTaskListItemModel,
    MaterialTaskPageModel,
    MaterialTasksPageModel,
    MaterialUsageItemRow,
    MaterialUsagePageModel,
    MaterialVerificationPageModel,
    ProposalExampleCardModel,
    ProposalItemCardModel,
    ProposalRefModel,
    RevisionConflictRowModel,
    SourceCopyOwnerButton,
    SourceCopyRowModel,
    VerificationClaimRowModel,
)
from kanamemory.ai_assistant.ui import authoring_pages, material_pages, practice_pages
from support.fake_ui import View, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    fake_toga = SimpleNamespace(
        TextInput=lambda value="", placeholder="", on_change=None, style=None, **kw: View(
            value=value, placeholder=placeholder, on_change=on_change, style=style, enabled=True, **kw
        ),
        MultilineTextInput=lambda value="", placeholder="", on_change=None, style=None, **kw: View(
            value=value, placeholder=placeholder, on_change=on_change, style=style, enabled=True, **kw
        ),
        Switch=lambda text="", value=False, style=None, **kw: View(text=text, value=value, style=style, **kw),
        ConfirmDialog=lambda title, message: SimpleNamespace(title=title, message=message),
    )
    monkeypatch.setattr(u, "toga", fake_toga)
    monkeypatch.setattr(u, "Pack", lambda **style: SimpleNamespace(**style))
    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, enabled=True, style=("button", style)))
    monkeypatch.setattr(u, "switch", lambda text, value=False, **style: View(text=text, value=value, style=("switch", style)))
    monkeypatch.setattr(u, "col", lambda *children, **style: View(*children, style=("col", style)))
    monkeypatch.setattr(u, "row", lambda *children, **style: View(*children, style=("row", style)))
    monkeypatch.setattr(u, "speaker_button", lambda handler, label="朗读": View(text=label, on_press=handler))


@pytest.mark.parametrize("filename", ["material_pages.py", "authoring_pages.py", "practice_pages.py"])
def test_ai_assistant_ui_modules_hold_no_app_store_or_service(filename):
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "ai_assistant" / "ui" / filename)


def test_material_pages_builders(fake_ui):
    usage = material_pages.build_material_usage_page(
        MaterialUsagePageModel(
            proposal_id="p1",
            generation=3,
            rows=(MaterialUsageItemRow(group="items", item_id="i1", label="学习项 · 先生  ✓"),),
            has_unmanaged_kept_examples=True,
        ),
        on_disable=lambda _w: None,
        on_enable=lambda _w: None,
        on_source_copies=lambda _w: None,
        on_back=lambda _w: None,
    )
    usage.controls["items"]["i1"].value = True
    usage.controls["items"]["i1"].on_change(usage.controls["items"]["i1"])
    assert usage.source_switch.value is False
    usage.source_switch.value = True
    usage.source_switch.on_change(usage.source_switch)
    assert usage.controls["items"]["i1"].value is False

    copies = material_pages.build_material_source_copies_page(
        MaterialSourceCopiesPageModel(
            proposal_id="p1",
            offset=0,
            total_candidates=1,
            rows=(
                SourceCopyRowModel(
                    group="examples",
                    item_id="e1",
                    switch_label="正文 · 先生です。",
                    status_text="随来源使用",
                    owners=(SourceCopyOwnerButton(label="11-28 10:00 · 仍在使用", proposal_id="p1"),),
                ),
            ),
            feedback_fragment={"kind": "material_source_copies"},
        ),
        on_open_proposal=lambda _p: None,
        on_decide=lambda _ext: None,
        on_prev=lambda: None,
        on_next=lambda: None,
        on_back=lambda: None,
    )
    assert ("examples", "e1") in copies.controls

    rev = material_pages.build_material_revision_page(
        MaterialRevisionPageModel(
            identity="j1",
            feedback_fragment={"kind": "material_revision"},
            has_record=False,
            changes=(),
            child_id=None,
            has_response=False,
            conflicts=(RevisionConflictRowModel(claim_id="c1", value_text="val", checked=True, note="note"),),
            truncated_conflicts=False,
        ),
        on_view_child=lambda _c: None,
        on_start_revision=lambda _ids: None,
        on_back=lambda: None,
    )
    assert "生成一次修订稿" in text_of(View(*rev))

    tasks = material_pages.build_material_tasks_page(
        MaterialTasksPageModel(offset=0, total_jobs=1, items=(MaterialTaskListItemModel(job_id="j1", label="11-28 · 运行中"),)),
        on_new_analyze=lambda: None,
        on_open_task=lambda _j: None,
        on_prev=lambda: None,
        on_next=lambda: None,
    )
    assert "11-28 · 运行中" in text_of(View(*tasks))

    task_widgets = material_pages.build_material_task_page(
        MaterialTaskPageModel(
            identity="j1",
            status_heading="文本解析 · 材料待核验",
            feedback_fragment={"kind": "material_workflow"},
            budget_line="调用额度 100/1,000 token",
            proposal_id="p1",
            proposal_summary="1 个学习项 · 2 条例句",
            has_report=True,
            report_summary="1 项已有核据 · 1 项待核",
            can_start_review=True,
            has_revision=False,
            can_start_revision=False,
            revision_of=None,
            is_transport_unknown=False,
            is_running=False,
        ),
        study_action_widgets=(),
        on_open_proposal=lambda _p: None,
        on_open_usage=lambda _p: None,
        on_open_references=lambda: None,
        on_check_locally=lambda: None,
        on_open_verification=lambda: None,
        on_start_review=lambda: None,
        on_open_revision=lambda _i: None,
        on_refresh=lambda: None,
        on_cancel=lambda: None,
        on_back_to_list=lambda _w: None,
    )
    assert "AI 复核待核内容" in text_of(View(*task_widgets))

    verif = material_pages.build_material_verification_page(
        MaterialVerificationPageModel(
            identity="j1",
            offset=0,
            total_claims=1,
            rows=(VerificationClaimRowModel(heading="词义 · 已有核据", model_note="ok"),),
        ),
        on_prev=lambda: None,
        on_next=lambda: None,
        on_back=lambda: None,
    )
    assert "词义 · 已有核据" in text_of(View(*verif))


@pytest.mark.parametrize("docked", [True, False])
def test_android_ai_controls_keep_choice_order_and_navigation(fake_ui, monkeypatch, docked):
    monkeypatch.setattr(u, "current_platform", "android")
    monkeypatch.setattr(u, "has_answer_dock", lambda: docked)
    selected = []
    prompt = View(text="prompt")
    prompt._feedback_fragment = {}
    choices = ("乙", "甲", "丙")
    built = practice_pages.build_ai_question_page(
        AIQuestionPageModel(question_id="q", question={"prompt": "問", "input_mode": "choice",
                            "choices": list(choices)}, draft={}, has_prompt_audio=False, is_choice_mode=True,
                            choices=tuple(AIQuestionChoiceModel(label=x, text_role="ui") for x in choices)),
        prompt_block=prompt, typed_controls=(), on_reveal=lambda: None, on_tutor=lambda: None,
        on_play_prompt=lambda: None, on_submit_choice=selected.append, on_submit_typed=lambda: None)
    targets = next(w._answer_targets for w in built.children if hasattr(w, "_answer_targets"))
    for button in targets:
        button.on_press(button)
    assert tuple(selected) == choices
    footer = u.practice_footer(View(text="问 AI"), View(text="下一题"))
    assert footer[-1]._answer_dock is docked
    assert [w.text for w in footer[-1].children] == ["问 AI", "下一题"]


def test_authoring_and_practice_pages_builders(fake_ui):
    center = authoring_pages.build_ai_center_page(
        AICenterPageModel(
            show_shared_button=True,
            shared_button_label="分享文本（2 份）",
            has_jobs=True,
            remaining_questions=3,
            has_preview=True,
            has_unfinished_input=True,
            pending_proposals_count=1,
        ),
        on_tutor=lambda _w: None,
        on_shared_inbox=lambda _w: None,
        on_material_tasks=lambda _w: None,
        on_retention_check=lambda _w: None,
        on_continue_practice=lambda _w: None,
        on_question_preview=lambda _w: None,
        on_resume_input=lambda _w: None,
        on_form_questions=lambda _w: None,
        on_target_picker=lambda _w: None,
        on_form_analyze=lambda _w: None,
        on_inbox=lambda _w: None,
        on_service_settings=lambda _w: None,
    )
    rendered_center = text_of(View(*center))
    assert "分享文本（2 份）" in rendered_center and "继续 AI 练习（剩 3 题）" in rendered_center

    picker = authoring_pages.build_ai_target_picker_page(
        AITargetPickerPageModel(query="q", offset=0, total_items=1, rows=(AITargetRowModel(item_id="w1", label="先生 · 老师"),)),
        on_search=lambda _q: None,
        on_choose_target=lambda _t: None,
        on_prev=lambda: None,
        on_next=lambda: None,
    )
    assert picker.query_input.value == "q"

    form = authoring_pages.build_ai_form_page(
        AIFormPageModel(
            mode="analyze",
            screen_title="解析日文",
            target_title=None,
            target_text_role="ui",
            available_targets_count=None,
            source_text="雨です。",
            count_value="3",
            count_placeholder="1—8",
            count_label="最多建议的新学习项",
            topic_value="",
            generate_label="解析并建议",
        ),
        on_change=lambda _w: None,
        on_import_file=lambda _w: None,
        on_select_scope=lambda _w: None,
        on_generate=lambda _w: None,
        on_cancel=lambda _w: None,
    )
    assert form.cancel_button.enabled is False and "source_text" in form.fields

    inbox = authoring_pages.build_ai_inbox_page(
        AIInboxPageModel(show_all=False, offset=0, total_proposals=1, rows=(AIInboxRowModel(proposal_id="p1", label="文本解析 · 1 个学习项"),)),
        on_toggle_all=lambda: None,
        on_open_proposal=lambda _p: None,
        on_prev=lambda: None,
        on_next=lambda: None,
    )
    assert "查看全部记录" in text_of(View(*inbox))

    proposal = authoring_pages.build_ai_proposal_page(
        AIProposalPageModel(
            proposal_id="p1",
            feedback_fragment={"kind": "ai_proposal"},
            items=(
                ProposalItemCardModel(
                    item_id="i1", title="先生", text_role="study", summary="老师", status_text="待确认",
                    is_pending=True, retained_actions=(),
                ),
            ),
            related_targets=(),
            examples=(
                ProposalExampleCardModel(
                    example_id="e1",
                    status_text="待确认",
                    is_pending=True,
                    related_ref_ids=("r1",),
                    refs=(
                        ProposalRefModel(
                            ref_id="r1", header="先生 · 老师", explanation=None, state="pending",
                            switch_label="保留此关联", switch_default=True, kept_status_text=None,
                        ),
                    ),
                ),
            ),
            activate_ref_ids=(),
        ),
        example_header_widgets={"e1": (View(text="先生です。"),)},
        ref_hint_widgets={},
        is_active_controls=lambda _c: True,
        on_usage=lambda: None,
        on_candidate=lambda _i: None,
        on_enroll=lambda _i: None,
        on_more_examples=lambda _i: None,
        on_view_target=lambda _i: None,
        on_decide=lambda _k: None,
        on_activate_refs=lambda _r: None,
        on_back_inbox=lambda _w: None,
    )
    proposal.review_controls["examples"]["e1"].value = False
    proposal.review_controls["examples"]["e1"].on_change(proposal.review_controls["examples"]["e1"])
    assert proposal.review_controls["references"]["r1"].value is False

    cand = authoring_pages.build_ai_candidate_page(
        AICandidatePageModel(
            title="先生", text_role="study", reading="せんせい", feedback_fragment={"kind": "ai_candidate_lesson"},
            prerequisite="先了解：假名", depends_on_line=None,
            sections=(
                CandidateKindSectionModel(
                    kind_label="词义理解",
                    cards=(
                        CandidateQuestionCardModel(
                            task="选择词义", prompt="先生", choices_line="选项：老师 ／ 学生",
                            answer_line="答案：老师", feedback="说明", alternatives_line=None,
                            known_wrong_line=None, strict=False, index=0,
                        ),
                    ),
                ),
            ),
        ),
        teaching_widget=View(text="teaching"),
        example_widgets=(View(text="ex"),),
        question_order_widgets={},
    )
    assert "词义理解" in text_of(View(*cand))

    preview = practice_pages.build_ai_question_preview_page(
        AIQuestionPreviewPageModel(question_count=4, feedback_fragment={"kind": "ai_question_candidates"}),
        on_accept=lambda _w: None,
        on_discard=lambda _w: None,
    )
    assert "已生成 4 题" in text_of(View(*preview))

    done = practice_pages.build_ai_practice_done_page(
        AIPracticeDonePageModel(message="这一批已完成。"),
        on_generate_more=lambda _w: None,
        on_leave=lambda _w: None,
    )
    assert "这一批已完成。" in text_of(View(*done))

    prompt_view = View(text="prompt")
    prompt_view._feedback_fragment = {}
    q_built = practice_pages.build_ai_question_page(
        AIQuestionPageModel(
            question_id="q1",
            question={"prompt": "先生", "input_mode": "choice", "choices": ["老师", "学生"]},
            draft={},
            has_prompt_audio=True,
            is_choice_mode=True,
            choices=(AIQuestionChoiceModel(label="老师", text_role="ui"), AIQuestionChoiceModel(label="学生", text_role="ui")),
        ),
        prompt_block=prompt_view,
        typed_controls=(),
        on_reveal=lambda: None,
        on_tutor=lambda: None,
        on_play_prompt=lambda: None,
        on_submit_choice=lambda _a: None,
        on_submit_typed=lambda: None,
    )
    assert prompt_view._feedback_fragment["kind"] == "ai_question"
    assert "朗读题干" in text_of(View(*q_built.children))

    fb = practice_pages.build_ai_feedback_page(
        AIFeedbackPageModel(
            question_id="q1",
            question={"answer": "老师"},
            result={"correct": True, "answer": "老师"},
            has_answer_audio=True,
            entered_answer_text=None,
            answer_text_role="ui",
            explanation_text="解释",
            has_detail_target=True,
        ),
        answer_block=View(text="老师"),
        order_translation_widgets=(),
        on_play_answer=lambda _w: None,
        on_tutor=lambda: None,
        on_detail=lambda: None,
        on_finish=lambda: None,
    )
    assert "下一题" in text_of(View(*fb)) and "详细" in text_of(View(*fb))
    assert practice_pages.make_exit_confirm_dialog().title == "返回首页？"
