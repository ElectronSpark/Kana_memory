"""C4 page-contract tests for kana_practice.ui.feedback_pages and status_pages (design 13, S6.3 A3/A4).

Constructs ONLY hand-written display models — no app, no store, no service.
Verifies the shared page-module contract (assert_page_module_holds_no_app_store_or_service)
and pure-import guards.

Public: synthetic models and fake UI only.
"""
from __future__ import annotations

import ast
import pathlib
from datetime import datetime, timezone

import pytest

from kanamemory import ui_components as u
from kanamemory.kana_practice.display import (
    DependencyWaitModel,
    FeedbackAction,
    KanaFeedbackModel,
    ReviewWaitModel,
    content_blocked_model,
    dependency_wait_model,
    review_wait_model,
    session_done_model,
    settings_blocked_model,
)
from kanamemory.kana_practice.model import SessionDoneSummary
from kanamemory.kana_practice.ui import feedback_pages, status_pages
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
    monkeypatch.setattr(u, "font_scale", lambda: 1.0)
    monkeypatch.setattr(feedback_pages, "build_answer_feedback", lambda info, *, reference="": View(text="判定", style=("verdict", info)))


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


def test_kana_practice_ui_modules_are_c4_pure():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "kana_practice" / "ui" / "feedback_pages.py")
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "kana_practice" / "ui" / "status_pages.py")
    forbidden = {"app", "domain", "learning_store", "sqlite3", "session", "answering", "kana_practice_runtime"}
    for rel in ("kana_practice/ui/__init__.py", "kana_practice/ui/feedback_pages.py", "kana_practice/ui/status_pages.py"):
        imports = _imported_names(APP_ROOT / rel)
        for name in imports:
            assert not (set(name.split(".")) & forbidden), f"{rel} must not import {name}"


def test_android_kana_ratings_match_the_course_grid_and_keep_numeric_values(fake_ui, monkeypatch):
    monkeypatch.setattr(u, "current_platform", "android")
    labels = ("再学一次", "有些困难", "记住了", "很轻松")
    model = KanaFeedbackModel(
        title="作答结果", word_practice=False, feedback_info={"correct": True}, expected_answer="shi",
        answered_text="shi", correct=True, assisted=False, comparison_text_role="ui", comparison_size=24,
        audio_text="", audio_caption="", actions=tuple(
            FeedbackAction(i, label, primary=i == 3, enabled=True) for i, label in enumerate(labels, 1)))
    rated = []
    dock = feedback_pages.feedback_page(model, comparison=View(), on_speak=lambda: None, on_rate=rated.append)[-1]
    assert [[b.text for b in row.children] for row in dock.children] == [
        ["很轻松", "记住了"], ["再学一次", "有些困难"]]
    for row, keys in zip(dock.children, [("easy", "good"), ("again", "hard")]):
        for button, key in zip(row.children, keys):
            style = button.style[1]
            assert style["flex"] == 1 and style["background_color"] == u.RATING_COLORS[key]
            button.on_press(button)
    assert rated == [4, 3, 1, 2]


def test_feedback_page_renders_model_callbacks_and_practice_only_override(fake_ui):
    spoken = []
    rated = []
    model = KanaFeedbackModel(
        title="作答结果",
        word_practice=False,
        feedback_info={"correct": True, "assisted": False},
        expected_answer="shi",
        answered_text="shi",
        correct=True,
        assisted=False,
        comparison_text_role="ui",
        comparison_size=24,
        audio_text="シ",
        audio_caption="清音示范",
        mismatch_note="按片段对照",
        notes=("提示一",),
        actions=(
            FeedbackAction(1, "再学一次", primary=False, enabled=True),
            FeedbackAction(3, "记住了", primary=True, enabled=True),
        ),
    )
    comp = u.label("shi")
    widgets = feedback_pages.feedback_page(
        model,
        comparison=comp,
        rule_widgets=[u.label("规则帮助")],
        on_speak=lambda: spoken.append("シ"),
        on_rate=rated.append,
    )
    root = View(*widgets)
    assert widgets[1] is comp
    txt = text_of(root)
    assert "清音示范" in txt and "按片段对照" in txt and "提示一" in txt and "规则帮助" in txt
    btns = {v.text: v for v in descendants(root) if getattr(v, "on_press", None)}
    assert "记住了" in btns and "再学一次" in btns
    btns["记住了"].on_press(None)
    assert rated == [3]
    speaker = next(v for v in descendants(root) if getattr(v, "on_press", None) and "🔊" in (v.text or ""))
    speaker.on_press(None)
    assert spoken == ["シ"]

    # Practice-only rows replace rating buttons
    override_row = u.button("继续练习", lambda w: None)
    widgets2 = feedback_pages.feedback_page(
        model, comparison=comp, practice_rows=[override_row],
        on_speak=lambda: None, on_rate=rated.append,
    )
    btns2 = {v.text: v for v in descendants(View(*widgets2)) if getattr(v, "on_press", None)}
    assert "继续练习" in btns2 and "记住了" not in btns2


