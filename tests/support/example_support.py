"""Test seam for example & lexical-example page/runtime state (design 13, S7.2).

Backed by ``kanamemory.example_runtime`` (``app._example_page`` and
``app._example_runtime``) after the S7.2 production switch.
"""
from __future__ import annotations

from kanamemory import example_runtime as _example_rt
from kanamemory.examples.model import ExamplePageBinding


def detail_state(app):
    return _example_rt.detail_state(app)


def editor_fields(app):
    return _example_rt.editor_fields(app)


def editor_preview(app):
    return _example_rt.editor_preview(app)


def json_input(app):
    return _example_rt.json_input_control(app)


def set_json_input(app, control):
    _example_rt.set_json_input_control(app, control)
    return control


def import_preview(app):
    return _example_rt.import_preview_control(app)


def lexical_query(app):
    return _example_rt.lexical_query_control(app)


def lexical_state(app):
    return _example_rt.lexical_state_control(app)


def cache_key(app):
    return _example_rt.cache_key(app)


def invalidate_cache(app):
    _example_rt.invalidate_cache(app)


def prewarm_running(app):
    return _example_rt.prewarm_running(app)


def set_prewarm_running(app, value: bool):
    return _example_rt.set_prewarm_running(app, value)


def waiting_placeholders(app):
    return _example_rt.waiting_placeholders(app)


def sentence_views(app):
    return _example_rt.sentence_views(app)


def detail_bindings(state) -> dict:
    """Build a BackStack PageState.bindings dict for an example_detail page."""
    return {"_example_page": ExamplePageBinding(detail_state=state)}
