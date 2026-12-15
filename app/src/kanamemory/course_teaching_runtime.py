"""The teaching steps of the course line (讲解与引导) on the app side: the session the app keeps, what a
teaching head becomes, and opening a new scope (probe first).

What the line holds while it teaches — the lesson, the guide question, any
retained familiarity state and the course step settled on last — is one
TeachingSession on the app, reached only through this module. It is replaced,
never edited, when a field of it is assigned (the set_* functions). A page
kept for Back therefore holds the session of its own moment.

decide_teaching asks the service (course_line.teaching) what a teaching head
becomes — the service makes the writes of that decision — and
perform_teaching makes the one call the answer stands for: a stop page (drawn
by course_line.ui.teaching_pages from a display model), the batch
introduction, opening a new scope (probe first), or one of the two pages the
app's own builders still assemble (the guide page and the introduction page).

This module reads the app object and imports neither Toga nor the control
components nor the app module; every page method and line entry is looked up
on the app object at the moment of the call, and the page module is imported
at call time.
"""
from __future__ import annotations

from dataclasses import replace

from .course_line import teaching_display
from .course_line.teaching import CourseTeaching
from .course_line.teaching_model import (BatchOwns, Guide, GuideBlocked, GuidePaused, GuideSkipped, GuideUnavailable,
                                         Introduce, MaterialNotReady, OpenAbility, OpenNewScope, ScopeError, ScopeProbe,
                                         ScopeTeach, ScopeWait, TeachingActionKind, TeachingSession)


def teaching_session(app) -> TeachingSession:
    """The teaching session of the app (an empty one before the line taught anything)."""
    return getattr(app, "_course_teaching", None) or TeachingSession()


def assign(app, **fields) -> None:
    """Assign fields of the session: the app gets a NEW session with them (the one before is left as it was,
    for whatever page still holds it)."""
    app._course_teaching = replace(teaching_session(app), **fields)


def item(app):
    """The lesson the teaching pages are about (None: none)."""
    return teaching_session(app).item


def set_item(app, value) -> None:
    assign(app, item=value)


def guide(app):
    """The frozen guide question on the guide page (None: none)."""
    return teaching_session(app).guide


def set_guide(app, value) -> None:
    assign(app, guide=value)


def familiarity(app):
    """Retained familiarity state for feedback capture (None when unused)."""
    return teaching_session(app).familiarity


def set_familiarity(app, value) -> None:
    assign(app, familiarity=value)


def head(app):
    """The course step the line settled on last (None: it ended the round, or nothing was settled yet)."""
    return teaching_session(app).head


def set_head(app, value) -> None:
    assign(app, head=value)


def guide_context(app):
    return getattr(app, "_learning_guide_context", None)


def set_guide_context(app, context) -> None:
    app._learning_guide_context = context


def guide_result(app):
    return getattr(app, "_learning_guide_result", None)


def set_guide_result(app, result) -> None:
    app._learning_guide_result = result


def _fair_new(app):
    from .new_dispatch import enabled
    return enabled(app)


def _record_error(*args):
    from .diagnostic_events import record_error
    return record_error(*args)


def service(app) -> CourseTeaching:
    """The teaching service over this app's stores, built for one call (nothing is kept)."""
    return CourseTeaching(app.learning_store, app.store,
                          enabled_kinds=lambda: app.learning_preferences()["enabled"],
                          fair_new=lambda: _fair_new(app), record_error=_record_error)


# --- what a teaching head becomes ---------------------------------------------------------------------------------

def background_answers(app, word_ids):
    """Read independent answers for the words linked to this lesson's examples."""
    return app.learning_store.queries.word_background_answers(word_ids)


def teaching_page_active(app, page):
    """Bind to this drawing's teaching session, including when returning from a detail page."""
    session, store = teaching_session(app), app.store
    return lambda: app.page == page and app.store is store and teaching_session(app) is session


def decide_teaching(app, lesson):
    """What the teaching head ``lesson`` becomes (a value of course_line.teaching_model); the session holds the
    lesson and the guide question from the moments the decision reaches them. A guide question comes with a
    new, empty result column for its page."""
    def keep(**fields):
        assign(app, **fields)
        if "guide" in fields:
            app._learning_guide_result = app._new_guide_result()
    return service(app).step(lesson, keep)


def _on_action(app):
    def on_action(action, widget=None):
        return run_teaching_action(app, action, widget)
    return on_action


