"""C4 contract and pure widget tests for learning/ui/{kana_intro_pages,settings_pages}.py (Design 13 S7.7a)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from kanamemory.learning import display
from kanamemory.learning.ui import detail_pages, kana_intro_pages, library_pages, settings_pages
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


def test_learning_page_modules_c4_contract():
    for module in (kana_intro_pages, settings_pages, library_pages, detail_pages):
        assert_page_module_holds_no_app_store_or_service(Path(module.__file__).resolve())


def test_learning_settings_and_kana_intro_page_builders(monkeypatch):
    class FakeNode:
        def __init__(self, *children, text="", value=None, on_press=None, on_change=None, **kw):
            self.children = list(children)
            self.text = text
            self.value = value
            self.on_press = on_press
            self.on_change = on_change

    fake_u = SimpleNamespace(
        GREEN="green",
        MUTED="muted",
        row=lambda *c, **kw: FakeNode(*c),
        col=lambda *c, **kw: FakeNode(*c),
        label=lambda text, **kw: FakeNode(text=text),
        button=lambda text, on_press, **kw: FakeNode(text=text, on_press=on_press),
        speaker_button=lambda on_press, label="": FakeNode(text=label, on_press=on_press),
        switch=lambda text, value=False, on_change=None, **kw: FakeNode(text=text, value=value, on_change=on_change),
        selection=lambda items=(), value=None, on_change=None, **kw: FakeNode(value=value, on_change=on_change),
    )
    monkeypatch.setattr(kana_intro_pages, "u", fake_u)
    monkeypatch.setattr(settings_pages, "u", fake_u)

    updates = []
    _, dual, _, touch, _ = settings_pages.interaction_controls(
        dual_choices=False, verdict_touch=True, on_change=lambda name, value: updates.append((name, value)))
    assert not dual.value and touch.value and not updates
    for control in (dual, touch):
        control.value = not control.value
        control.on_change(control)
    assert updates == [("dual_choices", True), ("verdict_touch", False)]

    selected = []
    fam = display.build_kana_familiarity_model(script_label="平假名", prompt="读 あ", handwriting_audio_text=None)
    widgets = kana_intro_pages.build_kana_familiarity_page(
        fam,
        on_speak=lambda _t: None,
        on_select=lambda lvl: selected.append(lvl),
    )
    widgets[3].on_press(None)
    assert selected == ["new"]

    model = display.build_learning_settings_model(
        {"组一": {"k1"}},
        {"k1": "题1"},
        {"k1": "题1"},
        {"k1"},
        system_japanese=False,
        batch_sizes={"word": 4, "grammar": 3},
        size_ranges={"word": (3, 6), "grammar": (2, 4)},
    )
    toggled = []
    handles = settings_pages.build_learning_settings_page(
        model,
        heading_builder=lambda t: FakeNode(text=t),
        on_change_kinds=lambda _w: None,
        on_toggle_system_input=lambda v: toggled.append(v),
        on_change_batch_sizes=lambda _w: None,
        on_continue=lambda _w: None,
        on_add_content=lambda _w: None,
        on_kana_setup=lambda _w: None,
        on_orientation=lambda _w: None,
    )
    handles.system_input.value = True
    handles.system_input.on_change(handles.system_input)
    assert toggled == [True]
    assert "组一" in handles.group_switches

    monkeypatch.setattr(detail_pages, "u", fake_u)
    assert detail_pages.build_feedback_related_rows((), (), caption_fn=display.related_item_caption, on_open=lambda _x: None) == []
    opened = []
    rows = detail_pages.build_feedback_related_rows(
        ({"id": "word:syn:a", "family": "word", "title": "本", "reading": "ほん"},),
        ({"id": "grammar:syn:b", "family": "grammar", "title": "前置"},),
        caption_fn=display.related_item_caption,
        on_open=lambda item: opened.append(item["id"]),
    )
    texts = [node.text for node in rows]
    assert texts == ["本题涉及的其他知识点", "本（ほん）", "本课前置知识", "前置"]
    rows[1].on_press(None)
    rows[3].on_press(None)
    assert opened == ["word:syn:a", "grammar:syn:b"]
