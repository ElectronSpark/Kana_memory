"""Read-only preparation must never commit to a replaced round or a newer draft."""
import asyncio
from types import SimpleNamespace

import pytest

from kanamemory import continue_runtime, practice_round
from kanamemory.practice_worker import BackgroundTicket
from support.learning_store_fixtures import START, item, question, stores


def test_opening_hint_is_a_request_only_and_respects_the_selected_entry():
    from kanamemory.course_candidates import Candidates
    batch = Candidates()
    for cid in ("a", "b"):
        batch.add("q" + cid, {"content_id": cid, "unit_id": "u" + cid}, None)
    view = batch.subset(batch.rows)
    batch.prefetch_explicit({"selected_entry_id": "b", "entries": [
        {"kind": "learning", "entry_id": cid, "content_id": cid} for cid in ("a", "b")]})
    assert view.requests.get_nowait() == "b" and view.requests.empty()
    assert tuple(view.rows) == ("qa", "qb") and not view.built
    assert not any(f.done() for f in batch.lessons.values())


def test_empty_warm_result_does_not_forward_a_prepared_argument(stores, monkeypatch):
    from kanamemory import course_candidates
    store, _ = stores
    app = SimpleNamespace(store=store, repo=object(), page="wait", _page_token=1)
    calls = []
    async def start(repo, db, options, **kwargs):
        calls.append(options)
        app._page_token += 1  # suppress navigation after this read
    monkeypatch.setattr(course_candidates, "start", start)
    async def trial():
        task = asyncio.create_task(asyncio.sleep(0))
        await task
        from kanamemory.domain import _utc
        warm = SimpleNamespace(task=task, day_end=store.study_day_end(_utc(None)))
        ticket = BackgroundTicket.capture("wait", 1, store)
        await continue_runtime._finish_queue_wait(app, ticket, None, {}, ("a",), False, warm)
    asyncio.run(trial())
    assert calls == [{"allocated": {}, "enabled": ("a",)}]


def test_projected_pool_matches_the_reviewed_word_catalogue():
    from kanamemory import learning_content, word_sound_questions
    from kanamemory.learning_questions import _word_pool
    reference = word_sound_questions.word_pool(learning_content.learning_item_views("word", shared=True))
    assert _word_pool() == reference


def test_idle_tail_does_not_create_an_unused_index_and_only_writes_it_once(tmp_path, monkeypatch):
    from kanamemory import learning_conditions as conditions
    index = conditions._ReviewedIndex({})
    index.key = b"source"
    builds, writes = [], []

    @conditions._single_flight
    def build():
        builds.append(True)
        return index

    monkeypatch.setattr(conditions, "_reviewed_index", build)
    monkeypatch.setattr(conditions, "_index_path", tmp_path / "examples")
    monkeypatch.setattr(conditions, "_save_index", lambda path, key, value: writes.append(key))
    conditions.warm_reviewed_index(cached_only=True)
    assert not builds and not writes
    build()
    for _ in range(2):
        conditions.warm_reviewed_index(cached_only=True)
    assert writes == [index.key]


def test_failed_worker_releases_only_the_owning_round(stores):
    from kanamemory import course_candidates as candidates
    store, _ = stores
    practice_round.enable(store)
    plan = practice_round.begin(store)
    plan.candidates = first = candidates.Candidates()
    practice_round.seal(store)
    candidates.abandon(store, plan, first)
    second = practice_round.begin(store)
    assert second is not plan and practice_round.collecting(store)
    second.candidates = active = candidates.Candidates()
    candidates.abandon(store, plan, first)
    assert candidates.pending(store) is active


def test_teaching_service_snapshot_expires_with_the_read_revision(stores, monkeypatch):
    from kanamemory import first_teaching_dispatch as dispatch
    store, learning = stores
    first, second = object(), object()
    monkeypatch.setattr(dispatch, "_services", lambda *args: second)
    with learning.read_operation(now=START) as read:
        assert dispatch.teaching_services(store, START, read, prepared=first) is first
        assert dispatch.teaching_services(store, START, read) is first
        store.set_setting("test_course_revision", True)
        assert dispatch.teaching_services(store, START, read) is second


def test_compat_home_draws_latest_model_only_once():
    from kanamemory.home_runtime import HomeShowing
    showing = HomeShowing(None, None, None, None)
    calls = []
    showing.draw_compat = lambda: calls.append("old")
    showing.draw_compat = lambda: calls.append("new")
    showing.mount_compat()
    showing.mount_compat()
    assert calls == ["new"]


