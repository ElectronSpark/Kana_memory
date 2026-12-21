"""Read-only home projections preserve ordering, state and refresh visibility."""
from datetime import timedelta
import asyncio
import random
import sqlite3
from threading import Event
from types import SimpleNamespace

from support.learning_store_fixtures import START, item, question, ready, stores
from kanamemory import study_path_catalog


def test_android_library_bindings_keep_filters_and_distinct_page_owners():
    from kanamemory.learning.ui.library_pages import build_learning_library_page
    model = SimpleNamespace(query="読", category="动词", library="课程", multiple_libraries=True)
    callbacks = {name: None for name in (
        "on_open_kana", "on_select_tab", "on_filter", "on_open_words", "on_open_examples", "on_open_ai",
        "on_open_other_tab", "on_enroll_next", "on_open_detail", "on_page_move")}
    first = build_learning_library_page(model, native_only=True, **callbacks)
    second = build_learning_library_page(model, native_only=True, **callbacks)
    assert not first.children and first.query_control is not second.query_control
    assert (first.query_control.value, first.category_control.value, first.owner_control.value) == ("読", "动词", "课程")
    model.multiple_libraries = False
    assert build_learning_library_page(model, native_only=True, **callbacks).owner_control is None


def test_native_commit_wakes_an_idle_loop_without_another_ui_event(monkeypatch):
    from kanamemory import course_answer_runtime as runtime
    from kanamemory.continue_runtime import continue_state

    for origin in ("learning_question", "learning_feedback"):
        for failed_wake in (False, True):
            pending, armed, calls = [], [], []

            def wake(callback):
                if failed_wake:
                    raise RuntimeError("native wake unavailable")
                # Android schedules a timer only when a ready callback wakes it.
                armed.extend(pending)

            loop = SimpleNamespace(call_later=lambda delay, fn: pending.append(fn), call_soon=wake)
            monkeypatch.setattr(asyncio, "get_running_loop", lambda: loop)
            app = SimpleNamespace(page=origin, _page_token=5, store=object(), _native_ui=SimpleNamespace(host=object()))
            runtime.after_commit(app, origin, lambda: calls.append(origin))
            if not failed_wake:
                assert not calls and continue_state(app).committed_page == 5
                assert len(armed) == 1
                armed.pop()()
            assert calls == [origin] and continue_state(app).committed_page is None
            pending[0]()
            assert calls == [origin]


def test_committed_rating_yields_once_without_replaying_after_navigation(monkeypatch):
    from kanamemory import course_answer_runtime as runtime
    from kanamemory.continue_runtime import continue_state
    calls = []
    monkeypatch.setattr(runtime, "study_path_available", lambda app: True)

    async def run(change):
        app = SimpleNamespace(_page_token=3, page="learning_feedback", store=object(),
                              _native_ui=SimpleNamespace(host=object()),
                              continue_study_path=lambda **kw: calls.append(kw))
        state = continue_state(app)
        runtime.after_commit(app, app.page, lambda: app.continue_study_path(_checkpoint_saved=True))
        assert state.committed_page == 3
        runtime.rate(app, "good")  # second tap before the next frame
        if change == "back":
            app._page_token += 1
        elif change == "restore":
            app.store = object()
        elif change == "close":
            app._backup_closing = True
        await asyncio.sleep(.03)
        assert state.committed_page is None

    for change in ("back", "restore", "close", None):
        asyncio.run(run(change))
    assert calls == [{"_checkpoint_saved": True}]


