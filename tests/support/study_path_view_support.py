"""Test seam for study path browse, detail, reference & notes views (Design 13 S7.6c)."""
from __future__ import annotations

from kanamemory import study_path_view_runtime as _rt


def current_unit(app):
    return _rt.current_unit(app)


def current_section_id(app):
    return _rt.current_section_id(app)


def current_reference_entry_id(app):
    return _rt.current_reference_entry_id(app)


def clear_reference_entry_id(app):
    _rt.bind_reference(app, None)


def is_adding(app):
    return _rt.is_adding(app)