def test_passive_checkpoint_preserves_reader_and_fresh_commits(stores):
    from kanamemory.domain import StudyStore
    store, _ = stores
    store.set_setting("checkpoint_test", 1)
    with StudyStore(store.data_dir, time_zone="UTC") as reader, StudyStore(store.data_dir, time_zone="UTC") as worker:
        assert reader.begin_course_snapshot()
        assert reader.get_setting("checkpoint_test") == 1
        store.set_setting("checkpoint_test", 2)
        before = store.read_revision()
        assert reader.checkpoint_course_queue() is None
        assert worker.checkpoint_course_queue() is not None
        assert reader.get_setting("checkpoint_test") == 1
        assert store.get_setting("checkpoint_test") == 2
        assert store.read_revision() == before


@pytest.mark.parametrize("interrupt", ["none", "write", "navigate", "restart"])
def test_segmented_service_reads_discard_partial_results(stores, monkeypatch, interrupt):
    from kanamemory import first_teaching_dispatch as dispatch
    store, _ = stores
    practice_round.enable(store)
    plan = practice_round.begin(store)
    batch = plan.candidates = object()
    app = SimpleNamespace(store=store, page="wait", _page_token=17)
    ticket = BackgroundTicket.capture(app.page, app._page_token, store)
    seen = []

    def read_parts(current, now):
        for i in range(2):
            assert not current.in_transaction
            seen.append(i)
            if i == 0:
                if interrupt == "write":
                    current.set_setting("test_service_reader", True)
                elif interrupt == "navigate":
                    app._page_token += 1
                elif interrupt == "restart":
                    practice_round.restart(current)
            yield {"part": i}

    monkeypatch.setattr(dispatch, "service_parts", read_parts)
    result = asyncio.run(continue_runtime._preview_services(app, store, START, ticket, batch))
    if interrupt == "none":
        assert result == tuple({"part": i} for i in range(2))
    else:
        assert result is None and seen == [0]


def test_explicit_start_only_loads_extra_abilities_if_share_policy_needs_them(stores, monkeypatch):
    from kanamemory import first_teaching_dispatch as dispatch, first_teaching_kana
    store, learning = stores
    calls = []
    def parts(*args):
        calls.append("initial")
        yield {"start": START, "end": START, "initial_unscored_today": 0}
        yield {"started": set()}
    def extra(*args):
        calls.append("extra")
        return {"unscored_today": 1}
    monkeypatch.setattr(dispatch, "service_parts", parts)
    monkeypatch.setattr(dispatch, "_ability_service", extra)
    monkeypatch.setattr(first_teaching_kana, "direction_service", extra)
    with learning.read_operation(now=START) as read:
        initial = dispatch.initial_services(store, START, read)
        assert calls == ["initial"]
        full = dispatch.teaching_services(store, START, read)
        assert full.service is initial.service and full.kana is initial.kana
        assert full.stopped and calls == ["initial", "extra", "extra"]
        store.set_setting("test_initial_revision", True)
        assert dispatch.initial_services(store, START, read) is not initial
        assert calls[-1] == "initial"


def test_home_kana_preview_rechecks_deadline_devices_and_writes(stores, monkeypatch):
    from datetime import timedelta
    from kanamemory import study_path
    store, _ = stores
    plan = study_path.KanaQueuePlan(("kana_choice",), False, False, True, START, None, None, 0,
                                    revision=store.read_revision())
    monkeypatch.setattr(study_path, "plan_kana_queue_in_worker", lambda *args, **kwargs: plan)
    next_due = START + timedelta(seconds=6)
    monkeypatch.setattr(store, "scheduling_cards", lambda **kw: [{"due_at_utc": next_due.isoformat()}])
    result = study_path.preview_kana_queue(None, store)
    assert result[1] == next_due
    app = SimpleNamespace(store=store, repo=object())
    preview = SimpleNamespace(store=store, repo=app.repo, day_end=store.study_day_end(START), kana=result)
    continue_runtime.continue_state(app).warm = preview

    def take(seconds, audio=False):
        return continue_runtime._preview_kana_plan(app, ["kana_choice"], audio, False, START + timedelta(seconds=seconds))

    assert take(2).now == START + timedelta(seconds=2)
    assert take(6) is None and take(-1) is None and take(1, True) is None
    store.set_setting("preview_changed", True)
    assert take(3) is None


