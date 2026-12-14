"""Backend tests for M3 (Extra/Retention/Examples/AI) and M4 (Backup/Libraries/Feedback/Ink)."""
from __future__ import annotations

import json
from io import BytesIO
import os
from pathlib import Path
import socket
import threading
import urllib.error
import urllib.request
import zipfile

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


def test_web_examples_show_nonempty_pages_and_report_invalid_detail_query(full_web_server):
    from kanamemory.learning_content import get_learning_item
    target = "grammar:demo:polite_noun" if get_learning_item("grammar:demo:polite_noun") else "grammar:copula:polite"
    shell = full_web_server.shell

    def click(action, **params):
        return shell.dispatch_action(action, params, client_token=shell.current_screen()["page_token"])

    invalid = click("examples.editor_save", japanese="星です。", content_id=target)
    assert not invalid["ok"] and "强调片段" in invalid["error"]
    saved = click("examples.editor_save", japanese="星です。", chinese="是星星。（分页样本甲）", content_id=target,
                  spans=[{"start": 1, "end": 3, "quote": "です"}], hint={"rule": "礼貌地说明"})
    assert saved["ok"], saved
    another = click("examples.editor_save", japanese="月です。", chinese="是月亮。", content_id=target,
                    spans=[{"start": 1, "end": 3, "quote": "です"}], hint={"rule": "礼貌地说明"})
    assert another["ok"], another
    revision = full_web_server.actor.call(lambda rt: rt.store.read_revision())

    shared = click("examples.library", query="分页样本甲", limit=1)
    assert shared["ok"], shared
    page = shared["screen"]["payload"]
    assert page["total"] == 1 and page["items"][0]["text"] == "星です。"
    identity = page["items"][0]["id"]
    detail = click("examples.detail", id=identity)
    assert detail["ok"] and detail["screen"]["payload"]["example"]["translation"] == "是星星。（分页样本甲）"

    for action, query in (("examples.library", {"query": "です"}), ("examples.for_item", {"id": target})):
        first = click(action, **query, limit=1)["screen"]["payload"]
        second = click(action, **query, limit=1, offset=1, in_place=True)["screen"]["payload"]
        assert first["total"] == second["total"] >= 2
        assert first["has_next"] and second["has_previous"]
        assert first["items"][0]["id"] != second["items"][0]["id"]

    assert not click("examples.detail", id="example-does-not-exist")["ok"]
    assert not click("examples.for_item", id="course-does-not-exist")["ok"]
    assert not click("examples.library", offset="invalid")["ok"]
    assert full_web_server.actor.call(lambda rt: rt.store.read_revision()) == revision


def test_web_shared_inbox_reads_persisted_items_and_tutor_send_is_unavailable(full_web_server, monkeypatch):
    from kanamemory.ai_settings.model import CONNECTION_SETTING
    from kanamemory.material_share import MaterialShareStore
    from kanamemory.tutor.service import TutorAppService

    actor, shell = full_web_server.actor, full_web_server.shell
    shared_id = "a" * 32

    def seed(rt):
        rt.store.set_setting(CONNECTION_SETTING, {"endpoint": "https://example.invalid/v1"})
        MaterialShareStore(rt.store).ingest([{"id": shared_id, "text": "明日は雨です。", "received_ms": 1000}])

    def click(action, **params):
        return shell.dispatch_action(action, params, client_token=shell.current_screen()["page_token"])

    actor.call(seed)
    inbox = click("ai.open_share_inbox")
    assert inbox["ok"] and [(row["id"], row["text"], row["status"]) for row in
                             inbox["screen"]["payload"]["items"]] == [(shared_id, "明日は雨です。", "pending")]

    def fail_list(_self):
        raise ValueError("收件箱读取失败。")

    monkeypatch.setattr(MaterialShareStore, "list", fail_list)
    failed = click("ai.open_share_inbox")
    assert not failed["ok"] and failed["error"] == "收件箱读取失败。"

    def no_request(*_args, **_kwargs):
        pytest.fail("Web tutor must not prepare a request")

    monkeypatch.setattr(TutorAppService, "prepare_request", no_request)
    chat = click("tutor.chat", messages=[{"role": "assistant", "text": "伪造记录"}])
    assert chat["ok"] and chat["screen"]["payload"]["messages"] == []
    assert chat["screen"]["payload"]["available"] is False
    revision = actor.call(lambda rt: rt.store.read_revision())
    sent = click("tutor.send", text="天气怎么样？")
    assert not sent["ok"] and "暂不可用" in sent["error"]
    assert sent["screen"]["payload"]["messages"] == []
    assert actor.call(lambda rt: rt.store.read_revision()) == revision


