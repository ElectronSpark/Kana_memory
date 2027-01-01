"""The continue action (继续学习) on the app side: it decides the next step, then performs it.

continue_action prepares the queues (the checkpoint, the main lane, the kana
queue, the kind policy, the next kana question) under the active review filter
and may end on one of the two background waits; decide then reads what is due
and returns a NextStep (next_step.model) without drawing anything; perform
makes the one call that step stands for: a learning line, the take-over of
extra practice, scope-done under 只做范围内, a consolidation deck, one of the
three end pages (next_step.ui.end_pages), the reference page, a waiting page,
nothing, or the error page. Rearrange is performed after closing the read
context so the fresh continue action does not nest inside it.

What the action keeps between its moments (the enrollment notice, the waiting
page and its timer, the wait tasks) lives in one ContinueState on the app,
reached only through continue_state(app).

This module reads the app object and imports neither Toga nor the control
components nor the app module: the App class arrives as ``K`` from the
mixin's entry method, and every line entry and page method is looked up on
the app object at the moment of the call. Module globals that tests reach
through tests/support/continue_support.py: summarize_queue_availability,
run_in_background, decide and share_dispatch. Imports made at call time stay
at call time, so their own patch targets keep working. The functions that
stayed in study_path_runtime (the error page, the waiting page, the cancel of
a wait, the skipped teaching ids, the worker's course head, route_overview)
are looked up there at the moment of the call, as when this code lived beside
them.
"""
from __future__ import annotations

from dataclasses import dataclass, replace as _replace
from datetime import datetime

from . import study_path_runtime as _path
from . import scheduler_explain
from .next_step.model import (STAY_CHECKPOINT, STAY_KINDS, STAY_LANE, Consolidate, CourseItem, EndActionKind, ExtraOr,
                              Failed, KanaItem, NoKanaKind, Rearrange, Reference, RoundEnd, RouteEnd, ScopeDoneOr,
                              Stay, WaitCourseHead, WaitKanaPlan)
from .practice_availability import summarize_queue_availability
from .practice_preferences import clean_preferences, enabled_preference_kinds
from .practice_worker import BackgroundTicket, run_in_background
from .study_path_runtime import _UNREAD, CourseCurrentResume, PreparedKana, StudyPathRuntimeMixin

KANA_ASSEMBLY_ATTEMPTS = 2


@dataclass(eq=False)
class ContinueState:
    """What the continue action keeps on the app between its moments.

    ``notice``: the enrollment notice armed for the next continue action (or
    carried over a waiting page); ``wait_view``: (page name, page token) of the
    last waiting page shown; ``wait_timer``: the handle of that page's "takes
    longer" timer; ``kana_task`` / ``course_task``: the tasks of the two
    background waits (the kana queue assembly and the course head of a sealed
    round). None of them is restored by Back.
    """

    notice: object = None
    wait_view: object = None
    wait_timer: object = None
    kana_task: object = None
    course_task: object = None
    warm: object = None
    committed_page: object = None
    refresh_memory: tuple | None = None


def begin_course_session(app):
    """Rebuild ordinary slots without retiring a draft or an ungraded submission."""
    from .course_line.refresh import slot, stimulus
    from .practice_archive import archive_previous_rounds
    from .practice_round import enable

    retired = {}

    def capture(question):
        retired[slot(question)] = (stimulus(question),)

    archive_previous_rounds(app.store, keep_route_kana=True, keep_course_progress=True,
                            checkpoint_dispatch=True, on_retire=capture)
    continue_state(app).refresh_memory = (app.store, retired)
    enable(app.store)


def continue_state(app) -> ContinueState:
    """The app's ContinueState, created on first use (anything else in its place is replaced)."""
    state = getattr(app, "_continue_state", None)
    if not isinstance(state, ContinueState):
        state = app._continue_state = ContinueState()
    return state


@dataclass(frozen=True)
class RouteEndView:
    """What the page 本次学习已保存 shows, read after extra practice did not take over.

    ``note``: the next section under breadth (None otherwise), added in
    ``note_route_id``; ``overview`` / ``route_id`` / ``others``: the arguments
    of the route's next-section rows when ``keyed`` (a non-core route or other
    routes to list), else the rows are made from the core overview alone.
    """

    note: object
    note_route_id: str | None
    overview: dict
    route_id: str | None
    others: object
    keyed: bool
    recommendation: object = None


def continue_action(app, K, widget=None, *, checkpoint_saved=False, **kwargs):
    """Body of continue_study_path; K (the App class) is passed in by its caller.

    the learner's review filter of this moment (只做范围内
    unless lifted, 暂不复习, an extra-practice part) is read once and is in
    force for the whole action: both lanes, the probes, the consolidation deck
    and the pages shown from here read it (StoreArrangement.serving).
    """
    from .domain import _utc
    from .course_candidates import pending
    batch = pending(app.store)
    if batch is not None:
        batch.yield_to_input()
    if not checkpoint_saved:
        from .practice_round import interrupt_operations
        interrupt_operations(app.store, keep_pending=True)
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    with arrangement.serving(arrangement.serve_filter(_utc(None))):
        return _continue_action_served(app, K, widget, checkpoint_saved=checkpoint_saved, **kwargs)


def _renew_round_after_break(app):
    """after a sitting break the main round is re-arranged once before anything is served."""
    from .domain import _utc
    from .extra_practice_runtime import manages_round
    return StudyPathRuntimeMixin.study_arrangement(app).renew_after_break(
        _utc(None), leave_alone=lambda: manages_round(app))


def rearrange_round(app, outcome, *, allow_intake=False):
    """re-arrange the frozen round once for new content it could not show, and continue."""
    if not isinstance(outcome, Rearrange):
        return
    StudyPathRuntimeMixin.study_arrangement(app).rearrange(outcome.identities)
    override = {"_allow_intake": True} if allow_intake else {}
    app.continue_study_path(_checkpoint_saved=True, _rearranged=True, **override)


def _continue_action_served(app, K, widget=None, *, checkpoint_saved=False, **kwargs):
    """continue_action under the review filter it put in force."""
    from .domain import _utc
    allow_intake = kwargs.get("_allow_intake") is True
    if kwargs.get("_batch_ready"):
        return _dispatch_queued(app, K, app.study_path_service(), allow_intake, kwargs)
    resume = kwargs.get("_course_resume")
    if resume is not None:
        resume_course(app, K, resume)
        return
    if not checkpoint_saved and app._checkpoint() is False:
        perform(app, Stay(STAY_CHECKPOINT))
        return
    if K._activate_practice_lane(app, "main") is False:
        perform(app, Stay(STAY_LANE))
        return
    # an early batch of extra practice left by an earlier launch ends before anything is served.
    from .extra_practice_runtime import end_left_early_batch
    end_left_early_batch(app)
    if kwargs.get("_refresh_queue") and not checkpoint_saved:
        from .extra_practice_runtime import manages_round
        if not manages_round(app):
            return _start_refresh(app)
    if not checkpoint_saved and getattr(app, "page", None) == "home":
        from .study_goal import arm
        arm(app)
    _renew_round_after_break(app)
    from .practice_round import begin, sealed
    begin(app.store, restart_finished=not checkpoint_saved)
    StudyPathRuntimeMixin.study_arrangement(app).dispatched(_utc(None))
    # Personal-content head/hold reads share one index up to the
    # queued course questions; writes run in transactions (read live) and
    # any local write renews the index before the next lookup.
    with app.learning_store.read_operation():
        app.learning_store.ensure_prerequisites()
        service = app.study_path_service()
        preferences = clean_preferences(getattr(app, "_practice_preferences", {}))
        existing = app.store.load_session_progress(lane="main", lazy_questions=True)
        kinds = (K._queue_kinds(app, existing) if existing
                 else enabled_preference_kinds(preferences))
        warm = None
        if sealed(app.store):
            queued = {"session_id": existing["session_id"] if existing else None}
        else:
            audio, handwriting = bool(app.platform.tts_ready), app.model_state == "ready"
            plan = kwargs.get("_kana_plan")
            if not allow_intake and plan is None and not existing:
                plan = _preview_kana_plan(app, kinds, audio, handwriting, _utc(None))
            # assemble the kana queue on a worker connection when the app
            # enabled it; this action then ends on a short wait page and resumes
            # here with the plan (finish_kana_wait).
            if not allow_intake and plan is None and (step := kana_wait_request(app, service, kinds,
                    audio_available=audio, handwriting_available=handwriting,
                    attempt=kwargs.get("_kana_attempt", 0))) is not None and perform(app, step):
                return
            if not allow_intake:
                warm = _take_warm_queue(app)
            queued = service.ensure_kana_queue(kinds, audio_available=audio,
                handwriting_available=handwriting, lazy_questions=True, plan=plan)
        if queued["session_id"]:
            # Do not overwrite the previous policy of an existing legacy queue.
            pending = app.store.load_session_progress(lazy_questions=True)
            if pending and app.store.get_setting("practice_queue_kinds", {}).get("session_id") != queued["session_id"]:
                K._set_queue_kind_policy(app, queued["session_id"], kinds)
        if not allow_intake and not kwargs.get("_batch_inline") and _start_queue_wait(app, kwargs, warm):
            return
        app._queue_missing_learning_questions()
    return _dispatch_queued(app, K, service, allow_intake, kwargs)


