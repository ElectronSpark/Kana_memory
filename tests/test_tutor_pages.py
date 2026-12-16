"""C4 page-contract tests for kanamemory.tutor.ui.pages (design 13, S7.4 A3/A4).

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
from kanamemory.tutor.model import (
    TutorBackgroundGlossModel,
    TutorCenterModel,
    TutorChatModel,
    TutorFeedbackModel,
    TutorLoadingModel,
    TutorMessageModel,
    TutorProfileEventModel,
    TutorProfileModel,
    TutorProfileNoteModel,
    TutorProfilePatternModel,
    TutorProfileTargetModel,
    TutorReorderModel,
    TutorReorderOption,
    TutorWaitModel,
)
from kanamemory.tutor.ui import pages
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
        MultilineTextInput=lambda placeholder="", value="", on_change=None, **kw: View(
            placeholder=placeholder, value=value, on_change=on_change, **kw
        ),
    )
    monkeypatch.setattr(u, "toga", fake_toga)
    monkeypatch.setattr(u, "Pack", lambda **style: style)
    monkeypatch.setattr(u, "font_scale", lambda: 1.0)
    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "speaker_button", lambda handler, label="", **style: View(text="🔊", on_press=handler, style=("speaker", style)))
    monkeypatch.setattr(u, "row", box("row"))
    monkeypatch.setattr(u, "col", box("col"))
    monkeypatch.setattr(pages, "configure_study_ranges", lambda widget, ranges: setattr(widget, "_ranges", ranges))
    monkeypatch.setattr(pages, "build_answer_feedback", lambda result: View(text="答对了" if result.get("correct") else "答错了"))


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


def test_tutor_ui_modules_are_c4_pure():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "tutor" / "ui" / "pages.py")
    forbidden = {
        "app",
        "domain",
        "learning_store",
        "sqlite3",
        "service",
        "tutor_runtime",
        "tutor_store",
        "tutor_engine",
        "tutor_memory",
    }
    for rel in ("tutor/ui/__init__.py", "tutor/ui/pages.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            assert not (set(name.split(".")) & forbidden), f"{rel} must not import {name}"


def test_tutor_cannot_submit_an_older_draft_with_the_fixed_first_block_in_a_later_slot(fake_ui):
    events = []
    controls = pages.build_reorder_controls(
        TutorReorderModel(composed_text="原草稿 · です。猫", has_used=True, options=(), submit_text="です。猫",
                          remaining=0, undo_notice="句首已固定，请撤回 1 块"),
        on_add_part=events.append, on_delete_part=lambda: events.append("undo"), on_submit=events.append,
    )
    submit = controls[-1]
    assert submit.text == "句首已固定，请撤回 1 块" and not submit.enabled
    submit.on_press(submit)
    _click_in(controls, "撤回末项")
    assert events == ["undo"]


def test_center_wait_reorder_and_loading_pages(fake_ui):
    events = []
    center = pages.build_center_page(
        TutorCenterModel(primary_caption="继续针对性练习", show_resume_chat=True),
        on_continue=lambda w: events.append("continue"),
        on_ask=lambda: events.append("ask"),
        on_resume_chat=lambda: events.append("resume_chat"),
        on_profile=lambda w: events.append("profile"),
        on_settings=lambda w: events.append("settings"),
    )
    _click_in(center, "继续针对性练习")
    _click_in(center, "继续上次提问")
    assert events == ["continue", "resume_chat"]

    wait = pages.build_wait_page(
        TutorWaitModel(message="稍后再独立检验。"),
        on_continue=lambda w: events.append("wait_continue"),
        on_back=lambda w: events.append("wait_back"),
    )
    _click_in(wait, "检查并继续")
    assert events[-1] == "wait_continue"

    gloss = pages.build_background_gloss_label(TutorBackgroundGlossModel(text="先生：老师", study_ranges=((0, 2),)))
    assert gloss.text == "先生：老师" and gloss._ranges == [(0, 2)]

    reorder = pages.build_reorder_controls(
        TutorReorderModel(
            composed_text="私",
            has_used=True,
            options=(
                TutorReorderOption(index=0, caption="私", enabled=False),
                TutorReorderOption(index=1, caption="は", enabled=True),
            ),
            submit_text="私",
        ),
        on_add_part=lambda idx: events.append(("add", idx)),
        on_delete_part=lambda: events.append("del"),
        on_submit=lambda text: events.append(("submit", text)),
    )
    _click_in(reorder, "は")
    _click_in(reorder, "提交")
    assert events[-2:] == [("add", 1), ("submit", "私")]

    loading, status = pages.build_loading_page(
        TutorLoadingModel(title="针对性练习", status_text="正在准备下一步…", show_local_button=True),
        on_cancel=lambda w: events.append("cancel"),
        on_local=lambda w: events.append("local"),
    )
    assert status.text == "正在准备下一步…"
    _click_in(loading, "先做本地题")
    assert events[-1] == "local"


def test_tutor_gap_feedback_shows_the_checked_position_once(fake_ui):
    from kanamemory import multi_cloze
    from kanamemory.tutor.display import build_feedback_model
    from support.multi_cloze_support import question

    q = question()
    answer = multi_cloze.encode_answer(["を", "で"])
    result = dict(multi_cloze.grade_answer(q, answer), outcome="incorrect", answered_text=answer, assisted=False)
    model = build_feedback_model(q, result, has_answer_audio=False, has_near_miss=False, has_detail_item=False)
    widgets = pages.build_feedback_page(
        model, answer_widget=View(text="私は学校へ行きます。"), near_miss_widget=None,
        on_play_answer=lambda w: None, on_ask=lambda: None, on_detail=lambda: None, on_finish=lambda: None)
    body = text_of(View(*widgets))
    assert body.count("先核对第 1 空，再看第 2 空。") == 1 and "cloze1:" not in body


def test_review_panel_gates_self_check_and_keeps_confirmation_separate(fake_ui):
    events = []
    panel = pages.build_review_panel("近期反复出错", prompt="本（　）読む", answer="を",
        focus_caption="确认优先复习 3 天", on_focus=lambda w: events.append("confirm"),
        on_ask=lambda w: events.append("ask"))
    assert "を" not in text_of(View(*panel))
    _click_in(panel, "原题自测 · 不计分")
    assert "本（　）読む" in text_of(View(*panel)) and "を" not in text_of(View(*panel))
    _click_in(panel, "核对参考答案")
    assert "を" in text_of(View(*panel)) and not events
    _click_in(panel, "填入问题 · 请 AI 分析")
    assert events == ["ask"]
    _click_in(panel, "确认优先复习 3 天")
    assert events == ["ask", "confirm"]


def test_feedback_chat_and_profile_pages(fake_ui):
    events = []
    fb = pages.build_feedback_page(
        TutorFeedbackModel(
            result={"correct": False},
            has_answer_audio=True,
            wrong_answer_line="我的回答：ちがう",
            known_wrong_text="常见误区",
            explanation_text="语法说明",
            has_detail_item=True,
        ),
        answer_widget=View(text="ただしい"),
        near_miss_widget=None,
        on_play_answer=lambda w: events.append("play"),
        on_ask=lambda: events.append("ask"),
        on_detail=lambda: events.append("detail"),
        on_finish=lambda: events.append("finish"),
    )
    rendered_fb = text_of(View(*fb))
    assert "我的回答：ちがう" in rendered_fb and "常见误区" in rendered_fb and "语法说明" in rendered_fb
    _click_in(fb, "🔊")
    _click_in(fb, "详细")
    _click_in(fb, "下一题")
    assert events == ["play", "detail", "finish"]

    chat_widgets, controls = pages.build_chat_page(
        TutorChatModel(
            initial_draft="草稿",
            initial_status="已保存这次画像更新。",
            finished=False,
            show_diagnostic_button=True,
            latest_messages=(
                TutorMessageModel(text="最新回复", is_assistant=True, feedback_fragment={"kind": "tutor_message"}),
            ),
            empty_history_hint=None,
            back_caption="返回练习",
            has_previous_history=True,
        ),
        on_change=lambda w: events.append("change"),
        on_send=lambda w: events.append("send"),
        on_diagnostic=lambda w: events.append("diag"),
        on_continue_after=lambda w: events.append("cont"),
        on_back=lambda w: events.append("back"),
        on_toggle_history=lambda w: events.append("toggle"),
    )
    assert controls.chat_input.value == "草稿" and controls.chat_status.text == "已保存这次画像更新。"
    _click_in(chat_widgets, "检查掌握情况")
    _click_in(chat_widgets, "之前的对话")
    assert events[-2:] == ["diag", "toggle"]

    prof_widgets = pages.build_profile_page(
        TutorProfileModel(
            notes=(
                TutorProfileNoteModel(
                    claim_id="c1",
                    source_label="你的说明",
                    text="偏好简短例句",
                    feedback_fragment={"kind": "tutor_profile_note"},
                ),
            ),
            targets=(
                TutorProfileTargetModel(
                    header="です · 独立应用 2/3",
                    patterns=(
                        TutorProfilePatternModel(
                            title="助词混淆",
                            subtitle="句尾 · 多次出现",
                            feedback_fragment={"kind": "semantic_error_pattern"},
                        ),
                    ),
                    events=(
                        TutorProfileEventModel(
                            event_id="ev1",
                            text="题干\n错 → 对",
                            feedback_fragment={"kind": "error_evidence"},
                        ),
                    ),
                ),
            ),
        ),
        on_correct_note=lambda cid, text: events.append(("correct", cid, text)),
        on_retract_evidence=lambda eid: events.append(("retract", eid)),
        on_back=lambda w: events.append("prof_back"),
    )
    _click_in(prof_widgets, "保存纠正")
    _click_in(prof_widgets, "移除")
    _click_in(prof_widgets, "这条错误记录不适用")
    assert events[-3:] == [("correct", "c1", "偏好简短例句"), ("correct", "c1", ""), ("retract", "ev1")]
