"""One continue action routes to the existing kana and course queues."""
from dataclasses import dataclass
from datetime import datetime

from .navigation import page_view
from .study_path import StudyPathService


_UNREAD = object()
# The offers of a wait or end page inside 继续学习 (继续已加入的学习, the next section) read what its dispatch read:
# the read operation still open (counts, course reads) and the route overview of that operation
# (route_overview); False reads them again as before (the reference reading the equivalence tests compare with).
SHARED_OFFER_READS = True
# A continue wait page that outlives this offers retry.
CONTINUE_WAIT_SECONDS = 20
RECOMPUTE_QUEUE_TEXT = "重新计算今日队列"
RECOMPUTED_NOTICE = "已按当前进度重新计算；原题、草稿和复习时间不变。"
# When due reviews or an open question come
# before the newly added section, the first page reached says so once.
ENROLL_NOTICE = "已加入「{title}」（{count} 项）。先完成当前到期复习，新课会接着开始。"
ENROLL_REVIEW_PAGES = frozenset({"question", "word_question", "ink_question", "feedback",
                                 "learning_question", "learning_feedback"})


def skipped_teaching_ids(app):
    """Course items the learner chose to pass over this run (see learning_ui)."""
    return frozenset(getattr(app, "_guide_skipped_ids", None) or ())


def show_continue_wait(app, page, loop, *, refreshing=False):
    """The short "正在准备题目…" page; after CONTINUE_WAIT_SECONDS it offers retry.

    The page itself (and so a late worker result) stays valid; only controls
    are added. Returns False when the page could not be shown.
    """
    from .continue_runtime import continue_state
    from .next_step.ui.wait_pages import build_continue_wait_page, populate_continue_wait_overdue

    children, late = build_continue_wait_page(on_home=app.leave_learning, refreshing=refreshing)
    app.screen(page, "继续学习", *children)
    if app.page != page:
        return False
    token = app._page_token
    # Which page is the wait page (the enrollment notice waits over it).
    continue_state(app).wait_view = (page, token)

    def overdue():
        if getattr(app, "page", None) != page or app._page_token != token or late.children:
            return
        from functools import partial
        retry = partial(app.continue_study_path, _refresh_queue=True) if refreshing else app.continue_study_path
        populate_continue_wait_overdue(late, on_retry=retry)
        from .native_answer_ui import refresh
        refresh(app)
    cancel_continue_wait(app)
    try:
        continue_state(app).wait_timer = loop.call_later(CONTINUE_WAIT_SECONDS, overdue)
    except (AttributeError, RuntimeError):
        continue_state(app).wait_timer = None
    return True


def enrollment_notice(result, identities):
    """One-shot notice for an add_sections result; None when nothing new was added.

    Only presentation: the text, and the content ids of the added sections
    (with their newly enrolled prerequisites), so a page that already shows
    the new lesson does not get the notice.
    """
    if not isinstance(result, dict) or not result.get("added_sections"):
        return None
    added = set(result["added_sections"])
    sections = [s for s in result.get("sections") or () if isinstance(s, dict) and s.get("id") in added]
    if not sections:
        return None
    requested = set(identities)
    titles = [s.get("title") for s in sections if s.get("id") in requested] or [s.get("title") for s in sections]
    entries = [e for s in sections for e in s.get("entries") or ()]
    new_ids = {e.get("content_id") for e in entries} | set(result.get("added_learning") or ())
    return {"text": ENROLL_NOTICE.format(title="、".join(t for t in titles if t), count=len(entries)),
            "new_ids": frozenset(new_ids), "anchor": None}


def take_enrollment_notice(app):
    """The armed notice for this continue action (cleared either way).

    A notice armed by the add itself has no anchor; one carried over a
    continue wait page is valid only while that same wait page is current.
    """
    from .continue_runtime import continue_state
    state = continue_state(app)
    notice, state.notice = state.notice, None
    if not notice:
        return None
    anchor = notice.get("anchor")
    if anchor is not None and anchor != (getattr(app, "page", None), getattr(app, "_page_token", None)):
        return None
    return notice


def _landed_content_id(app, page):
    if page in {"learning_question", "learning_feedback"}:
        from .course_answer_runtime import answer_session
        question = answer_session(app).question
        return question.get("content_id") if isinstance(question, dict) else None
    return getattr(getattr(app, "question", None), "content_id", None)


