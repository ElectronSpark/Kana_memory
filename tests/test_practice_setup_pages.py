"""C4 pure page contract and rendering tests for practice_setup.ui (Design 13 S7.8a)."""
from __future__ import annotations

from pathlib import Path

from kanamemory import ui_components as u
from kanamemory.practice_setup import display
from kanamemory.practice_setup.ui import practice_pages, word_drill_pages
from kanamemory.practice_preferences import WORD_DRILL_SCRIPTS, WORD_TABLES
from kanamemory.word_romaji_practice import WORD_DRILL_DIRECTIONS, WORD_ROMAJI_COLLECTIONS
from support.fake_ui import View, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

ROOT = Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory" / "practice_setup" / "ui"


def _patch_fake_ui(monkeypatch):
    monkeypatch.setattr(u, "label", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u, "button", lambda text, handler, **kw: View(text=text, on_press=handler, **kw))
    monkeypatch.setattr(u, "col", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "row", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "selection", lambda **kw: View(**kw))
    monkeypatch.setattr(u, "switch", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u.toga, "TextInput", lambda **kw: View(**kw))


def test_practice_setup_ui_modules_obey_c4_contract():
    assert_page_module_holds_no_app_store_or_service(ROOT / "word_drill_pages.py")
    assert_page_module_holds_no_app_store_or_service(ROOT / "practice_pages.py")


def test_word_drill_page_builds_and_refreshes_from_models(monkeypatch):
    _patch_fake_ui(monkeypatch)
    form = display.build_word_drill_form_model(
        {"count": "10"},
        directions=WORD_DRILL_DIRECTIONS,
        scripts=WORD_DRILL_SCRIPTS,
        collections=WORD_ROMAJI_COLLECTIONS,
        keyboards=WORD_TABLES,
    )
    handles = word_drill_pages.build_word_drill_setup_page(
        form,
        note_builder=lambda text: View(text=text),
        on_start=lambda w=None: None,
        on_resume=lambda w=None: None,
    )
    assert handles.binding.count_input.value == "10"
    refresh = display.build_word_drill_refresh_model(
        direction="罗马音 → 拼假名",
        count_remaining=2,
        needs_update=False,
        limit=10,
        pool_counts={"word_count": 5, "question_count": 5},
        error_text=None,
        starting=False,
    )
    word_drill_pages.apply_word_drill_refresh(handles.binding, refresh)
    assert handles.binding.keyboard_slot.children
    assert handles.binding.resume_slot.children
    assert handles.binding.start_button.text == "追加一组单词"
    assert handles.binding.start_button.enabled is True


def test_practice_setup_page_and_replace_card_render(monkeypatch):
    _patch_fake_ui(monkeypatch)
    prefs = {
        "kind": "综合自适应练习",
        "script": "平假名",
        "word_table": "部分假名（较容易）",
        "research": False,
    }
    form = display.build_practice_setup_form_model(prefs, temporary=False)
    handles = practice_pages.build_practice_setup_page(
        form,
        preferences=prefs,
        note_builder=lambda text: View(text=text),
        entry_card_builder=lambda *children, **kw: View(*children, **kw),
        on_start=lambda w=None: None,
        on_orientation=lambda w=None: None,
    )
    body = View(*handles.children)
    assert "1 · 练习方式" in text_of(body)
    assert "假名练到哪一步" in text_of(body)

    card = practice_pages.build_practice_replace_card(
        display.build_practice_replace_card_model(),
        note_builder=lambda text: View(text=text),
        entry_card_builder=lambda *children, **kw: View(*children, **kw),
        on_resume=lambda w=None: None,
        on_replace=lambda w=None: None,
    )
    assert "还有未完成的练习" in text_of(card)
    assert "结束原批次并开始" in text_of(card)