def _dispatch_queued(app, K, service, allow_intake, kwargs):
    from .domain import _utc
    from .practice_round import sealed
    pending = app.store.load_session_progress(lane="main", lazy_questions=True)
    now = _utc(None)
    prepared_kana = None
    # the focus scope orders both lanes when this round is collected.
    scope = StudyPathRuntimeMixin._focus_scope(app)
    if pending and K._queue_kinds(app, pending):
        pending = K._reconcile_practice_kinds(app, pending)
        if pending is False:
            perform(app, Stay(STAY_KINDS))
            return
        # Select the same eligible head that resume will display. This
        # keeps cross-lane ordering consistent with pauses and timed steps.
        kinds = K._queue_kinds(app, pending)
        pending = (None if pending.get("completed") else
                   app.store.prepare_next_question(pending["session_id"], now=now, lazy_questions=True, fair_new=True,
                                                    **({} if scope is None else {"scope_contents": scope})))
        if isinstance(pending, dict):
            prepared_kana = (pending, kinds)
    # in a sealed round, course candidate filtering/order runs on a
    # worker with the frozen round snapshot; this action ends on the short
    # wait page and resumes through resume_course.
    if (not allow_intake and not kwargs.get("_course_inline")
            and (step := course_wait_request(app, pending, now, prepared_kana)) is not None and perform(app, step)):
        return
    # One read context for the rest of this synchronous action: course
    # dispatch, protected-teaching probes and the course page share it.
    rearrange = not kwargs.get("_rearranged")
    was_sealed = sealed(app.store)
    if kwargs.get("_yield_opening") is not None and not was_sealed:
        arrangement = StudyPathRuntimeMixin.study_arrangement(app)
        kwargs["_yield_opening"].append((K, service, pending, now, prepared_kana, scope,
                                        rearrange, arrangement, arrangement.serving_now()))
        return
    with app.learning_store.read_operation(now=now) as read:
        step = decide(app, K, pending, now, read, service, prepared_kana, scope=scope, rearrange=rearrange,
                      **({"allow_intake": True} if allow_intake else {}))
        if not isinstance(step, Rearrange):
            step = _perform_or_fallback(app, K, step, pending=pending, now=now, read=read, service=service,
                                        prepared_kana=prepared_kana, scope=scope, rearrange=rearrange,
                                        sealed_before=was_sealed)
    if isinstance(step, Rearrange):
        rearrange_round(app, step, **({"allow_intake": True} if allow_intake else {}))


async def _preview_services(app, store, now, ticket, batch):
    """Reuse this connection's history caches without blocking for a whole pass."""
    import asyncio
    from .first_teaching_dispatch import service_parts, assembled_services
    from .course_candidates import pending
    parts = []
    remaining = service_parts(store, now)
    while True:
        await asyncio.sleep(0.008)
        if (app.store is not store or not ticket.page_current(app.page, app._page_token)
                or not ticket.data_current(store) or pending(store) is not batch):
            return None
        try:
            parts.append(next(remaining))
        except StopIteration:
            return assembled_services(parts)


async def _opening_dispatch(app, K, service, pending, now, prepared_kana, scope, rearrange, arrangement, serve):
    """Release the UI between kana, first course lookup and presentation.

    Only the read-only head lookup can be retried. Its first pass freezes
    the order. No DB transaction, read projection or filter spans an await.
    """
    import asyncio
    from .course_candidates import pending as candidates, LessonPending, commit_heads
    from .first_teaching_dispatch import initial_services
    from .explicit_learning_start import active as explicit_start
    store = app.store
    batch = candidates(store)
    ticket = BackgroundTicket.capture(app.page, app._page_token, store)
    step = None
    services = await _preview_services(app, store, now, ticket, batch) if batch is None and explicit_start(store) else None
    while True:
        # On Android a zero-delay callback may run inside the same native
        # message. Let pending frame and input callbacks run between steps.
        await asyncio.sleep(0.008)
        if app.store is not store or not ticket.page_current(app.page, app._page_token):
            return
        if not ticket.data_current(store) or candidates(store) is not batch:
            return app.continue_study_path(_checkpoint_saved=True, _batch_inline=True)
        try:
            with arrangement.serving(serve), app.learning_store.read_operation(now=now) as read:
                if step is not None:
                    return perform(app, step, K=K, read=read)
                if services is not None:
                    initial_services(store, now, read, prepared=services)
                heads = None
                if batch is not None:
                    batch.defer_read = True
                    try:
                        heads = _read_dispatch_heads(app, K, pending, now, read, scope=scope)
                    finally:
                        batch.defer_read = False
                step = decide(app, K, pending, now, read, service, prepared_kana,
                              scope=scope, rearrange=rearrange, heads=heads)
                if isinstance(step, CourseItem) and step.selected_current:
                    commit_heads(app.learning_store)
                    ticket = BackgroundTicket.capture(app.page, app._page_token, store)
                    continue
                if not isinstance(step, Rearrange):
                    step = _perform_or_fallback(app, K, step, pending=pending, now=now, read=read,
                        service=service, prepared_kana=prepared_kana, scope=scope,
                        rearrange=rearrange, sealed_before=False)
            if isinstance(step, Rearrange):
                rearrange_round(app, step)
            return
        except LessonPending as missing:
            # Resolve explicit-start history while the reader is assembling
            # the first lesson. Nothing here chooses or promotes a candidate.
            if services is None and not missing.args[0].done() and explicit_start(store):
                services = await _preview_services(app, store, now, ticket, batch)
            await asyncio.shield(asyncio.wrap_future(missing.args[0]))


def _perform_or_fallback(app, K, step, *, pending, now, read, service, prepared_kana, scope, rearrange, sealed_before):
    """Perform ``step``; if a consolidation deck had nothing to serve, fall through cleanly on the same read."""
    while True:
        from .course_candidates import commit_heads
        commit_heads(app.learning_store)
        if not isinstance(step, Consolidate):
            perform(app, step, K=K, read=read)
            return step
        if perform(app, step, K=K, read=read):
            return step
        # Consolidation deck could serve nothing and already paused itself; fall through as before the move.
        step = _fallback_after_empty_consolidation(
            app, K, pending, now, read, service, prepared_kana,
            scope=scope, rearrange=rearrange, sealed_before=sealed_before, after_empty=step.after_empty)
        if isinstance(step, Rearrange):
            return step


@dataclass
class _WarmQueue:
    store: object
    repo: object
    revision: tuple
    enabled: tuple
    day_end: datetime
    introduced: frozenset
    task: object
    kana: tuple | None = None


def _preview_kana_plan(app, kinds, audio, handwriting, now):
    from dataclasses import replace
    state = getattr(app, "_continue_state", None)
    warm = getattr(state, "warm", None)
    if warm and warm.kana and warm.store is app.store and warm.repo is app.repo:
        plan, expires = warm.kana
        if (plan.now <= now < expires and warm.day_end == app.store.study_day_end(now)
                and plan.current(app.store, kinds, audio, handwriting, True)):
            return replace(plan, now=now)
    return None


def warm_course_queue(app):
    """Start at home without writing a queue or changing the active round."""
    import asyncio
    from .domain import _utc
    from .material_qualification import bound_resources
    from .practice_round import sealed
    from .practice_worker import prepare_course_queue
    if (not getattr(app, "_background_assembly", False) or getattr(app, "_native_ui", None) is None
            or sealed(app.store) or app.store.in_transaction or getattr(app.store, "practice_lane", "main") != "main"
            or bound_resources(app.store)[1] is not None or not app.learning_store.large_queue_gap()):
        return
    state = continue_state(app)
    enabled = tuple(app.learning_preferences()["enabled"])
    revision = app.store.read_revision()
    day_end = app.store.study_day_end(_utc(None))
    if state.warm is not None:
        previous = state.warm
        if (previous.store is app.store and previous.repo is app.repo and previous.revision == revision
                and previous.enabled == enabled and previous.day_end == day_end):
            return
        previous.task.cancel()

    kana = None
    if not app.store.load_session_progress(lane="main", lazy_questions=True):
        preferences = clean_preferences(getattr(app, "_practice_preferences", {}))
        kana = app.study_path_service().kana_queue_plan_options(
            enabled_preference_kinds(preferences), audio_available=bool(app.platform.tts_ready),
            handwriting_available=app.model_state == "ready", lazy_questions=True)

    async def warm(repo, store):
        overview = getattr(app, "_course_overview_job", None)
        if overview is not None and not overview.task.done():
            await asyncio.wait({overview.task})
        if kana is not None:
            from .study_path import preview_kana_queue
            try:
                plan = await run_in_background(repo, store, preview_kana_queue, dict(kana, revision=revision))
                if state.warm is preview:
                    preview.kana = plan
            except Exception as exc:
                from .diagnostic_events import record_error
                record_error("kana_queue_preview", "read", exc)
        # A large opening has its own on-demand renderer. Never keep an
        # additional full queue of serialized questions alive on Home.
        if state.warm is not preview or store is not app.store or store.queries.large_queue_gap(minimum=128):
            return None
        try:
            return await run_in_background(repo, store, prepare_course_queue,
                dict(enabled=enabled, allocated={}))
        except Exception as exc:
            from .diagnostic_events import record_error
            record_error("course_queue_preview", "read", exc)
            return None

    preview = _WarmQueue(app.store, app.repo, revision, enabled, day_end,
        frozenset(app.store.queries.introduced_kana_ids()), None)
    preview.task = asyncio.create_task(warm(app.repo, app.store))
    state.warm = preview


def drop_queue_preview(app):
    """Do not let speculative reads delay export, restore or other pages."""
    state = getattr(app, "_continue_state", None)
    if isinstance(state, ContinueState) and state.warm is not None:
        state.warm.task.cancel()
        state.warm = None


def _take_warm_queue(app):
    from .domain import _utc
    state = continue_state(app)
    warm, state.warm = state.warm, None
    if warm is not None:
        if (warm.store is app.store and warm.repo is app.repo and warm.revision == app.store.read_revision()
                and warm.enabled == tuple(app.learning_preferences()["enabled"])
                and warm.day_end == app.store.study_day_end(_utc(None))):
            return warm
        warm.task.cancel()
    return None


