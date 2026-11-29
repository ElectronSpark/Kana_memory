"""Pure widget builders for AI service and material budget screens (Design 13 C4, S7.5a).

Holds no reference to app, store, or services: accepts only frozen display
models and callbacks.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import AIServicePageModel, MaterialBudgetPageModel


@dataclass(frozen=True)
class MaterialBudgetWidgets:
    children: tuple[Any, ...]
    fields: dict[str, Any]
    status_label: Any


@dataclass(frozen=True)
class AIServiceWidgets:
    children: tuple[Any, ...]
    preset_input: Any
    protocol_input: Any
    url_input: Any
    auth_input: Any
    format_input: Any
    model_input: Any
    tutor_model_input: Any
    model_picker: Any
    tutor_model_picker: Any
    key_input: Any
    connection_label: Any
    discovery_label: Any
    fetch_button: Any


def build_material_budget_page(
    model: MaterialBudgetPageModel,
    *,
    on_save: Callable[[Any], Any],
) -> MaterialBudgetWidgets:
    fields = {
        "tokens": u.toga.TextInput(value=model.tokens_value),
        "microusd": u.toga.TextInput(value=model.microusd_value),
        "input": u.toga.TextInput(value=model.input_value),
        "output": u.toga.TextInput(value=model.output_value),
    }
    status_label = u.label("", size=13)
    children = [
        u.label(model.heading, size=18, bold=True),
        u.label("用于每批材料的生成、复核和一次修订。修改只用于新批次；已有调用不会清零。", size=14),
    ]
    for key, text in [
        ("tokens", "每批 token 上限"),
        ("microusd", "每批费用估算上限（美元）"),
        ("input", "输入每百万 token 单价（美元）"),
        ("output", "输出每百万 token 单价（美元）"),
    ]:
        children.extend([u.label(text, size=14), fields[key]])
    children.extend(
        [
            u.label(
                "按填写的单价估算，不等于账单。输入单价应覆盖缓存写入等附加费；未知用量保留预留额度。免费本地模型单价可填 0。",
                size=13,
                color=u.MUTED,
            ),
            status_label,
            u.button("保存材料预算", on_save, primary=True),
        ]
    )
    return MaterialBudgetWidgets(children=tuple(children), fields=fields, status_label=status_label)


def build_ai_service_page(
    model: AIServicePageModel,
    *,
    on_preset_change: Callable[[Any], Any],
    on_endpoint_change: Callable[[Any], Any],
    on_choose_model: Callable[[bool], Any],
    on_fetch_models: Callable[[Any], Any],
    on_save: Callable[[Any], Any],
    on_open_budget: Callable[[Any], Any],
    on_remove_key: Callable[[Any], Any],
    on_prepare_import: Callable[[Any], Any],
    on_complete_import: Callable[[Any], Any],
) -> AIServiceWidgets:
    preset_input = u.selection(items=list(model.preset_items), value=model.preset_value)
    protocol_input = u.selection(items=list(model.protocol_items), value=model.protocol_value)
    url_input = u.toga.TextInput(
        value=model.base_url,
        placeholder="API 基础地址",
        style=u.Pack(margin_bottom=8),
    )
    auth_input = u.selection(items=list(model.auth_items), value=model.auth_value)
    format_input = u.selection(items=list(model.output_items), value=model.output_value)
    model_input = u.toga.TextInput(
        value=model.model,
        placeholder="模型 ID",
        style=u.Pack(margin_bottom=8),
    )
    tutor_model_input = u.toga.TextInput(
        value=model.tutor_model,
        placeholder="模型 ID",
        style=u.Pack(margin_bottom=8),
    )
    model_picker = u.selection(items=[model.model_placeholder])
    tutor_model_picker = u.selection(items=[model.model_placeholder])
    model_picker.enabled = tutor_model_picker.enabled = False
    key_input = u.toga.PasswordInput(
        placeholder="留空可继续使用此地址已保存的密钥",
        style=u.Pack(margin_bottom=8),
    )
    key_input._feedback_sensitive = True
    # A mistyped URL might contain a key; never capture raw endpoint input.
    url_input._feedback_sensitive = True
    connection_label = u.label(model.connection_message, size=14, color=u.MUTED)
    discovery_label = u.label(model.discovery_text, size=13, color=u.MUTED)
    fetch_button = u.button("获取此服务的模型", on_fetch_models)
    fetch_button.enabled = model.fetch_enabled

    preset_input.on_change = on_preset_change
    for control in (url_input, protocol_input, auth_input):
        control.on_change = on_endpoint_change
    model_picker.on_change = lambda _widget: on_choose_model(False)
    tutor_model_picker.on_change = lambda _widget: on_choose_model(True)

    children = [
        connection_label,
        u.label("服务", size=14),
        preset_input,
        u.label("API 基础地址", size=14),
        url_input,
        u.label("接口类型", size=14),
        protocol_input,
        u.label("认证", size=14),
        auth_input,
        key_input,
        fetch_button,
        discovery_label,
        u.label("语料生成模型", size=14),
        model_picker,
        model_input,
        u.label("实时辅导模型", size=14),
        tutor_model_picker,
        tutor_model_input,
        u.label("输出格式", size=14),
        format_input,
        u.button("保存本机配置", on_save, primary=True),
        u.button("材料调用预算", on_open_budget),
        u.button("移除此地址的密钥", on_remove_key),
    ]
    if model.show_usb_import:
        children.extend(
            [
                u.button("OpenAI：准备从电脑安全导入", on_prepare_import),
                u.button("OpenAI：完成安全导入", on_complete_import),
            ]
        )
    children.extend(
        [
            u.label(
                "本地服务运行在电脑时，手机应填写电脑的局域网 IP；localhost 指当前设备。",
                size=13,
                color=u.MUTED,
            ),
            u.label(
                "获取模型只发送服务凭据。生成时发送本次内容及相关学习摘要；密钥加密保存在本机，不随备份或反馈导出。云端调用按服务账户计费。",
                size=13,
                color=u.MUTED,
            ),
        ]
    )
    return AIServiceWidgets(
        children=tuple(children),
        preset_input=preset_input,
        protocol_input=protocol_input,
        url_input=url_input,
        auth_input=auth_input,
        format_input=format_input,
        model_input=model_input,
        tutor_model_input=tutor_model_input,
        model_picker=model_picker,
        tutor_model_picker=tutor_model_picker,
        key_input=key_input,
        connection_label=connection_label,
        discovery_label=discovery_label,
        fetch_button=fetch_button,
    )