def test_membership_revision_tracks_same_id_edits_and_rollback(stores):
    store, learning = stores
    before = store.read_revision()
    empty = learning._membership_revision(learning._db)
    assert store.read_revision() == before
    learning.enroll(item(), now=START)
    first = learning._membership_revision(learning._db)
    assert first != empty
    db = learning._db
    with db:
        db.execute("UPDATE learning_content SET checkpoint_json=checkpoint_json")
    assert learning._membership_revision(learning._db) == first
    db.execute("BEGIN")
    db.execute("UPDATE learning_content SET content_json=content_json || ' '")
    assert learning._membership_revision(learning._db) != first
    db.rollback()
    assert learning._membership_revision(learning._db) == first
    with db:
        db.execute("UPDATE learning_content SET content_json=content_json || ' '")
    assert learning._membership_revision(learning._db) != first


def test_bulk_items_preserve_complete_enrollment_order(stores):
    _, learning = stores
    lessons = [item(cid=f"grammar:bulk:{n}") for n in reversed(range(9))]
    learning.enroll(lessons, now=START)
    assert learning.large_queue_gap()
    assert learning.items_needing_questions() == [learning.get_item(lesson["id"]) for lesson in lessons]


def test_prepared_rows_keep_identity_but_apply_later_exposure(stores):
    from datetime import timedelta
    store, learning = stores
    lesson = item()
    learning.enroll(lesson, now=START)
    proposal = learning.prepare_question_rows([question()], now=START, exposure_tables=learning.exposure_tables(START))
    now = START + timedelta(minutes=1)
    learning.mark_instruction_exposed(lesson["id"], now=now)
    rows = learning.retime_prepared_rows(proposal, now=now)
    assert rows == learning.prepare_question_rows([question()], now=now, exposure_tables=learning.exposure_tables(now))
    assert rows[0][7] != proposal[0][7]
    assert learning.append_prepared_rows(rows, expected_revision=store.read_revision()) == ["q1"]
    assert learning.get_question("q1")["status"] == "pending"


def test_retime_keeps_explicit_floor(stores):
    from datetime import timedelta
    _, learning = stores
    learning.enroll(item(), now=START)
    guarded = dict(question(), not_before_utc=(START + timedelta(hours=4)).isoformat())
    rows = learning.prepare_question_rows([guarded], now=START, exposure_tables=learning.exposure_tables(START))
    later = START + timedelta(minutes=1)
    retimed = learning.retime_prepared_rows(rows, now=later)
    assert retimed[0][8] == guarded["not_before_utc"]


def test_queue_batch_and_retime_match_per_question_reads(stores):
    from datetime import timedelta
    from kanamemory.learning_replacement import question_key
    from kanamemory.retention_session import RESERVATION_PREFIX
    from support.learning_store_fixtures import ready

    store, learning = stores
    ids = [f"grammar:batch-prepare:{i}" for i in range(16)]
    learning.enroll([item(cid=cid, abilities=["understanding"]) for cid in ids], now=START)
    questions = [question(cid=cid, qid=f"bulk:{i}") for i, cid in enumerate(ids)]
    learning.append_questions(questions[0], now=START)
    unit = learning.get_unit(ids[1], "understanding")
    store.set_setting(RESERVATION_PREFIX + unit["unit_id"], {
        "version": 1, "unit_id": unit["unit_id"], "episode_id": "1" * 64, "entry_id": "entry", "question_id": None,
    })
    store.set_setting(question_key(questions[2]["id"]), {"retired": True})
    rated_at = ready(learning, ids[3], when=START)
    previous = {**questions[3], "id": "earlier-reviewed"}
    learning.append_questions(previous, now=rated_at)
    learning.submit(previous["id"], previous["answer"], True, now=rated_at)
    learning.finalize(previous["id"], 3, now=rated_at)
    duplicate_id = {**questions[-1], "target_id": ids[-2]}
    questions = [*questions, duplicate_id]

    def reads(call):
        traced = []
        store._db.set_trace_callback(traced.append)
        try:
            return call(), sum(statement.lstrip().upper().startswith("SELECT") for statement in traced)
        finally:
            store._db.set_trace_callback(None)

    prepared_at = START + timedelta(minutes=2)

    def prepare(values):
        return learning.prepare_question_rows(values, now=prepared_at, exposure_tables=learning.exposure_tables(prepared_at))

    expected, single_reads = reads(lambda: prepare(tuple(questions)))
    actual, batch_reads = reads(lambda: prepare(questions))
    assert actual == expected
    assert len(actual) == 14
    assert actual[0][0].startswith("bulk:2:round:")
    assert batch_reads < single_reads / 2

    now = prepared_at + timedelta(minutes=1)
    learning.mark_instruction_exposed(ids[2], now=now)
    expected, single_reads = reads(lambda: learning.retime_prepared_rows(tuple(actual), now=now))
    updated, batch_reads = reads(lambda: learning.retime_prepared_rows(actual, now=now))
    assert updated == expected
    assert batch_reads < single_reads / 2