def _start_refresh(app):
    """Explicit home action. Stay on the ordinary wait screen while the reader plans."""
    import asyncio
    from .draft_debounce import create_task_awake
    from .next_step.display import KANA_ASSEMBLY_PAGE
    loop = getattr(app, "loop", None) or asyncio.get_running_loop()
    if not _path.show_continue_wait(app, KANA_ASSEMBLY_PAGE, loop, refreshing=True):
        return
    state = continue_state(app)
    if state.warm is not None:
        state.warm.task.cancel()
        state.warm = None
    ticket = BackgroundTicket.capture(app.page, app._page_token, app.store)
    state.course_task = create_task_awake(loop, _finish_refresh(app, ticket, app.store, app.repo))


async def _finish_refresh(app, ticket, store, repo):
    from .course_line.refresh import prepare_refresh, apply_refresh, remember
    from .domain import _utc
    from .practice_round import begin, restart
    from .course_candidates import abandon

    def current():
        return (ticket.page_current(app.page, app._page_token) and app.store is store and app.repo is repo
                and getattr(store, "practice_lane", "main") == "main")

    try:
        state = continue_state(app)
        memory = state.refresh_memory
        history = memory[1] if memory and memory[0] is store else {}
        # A previous round may still be publishing its tail. Re-read once if it did.
        for _ in range(2):
            if not current():
                return
            now = _utc(None)
            arrangement = StudyPathRuntimeMixin.study_arrangement(app)
            serve = arrangement.serve_filter(now)
            enabled = tuple(app.learning_preferences()["enabled"])
            revision = store.read_revision()
            changes = await run_in_background(repo, store, prepare_refresh,
                                              dict(enabled=enabled, serve=serve, now=now,
                                                   history=history.copy()))
            if not current():
                return
            if (enabled == tuple(app.learning_preferences()["enabled"])
                    and serve == arrangement.serve_filter(_utc(None))
                    and apply_refresh(app.learning_store, changes, expected_revision=revision)):
                break
        else:
            raise ValueError("学习记录已变化，请回到今日重新刷新。")
        _path.cancel_continue_wait(app)
        # A genuine break renews the sitting. Changing the variants alone
        # must not buy a second opening in a sitting already in progress.
        old = begin(store)
        renewed = getattr(old, "last_dispatch_at", None) is not None and _renew_round_after_break(app)
        plan = begin(store) if renewed else restart(store, lane="main", same_round=True)
        remember(history, changes)
        state.refresh_memory = (store, history)
        plan.refresh_history = history.copy()
        from .study_goal import arm
        arm(app)
        if getattr(old, "candidates", None) is not None:
            abandon(store, old, old.candidates)
        app.continue_study_path(_checkpoint_saved=True)
    except Exception as exc:
        if current():
            continue_failed(app, exc, source="course_queue_refresh")


def _start_queue_wait(app, kwargs, warm):
    """Stage large fresh rounds without holding a UI transaction or sharing the UI plan."""
    import asyncio
    from .content import ContentRepository
    from .domain import StudyStore
    from .material_qualification import bound_resources
    from .practice_round import collecting, begin
    if (not getattr(app, "_background_assembly", False) or not isinstance(app.store, StudyStore)
            or not isinstance(app.repo, ContentRepository) or app.store.in_transaction
            or not collecting(app.store) or getattr(app.store, "practice_lane", "main") != "main"
            or bound_resources(app.store)[1] is not None or not app.learning_store.large_queue_gap()):
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    from .next_step.display import KANA_ASSEMBLY_PAGE
    from .draft_debounce import create_task_awake
    before = app.store.read_revision()
    if not _path.show_continue_wait(app, KANA_ASSEMBLY_PAGE, loop):
        return False
    app.learning_store.recover_open_probes()
    app._replace_withdrawn_questions()
    plan = begin(app.store)
    enabled = tuple(app.learning_preferences()["enabled"])
    ticket = BackgroundTicket.capture(app.page, app._page_token, app.store)
    # The only intervening UI writes allowed are the kana session and its
    # policy. Enrolled kana are the only kana input to course selection.
    if warm and (plan.question_ids or before != ticket.revision or before[1] != warm.revision[1] or warm.enabled != enabled
                 or warm.introduced != app.store.queries.introduced_kana_ids()):
        warm.task.cancel()
        warm = None
    continue_state(app).course_task = create_task_awake(loop, _finish_queue_wait(
        app, ticket, plan, dict(plan.question_ids), enabled, kwargs.get("_rearranged", False), warm))
    return True


async def _finish_queue_wait(app, ticket, plan, allocated, enabled, rearranged, warm=None):
    from .practice_round import collecting, begin
    from .practice_worker import prepare_course_queue
    result = None
    try:
        options = dict(allocated=allocated.copy(), enabled=enabled)
        if getattr(plan, "refresh_history", None):
            options["refresh_history"] = plan.refresh_history
        if warm is not None:
            from .domain import _utc
            if warm.task.done() and not warm.task.cancelled():
                prepared = warm.task.result()
            else:
                warm.task.cancel()
                prepared = None
            if not ticket.page_current(app.page, app._page_token):
                return
            if prepared is not None and warm.day_end == app.store.study_day_end(_utc(None)):
                options["prepared"] = prepared
        if options.get("prepared") is not None:
            result = await run_in_background(app.repo, app.store, prepare_course_queue, options)
        else:
            from .course_candidates import start
            result = await start(app.repo, app.store, options, runner=run_in_background)
    except Exception as exc:
        from .diagnostic_events import record_error
        record_error("course_queue_assembly", "read", exc)
    from .course_candidates import Candidates, abandon
    staged = result[0] if result is not None and isinstance(result[0], Candidates) else None
    if not ticket.page_current(app.page, app._page_token):
        if staged is not None:
            staged.task.cancel()
        return
    _path.cancel_continue_wait(app)
    try:
        ready = False
        if (result is not None and collecting(app.store) and begin(app.store) is plan
                and plan.question_ids == allocated and tuple(app.learning_preferences()["enabled"]) == enabled
                and ticket.data_current(app.store)):
            rows, ids = result
            if isinstance(rows, Candidates):
                plan.candidates = rows if rows.rows else None
                plan.question_ids.update(ids)
                ready = True
            elif app.learning_store.append_prepared_rows(rows, expected_revision=ticket.revision) is not None:
                plan.question_ids.update(ids)
                ready = True
        if not ready and staged is not None:
            staged.task.cancel()
        deferred = ready and ((staged is not None and bool(staged.rows))
                              or (warm is not None and getattr(app, "_native_ui", None) is not None))
        opening = []
        app.continue_study_path(_checkpoint_saved=True, _batch_ready=ready,
                                _batch_inline=True, _rearranged=rearranged,
                                **({"_yield_opening": opening} if deferred else {}))
        if opening:
            await _opening_dispatch(app, *opening[0])
    except Exception as exc:
        abandon(app.store, plan, staged)
        continue_failed(app, exc, source="async_task")
        return
    if ready and getattr(plan, "candidates", None):
        from .course_candidates import fill_tail
        try:
            await fill_tail(app, plan)
        except Exception as exc:
            # The first page has already taken ownership. Never navigate away
            # from a newer page or discard the learner's draft on a late error.
            from .diagnostic_events import record_error
            abandon(app.store, plan, staged)
            record_error("course_queue_assembly", "tail", exc)
            return
    if (ready and opening and getattr(app, "_native_ui", None) is not None
            and len(plan.course_order or ()) >= 128 and not plan.finished):
        # The screen is already mounted. Avoid leaving an almost full WAL
        # for the first rating transaction to checkpoint on the UI thread.
        from .practice_round import _plan
        if _plan(app.store) is plan and not app.store.in_transaction:
            try:
                await run_in_background(app.repo, app.store, _checkpoint_course_queue)
            except Exception as error:
                from .diagnostic_events import record_error
                record_error("course_queue_assembly", "checkpoint", error)


def _checkpoint_course_queue(content, progress):
    return progress.checkpoint_course_queue()


def kana_wait_request(app, service, kinds, *, audio_available, handwriting_available,
                      attempt=0):
    """Start the kana queue assembly on a worker: the wait to start, or None.

    Enabled only by startup (fixtures and tools keep the inline path), inside
    the running loop, with real stores and no open transaction. The wait page
    bumps the page token; the ticket then records the UI connection's revision
    (after that page change flushed any draft). The worker only reads.
    """
    import asyncio
    from .content import ContentRepository
    from .domain import StudyStore
    if (not getattr(app, "_background_assembly", False) or attempt >= KANA_ASSEMBLY_ATTEMPTS
            or not isinstance(app.repo, ContentRepository) or not isinstance(app.store, StudyStore)
            or app.store.in_transaction):
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    options = service.kana_queue_plan_options(kinds, audio_available=audio_available,
        handwriting_available=handwriting_available, lazy_questions=True)
    if options is None:
        return None
    return WaitKanaPlan(loop, options, attempt)


async def finish_kana_wait(app, ticket, options, attempt):
    """Apply a worker plan on the UI thread only if its page and data still match.

    Left page: drop it (the next continue assembles again). Changed data:
    assemble again (one more worker attempt, then inline). A worker error is
    recorded and the inline path runs, which raises a persistent error
    through the normal continue path instead of hiding it.
    """
    from .study_path import plan_kana_queue_in_worker
    plan = error = None
    try:
        plan = await run_in_background(app.repo, app.store, plan_kana_queue_in_worker, options)
    except Exception as exc:
        error = exc
        from .diagnostic_events import record_error
        record_error("kana_queue_assembly", "read", exc)
    if not ticket.page_current(getattr(app, "page", None), app._page_token):
        return
    if error is None and not ticket.data_current(app.store):
        plan = None
    _path.cancel_continue_wait(app)
    try:
        app.continue_study_path(_checkpoint_saved=True, _kana_plan=plan,
                                _kana_attempt=attempt + 1 if error is None else KANA_ASSEMBLY_ATTEMPTS)
    except Exception as exc:
        # A task error would only reach the loop log and leave the wait
        # page up; record it and show the actionable error page.
        continue_failed(app, exc, source="async_task")


