"""Outer thin runtime binding for AI service & budget settings (Design 13 S7.5a).

Holds no Toga, ``ui_components``, or ``app`` imports. All ``peek_*`` helpers are
strictly read-only so back navigation or test introspection never causes lazy
attribute writes.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from .ai_connection import credential_slot, load_connection
from .ai_credentials import DeviceSecrets
from .ai_settings.model import (
    AISettingsPageBinding,
    AISettingsRuntimeState,
    CONNECTION_SETTING,
)
from .ai_settings.service import AISettingsAppService

_RUNTIME_ATTR = "_ai_settings_runtime"
_PAGE_ATTR = "_ai_settings_page"


def peek_runtime(app: Any) -> AISettingsRuntimeState | None:
    value = getattr(app, _RUNTIME_ATTR, None)
    return value if isinstance(value, AISettingsRuntimeState) else None


def runtime(app: Any) -> AISettingsRuntimeState:
    value = peek_runtime(app)
    if value is None:
        value = AISettingsRuntimeState()
        setattr(app, _RUNTIME_ATTR, value)
    return value


def peek_page(app: Any) -> AISettingsPageBinding | None:
    value = getattr(app, _PAGE_ATTR, None)
    return value if isinstance(value, AISettingsPageBinding) else None


def set_page(app: Any, binding: AISettingsPageBinding) -> AISettingsPageBinding:
    setattr(app, _PAGE_ATTR, binding)
    return binding


def default_secrets(app: Any, config: dict[str, Any] | None = None) -> DeviceSecrets:
    resolved = config or load_connection(app.store.get_setting(CONNECTION_SETTING, {}))
    return DeviceSecrets(app, credential_slot(resolved))


def service(app: Any) -> AISettingsAppService:
    secrets_fn = getattr(app, "_ai_secrets", None)
    if secrets_fn is None:
        def secrets_fn(config=None):
            return default_secrets(app, config)
    return AISettingsAppService(app.store, secrets_factory=secrets_fn)


def bind_budget_page(app: Any, config: dict[str, Any], fields: dict[str, Any], status_label: Any) -> None:
    set_page(
        app,
        replace(
            peek_page(app) or AISettingsPageBinding(),
            budget_config=config,
            budget_fields=fields,
            budget_status=status_label,
        ),
    )


def bind_service_page(app: Any, widgets: Any, *, native_form: Any = None) -> AISettingsRuntimeState:
    rt = runtime(app)
    rt.preset_input = widgets.preset_input
    rt.protocol_input = widgets.protocol_input
    rt.url_input = widgets.url_input
    rt.auth_input = widgets.auth_input
    rt.format_input = widgets.format_input
    rt.model_picker = widgets.model_picker
    rt.tutor_model_picker = widgets.tutor_model_picker
    rt.key_input = widgets.key_input
    rt.discovery_label = widgets.discovery_label
    rt.fetch_button = widgets.fetch_button
    rt.native_form = native_form
    set_page(
        app,
        replace(
            peek_page(app) or AISettingsPageBinding(),
            model_input=widgets.model_input,
            tutor_model_input=widgets.tutor_model_input,
            connection_label=widgets.connection_label,
        ),
    )
    return rt


def model_input(app: Any) -> Any:
    page = peek_page(app)
    return None if page is None else page.model_input


def tutor_model_input(app: Any) -> Any:
    page = peek_page(app)
    return None if page is None else page.tutor_model_input


def connection_label(app: Any) -> Any:
    page = peek_page(app)
    return None if page is None else page.connection_label


def clear_secret_input(app: Any) -> None:
    """Clear the transient API key input when leaving the AI service page or exiting."""
    rt = peek_runtime(app)
    control = None if rt is None else rt.key_input
    if control is None:
        control = getattr(app, "ai_key_input", None)
    if control is not None:
        control.value = ""
