"""C4 page contract and unit tests for backup presentation and page builders (Design 13 S7.6b)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from kanamemory.backup import display
from kanamemory.backup.ui import pages
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


def test_backup_page_module_c4_contract():
    path = Path(pages.__file__).resolve()
    assert_page_module_holds_no_app_store_or_service(path)


def test_backup_display_builders():
    assert "假名记忆卡 3 张" in display.restore_summary({"cards": 3, "reviews": 4, "learning_content": 2, "learning_reviews": 5})
    assert "9 次" in display.restore_summary({"cards": 3, "reviews": 4, "learning_content": 2, "learning_reviews": 5})
    assert display.restore_summary({"cards": 3, "reviews": 4}) == "备份含 3 张学习卡、4 次复习。"

    confirm = display.restore_confirm_model({"cards": 1, "reviews": 2}, converted=True)
    assert confirm.title == "恢复学习备份"
    assert confirm.body.startswith("旧格式已转换。\n")
    assert display.export_filename("20261128-010203", previous=False) == "KanaMemory-records-20261128-010203.zip"
    assert display.export_filename("20261128-010203", previous=True) == "KanaMemory-before-restore-20261128-010203.zip"
    assert display.converted_filename("20261128-010203") == "KanaMemory-records-converted-20261128-010203.zip"
    assert display.scoped_export_filename("20261128-010203", "7d") == "KanaMemory-records-7d-20261128-010203.zip"
    assert "学习记录已恢复" in display.reopen_failed_model(committed=True).message
    assert "无法重新打开" in display.reopen_failed_model(committed=False).message


def test_backup_page_builders_wire_cancel_and_exit(monkeypatch):
    class FakeWidget:
        def __init__(self, *children, text="", on_press=None, **kwargs):
            self.children = list(children)
            self.text = text
            self.on_press = on_press
            self.enabled = True

    fake_u = SimpleNamespace(
        label=lambda text, **kw: FakeWidget(text=text),
        button=lambda text, on_press, **kw: FakeWidget(text=text, on_press=on_press),
        col=lambda *children, **kw: FakeWidget(*children),
        toga=SimpleNamespace(ConfirmDialog=lambda title, body: ("confirm", title, body)),
    )
    monkeypatch.setattr(pages, "u", fake_u)

    cancelled = []
    model = display.stage_model("正在准备学习备份…")
    handles = pages.build_busy_view(model, on_cancel=lambda w: cancelled.append(w))
    assert handles.notice.text == "正在准备学习备份…"
    handles.cancel_button.on_press("btn")
    assert cancelled == ["btn"]
    pages.mark_cancelling(handles, model.cancelling_text)
    assert handles.notice.text == model.cancelling_text
    assert handles.cancel_button.enabled is False

    exited = []
    view = pages.build_reopen_failed_view(display.reopen_failed_model(committed=False), on_exit=lambda w: exited.append(w))
    view.children[1].on_press("exit")
    assert exited == ["exit"]

    dlg = pages.build_restore_confirm_dialog(display.restore_confirm_model({"cards": 1, "reviews": 0}, converted=False))
    assert dlg[0] == "confirm" and dlg[1] == "恢复学习备份"
