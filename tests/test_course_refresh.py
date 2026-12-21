"""Explicit queue refresh has no scheduling or grading authority."""
import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import continue_runtime, practice_round, practice_archive
from kanamemory.arrangement.rules.review_filter import ServeFilter
from kanamemory.course_line.refresh import apply_refresh, plan_refresh
from kanamemory.learning_questions import build_learning_question
from kanamemory.practice_worker import BackgroundTicket
from kanamemory.progress_backup import export_backup, inspect_backup
from support import course_support
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401
from support.learning_practice_policy_support import CID, lesson
from support.learning_store_fixtures import START, ready, stores  # noqa: F401
from support.study_path_runtime_support import path_app  # noqa: F401

KINDS = ("grammar_cloze",)


def queued(learning, *, single=False):
    item = lesson()
    if single:
        item["question_templates"]["grammar_cloze"] = item["question_templates"]["grammar_cloze"][:1]
    learning.enroll(item, now=START)
    now = ready(learning, CID)
    q = build_learning_question(item, "grammar_cloze", variant=0)
    q["id"] = "before"
    assert learning.append_questions(q, now=now) == ["before"]
    return now


def inventory(store):
    return [tuple(r) for r in store._db.execute(
        "SELECT * FROM learning_question WHERE status='pending' ORDER BY rowid")]


@pytest.mark.parametrize("opened", [False, True])
def test_refresh_changes_only_the_exercise_and_keeps_due_and_history(stores, opened):
    store, learning = stores
    now = queued(learning)
    if opened:
        learning.save_draft("before", {"presented": True})
    before = inventory(store)
    state = learning.get_unit(CID, "application")
    revision = store.read_revision()
    changes = plan_refresh(learning, KINDS, now=now)
    assert inventory(store) == before
    assert len(changes) == 1 and changes[0].question["variant"] != 0
    assert apply_refresh(learning, changes, expected_revision=revision, now=now)
    after = inventory(store)
    assert len(after) == 1 and after[0][0] != "before"
    assert after[0][1] == before[0][1] and after[0][8] == before[0][8]
    assert learning.get_unit(CID, "application") == state
    assert not store._db.execute("SELECT * FROM learning_event").fetchall()
    assert bool(practice_archive.archived_question(store, "before")) == opened
    inspect_backup(store, export_backup(store))


@pytest.mark.parametrize("draft", [{"text": "い"}, {"hint_used": True}, {"assisted": True},
                                   {"answer_revealed": True}, {"translation_opened": True}])
def test_never_discards_help_or_input(stores, draft):
    store, learning = stores
    now = queued(learning)
    learning.save_draft("before", draft, translation_opened=draft.get("translation_opened", False))
    before = inventory(store)
    assert not plan_refresh(learning, KINDS, now=now)
    assert inventory(store) == before
    continue_runtime.begin_course_session(SimpleNamespace(store=store))
    assert inventory(store) == before
    inspect_backup(store, export_backup(store))


@pytest.mark.parametrize("opened", [False, True])
def test_cold_start_still_rebuilds_unanswered_slots(stores, opened):
    store, learning = stores
    queued(learning)
    if opened:
        learning.save_draft("before", {"presented": True})
    continue_runtime.begin_course_session(SimpleNamespace(store=store))
    assert not inventory(store)
    assert bool(practice_archive.archived_question(store, "before")) == opened


def test_future_disabled_excluded_or_rated_work_is_not_refreshed(stores):
    store, learning = stores
    now = queued(learning)
    assert not plan_refresh(learning, (), now=now)
    assert not plan_refresh(learning, KINDS, now=now, serve=ServeFilter(excluded=frozenset({CID})))
    with store._db:
        store._db.execute("UPDATE learning_unit SET due_at_utc=?", ((now+timedelta(days=2)).isoformat(),))
    assert not plan_refresh(learning, KINDS, now=now)
    later = now + timedelta(days=3)
    learning.submit("before", "依頼", now=later)
    assert not plan_refresh(learning, KINDS, now=later)


