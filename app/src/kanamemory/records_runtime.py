"""Shell runtime coordinator for learning records panel & paging state (Design 13 S7.6b)."""
from __future__ import annotations

from typing import Any

from .records.model import RecordsState
from .records.service import RecordsService


def peek_state(app: Any) -> RecordsState | None:
    return getattr(app, "_records_state", None)


def state(app: Any) -> RecordsState:
    current = peek_state(app)
    if current is None:
        current = RecordsState(
            panel=getattr(app, "_learning_records_panel", None),
            offset=int(getattr(app, "_learning_records_offset", 0)),
        )
        app._records_state = current
    return current


def service(app: Any) -> RecordsService:
    return RecordsService(app.store, app.learning_store)


def bind_panel(app: Any, panel: Any) -> None:
    state(app).panel = panel


def is_active(app: Any, panel: Any) -> bool:
    current = peek_state(app)
    return getattr(app, "page", None) == "learning_records" and current is not None and current.panel is panel


def offset(app: Any) -> int:
    current = peek_state(app)
    if current is not None:
        return current.offset
    return int(getattr(app, "_learning_records_offset", 0))


def set_offset(app: Any, value: int) -> None:
    state(app).offset = value
