"""Test helpers for Settings -> 内容库 runtime state inspection (Design 13 S7.6b)."""
from __future__ import annotations

from typing import Any

from kanamemory import content_library_runtime


def inspection(app: Any) -> Any:
    return content_library_runtime.inspection(app)


def differences(app: Any) -> dict[str, Any] | None:
    return content_library_runtime.differences(app)


def switches(app: Any) -> dict[str, Any]:
    return content_library_runtime.switches(app)


def set_request_active(app: Any, active: bool) -> None:
    content_library_runtime.set_request_active(app, active)
