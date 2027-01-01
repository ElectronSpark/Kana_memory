"""C4 contract and pure widget tests for content_library/ui/pages.py (Design 13 S7.6b)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from kanamemory.content_library import display
from kanamemory.content_library.ui import pages
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


def test_content_library_page_module_c4_contract():
    assert_page_module_holds_no_app_store_or_service(Path(pages.__file__).resolve())


def test_build_libraries_page_and_precheck_page(monkeypatch):
    class FakeNode:
        def __init__(self, *children, text="", on_press=None, on_change=None, value=None, **kw):
            self.children = list(children)
            self.text = text
            self.on_press = on_press
            self.on_change = on_change
            self.value = value

        def clear(self):
            self.children.clear()

        def add(self, *children):
            self.children.extend(children)

    fake_u = SimpleNamespace(
        MUTED="muted",
        col=lambda *c, **kw: FakeNode(*c),
        label=lambda text, **kw: FakeNode(text=text),
        button=lambda text, on_press, **kw: FakeNode(text=text, on_press=on_press),
        switch=lambda text, value=False, on_change=None, **kw: FakeNode(text=text, value=value, on_change=on_change),
        activity_indicator=lambda **kw: FakeNode(text="<spinner>"),
        toga=SimpleNamespace(
            InfoDialog=lambda t, b: ("info", t, b),
            ConfirmDialog=lambda t, b: ("confirm", t, b),
        ),
    )
    monkeypatch.setattr(pages, "u", fake_u)

    model = display.build_libraries_page_model(
        [
            {
                "library_id": "author.a",
                "title": "库 A",
                "version": "1.0",
                "check": "已通过",
                "source_kind": "file",
                "source_name": "a.kmlib",
                "installed_at_utc": "2026-11-28T00:00:00+00:00",
                "source_sha256": "1111222233334444",
                "signature_status": "unsigned",
                "key_fingerprint": "",
                "families": {"word": 2},
                "route_count": 0,
                "routes_ignored": 0,
                "routes_ignored_reasons": (),
                "learned": 1,
                "orphaned": 0,
                "status_text": "",
                "is_core": False,
                "removable": True,
                "enabled": True,
            }
        ],
        working=False,
        status_phase=None,
        status_file_name=None,
        wait_note="等待",
        pending=True,
        restart_note=None,
        can_restart=True,
        mismatch=False,
        replaced=None,
    )
    toggled = []
    removed = []
    handles = pages.build_libraries_page(
        model,
        note_builder=lambda text: FakeNode(text=text),
        entry_card_builder=lambda *children, **kw: FakeNode(*children),
        focus_widgets_by_row=[[]],
        on_back=lambda _w: None,
        on_restart=lambda _w: None,
        on_add=lambda _w: None,
        on_toggle=lambda lid, w: toggled.append((lid, w)),
        on_remove=lambda lid: removed.append(lid),
    )
    assert "author.a" in handles.switches
    handles.switches["author.a"].on_change(handles.switches["author.a"])
    assert toggled == [("author.a", handles.switches["author.a"])]
    assert handles.restart_slot is not None

    assert pages.build_info_dialog("t", "b") == ("info", "t", "b")
    assert pages.build_confirm_dialog("t", "b") == ("confirm", "t", "b")
