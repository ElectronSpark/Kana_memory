"""The app side of the home overview: where the app's state is handed to the home package.

The package takes no app object. This module reads what it needs from the
app when it is asked: the inputs of one refresh (HomeInputs), the stores and
the mixin accessors a HomeOverviewService is built from (per refresh; no app
attribute keeps it), and what a home control does (run_action: each
HomeAction kind to the app method the home called before the move, with the
same arguments). HomeShowing is the page state of one showing, kept on the
app as _study_home. It creates no controls: show_home makes the four widgets,
StudyPathRuntimeMixin.refresh_study_home has the page draw.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from threading import Event
from typing import Any

from .home.model import HomeAction, HomeActionKind, HomeInputs
from .home.service import HomeOverviewService
from .study_path_display import route_kwargs


@dataclass(eq=False)
class HomeShowing:
    """One showing of 今日学习, kept on the app as _study_home (PAGE_BINDINGS["home"]: Back restores it).

    The four widgets show_home made (the stats label, the primary card, the
    column under it, the shared-material notice), ``next_change_at``, the
    moment the shown numbers next change by themselves (the 下次复习 line's
    moment when the page has one), and ``day_ends_at``, the end of the study
    day the 今日 figures were counted in: each refresh stores the ones it drew
    (record_drawing); the home timer, a backup job on home and a feedback
    return arm from them. lines: the drawing's HomeOverviewService.drawn_lines (what the line
    readiness decides of it), by which a start-up readiness read redraws the home only when it changes it.
    """

    stats_label: Any
    action_slot: Any
    secondary_slot: Any
    material_slot: Any
    next_change_at: datetime | None = None
    day_ends_at: datetime | None = None
    lines: Any = None
    native_model: Any = None
    draw_compat: Any = None
    native_checks: tuple = ()
    shared_count: int = 0
    show_all_pending: bool = False
    loading_course_overview: bool = False
    preparing_path: bool = False
    continue_after_path: bool = False
    cancel_course_overview: Event | None = None
    drawing_key: tuple | None = None
    drawn_at: datetime | None = None
    overview_failed: bool = False
    starting: bool = False

    def mount_compat(self):
        if self.draw_compat is not None:
            self.draw_compat()
            self.draw_compat = None


@dataclass(frozen=True)
class HomeSnapshot:
    """Only data, never page widgets, callbacks or a reference to the app."""
    native_model: Any
    drawing_key: tuple
    drawn_at: datetime
    next_change_at: datetime | None
    day_ends_at: datetime
    lines: Any
    native_checks: tuple


def saved_home(app):
    return getattr(app.store, "_home_snapshot", None)


def remember_home(store, showing):
    if showing.drawing_key is not None:
        store._home_snapshot = HomeSnapshot(
            showing.native_model, showing.drawing_key, showing.drawn_at, showing.next_change_at,
            showing.day_ends_at, showing.lines, showing.native_checks)


def keep_visible(app, showing):
    """Only retain the same profile, day, filters and route while refreshing."""
    saved = saved_home(app)
    if saved is not None:
        key, now = home_drawing_key(app)
        if (key and saved.drawn_at <= now < saved.day_ends_at
                and key[0][1:] == saved.drawing_key[0][1:] and key[2:] == saved.drawing_key[2:]):
            showing.native_model, showing.native_checks = saved.native_model, saved.native_checks
            return
    showing.native_model = None
    showing.native_checks = ()


@dataclass(frozen=True)
class _CourseOverviewJob:
    key: tuple
    primary: Any
    stop: Event
    task: Any
    drawn: Event


def home_drawing_key(app):
    from copy import deepcopy
    from .practice_round import course_order_token

    key, args = app_course_overview_request(app, scoped=True)
    if key is None:
        return None, args["now"]
    inputs = home_inputs(app, native_overview=getattr(app, "_native_ui", None) is not None)
    path = getattr(app, "_study_path_service_value", None)
    generation = getattr(getattr(path, "route_mix", None), "generation", 0)
    return (key, course_order_token(app.store), deepcopy(inputs), generation, id(app.store)), args["now"]


def home_drawing_current(app, showing):
    if (showing is None or getattr(showing, "native_model", None) is None
            or getattr(showing, "overview_failed", False)):
        return False
    key, now = home_drawing_key(app)
    deadline = home_refresh_due(showing)
    started = getattr(showing, "drawn_at", None)
    return (key is not None and key == getattr(showing, "drawing_key", None)
            and started is not None and deadline is not None and started <= now < deadline)


def app_course_overview_request(app, *, scoped):
    from .domain import _utc
    from .home.previews import course_overview_key
    from .study_path_runtime import StudyPathRuntimeMixin

    now = _utc(None)
    enabled = tuple(app.learning_preferences()["enabled"])
    serve = StudyPathRuntimeMixin.study_arrangement(app).review_filter.current(now) if scoped else None
    return course_overview_key(app.store, enabled, serve), dict(enabled=enabled, serve=serve, now=now)


def course_overview_needs_worker(app, *, scoped):
    import asyncio
    from .home.previews import cached_course_overview

    if not isinstance(getattr(app, "loop", None), asyncio.AbstractEventLoop) or not app.store.queries.course_count():
        return False
    key, args = app_course_overview_request(app, scoped=scoped)
    return key is not None and cached_course_overview(app.store, key, args["now"]) is None


def defer_initial_course_overview(app):
    import asyncio

    return isinstance(app.loop, asyncio.AbstractEventLoop) and app.store.queries.course_count() > 0


def schedule_home_course_overview(app, showing):
    from .draft_debounce import create_task_awake

    showing.overview_failed = False
    app._initial_course_overview_task = create_task_awake(app.loop, load_initial_course_overview(app, showing))
    return app._initial_course_overview_task


def cancel_home_course_overview(app):
    showing = getattr(app, "_study_home", None)
    if showing is not None:
        showing.loading_course_overview = False
        showing.continue_after_path = False
        cancelled = getattr(showing, "cancel_course_overview", None)
        if cancelled is not None:
            cancelled.set()
    task = getattr(app, "_initial_course_overview_task", None)
    if task is not None and not task.done():
        task.cancel()


def cancel_progress_forecast(app):
    cancelled = getattr(app, "_progress_forecast_cancel", None)
    if cancelled is not None:
        cancelled.set()
    task = getattr(app, "_progress_forecast_task", None)
    if task is not None and not task.done():
        task.cancel()


def defer_progress_forecast(app, mount):
    """Mount the wait view and complete it only while its page is current."""
    from . import backup_runtime as backup
    from .draft_debounce import create_task_awake

    app._progress_loading = True
    if mount() is None:
        return
    store, token = app.store, app._page_token
    cancelled = Event()

    def active():
        return (not cancelled.is_set() and app.store is store and app.page == "progress"
                and app._page_token == token and not backup.is_closing(app) and not backup.is_busy(app))

    async def complete():
        await load_course_overview(app, scoped=False, active=active, cancelled=cancelled)
        if active():
            app.show_progress(_forecast_prepared=True)

    app._progress_forecast_cancel = cancelled
    app._progress_forecast_task = create_task_awake(app.loop, complete())


def progress_forecast_mounted(app):
    app._progress_loading = False


async def load_course_overview(app, *, scoped, active, cancelled, drawing=None):
    import asyncio
    from . import backup_runtime as backup
    from .diagnostic_events import record_error
    from .domain import _utc
    from .home.previews import cached_course_overview, course_overview_in_worker, course_overview_key, keep_course_overview
    from .practice_worker import run_in_background

    async def calculate(store, key, args, stop, primary, drawn):
        loop = asyncio.get_running_loop()

        def publish(scope, forecast):
            requested = key[0], key[1], scope
            if (not stop.is_set() and app.store is store and not backup.is_closing(app)
                    and requested == course_overview_key(store, key[1], scope)
                    and forecast.current(_utc(None))):
                keep_course_overview(store, requested, forecast)
            if scope == key[2] and not primary.done():
                primary.set_result(True)

        options = {**args, "cancelled": stop}
        if key[2] is not None and cached_course_overview(store, (key[0], key[1], None), args["now"]) is None:
            def handoff(scope, value):
                loop.call_soon_threadsafe(publish, scope, value)
                return drawn if scope is not None else None
            options["prefetch_unrestricted"] = handoff
        try:
            forecast = await run_in_background(app.repo, store, course_overview_in_worker, options)
            if not primary.done():
                publish(key[2], forecast)
            return True
        except Exception as error:
            if not stop.is_set():
                record_error("home_course_overview", "read", error)
            return False
        finally:
            if not primary.done():
                primary.set_result(False)

    # A navigation cancels the page's wait, so it cannot publish a screen
    # after Back. The shared calculation can still fill the committed cache.
    while active() and not cancelled.is_set():
        key, args = app_course_overview_request(app, scoped=scoped)
        if key is None or cached_course_overview(app.store, key, args["now"]) is not None:
            return True
        job = getattr(app, "_course_overview_job", None)
        if job is None or job.task.done():
            stop = Event()
            primary = asyncio.get_running_loop().create_future()
            drawn = Event()
            job = app._course_overview_job = _CourseOverviewJob(
                key, primary, stop, asyncio.create_task(calculate(app.store, key, args, stop, primary, drawn)), drawn,
            )
        waiting = job.primary if key == job.key and not job.primary.done() else job.task
        try:
            if not await asyncio.shield(waiting):
                if job.key != key:
                    continue
                return False
        finally:
            if waiting is job.primary:
                if drawing is not None:
                    # The native home yields between stages. A call_soon
                    # here would make the second scan race its first frame.
                    drawing.append(job.drawn)
                else:
                    asyncio.get_running_loop().call_soon(job.drawn.set)


def stop_course_overview_worker(app):
    job = getattr(app, "_course_overview_job", None)
    if job is not None and not job.task.done():
        job.stop.set()
        job.drawn.set()
        if not job.primary.done():
            job.primary.set_result(False)
        job.task.cancel()


async def _native_overview(app, active):
    """Let Android process taps while the ready forecast is turned into the home model."""
    import asyncio
    from .home.previews import cached_course_overview
    store = app.store
    drawing = home_drawing_key(app)
    key, start = drawing
    if key is None or cached_course_overview(store, key[0], start) is None:
        return None
    ends = store.study_day_end(start)
    inputs = home_inputs(app, native_overview=True)
    service = home_service(app, queue_kinds=app._queue_kinds, word_count=app._word_drill_remaining)
    for model in service.overview_steps(inputs):
        if model is None:
            await asyncio.sleep(0.008)
        if not active() or app.store is not store:
            return None
        fresh, now = home_drawing_key(app)
        if (fresh != key or not start <= now < ends
                or cached_course_overview(store, key[0], now) is None):
            return None
        if model is not None:
            if model.next_change_at is not None and model.next_change_at <= now:
                return None
            return service, inputs, drawing, model
    return None


async def load_initial_course_overview(app, showing):
    """Warm the showing's course forecast on a separate read connection."""
    from . import backup_runtime as backup
    from .continue_runtime import warm_course_queue
    from .study_path_runtime import prepare_initial_path

    store = app.store
    cancelled = showing.cancel_course_overview = Event()
    drawing = []
    prepared = None

    def active():
        return (not cancelled.is_set() and app.page == "home" and getattr(app, "_study_home", None) is showing
                and app.store is store and not backup.is_closing(app) and not backup.is_busy(app))

    try:
        if active():
            showing.preparing_path = True
            await prepare_initial_path(app, active)
            if (active() and getattr(app, "_native_ui", None) is not None
                    and (service := getattr(app, "_study_path_service_value", None)) is not None):
                # Both the forecast and Continue need the secondary routes.
                # Prepare them before accepting a tap as a synchronous dispatch.
                # Keep duplicate taps coalesced until the next UI turn.
                import asyncio
                await asyncio.sleep(0.008)
                if not active():
                    return
                service.route_set()
                await asyncio.sleep(0.008)
            showing.preparing_path = False
            if active() and showing.continue_after_path:
                showing.continue_after_path = False
                app.continue_initial_home()
                return
            if getattr(app, "_background_assembly", False):
                # Give a queued tap one turn before launching the optional
                # full-course forecast on another database connection.
                import asyncio
                await asyncio.sleep(0.12)
                if not active():
                    return
        ready = await load_course_overview(app, scoped=True, active=active, cancelled=cancelled, drawing=drawing)
        if ready is False:
            showing.overview_failed = True
        elif (active() and getattr(app, "_background_assembly", False)
                and getattr(getattr(app, "_native_ui", None), "host", None) is not None):
            prepared = await _native_overview(app, active)
    except Exception as error:
        from .diagnostic_events import record_error
        record_error("home_course_overview", "read", error)
        showing.overview_failed = True
    finally:
        for event in drawing:
            if active():
                import asyncio
                asyncio.get_running_loop().call_soon(event.set)
            else:
                event.set()
        showing.preparing_path = showing.continue_after_path = False
        showing.loading_course_overview = False
        showing.cancel_course_overview = None
    if active():
        if getattr(showing, "overview_failed", False):
            showing.stats_label.text = "学习概况暂时不可用"
            from .native_ui import request_refresh
            request_refresh(app)
            return
        try:
            if prepared is not None:
                app.refresh_study_home(prepared=prepared)
            else:
                app.refresh_home_actions(_synchronous=True)
        except Exception as error:
            from .diagnostic_events import record_error
            from .native_ui import request_refresh
            record_error("home_course_overview", "read", error)
            showing.overview_failed = True
            showing.stats_label.text = "学习概况暂时不可用"
            request_refresh(app)
            return
        warm_course_queue(app)


