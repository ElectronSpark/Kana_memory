"""C4 pure page contract and rendering tests for app_views.ui (Design 13 S7.8b)."""
from __future__ import annotations

from pathlib import Path

from kanamemory import ui_components as u
from kanamemory.app_views import display
from kanamemory.app_views.ui import browse_pages, cards_pages, settings_pages
from support.fake_ui import ScrollView, View, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

ROOT = Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory" / "app_views" / "ui"


def _patch_fake_ui(monkeypatch):
    monkeypatch.setattr(u, "label", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u, "button", lambda text, handler, **kw: View(text=text, on_press=handler, **kw))
    monkeypatch.setattr(u, "col", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "row", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(u, "selection", lambda **kw: View(**kw))
    monkeypatch.setattr(u, "switch", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u.toga, "TextInput", lambda **kw: View(**kw))
    monkeypatch.setattr(u.toga, "ScrollContainer", ScrollView)


def test_app_views_ui_modules_obey_c4_contract():
    assert_page_module_holds_no_app_store_or_service(ROOT / "browse_pages.py")
    assert_page_module_holds_no_app_store_or_service(ROOT / "cards_pages.py")
    assert_page_module_holds_no_app_store_or_service(ROOT / "kanji_pages.py")
    assert_page_module_holds_no_app_store_or_service(ROOT / "settings_pages.py")


def test_browse_cards_and_settings_pages_render_from_models(monkeypatch):
    _patch_fake_ui(monkeypatch)
    kana = browse_pages.build_kana_page(
        display.build_kana_browse_model(large_table=False),
        on_filter_change=lambda w=None: None,
        on_open_catalog=lambda w=None: None,
    )
    assert kana.scroll is True
    assert "历史字音资料目录" in text_of(View(*kana.children))

    words = browse_pages.build_words_page(
        display.build_words_browse_model(),
        on_open_word_drill=lambda w=None: None,
        on_search=lambda w=None: None,
        on_toggle_help=lambda w=None: None,
        on_prev=lambda w=None: None,
        on_next=lambda w=None: None,
    )
    assert "单词拼写" in text_of(View(*words.children))

    cards = cards_pages.build_cards_page(
        display.build_cards_browse_model(),
        note_builder=lambda text: View(text=text),
        on_prev=lambda w=None: None,
        on_next=lambda w=None: None,
    )
    cards_pages.apply_cards_refresh(
        cards.binding,
        (),
        total=0,
        offset=0,
        has_next=False,
        entry_card_builder=lambda *children, **kw: View(*children, **kw),
        on_open_detail=lambda cid: None,
    )
    assert "没有符合条件的内容" in text_of(cards.binding.card_results)

    model_widget = settings_pages.build_model_controls(
        display.build_model_controls_model("not_downloaded", "", compact=False),
        on_download=lambda w=None: None,
        on_check=lambda w=None: None,
    )
    settings = settings_pages.build_settings_page(
        display.build_settings_page_model(
            service_message="就绪",
            pitch={"contour": True, "number": False},
            chinese_voices=(("cmn", "普通话", "就绪"),),
            version="0.36.36",
            build_date="2026-11-28",
        ),
        model_controls_widget=model_widget,
        heading_builder=lambda text: View(text=text),
        note_builder=lambda text: View(text=text),
        entry_card_builder=lambda *children, **kw: View(*children, **kw),
        sample_label_widget=View(text="试播内容：こんにちは"),
        on_pitch_change=lambda w=None: None,
        on_free_ink=lambda w=None: None,
        on_install_tts=lambda w=None: None,
        on_refresh_services=lambda w=None: None,
        on_open_tts_settings=lambda w=None: None,
        on_speak_japanese=lambda w=None: None,
        on_speak_chinese=lambda lang: None,
        on_export_backup=lambda w=None: None,
        on_import_backup=lambda w=None: None,
        on_convert_legacy=lambda w=None: None,
        on_export_previous=lambda w=None: None,
        on_delete_data=lambda w=None: None,
        on_notices=lambda w=None: None,
    )
    assert "单词音高标注" in text_of(View(*settings.children))
    assert settings.binding.pitch_contour_switch.value is True
    assert settings.binding.pitch_number_switch.value is False
