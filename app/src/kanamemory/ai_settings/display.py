"""Pure presentation helpers for AI service & budget settings (Design 13 S7.5a)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .model import AIServicePageModel, MODEL_PLACEHOLDER, MaterialBudgetPageModel

DEFAULT_DISCOVERY_TEXT = "获取列表后可选择模型，也可直接填写 ID。"
ENDPOINT_CHANGED_DISCOVERY_TEXT = "服务已变更，请重新获取列表。"
ENDPOINT_CHANGED_CONNECTION_TEXT = "尚未保存。仅使用此地址自己的密钥。"
FETCHING_MODELS_TEXT = "正在获取模型…"
SAVED_CONNECTION_TEXT = "已保存并验证本机读取。首次请求时会检查服务授权及模型支持。"
REMOVED_KEY_TEXT = "已移除此地址的本机密钥"
PREPARED_IMPORT_TEXT = "已准备。用 USB 连接电脑运行导入助手；10 分钟内完成导入。"
COMPLETED_IMPORT_TEXT = "已安全导入 OpenAI 本机密钥"
FALLBACK_PRESET = "其他 OpenAI 兼容服务"


def code_for_label(value: Any, mapping: Mapping[str, str]) -> str:
    """Invert a display-label mapping back to its protocol/auth/output code."""
    return next((key for key, title in mapping.items() if title == value), "")


def build_budget_page_model(
    config: Mapping[str, Any],
    policy: Mapping[str, Any] | None,
    default_limits: Mapping[str, Any],
) -> MaterialBudgetPageModel:
    limits = policy["limits"] if policy else default_limits
    return MaterialBudgetPageModel(
        heading=str(config.get("model") or "请先保存服务和模型"),
        tokens_value=str(limits["tokens"]),
        microusd_value=str(limits["microusd"] / 1000000),
        input_value=str(policy["rates"]["input"] / 1000) if policy else "",
        output_value=str(policy["rates"]["output"] / 1000) if policy else "",
    )


def build_service_page_model(
    config: Mapping[str, Any],
    *,
    presets: Sequence[str],
    protocols: Mapping[str, str],
    auth_modes: Mapping[str, str],
    output_modes: Mapping[str, str],
    connection_message: str,
    models_running: bool,
    show_usb_import: bool,
) -> AIServicePageModel:
    preset_value = config.get("preset") if config.get("preset") in presets else FALLBACK_PRESET
    return AIServicePageModel(
        connection_message=connection_message,
        preset_items=tuple(presets),
        preset_value=str(preset_value),
        protocol_items=tuple(protocols.values()),
        protocol_value=protocols.get(config["protocol"], protocols["responses"]),
        base_url=str(config["base_url"]),
        auth_items=tuple(auth_modes.values()),
        auth_value=auth_modes.get(config["auth"], auth_modes["key"]),
        output_items=tuple(output_modes.values()),
        output_value=output_modes.get(config["output_mode"], output_modes["json_schema"]),
        model=str(config["model"]),
        tutor_model=str(config["tutor_model"]),
        model_placeholder=MODEL_PLACEHOLDER,
        discovery_text=DEFAULT_DISCOVERY_TEXT,
        fetch_enabled=not models_running,
        show_usb_import=bool(show_usb_import),
    )


def discovery_result_text(models: Sequence[str]) -> str:
    if models:
        return f"服务返回 {len(models)} 个模型；请选择支持文本生成及所选输出格式的模型。"
    return "服务未列出模型，可手动填写 ID。"


def discovery_error_text(exc: Exception) -> str:
    return str(exc) + " 可继续手动填写模型 ID。"