def course_wait_request(app, pending, now, prepared_kana):
    """The sealed-round course current() can run on a worker: the wait to start, or None.

    Only with startup's background assembly, a running loop, real stores,
    the main lane of an active sealed round, no review filter active, no open
    transaction and no UI-bound example store (material checks would differ on
    the worker). The wait page must not write: otherwise the inline path
    continues.
    """
    import asyncio
    from .content import ContentRepository
    from .domain import StudyStore
    from .material_qualification import bound_resources
    from .practice_round import RoundSnapshot
    if (not getattr(app, "_background_assembly", False) or not isinstance(app.repo, ContentRepository)
            or _path.skipped_teaching_ids(app)
            or getattr(getattr(app.store, "_practice_run_plan", None), "candidates", None)
            or StudyPathRuntimeMixin.study_arrangement(app).serving_now() is not None
            or not isinstance(app.store, StudyStore) or app.store.in_transaction
            or getattr(app.store, "practice_lane", "main") != "main"
            or bound_resources(app.store)[1] is not None):
        return None
    snapshot = RoundSnapshot.capture(app.store)
    if snapshot is None:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    return WaitCourseHead(loop, snapshot, pending, now, prepared_kana)


async def finish_course_wait(app, resume):
    """Back on the UI thread: use the worker value only if page, data and round still match."""
    from dataclasses import replace
    value, error = _UNREAD, None
    try:
        value = await run_in_background(app.repo, app.store, _path.course_current_in_worker, {
            "snapshot": resume.snapshot, "enabled_kinds": list(resume.enabled_kinds),
            "now": resume.now.isoformat(), "fair_new": True})
    except Exception as exc:
        error = exc
        from .diagnostic_events import record_error
        record_error("kana_queue_assembly", "read", exc)
    if not resume.ticket.page_current(getattr(app, "page", None), app._page_token):
        return
    _path.cancel_continue_wait(app)
    try:
        if (error is None and resume.ticket.data_current(app.store) and resume.snapshot.current(app.store)
                and tuple(app.learning_preferences()["enabled"]) == resume.enabled_kinds):
            app.continue_study_path(_checkpoint_saved=True, _course_resume=replace(resume, value=value))
        else:
            # Changed data/plan or a worker error: recompute the whole action inline.
            app.continue_study_path(_checkpoint_saved=True, _course_inline=True)
    except Exception as exc:
        continue_failed(app, exc, source="async_task")


def resume_course(app, K, resume):
    """Finish the paused continue with the seeded course head (inline if refused)."""
    from .practice_round import sealed
    enabled = list(resume.enabled_kinds)
    step = None
    was_sealed = sealed(app.store)
    with app.learning_store.read_operation(now=resume.now) as read:
        seeded = (resume.snapshot.current(app.store)
                  and read.seed(app.learning_store.current_key(enabled, resume.now, fair_new=True),
                                resume.value, resume.ticket.revision))
        if seeded:
            service = app.study_path_service()
            step = decide(app, K, resume.pending, resume.now, read, service, resume.prepared_kana)
            if not isinstance(step, Rearrange):
                step = _perform_or_fallback(app, K, step, pending=resume.pending, now=resume.now, read=read,
                                            service=service, prepared_kana=resume.prepared_kana, scope=_UNREAD,
                                            rearrange=True, sealed_before=was_sealed)
    if seeded:
        if isinstance(step, Rearrange):
            rearrange_round(app, step)
        return
    app.continue_study_path(_checkpoint_saved=True, _course_inline=True)


def continue_failed(app, error, *, source):
    """A background continue step failed: record it and leave an actionable page.

    Without this the asyncio task error only reached the loop's log and the
    "正在准备题目…" page stayed up. An error the inline continue already showed
    is not rendered twice.
    """
    from .diagnostic_events import record_error
    from .crash_events import record_unhandled
    record_unhandled(error, source)
    if getattr(error, "_continue_error_shown", False):
        return
    record_error("kana_queue_assembly", "callback", error)
    perform(app, Failed(error))


def _before_share(app, source, now):
    """Selection under breadth first, once no head is in tiers 0-2.

    Same-day consolidation decks (practice_deck "巩固") are retired per owner feedback (2026-11-30).
    """
    head = source.first_recent_review()
    if head is not None:
        return (None, "course") if source.course_head() is head else (("course", head), None)
    return None


def _ready_due_outside(app, read, now):
    """Newly due formal course work outside this frozen round, keyed by review_count."""
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    identity, memo = arrangement.round_id(), arrangement.probe_memo
    if memo.reviews_checked_recently(identity, now):
        return None
    from .home_runtime import home_service
    identities = home_service(app).unqueued_due_states(projection=read)
    if identities and memo.may_rearrange(identities):
        return identities
    memo.reviews_checked(identity, now)
    return None


def _ready_pending_outside(app, current, read):
    """A kind switch can expose saved questions or introductions absent from the sealed order."""
    if not current or current.get("type") != "disabled":
        return None
    counts = current.get("counts") or {}
    if not (counts.get("ready") or counts.get("instruction")):
        return None
    from .extra_practice_runtime import manages_round
    from .practice_round import frozen_course_ids
    if getattr(app.store, "practice_lane", "main") != "main" or manages_round(app):
        return None
    frozen = set(frozen_course_ids(app.store))
    skipped = _path.skipped_teaching_ids(app)
    rows = app.learning_store.dispatch_pending(app.learning_preferences()["enabled"], projection=read)
    if any(r["question_id"] not in frozen and r["content_id"] not in skipped for r in rows):
        # Retry normal dispatch once per stale order. Switching back can expose the same unanswered card.
        arrangement = StudyPathRuntimeMixin.study_arrangement(app)
        identity = frozenset({("reopened-pending", arrangement.round_id())})
        if arrangement.probe_memo.may_rearrange(identity):
            return identity
    return None


def _ready_teaching_outside(app, read, serve):
    """the identities of ready teaching the sealed round cannot show."""
    if getattr(serve, "learned_only", False):
        return None
    from .home_runtime import home_service
    identities = home_service(app).unqueued_teaching_states(projection=read)
    if identities and StudyPathRuntimeMixin.study_arrangement(app).probe_memo.may_rearrange(identities):
        return identities
    return None


def _teaching_after_probe(app, identities):
    """the re-arrangement identities for lessons whose probe in this round sent them to teaching."""
    from .home_runtime import home_service
    probed = home_service(app).probed_in_round({identity[1] for identity in identities})
    marked = frozenset(("after probe", *identity) for identity in identities if identity[1] in probed)
    if marked and StudyPathRuntimeMixin.study_arrangement(app).probe_memo.may_rearrange(marked):
        return marked
    return None


def _thorough_hold_notice(app, priority, now, read):
    """Selection under 深度优先 (chosen or never chosen): once per round, on the review page reached."""
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    if arrangement.dispatcher.active() or priority is None or priority[0] != 3:
        return None
    from .home_runtime import home_service
    lessons = home_service(app).untaught_lessons(now, projection=read)
    if not lessons or not arrangement.hold_note_once():
        return None
    from .arrangement.display import THOROUGH_HOLD_TEXT, UNCHOSEN_TEXT
    text = THOROUGH_HOLD_TEXT.format(lessons=lessons)
    if arrangement.preferences.chosen_orientation() is None:
        text = UNCHOSEN_TEXT + " " + text
    return {"text": text, "new_ids": frozenset(), "anchor": None}