def test_repeated_refresh_uses_three_prompts_and_never_bounces(stores):
    from kanamemory.course_line.refresh import remember
    store, learning = stores
    now = queued(learning)
    history = {}
    prompts = [learning.get_question("before")["prompt"]]
    for _ in range(4):
        changes = plan_refresh(learning, KINDS, now=now, history=history)
        assert len(changes) == 1
        assert apply_refresh(learning, changes, expected_revision=store.read_revision(), now=now)
        remember(history, changes)
        prompts.append(changes[0].question["prompt"])
        assert prompts[-1] not in prompts[-3:-1]


def test_no_alternative_retains_original_id(stores):
    store, learning = stores
    now = queued(learning, single=True)
    before = inventory(store)
    assert not plan_refresh(learning, KINDS, now=now)
    assert inventory(store) == before


def test_racing_draft_and_failed_append_cannot_drop_original(stores, monkeypatch):
    store, learning = stores
    now = queued(learning)
    revision = store.read_revision()
    changes = plan_refresh(learning, KINDS, now=now)
    learning.save_draft("before", {"presented": True})
    before = inventory(store)
    assert not apply_refresh(learning, changes, expected_revision=revision, now=now)
    changes = plan_refresh(learning, KINDS, now=now)
    monkeypatch.setattr(learning, "prepare_question_rows", lambda *a, **kw: [])
    with pytest.raises(ValueError, match="原题已保留"):
        apply_refresh(learning, changes, expected_revision=store.read_revision(), now=now)
    assert inventory(store) == before
    assert not practice_archive.archived_question(store, "before")


@pytest.mark.parametrize("leave", [True, False])
def test_wait_page_accepts_only_its_own_result_and_continues_once(stores, monkeypatch, leave):
    store, learning = stores
    now = queued(learning)
    # The app's worker has its own connection and never sees the UI's sealed plan.
    proposals = plan_refresh(learning, KINDS, now=now)
    assert proposals
    practice_round.enable(store)
    plan = practice_round.begin(store)
    practice_round.seal(store)
    app = SimpleNamespace(store=store, learning_store=learning, repo=object(), page="wait", _page_token=3,
                          learning_preferences=lambda: {"enabled": KINDS}, continue_study_path=Mock())
    ticket = BackgroundTicket.capture(app.page, app._page_token, store)
    arrangement = SimpleNamespace(serve_filter=lambda _now: None)
    monkeypatch.setattr(continue_runtime.StudyPathRuntimeMixin, "study_arrangement", lambda app: arrangement)

    async def background(repo, progress, work, options):
        if leave:
            app._page_token += 1
        return proposals

    monkeypatch.setattr(continue_runtime, "run_in_background", background)
    asyncio.run(continue_runtime._finish_refresh(app, ticket, store, app.repo))
    assert (inventory(store)[0][0] == "before") == leave
    assert (practice_round.begin(store) is plan) == leave
    if leave:
        app.continue_study_path.assert_not_called()
    else:
        app.continue_study_path.assert_called_once_with(_checkpoint_saved=True)


def test_refresh_from_a_sealed_round_opens_new_question_without_second_press(path_app):
    app = path_app
    app._test_clock[0] = queued(app.learning_store)
    app.store.set_setting("learning_preferences_v1", {"enabled": list(KINDS)})
    practice_round.enable(app.store)
    practice_round.begin(app.store)
    practice_round.seal(app.store)

    async def press():
        app.loop = asyncio.get_running_loop()
        app.continue_study_path(_refresh_queue=True)
        assert "正在刷新可答题目…" in course_support.texts(app)
        await continue_runtime.continue_state(app).course_task
        q = course_support.course_question(app)
        assert q["id"] != "before" and q["variant"] != 0
        assert q["target_id"] == CID and q["ability"] == "application"

    asyncio.run(press())