# The home page refreshes itself (今日学习): while it is shown, one check per minute compares the
# clock with the two moments its drawing recorded; it reads nothing and draws nothing until one has passed.
HOME_CHECK_SECONDS = 60


def record_drawing(app, showing: HomeShowing, next_change_at: datetime | None) -> None:
    """Keep on ``showing`` the moments of the drawing just made: the numbers' next change and the end of
    the study day of now (StudyStore.study_day_end: the zone the 今日 figures use; no read)."""
    from . import app_clock
    showing.next_change_at = next_change_at
    showing.day_ends_at = app.store.study_day_end(app_clock.utc_now())


def home_refresh_due(showing) -> datetime | None:
    """The earliest moment the shown home must be drawn again, or None (no showing, nothing recorded)."""
    moments = [moment for moment in (getattr(showing, "next_change_at", None), getattr(showing, "day_ends_at", None))
               if moment is not None]
    return min(moments) if moments else None


def home_refresh_held(app) -> bool:
    """A due refresh waits for the next check while a backup or restore job runs, the app closes, or a
    library file is read or installed (the guards of the home's other refreshes)."""
    from . import backup_runtime as _backup_rt

    activity = getattr(app, "_library_activity", None)
    return bool(_backup_rt.is_busy(app) or _backup_rt.is_closing(app)
                or (activity is not None and activity.working))