def test_shipped_route_is_bound_to_lexicon_review_lesson_order_and_library(tmp_path, monkeypatch):
    from kanamemory import content_pack, learning_conditions, study_path_cache as cache
    import hashlib
    import json

    monkeypatch.setattr(content_pack, "bundled_inventory_source", lambda: (tmp_path / "bank", "verified"))
    monkeypatch.setattr(content_pack, "library_layers", lambda: ())
    monkeypatch.setattr(learning_conditions, "_index_key", lambda: b"pack")
    items = [{"id": "a"}, {"id": "b"}]
    kana = [{"id": "ka", "hiragana": "か"}]
    tree = {"version": study_path_catalog.PATH_VERSION, "stages": [{"id": "stage", "units": []}]}
    body = json.dumps(tree).encode()
    path = tmp_path / cache.BUNDLED_INDEX
    key = cache.bundled_route_key(b"pack", kana, ["a", "b"])
    path.write_bytes(hashlib.sha256(key + body).digest() + body)
    assert cache.bundled_route(kana, items) == tree
    assert cache.bundled_route(kana, list(reversed(items))) is None
    assert cache.bundled_route([], items) is None
    monkeypatch.setattr(content_pack, "library_layers", lambda: (object(),))
    assert cache.bundled_route(kana, items) is None
    monkeypatch.setattr(content_pack, "library_layers", lambda: ())
    monkeypatch.setattr(learning_conditions, "_index_key", lambda: b"updated")
    assert cache.bundled_route(kana, items) is None
    monkeypatch.setattr(learning_conditions, "_index_key", lambda: b"pack")
    path.write_bytes(path.read_bytes()[:-1])
    assert cache.bundled_route(kana, items) is None


def test_home_steps_release_serving_scope_before_yield_and_return_the_same_model():
    from contextlib import contextmanager
    from kanamemory.home.service import HomeOverviewService
    active = []
    model = object()

    @contextmanager
    def serving(scope):
        active.append(scope)
        try:
            yield
        finally:
            active.pop()

    def read(inputs, arrangement, serve):
        for _ in range(4):
            assert active == ["main"]
            yield
        return model

    arrangement = SimpleNamespace(review_filter=SimpleNamespace(current=lambda now: "main"), serving=serving)
    home = SimpleNamespace(_arrangement=lambda: arrangement, _overview=read)
    assert HomeOverviewService.overview(home, None) is model
    steps = HomeOverviewService.overview_steps(home, None)
    for _ in range(4):
        assert next(steps) is None and not active
    assert next(steps) is model and not active


def test_home_drops_partial_model_after_navigation_or_input_change(monkeypatch):
    from kanamemory import home_runtime
    from kanamemory.home import previews

    async def check(action):
        active = [True]
        key = [("old",)]
        model = SimpleNamespace(next_change_at=START + timedelta(minutes=1))
        def steps(inputs):
            if action == "leave":
                active[0] = False
            elif action == "change":
                key[0] = ("new",)
            yield
            assert action == "keep"
            yield model
        store = SimpleNamespace(study_day_end=lambda now: START + timedelta(hours=1))
        app = SimpleNamespace(store=store, _queue_kinds=None, _word_drill_remaining=None)
        monkeypatch.setattr(home_runtime, "home_drawing_key", lambda app: (key[0], START))
        monkeypatch.setattr(home_runtime, "home_inputs", lambda *args, **kwargs: object())
        monkeypatch.setattr(home_runtime, "home_service", lambda *args, **kwargs: SimpleNamespace(overview_steps=steps))
        monkeypatch.setattr(previews, "cached_course_overview", lambda *args: object())
        result = await home_runtime._native_overview(app, lambda: active[0])
        if action == "keep":
            assert result[-1] is model
        else:
            assert result is None

    for action in ("leave", "change", "keep"):
        asyncio.run(check(action))


def test_continue_during_route_build_coalesces_and_respects_back(monkeypatch):
    from kanamemory import home_runtime, study_path_runtime
    from kanamemory.app import KanaMemory
    calls = []

    async def run(leave):
        showing = SimpleNamespace(loading_course_overview=True, continue_after_path=False)
        native = SimpleNamespace(request_refresh=lambda: calls.append("refresh"))
        app = SimpleNamespace(page="home", store=object(), _study_home=showing, _native_ui=native,
                              continue_initial_home=lambda: calls.append("continue"))

        async def build(owner, active):
            assert active()
            KanaMemory.continue_initial_home(owner)
            KanaMemory.continue_initial_home(owner)
            await asyncio.sleep(0)
            if leave:
                owner.page = "settings_hub"
                home_runtime.cancel_home_course_overview(owner)

        monkeypatch.setattr(study_path_runtime, "prepare_initial_path", build)
        await home_runtime.load_initial_course_overview(app, showing)
        assert not showing.continue_after_path and not showing.preparing_path

    asyncio.run(run(False))
    asyncio.run(run(True))
    assert calls == ["refresh", "continue", "refresh"]