def perform_teaching(app, step) -> None:
    """Make the one call the teaching step stands for."""
    if isinstance(step, OpenAbility):
        app.open_batch_ability(step.item)
        return
    if isinstance(step, BatchOwns):
        app.show_intro_batch()
        return
    if isinstance(step, OpenNewScope):
        app.open_new_learning_scope(step.item)
        return
    if isinstance(step, Guide):
        app._draw_learning_guide(step)
        return
    if isinstance(step, GuideSkipped):
        app.continue_added_learning()
        return
    if isinstance(step, Introduce):
        app._draw_learning_intro(step)
        return
    from .course_line.ui import teaching_pages
    if isinstance(step, GuideBlocked):
        replacement = app._learning_replacement_controls(item=step.item)
        next_content = app.learning_next_content_controls()
        model = teaching_display.guide_blocked_model(step.item)
        app.screen(model.page, model.title,
                   *teaching_pages.guide_blocked_page(model, replacement_rows=replacement,
                                                      next_content_rows=next_content, on_action=_on_action(app)))
        return
    if isinstance(step, MaterialNotReady):
        model = teaching_display.material_not_ready_model(step.item, missing=step.missing)
        app.screen(model.page, model.title, *teaching_pages.material_not_ready_page(model, on_action=_on_action(app)))
        return
    if isinstance(step, GuidePaused):
        model = teaching_display.guide_paused_model()
        app.screen(model.page, model.title, *teaching_pages.guide_paused_page(model, on_action=_on_action(app)))
        return
    if isinstance(step, GuideUnavailable):
        show_guide_unavailable(app, step.item)
        return
    raise TypeError(f"unknown teaching step {step!r}")


def open_new_scope(app, lesson) -> None:
    """Probe first (design 02 section 4, 2026-11-21): open a scope that has no profile yet."""
    outcome = service(app).open_new_scope(lesson)
    if isinstance(outcome, ScopeError):
        app.alert(outcome.message)
        return
    if isinstance(outcome, ScopeProbe):
        set_head(app, outcome.head)
        app.show_learning_question(outcome.head)
        return
    if isinstance(outcome, ScopeTeach):
        app.show_learning_instruction(outcome.item)
        return
    if isinstance(outcome, ScopeWait):
        skipped = getattr(app, "_guide_skipped_ids", None)
        if not isinstance(skipped, set):
            skipped = app._guide_skipped_ids = set()
        # Process-local, per scope: the lesson's other work goes on; after a restart it is tried again.
        skipped.add((outcome.content_id, outcome.instruction_scope))
    app.continue_added_learning()


def show_guide_unavailable(app, lesson) -> None:
    """No guided example can be built: say why and offer a way forward. Its two ways forward count only on
    this very drawing of the page."""
    from .course_line.ui import teaching_pages
    content_id, scope = lesson["id"], lesson.get("instruction_scope")
    page = [None]

    def here():
        return app.page == teaching_display.WAIT_PAGE and app._page_token == page[0]

    def on_action(action, widget=None):
        if action.kind is TeachingActionKind.START_PRACTICE:
            if not here():
                return None
            try:
                service(app).bridge_without_guide(content_id, scope)
            except (ValueError, KeyError) as exc:
                view.status.text = teaching_display.NOT_SAVED + str(exc)
                return None
            return app.continue_added_learning()
        if action.kind is TeachingActionKind.SKIP_ITEM:
            if not here():
                return None
            skipped = getattr(app, "_guide_skipped_ids", None)
            if not isinstance(skipped, set):
                skipped = app._guide_skipped_ids = set()
            # Process-local: after a restart this item is offered again.
            skipped.add(content_id)
            return app.continue_added_learning()
        return run_teaching_action(app, action, widget)

    model = teaching_display.guide_unavailable_model(lesson)
    view = teaching_pages.guide_unavailable_page(model, on_action=on_action)
    app.screen(model.page, model.title, *view.children)
    page[0] = app._page_token


def run_teaching_action(app, action, widget=None):
    """Make the call a button of a stop page stands for (TeachingAction's docstring)."""
    kind = action.kind
    if kind is TeachingActionKind.LEAVE:
        return app.leave_learning(widget)
    if kind is TeachingActionKind.HOME:
        return app.show_home(widget)
    if kind is TeachingActionKind.DETAIL:
        return app.show_learning_detail(action.item)
    if kind is TeachingActionKind.CONTINUE_OTHER:
        return app.continue_added_learning(widget)
    if kind is TeachingActionKind.LEARNING_SETTINGS:
        return app.show_learning_settings(widget)
    raise ValueError(f"unknown teaching action {action!r}")
