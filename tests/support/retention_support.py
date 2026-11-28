"""Test seam for retention-check and diagnostic page/runtime state (design 13, S7.1).

Backed by ``kanamemory.retention_runtime`` (``app._retention_page`` and
``app._retention_runtime``) after the S7.1 production switch.
"""
from __future__ import annotations

from kanamemory import retention_runtime as _ret_rt
from kanamemory.retention.model import RetentionPageBinding

_UNSET = object()


def retention_context(app):
    return _ret_rt.retention_context(app)


def set_retention_context(app, value):
    return _ret_rt.set_retention_context(app, value)


def diagnostic_scope(app):
    return _ret_rt.diagnostic_scope(app)


def set_diagnostic_scope(app, value):
    return _ret_rt.set_diagnostic_scope(app, value)


def diagnostic_context(app):
    return _ret_rt.diagnostic_context(app)


def set_diagnostic_context(app, value):
    return _ret_rt.set_diagnostic_context(app, value)


def diagnostic_dialogue(app):
    return _ret_rt.diagnostic_dialogue(app)


def set_diagnostic_dialogue(app, value):
    return _ret_rt.set_diagnostic_dialogue(app, value)


def diagnostic_tick_at(app):
    return _ret_rt.diagnostic_tick_at(app)


def set_diagnostic_tick_at(app, value):
    return _ret_rt.set_diagnostic_tick_at(app, value)


def diagnostic_bindings(*, scope=_UNSET, context=_UNSET, dialogue=_UNSET) -> dict:
    """Build a BackStack PageState.bindings dict for a diagnostic page."""
    return {
        "_retention_page": RetentionPageBinding(
            diagnostic_scope=None if scope is _UNSET else scope,
            diagnostic_context=None if context is _UNSET else context,
            diagnostic_dialogue=None if dialogue is _UNSET else dialogue,
        )
    }