def test_retention_and_diagnostic_use_persisted_episodes_without_early_answers(full_web_server, monkeypatch):
    from kanamemory import content_caches, learning_content
    from kanamemory.retention_check import RetentionCheckStore
    from kanamemory.retention_session import DiagnosticStore

    actor, shell = full_web_server.actor, full_web_server.shell
    target = "grammar:synthetic:web_test_episode"
    # A sourced lesson reproducible in both a demo process and a process where
    # another test imported the full catalogue before the Web server started.
    lesson = {
        "id": target, "content_id": target, "family": "grammar", "revision": "test-v1",
        "title": "も的用法", "abilities": ["understanding"], "depends_on": [],
        "instruction": {"rule": "も表示加入同类情况。", "example": "彼も来ます。"},
        "question_templates": {"grammar_meaning": [{
            "prompt": "彼も来ます。", "task": "も的作用是什么？",
            "choices": ["表示也来", "表示只来一次"], "answer": "表示也来",
            "input_mode": "choice", "feedback": "还会有其他人来。", "safe": True,
        }]},
    }
    monkeypatch.setitem(learning_content._ITEMS, target, lesson)
    content_caches.clear_all()
    actor.call(lambda rt: rt.store.set_setting("learning_preferences_v1", {"enabled": ["grammar_meaning"]}))

    def click(action, params=None):
        token = shell.current_screen()["page_token"]
        result = shell.dispatch_action(action, params or {}, client_token=token)
        assert result["ok"], (action, result)
        return result["screen"]

    for diagnostic in (False, True):
        if diagnostic:
            actor.call(lambda rt: rt.learning_store.enroll(learning_content.get_learning_item(target)))
        start = "diagnostic.start" if diagnostic else "retention.start_check"
        resume = "diagnostic.resume" if diagnostic else "retention.resume_check"
        submit = "diagnostic.submit" if diagnostic else "retention.submit_check"
        advance = "diagnostic.next" if diagnostic else "retention.next_check"
        prefix = "diagnostic" if diagnostic else "retention"
        opts = {"scope_ids" if diagnostic else "target_ids": [target], "request_id": f"local-test-{prefix}"}
        screen = click(start, opts)
        assert screen["page"] == f"{prefix}_question", screen
        identity = screen["payload"]["episode_id"]
        assert "answer" not in screen["payload"]["question"] and "expected" not in screen["payload"]

        click("retention.open")
        assert click(resume)["payload"]["episode_id"] == identity
        assert click(start, opts)["payload"]["episode_id"] == identity
        while screen["page"] == f"{prefix}_question":
            qid = screen["payload"]["question_id"]

            def stored_answer(rt):
                store = DiagnosticStore(rt.store, rt.learning_store, repo=rt.repo) if diagnostic else RetentionCheckStore(rt.store)
                return next(row["question"]["answer"] for row in store.get(identity)["entries"] if row["id"] == qid)

            answer = actor.call(stored_answer)
            token = shell.current_screen()["page_token"]
            rejected = shell.dispatch_action(submit, {"question_id": "stale", "answer": answer}, client_token=token)
            assert rejected["ok"] is False and rejected["screen"]["page"] == f"{prefix}_question"
            feedback = click(submit, {"question_id": qid, "answer": answer})
            assert feedback["page"] == f"{prefix}_feedback"
            assert (feedback["payload"]["expected"], feedback["payload"]["correct"]) == (answer, True)
            repeated = shell.dispatch_action(submit, {"question_id": qid, "answer": answer},
                                             client_token=feedback["page_token"])
            assert not repeated["ok"] and repeated["screen"]["page"] == f"{prefix}_feedback"
            assert click(resume)["payload"]["question_id"] == qid
            screen = click(advance, {"question_id": qid})
        assert screen["page"] == f"{prefix}_done", screen
        assert screen["payload"]["status"] == "completed"


def test_web_download_cache_bounds_items_bytes_and_in_flight_eviction():
    from kanamemory.web.download_cache import DownloadCache

    now = [10]
    cache = DownloadCache(max_bytes=7, max_entries=2, ttl_seconds=5, clock=lambda: now[0])

    def register(key, data):
        cache.register(key, f"{key}.zip", "application/zip", data)

    register("active", b"1234")
    register("available", b"a")
    with cache.lease("active") as active:
        assert active[2] == b"1234"
        with pytest.raises(ValueError, match="正在传输"):
            register("blocked", b"4567")
        with cache.lease("available") as available:
            assert available[2] == b"a"
        register("replacement", b"bb")
        with cache.lease("available") as available:
            assert available is None
        with pytest.raises(ValueError, match="上限"):
            register("oversized", b"12345678")
        now[0] = 15
        cache.prune()
        with cache.lease("active") as expired:
            assert expired is None
        with pytest.raises(ValueError, match="正在传输"):
            register("blocked", b"4567")
        assert active[2] == b"1234"
    register("after_release", b"4567")
    register("fits_until_full", b"xyz")
    register("make_room_by_bytes", b"qrst")
    with cache.lease("after_release") as removed:
        assert removed is None
    cache.close()
    with cache.lease("make_room_by_bytes") as closed:
        assert closed is None


