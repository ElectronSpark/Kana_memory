"""Backend tests for M3 (Extra/Retention/Examples/AI) and M4 (Backup/Libraries/Feedback/Ink)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import urllib.request

import pytest

from kanamemory.content_pack import clear_cache as clear_content_cache
from kanamemory.web.server import create_web_server
from tools.build_demo_content import build_demo


@pytest.fixture
def full_web_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    content_dir = tmp_path / "demo_content"
    build_demo(content_dir)
    data_dir = tmp_path / "learner_data"
    monkeypatch.delenv("KANAMEMORY_TEACHING_PACK", raising=False)
    monkeypatch.delenv("KANAMEMORY_LIBRARY_ROOT", raising=False)
    server = create_web_server(data_dir=data_dir, content_root=content_dir, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        server.actor.close()
        os.environ.pop("KANAMEMORY_TEACHING_PACK", None)
        os.environ.pop("KANAMEMORY_LIBRARY_ROOT", None)
        clear_content_cache()


def test_m3_extra_retention_examples_and_ai_screens(full_web_server):
    shell = full_web_server.shell
    tok = shell.bootstrap()["screen"]["page_token"]

    for action, expected_page in (
        ("extra.open", "extra_intro"),
        ("retention.open", "retention_center"),
        ("diagnostic.scope", "diagnostic_scope"),
        ("examples.library", "example_library"),
        ("examples.lexical_library", "lexical_example_library"),
        ("ai_settings.open", "ai_service"),
        ("ai_settings.budget_open", "material_budget_settings"),
        ("tutor.open", "tutor_center"),
        ("tutor.profile", "tutor_profile"),
        ("tutor.chat", "tutor_chat"),
        ("ai.open_center", "ai_center"),
        ("ai.open_form", "ai_form"),
        ("ai.open_tasks", "material_tasks"),
        ("ai.open_inbox", "ai_inbox"),
        ("ai.open_share_inbox", "material_share_inbox"),
    ):
        res = shell.dispatch_action(action, {}, client_token=tok)
        assert res["ok"] is True, (action, res)
        assert res["screen"]["page"] == expected_page
        tok = res["screen"]["page_token"]


def test_m4_backup_export_upload_inspect_and_restore_roundtrip(full_web_server):
    shell = full_web_server.shell
    tok = shell.bootstrap()["screen"]["page_token"]

    r1 = shell.dispatch_action("backup.open", {}, client_token=tok)
    assert r1["ok"] is True and r1["screen"]["page"] == "backup"

    r2 = shell.dispatch_action("backup.export", {}, client_token=r1["screen"]["page_token"])
    assert r2["ok"] is True
    download_effects = [e for e in r2["screen"]["effects"] if e.get("type") == "download"]
    assert len(download_effects) == 1
    download_url = full_web_server.base_url + download_effects[0]["url"]

    with urllib.request.urlopen(download_url, timeout=5) as resp:
        assert resp.status == 200
        backup_bytes = resp.read()
    assert len(backup_bytes) > 100

    # Upload backup back via /api/upload/backup with CSRF token
    req = urllib.request.Request(
        full_web_server.base_url + "/api/upload/backup",
        data=backup_bytes,
        headers={
            "Content-Type": "application/octet-stream",
            "X-KM-Token": full_web_server.session_token,
            "X-KM-Filename": "backup.json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        upload_res = json.loads(resp.read().decode("utf-8"))
    assert upload_res["ok"] is True
    assert upload_res["screen"]["payload"]["staged_summary"] is not None

    # Confirm restore dialog -> execute restore
    r3 = shell.dispatch_action("backup.confirm_restore", {}, client_token=upload_res["screen"]["page_token"])
    assert r3["ok"] is True and r3["screen"]["dialog"] is not None
    r4 = shell.dispatch_action(
        "shell.dialog",
        {"id": r3["screen"]["dialog"]["id"], "choice": "confirm"},
        client_token=r3["screen"]["page_token"],
    )
    assert r4["ok"] is True
    assert r4["screen"]["payload"]["staged_summary"] is None


def test_m4_libraries_feedback_zip_and_free_ink_persistence(full_web_server):
    shell = full_web_server.shell
    tok = shell.bootstrap()["screen"]["page_token"]

    r_lib = shell.dispatch_action("libraries.open", {}, client_token=tok)
    assert r_lib["ok"] is True and r_lib["screen"]["page"] == "content_libraries"

    # Feedback create -> list -> detail -> status update -> export ZIP
    r_fb = shell.dispatch_action("shell.open_feedback", {}, client_token=r_lib["screen"]["page_token"])
    assert r_fb["ok"] is True and r_fb["screen"]["page"] == "report_editor"
    r_sub = shell.dispatch_action(
        "feedback.submit",
        {"category": "layout", "note": "测试 Web 反馈记录与导出"},
        client_token=r_fb["screen"]["page_token"],
    )
    assert r_sub["ok"] is True and r_sub["screen"]["page"] == "report_list", r_sub
    items = r_sub["screen"]["payload"]["items"]
    assert len(items) == 1
    rid = items[0]["id"]

    r_det = shell.dispatch_action("feedback.open_detail", {"id": rid}, client_token=r_sub["screen"]["page_token"])
    assert r_det["ok"] is True and r_det["screen"]["page"] == "report_detail"
    r_up = shell.dispatch_action(
        "feedback.update_status",
        {"id": rid, "status": "resolved"},
        client_token=r_det["screen"]["page_token"],
    )
    assert r_up["ok"] is True
    assert r_up["screen"]["payload"]["record"]["status"] == "resolved"

    r_zip = shell.dispatch_action("feedback.export_zip", {}, client_token=r_up["screen"]["page_token"])
    assert r_zip["ok"] is True
    assert any(e.get("type") == "download" for e in r_zip["screen"]["effects"])

    # Free ink stroke persistence (never fabricates handwriting recognition)
    r_ink = shell.dispatch_action("ink.open_free", {}, client_token=r_zip["screen"]["page_token"])
    assert r_ink["ok"] is True and r_ink["screen"]["page"] == "free_ink"
    assert r_ink["screen"]["payload"]["handwriting_ready"] is False

    strokes = [[[10, 20, 0], [50, 60, 45]], [[80, 30, 100], [120, 90, 160]]]
    r_save = shell.dispatch_action(
        "ink.save_strokes",
        {"strokes": strokes, "ink_width": 360, "ink_height": 240},
        client_token=r_ink["screen"]["page_token"],
    )
    assert r_save["ok"] is True
    assert r_save["screen"]["payload"]["strokes"] == strokes
