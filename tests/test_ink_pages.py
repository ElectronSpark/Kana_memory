"""C4 pure page contract and rendering tests for kana_practice.ui.ink_pages (Design 13 S7.8c)."""
from __future__ import annotations

from pathlib import Path

from kanamemory import ui_components as u
from kanamemory.kana_practice.ui import ink_pages
from support.fake_ui import ScrollView, View, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

ROOT = Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory" / "kana_practice" / "ui"


def _patch_fake_ui(monkeypatch):
    monkeypatch.setattr(u, "label", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u, "button", lambda text, handler, **kw: View(text=text, on_press=handler, **kw))
    monkeypatch.setattr(u, "col", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "row", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u.toga, "Canvas", lambda **kw: View(**kw))
    monkeypatch.setattr(u.toga, "ScrollContainer", ScrollView)


def test_ink_pages_module_obeys_c4_contract():
    assert_page_module_holds_no_app_store_or_service(ROOT / "ink_pages.py")


def test_ink_pages_render_free_and_practice_modes(monkeypatch):
    _patch_fake_ui(monkeypatch)
    confirmed = []
    free_handles = ink_pages.build_ink_page(
        free=True,
        script="hiragana",
        visual_prompt=None,
        scroll_page=False,
        is_android=False,
        model_controls_widget=View(text="模型已就绪"),
        question_notice=None,
        answer_hint_widget=None,
        on_press=lambda *a, **kw: None,
        on_drag=lambda *a, **kw: None,
        on_release=lambda *a, **kw: None,
        on_resize=lambda *a, **kw: None,
        on_play_audio=lambda *a, **kw: None,
        on_undo=lambda *a, **kw: None,
        on_clear=lambda *a, **kw: None,
        on_recognize=lambda *a, **kw: None,
    )
    assert free_handles.binding.free_ink is True
    assert "自由书写，不计入复习" in text_of(View(*free_handles.children))

    ink_pages.apply_ink_action_state(free_handles.binding.recognize_button, model_state="ready", busy=False)
    assert free_handles.binding.recognize_button.enabled is True
    assert free_handles.binding.recognize_button.text == "识别笔迹"

    ink_pages.apply_ink_action_state(free_handles.binding.recognize_button, model_state="ready", busy=True)
    assert free_handles.binding.recognize_button.enabled is False
    assert free_handles.binding.recognize_button.text == "识别中…"

    ink_pages.render_ink_candidates(
        free_handles.binding.result_box,
        (("あ", "平假名"), ("ア", "片假名")),
        free=True,
        on_confirm=confirmed.append,
    )
    assert "候选不符可重写" in text_of(free_handles.binding.result_box)

    ink_pages.render_ink_confirmation(
        free_handles.binding.result_box,
        confirmed_label=View(text="あ"),
        kind_label="平假名",
    )
    assert "あ" in text_of(free_handles.binding.result_box)
    assert "平假名" in text_of(free_handles.binding.result_box)

    visual_handles = ink_pages.build_ink_page(
        free=False,
        script="katakana",
        visual_prompt="ka",
        scroll_page=True,
        is_android=False,
        model_controls_widget=View(text="模型已就绪"),
        question_notice=View(text=""),
        answer_hint_widget=View(text="显示答案"),
        on_press=lambda *a, **kw: None,
        on_drag=lambda *a, **kw: None,
        on_release=lambda *a, **kw: None,
        on_resize=lambda *a, **kw: None,
        on_play_audio=lambda *a, **kw: None,
        on_undo=lambda *a, **kw: None,
        on_clear=lambda *a, **kw: None,
        on_recognize=lambda *a, **kw: None,
    )
    text = text_of(View(*visual_handles.children))
    assert "请写片假名" in text
    assert "ka" in text
    assert "根据罗马音书写" in text
