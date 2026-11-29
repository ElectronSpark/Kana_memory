"""Headless application service for AI service & budget settings (Design 13 S7.5a).

Owns every read/write of ``store`` for AI connection and material budget settings.
Imports neither Toga, ``ui_components``, nor ``app``.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ..ai_connection import (
    AUTH_MODES,
    OUTPUT_MODES,
    PRESETS,
    PROTOCOLS,
    ConfiguredProvider,
    load_connection,
    normalize_token,
    validate_connection,
    validate_token,
)
from ..ai_service import AIServiceError
from ..diagnostic_events import record_error
from ..draft_debounce import is_database_locked
from ..material_budget import (
    DEFAULT_LIMITS,
    SETTINGS as BUDGET_SETTINGS,
    connection_key,
    context_for,
    decimal_units,
    policy_for,
    validate_policy,
    validate_settings,
)
from .display import (
    COMPLETED_IMPORT_TEXT,
    PREPARED_IMPORT_TEXT,
    REMOVED_KEY_TEXT,
    SAVED_CONNECTION_TEXT,
    build_budget_page_model,
    build_service_page_model,
    code_for_label,
)
from .model import (
    AIServicePageModel,
    AISettingsSaveResult,
    BUSY_STATUS,
    CONNECTION_SETTING,
    MaterialBudgetPageModel,
)


def is_locked_save_error(error: BaseException) -> bool:
    """A lock timeout on a settings write: recorded, shown as retryable."""
    if not is_database_locked(error):
        return False
    record_error("ai_settings", "save", error)
    return True


class AISettingsAppService:
    """Coordinates store persistence and credential vault access without UI."""

    def __init__(self, store: Any, *, secrets_factory: Callable[[dict[str, Any] | None], Any]) -> None:
        self._store = store
        self._secrets_factory = secrets_factory

    def load_connection_config(self) -> dict[str, Any]:
        return load_connection(self._store.get_setting(CONNECTION_SETTING, {}))

    def connection_status(self, *, validate_token_fn: Callable[[str, dict[str, Any]], Any] = validate_token) -> dict[str, Any]:
        try:
            config = validate_connection(self._store.get_setting(CONNECTION_SETTING, {}))
            key = self._secrets_factory(config).get() if config["auth"] == "key" else ""
            validate_token_fn(key, config)
            return {"ready": True, "message": "已配置本机服务；连接状态将在请求时检查"}
        except AIServiceError as exc:
            return {"ready": False, "message": str(exc)}

    def build_client(self, *, tutor: bool = False) -> ConfiguredProvider:
        config = validate_connection(self._store.get_setting(CONNECTION_SETTING, {}))
        key = self._secrets_factory(config).get() if config["auth"] == "key" else ""
        return ConfiguredProvider(config, key, tutor=tutor)

    def material_budget_context(self) -> dict[str, Any]:
        config = validate_connection(self._store.get_setting(CONNECTION_SETTING, {}))
        return context_for(self._store, config)

    def load_budget_page(self) -> tuple[dict[str, Any], MaterialBudgetPageModel]:
        config = self.load_connection_config()
        policy = policy_for(self._store, config)
        return config, build_budget_page_model(config, policy, DEFAULT_LIMITS)

    def save_material_budget(
        self,
        expected_config: Mapping[str, Any],
        raw_values: Mapping[str, Any],
    ) -> AISettingsSaveResult:
        try:
            config = validate_connection(self._store.get_setting(CONNECTION_SETTING, {}))
            if connection_key(config) != connection_key(expected_config):
                raise ValueError("服务或模型已变化，请重新打开预算设置。")
            policy = validate_policy(
                {
                    "limits": {
                        "tokens": decimal_units(raw_values["tokens"], 1),
                        "microusd": decimal_units(raw_values["microusd"], 1000000),
                    },
                    "rates": {
                        key: decimal_units(raw_values[key], 1000)
                        for key in ("input", "output")
                    },
                }
            )
            values = validate_settings(self._store.get_setting(BUDGET_SETTINGS, {}))
            values[connection_key(config)] = policy
            self._store.set_setting(BUDGET_SETTINGS, validate_settings(values))
        except (ValueError, AIServiceError) as exc:
            return AISettingsSaveResult(ok=False, message=str(exc))
        except Exception as exc:
            if not is_locked_save_error(exc):
                raise
            return AISettingsSaveResult(ok=False, message=BUSY_STATUS)
        return AISettingsSaveResult(ok=True, message="已保存，将用于新批次。")

    def build_service_page(
        self,
        *,
        connection_message: str,
        models_running: bool,
        show_usb_import: bool,
    ) -> AIServicePageModel:
        config = self.load_connection_config()
        return build_service_page_model(
            config,
            presets=list(PRESETS),
            protocols=PROTOCOLS,
            auth_modes=AUTH_MODES,
            output_modes=OUTPUT_MODES,
            connection_message=connection_message,
            models_running=models_running,
            show_usb_import=show_usb_import,
        )

    @staticmethod
    def build_form_config(
        *,
        preset: Any,
        protocol_label: Any,
        base_url: Any,
        auth_label: Any,
        output_label: Any,
        model: Any,
        tutor_model: Any,
        require_models: bool = True,
    ) -> dict[str, Any]:
        return validate_connection(
            dict(
                version=2,
                preset=preset,
                protocol=code_for_label(protocol_label, PROTOCOLS),
                base_url=(base_url or "").strip(),
                auth=code_for_label(auth_label, AUTH_MODES),
                output_mode=code_for_label(output_label, OUTPUT_MODES),
                model=(model or "").strip(),
                tutor_model=(tutor_model or "").strip(),
            ),
            require_models=require_models,
        )

    def resolve_fetch_key(
        self,
        config: dict[str, Any],
        raw_key: str,
        *,
        validate_token_fn: Callable[[str, dict[str, Any]], Any] = validate_token,
    ) -> str:
        key = (
            normalize_token(raw_key, config)
            if raw_key.strip()
            else (self._secrets_factory(config).get() if config["auth"] == "key" else "")
        )
        validate_token_fn(key, config)
        return key

    def save_device_settings(
        self,
        config: dict[str, Any],
        raw_key: str,
        *,
        validate_token_fn: Callable[[str, dict[str, Any]], Any] = validate_token,
    ) -> AISettingsSaveResult:
        try:
            key = normalize_token(raw_key, config) if raw_key.strip() else ""
            secrets = self._secrets_factory(config)
            validate_token_fn(key or (secrets.get() if config["auth"] == "key" else ""), config)
            if key:
                secrets.put(key)
                if secrets.get() != key:
                    raise AIServiceError("credentials", "保存后未能正确读取本机密钥，请重试。")
            self._store.set_setting(CONNECTION_SETTING, config)
            return AISettingsSaveResult(ok=True, message=SAVED_CONNECTION_TEXT, clear_key_input=True)
        except AIServiceError as exc:
            return AISettingsSaveResult(ok=False, message=str(exc))
        except Exception as exc:
            message = BUSY_STATUS if is_locked_save_error(exc) else "配置未保存，请检查输入后重试。"
            return AISettingsSaveResult(ok=False, message=message)

    def remove_device_key(self, config: dict[str, Any]) -> str:
        self._secrets_factory(config).remove()
        return REMOVED_KEY_TEXT

    def prepare_key_import(self, config: dict[str, Any]) -> str:
        self._secrets_factory(config).prepare_import()
        return PREPARED_IMPORT_TEXT

    def complete_key_import(self, config: dict[str, Any]) -> str:
        self._secrets_factory(config).complete_import()
        return COMPLETED_IMPORT_TEXT
