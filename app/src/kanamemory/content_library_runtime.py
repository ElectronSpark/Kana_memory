"""Shell runtime coordinator for Settings -> 内容库 state & service cache."""
from __future__ import annotations

from typing import Any

from . import content_library_rules as rules
from . import speech_lifecycle
from .content_library.model import ContentLibraryState
from .content_library.service import ContentLibraryAppService
from .content_library_service import ContentLibraryService


def peek_state(app: Any) -> ContentLibraryState | None:
    return getattr(app, "_content_library_state", None)


def state(app: Any) -> ContentLibraryState:
    current = peek_state(app)
    if current is None:
        current = ContentLibraryState()
        app._content_library_state = current
    return current


def _registry_saved(app, owner, saved):
    try:
        speech_lifecycle.registry_saved(app, owner, saved)
    finally:
        if owner.store is app.store:
            from .speaking.opt_in import retire_context
            retire_context(app)


def service(app: Any) -> ContentLibraryService:
    current = state(app)
    key = id(app.store)
    if current.service_value is None or current.service_key != key:
        repo = getattr(app, "repo", None)
        lookup = (lambda word_id: repo.get_word(word_id)) if repo is not None and hasattr(repo, "get_word") else None
        kana = (
            (lambda: rules.kana_identities_of(repo.kana_list()))
            if repo is not None and hasattr(repo, "kana_list")
            else None
        )
        learning = getattr(app, "learning_store", None)
        # Library rows count from the home page's AvailabilityView.
        availability = learning.availability if callable(getattr(learning, "availability", None)) else None
        current.service_key = key
        current.service_value = ContentLibraryService(
            app.store,
            word_exists=lookup,
            kana_identities=kana,
            availability=availability,
            on_registry_saved=lambda owner, saved: _registry_saved(app, owner, saved),
        )
    return current.service_value


def app_service(app: Any) -> ContentLibraryAppService:
    return ContentLibraryAppService(app.content_library_service())


def inspection(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.inspection is not None:
        return current.inspection
    return getattr(app, "_content_library_inspection", None)


def differences(app: Any) -> dict[str, Any] | None:
    current = peek_state(app)
    if current is not None and current.differences is not None:
        return current.differences
    return getattr(app, "_content_library_differences", None)


def set_inspection(app: Any, insp: Any, diff: dict[str, Any] | None) -> None:
    current = state(app)
    current.inspection = insp
    current.differences = diff


def set_differences(app: Any, diff: dict[str, Any] | None) -> None:
    state(app).differences = diff


def clear_inspection(app: Any) -> Any:
    current = state(app)
    insp = current.inspection if current.inspection is not None else getattr(app, "_content_library_inspection", None)
    current.inspection = None
    current.differences = None
    if hasattr(app, "_content_library_inspection"):
        app._content_library_inspection = None
    if hasattr(app, "_content_library_differences"):
        app._content_library_differences = None
    return insp


def switches(app: Any) -> dict[str, Any]:
    current = peek_state(app)
    if current is not None:
        return current.switches
    return {}


def set_switches(app: Any, mapping: dict[str, Any]) -> None:
    state(app).switches = dict(mapping)


def request_active(app: Any) -> bool:
    current = peek_state(app)
    return bool(
        (current.request_active if current is not None else False)
        or getattr(app, "_content_library_request", False)
    )


def set_request_active(app: Any, value: bool) -> None:
    state(app).request_active = bool(value)
    if hasattr(app, "_content_library_request"):
        app._content_library_request = bool(value)


def reverting(app: Any) -> bool:
    current = peek_state(app)
    return bool(current.reverting) if current is not None else False


def set_reverting(app: Any, value: bool) -> None:
    state(app).reverting = bool(value)


def version_view(app: Any, library_id: str | None = None) -> tuple[str | None, str, bool, bool, set[str]]:
    current = state(app)
    if library_id is not None and library_id != current.version_library_id:
        current.version_library_id = library_id
        current.version_batch_mode = False
        current.version_selected = set()
    return (
        current.version_library_id,
        current.version_sort_mode,
        current.version_descending,
        current.version_batch_mode,
        set(current.version_selected),
    )


def set_version_sort(app: Any, mode: str) -> None:
    if mode in rules.VERSION_SORT_MODES:
        state(app).version_sort_mode = mode


def toggle_version_direction(app: Any) -> None:
    current = state(app)
    current.version_descending = not current.version_descending


def toggle_version_batch(app: Any) -> None:
    current = state(app)
    current.version_batch_mode = not current.version_batch_mode
    if not current.version_batch_mode:
        current.version_selected = set()


def set_version_selected(app: Any, keys: set[str]) -> None:
    state(app).version_selected = set(keys)


def toggle_version_selected(app: Any, version_key: str) -> None:
    current = state(app)
    if version_key in current.version_selected:
        current.version_selected.remove(version_key)
    else:
        current.version_selected.add(version_key)


def clear_version_batch(app: Any) -> None:
    current = state(app)
    current.version_batch_mode = False
    current.version_selected = set()