def test_startup_path_handover_is_read_only_and_uses_ui_connections(stores, monkeypatch):
    from kanamemory.content import ContentRepository
    from kanamemory.content_pack import lexicon_path
    from kanamemory import practice_worker, study_path_runtime as runtime

    store, learning = stores
    with ContentRepository(lexicon_path()) as repo:
        app = SimpleNamespace(store=store, repo=repo, learning_store=learning,
                              _native_ui=object(), _background_assembly=True)
        app.study_path_service = lambda: runtime.StudyPathRuntimeMixin.study_path_service(app)
        before = store.read_revision()
        asyncio.run(runtime.prepare_initial_path(app, lambda: True))
        service = app._study_path_service_value
        assert store.read_revision() == before
        assert service is app.study_path_service()
        assert service.store is store and service.repo is repo and service.learning is learning
        assert service.sections and app._initial_path_seed is None
        app._study_path_service_value = None

        async def changed(*args):
            store.set_setting("path_revision_case", True)
            return SimpleNamespace()

        monkeypatch.setattr(practice_worker, "run_in_background", changed)
        asyncio.run(runtime.prepare_initial_path(app, lambda: True))
        assert app._study_path_service_value is None and app._initial_path_seed is None
        asyncio.run(runtime.prepare_initial_path(app, lambda: False))
        assert app._study_path_service_value is None and app._initial_path_seed is None


def test_sentence_index_reuses_only_committed_history(stores):
    from kanamemory.course_line.sentence_history import course_exposures
    from kanamemory.course_planning import PassFacts

    store, learning = stores
    cid = "grammar:test"
    learning.enroll([item(cid)], now=START)
    learning.append_questions(question(cid, "q"), now=START)
    queries = store.queries
    original = queries.course_sentence_index(course_exposures)
    assert store.queries.course_sentence_index(course_exposures) is original
    alternate = lambda rows, *, segments: (frozenset({"alternate"}), frozenset())
    assert queries.course_sentence_index(alternate)[0][0] == {"alternate"}
    assert queries.course_sentence_index(course_exposures) == original

    store._db.execute("BEGIN")
    store._db.execute(
        """UPDATE learning_question SET draft_json='{"presented":true}',
           snapshot_json=json_set(snapshot_json,'$.prompt','これは新しい文章です。') WHERE question_id='q'"""
    )
    assert "これは新しい文章です" in PassFacts(queries).exposed_audio()
    store._db.rollback()
    assert "これは新しい文章です" not in PassFacts(queries).exposed_audio()
    with sqlite3.connect(store.path) as other:
        other.execute(
            """UPDATE learning_question SET draft_json='{"presented":true}',
               snapshot_json=json_set(snapshot_json,'$.prompt','これは新しい文章です。') WHERE question_id='q'"""
        )
    assert "これは新しい文章です" in PassFacts(queries).exposed_audio()
    assert queries.course_sentence_index(course_exposures) != original


def test_snapshot_expiry_and_profile_isolation(monkeypatch):
    from kanamemory import home_runtime as home
    due = START + timedelta(minutes=3)
    key = (((0, 1), ("vocab_meaning",), None), (), (), 1, 123)
    now = [START]
    app = SimpleNamespace(store=SimpleNamespace())
    showing = home.HomeShowing(None, None, None, None, drawn_at=START, drawing_key=key, native_model=object(),
                               day_ends_at=START + timedelta(hours=4), next_change_at=due)
    monkeypatch.setattr(home, "home_drawing_key", lambda _: (key, now[0]))
    home.remember_home(app.store, showing)
    assert home.home_drawing_current(app, home.saved_home(app))
    now[0] = due
    assert not home.home_drawing_current(app, home.saved_home(app))
    warm = home.HomeShowing(None, None, None, None)
    home.keep_visible(app, warm)
    assert warm.native_model is showing.native_model
    now[0] = showing.day_ends_at
    home.keep_visible(app, warm)
    assert warm.native_model is None
    app.store = SimpleNamespace()
    assert home.saved_home(app) is None


