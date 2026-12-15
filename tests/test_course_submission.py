"""Course answer preparation and transaction ownership on synthetic data only."""
from copy import deepcopy
from datetime import timedelta
import sqlite3

import pytest

from kanamemory.learning.submission import prepare_result
from support.learning_practice_store_support import all_rows
from support.learning_store_fixtures import START, item, question, ready, stores  # noqa: F401


@pytest.mark.parametrize("draft,outcome,order", [
    ({}, "device_failure", None),
    ({"audio_ok": True}, "correct", None),
    ({"audio_ok": True, "options_before_audio": True}, "correct", True),
    ({"audio_ok": True, "options_before_audio": False}, "correct", False)])
def test_only_durable_audio_evidence_is_credited(draft, outcome, order):
    snapshot = question(kind="grammar_audio_meaning", audio_text="本を読んでいます。")
    view = {"audio_used": True, "options_before_audio": True, "reply_prompt_seen": True,
            "reply_before_choices": "fake", "translation_opened": True}
    before = deepcopy((snapshot, draft, view))
    result = prepare_result(snapshot, draft, answered_text=snapshot["answer"], correct=True, assisted=False,
                            outcome=None, presentation=view, duration_ms=5, now=START)
    assert (snapshot, draft, view) == before
    assert result["outcome"] == outcome
    expected = {"audio_used": bool(draft.get("audio_ok"))}
    if order is not None:
        expected["options_before_audio"] = order
    assert result["presentation"] == expected


@pytest.mark.parametrize("failure", [sqlite3.OperationalError("database is locked"), RuntimeError("interrupted")])
def test_failure_after_result_write_rolls_back_then_retry_and_finalize_once(stores, monkeypatch, failure):
    store, learning = stores
    cid = "grammar:synthetic-submission:one"
    learning.enroll(item(cid, abilities=["understanding"]), now=START)
    now = ready(learning, cid)
    q = question(cid, "once", choices=["正在读书", "已经结束"], feedback="说明")
    learning.append_questions(q)
    learning.current([q["kind"]], now=now)
    before = all_rows(store)
    mark = learning._mark_feedback_exposed

    def interrupted(*args, **kwargs):
        mark(*args, **kwargs)
        assert learning.get_question(q["id"])["result"]["outcome"] == "correct"
        raise failure

    with monkeypatch.context() as patch:
        patch.setattr(learning, "_mark_feedback_exposed", interrupted)
        with pytest.raises(type(failure), match=str(failure)):
            learning.submit(q["id"], q["answer"], True, now=now)
    assert all_rows(store) == before
    saved = learning.submit(q["id"], q["answer"], True, now=now)
    assert saved["observations"] and saved["assessment_contract"]
    pending = all_rows(store)
    assert pending["learning_event"] == before["learning_event"]
    assert learning.submit(q["id"], "已经结束", False, now=now + timedelta(seconds=1)) == saved
    assert all_rows(store) == pending
    event = learning.finalize(q["id"], 3, now=now)
    after = all_rows(store)
    assert len(after["learning_event"]) == len(before["learning_event"]) + 1
    assert learning.finalize(q["id"], 3, now=now + timedelta(minutes=1)) == event
    assert all_rows(store) == after
