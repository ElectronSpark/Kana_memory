"""C4 contract and pure display/widget tests for feedback/ui/pages.py (Design 13 S7.6a)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from kanamemory.feedback import display
from kanamemory.feedback.ui import pages
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


def test_feedback_page_module_c4_contract():
    assert_page_module_holds_no_app_store_or_service(Path(pages.__file__).resolve())


def test_feedback_display_models():
    ctx = {
        "page": {"title": "练习页", "name": "question"},
        "completeness": {"complete": False},
        "widget_tree": {"label": "A", "hidden": {"visible": False}, "fragment_index": 1},
    }
    preview = display.feedback_preview(ctx)
    assert "hidden" not in preview["widget_tree"] and "fragment_index" not in preview["widget_tree"]

    ed = display.build_editor_model(ctx, has_screenshot=True)
    assert ed.page_title == "练习页" and ed.incomplete_warning is True and ed.has_screenshot is True

    mgr = display.build_manager_model(
        [{"id": "f1", "note": "说明", "status": "open", "category": "other", "created_at": "2026-11-28T00:00:00+00:00"}],
        total=1,
        status="open",
        query="",
        offset=0,
        selected={"f1"},
        export_defaults={"format": "zip", "archive": True},
        latest_batch_id="b1",
    )
    assert mgr.total_line == "共 1 条" and mgr.rows[0].selected is True and mgr.latest_batch_id == "b1"
    assert display.selection_summary_text(3, 1) == "已选 3 条（其中 1 条不在本页）"
    assert "发送本组 2 条" in display.analysis_consent_body(2, base_url="https://x", model_name="m")
    assert "本次最多 3 次" in display.batch_consent_body(4, 3, base_url="https://x", model_name="m")


def test_feedback_page_builders_wire_controls(monkeypatch):
    class FakeNode:
        def __init__(self, *children, text="", value=None, on_press=None, on_change=None, **kw):
            self.children = list(children)
            self.text = text
            self.value = value
            self.on_press = on_press
            self.on_change = on_change
            self.enabled = True

        def add(self, *children):
            self.children.extend(children)

        def clear(self):
            self.children.clear()

    fake_u = SimpleNamespace(
        MUTED="muted",
        ENTRY_BACKGROUNDS=("c0", "c1", "c2"),
        Pack=lambda **kw: SimpleNamespace(**kw),
        col=lambda *c, **kw: FakeNode(*c),
        row=lambda *c, **kw: FakeNode(*c),
        label=lambda text, **kw: FakeNode(text=text),
        button=lambda text, on_press, **kw: FakeNode(text=text, on_press=on_press),
        switch=lambda text, value=False, **kw: FakeNode(text=text, value=value),
        selection=lambda items=(), value=None, **kw: FakeNode(value=value),
        toga=SimpleNamespace(
            TextInput=lambda value="", **kw: FakeNode(value=value),
            MultilineTextInput=lambda value="", **kw: FakeNode(value=value),
            ConfirmDialog=lambda title, body: ("confirm", title, body),
        ),
    )
    monkeypatch.setattr(pages, "u", fake_u)

    ed = display.build_editor_model({"page": {"title": "首页"}}, has_screenshot=False)
    handles = pages.build_editor_page(ed, on_save=lambda _w: None, on_save_analyze=lambda _w: None, on_cancel=lambda _w: None)
    assert handles.category.value == "其他"

    analysis = pages.build_analysis_page("笔记", on_reveal=lambda _w: None, on_run=lambda _w: None, on_back=lambda _w: None)
    toggled = []
    pages.render_analysis_fragments(
        analysis.items,
        display.build_fragment_items(
            [{"id": "b1", "resource_kind": "lesson", "field": "meaning", "value": "含义"}],
            {"b1"},
            opened=True,
        ),
        on_toggle=lambda k, v: toggled.append((k, v)),
    )
    analysis.items.children[0].value = False
    analysis.items.children[0].on_change(analysis.items.children[0])
    assert toggled == [("b1", False)]

    assert pages.build_confirm_dialog("t", "b") == ("confirm", "t", "b")