def test_foreground_duration_skips_each_background_interval_and_stale_resume():
    from kanamemory import course_answer_runtime, learning_runtime
    from kanamemory.arrangement.model import ClockEvent, Unit
    from kanamemory.arrangement.rules.clock import day_usage
    app = SimpleNamespace(page="learning_question", store=None, _page_token=1)
    course_answer_runtime.assign(app, started_at=1.0)
    for when, until in ((3, 123), (125, 425)):
        learning_runtime.study_visibility(app, False, when)
        learning_runtime.study_visibility(app, False, when + 1)
        learning_runtime.study_visibility(app, True, until)
    assert course_answer_runtime.answer_session(app).started_at == 421
    learning_runtime.study_visibility(app, False, 430)
    app._page_token += 1
    learning_runtime.study_visibility(app, True, 443)
    assert course_answer_runtime.answer_session(app).started_at == 421
    events = [ClockEvent(START, "d", Unit.KANA, duration_ms=3000),
              ClockEvent(START + timedelta(minutes=5), "d", Unit.COURSE, duration_ms=5000)]
    assert day_usage(events, "d").total == 8


def test_course_overview_forecast_expires_at_next_review_and_handles_round_limits():
    from kanamemory.home.previews import CourseOverviewForecast

    due = START + timedelta(minutes=1)
    values = ({"ready": 4, "instruction": 2, "review_times": (START.isoformat(),)}, {"due": set()})
    forecast = CourseOverviewForecast(START, due, values)
    assert not forecast.current(START - timedelta(seconds=1))
    assert forecast.current(due - timedelta(seconds=1))
    assert not forecast.current(due)
    assert forecast.for_round(True, True)[0] == {"ready": 0, "instruction": 0, "review_times": ()}
    assert forecast.for_round(False, False)[0] == {"ready": 4, "instruction": 2}
    assert forecast.for_round(False, True) == values


def test_overview_switches_between_home_scope_and_unfiltered_records(stores):
    from kanamemory.arrangement.rules.review_filter import ServeFilter
    from kanamemory.home.previews import (CourseOverviewForecast, cached_course_overview,
                                         course_overview_key, keep_course_overview)

    store, _ = stores
    kinds = ("grammar_text",)
    scope = ServeFilter(only=frozenset({"grammar:a"}))
    home = course_overview_key(store, kinds, scope)
    records = course_overview_key(store, kinds, None)
    home_forecast = CourseOverviewForecast(START, None, ({"ready": 1}, {}))
    records_forecast = CourseOverviewForecast(START, None, ({"ready": 5}, {}))
    keep_course_overview(store, home, home_forecast)
    keep_course_overview(store, records, records_forecast)
    assert cached_course_overview(store, home, START) is home_forecast
    assert cached_course_overview(store, records, START) is records_forecast
    store.set_setting("test_overview_revision", True)
    assert cached_course_overview(store, course_overview_key(store, kinds, scope), START) is None


def test_overview_worker_retries_after_write_before_publishing(stores, monkeypatch):
    from kanamemory import home_runtime, practice_worker
    from kanamemory.home.previews import CourseOverviewForecast, cached_course_overview, course_overview_key

    store, _ = stores
    app = SimpleNamespace(store=store, repo=None)
    kinds = ("grammar_text",)
    attempts = []

    def request(app, *, scoped):
        assert not scoped
        return course_overview_key(app.store, kinds, None), {"now": START}

    async def worker(repo, progress, work, options):
        attempts.append(course_overview_key(progress, kinds, None))
        if len(attempts) == 1:
            progress.set_setting("test_overview_concurrent_write", True)
        return CourseOverviewForecast(START, None, ({"ready": len(attempts)}, {}))

    monkeypatch.setattr(home_runtime, "app_course_overview_request", request)
    monkeypatch.setattr(practice_worker, "run_in_background", worker)
    asyncio.run(home_runtime.load_course_overview(app, scoped=False, active=lambda: True, cancelled=Event()))
    assert len(attempts) == 2
    assert cached_course_overview(store, attempts[0], START) is None
    assert cached_course_overview(store, attempts[1], START).values[0] == {"ready": 2}