def test_cancel_queue_preview_leaves_grading_and_other_jobs_alone():
    from unittest.mock import Mock
    state = continue_runtime.ContinueState(warm=SimpleNamespace(task=Mock()), course_task=Mock())
    task = state.warm.task
    app = SimpleNamespace(_continue_state=state)
    continue_runtime.drop_queue_preview(app)
    task.cancel.assert_called_once()
    assert state.warm is None
    state.course_task.cancel.assert_not_called()
    continue_runtime.drop_queue_preview(app)
    task.cancel.assert_called_once()


def test_reviewed_proof_cache_has_exact_keys_and_round_trips_tuples(tmp_path):
    from kanamemory.learning_conditions import _read_index, _save_index
    path = tmp_path / "proofs"
    index = {"例": ("ex", (("x", "r1"), ("y", "r2")), "proof"), "ambiguous": None}
    _save_index(path, b"v1", index)
    assert _read_index(path, b"v1") == index
    assert _read_index(path, b"v2") is None
    path.write_bytes(path.read_bytes()[:-1])
    assert _read_index(path, b"v1") is None


@pytest.mark.parametrize("change", ["page", "round", "progress", "preferences", "race", "none"])
def test_queue_delivery_validates_reader_result(stores, monkeypatch, change):
    store, learning = stores
    practice_round.enable(store)
    plan = practice_round.begin(store)
    resumed, writes = [], []
    app = SimpleNamespace(store=store, learning_store=learning, page="wait", _page_token=2, repo=None,
                          learning_preferences=lambda: {"enabled": ["grammar_meaning"]},
                          continue_study_path=lambda **kwargs: resumed.append(kwargs))
    ticket = BackgroundTicket.capture(app.page, app._page_token, store)

    async def assemble(repo, progress, work, options):
        if change == "page":
            app._page_token += 1
        elif change == "round":
            practice_round.restart(store)
        elif change == "progress":
            learning.enroll(item(), now=START)
        elif change == "preferences":
            app.learning_preferences = lambda: {"enabled": []}
        options["allocated"]["q"] = "fresh"
        return [("row",)], options["allocated"]

    def commit(rows, *, expected_revision):
        assert expected_revision == ticket.revision
        writes.append(rows)
        return None if change == "race" else ["fresh"]

    monkeypatch.setattr(continue_runtime, "run_in_background", assemble)
    monkeypatch.setattr(learning, "append_prepared_rows", commit)
    asyncio.run(continue_runtime._finish_queue_wait(app, ticket, plan, {}, ("grammar_meaning",), False))
    assert bool(writes) == (change in {"race", "none"})
    assert plan.question_ids == ({"q": "fresh"} if change == "none" else {})
    assert [value["_batch_ready"] for value in resumed] == ([] if change == "page" else [change == "none"])