def share_dispatch(app, K, pending, current, normal_kana, kana_priority, course_priority, now, read, skipped,
                   kana_kinds, scope=None, rearrange=True, *, intake=None, trace=None):
    """Breadth-first dispatch: (protected/Rearrange/Consolidate or None, lane or None)."""
    from .arrangement.model import Unit
    from .arrangement.rules.recent import REVIEW_TIER
    from .arrangement.sources.candidates import DispatchCandidates, LaneHead, head_member, review_head
    from .first_teaching_dispatch import explicit_start_head
    trace = trace or scheduler_explain.Trace()
    from .practice_round import promote, promote_initial, sealed
    enabled = app.learning_preferences()["enabled"]
    was_sealed = sealed(app.store)
    # inside 加练 an explicit start (new content) is never served.
    learned_only = getattr(StudyPathRuntimeMixin.study_arrangement(app).serving_now(), "learned_only", False)
    if not was_sealed and not learned_only:
        explicit = explicit_start_head(app.store, app.learning_store, normal_kana, current,
            enabled_kinds=enabled, kana_kinds=kana_kinds, now=now, projection=read)
        if explicit and not (explicit[0] == "course" and explicit[1].get("type") == "instruction"
                             and explicit[1].get("content", {}).get("id") in skipped):
            lane, head = explicit
            if lane == "course":
                promote_initial(app.store, course_id=head["question"]["id"])
            elif pending:
                promote_initial(app.store, session_id=pending["session_id"], question=head["question"])
            trace.rule = "explicit"
            return explicit, None
    normal = app.store.teaching_queries.choose_lane(kana_priority, course_priority,
                 course_started=bool(current and current.get("new_dispatch_continue")))
    priority = kana_priority if normal == "kana" else course_priority if normal == "course" else None
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    lines = arrangement.line_turn(now)
    hold_word = None if intake is None else intake.hold_protected_word
    source = DispatchCandidates(app.store, app.learning_store, pending=pending,
        kana=LaneHead(normal_kana, kana_priority) if normal_kana else None,
        course=LaneHead(current, course_priority) if course_priority is not None else None,
        enabled_kinds=enabled, kana_kinds=kana_kinds, now=now, projection=read, skipped=skipped,
        memo=arrangement.probe_memo, scope_contents=scope,
        lines=lines, hold_course_new=hold_word)
    # A recent review can return before the ordinary share comparison for
    # an entire sitting. Give a waiting lesson a turn at this boundary only.
    from . import study_goal
    goal = study_goal.current(app.store)
    if (goal and goal.revisits and not learned_only
            and all(not p or p[0] >= REVIEW_TIER for p in (kana_priority, course_priority))
            and not (current and (current.get("draft") or current.get("result")
                                  or current.get("new_dispatch_continue") or current.get("input_recovery")))):
        revisit = arrangement.dispatcher.round_revisit(source, goal.revisits)
        if revisit is not None:
            trace.rule = "revisit"
            return ("course", revisit), None
    if (goal and goal.new_cards is not None and goal.first_units and not learned_only and not scope
            and was_sealed and normal == "course" and priority and priority[0] == REVIEW_TIER
            and not current.get("new_dispatch_continue")):
        from .scheduler_profile import prefer_first
        from .arrangement.model import Tilt
        if arrangement.preferences.focus().tilt is not Tilt.ONLY_REVIEW and prefer_first(app.store, goal):
            peer = study_goal.check_peer(app, current, now, read, skipped, after_old=True)
            if peer is not None:
                return ("course", peer), None
    if (was_sealed and not learned_only and study_goal.current(app.store)
            and not study_goal.current(app.store).revisits
            and priority and priority[0] >= REVIEW_TIER
            and not (current and current.get("new_dispatch_continue"))):
        from .first_teaching_dispatch import waiting_lesson
        turn = arrangement.dispatcher.lesson_turn(now)
        if turn is not None:
            lesson = waiting_lesson(app.store, app.learning_store, enabled=enabled, now=now,
                                    projection=read, skipped=skipped, scope=scope, lines=lines,
                                    allow_fresh=turn, block_open=source.block_open, hold_word=hold_word)
            if lesson:
                trace.rule = "lesson"
                return lesson, None
    if (normal == "course" and priority and priority[0] == REVIEW_TIER and current.get("backlog_review")
            and not learned_only and (scope is None or current["content"]["id"] in scope)):
        # Do not let the recent-only probe undo the queue's recovery order.
        # Share two out of three positions with the usual first checks.
        from .review_dispatch import reviews_today
        _, counts = reviews_today(app.store, now, course=True, projection=read)
        if sum(counts.values()) % 3 == 0:
            trace.rule = "backlog"
            return None, "course"
    if intake is not None and normal == "course" and priority and priority[0] == REVIEW_TIER:
        check = _first_word_check(app, current, now, read, scope=scope, skipped=skipped)
        if check is not None:
            trace.rule = "first_check" if check.get("protected_unassessed_ability") else ""
            return ("course", check), None
    if (normal == "course" and priority and priority[0] == REVIEW_TIER and current.get("word_focus")
            and not learned_only and (scope is None or current["content"]["id"] in scope)):
        trace.rule = "focus"
        return None, "course"
    if priority is None or priority[0] >= REVIEW_TIER:
        before = _before_share(app, source, now)
        if before is not None:
            trace.rule = "recent"
            return before
    if priority is None or not review_head(normal, normal_kana if normal == "kana" else current, priority):
        if normal == "course" and not learned_only:
            turned = source.fresh_line_head(priority)
            if turned is not None:
                trace.rule = "lines"
                return ("course", turned), None
        return None, None
    dispatcher = arrangement.dispatcher
    decision = dispatcher.decide(source.without_new() if learned_only else source, now)
    memo = arrangement.probe_memo
    if decision.unit is Unit.NEW:
        lane, head = decision.candidate.ref
        if (promote(app.store, course_id=head["question"]["id"]) if lane == "course" else
                pending is not None and promote(app.store, session_id=pending["session_id"],
                                                question=head["question"])):
            trace.rule = decision.reason
            return (lane, head), None
        identity = frozenset({head_member(lane, head) or lane})
        if rearrange and memo.may_rearrange(identity):
            return Rearrange(identity), None
        source.promotion_refused()
        decision = dispatcher.decide(source.without_new(), now)
    elif not learned_only and rearrange and source.found_nothing_in_round() and was_sealed:
        from .home_runtime import home_service
        outside = home_service(app).unqueued_teaching(projection=read)
        if outside and memo.may_rearrange(outside):
            return Rearrange(outside), None
    if (decision.unit is Unit.KANA and rearrange and was_sealed
            and not any(candidate.unit is Unit.COURSE for candidate in source.review_candidates())):
        identity = source.round_key()
        if not memo.reviews_checked_recently(identity, now):
            memo.reviews_checked(identity, now)
            from .home_runtime import home_service
            due = home_service(app).unqueued_due(projection=read)
            if due and memo.may_rearrange(due):
                return Rearrange(due), None
    trace.rule = decision.reason
    if decision.unit is Unit.COURSE:
        other = source.line_review()
        if other is not None:
            trace.rule = "lines"
            return ("course", other), None
    return None, {Unit.COURSE: "course", Unit.KANA: "kana"}.get(decision.unit)


def _maybe_scope_done(serve, step, *, due=None):
    """Wrap ``step`` in ScopeDoneOr only when 只做范围内 is limiting this action."""
    if serve is not None and serve.limits_to_scope:
        return ScopeDoneOr(step, due=due)
    return step


def _read_dispatch_heads(app, K, pending, now, read, *, scope):
    """Read queue availability, course head, priorities and normal kana head (without drawing)."""
    from .practice_round import frozen_priority, native_key
    from .review_dispatch import kana_resume_priority, stored_review_priority
    scoped = {} if scope is None else {"scope_content_ids": scope}
    held = pending.get("serve_counts") if isinstance(pending, dict) else None
    if held and (held[0] or held[1] or pending.get("serve_held")):
        # prepare_next_question already reconciled these directions under the
        # running filter. Blocked counts are only consulted at an empty lane.
        from .practice_availability import QueueAvailability
        availability = QueueAvailability(*held)
    else:
        availability = summarize_queue_availability(app.store, pending,
            allowed_kinds=K._queue_kinds(app, pending) if pending else None, now=now)
        if held:
            availability = _replace(availability, ready_count=held[0], waiting_count=held[1], next_due_utc=held[2])
    serve = StudyPathRuntimeMixin.study_arrangement(app).serving_now()
    skipped = _path.skipped_teaching_ids(app)
    current = app.learning_store.current(app.learning_preferences()["enabled"], now=now, fair_new=True,
                                         projection=read, **({"skip_teaching_ids": skipped} if skipped else {}),
                                         **scoped)
    kana_priority = None
    if availability.ready_count and pending:
        q = pending["questions"][pending["question_index"]]
        kana_priority = kana_resume_priority(pending.get("state"))
        if kana_priority is None:
            kana_priority = stored_review_priority(app.store,
                app.store.get_scheduling_card(q.content_id, q.kind, q.script), now=now)
            from .kana_context_words import context_priority
            if not (current and current.get("new_dispatch_continue")):
                kana_priority = context_priority(q, app.store) or kana_priority
            if kana_priority[0] == 4:
                from .kana_learning_intro import should_introduce
                if should_introduce(app, q):
                    kana_priority = (5, 0)
    # A retained question that cannot be answered is reached by the terminal recovery branch.
    course_priority = (current.get("dispatch_priority", (4 if current["type"] == "question" else 5, 0))
                       if current and current["type"] in {"question", "instruction"}
                       and not current.get("input_recovery") else None)
    # A draft or result may have been saved after the queue was frozen.
    # Only ordinary work may inherit the old cross-lane priority.
    if kana_priority is not None and kana_priority[0] >= 2:
        kana_priority = frozen_priority(app.store, "cross-kana",
            (pending["session_id"], native_key(q)), kana_priority)
    if course_priority is not None and course_priority[0] >= 2:
        course_priority = frozen_priority(app.store, "cross-course",
            current["question"]["id"], course_priority)
    normal_kana = ({"type": "feedback" if pending.get("state", {}).get("feedback_pending") else
                    "introduction" if kana_priority[0] == 5 else "question",
                    "question": pending["questions"][pending["question_index"]],
                    "pending": pending, "state": pending.get("state", {}),
                    "session_id": pending["session_id"], "question_index": pending["question_index"],
                    "dispatch_priority": kana_priority} if pending and kana_priority else None)
    return availability, serve, skipped, current, kana_priority, course_priority, normal_kana


def _decide_after_nothing_else(app, pending, read, service, prepared_kana, *,
                               sealed_before, availability, serve, current, token):
    """End branches once neither lane nor consolidation can serve right now."""
    from .practice_round import finished, mark_finished
    # A round with nothing left ends, also when all that remains is
    # course work it could not admit (never a dead "题型已关闭" page).
    left_out = sealed_before and StudyPathRuntimeMixin._sealed_round_left_out(app, current, read)
    if not availability.ready_count and not availability.waiting_count and (not current or left_out):
        mark_finished(app.store)
        if finished(app.store):
            return ExtraOr(_maybe_scope_done(serve, RoundEnd()))
    # Reference-only symbols have no made-up independent audio cards.
    path = _path.route_overview(service)
    learned_only = getattr(serve, "learned_only", False)
    reference = None if learned_only else service.next_reference_entry()
    if reference:
        return Reference(reference["id"])
    elif (availability.waiting_count and availability.next_due_utc
          and (not current or not current.get("due_at_utc")
               or datetime.fromisoformat(availability.next_due_utc)
               < datetime.fromisoformat(current["due_at_utc"]))):
        return ExtraOr(_maybe_scope_done(serve, KanaItem(prepared=token), due=availability.next_due_utc))
    elif current:
        if current.get("type") == "waiting":
            return ExtraOr(_maybe_scope_done(serve, CourseItem(), due=current.get("due_at_utc")))
        return CourseItem()
    elif availability.waiting_count:
        return ExtraOr(_maybe_scope_done(serve, KanaItem(prepared=token), due=availability.next_due_utc))
    elif availability.blocked_count:
        return KanaItem(prepared=token)
    elif not learned_only and not (isinstance(pending, dict) and pending.get("serve_held")) and any(
            e["kind"] == "kana" and e["state"] in {"added", "started"}
            for stage in path["stages"] for unit in stage["units"] for section in unit["sections"]
            for e in section["entries"]):
        return NoKanaKind()
    else:
        # the current route's next section;
        # without one, the other routes' next sections (at most 3).
        return ExtraOr(_maybe_scope_done(serve, RouteEnd(service, path)))