def test_overview_worker_finishes_once_across_navigation(stores, monkeypatch):
    from kanamemory import home_runtime, practice_worker
    from kanamemory.home.previews import CourseOverviewForecast, course_overview_key

    store, _ = stores
    app = SimpleNamespace(store=store, repo=None)
    key = course_overview_key(store, ("grammar_text",), None)
    started = asyncio.Event()
    finish = asyncio.Event()
    attempts = []

    async def worker(repo, progress, work, options):
        attempts.append(True)
        started.set()
        await finish.wait()
        return CourseOverviewForecast(START, None, ({"ready": 3}, {}))

    monkeypatch.setattr(home_runtime, "app_course_overview_request", lambda app, **_: (key, {"now": START}))
    monkeypatch.setattr(practice_worker, "run_in_background", worker)

    async def visit():
        previous = asyncio.create_task(
            home_runtime.load_course_overview(app, scoped=True, active=lambda: True, cancelled=Event())
        )
        await started.wait()
        previous.cancel()
        await asyncio.gather(previous, return_exceptions=True)
        current = asyncio.create_task(
            home_runtime.load_course_overview(app, scoped=False, active=lambda: True, cancelled=Event())
        )
        finish.set()
        await current

    asyncio.run(visit())
    assert attempts == [True]


def test_scoped_overview_is_available_before_unrestricted_prefetch(stores, monkeypatch):
    from kanamemory import home_runtime, practice_worker
    from kanamemory.arrangement.rules.review_filter import ServeFilter
    from kanamemory.home.previews import CourseOverviewForecast, cached_course_overview, course_overview_key

    store, _ = stores
    app = SimpleNamespace(store=store, repo=None)
    kinds = ("grammar_text",)
    scope = ServeFilter(only=frozenset({"grammar:a"}))
    home = course_overview_key(store, kinds, scope)
    records = course_overview_key(store, kinds, None)
    finish = asyncio.Event()
    calls = []

    async def worker(repo, progress, work, options):
        calls.append(options["serve"])
        publish = options["prefetch_unrestricted"]
        first = CourseOverviewForecast(START, None, ({"ready": 1}, {}))
        publish(scope, first)
        await finish.wait()
        publish(None, CourseOverviewForecast(START, None, ({"ready": 3}, {})))
        return first

    def request(app, *, scoped):
        return (home, {"now": START, "serve": scope}) if scoped else (records, {"now": START, "serve": None})

    monkeypatch.setattr(home_runtime, "app_course_overview_request", request)
    monkeypatch.setattr(practice_worker, "run_in_background", worker)

    async def visit():
        drawing = []
        await asyncio.wait_for(
            home_runtime.load_course_overview(app, scoped=True, active=lambda: True, cancelled=Event(), drawing=drawing), 2,
        )
        assert cached_course_overview(store, home, START).values[0] == {"ready": 1}
        assert cached_course_overview(store, records, START) is None
        await asyncio.sleep(0)
        assert drawing == [app._course_overview_job.drawn] and not drawing[0].is_set()
        drawing[0].set()
        finish.set()
        await asyncio.wait_for(
            home_runtime.load_course_overview(app, scoped=False, active=lambda: True, cancelled=Event()), 2,
        )
        assert cached_course_overview(store, records, START).values[0] == {"ready": 3}

    asyncio.run(visit())
    assert calls == [scope]


def old_topological(nodes, dependencies, order):
    remaining, result = set(nodes), []
    while remaining:
        choices = [node for node in remaining if not (set(dependencies.get(node, ())) & remaining)]
        if not choices:
            raise ValueError("学习路径依赖成环")
        chosen = min(choices, key=lambda node: order[node])
        result.append(chosen)
        remaining.remove(chosen)
    return result


