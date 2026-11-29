"""Shell runtime coordinator for Settings -> 内容库 state & service cache (Design 13 S7.6b)."""
from __future__ import annotations

from typing import Any

from . import content_library_rules as rules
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
        # Review B-11: library rows count from the home page's AvailabilityView.
        availability = learning.availability if callable(getattr(learning, "availability", None)) else None
        current.service_key = key
        current.service_value = ContentLibraryService(
            app.store,
            word_exists=lookup,
            kana_identities=kana,
            availability=availability,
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
