"""Thin outer runtime bridge for retention checks and diagnostics.

Holds:
- ``app._retention_page``: frozen ``RetentionPageBinding`` snapshotted by ``BackStack``.
- ``app._retention_runtime``: mutable ``RetentionRuntimeState`` (timer, tick, background/pause,
  debouncers, episode_id — never rolled back by ``BackStack``).

Imports neither Toga nor ui_components nor app. Read-only ``peek_*`` helpers never
mutate an uninitialised object (e.g. bare test SimpleNamespace in ``go_back``).
"""
from __future__ import annotations

from dataclasses import replace

from .retention.model import RetentionPageBinding, RetentionRuntimeState
from .retention.service import RetentionService


# --- Page-bound snapshot accessors ------------------------------------------------------------------------

def peek_page_binding(app) -> RetentionPageBinding | None:
    binding = getattr(app, "_retention_page", None)
    return binding if isinstance(binding, RetentionPageBinding) else None


def page_binding(app) -> RetentionPageBinding:
    binding = peek_page_binding(app)
    return binding if binding is not None else RetentionPageBinding()


def _replace_page(app, **changes) -> RetentionPageBinding:
    updated = replace(page_binding(app), **changes)
    app._retention_page = updated
    return updated


def retention_context(app) -> dict | None:
    binding = peek_page_binding(app)
    if binding is not None and binding.retention_context is not None:
        return binding.retention_context
    return None


def set_retention_context(app, context: dict | None) -> dict | None:
    _replace_page(app, retention_context=context)
    return context


def diagnostic_scope(app) -> dict | None:
    binding = peek_page_binding(app)
    if binding is not None and binding.diagnostic_scope is not None:
        return binding.diagnostic_scope
    return None


def set_diagnostic_scope(app, context: dict | None) -> dict | None:
    _replace_page(app, diagnostic_scope=context)
    return context


def diagnostic_context(app) -> dict | None:
    binding = peek_page_binding(app)
    if binding is not None and binding.diagnostic_context is not None:
        return binding.diagnostic_context
    return None


def set_diagnostic_context(app, context: dict | None) -> dict | None:
    _replace_page(app, diagnostic_context=context)
    return context


def diagnostic_dialogue(app) -> dict | None:
    binding = peek_page_binding(app)
    if binding is not None and binding.diagnostic_dialogue is not None:
        return binding.diagnostic_dialogue
    return None


def set_diagnostic_dialogue(app, view: dict | None) -> dict | None:
    _replace_page(app, diagnostic_dialogue=view)
    return view


# --- Runtime-scoped state accessors -----------------------------------------------------------------------

def peek_runtime(app) -> RetentionRuntimeState | None:
    rt = getattr(app, "_retention_runtime", None)
    return rt if isinstance(rt, RetentionRuntimeState) else None


def runtime(app) -> RetentionRuntimeState:
    rt = peek_runtime(app)
    if rt is None:
        rt = RetentionRuntimeState()
        app._retention_runtime = rt
    return rt


def retention_episode_id(app) -> str | None:
    rt = peek_runtime(app)
    return rt.retention_episode_id if rt is not None else None


def set_retention_episode_id(app, episode_id: str | None) -> str | None:
    runtime(app).retention_episode_id = episode_id
    return episode_id


def diagnostic_timer(app):
    rt = peek_runtime(app)
    return rt.diagnostic_timer if rt is not None else None


def set_diagnostic_timer(app, handle) -> None:
    runtime(app).diagnostic_timer = handle


def diagnostic_tick_at(app) -> float | None:
    rt = peek_runtime(app)
    return rt.diagnostic_tick_at if rt is not None else None


def set_diagnostic_tick_at(app, timestamp: float | None) -> float | None:
    runtime(app).diagnostic_tick_at = timestamp
    return timestamp


def diagnostic_background(app) -> bool:
    rt = peek_runtime(app)
    return rt.diagnostic_background if rt is not None else False


def set_diagnostic_background(app, value: bool) -> bool:
    runtime(app).diagnostic_background = bool(value)
    return bool(value)


def diagnostic_pause_at(app) -> float | None:
    rt = peek_runtime(app)
    return rt.diagnostic_pause_at if rt is not None else None


def set_diagnostic_pause_at(app, timestamp: float | None) -> float | None:
    runtime(app).diagnostic_pause_at = timestamp
    return timestamp


def scope_draft(app):
    rt = peek_runtime(app)
    return rt.scope_draft if rt is not None else None


def set_scope_draft(app, debouncer):
    runtime(app).scope_draft = debouncer
    return debouncer


def dialogue_draft(app):
    rt = peek_runtime(app)
    return rt.dialogue_draft if rt is not None else None


def set_dialogue_draft(app, debouncer):
    runtime(app).dialogue_draft = debouncer
    return debouncer