def place_enrollment_notice(app, notice):
    """Show the notice on the review page this continue reached.

    A continue wait page (show_continue_wait) keeps it for the resumed
    action; the new lesson's own pages (or any other page) drop it: the
    lesson starts right away.
    """
    if not notice:
        return
    from .continue_runtime import continue_state
    page = getattr(app, "page", None)
    view = (page, getattr(app, "_page_token", None))
    if continue_state(app).wait_view == view:
        continue_state(app).notice = {**notice, "anchor": view}
        return
    if page not in ENROLL_REVIEW_PAGES or _landed_content_id(app, page) in notice["new_ids"]:
        return
    slot = getattr(app, "content_slot", None)
    children = list(getattr(slot, "children", None) or ())
    if not children:
        return
    body = getattr(children[0], "content", None) or children[0]
    from .next_step.ui.wait_pages import enrollment_notice_label

    label = enrollment_notice_label(notice["text"])
    if callable(getattr(body, "insert", None)):
        body.insert(0, label)
    else:
        rest = list(body.children)
        body.clear()
        body.add(label, *rest)


def cancel_continue_wait(app):
    from .continue_runtime import continue_state
    state = continue_state(app)
    timer, state.wait_timer = state.wait_timer, None
    if timer is not None:
        try:
            timer.cancel()
        except (AttributeError, RuntimeError):
            pass


def show_continue_error(app, error, *, title=None):
    """Actionable page instead of a stuck wait page; the caller records the error."""
    from .next_step.ui.wait_pages import build_continue_error_page

    cancel_continue_wait(app)
    reason = (str(error).strip().splitlines() or [""])[0][:80] or type(error).__name__
    feedback = getattr(app, "begin_page_feedback", None)
    children = build_continue_error_page(
        reason,
        title=title,
        on_retry=app.continue_study_path,
        on_home=app.leave_learning,
        on_feedback=feedback if callable(feedback) else None,
    )
    app.screen("learning_wait", "无法准备下一题", *children)
    try:
        error._continue_error_shown = True
    except AttributeError:
        pass


def _course_title(app, before):
    """Title of the course item this continue action reached, when known."""
    from . import course_teaching_runtime as teaching
    for name, value in (("item", teaching.item(app)), ("head", teaching.head(app))):
        if value is None or value is before.get(name):
            continue
        content = value.get("content", value) if isinstance(value, dict) else None
        if isinstance(content, dict) and isinstance(content.get("title"), str):
            return content["title"]
    return None


def routes_service_key(value):
    """The part of study_routes_v1 a StudyPathService is built from.

    Personal route specs and enabled flags change the RouteSet, so they
    rebuild the service; active_route and added_sections are read live and
    leave the (costly) core tree in place.
    """
    import json
    rows = value.get("routes") if isinstance(value, dict) else None
    if not isinstance(rows, dict):
        return ()
    return tuple(sorted(
        (str(rid), row.get("enabled") if isinstance(row, dict) else None,
         json.dumps(row.get("spec"), ensure_ascii=False, sort_keys=True, default=str)
         if isinstance(row, dict) and "spec" in row else None)
        for rid, row in rows.items()))


def registry_service_key(registry):
    """The part of the library registry a StudyPathService is built from.

    The service filters library routes and catalogue items by the registry
    it saw at construction; disabling a library that no learned content
    belongs to leaves the unavailable ids unchanged, so enabled/state are
    keyed explicitly. None (no registry written yet) is.
    """
    rows = registry.get("libraries") if isinstance(registry, dict) else None
    if not isinstance(rows, (list, tuple)):
        return ()
    return tuple(sorted((str(row.get("library_id")), bool(row.get("enabled")), str(row.get("state")))
                        for row in rows if isinstance(row, dict)))


async def read_line_readiness(source, overview=None) -> bool:
    """The readiness of the lessons of each line's next section on the current route (``overview``: that
    route's, read here when None), read on a worker thread when this process has not read it yet
    (StudyPathService.line_readiness_job); True when something was read. Any failure leaves the readiness
    hint out (the add page and the home are drawn as without it)."""
    import asyncio
    from .study_lines import readiness_ids
    service = None
    try:
        service = source() if callable(source) else source
        if overview is None:
            overview = current_route_next(service)[0]
        make = getattr(service, "line_readiness_job", None)
        job = make(readiness_ids(overview)) if callable(make) else None
        if job is None:
            return False
        return bool(await asyncio.to_thread(job))
    except Exception as error:  # noqa: BLE001 - an optional hint: the pages stay as without it
        mix = getattr(service, "route_mix", None)
        if mix is not None:
            mix.last_error = type(error).__name__   # as the plan's warm-up keeps it
        return False


def current_route_next(service):
    """Positional _path_next_controls arguments for the current route.

    (overview,) for the core route, exactly the pre-route call; otherwise
    (that route's overview, route_id).
    """
    from .study_path_display import active_route, route_key
    current = active_route(service)
    if route_key(current) is None:
        return (route_overview(service),)
    return (route_overview(service, current), current)