def line_readiness_running(app):
    """The line-readiness read a home refresh started (start_line_readiness) while it runs, else None."""
    task = getattr(app, "_home_readiness_task", None)
    return task if task is not None and not task.done() else None


def start_line_readiness(app, drawn, read: Callable[[Any], Any]) -> bool:
    """Start ``read(overview)`` (a coroutine: the warm-up's prepare_line_readiness for the drawn overview) on
    the running loop when the path service lacks the readiness of the lines a home refresh drew (``drawn``:
    HomeShowing.lines) and no such read runs; True when one was started. The home never waits for it."""
    if drawn is None or line_readiness_running(app) is not None:
        return False
    import asyncio
    from .study_lines import readiness_ids
    path = drawn[0]
    try:
        make = getattr(app.study_path_service(), "line_readiness_job", None)
        if not callable(make) or make(readiness_ids(path)) is None:
            return False
        loop = asyncio.get_running_loop()
    except Exception:  # noqa: BLE001 - an optional hint: the home stays as drawn
        return False
    from .draft_debounce import create_task_awake
    app._home_readiness_task = create_task_awake(loop, read(path))
    return True


def home_inputs(app, *, native_overview=False) -> HomeInputs:
    """The app's device state and preferences in memory, read for one refresh (or one count); nothing is computed."""
    return HomeInputs(
        practice_preferences=getattr(app, "_practice_preferences", {}),
        speech_ready=bool(getattr(getattr(app, "platform", None), "tts_ready", False)),
        handwriting_ready=getattr(app, "model_state", None) == "ready",
        libraries_page=callable(getattr(app, "show_content_libraries", None)),
        native_overview=native_overview)