def _next_day0_practice(app, now, *, scope, serve):
    """Retired unrated Day-0 reinforcement hook (0.36.62).

    New content now receives deeper same-day repetition through ordinary rated
    FSRS ``learning_steps`` instead of unrated ``继续``-only exposure cards, so
    every question uses the normal rated study flow and mature ``Hard`` cards
    never re-enter Day-0 loops.
    """
    return None


def _grouped_course_head(app, current, now, read, *, scope, serve):
    """Apply the native trial inside the normal course review already chosen."""
    from .course_operation_group import device_inputs, enabled, review
    from .practice_round import operation_group
    if getattr(serve, "learned_only", False):
        return None
    trial = enabled(app.store)
    group = operation_group(app.store, create=trial)
    if group is None:
        return None
    scope = None if scope is None else frozenset(scope)
    resume = group.pending if group.scope == scope else None
    if not trial and resume is None:
        return None
    audio_ready, system_japanese = device_inputs(app)
    anchor = review(current, resume=resume, audio_ready=audio_ready, system_japanese=system_japanese)
    preference = group.prefer(anchor, scope, audio_ready=audio_ready, system_japanese=system_japanese)
    if anchor is None:
        return None
    if preference is not None:
        candidate = app.learning_store.current(
            app.learning_preferences()["enabled"], now=now, fair_new=True,
            scope_content_ids=scope, projection=read, course_operation=preference,
            skip_teaching_ids=_path.skipped_teaching_ids(app),
        )
        descriptor = preference.eligible(candidate)
        if (candidate is not None and preference.comparable(descriptor)
                and preference.accepts(descriptor)):
            current = candidate
    returning = resume is not None and current["question"]["id"] == resume.question_id
    if not trial and not returning:
        return None
    return {**current, "operation_group_anchor_id": anchor.question_id,
            "operation_group_resume": returning,
            "operation_group_scope": scope, "operation_group_token": group.preview_token(app.store)}


def _intake_preference(app, now, read, *, serve, scope, skipped, current, normal_kana, availability):
    """Set up the optional plan only for native main-lane automatic dispatch."""
    from .adaptive_word_intake import ACTIVE_WINDOW, Intake, OFF, SHORT, recent_limit, setting
    from .practice_round import current_intake_override, word_intake_history
    from .read_only_lessons import retired_ability
    if getattr(serve, "learned_only", False):
        return None
    local = current_intake_override(app.store)
    mode = SHORT if local and local[1] else setting(app.store)
    if mode == OFF:
        return None
    history = word_intake_history(app.store, create=True)
    if history is None:
        return None

    def enabled_abilities():
        from .answer_input import TEXT_MODES
        from .learning_questions import KIND_ABILITIES
        enabled = app.learning_preferences()["enabled"]
        abilities = sorted({KIND_ABILITIES[kind] for kind in enabled if kind in KIND_ABILITIES})
        paused = sorted(TEXT_MODES) if app.learning_store.non_typing_only() else ()
        return enabled, abilities, paused

    def active_words():
        enabled, abilities, paused = enabled_abilities()
        unavailable = app.learning_store.availability(projection=read).unavailable_ids
        for cid in app.store.teaching_queries.active_intake_words(
                now - ACTIVE_WINDOW, now, enabled, enabled_abilities=abilities, paused_inputs=paused,
                retired=retired_ability):
            if cid not in skipped and cid not in unavailable and (serve is None or serve.allows(cid)):
                yield cid

    def difficult_words(members):
        enabled, abilities, paused = enabled_abilities()
        return app.store.teaching_queries.difficult_intake_words(
            members, now - ACTIVE_WINDOW, now, enabled_abilities=abilities, enabled_kinds=enabled,
            paused_inputs=paused, retired=retired_ability)

    def manual_words():
        from .explicit_learning_start import active
        intent = active(app.store)
        if intent:
            for request in (intent, intent.get("pending_start")):
                if request:
                    selected = request.get("selected_entry_id")
                    for entry in request["entries"]:
                        if selected is None or selected == entry["entry_id"]:
                            yield entry["content_id"]

    from .arrangement.sources.candidates import head_member
    reviews = []
    for lane, head in (("course", current), ("kana", normal_kana)):
        if not head or not (priority := head.get("dispatch_priority")) or priority[0] != 3:
            continue
        member = head_member(lane, head)
        if member is not None:
            reviews.append((member, priority))
    kana_due = normal_kana and normal_kana["dispatch_priority"][0] == 3
    return Intake(mode, now, scope, active_words, manual_words, history, tuple(reviews),
                  availability.ready_count if kana_due else 0, difficult_words=difficult_words,
                  pace=lambda: recent_limit(app.store, now))


def _first_word_check(app, current, now, read, *, scope, skipped):
    """One overdue first recall between ordinary reviews, using the full course dispatcher."""
    from .adaptive_word_intake import first_checks
    from .practice_round import promoted
    if not current or current.get("type") != "question" or current.get("result") or current.get("draft"):
        return None
    if current.get("input_recovery") or promoted(app.store):
        return None
    units = first_checks(app.store, now, scope=scope, skipped=skipped, projection=read,
                         focus=current.get("word_focus"))
    if not units:
        return None
    head = app.learning_store.current(app.learning_preferences()["enabled"], now=now,
        fair_new=True, projection=read, first_checks=units, scope_content_ids=scope, skip_teaching_ids=skipped)
    if (head and head.get("type") == "question" and not head.get("input_recovery")
            and not head.get("draft") and not head.get("result") and head["content"]["family"] in ("word", "grammar")):
        if head.get("dispatch_priority", (None,))[0] == 3:
            return head
        return {**head, "service_reason": "first_ability_check", "protected_unassessed_ability": True}
    return None


def _intake_alternative(app, intake, current, now, read, *, scope, allow_wait_override=False):
    """Look for servable work before falling back to the unopened word."""
    if intake is None or not intake.prefers_existing(current):
        return None
    member = current["content"]["id"]
    alternative = app.learning_store.current(
        app.learning_preferences()["enabled"], now=now, fair_new=True,
        scope_content_ids=scope,
        projection=read, avoid_opening_words=True, skip_teaching_ids=_path.skipped_teaching_ids(app),
    )
    if not alternative:
        return None
    if alternative["type"] == "waiting":
        due = alternative.get("due_at_utc")
        if (not allow_wait_override and scope is None and due
                and now < datetime.fromisoformat(due) <= now + intake.wait_horizon):
            return {**alternative, "adaptive_intake_wait": True, "intake_difficult_count": intake.difficult_count,
                    "intake_mode": intake.mode, "intake_active_count": intake.active_count,
                    "intake_due_first": intake.due_first}
        return None
    if alternative["type"] in {"instruction", "question"}:
        content = alternative["content"]
        priority = alternative["dispatch_priority"][0]
        if priority >= 3 and not intake.same_scope(member, content["id"]):
            return None
        if (alternative.get("new_dispatch_continue") or alternative["type"] == "question"
                and (priority <= 3 or content["stage"] in {"bridge", "check"})):
            return alternative
    return None


