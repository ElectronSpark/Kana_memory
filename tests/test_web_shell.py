"""Tests for the M0 Web adapter: StoreActor, WebShellController, and WebServer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from kanamemory.content_pack import clear_cache as clear_content_cache
from kanamemory.web.server import create_web_server
from tools.build_demo_content import build_demo


@pytest.fixture
def demo_web_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    content_dir = tmp_path / "demo_content"
    build_demo(content_dir)
    data_dir = tmp_path / "learner_data"
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><html><body>KanaMemory Web</body></html>", encoding="utf-8")

    monkeypatch.delenv("KANAMEMORY_TEACHING_PACK", raising=False)
    monkeypatch.delenv("KANAMEMORY_LIBRARY_ROOT", raising=False)

    server = create_web_server(
        data_dir=data_dir,
        content_root=content_dir,
        static_dir=static_dir,
        host="127.0.0.1",
        port=0,
        simulate_no_tts=False,
    )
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


def _http_json(url: str, *, method: str = "GET", body: dict | None = None, headers: dict[str, str] | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_bootstrap_health_and_static_serving(demo_web_server):
    status, health = _http_json(demo_web_server.base_url + "/api/health")
    assert status == 200
    assert health["ok"] is True

    status, boot = _http_json(demo_web_server.base_url + "/api/bootstrap")
    assert status == 200
    assert boot["profile"] == "demo"
    assert boot["session_token"]
    assert boot["screen"]["page"] == "home"
    assert boot["screen"]["chrome"]["show_nav"] is True
    assert boot["screen"]["chrome"]["show_back"] is False

    with urllib.request.urlopen(demo_web_server.base_url + "/", timeout=5) as resp:
        assert resp.status == 200
        assert "KanaMemory Web" in resp.read().decode("utf-8")


def test_csrf_token_required_on_post_and_stale_token_rejected(demo_web_server):
    _, boot = _http_json(demo_web_server.base_url + "/api/bootstrap")
    token = boot["session_token"]
    page_token = boot["screen"]["page_token"]

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _http_json(demo_web_server.base_url + "/api/action", method="POST", body={"action": "nav.tab", "params": {"tab": "practice_hub"}})
    assert exc_info.value.code == 403

    status, res = _http_json(
        demo_web_server.base_url + "/api/action",
        method="POST",
        body={"action": "nav.tab", "params": {"tab": "practice_hub"}, "page_token": page_token},
        headers={"X-KM-Token": token},
    )
    assert status == 200
    assert res["ok"] is True
    assert res["screen"]["page"] == "practice_hub"
    assert res["screen"]["page_token"] > page_token

    # Stale token on non-nav action is rejected cleanly with latest screen
    _, stale = _http_json(
        demo_web_server.base_url + "/api/action",
        method="POST",
        body={"action": "shell.back", "params": {}, "page_token": page_token},
        headers={"X-KM-Token": token},
    )
    assert stale["ok"] is False
    assert stale["stale"] is True
    assert stale["screen"]["page"] == "practice_hub"


def test_back_stack_and_focused_confirm_exit(demo_web_server):
    shell = demo_web_server.shell
    shell.register_action(
        "test.open_detail",
        lambda rt, p: shell.navigate(rt, "kana_detail", "假名详情", {"kana_id": p["id"]}, view_key=("kana_detail", p["id"])),
    )
    shell.register_action(
        "test.open_question",
        lambda rt, p: shell.navigate(rt, "learning_question", "练习", {"q": 1}, view_key=("learning_question", 1)),
    )

    r1 = shell.dispatch_action("test.open_detail", {"id": "kana-a"})
    assert r1["screen"]["page"] == "kana_detail"
    assert r1["screen"]["chrome"]["show_back"] is True
    assert r1["screen"]["chrome"]["show_nav"] is True

    r2 = shell.dispatch_action("shell.back", {}, client_token=r1["screen"]["page_token"])
    assert r2["screen"]["page"] == "home"

    r3 = shell.dispatch_action("test.open_question", {}, client_token=r2["screen"]["page_token"])
    assert r3["screen"]["page"] == "learning_question"
    assert r3["screen"]["chrome"]["show_nav"] is False
    assert r3["screen"]["chrome"]["back_label"] == "返回首页"

    # Pressing back on active question triggers leave confirmation dialog
    r4 = shell.dispatch_action("shell.back", {}, client_token=r3["screen"]["page_token"])
    assert r4["screen"]["page"] == "learning_question"
    assert r4["screen"]["dialog"] is not None
    dialog_id = r4["screen"]["dialog"]["id"]

    # Canceling stays on question
    r5 = shell.dispatch_action("shell.dialog", {"id": dialog_id, "choice": "cancel"}, client_token=r4["screen"]["page_token"])
    assert r5["screen"]["page"] == "learning_question"
    assert r5["screen"]["dialog"] is None

    # Confirming returns home and restores nav
    r6 = shell.dispatch_action("shell.back", {}, client_token=r5["screen"]["page_token"])
    r7 = shell.dispatch_action("shell.dialog", {"id": r6["screen"]["dialog"]["id"], "choice": "confirm"}, client_token=r6["screen"]["page_token"])
    assert r7["screen"]["page"] == "home"
    assert r7["screen"]["chrome"]["show_nav"] is True


def test_capabilities_never_fabricate_handwriting_and_respect_simulate_no_tts(demo_web_server):
    res = demo_web_server.shell.update_capabilities({
        "tts_ready": True,
        "tts_voice": "Google 日本語",
        "handwriting_ready": True,
    })
    assert res["capabilities"]["tts_ready"] is True
    assert res["capabilities"]["handwriting_ready"] is False

    res2 = demo_web_server.shell.update_capabilities({"simulate_no_tts": True})
    assert res2["capabilities"]["tts_ready"] is False
    assert res2["capabilities"]["tts_status"] == "unavailable"


def test_media_and_origin_image_traversal_rejected(demo_web_server):
    for bad_path in (
        "/api/media/../../content.sqlite3",
        "/api/media/..%2f..%2fcontent.sqlite3",
        "/api/origin-image/../content.sqlite3",
        "/api/origin-image/../../etc/passwd.png",
    ):
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(demo_web_server.base_url + bad_path, timeout=5)
        assert exc_info.value.code in {400, 403, 404}