def test_order_precedes_render_and_worker_keeps_original_snapshot(stores, monkeypatch):
    from kanamemory import course_candidates
    from kanamemory.course_line.queue import CourseQueueService
    from kanamemory.domain import StudyStore

    store, learning = stores
    enabled = ("grammar_meaning",)
    ids = [f"grammar:staged:{n}" for n in range(72)]
    learning.enroll([item(cid=cid, abilities=["understanding"]) for cid in ids], now=START)
    practice_round.enable(store)
    plan = practice_round.begin(store)
    calls = []

    async def run(repo, store, worker, options):
        def work():
            with StudyStore(store.data_dir, time_zone="UTC") as reader:
                reader._build_cancel_check = lambda: None
                return worker(repo, reader, **options)
        return await asyncio.to_thread(work)

    def plans(service, lesson, **options):
        cid = lesson["id"]
        calls.append((cid, service._store.get_setting("change", 0)))
        if cid != ids[0]:
            yield None, question(cid=cid, qid=f"{cid}:understanding:review:0")

    monkeypatch.setattr(CourseQueueService, "question_plans", plans)

    def head():
        with learning.read_operation(now=START) as read:
            return learning.current(enabled, now=START, projection=read, fair_new=True)

    async def exercise():
        batch, allocated = await course_candidates.start(
            None, store, dict(allocated={}, enabled=enabled), runner=run)
        plan.candidates = batch
        plan.question_ids.update(allocated)
        assert not list(learning.iter_pending_questions())
        selected = head()
        assert selected["content"]["id"] == ids[1]
        assert len(calls) < len(ids)
        assert not list(learning.iter_pending_questions())
        course_candidates.commit_heads(learning)
        assert len(list(learning.iter_pending_questions())) == 1
        store.set_setting("change", 1)
        learning.append_questions([question(cid=ids[-1], qid="manual")])
        learning.save_draft("manual", {"text": "未提交"})
        practice_round.seal(store)
        await course_candidates.fill_tail(SimpleNamespace(store=store, repo=None, learning_store=learning), plan)
        assert head() == selected
        assert learning.get_question("manual")["draft"]["text"] == "未提交"
        assert len(list(learning.iter_pending_questions())) == len(ids) - 1
        assert len(plan.course_order) == len(ids) - 2
        assert all(value == 0 for _, value in calls)

    asyncio.run(exercise())


@pytest.mark.parametrize("change", ["none", "back", "write", "restart"])
def test_opening_does_not_hold_a_read_or_replay_a_decision(stores, monkeypatch, change):
    from concurrent.futures import Future
    from kanamemory.course_candidates import Candidates
    from kanamemory.arrangement.services.review_filter import serving, serving_filter
    store, learning = stores
    practice_round.enable(store)
    plan = practice_round.begin(store)
    future = Future()
    plan.candidates = Candidates({"q": ("lesson", "unit")}, {"lesson": future})
    effects = []
    app = SimpleNamespace(store=store, learning_store=learning, page="wait", _page_token=1,
                          continue_study_path=lambda **kw: effects.append("live"))
    arrangement = SimpleNamespace(serving=lambda value: serving(store, value))
    scope_filter = object()
    requested = asyncio.Event()

    def heads(*args, **kw):
        assert serving_filter(store) is scope_filter
        assert learning.action_read() is not None
        requested.set()
        plan.candidates.result("q")

    def decide(*args, **kw):
        effects.append("decide")
        return continue_runtime.CourseItem(selected_current={"type": "instruction"})

    monkeypatch.setattr(continue_runtime, "_read_dispatch_heads", heads)
    monkeypatch.setattr(continue_runtime, "decide", decide)
    monkeypatch.setattr(continue_runtime, "perform", lambda *a, **kw: effects.append("draw"))

    async def exercise():
        action = asyncio.create_task(continue_runtime._opening_dispatch(
            app, None, None, None, START, None, None, True, arrangement, scope_filter))
        await asyncio.wait_for(requested.wait(), 2)
        assert not plan.candidates.requests.empty()
        assert learning.action_read() is None and serving_filter(store) is None
        assert not store.in_transaction and not plan.candidates.defer_read
        if change == "back":
            app._page_token += 1
        elif change == "write":
            store.set_setting("change", 1)
        elif change == "restart":
            practice_round.restart(store)
        future.set_result({})
        await action
        assert effects == {"none": ["decide", "draw"], "back": [], "write": ["live"],
                           "restart": ["live"]}[change]

    asyncio.run(exercise())


def test_frozen_head_scans_past_first_two_windows(stores):
    store, learning = stores
    ids = [f"grammar:window:{n}" for n in range(70)]
    learning.enroll([item(cid=cid, abilities=["understanding"]) for cid in ids], now=START)
    practice_round.enable(store)
    plan = practice_round.begin(store)
    learning.append_questions([question(cid=cid, qid=cid) for cid in ids], now=START)
    plan.course_order = tuple(reversed(ids))
    practice_round.seal(store)
    for cid in ids[1:]:
        learning.set_suspended(cid, "understanding", True)
    with learning.read_operation(now=START) as read:
        streamed = learning.current(["grammar_meaning"], now=START, projection=read)
    assert streamed == learning.current(["grammar_meaning"], now=START)
    assert streamed["content"]["id"] == ids[0]