def _decide_from_lanes(app, pending, now, read, service, prepared_kana, *,
                       scope, rearrange, sealed_before, availability, serve, current,
                       kana_priority, course_priority, normal_kana, protected, share_lane, intake=None,
                       allow_intake=False, opening_review=False, trace=None):
    """Decide from seal onward once pre-lane consolidation (if any) did not take over."""
    from .practice_round import mark_finished, seal
    trace = trace or scheduler_explain.Trace()
    seal(app.store)
    # Proof that the kana head prepared above is still the stored queue:
    # taken after seal (an in-memory step), checked again before reuse.
    token = (PreparedKana.capture(app.store, *prepared_kana) if prepared_kana and not protected else None)
    if protected:
        protected_lane, protected_head = protected
        if protected_lane == "course":
            return CourseItem(selected_current=protected_head)
        selected_question = protected_head["question"]
        return KanaItem(preserve_audio=True,
            first_teaching_targets=protected_head.get('teaching_targets', {(selected_question.content_id, selected_question.script)}))
    # between the two lane heads the one inside the focus scope first (no scope: unchanged).
    from .arrangement.sources.candidates import head_in_scope
    inside = ({} if scope is None else {"inside": (head_in_scope("kana", normal_kana, scope),
                                                   head_in_scope("course", current, scope))})
    if inside.get("inside") == (False, True) and normal_kana:
        # an opened kana teaching block outside the scope goes on, as an opened course block does.
        from .first_teaching_kana import opened_block
        inside["kana_started"] = opened_block(app.store, normal_kana["question"], now)
    course_started = bool(current and current.get("new_dispatch_continue"))
    lane = share_lane or app.store.teaching_queries.choose_lane(kana_priority, course_priority,
                       course_started=course_started, **inside)
    chosen_priority = kana_priority if lane == "kana" else course_priority if lane == "course" else None
    if (not share_lane and not trace.rule and kana_priority and course_priority
            and min(kana_priority[0], course_priority[0]) >= 3
            and inside.get("inside") == (lane == "kana", lane == "course")):
        trace.rule = "scope"
    # Before opening untouched new work (tier >= 4, not started), serve any ready Day-0 interactive reinforcement.
    if (lane in {"kana", "course"} and share_lane is None and chosen_priority is not None
            and chosen_priority[0] >= 4 and not (lane == "course" and (course_started or chosen_priority[1] < 0))):
        day0_head = _next_day0_practice(app, now, scope=scope, serve=serve)
        if day0_head is not None:
            trace.rule = "day0"
            return CourseItem(selected_current=day0_head)
    hold = (_thorough_hold_notice(app, chosen_priority, now, read)
            if lane in {"kana", "course"} and share_lane is None else None)
    if lane == "kana":
        return KanaItem(preserve_audio=True, prepared=token, hold_notice=hold)
    if lane == "course":
        from .study_goal import protected_review
        if opening_review or protected_review(current):
            return CourseItem(selected_current=current, hold_notice=hold)
        # Breadth can explicitly select the course lane. A check in that
        # lane preserves this decision. Protected heads already returned.
        if (course_priority and course_priority[0] == 3 and not scope
                and getattr(app.store, "_study_goal", None)):
            from .study_goal import check_peer
            peer = check_peer(app, current, now, read, _path.skipped_teaching_ids(app))
            if peer is not None:
                trace.rule = "first_check"
                return CourseItem(selected_current=peer, hold_notice=hold)
        first_use = (intake is not None and course_priority and course_priority[0] == 4 and course_priority[1] >= 0
                     and current.get("type") == "question" and current["content"]["family"] == "word"
                     and current["question"].get("ability") == "use" and not course_started)
        if (intake is not None and course_priority and (first_use or (
                course_priority[0] == 3 and not StudyPathRuntimeMixin.study_arrangement(app).dispatcher.active()))):
            check = _first_word_check(app, current, now, read, scope=scope, skipped=_path.skipped_teaching_ids(app))
            if check is not None:
                trace.rule = "first_check" if check.get("protected_unassessed_ability") else ""
                return CourseItem(selected_current=check, hold_notice=hold)
        alternative = _intake_alternative(app, intake, current, now, read, scope=scope,
                                          allow_wait_override=allow_intake)
        if alternative is not None:
            trace.rule = "intake"
            if alternative.get("adaptive_intake_wait"):
                # The optional pause applies to fresh words. Keep the real kana queue's
                # service opportunity, including an earlier deadline during the pause.
                if normal_kana is not None and share_lane is None:
                    return KanaItem(preserve_audio=True, prepared=token, hold_notice=hold)
                due = availability.next_due_utc if availability.waiting_count else None
                if due and now < datetime.fromisoformat(due) < datetime.fromisoformat(alternative["due_at_utc"]):
                    alternative = {**alternative, "due_at_utc": due}
            return CourseItem(selected_current=alternative)
        if intake is not None and share_lane is None and intake.history.last_rated_word:
            from .practice_round import current_intake_override, promoted
            if not promoted(app.store):
                peer = intake.alternate_step(current, lambda peers: app.learning_store.current(
                    app.learning_preferences()["enabled"], now=now, fair_new=True, projection=read,
                    scope_content_ids=scope, only_contents=peers, skip_teaching_ids=_path.skipped_teaching_ids(app)))
                if peer is not None:
                    trace.rule = "alternate"
                    token = (current_intake_override(app.store), intake.mode, intake.history.last_rated_word)
                    return CourseItem(selected_current={**peer, "intake_step": token}, hold_notice=hold)
        grouped = _grouped_course_head(app, current, now, read, scope=scope, serve=serve)
        if grouped and grouped.get("operation_group_resume"):
            trace.rule = "resume"
        elif grouped and grouped["operation_group_anchor_id"] != grouped["question"]["id"]:
            trace.rule = "group"
        return CourseItem(selected_current=grouped, hold_notice=hold)
    # Newly due formal course work outside this frozen round (10-min learning steps, bridge checks,
    # newly opened abilities): re-arrange once and serve it instead of ending the round early.
    due_outside = _ready_due_outside(app, read, now) if rearrange and sealed_before else None
    if due_outside is not None:
        return Rearrange(due_outside)
    if rearrange and sealed_before:
        restored = _ready_pending_outside(app, current, read)
        if restored is not None:
            return Rearrange(restored)
    # teaching that is ready but outside this frozen round.
    outside = _ready_teaching_outside(app, read, serve) if rearrange and sealed_before else None
    after_probe = _teaching_after_probe(app, outside) if outside is not None else None
    if after_probe is not None:
        return Rearrange(after_probe)
    # Before ending the round, serve any ready Day-0 interactive reinforcement question for today's newly learned items.
    day0_head = _next_day0_practice(app, now, scope=scope, serve=serve)
    if day0_head is not None:
        trace.rule = "day0"
        return CourseItem(selected_current=day0_head)
    if outside is not None:
        StudyPathRuntimeMixin.study_arrangement(app).probe_memo.rearranged(outside)
        mark_finished(app.store)
        return RoundEnd()
    return _decide_after_nothing_else(app, pending, read, service, prepared_kana,
                                      sealed_before=sealed_before, availability=availability,
                                      serve=serve, current=current, token=token)


def _fallback_after_empty_consolidation(app, K, pending, now, read, service, prepared_kana, *,
                                        scope, rearrange, sealed_before, after_empty):
    """Continue deciding when a consolidation deck had nothing to serve and paused itself."""
    if scope is _UNREAD:
        scope = StudyPathRuntimeMixin._focus_scope(app)
    availability, serve, _, current, kana_priority, course_priority, normal_kana = _read_dispatch_heads(
        app, K, pending, now, read, scope=scope)
    if after_empty:
        token = PreparedKana.capture(app.store, *prepared_kana) if prepared_kana else None
        return _decide_after_nothing_else(app, pending, read, service, prepared_kana,
                                          sealed_before=sealed_before, availability=availability,
                                          serve=serve, current=current, token=token)
    return _decide_from_lanes(app, pending, now, read, service, prepared_kana,
                              scope=scope, rearrange=rearrange, sealed_before=sealed_before,
                              availability=availability, serve=serve, current=current,
                              kana_priority=kana_priority, course_priority=course_priority,
                              normal_kana=normal_kana, protected=None, share_lane=None)


def decide(app, K, pending, now, read, service, prepared_kana, *, scope=_UNREAD, rearrange=True,
           allow_intake=False, heads=None):
    """The next step of this continue action, with the round's writes made in order; nothing is drawn.

    ``scope``: the focus scope's content the caller read for this action (None: no scope); read here when not given.
    """
    from .first_teaching_dispatch import choose_protected
    from .practice_round import promote_initial, seal, sealed
    if scope is _UNREAD:
        scope = StudyPathRuntimeMixin._focus_scope(app)
    # Sealed before this action: its queueing step could add nothing.
    sealed_before = sealed(app.store)
    if heads is None:
        heads = _read_dispatch_heads(app, K, pending, now, read, scope=scope)
    availability, serve, skipped, current, kana_priority, course_priority, normal_kana = heads
    normal_course = None if current and current.get("input_recovery") else current
    share_lane = None
    intake = _intake_preference(app, now, read, serve=serve, scope=scope, skipped=skipped,
                                current=current, normal_kana=normal_kana, availability=availability)
    from .practice_round import opening_due, record_opening
    from .explicit_learning_start import active as explicit_start
    from .first_teaching_dispatch import free_opening, opening_lesson
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    breadth = arrangement.dispatcher.active()
    # A refresh inside the same round is not a new sitting. Feedback,
    # unfinished answers and a learner's explicit selection retain priority.
    pending_open = opening_due(app.store) and rearrange and not getattr(serve, "learned_only", False)
    intent = explicit_start(app.store) if pending_open else None
    from .study_goal import current as current_goal
    goal = current_goal(app.store)
    # Recreating a queue does not grant another opening turn ahead of a short step.
    opening = (pending_open and (not goal or not goal.revisits)
               and free_opening(current, kana_priority, course_priority, intent=intent))
    from .study_goal import opening_review, review_selection
    review_first = opening and opening_review(current, kana_priority, course_priority, intent=intent)
    trace = scheduler_explain.Trace("opening_review" if review_first else "")
    protected = None
    if opening and breadth and not review_first:
        protected = opening_lesson(app.store, app.learning_store,
            enabled_kinds=app.learning_preferences()["enabled"],
            kana_kinds=K._queue_kinds(app, pending) if pending else (), now=now,
            projection=read, skipped=skipped, scope=scope, lines=arrangement.line_turn(now), intent=intent)
        if protected:
            trace.rule = "opening" if not intent else "protected"
    if (breadth and goal and goal.review_only and not intent
            and not getattr(serve, "learned_only", False)):
        # Keep the independent review inside its frozen group.
        intake = None
        protected = None
        review_first = True
        trace.rule = "review_only"
    if breadth and not protected and not review_first:
        # Breadth first: new content and review share time.
        protected, share_lane = share_dispatch(
            app, K, pending, normal_course, normal_kana, kana_priority, course_priority, now, read, skipped,
            K._queue_kinds(app, pending) if pending else (), scope, rearrange,
            trace=trace, **({"intake": intake} if intake is not None else {}))
        if isinstance(protected, Rearrange):
            return protected
    if isinstance(protected, Consolidate):
        seal(app.store)
        return protected
    if review_first:
        # Earned new-content credit and untouched directions cannot spend
        # the opening review. The regular rule applies again after it.
        intake = None
    elif not breadth:
        # inside 加练 no protected first teaching (new content) is chosen.
        protected = (None if sealed(app.store) or getattr(serve, "learned_only", False)
                     else choose_protected(app.store, app.learning_store, normal_kana, normal_course,
            enabled_kinds=app.learning_preferences()["enabled"],
            kana_kinds=K._queue_kinds(app, pending) if pending else (), now=now, projection=read,
            **({} if scope is None else {"scope": scope})))
        if (protected and protected[0] == "course" and protected[1].get("type") == "instruction"
                and protected[1].get("content", {}).get("id") in skipped):
            protected = None
        if (protected and protected[0] == "course" and intake is not None
                and intake.hold_protected_word(protected[1])):
            protected = None
        if protected:
            trace.rule = "protected"
            protected_lane, protected_head = protected
            if protected_lane == "course":
                promote_initial(app.store, course_id=protected_head["question"]["id"])
            elif pending:
                promote_initial(app.store, session_id=pending["session_id"], question=protected_head["question"])
    step = _decide_from_lanes(app, pending, now, read, service, prepared_kana,
                              scope=scope, rearrange=rearrange, sealed_before=sealed_before,
                              availability=availability, serve=serve, current=current,
                              kana_priority=kana_priority, course_priority=course_priority,
                              normal_kana=normal_kana, protected=protected, share_lane=share_lane,
                              intake=intake, allow_intake=allow_intake, opening_review=review_first, trace=trace)
    if pending_open and isinstance(step, (CourseItem, KanaItem)):
        record_opening(app.store, free=opening)
    if isinstance(step, CourseItem) and not intent and not getattr(serve, "learned_only", False):
        head = step.selected_current or normal_course or {}
        qid = (head.get("question") or {}).get("id")
        selection = review_selection(head, breadth)
        if breadth and protected and head.get("first_teaching_protected"):
            if qid and head.get("type") == "instruction":
                selection = qid, "opening" if opening else "lesson"
            elif qid and head.get("type") == "question":
                selection = qid, "check"
        if selection:
            step = _replace(step, selection=selection)
    explanation = trace.explain(app.store, step, heads, protected)
    if explanation:
        step = _replace(step, explanation=explanation)
    return step