# --- Service & coordination helpers -----------------------------------------------------------------------

def service(app) -> RetentionService:
    examples_factory = getattr(app, "example_store", None)
    material_factory = getattr(app, "material_study", None)
    checks_factory = getattr(app, "retention_checks", None)
    diagnostics_factory = getattr(app, "diagnostics", None)
    diagnostic_ai_factory = getattr(app, "diagnostic_ai", None)
    scope_forms_factory = getattr(app, "scope_forms", None)
    return RetentionService(
        app.store,
        getattr(app, "learning_store", None),
        repo=getattr(app, "repo", None),
        examples_factory=examples_factory if callable(examples_factory) else None,
        material_study_factory=material_factory if callable(material_factory) else None,
        checks_factory=checks_factory if callable(checks_factory) else None,
        diagnostics_factory=diagnostics_factory if callable(diagnostics_factory) else None,
        diagnostic_ai_factory=diagnostic_ai_factory if callable(diagnostic_ai_factory) else None,
        scope_forms_factory=scope_forms_factory if callable(scope_forms_factory) else None,
    )


def cancel_visit_retry(app):
    rt = peek_runtime(app)
    if rt is not None and rt.visit_retry is not None:
        rt.visit_retry.cancel()
        rt.visit_retry = None


def record_foreground_visit(app):
    """A locked activity stamp must not interrupt restoring an answer or a diagnostic timer."""
    from .draft_debounce import call_later_awake, is_database_locked
    from .diagnostic_events import record_error

    rt = runtime(app)
    store = app.store

    def write():
        try:
            service(app).record_visit()
        except Exception as error:
            if not is_database_locked(error):
                raise
            record_error("retention_visit", "save", error)
            return False
        return True

    # If foreground draft recovery is still blocked, avoid a second SQLite timeout on the UI thread.
    draft = getattr(app, "_learning_draft", None)
    if not (draft and draft.pending_count) and write():
        return
    loop = getattr(app, "loop", None)
    if not callable(getattr(loop, "call_later", None)):
        return

    def retry():
        if rt.visit_retry is not handle:
            return
        rt.visit_retry = None
        if not rt.diagnostic_background and app.store is store:
            write()  # Once only. A later foreground transition records its own visit.

    handle = call_later_awake(loop, 2.0, retry)
    rt.visit_retry = handle


def make_retention_checks(app):
    from .retention_check import RetentionCheckStore
    return RetentionCheckStore(app.store)


def make_diagnostics(app):
    from .retention_session import DiagnosticStore
    return DiagnosticStore(app.store, app.learning_store, repo=app.repo, examples=app.example_store())


def make_scope_forms(app):
    from .retention_scope_form import ScopeFormStore
    return ScopeFormStore(app.store)


def has_active_diagnostic(app) -> bool:
    return isinstance(app.store.get_setting("retention_active_v2", None), str)


def _diagnostic_receipt(ctx):
    if not ctx:
        return None
    row = ctx.get("row") or {}
    question = row.get("question") or {}
    key = (ctx.get("episode"), row.get("id"), question.get("id"))
    if not all(key) or not row.get("result"):
        return None
    return (*key, row["result"])


def restoring_diagnostic_result(app) -> bool:
    rt = peek_runtime(app)
    return (rt is not None and rt.returning_verdict is not None
            and rt.returning_verdict == _diagnostic_receipt(diagnostic_context(app)))


def restore_running_page(app) -> bool:
    ctx = diagnostic_context(app)
    if ctx is None:
        return False
    if app.page == "diagnostic_dialogue":
        app.show_diagnostic_dialogue(ctx["episode"], ctx["row"]["id"])
    elif app.page == "diagnostic_feedback":
        # Rebuild from storage as usual. Only the same saved verdict is a return.
        rt = runtime(app)
        previous = rt.returning_verdict
        rt.returning_verdict = _diagnostic_receipt(ctx)
        try:
            app.continue_diagnostic(ctx["episode"])
        finally:
            rt.returning_verdict = previous
    else:
        app.continue_diagnostic(ctx["episode"])
    return True


def return_home(app) -> None:
    app._returning_home = True
    try:
        app.show_home()
    finally:
        app._returning_home = False


def make_page_draft_debouncer(app, slot: str, flush):
    """Ensure a debouncer stored on RetentionRuntimeState (no attribute added to app)."""
    from .draft_debounce import DraftDebouncer
    getter = scope_draft if slot == "scope" else dialogue_draft
    setter = set_scope_draft if slot == "scope" else set_dialogue_draft
    draft = getter(app)
    if draft is not None:
        return draft
    loop = getattr(app, "loop", None)
    if loop is None or not callable(getattr(loop, "call_later", None)):
        return None
    return setter(app, DraftDebouncer(loop.call_later, flush))