def route_overview(service, route_id=None):
    """service.overview(route_id=route_id) as the running action reads it: once per its read operation (the
    same service, nothing written since), shared read-only (shared_tables); without an open read operation,
    or with SHARED_OFFER_READS off, a read of its own as before."""
    learning = getattr(service, "learning", None)
    reader = getattr(learning, "action_read", None)
    read = reader() if SHARED_OFFER_READS and callable(reader) else None
    route = {} if route_id is None else {"route_id": route_id}
    if read is None:
        return service.overview(**route)
    from .shared_tables import share
    kept_service, value = read.kept(("route_overview", id(service), route_id),
                                    lambda: (service, share(service.overview(**route))))
    return value if kept_service is service else service.overview(**route)


@dataclass(frozen=True)
class PreparedKana:
    """Proof that continue already reconciled and prepared the stored main queue.

    Lifetime: the rest of one synchronous continue action. resume_practice and
    show_question reuse ``prepared`` instead of reconciling/preparing again only
    while the database revision, practice-round plan, lane, session and queue
    kinds are all unchanged; any write or setting change makes them redo the
    original work. It grants no write or grading permission.
    """
    session_id: str
    prepared: dict
    kinds: tuple
    revision: tuple
    plan: tuple

    @staticmethod
    def _plan(store):
        from .practice_round import course_order_token, finished, promoted, sealed
        # promoted: a promotion reorders the kana lane too.
        return (course_order_token(store), sealed(store), finished(store), promoted(store))

    @classmethod
    def capture(cls, store, prepared, kinds):
        return cls(prepared["session_id"], prepared, tuple(kinds), store.read_revision(), cls._plan(store))

    def current(self, store, session_id, kinds) -> bool:
        return (getattr(store, "practice_lane", "main") == "main" and not store.in_transaction
                and session_id == self.session_id and tuple(kinds) == self.kinds
                and store.read_revision() == self.revision and self._plan(store) == self.plan)


def _initial_path_in_worker(content, progress):
    """Prepare the same read-only route handover used when replacing a service."""
    from types import SimpleNamespace
    from .learning_store import LearningStore
    from .material_qualification import bind_resources
    bind_resources(progress, repo=content)
    reader = SimpleNamespace(store=progress, repo=content, learning_store=LearningStore.reader(progress))
    seed = StudyPathRuntimeMixin.study_path_service(reader)
    # No database, live registry, or catalogue callbacks cross threads.
    # Only a marker for whether the previous tree included library routes
    # is needed by the handover. The UI constructor binds its own resources.
    seed.repo = seed.store = seed.learning = None
    seed._route_catalogue = seed._route_registry = None
    if seed.library_of is not None:
        seed.library_of = True
    return seed


async def prepare_initial_path(app, active):
    """Warm the route before the first home filter resolves its node scopes."""
    from .learning_store import LearningStore
    from .practice_worker import run_in_background
    if (not getattr(app, "_background_assembly", False) or getattr(app, "_native_ui", None) is None
            or getattr(app, "_study_path_service_value", None) is not None
            or getattr(app.store, "content_catalogue", None) is not None or app.store.in_transaction
            or getattr(app.learning_store.availability, "__func__", None) is not LearningStore.availability):
        return
    store, repo, revision = app.store, app.repo, app.store.read_revision()
    try:
        seed = await run_in_background(repo, store, _initial_path_in_worker, {})
    except Exception as exc:
        from .diagnostic_events import record_error
        record_error("initial_route", "read", exc)
        return
    if (active() and app.store is store and app.repo is repo and not store.in_transaction
            and store.read_revision() == revision and getattr(app, "_study_path_service_value", None) is None):
        seed.repo = repo
        app._initial_path_seed = seed
        try:
            app.study_path_service()
        finally:
            app._initial_path_seed = None


def course_current_in_worker(content, progress, *, snapshot, enabled_kinds, now, fair_new=True):
    """Worker half of a sealed-round continue: course candidate filtering and order.

    Runs on practice_worker.run_in_background's own connections. The frozen
    round order arrives as a practice_round.RoundSnapshot (pure data) and is
    installed on this worker connection only; LearningStore.reader never
    writes. Returns the current() result for the UI thread to seed.
    """
    from .learning_store import LearningStore
    from .material_qualification import bind_resources
    bind_resources(progress, repo=content)
    snapshot.install(progress)
    learning = LearningStore.reader(progress)
    moment = datetime.fromisoformat(now)
    with learning.read_operation(now=moment) as read:
        value = learning.current(enabled_kinds, now=moment, fair_new=fair_new, projection=read)
    progress._build_cancel_check()
    return value


@dataclass(frozen=True)
class CourseCurrentResume:
    """UI-thread state of one sealed-round continue waiting for its worker.

    Lifetime: until the worker returns. ``value`` is used only after the
    BackgroundTicket (page, page token, UI revision) and the RoundSnapshot
    both still hold; any mismatch makes continue recompute inline.
    """
    ticket: object
    snapshot: object
    pending: object
    now: datetime
    prepared_kana: object
    enabled_kinds: tuple
    value: object = _UNREAD


