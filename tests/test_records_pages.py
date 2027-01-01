"""C4 contract and pure widget tests for records/ui/pages.py (Design 13 S7.6b)."""
from __future__ import annotations

from datetime import timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from kanamemory.content_availability import AVAILABLE
from kanamemory.records import display
from kanamemory.records.ui import pages
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


def test_records_page_module_c4_contract():
    assert_page_module_holds_no_app_store_or_service(Path(pages.__file__).resolve())


@pytest.mark.parametrize("narrow", [False, True])
def test_render_records_panel_toggles_history_and_actions(narrow, monkeypatch):
    class FakeBox:
        def __init__(self, *children, text="", on_press=None, **kw):
            self.children = list(children)
            self.text = text
            self.on_press = on_press
            self.enabled = True
            self.style = kw

        def add(self, *children):
            self.children.extend(children)

        def clear(self):
            self.children.clear()

    kit = SimpleNamespace(
        GREEN="green",
        MUTED="muted",
        narrow_controls=lambda: narrow,
        col=lambda *c, **kw: FakeBox(*c),
        row=lambda *c, **kw: FakeBox(*c),
        label=lambda text, **kw: FakeBox(text=text),
        button=lambda text, on_press, **kw: FakeBox(text=text, on_press=on_press, **kw),
    )
    model = display.build_records_page_model(
        {
            "items": [
                {
                    "id": "grammar:1",
                    "title": "〜ている",
                    "family": "grammar",
                    "stage": "done",
                    "availability": AVAILABLE,
                    "units": [
                        {
                            "ability": "understanding",
                            "suspended": 0,
                            "has_pending": False,
                            "question_enabled": False,
                            "prerequisite_blocked": False,
                            "awaiting_rating": False,
                            "due": False,
                            "review_count": 0,
                            "practice_due_at_utc": None,
                            "due_at_utc": None,
                            "latest_rating": None,
                        }
                    ],
                }
            ],
            "total": 1,
            "reviewed": 0,
            "due": 0,
            "offset": 0,
            "limit": 12,
            "has_previous": False,
            "has_next": False,
        },
        [{"content_id": "grammar:1", "question": {"prompt": "P"}, "answered_text": "A", "at": "2026-11-28T00:00:00+00:00"}],
        tz=timezone.utc,
    )
    toggled = []
    named = {}
    monkeypatch.setattr(pages.u, "describe_android", lambda button, name: named.update({button: name}))
    panel = pages.create_records_panel(ui=kit)
    def render():
        pages.render_records_panel(
            panel,
            model,
            is_active=lambda: True,
            on_toggle_ability=lambda cid, ab, p: toggled.append((cid, ab, p)),
            on_move=lambda _o: None,
            ui=kit,
        )
    render()
    # Toggle archived attempts
    history_btn = panel.children[1]
    history_box = panel.children[2]
    assert history_btn.text == "未评级作答 · 最近记录"
    history_btn.on_press(None)
    assert len(history_box.children) == 4
    history_btn.on_press(None)
    assert len(history_box.children) == 0
    # Toggle pause button
    action, = named
    assert "〜ている" in named[action]
    assert ("width" not in action.style) is narrow
    assert (action in panel.children) is narrow
    action.on_press(None)
    assert toggled == [("grammar:1", "understanding", True)]
    render()
    action.on_press(None)
    assert len(toggled) == 1