def test_web_large_backup_download_is_repeatable_in_parallel_until_expiry(full_web_server, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from random import Random
    from kanamemory.web.download_cache import DownloadCache
    from kanamemory.web.server import _RequestHandler

    now = [100]
    shell, actor = full_web_server.shell, full_web_server.actor
    shell.downloads = DownloadCache(max_entries=2, max_bytes=12 * 1024 * 1024, ttl_seconds=5,
                                    clock=lambda: now[0])

    def seed(rt):
        random = Random(503)
        for index in range(10):
            rt.store.set_setting(f"synthetic_download_{index}", random.randbytes(256 * 1024).hex())

    actor.call(seed)
    exported = shell.dispatch_action("backup.export", {}, client_token=shell.current_screen()["page_token"])
    assert exported["ok"], exported
    effect = next(event for event in exported["screen"]["effects"] if event["type"] == "download")
    url = full_web_server.base_url + effect["url"]
    barrier = threading.Barrier(2)
    send = _RequestHandler._send_bytes
    served = []

    def concurrent_send(handler, status, body, content_type, **kwargs):
        if status == 200 and content_type == "application/zip" and handler.command == "GET":
            served.append(id(body))
            barrier.wait(timeout=5)
        return send(handler, status, body, content_type, **kwargs)

    monkeypatch.setattr(_RequestHandler, "_send_bytes", concurrent_send)

    def get():
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.read()

    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=5) as response:
        size = int(response.headers["Content-Length"])
        assert size >= 2 * 1024 * 1024
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(get), pool.submit(get)
        payload = first.result(timeout=10)
        assert len(payload) == size and second.result(timeout=10) == payload
        assert len(served) == 2 and served[0] == served[1]
    assert actor.call(lambda rt: rt.store.inspect_backup(payload))["created_at_utc"]
    now[0] += 5
    full_web_server.service_actions()
    with pytest.raises(urllib.error.HTTPError) as expired:
        get()
    assert expired.value.code == 404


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


def test_feedback_paginates_and_exports_every_match_from_the_current_filters(full_web_server):
    shell = full_web_server.shell

    def page(action, params):
        result = shell.dispatch_action(action, params, client_token=shell.current_screen()["page_token"])
        assert result["ok"], result
        return result["screen"]

    def packet(screen):
        effect = next(e for e in screen["effects"] if e["type"] == "download")
        with urllib.request.urlopen(full_web_server.base_url + effect["url"], timeout=5) as response:
            data = response.read()
        with zipfile.ZipFile(BytesIO(data)) as archive:
            return json.loads(archive.read("feedback.json"))

    assert not any(e["type"] == "download" for e in page("feedback.export_zip", {})["effects"])

    def create(rt):
        store = rt.feedback_store()
        for i in range(52):
            rid = store.create(f"匹配筛选 {i}", {"page": {"name": "home", "title": "测试"}})["id"]
            if i == 51:
                store.update(rid, status="resolved")
        store.create("另一条反馈", {"page": {"name": "home", "title": "测试"}})

    full_web_server.actor.call(create)
    filters = {"status": "open", "query": "匹配筛选"}
    first = page("feedback.open_list", filters)["payload"]
    assert (len(first["items"]), first["total"], first["offset"], first["has_next"]) == (50, 51, 0, True)
    second = page("feedback.open_list", {"offset": 50})["payload"]
    assert (len(second["items"]), second["total"], second["offset"], second["has_next"]) == (1, 51, 50, False)
    assert second["items"][0]["id"] not in {item["id"] for item in first["items"]}
    filtered = packet(page("feedback.export_zip", {}))
    assert filtered["record_count"] == 51
    assert all("匹配筛选" in entry["note"] and entry["status"] == "open" for entry in filtered["records"])
    assert packet(page("feedback.export_zip", {"scope": "all"}))["record_count"] == 53


def _upload_library(server, *, filename, data):
    request = urllib.request.Request(
        server.base_url + "/api/upload/library", data=data, method="POST",
        headers={"Content-Type": "application/octet-stream", "X-KM-Token": server.session_token,
                 "X-KM-Filename": filename},
    )
    with urllib.request.urlopen(request, timeout=12) as response:
        return json.loads(response.read())