def home_service(app, *, queue_kinds: Callable[[dict], Sequence[str]] | None = None,
                 word_count: Callable[[Any], int] | None = None) -> HomeOverviewService:
    """The home service for the app's stores as they are now, from the mixin accessors.

    ``queue_kinds(pending)``: a pending main queue's kinds and ``word_count(pending)``:
    the word-drill count, the App's own methods (KanaMemory._queue_kinds,
    _word_drill_remaining), handed in by the caller; an operation that needs
    one the caller left out raises LookupError (the course counts need neither).
    """
    from .study_path_runtime import StudyPathRuntimeMixin
    from .study_path_ui import StudyPathUIMixin
    return HomeOverviewService(
        app.store, app.learning_store, repository=lambda: app.repo, paths=lambda: app.study_path_service(),
        presenter=lambda: StudyPathRuntimeMixin.study_arrangement(app).presenter,
        costs=lambda: StudyPathUIMixin.study_admission(app).costs,
        course_kinds=lambda: app.learning_preferences()["enabled"],
        queue_kinds=queue_kinds or _missing("queue_kinds"), word_count=word_count or _missing("word_count"),
        arrangement=lambda: StudyPathRuntimeMixin.study_arrangement(app))


def round_end_review_line(app) -> str | None:
    """The 下次复习 line of a page that ends a round (本轮已保存, 本次学习已保存。), or None.

    The wait page's text (LearningUIMixin._learning_due_label) of the home's moment
    (HomeOverviewService.next_review_at): only when nothing can be answered now and a review is
    planned. Read once when the page is drawn; the page has no timer and does not refresh itself.
    None without the study path (a standalone course controller has no home overview).
    """
    from .new_dispatch import study_path_available
    if not study_path_available(app):
        return None
    moment = home_service(app, queue_kinds=lambda pending: app._queue_kinds(pending)).next_review_at(home_inputs(app))
    return None if moment is None else app._learning_due_label(moment)


