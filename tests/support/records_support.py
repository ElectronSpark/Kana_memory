"""Test helpers for ability-level learning records runtime state (Design 13 S7.6b)."""
from __future__ import annotations

from typing import Any

from kanamemory import records_runtime


def records_offset(app: Any) -> int:
    return records_runtime.offset(app)