def route_end_view(app, service, path) -> RouteEndView:
    """What 本次学习已保存 shows: the current route's next section; without one, the other routes' (at most 3)."""
    from .arrangement.model import RouteFacts
    from .study_lines import SectionNames
    from .study_path_display import active_route, other_route_rows, route_key
    current = active_route(service)
    shown = path if route_key(current) is None else _path.route_overview(service, current)
    others = other_route_rows(service, current) if not shown.get("next_section") else ()
    # Selection under breadth: the next section first (presenter.end_note is None otherwise), named apart
    # from sections of the same title (study_lines.section_name).
    arrangement = StudyPathRuntimeMixin.study_arrangement(app)
    recommend = getattr(service, "recommend_new", None)
    suggestion = (recommend(shown, route_id=current, kinds=lambda: app.learning_preferences()["enabled"],
                             paused_members=arrangement.review_filter.paused_members) if callable(recommend) else None)
    note = (arrangement.presenter.end_note(RouteFacts.from_overview(shown, name=SectionNames(shown)),
                                            route_id=current)
            if suggestion is None else None)
    if note is not None and not StudyPathRuntimeMixin.offered_section(
            app, note.route_id or current, {"id": note.section_id}):
        note = None   # not a section the learner's filter leaves out
    keyed = bool(route_key(current) or others)
    return RouteEndView(note, (note.route_id or current) if note is not None else None,
                        shown if keyed else path, current, others, keyed, suggestion)


def run_end_action(app, action, widget=None):
    """What an end-page button does when pressed; the method is looked up on the app at that moment."""
    kind = action.kind
    if kind is EndActionKind.NEW_ROUND:
        return app.continue_study_path(widget)
    if kind is EndActionKind.ADD_SECTIONS:
        return StudyPathRuntimeMixin._add_section_note(app, [action.section_id], action.route_id)
    if kind is EndActionKind.PRACTICE_HUB:
        return app.show_practice_hub(widget)
    if kind is EndActionKind.SETTINGS:
        return app.show_settings(widget)
    if kind is EndActionKind.ROUTE_PAGE:
        return app.show_study_path(widget)
    if kind is EndActionKind.HOME:
        return app.leave_learning(widget)
    raise ValueError(f"unknown end-page action {action!r}")


def perform(app, step, *, K=None, read=None) -> bool:
    """Make the one call ``step`` stands for, with ``read`` (this action's read context) for the line entries.

    True, except for a wait whose page could not be shown or whose data moved
    while it was drawn (the action goes on inline), or a consolidation deck
    that could serve nothing (the caller falls through).
    """
    if isinstance(step, (ExtraOr, ScopeDoneOr, KanaItem, Reference, RoundEnd, RouteEnd)):
        from .practice_round import interrupt_operations
        interrupt_operations(app.store)
    if isinstance(step, ExtraOr):
        from .extra_practice_runtime import take_over
        if take_over(app):
            return True
        step = step.fallback
    if isinstance(step, ScopeDoneOr):
        serve = StudyPathRuntimeMixin.study_arrangement(app).serving_now()
        if serve is not None and serve.limits_to_scope:
            within = False
            if step.due:
                from .arrangement.rules.review_filter import waits_within
                from .domain import _utc
                within = waits_within(datetime.fromisoformat(step.due), _utc(None))
            if not within and StudyPathRuntimeMixin._scope_done_instead(app, serve):
                StudyPathRuntimeMixin.show_scope_done(app)
                return True
        step = step.fallback
    if isinstance(step, Stay):
        return True
    if isinstance(step, Rearrange):
        rearrange_round(app, step)
        return True
    if isinstance(step, Consolidate):
        show = K.show_practice_deck if K is not None else type(app).show_practice_deck
        return bool(StudyPathRuntimeMixin._show_consolidation(app, step.items, show))
    if isinstance(step, CourseItem):
        with scheduler_explain.presenting(app, step.explanation):
            app.continue_learning(**({} if step.selected_current is None else {"_selected_current": step.selected_current}),
                                  **({"_selection": step.selection} if step.selection else {}),
                                  _projection=read)
        if step.hold_notice is not None:
            _path.place_enrollment_notice(app, step.hold_notice)
        return True
    if isinstance(step, KanaItem):
        with scheduler_explain.presenting(app, step.explanation):
            app.resume_practice(**({"preserve_audio": True} if step.preserve_audio else {}),
                                **({} if step.first_teaching_targets is None else
                                   {"_first_teaching": True, "_first_teaching_targets": step.first_teaching_targets}),
                                **({} if step.prepared is None else {"_prepared": step.prepared}))
        if step.hold_notice is not None:
            _path.place_enrollment_notice(app, step.hold_notice)
        return True
    if isinstance(step, Reference):
        app.show_study_reference(step.entry_id)
        return True
    if isinstance(step, Failed):
        _path.show_continue_error(app, step.error, title=step.title)
        return True
    if isinstance(step, WaitKanaPlan):
        return _start_kana_wait(app, step)
    if isinstance(step, WaitCourseHead):
        return _start_course_wait(app, step)

    def on_action(action, widget=None):
        return run_end_action(app, action, widget)
    if isinstance(step, (RoundEnd, RouteEnd)):
        from . import study_goal
        if study_goal.drained(app):
            return True
    if isinstance(step, RoundEnd):
        from .extra_practice_runtime import extra_button_rows
        from .home_runtime import round_end_review_line
        from .next_step.display import round_end_model
        from .next_step.ui.end_pages import round_end_page
        due = round_end_review_line(app)
        model = round_end_model(review_line=due)
        next_content = app.learning_next_content_controls()
        extra = extra_button_rows(app)
        app.screen(model.page, model.title,
                   *round_end_page(model, next_content_rows=next_content, extra_rows=extra, on_action=on_action))
        return True
    if isinstance(step, NoKanaKind):
        from .next_step.display import no_kana_kind_model
        from .next_step.ui.end_pages import no_kana_kind_page
        model = no_kana_kind_model()
        app.screen(model.page, model.title, *no_kana_kind_page(model, on_action=on_action))
        return True
    if isinstance(step, RouteEnd):
        from .extra_practice_runtime import extra_button_rows
        from .next_step.display import study_end_model
        from .next_step.ui.end_pages import study_end_page
        view = route_end_view(app, step.service, step.path)
        options = {"recommendation": view.recommendation} if view.recommendation is not None else {}
        next_rows = (app._path_next_controls(view.overview, route_id=view.route_id, others=view.others, **options)
                     if view.keyed else app._path_next_controls(step.path, **options))
        extra = extra_button_rows(app)
        model = study_end_model(view.note, view.note_route_id)
        app.screen(model.page, model.title,
                   *study_end_page(model, next_rows=next_rows, extra_rows=extra, on_action=on_action))
        return True
    raise TypeError(f"unknown next step {step!r}")


def _start_kana_wait(app, step) -> bool:
    """Draw the waiting page and start the kana queue worker; False when the inline path must go on."""
    from .next_step.display import KANA_ASSEMBLY_PAGE
    if not _path.show_continue_wait(app, KANA_ASSEMBLY_PAGE, step.loop):
        return False
    ticket = BackgroundTicket.capture(app.page, app._page_token, app.store)
    step.options["revision"] = ticket.revision
    from .draft_debounce import create_task_awake
    continue_state(app).kana_task = create_task_awake(
        step.loop, finish_kana_wait(app, ticket, step.options, step.attempt))
    return True


def _start_course_wait(app, step) -> bool:
    """Draw the waiting page and start the course-head worker; False when the inline path must go on."""
    from .next_step.display import KANA_ASSEMBLY_PAGE
    if (not _path.show_continue_wait(app, KANA_ASSEMBLY_PAGE, step.loop)
            or tuple(app.store.read_revision()) != step.snapshot.revision):
        return False
    ticket = BackgroundTicket.capture(app.page, app._page_token, app.store)
    resume = CourseCurrentResume(ticket, step.snapshot, step.pending, step.now, step.prepared_kana,
                                 tuple(app.learning_preferences()["enabled"]))
    from .draft_debounce import create_task_awake
    continue_state(app).course_task = create_task_awake(
        step.loop, finish_course_wait(app, resume))
    return True