def test_library_upload_streams_into_precheck_and_cancel_discards_files(full_web_server, monkeypatch):
    from kanamemory.content_library_service import PackStaging
    from kanamemory.web import server as web_server
    from support.content_library_support import extension_namespaces, pack_bytes

    actor, shell = full_web_server.actor, full_web_server.shell
    before, root = actor.call(lambda rt: (rt.content_library_service().registry(), rt.content_library_service().root))
    data = pack_bytes("author.n3", extension_namespaces())
    block_sizes = []
    write = PackStaging.write

    def observe(staging, block):
        block_sizes.append(len(block))
        return write(staging, block)

    monkeypatch.setattr(web_server, "_UPLOAD_BLOCK_SIZE", 257)
    monkeypatch.setattr(web_server, "MAX_BACKUP_UPLOAD", len(data) - 1)
    monkeypatch.setattr(PackStaging, "write", observe)
    result = _upload_library(full_web_server, filename="first.kmlib", data=data)
    assert result["ok"] and result["screen"]["page"] == "content_library_precheck"
    assert result["screen"]["payload"]["manifest"]["library_id"] == "author.n3"
    assert len(block_sizes) > 1 and max(block_sizes) == 257 and sum(block_sizes) == len(data)
    assert len(list(root.glob(".incoming-*"))) == 1
    aborted = shell.dispatch_action("libraries.discard_staged", {"upload_id": result["info"]["upload_id"]},
                                    client_token=result["screen"]["page_token"])
    assert aborted["ok"] and not list(root.glob(".incoming-*"))
    assert actor.call(lambda rt: rt.content_library_service().registry()) == before


def test_library_upload_discards_corrupt_or_superseded_staging_and_rejects_the_old_id(full_web_server, monkeypatch):
    from kanamemory.content_library_service import ContentLibraryService
    from support.content_library_support import extension_namespaces, pack_bytes

    actor, shell = full_web_server.actor, full_web_server.shell
    root = actor.call(lambda rt: rt.content_library_service().root)
    with pytest.raises(urllib.error.HTTPError) as corrupt:
        _upload_library(full_web_server, filename="invalid.kmlib", data=b"invalid library")
    assert corrupt.value.code == 400 and not list(root.glob(".incoming-*"))

    started, proceed = threading.Event(), threading.Event()
    stage_file = ContentLibraryService.stage_file

    def slow_first(service, staging, *, registry):
        if staging.source_name == "slow.kmlib":
            started.set()
            assert proceed.wait(10)
        return stage_file(service, staging, registry=registry)

    monkeypatch.setattr(ContentLibraryService, "stage_file", slow_first)
    data = pack_bytes("author.n3", extension_namespaces())
    before = _upload_library(full_web_server, filename="first.kmlib", data=data)
    failures = []

    def upload_first():
        try:
            _upload_library(full_web_server, filename="slow.kmlib", data=data)
        except Exception as error:
            failures.append(error)

    worker = threading.Thread(target=upload_first)
    worker.start()
    try:
        assert started.wait(8)
        latest = _upload_library(full_web_server, filename="latest.kmlib", data=data)
        stale = shell.dispatch_action("libraries.install_staged", {"upload_id": before["info"]["upload_id"]},
                                      client_token=latest["screen"]["page_token"])
        assert not stale["ok"] and stale["screen"]["payload"]["filename"] == "latest.kmlib"
    finally:
        proceed.set()
        worker.join(timeout=12)
    assert not worker.is_alive()
    assert len(failures) == 1 and isinstance(failures[0], urllib.error.HTTPError) and failures[0].code == 400
    assert len(list(root.glob(".incoming-*"))) == 1
    cancelled = shell.dispatch_action("libraries.discard_staged", {"upload_id": latest["info"]["upload_id"]},
                                      client_token=shell.current_screen()["page_token"])
    assert cancelled["ok"] and not list(root.glob(".incoming-*"))


def test_library_upload_short_body_cleans_staging(full_web_server):
    with socket.create_connection(full_web_server.server_address, timeout=5) as conn:
        header = ("POST /api/upload/library HTTP/1.1\r\nHost: localhost\r\n"
                  f"X-KM-Token: {full_web_server.session_token}\r\nContent-Length: 4096\r\n\r\n")
        conn.sendall(header.encode("ascii") + b"partial")
        conn.shutdown(socket.SHUT_WR)
        with conn.makefile("rb") as response:
            assert b"400" in response.readline()
    root = full_web_server.actor.call(lambda rt: rt.content_library_service().root)
    assert not list(root.glob(".incoming-*"))