class StudyPathRuntimeMixin:
    def study_path_can_continue(self):
        """Whether 继续学习 can reach anything now; the route page and the end pages ask (the
        home service answers, home_runtime builds it). KanaMemory._queue_kinds is the App's, as before."""
        from .app import KanaMemory
        from .home_runtime import home_inputs, home_service
        service = home_service(self, queue_kinds=lambda pending: KanaMemory._queue_kinds(self, pending))
        # Asked from a wait or end page inside 继续学习: the counts and course reads of its dispatch (the read
        # operation still open), under the review filter it serves with; elsewhere a read of its own.
        return service.can_continue(home_inputs(self), in_action=SHARED_OFFER_READS)

    def study_path_service(self):
        # Learner IDs, not the number of rows, detect restored/custom courses.
        store = self.store
        # A registry change (library disabled/enabled) rebuilds the route too,
        # as does a route enable/disable or personal route change.
        from .study_routes import ROUTES_SETTING
        from .route_mix.service import main_route_mix
        from .learning_questions import stored_enabled_kinds
        from .learning_store import LearningStore
        from .learning_ui import LEARNING_PREFS
        previous = getattr(self, "_study_path_service_value", None)
        if previous is None:
            previous = getattr(self, "_initial_path_seed", None)
        # the main route mix of this data directory, kept by the service it
        # replaces; a newly saved plan raises its generation, so the next call builds the mixed tree. Its
        # floor follows the kinds the learner has switched on, read here (plain data for route_mix) only
        # when a new mix is made: a switch changed later applies from the plan the next start-up computes
        # (the stored plan stays in use until then).
        mix = main_route_mix(previous, getattr(store, "data_dir", None),
                             lambda: stored_enabled_kinds(store.get_setting(LEARNING_PREFS, {})))
        generation = getattr(mix, "generation", 0)
        availability = self.learning_store.availability
        default_availability = (getattr(availability, "__func__", None) is LearningStore.availability
                                and getattr(store, "content_catalogue", None) is None)
        revision = (store, store.read_revision(), generation) if default_availability and not store.in_transaction else None
        if previous is not None and revision is not None and getattr(self, "_study_path_read_revision", None) == revision:
            return previous
        ids = store.queries.course_ids()
        view = availability()
        key = (id(self.store), ids, view.unavailable_ids, registry_service_key(getattr(view, "registry", None)),
               routes_service_key(self.store.get_setting(ROUTES_SETTING, None)), generation)
        if getattr(self, "_study_path_service_key", None) != key:
            # The replaced service hands over its core route tree when the catalogue it was built from is unchanged.
            self._study_path_service_value = StudyPathService(
                self.repo, self.store, self.learning_store, previous=previous, route_mix=mix, availability=view)
            self._study_path_service_key = key
        self._study_path_read_revision = revision
        return self._study_path_service_value

    def _warm_up_allowed(self) -> bool:
        """The start-up warm-up's guard: only the started app (_background_assembly), not fixtures or tools,
        never while a backup runs or the app closes, and only with a path service accessor."""
        from . import backup_runtime as _backup_rt

        return not (not getattr(self, "_background_assembly", False) or _backup_rt.is_closing(self)
                    or _backup_rt.is_busy(self) or not callable(getattr(self, "study_path_service", None)))

    async def prepare_line_readiness(self, overview=None):
        """Startup warm-up, first step: the readiness of each line's next section on the current route (the
        two-line view: the add page's hint, the suggestion of the section note; memory only), read on a worker
        thread before the slower warm-up steps, so the add page opened right after the start has it. Home is
        redrawn only when the drawn home shows something the read changes (warm_up_refresh). True when
        something was read. ``overview``: the overview a home refresh drew (home_line_readiness); without it
        the current route's, read here, after a read a home refresh started has ended (one at a time)."""
        if not StudyPathRuntimeMixin._warm_up_allowed(self):
            return False
        from .home_runtime import line_readiness_running
        running = line_readiness_running(self) if overview is None else None
        if running is not None:
            import asyncio
            await asyncio.wait({running})
        read = await read_line_readiness(self.study_path_service, overview)
        if read:
            await StudyPathRuntimeMixin.warm_up_refresh(self, plan_saved=False)
        return read

    def home_line_readiness(self, drawn):
        """The two-line view: a home refresh that drew its lines (``drawn``: the overview's drawn_lines)
        while the path service lacks their readiness (after a restore, or when added sections moved a line's
        next section on) starts that read on a worker as the warm-up does (prepare_line_readiness, its
        redraw rule lines_changed through the loop, the page-token check); at most one such read runs at a
        time and the home never waits for it. True when one was started. Nothing is started when nothing is
        missing, outside the started app (the warm-up's guard) or without a running loop
        (home_runtime.start_line_readiness)."""
        if drawn is None or not StudyPathRuntimeMixin._warm_up_allowed(self):
            return False
        from .home_runtime import start_line_readiness
        return start_line_readiness(
            self, drawn, lambda path: StudyPathRuntimeMixin.prepare_line_readiness(self, overview=path))

    async def prepare_main_route_mix(self):
        """Startup warm-up, last step: the main route mix plan of the current
        derivation tree on a worker thread when it has none (route_mix.service); home is refreshed once
        when one was saved. Only the started app (_background_assembly) runs it, not fixtures or tools, and
        never while a backup runs or the app closes; a failure, getting the service included, returns False."""
        if not StudyPathRuntimeMixin._warm_up_allowed(self):
            return False
        import asyncio
        from .route_mix.service import prepare_in_background
        try:
            service = self.study_path_service()
            await asyncio.to_thread(service.persist_derivation_cache)
        except Exception:  # noqa: BLE001 - optional derived cache write never blocks warm-up
            pass
        saved = await prepare_in_background(self.study_path_service)
        # The two-line view: the readiness of each line's next section (read at the start of the warm-up;
        # here only what a new plan's next sections still lack).
        read = await read_line_readiness(self.study_path_service)
        if saved or read:
            await StudyPathRuntimeMixin.warm_up_refresh(self, plan_saved=saved)
        return saved

    async def warm_up_refresh(self, *, plan_saved):
        """Redraw home after a warm-up step when it changes what home shows: a saved route mix plan (the
        route order) always; a readiness read only when the drawn home's lines or the suggestion would be
        drawn differently (HomeOverviewService.lines_changed on the drawing's HomeShowing.lines; a drawing
        without them is redrawn). Like the home timer, the redraw runs as its own event-loop callback, after
        any tap already waiting, and only if home is still the same showing (page and page token)."""
        from . import backup_runtime as _backup_rt

        if self.page != "home" or _backup_rt.is_closing(self):
            return False
        if not plan_saved:
            drawn = getattr(getattr(self, "_study_home", None), "lines", None)
            if drawn is not None:
                from .home.service import HomeOverviewService
                try:
                    if not HomeOverviewService.lines_changed(self.study_path_service(), drawn):
                        return False
                except Exception:  # noqa: BLE001 - the comparison is only a saving: redraw as without it
                    pass
        import asyncio
        token = getattr(self, "_page_token", None)

        def current():
            return (self.page == "home" and getattr(self, "_page_token", None) == token
                    and not _backup_rt.is_closing(self) and not _backup_rt.is_busy(self))

        if (getattr(getattr(self, "_native_ui", None), "host", None) is not None
                and not getattr(getattr(self, "_study_home", None), "loading_course_overview", False)):
            from .home_runtime import _native_overview
            await asyncio.sleep(0.008)
            if not current():
                return False
            prepared = await _native_overview(self, current)
            if prepared is not None and current():
                self.refresh_study_home(prepared=prepared)
                return True

        def redraw():
            if current():
                self.refresh_home_actions()
        asyncio.get_running_loop().call_soon(redraw)
        await asyncio.sleep(0)   # the callback runs on the next loop turn, before this step goes on
        return True

    def cancel_main_route_mix(self):
        """App exit (on_exit): a running main route mix computation stops and saves nothing."""
        mix = getattr(getattr(self, "_study_path_service_value", None), "route_mix", None)
        if mix is not None:
            mix.cancel()

    def study_arrangement(self):
        """Preferences, study clock and share dispatcher of the current store.

        Created on first use and replaced when the store object is replaced,
        like study_path_service: the clock keeps memory of one connection.
        The focus scope catalogue reaches the routes through this app's
        study_path_service (asked only when a route or node scope is resolved).
        """
        from .arrangement.assembly import StoreArrangement
        from .extra_practice_runtime import extra_inputs
        current = getattr(self, "_study_arrangement_value", None)
        if current is None or not current.serves(self.store):
            current = self._study_arrangement_value = StoreArrangement.for_store(
                self.store, routes=lambda: self.study_path_service(), repository=lambda: self.repo,
                **extra_inputs(self))
        return current

    def _focus_scope(self):
        """The focus scope's content for this dispatch, None without one: one settings read.

        The scope acts through "继续学习":
        the single-lane entries (课程学习, a kana practice opened by itself) keep
        their own order, as for 课程学习; so a kana practice resumed
        directly while a round is still being collected may freeze that round's
        kana order without the scope (known, accepted).
        """
        return StudyPathRuntimeMixin.study_arrangement(self).scope_contents()

    def refresh_study_home(self, *, reuse=None, prepared=None):
        """Redraw the home page in place: show_home, Back, the startup check, 取消重点, the timer.

        The home service reads and computes everything first (home_runtime
        builds it for the stores of now); only then does the page clear and
        draw the two slots and the stats label (a read that fails leaves
        the drawn home as it was). The showing keeps the moment it drew, and
        the timer is armed exactly as before: only while home is shown, with
        the current page token. The App's own methods (the queue kinds, the
        word-drill count and entry, the timer) are called on its class, as
        before the move.
        """
        from .app import KanaMemory
        from .home.ui.home_page import draw_home
        from .home_runtime import home_drawing_current, home_drawing_key, home_inputs, home_service, record_drawing, run_action
        showing = self._study_home
        if prepared is not None:
            home, inputs, drawing, model = prepared
            current = False
        else:
            home = home_service(self, queue_kinds=lambda pending: KanaMemory._queue_kinds(self, pending),
                                word_count=lambda pending: KanaMemory._word_drill_remaining(self, pending))
            inputs = home_inputs(self, native_overview=getattr(self, "_native_ui", None) is not None)
            current = inputs.native_overview and home_drawing_current(self, reuse)
            drawing = home_drawing_key(self) if inputs.native_overview and not current else None
            model = reuse.native_model if current else home.overview(inputs)

        def on_action(action, widget=None):
            return run_action(self, action, widget, open_word_drill=lambda: KanaMemory.open_home_word_drill(self))
        def draw_widgets():
            draw_home(model, action_slot=showing.action_slot, secondary_slot=showing.secondary_slot,
                      stats_label=showing.stats_label, on_action=on_action)
        # The native shell consumes the model directly. Keep only the newest
        # fallback builder, including when returning from a feedback overlay.
        if inputs.native_overview and getattr(getattr(self, "_native_ui", None), "host", None) is not None:
            showing.draw_compat = draw_widgets
        else:
            draw_widgets()
        if current:
            showing.next_change_at, showing.day_ends_at, showing.lines = reuse.next_change_at, reuse.day_ends_at, reuse.lines
            showing.drawing_key, showing.drawn_at = reuse.drawing_key, reuse.drawn_at
        else:
            next_change = min((when for when in (model.next_change_at, getattr(home, "course_forecast_expires", None))
                               if when is not None), default=None)
            record_drawing(self, showing, next_change)
            showing.lines = getattr(home, "drawn_lines", None)
        if inputs.native_overview:
            from . import native_ui, retention_runtime
            showing.native_checks = retention_runtime.service(self).home_check_shortcuts()
            showing.native_model = model
            if drawing is not None:
                current_key, _ = home_drawing_key(self)
                showing.drawing_key = drawing[0] if drawing[0] == current_key else None
                showing.drawn_at = drawing[1]
            from .home_runtime import remember_home
            remember_home(self.store, showing)
            if getattr(self, "page", None) == "home":
                native_ui.request_refresh(self)
        StudyPathRuntimeMixin.home_line_readiness(self, showing.lines)
        KanaMemory._arm_home_review_refresh(self)

    def _add_section_note(self, identities, route_id=None, *, start_learning=True):
        """Recheck a displayed section offer on the current store just before enrollment."""
        from .study_path_display import route_kwargs
        from .study_routes import CORE_ROUTE_ID
        presenter = StudyPathRuntimeMixin.study_arrangement(self).presenter
        if len(identities) != 1 or not presenter.section_note_allowed(route_id or CORE_ROUTE_ID, identities[0]):
            self.alert("这节课已不符合当前学习范围，请回到今日重新选择。")
            return
        options = {} if start_learning else {"start_learning": False}
        return self._add_study_sections(identities, **route_kwargs(route_id), **options)

    def press_home_primary(self, widget, action, *, route, no_new_content, add_next, backlog=False,
                           route_id=None):
        """The home page's primary button: the arrangement's two first-time questions, then ``action``.

        Only this button asks them (continue_study_path and the other entry
        points do not): a fresh install first sees the orientation screen,
 which goes on to ``action`` after 确定; under breadth
        the first press of this launch with nothing new to start shows the
        section prompt once. The presenter decides; this only navigates.
        ``add_next(section_id, route_id)``: the prompt's section may lie in the
        focus scope's route (SectionNote.route_id). ``backlog``: the pressed home drew its review backlog hint
        (先复习); then the prompt is not shown and not counted as shown, so a later press of this start
        without the backlog still gets it.
        """
        presenter = StudyPathRuntimeMixin.study_arrangement(self).presenter
        if presenter.orientation_due():
            presenter.showed_orientation()
            return self.show_study_orientation(then=lambda: action(widget))
        note = None if backlog else presenter.continue_prompt(
            route, no_new_content=no_new_content, route_id=route_id)
        if note is not None:
            presenter.prompted_continue()
            return self.show_section_prompt(note=note, on_add_and_start=lambda: add_next(note.section_id, note.route_id),
                                            on_review_first=lambda: action(widget))
        return action(widget)

    @page_view()
    def show_section_prompt(self, widget=None, *, note, on_add_and_start, on_review_first, **kwargs):
        """the once-per-launch prompt before the first "继续学习" (page: arrangement/ui/section_note)."""
        from .arrangement.ui.section_note import section_prompt
        from .native_study_pages import StudyPage, caption, native_args, section

        def native():
            model = StudyPage()
            return model.page([section(note.title, caption(note.text), *([caption(note.reason)] if note.reason else []),
                                      model.button("prompt.review", note.review_first, on_review_first))],
                              dock=[model.button("prompt.join", note.add_and_start, on_add_and_start, style="primary")])
        self.screen("study_section_prompt", "继续学习",
                    *section_prompt(note, on_add_and_start=on_add_and_start, on_review_first=on_review_first),
                    **native_args(native))

    def progress_rows(self, model=None):
        """The records page's "时间与进度" block."""
        from .arrangement.ui.progress_block import progress_block
        return progress_block(model if model is not None else StudyPathRuntimeMixin.read_progress_model(self))

    def read_progress_model(self):
        from dataclasses import replace
        from .arrangement.model import RouteFacts
        from .home_runtime import home_service
        from .study_path_display import active_route, route_kwargs
        service = self.study_path_service()
        overview = service.overview(**route_kwargs(active_route(service)))
        facts = RouteFacts.from_overview(overview)
        model = StudyPathRuntimeMixin.study_arrangement(self).presenter.progress_model(
            facts, backlog=home_service(self).course_backlog())
        return replace(model, route_added=overview.get("required_added_sections", 0),
                       route_partial=overview.get("required_partial_sections", 0))

    def recompute_study_queue(self, widget=None, **kwargs):
        """Drop only this run's frozen main-lane order and rebuild the view.

        This is the same explicit scheduling request as adding a batch:
        practice_round.restart forgets in-memory order and priorities. Stored
        questions, drafts, feedback, due times and FSRS state are untouched;
        the next continue re-captures order from current long-term state.
        """
        from . import study_path_view_runtime as _view_rt
        # Offered on the route page (an
        # internal action off the home page). The lane is named explicitly,
        # so a word-drill plan is never replaced from here.
        if getattr(self, "page", None) != "study_path":
            return
        _view_rt.service(self).restart_main_round()
        _view_rt.mark_queue_recomputed(self)
        self.show_study_path()

    def record_course_due(self):
        """Course questions due now for the records page: queued plus not yet
        queued, long-term (a running planned round does not limit it); the home
        service counts them."""
        from .home_runtime import home_service
        return home_service(self).course_due()

    def study_queue_controls(self):
        """Route-page controls of recompute_study_queue: the button while a
        planned round runs, and the one-shot notice after a recompute."""
        from . import study_path_view_runtime as _view_rt
        from .study_path_views.model import QueueRecomputeModel
        from .study_path_views.ui.pages import build_queue_recompute_controls

        model = QueueRecomputeModel(
            show_recompute_button=_view_rt.service(self).planned_round_running(lane="main"),
            show_recomputed_notice=_view_rt.consume_queue_recomputed(self),
        )
        return build_queue_recompute_controls(model, on_recompute=self.recompute_study_queue)

    @page_view(replace=True)
    def continue_study_path(self, widget=None, *, _checkpoint_saved=False, **kwargs):
        """One continue action; a failure ends on an actionable page, then re-raises."""
        from . import course_teaching_runtime as teaching
        from .app import KanaMemory
        from .continue_runtime import continue_action, perform
        from .next_step.model import Failed
        before = {"item": teaching.item(self), "head": teaching.head(self)}
        notice = take_enrollment_notice(self)
        try:
            result = continue_action(self, KanaMemory, widget, checkpoint_saved=_checkpoint_saved, **kwargs)
            place_enrollment_notice(self, notice)
            return result
        except Exception as exc:
            if not getattr(exc, "_continue_error_shown", False):
                from .diagnostic_events import record_error
                record_error("kana_queue_assembly", "read", exc)
                perform(self, Failed(exc, _course_title(self, before)))
            # Still raised: the handler/crash log keeps the code location.
            raise

    def _scope_done_instead(self, serve):
        """Whether the end page of 继续学习 is 范围内的都做完了 instead: the one rule the home
        follows too (rules/review_filter.ends_in_scope_done), asked where the lanes of this round serve nothing
        and nothing of the round waits. The work the home counts beyond the round is asked as the home asks it
        (the unqueued course and kana previews under the same filter: a lesson's next review is created at the
        next collection), and the offer of a next section the filter allows (next_offer); with any of them the
        lanes' own end page is shown, as without a filter. Waiting counts within the wait page's horizon
        (rules/review_filter.waits_within)."""
        from .arrangement.rules.review_filter import ends_in_scope_done
        if serve is None or not serve.limits_to_scope:
            return False
        from .home_runtime import home_inputs, home_service
        home = home_service(self, queue_kinds=lambda pending: self._queue_kinds(pending))
        courses = home.unqueued_courses(round_limited=False)
        kana = home.unqueued_reviews(home_inputs(self))
        from datetime import datetime as _datetime
        from .arrangement.rules.review_filter import waits_within
        from .domain import _utc
        dues = [_datetime.fromisoformat(value) for value in (courses["next_due"], kana["next_due"]) if value]
        return ends_in_scope_done(serve, can_serve=bool(courses["ready"] or courses["instruction"] or kana["ready"]),
                                  waiting=waits_within(min(dues) if dues else None, _utc(None)),
                                  next_section=StudyPathRuntimeMixin.next_offer(self, serve) is not None)

    def next_offer(self, serve):
        """(route id, section) of the next section 继续学习's pages offer under ``serve`` (None: none), as the home
        decides it (ReviewFilterService.next_offer over the current route's overview and the other routes)."""
        from .study_path_display import active_route, other_route_rows, route_kwargs
        service = self.study_path_service()
        current = active_route(service)
        return StudyPathRuntimeMixin.study_arrangement(self).review_filter.next_offer(
            serve, current, service.overview(**route_kwargs(current)), other_route_rows(service, current))

    def offered_section(self, route_id, section):
        """``section`` (an overview's next section, or None) when 继续学习's pages may offer it now, else None: the
        review filter in force during a "继续学习" leaves out a section it does not allow; outside
        one (the route page) every section is offered."""
        if not section:
            return None
        from .study_routes import CORE_ROUTE_ID
        arrangement = StudyPathRuntimeMixin.study_arrangement(self)
        serve = arrangement.serving_now()
        return (section if arrangement.review_filter.offers_section(serve, route_id or CORE_ROUTE_ID,
                                                                    str(section["id"])) else None)

    def show_scope_done(self):
        """范围内的都做完了 -- nothing inside the focus scope can be served now.

        The line 范围外到期 N 题 (none at 0), 继续加练（范围内） (only when something inside can be practised),
        做范围外的 (lifts 只做范围内 in memory until the next sitting break or app start, then 继续学习) and
        回到今日. Models from the presenter, the page from arrangement/ui/scope_done.
        """
        from .arrangement.ui.scope_done import scope_done_page
        from .extra_practice_runtime import extra_available, start_extra
        from .home_runtime import home_service
        arrangement = StudyPathRuntimeMixin.study_arrangement(self)
        model = arrangement.presenter.scope_done(home_service(self).apart(), extra_available=extra_available(self))

        def lift():
            from .domain import _utc as utc
            arrangement.review_filter.lift(utc(None))
            self.continue_study_path()   # as 开始新一轮: a finished round starts afresh, now without the scope limit
        children = scope_done_page(model, on_extra=lambda: start_extra(self), on_lift=lift, on_back=self.leave_learning)
        from .native_widget_controls import form_args
        self.screen("learning_done", model.title, *children, **form_args("scope.done", children))

    def _sealed_round_left_out(self, current, read):
        """The course state "disabled" only means the sealed round could not queue that work.

        A sealed round queues no course question, so content still in teaching
        without a pending question reads as "disabled" although its kinds are
        open (after startup's archive, in a round a practice batch started:
        session state). The unqueued preview without the round limit tells
        the two apart: work the current settings can offer is left to the
        next round; only really closed kinds keep the "题型已关闭" page.
        """
        if not current or current.get("type") != "disabled":
            return False
        from .home_runtime import home_service
        courses = home_service(self).unqueued_courses(projection=read, round_limited=False)
        return bool(courses["ready"] or courses["instruction"] or courses["waiting"])

    def _show_consolidation(self, items, show):
        """The consolidation deck: header 巩固, leave 先到这里; afterwards 继续学习 goes on.

        Leaving starts the pause before the next deck (its unanswered items stay
        unpractised); a deck that could serve nothing pauses too, so that the
        dispatch never offers it again at once. False: nothing was shown.
        ``show``: the app's show_practice_deck (KanaMemory's, passed by the dispatch).
        """
        from .arrangement.services.consolidation import Consolidation
        from .domain import utc_now
        consolidation = StudyPathRuntimeMixin.study_arrangement(self).consolidation
        deck = consolidation.deck(items)

        def leave():
            consolidation.left(utc_now())
            self.continue_study_path(_checkpoint_saved=True)

        def finish():
            if not deck.served:
                consolidation.left(utc_now())
            self.continue_study_path(_checkpoint_saved=True)

        shown = show(self, deck, presenter=Consolidation.presenter(), leave=leave, finish=finish)
        if not shown:
            consolidation.left(utc_now())
        return bool(shown)
