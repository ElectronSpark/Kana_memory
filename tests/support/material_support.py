"""Test seam for material study / reference / share page & runtime state (design 13, S7.3)."""
from __future__ import annotations

from kanamemory import material_runtime as _mat_rt


def ability_controls(app):
    return _mat_rt.ability_controls(app)


def admission_controls(app):
    return _mat_rt.admission_controls(app)


def file_busy(app) -> bool:
    return _mat_rt.file_busy(app)
