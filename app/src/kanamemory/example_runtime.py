"""Thin outer runtime bridge for shared & lexical examples (design 13, S7.2).

Holds:
- ``app._example_page``: frozen ``ExamplePageBinding`` snapshotted on ``BackStack``.
- ``app._example_runtime``: mutable ``ExampleRuntimeState`` (cached ExampleStore,
  prewarm flags, waiting placeholders, weak sentence views — never rolled back).

Imports neither Toga nor ui_components nor app. Read-only ``peek_*`` helpers never
mutate an uninitialised object.
"""
from __future__ import annotations

from dataclasses import replace

from .examples.model import ExamplePageBinding, ExampleRuntimeState
from .examples.service import ExampleAppService


# --- Page-bound snapshot accessors ------------------------------------------------------------------------

def peek_page_binding(app) -> ExamplePageBinding | None:
    binding = getattr(app, "_example_page", None)
    return binding if isinstance(binding, ExamplePageBinding) else None


def page_binding(app) -> ExamplePageBinding:
    binding = peek_page_binding(app)
    return binding if binding is not None else ExamplePageBinding()


def _replace_page(app, **changes) -> ExamplePageBinding:
    updated = replace(page_binding(app), **changes)
    app._example_page = updated
    return updated


def detail_state(app):
    binding = peek_page_binding(app)
    return binding.detail_state if binding is not None else None


def set_detail_state(app, state) -> None:
    _replace_page(app, detail_state=state)


def item_examples_state(app):
    binding = peek_page_binding(app)
    return binding.item_examples_state if binding is not None else None


def set_item_examples_state(app, state) -> None:
    _replace_page(app, item_examples_state=state)


def library_state(app):
    binding = peek_page_binding(app)
    return binding.library_state if binding is not None else None


def set_library_state(app, state, query_control) -> None:
    _replace_page(app, library_state=state, library_query_control=query_control)


def library_query_control(app):
    binding = peek_page_binding(app)
    return binding.library_query_control if binding is not None else None


def target_query_control(app):
    binding = peek_page_binding(app)
    return binding.target_query_control if binding is not None else None


def set_target_query_control(app, control) -> None:
    _replace_page(app, target_query_control=control)


def lexical_library_state(app):
    binding = peek_page_binding(app)
    return binding.lexical_library_state if binding is not None else None


def set_lexical_library_state(app, state, query_control, state_control) -> None:
    _replace_page(
        app,
        lexical_library_state=state,
        lexical_query_control=query_control,
        lexical_state_control=state_control,
    )


def lexical_query_control(app):
    binding = peek_page_binding(app)
    return binding.lexical_query_control if binding is not None else None


def lexical_state_control(app):
    binding = peek_page_binding(app)
    return binding.lexical_state_control if binding is not None else None


def set_editor_state(app, *, target, existing, fields, preview) -> None:
    _replace_page(
        app,
        editor_target=target,
        editor_existing=existing,
        editor_fields=fields,
        editor_preview=preview,
    )


def editor_target(app):
    binding = peek_page_binding(app)
    return binding.editor_target if binding is not None else None


def editor_existing(app):
    binding = peek_page_binding(app)
    return binding.editor_existing if binding is not None else None


def editor_fields(app):
    binding = peek_page_binding(app)
    return binding.editor_fields if binding is not None else None


def editor_preview(app):
    binding = peek_page_binding(app)
    return binding.editor_preview if binding is not None else None


def set_exchange_controls(app, json_input, import_preview) -> None:
    _replace_page(app, json_input_control=json_input, import_preview_control=import_preview)


def json_input_control(app):
    binding = peek_page_binding(app)
    return binding.json_input_control if binding is not None else None


def set_json_input_control(app, control) -> None:
    _replace_page(app, json_input_control=control)


def import_preview_control(app):
    binding = peek_page_binding(app)
    return binding.import_preview_control if binding is not None else None


# --- Runtime-scoped state accessors -----------------------------------------------------------------------

def peek_runtime(app) -> ExampleRuntimeState | None:
    rt = getattr(app, "_example_runtime", None)
    return rt if isinstance(rt, ExampleRuntimeState) else None


def runtime(app) -> ExampleRuntimeState:
    rt = peek_runtime(app)
    if rt is None:
        rt = ExampleRuntimeState()
        app._example_runtime = rt
    return rt