def test_status_pages_render_done_blocked_dependency_and_review_wait(fake_ui):
    events = []

    # Word-drill done
    word_done = session_done_model(SessionDoneSummary(lane="word_romaji", answered=5, item_count=5, session_right=4))
    w_widgets = status_pages.session_done_page(
        word_done, on_primary=lambda: events.append("again"), on_home=lambda: events.append("home"),
    )
    w_root = View(*w_widgets)
    assert "完成 5 词 · 答对 4 词" in text_of(w_root)
    w_btns = {v.text: v for v in descendants(w_root) if getattr(v, "on_press", None)}
    assert "查看复习记录" not in w_btns
    w_btns["再练一组单词"].on_press(None)
    w_btns["回到今日"].on_press(None)
    assert events == ["again", "home"]

    # Main kana done with skipped + practised
    kana_done = session_done_model(
        SessionDoneSummary(lane="main", answered=8, item_count=4, session_right=7, skipped=2, practised=1),
        practised_text="另有 1 题记作练习",
    )
    k_widgets = status_pages.session_done_page(
        kana_done, on_progress=lambda: events.append("progress"), on_home=lambda: events.append("home"),
    )
    k_txt = text_of(View(*k_widgets))
    assert "练习 4 个假名记忆项 · 完成 8 题" in k_txt and "跳过 2 题" in k_txt and "另有 1 题记作练习" in k_txt

    # Content blocked vs settings blocked
    cb = content_blocked_model("main")
    cb_btns = {v.text: v for v in descendants(View(*status_pages.session_wait_page(
        cb, on_primary=lambda: events.append("replace"),
        on_settings=lambda: events.append("settings"), on_home=lambda: events.append("home"),
    ))) if getattr(v, "on_press", None)}
    assert "使用更新后的题目" in cb_btns
    sb = settings_blocked_model("main")
    sb_btns = {v.text: v for v in descendants(View(*status_pages.session_wait_page(
        sb, on_settings=lambda: None, on_home=lambda: None,
    ))) if getattr(v, "on_press", None)}
    assert "使用更新后的题目" not in sb_btns and "练习设置" in sb_btns

    # Dependency wait
    dep = dependency_wait_model(("あ", "い", "あ"), ("拗音规则",))
    assert isinstance(dep, DependencyWaitModel) and dep.symbols_text == "あ · い" and dep.title == "先学所需规则"
    enrolled = []
    dep_widgets = status_pages.dependency_wait_page(
        dep, symbols_widget=u.label(dep.symbols_text),
        on_enroll_rule=enrolled.append, on_resume=lambda: None, on_settings=lambda: None, on_home=lambda: None,
    )
    dep_btns = {v.text: v for v in descendants(View(*dep_widgets)) if getattr(v, "on_press", None)}
    dep_btns["拗音规则"].on_press(None)
    assert enrolled == [0]

    # Review wait
    due = datetime(2026, 11, 28, 15, 30, 0, tzinfo=timezone.utc)
    rw = review_wait_model(due, local_today=due.date(), waiting_count=3, status_text="距离下一题还有 5 分 0 秒。")
    assert isinstance(rw, ReviewWaitModel) and "15:30:00" in rw.due_line and "3 道后续复习题" in rw.note
    views = status_pages.review_wait_page(
        rw, on_continue=lambda: events.append("cont"), on_home=lambda: events.append("home"),
    )
    assert views.status_label.text == rw.status_text
    assert views.wait_button.text == "检查并继续复习"
    views.wait_button.on_press(None)
    assert events[-1] == "cont"
