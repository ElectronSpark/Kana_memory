"""Pure data models for AI service and material budget settings (Design 13 S7.5a)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

CONNECTION_SETTING = "ai_connection_v1"  # Preserve backup exclusion and settings identity.
MODEL_PLACEHOLDER = "手动填写模型 ID"
BUSY_STATUS = "数据库正忙，设置尚未保存，请稍后再点保存。"


@dataclass(frozen=True)
class MaterialBudgetPageModel:
    heading: str
    tokens_value: str
    microusd_value: str
    input_value: str
    output_value: str


@dataclass(frozen=True)
class AIServicePageModel:
    connection_message: str
    preset_items: tuple[str, ...]
    preset_value: str
    protocol_items: tuple[str, ...]
    protocol_value: str
    base_url: str
    auth_items: tuple[str, ...]
    auth_value: str
    output_items: tuple[str, ...]
    output_value: str
    model: str
    tutor_model: str
    model_placeholder: str
    discovery_text: str
    fetch_enabled: bool
    show_usb_import: bool


@dataclass(frozen=True)
class AISettingsSaveResult:
    ok: bool
    message: str
    clear_key_input: bool = False


@dataclass(frozen=True)
class AISettingsPageBinding:
    """Page-scoped handles retained on BackStack.

    Explicitly excludes ``key_input`` so no password widget or secret value ever
    enters ``PAGE_BINDINGS`` or navigation history.
    """

    model_input: Any = None
    tutor_model_input: Any = None
    connection_label: Any = None
    budget_config: dict[str, Any] | None = None
    budget_fields: dict[str, Any] | None = None
    budget_status: Any = None


@dataclass
class AISettingsRuntimeState:
    """Live runtime handles and single-flight discovery state (not on BackStack)."""

    preset_input: Any = None
    protocol_input: Any = None
    url_input: Any = None
    auth_input: Any = None
    format_input: Any = None
    model_picker: Any = None
    tutor_model_picker: Any = None
    key_input: Any = None
    discovery_label: Any = None
    fetch_button: Any = None
    native_form: Any = None
    discovery_token: Any = None
    form_loading: bool = False
    models_running: bool = False