def cache_key(app):
    rt = peek_runtime(app)
    return rt.cache_key if rt is not None else None


def invalidate_cache(app) -> None:
    rt = peek_runtime(app)
    if rt is not None:
        rt.cache_key = None
        rt.service = None
        rt.targets_state = None
        rt.access_token = None


def prewarm_running(app) -> bool:
    rt = peek_runtime(app)
    return rt.prewarm_running if rt is not None else False


def set_prewarm_running(app, value: bool) -> bool:
    runtime(app).prewarm_running = bool(value)
    return bool(value)


def set_prewarm_error(app, error_name: str | None) -> None:
    runtime(app).prewarm_error = error_name


def waiting_placeholders(app) -> list:
    rt = peek_runtime(app)
    return rt.waiting_placeholders if rt is not None else []


def enqueue_placeholder(app, entry) -> None:
    runtime(app).waiting_placeholders.append(entry)


def take_waiting_placeholders(app) -> list:
    rt = peek_runtime(app)
    if rt is None:
        return []
    waiting = rt.waiting_placeholders
    rt.waiting_placeholders = []
    return waiting


def sentence_views(app) -> list:
    rt = peek_runtime(app)
    return rt.sentence_views if rt is not None else []


def register_sentence_view(app, ref) -> None:
    rt = runtime(app)
    rt.sentence_views = [r for r in rt.sentence_views if r() is not None] + [ref]


# --- Service & coordination helpers -----------------------------------------------------------------------

def service(app) -> ExampleAppService:
    return ExampleAppService(
        app.store,
        getattr(app, "learning_store", None),
        repo=getattr(app, "repo", None),
    )


def example_store(app):
    return service(app).get_or_build_example_store(runtime(app), app.example_targets_available)


def adopt_example_service(app, repo, state, svc) -> bool:
    return service(app).adopt_prewarmed_service(runtime(app), repo, state, svc)


async def prewarm_examples(app) -> bool:
    """Startup: build the session's ExampleStore on a worker's own connections."""
    from types import MethodType, SimpleNamespace

    from . import example_store as _example_store
    from .backup_activity import is_busy, peek_state
    from .content import ContentRepository
    from .learning_store import LearningStore
    from .practice_worker import run_in_background

    repo = getattr(app, "repo", None)
    store = getattr(app, "store", None)

    def available():
        activity = peek_state(app)
        return (app.store is store and app.repo is repo and not is_busy(app)
                and not getattr(activity, "closing", False) and not getattr(app, "_backup_closing", False))

    if (prewarm_running(app) or cache_key(app) is not None or not isinstance(repo, ContentRepository)
            or store is None or not available()):
        return False
    reference_ids = service(app).prewarm_reference_ids()
    functions = (app.learning_items_available.__func__, app.example_targets_available.__func__)

    def build(content, progress):
        learning = LearningStore(progress)
        state = _example_store.targets_state(progress, learning)
        reader = SimpleNamespace(store=progress, learning_store=learning, repo=content)
        reader.learning_items_available = MethodType(functions[0], reader)
        items = MethodType(functions[1], reader)(reference_ids=reference_ids, views=True)
        return state, _example_store.ExampleStore(progress, learning, items, lexical_review=content.lexical_review).warm()

    set_prewarm_running(app, True)
    try:
        try:
            state, built = await run_in_background(repo, store, build)
        except Exception as exc:  # optional warm-up: the lazy build still works
            set_prewarm_error(app, type(exc).__name__)
            return False
        return available() and app._adopt_example_service(repo, state, built)
    finally:
        set_prewarm_running(app, False)
        if available():
            app._fill_example_placeholders()
        else:
            take_waiting_placeholders(app)


def restore_example_detail(app) -> bool:
    state = detail_state(app)
    if state is None:
        return False
    app._render_example_detail(*state)
    return True


def binding_state(bindings: dict, attr_name: str, legacy_key: str, default=None):
    """Read an example page state from BackStack bindings (supports legacy dicts too)."""
    binding = bindings.get("_example_page")
    if isinstance(binding, ExamplePageBinding):
        val = getattr(binding, attr_name, None)
        if val is not None:
            return val
    return bindings.get(legacy_key, default)