def feedback_progress_subtitle(app, question):
    """A submitted course question stays pending until rated. Refresh on the next dispatch."""
    from .day0_practice import is_day0_question
    subtitle = getattr(app, "subtitle_label", None)
    if (getattr(app, "page", None) == "learning_question" and not is_day0_question(question)
            and getattr(subtitle, "_explicit", False) is True and subtitle.text):
        if subtitle.text == "正在统计本轮进度…":
            return course_progress_subtitle(app)
        return subtitle.text
    return practice_progress_subtitle(app)


def _practice_header_worker(content, progress, *, plan, enabled, serve, inputs, input_checks=None):
    """Read the same counts as the home service using the frozen main round."""
    from .admission.costs import AdmissionCosts
    from .arrangement.services.review_filter import serving
    from .kana_practice.session import KanaPracticeSession
    from .practice_preferences import enabled_preference_kinds
    from .learning_store import LearningStore
    from .material_qualification import bind_resources

    bind_resources(progress, repo=content)
    plan.install(progress)
    if input_checks is not None:
        progress._pending_input_checks = input_checks
    costs = AdmissionCosts(progress)
    session = KanaPracticeSession(progress, content)
    kinds = tuple(enabled_preference_kinds(inputs.practice_preferences))
    service = HomeOverviewService(
        progress, LearningStore.reader(progress), repository=lambda: content,
        paths=_missing("paths"), presenter=_missing("presenter"), costs=lambda: costs,
        course_kinds=lambda: enabled, queue_kinds=lambda pending: session.queue_kinds(pending, regular_kinds=kinds),
        word_count=_missing("word_count"))
    from .content_pack import course_shard_reads
    with course_shard_reads(), serving(progress, serve):
        counts = service.practice_counts(inputs)
        return counts, getattr(progress, "_pending_input_checks", None)


async def _load_practice_header(app, token, store, serve):
    """The task starts after screen() has installed the page and saved its presentation."""
    from .home_counts import practice_progress_text
    from .practice_round import RoundSnapshot
    from .practice_worker import run_in_background

    def current():
        return (app._page_token == token and app.store is store
                and app.page in ("learning_question", "learning_intro", "learning_feedback"))

    import asyncio
    from .example_runtime import prewarm_running
    # Start the first header immediately. During a rapid sequence of
    # answers wait for a reading pause before opening another full reader.
    loop = asyncio.get_running_loop()
    now = loop.time()
    last = getattr(app, "_last_practice_header", None)
    app._last_practice_header = now
    if last is not None and 0 <= now - last < 3:
        await asyncio.sleep(2)
    # Never compete with the initial catalogue load for hundreds of SQLite
    # calls. A fast answer normally replaces this page before the load ends.
    from .course_candidates import pending
    while current() and (prewarm_running(app) or
                         (pending(store) is not None and not pending(store).task.done())):
        await asyncio.sleep(0.1)
    if not current():
        return
    caption = ""
    try:
        for _ in range(2):
            plan = RoundSnapshot.capture(store)
            if plan is None:
                break
            options = dict(plan=plan, enabled=tuple(app.learning_preferences()["enabled"]),
                         serve=serve, inputs=home_inputs(app))
            checks = getattr(store, "_pending_input_checks", None)
            if checks:
                options["input_checks"] = checks[0], checks[1].copy()
            value, checks = await run_in_background(app.repo, store, _practice_header_worker, options)
            if not current():
                return
            if plan.current(store) and options["enabled"] == tuple(app.learning_preferences()["enabled"]):
                if checks:
                    store._pending_input_checks = checks
                caption = practice_progress_text(value)
                break
    except Exception:
        # The final question may require a route-specific unqueued preview.
        if not current():
            return
        caption = practice_progress_subtitle(app)
    if current():
        from .native_ui import refresh
        app.subtitle_label.text = caption or ""
        refresh(app)