def test_topology_matches_original_order_and_errors_for_diverse_graphs():
    rng = random.Random(20261030)
    for index in range(800):
        nodes = [f"n:{n}" for n in range(rng.randrange(80))]
        dependencies = {node: [prior for prior in nodes[:n] if rng.random() < .08]
                        for n, node in enumerate(nodes)}
        for node in nodes:
            if rng.random() < .2:
                dependencies[node].append("outside")
            if dependencies[node] and rng.random() < .2:
                dependencies[node].append(dependencies[node][0])
        ranks = list(range(len(nodes)))
        rng.shuffle(ranks)
        order = dict(zip(nodes, ranks))
        if index % 17 == 0:
            order = {node: ((rank//5, rank//2), (rank//4, rank)) for node, rank in order.items()}
        elif index % 5 == 0:
            order = {node: (rank//5, rank) for node, rank in order.items()}
        if index % 4 == 0:
            order = dict(zip(nodes, [rank//4 for rank in ranks]))
        if index % 7 == 0 and nodes:
            dependencies[nodes[0]].append(nodes[-1])
            dependencies[nodes[-1]].append(nodes[0])
        if index % 11 == 0:
            order = {node: [rank] for node, rank in order.items()}
        if index % 13 == 0 and nodes:
            order.pop(nodes[-1])
        def outcome(function):
            try:
                return ("return", function(nodes, dependencies, order))
            except Exception as exc:
                return ("raise", type(exc), str(exc))
        assert outcome(study_path_catalog._topological) == outcome(old_topological)


def test_counts_does_not_hydrate_unneeded_unit_history_and_never_changes_rows(stores, monkeypatch):
    store, learning = stores
    learning.enroll([item("base"), item("child", depends_on=["base"])], now=START)
    for cid in ("base", "child"):
        learning.append_questions(question(cid, cid+":meaning"), now=START)
        learning.append_questions(question(cid, cid+":application", ability="application", kind="grammar_cloze"), now=START)
    before = tuple(store._db.iterdump())
    def no_unit_hydration(*args, **kwargs):
        raise AssertionError("Homepage prerequisite counts must not load per-unit histories")
    monkeypatch.setattr(learning, "get_unit", no_unit_hydration)
    result = learning.counts(now=START)
    assert (result["pending"], result["instruction"], result["blocked"], result["blocked_content"]) == (4,1,2,1)
    assert tuple(store._db.iterdump()) == before


def test_counts_refreshes_after_real_input_acknowledgement_pause_and_rollback(stores):
    store, learning = stores
    learning.enroll([item("base"), item("child", depends_on=["base"])], now=START)
    learning.append_questions(question("child", "q"), now=START)
    assert learning.counts(now=START)["blocked_content"] == 1
    learning.acknowledge_prerequisites("child", now=START)
    assert learning.counts(now=START)["instruction"] == 1
    learning.set_suspended("child", "understanding", True)
    assert learning.counts(now=START)["disabled"] == 1
    learning.set_suspended("child", "understanding", False)
    when = ready(learning, "child")
    assert learning.counts(now=START)["waiting"] == 1
    learning.save_draft("q", {"text": "unfinished"})
    snapshot = learning.get_question("q")
    assert learning.counts(now=when)["ready"] == 1
    assert learning.get_question("q") == snapshot
    learning.submit("q", "right", True, now=when)
    frozen = learning.get_question("q")
    assert learning.counts(now=when+timedelta(seconds=1))["ready"] == 1
    assert learning.get_question("q") == frozen
    before = tuple(store._db.iterdump())
    store._db.execute("BEGIN")
    store._db.execute("UPDATE learning_unit SET suspended=1 WHERE content_id='child'")
    assert learning.counts(now=when)["disabled"] == 1
    store._db.rollback()
    assert learning.counts(now=when)["ready"] == 1
    assert tuple(store._db.iterdump()) == before
