"""End-to-end backend tests for M1 Web core learning loop on demo content."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from kanamemory.content_pack import clear_cache as clear_content_cache
from kanamemory.web.server import create_web_server
from tools.build_demo_content import build_demo


@pytest.fixture
def m1_shell(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    content_dir = tmp_path / "demo_content"
    build_demo(content_dir)
    clear_content_cache()
    data_dir = tmp_path / "learner_data"
    monkeypatch.delenv("KANAMEMORY_TEACHING_PACK", raising=False)
    monkeypatch.delenv("KANAMEMORY_LIBRARY_ROOT", raising=False)
    server = create_web_server(
        data_dir=data_dir,
        content_root=content_dir,
        host="127.0.0.1",
        port=0,
    )
    try:
        yield server.shell
    finally:
        server.server_close()
        server.actor.close()
        os.environ.pop("KANAMEMORY_TEACHING_PACK", None)
        os.environ.pop("KANAMEMORY_LIBRARY_ROOT", None)
        clear_content_cache()


def test_card_manager_reads_kana_before_and_after_store_reopen(m1_shell):
    def read_kana(runtime):
        return runtime.card_manager.list_items(kind="kana", limit=1)["items"]

    before = m1_shell.actor.call(read_kana)
    assert before
    m1_shell.actor.call(lambda runtime: runtime.suspend_store_for_backup())
    m1_shell.actor.call(lambda runtime: runtime.resume_store_after_backup())
    assert m1_shell.actor.call(read_kana) == before


def test_home_uses_real_home_overview_service_and_orientation_roundtrip(m1_shell):
    boot = m1_shell.bootstrap()
    screen = boot["screen"]
    assert screen["page"] == "home"
    assert screen["payload"]["primary"] is not None
    assert "stats_line" in screen["payload"]

    r1 = m1_shell.dispatch_action("orientation.open", {}, client_token=screen["page_token"])
    assert r1["ok"] is True, r1
    assert r1["screen"]["page"] == "study_orientation"
    assert "orientation" in r1["screen"]["payload"]

    r2 = m1_shell.dispatch_action(
        "orientation.choose",
        {"orientation": "breadth"},
        client_token=r1["screen"]["page_token"],
    )
    assert r2["ok"] is True
    assert r2["screen"]["page"] == "study_orientation"


def test_study_path_tree_and_dual_checkbox_flow(m1_shell):
    boot = m1_shell.bootstrap()
    r1 = m1_shell.dispatch_action("path.open", {}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True, r1
    assert r1["screen"]["page"] == "study_path"
    nodes = r1["screen"]["payload"]["nodes"]
    assert isinstance(nodes, list)
    assert r1["screen"]["payload"]["has_review"] is True

    if nodes:
        first_key = nodes[0]["key"]
        r2 = m1_shell.dispatch_action("path.toggle_add", {"key": first_key}, client_token=r1["screen"]["page_token"])
        assert r2["ok"] is True
        assert r2["screen"]["page"] == "study_path"

        r3 = m1_shell.dispatch_action("path.clear", {}, client_token=r2["screen"]["page_token"])
        assert r3["ok"] is True


def test_practice_setup_start_answer_rate_and_anti_spoiler(m1_shell):
    boot = m1_shell.bootstrap()
    r1 = m1_shell.dispatch_action("practice.setup_open", {}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True, r1
    assert r1["screen"]["page"] == "practice_setup"

    r2 = m1_shell.dispatch_action(
        "practice.setup_update",
        {"script": "hiragana", "count": 5},
        client_token=r1["screen"]["page_token"],
    )
    assert r2["ok"] is True
    assert r2["screen"]["payload"]["preferences"]["script"] == "hiragana"

    r3 = m1_shell.dispatch_action("practice.setup_start", {}, client_token=r2["screen"]["page_token"])
    assert r3["ok"] is True, r3
    page = r3["screen"]["page"]
    assert page in {"kana_introduction", "question", "word_question"}

    # If kana_introduction opened first, mark familiar to proceed to question
    if page == "kana_introduction":
        r3 = m1_shell.dispatch_action(
            "kana.intro_familiarity",
            {"level": "familiar"},
            client_token=r3["screen"]["page_token"],
        )
        assert r3["ok"] is True

    if r3["screen"]["page"] in {"question", "word_question"}:
        # Reveal answer -> feedback -> anti-spoiler return_from_feedback
        r4 = m1_shell.dispatch_action("kana.reveal", {}, client_token=r3["screen"]["page_token"])
        assert r4["ok"] is True
        assert r4["screen"]["page"] == "feedback"
        assert r4["screen"]["payload"]["assisted"] is True

        # Trying to rate > 1 when assisted must be refused by KanaAnswering
        if not r4["screen"]["payload"]["word_practice"]:
            r_bad = m1_shell.dispatch_action("kana.rate", {"rating": 3}, client_token=r4["screen"]["page_token"])
            assert r_bad["screen"]["page"] == "feedback"

            r_ok = m1_shell.dispatch_action("kana.rate", {"rating": 1}, client_token=r_bad["screen"]["page_token"])
            assert r_ok["ok"] is True


def test_word_drill_setup_and_continue_dispatch(m1_shell):
    boot = m1_shell.bootstrap()
    r1 = m1_shell.dispatch_action("word_drill.setup_open", {}, client_token=boot["screen"]["page_token"])
    assert r1["ok"] is True, r1
    assert r1["screen"]["page"] == "word_drill_setup"

    r2 = m1_shell.dispatch_action("continue.run", {}, client_token=r1["screen"]["page_token"])
    assert r2["ok"] is True, r2
    assert r2["screen"]["page"] in {
        "learning_done", "learning_wait", "learning_intro", "learning_question",
        "kana_introduction", "question", "word_question",
    }