def _header_filter(app):
    """A deferred render may occur after the dispatch filter context has closed."""
    from .arrangement.services.review_filter import serving_filter
    from .domain import _utc
    from .study_path_runtime import StudyPathRuntimeMixin

    active = serving_filter(app.store)
    if active is not None:
        return active
    return StudyPathRuntimeMixin.study_arrangement(app).review_filter.current(_utc(None))


def course_progress_subtitle(app):
    """Do not hold the next Android card behind the full queue recount."""
    from .study_goal import current, opening_totals
    goal = current(getattr(app, "store", None))
    if goal is not None:
        return goal.caption()
    # During a refill the next denominator is not known until the first
    # question opens. Don't let a deferred header reset the previous tally.
    prior, _ = opening_totals(getattr(app, "store", None))
    if prior:
        return f"本轮已完成 {prior} 项"
    if (getattr(app, "_native_ui", None) is not None and getattr(app, "_background_assembly", False)
            and getattr(app.store, "practice_lane", "main") == "main"):
        import asyncio
        from .practice_round import sealed
        from .material_qualification import bound_resources
        if sealed(app.store) and bound_resources(app.store)[1] is None and not app.store.in_transaction:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                previous = getattr(app, "_practice_header_task", None)
                if previous is not None and not previous.done():
                    previous.cancel()
                app._practice_header_task = loop.create_task(_load_practice_header(
                    app, app._page_token + 1, app.store, _header_filter(app)))
                return "正在统计本轮进度…"
    return practice_progress_subtitle(app)


def practice_progress_subtitle(app, *, main_lane_only: bool = False) -> str | None:
    """Compact header subtitle for active practice screens, using the home page's counts.

    Returns e.g. ``"可答剩 24 题 · 可初学 3 项"`` (matching Home's ``现在可答`` / ``可开始初学``),
    or ``"待到期 15 题"`` when nothing is currently due (e.g. during extra practice), or ``None``
    when no counts apply or a database read fails.
    """
    if main_lane_only and getattr(getattr(app, "store", None), "practice_lane", "main") != "main":
        return None
    from .home_counts import HomeCounts, practice_progress_text
    from .new_dispatch import study_path_available

    if study_path_available(app) and callable(getattr(app, "_queue_kinds", None)):
        try:
            summary = home_service(
                app,
                queue_kinds=lambda pending: app._queue_kinds(pending),
            ).practice_counts(home_inputs(app))
        except Exception:  # noqa: BLE001 - never block rendering a practice page on a busy DB
            return None
        return practice_progress_text(summary) or None

    learning = getattr(app, "learning_store", None)
    prefs = getattr(app, "learning_preferences", None)
    if learning is None or not callable(prefs):
        return None
    try:
        from contextlib import nullcontext
        projection = learning.action_read()
        with (nullcontext(projection) if projection is not None else learning.read_operation()) as read:
            counts = learning.counts(prefs()["enabled"], projection=read)
        summary = HomeCounts(
            ready_total=int(counts.get("ready", 0)),
            course_due=int(counts.get("ready", 0)),
            waiting=int(counts.get("waiting", 0)),
            instruction=int(counts.get("instruction", 0)),
        )
    except Exception:  # noqa: BLE001 - never block rendering a practice page on a busy DB
        return None
    return practice_progress_text(summary) or None


_CLEAR_FOCUS = object()


