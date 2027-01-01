"""Test seam for AI service and material budget settings (Design 13 S7.5a).

Reads page/runtime controls through ``ai_settings_runtime`` when active and falls
back to legacy attributes on minimal test doubles.
"""
from __future__ import annotations

try:
    from kanamemory import ai_settings_runtime as _rt
except ImportError:  # Before S7.5a lands.
    _rt = None


def _runtime(app):
    return None if _rt is None else _rt.peek_runtime(app)


def _page(app):
    return None if _rt is None else _rt.peek_page(app)


def _control(app, rt_attr, legacy_attr, *, from_page=False):
    if from_page:
        page = _page(app)
        if page is not None:
            value = getattr(page, rt_attr, None)
            if value is not None:
                return value
    rt = _runtime(app)
    if rt is not None:
        value = getattr(rt, rt_attr, None)
        if value is not None:
            return value
    return getattr(app, legacy_attr, None)


def preset_input(app):
    return _control(app, "preset_input", "ai_preset_input")


def protocol_input(app):
    return _control(app, "protocol_input", "ai_protocol_input")


def url_input(app):
    return _control(app, "url_input", "ai_url_input")


def auth_input(app):
    return _control(app, "auth_input", "ai_auth_input")


def format_input(app):
    return _control(app, "format_input", "ai_format_input")


def model_input(app):
    return _control(app, "model_input", "ai_model_input", from_page=True)


def tutor_model_input(app):
    return _control(app, "tutor_model_input", "ai_tutor_model_input", from_page=True)


def model_picker(app):
    return _control(app, "model_picker", "ai_model_picker")


def tutor_model_picker(app):
    return _control(app, "tutor_model_picker", "ai_tutor_model_picker")


def key_input(app):
    return _control(app, "key_input", "ai_key_input")


def connection_label(app):
    return _control(app, "connection_label", "ai_connection_label", from_page=True)


def discovery_label(app):
    return _control(app, "discovery_label", "ai_discovery_label")


def fetch_button(app):
    return _control(app, "fetch_button", "ai_fetch_button")


def models_running(app):
    rt = _runtime(app)
    if rt is not None:
        return bool(rt.models_running)
    return bool(getattr(app, "_ai_models_running", False))


def budget_config(app):
    page = _page(app)
    if page is not None and page.budget_config is not None:
        return page.budget_config
    return getattr(app, "_material_budget_config", None)


def budget_fields(app):
    page = _page(app)
    if page is not None and page.budget_fields is not None:
        return page.budget_fields
    return getattr(app, "_material_budget_fields", None)


def budget_status(app):
    page = _page(app)
    if page is not None and page.budget_status is not None:
        return page.budget_status
    return getattr(app, "_material_budget_status", None)
