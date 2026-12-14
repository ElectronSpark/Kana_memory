"""Backend tests for M2 Browse, Dictionary, strictly read-only Question Bank & Records, and Settings."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from kanamemory.content_pack import clear_cache as clear_content_cache
from kanamemory.web.server import create_web_server
from tools.build_demo_content import build_demo


@pytest.fixture
def m2_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    content_dir = tmp_path / "demo_content"
    build_demo(content_dir)
    data_dir = tmp_path / "learner_data"
    monkeypatch.delenv("KANAMEMORY_TEACHING_PACK", raising=False)
    monkeypatch.delenv("KANAMEMORY_LIBRARY_ROOT", raising=False)
    server = create_web_server(data_dir=data_dir, content_root=content_dir, host="127.0.0.1", port=0)
    try:
        yield server
    finally:
        server.server_close()
        server.actor.close()
        os.environ.pop("KANAMEMORY_TEACHING_PACK", None)
        os.environ.pop("KANAMEMORY_LIBRARY_ROOT", None)
        clear_content_cache()


def test_browse_tabs_romaji_kana_words_and_swipe(m2_server):
    shell = m2_server.shell
    boot = shell.bootstrap()

    r1 = shell.dispatch_action("nav.tab", {"tab": "practice_hub"}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True and r1["screen"]["page"] == "practice_hub"

    r2 = shell.dispatch_action("browse.romaji_tool", {"source": "konnichiha", "final": True}, client_token=r1["screen"]["page_token"])
    assert r2["ok"] is True and r2["screen"]["page"] == "romaji_tool"
    assert r2["screen"]["payload"]["result"]["text"] == "こんにちは"

    r3 = shell.dispatch_action("browse.kana", {}, client_token=r2["screen"]["page_token"])
    assert r3["ok"] is True and r3["screen"]["page"] == "kana"
    kana_items = r3["screen"]["payload"]["items"]
    assert len(kana_items) >= 2

    r4 = shell.dispatch_action("browse.kana_detail", {"id": kana_items[0]["id"]}, client_token=r3["screen"]["page_token"])
    assert r4["ok"] is True and r4["screen"]["page"] == "kana_detail"
    assert r4["screen"]["swipe"] is not None
    assert r4["screen"]["swipe"]["next_id"] == kana_items[1]["id"]
    assert [word["id"] for word in r4["screen"]["payload"]["words"]] == ["demo-word-ai"]

    # Swipe next does in-place replace without pushing onto BackStack
    stack_before = len(shell.back_stack.pages)
    r5 = shell.dispatch_action("shell.swipe", {"direction": 1}, client_token=r4["screen"]["page_token"])
    assert r5["ok"] is True and r5["screen"]["page"] == "kana_detail"
    assert r5["screen"]["payload"]["item"]["id"] == kana_items[1]["id"]
    assert len(shell.back_stack.pages) == stack_before

    r6 = shell.dispatch_action("browse.words", {"collection": "日常补充"}, client_token=r5["screen"]["page_token"])
    assert r6["ok"] is True and r6["screen"]["page"] == "words"
    words = r6["screen"]["payload"]["items"]
    assert words[0]["id"] == "demo-word-ai"
    r7 = shell.dispatch_action("browse.word_detail", {"id": words[0]["id"]}, client_token=r6["screen"]["page_token"])
    assert r7["ok"] is True and r7["screen"]["page"] == "word_detail"
    examples = r7["screen"]["payload"]["examples"]
    assert [(row["id"], row["text"]) for row in examples] == [("demo-example-ai", "これは愛です。")]
    detail = shell.dispatch_action("examples.detail", {"id": examples[0]["id"], "lexical": True},
                                   client_token=r7["screen"]["page_token"])
    assert detail["ok"] and detail["screen"]["payload"]["example"]["text"] == "これは愛です。"


def test_question_bank_and_records_browse_are_strictly_read_only(m2_server):
    shell = m2_server.shell
    boot = shell.bootstrap()
    rev_before = m2_server.actor.call(lambda rt: rt.store.read_revision())

    r1 = shell.dispatch_action("bank.open", {}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True, r1
    assert r1["screen"]["page"] == "question_bank_lessons"
    rows = r1["screen"]["payload"]["model"]["rows"]
    tok = r1["screen"]["page_token"]
    if rows:
        cid = rows[0].get("content_id") or rows[0].get("id")
        r2 = shell.dispatch_action("bank.open_item", {"id": cid}, client_token=tok)
        assert r2["ok"] is True, r2
        tok = r2["screen"]["page_token"]
        qrows = r2["screen"]["payload"]["model"]["rows"]
        if qrows:
            r3 = shell.dispatch_action("bank.open_detail", {"content_id": cid, "index": 0}, client_token=tok)
            assert r3["ok"] is True, r3
            tok = r3["screen"]["page_token"]

    for tab in ("course", "kana", "history"):
        rb = shell.dispatch_action("records_browse.open", {"tab": tab}, client_token=tok)
        assert rb["ok"] is True, rb
        assert rb["screen"]["page"] == "records_browse"
        tok = rb["screen"]["page_token"]

    rev_after = m2_server.actor.call(lambda rt: rt.store.read_revision())
    assert rev_after == rev_before


def test_settings_roundtrips_and_notices(m2_server):
    shell = m2_server.shell
    boot = shell.bootstrap()

    r1 = shell.dispatch_action("nav.tab", {"tab": "settings_hub"}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True and r1["screen"]["page"] == "settings_hub"

    r2 = shell.dispatch_action("settings.prompt_open", {}, client_token=r1["screen"]["page_token"])
    assert r2["ok"] is True and r2["screen"]["page"] == "prompt_settings"
    r3 = shell.dispatch_action("settings.prompt_save", {"furigana": False, "number": True}, client_token=r2["screen"]["page_token"])
    assert r3["ok"] is True
    assert r3["screen"]["payload"]["preferences"] == {"furigana": False, "number": True}

    r4 = shell.dispatch_action("settings.general_open", {}, client_token=r3["screen"]["page_token"])
    assert r4["ok"] is True and r4["screen"]["page"] == "settings"
    r5 = shell.dispatch_action("settings.pitch_save", {"contour": False, "number": True}, client_token=r4["screen"]["page_token"])
    assert r5["ok"] is True
    assert r5["screen"]["payload"]["pitch"] == {"contour": False, "number": True}

    r6 = shell.dispatch_action("settings.notices", {}, client_token=r5["screen"]["page_token"])
    assert r6["ok"] is True and r6["screen"]["page"] == "notices"
    assert r6["screen"]["payload"]["text"]


def test_study_path_route_progress_and_line_filter_action(m2_server):
    shell = m2_server.shell
    boot = shell.bootstrap()
    rev_before = m2_server.actor.call(lambda rt: rt.store.read_revision())

    r1 = shell.dispatch_action("path.open", {}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True and r1["screen"]["page"] == "study_path"
    payload = r1["screen"]["payload"]
    assert payload["line_filter"] is None
    rp = payload["route_progress"]
    assert rp["active_filter"] is None
    lines_by_id = {row["line"]: row for row in rp["lines"]}
    assert "grammar" in lines_by_id
    assert lines_by_id["grammar"]["title"] == "语法" and lines_by_id["grammar"]["total"] > 0
    assert "语法：初学完成" in lines_by_id["grammar"]["text"]
    all_node_keys = [tuple(node["key"]) for node in payload["nodes"]]

    r2 = shell.dispatch_action("path.set_line_filter", {"line_filter": "grammar"}, client_token=r1["screen"]["page_token"])
    assert r2["ok"] is True
    p2 = r2["screen"]["payload"]
    assert p2["line_filter"] == "grammar"
    assert p2["route_progress"]["active_filter"] == "grammar"
    grammar_keys = [tuple(node["key"]) for node in p2["nodes"]]
    assert grammar_keys and len(grammar_keys) == len(set(grammar_keys))
    grammar_line = next(line for line in p2["route_progress"]["lines"] if line["line"] == "grammar")
    assert grammar_line["total"] == lines_by_id["grammar"]["total"]
    if any(kind == "grammar_category" for kind, _ in grammar_keys):
        assert all(kind in {"grammar_category", "grammar_section"} for kind, _ in grammar_keys)

    r3 = shell.dispatch_action("path.set_line_filter", {"line_filter": "word"}, client_token=r2["screen"]["page_token"])
    assert r3["ok"] is True
    p3 = r3["screen"]["payload"]
    assert p3["line_filter"] == "word"
    assert p3["route_progress"]["active_filter"] == "word"
    if "word" not in lines_by_id:
        assert p3["nodes"] == []

    r4 = shell.dispatch_action("path.set_line_filter", {"line_filter": "all"}, client_token=r3["screen"]["page_token"])
    assert r4["ok"] is True
    assert r4["screen"]["payload"]["line_filter"] is None
    assert [tuple(node["key"]) for node in r4["screen"]["payload"]["nodes"]] == all_node_keys

    rev_after = m2_server.actor.call(lambda rt: rt.store.read_revision())
    assert rev_after == rev_before