def apply_instant_arrangement(app, redraw, *, mode=_CLEAR_FOCUS):
    """Persist a direction or clear focus. A round restart can fail after commit."""
    from .study_path_runtime import StudyPathRuntimeMixin

    choosing = mode is not _CLEAR_FOCUS
    label = "学习方向" if choosing else "学习重点"
    saved = "学习方向已保存" if choosing else "学习重点已取消"
    try:
        arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    except Exception:
        app.alert(f"暂时无法读取{label}，请稍后重试。")
        return
    complete = True
    try:
        if choosing:
            arrangement.choose_orientation(mode)
        else:
            arrangement.focus.clear()
    except Exception:
        complete = False
        try:
            persisted = (arrangement.preferences.chosen_orientation() == mode if choosing
                         else arrangement.focus.focus().is_default)
        except Exception:
            app.alert(f"无法确认{label}是否已保存，请重新打开页面核对。")
            return
        if not persisted:
            app.alert("学习方向未保存，请重试。" if choosing else "学习重点未取消，请重试。")
            return
    try:
        result = redraw(complete)
    except Exception:
        problem = "页面未能刷新" if complete else "练习安排和页面均未能刷新"
        app.alert(f"{saved}，但{problem}，请重新打开页面核对。")
        return
    if not complete:
        app.alert(f"{saved}，但练习安排未能刷新，请重新打开学习页。")
    return result


def run_action(app, action: HomeAction, widget=None, *, open_word_drill: Callable[[], object]):
    """Do what a home control carries, as the home did before the move.

    The values are the action's, that is the refresh's that drew the control
    (the current route then, the section, the section facts); the app's methods are
    looked up when pressed. ``widget``: the pressed control, handed to the
    methods that took it before. No page check is added: only the word drill
    checks the page (open_home_word_drill), as before.
    """
    kind = action.kind
    if kind is HomeActionKind.PRIMARY:
        from .study_path_runtime import StudyPathRuntimeMixin
        then = action.then

        def add_next(identity, route_id=None):
            # A section prompt inside the focus scope names its own route (SectionNote.route_id).
            return StudyPathRuntimeMixin._add_section_note(app, [identity], route_id or action.route_id)
        return StudyPathRuntimeMixin.press_home_primary(
            app, widget, lambda pressed: run_action(app, then, pressed, open_word_drill=open_word_drill),
            route=action.route, route_id=action.route_id, no_new_content=action.no_new_content,
            add_next=add_next, backlog=action.backlog)
    if kind is HomeActionKind.CONTINUE:
        return app.continue_study_path(widget)
    if kind is HomeActionKind.ADD_SECTIONS:
        if action.section_note:
            from .study_path_runtime import StudyPathRuntimeMixin
            return StudyPathRuntimeMixin._add_section_note(app, [action.section_id], action.route_id)
        return app._add_study_sections([action.section_id], **route_kwargs(action.route_id))
    if kind is HomeActionKind.PREVIEW_RECOMMENDATION:
        expected = {"expected_recommendation": action.recommendation} if action.recommendation is not None else {}
        return app.show_study_path_add(widget, recommendation_id=action.recommendation_id,
                                       **route_kwargs(action.route_id), **expected)
    if kind is HomeActionKind.ROUTE_PAGE:
        return app.show_study_path(widget)
    if kind is HomeActionKind.OTHER_ROUTE:
        return app.show_study_path(route_id=action.route_id)
    if kind is HomeActionKind.ADD_CONTENT:
        return app.show_study_path_add(widget)
    if kind is HomeActionKind.LIBRARIES:
        return app.show_content_libraries(widget)
    if kind is HomeActionKind.WORD_DRILL:
        return open_word_drill()
    if kind is HomeActionKind.ORIENTATION:
        return app.show_study_orientation()
    if kind is HomeActionKind.CANCEL_FOCUS:
        # 取消重点: the focus service clears the focus (one rearrangement), then the home refreshes.
        return apply_instant_arrangement(app, lambda _: app.refresh_home_actions())
    if kind is HomeActionKind.EXTRA:
        # 加练…: the page 加练 with its parts.
        from .extra_practice_runtime import open_extra
        return open_extra(app)
    if kind is HomeActionKind.CHOOSE_ORIENTATION:
        # The never-chosen card: store the choice at once, one re-arrangement, then the home.
        from .arrangement.model import Orientation
        return apply_instant_arrangement(app, lambda _: app.refresh_home_actions(),
                                         mode=Orientation(action.orientation))
    raise ValueError(f"Unknown home action: {kind}")


def _missing(name: str) -> Callable[..., Any]:
    def ask(*args):
        raise LookupError(f"The home service was built without {name}")
    return ask
