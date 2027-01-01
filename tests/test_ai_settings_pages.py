"""C4 page-contract tests for kanamemory.ai_settings.ui.pages (Design 13 S7.5a A4).

Constructs ONLY hand-written display models — no app, no store, no service.
"""
from __future__ import annotations

import pathlib
from types import SimpleNamespace

import pytest

from kanamemory import ui_components as u
from kanamemory.ai_settings.display import (
    build_budget_page_model,
    build_service_page_model,
    code_for_label,
    discovery_error_text,
    discovery_result_text,
)
from kanamemory.ai_settings.model import AIServicePageModel, MaterialBudgetPageModel
from kanamemory.ai_settings.ui import pages
from support.fake_ui import View, text_of
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service

APP_ROOT = pathlib.Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory"


@pytest.fixture
def fake_ui(monkeypatch):
    fake_toga = SimpleNamespace(
        TextInput=lambda value="", placeholder="", style=None, **kw: View(
            value=value, placeholder=placeholder, style=style, **kw
        ),
        PasswordInput=lambda placeholder="", style=None, **kw: View(
            value="", placeholder=placeholder, style=style, **kw
        ),
    )
    monkeypatch.setattr(u, "toga", fake_toga)
    monkeypatch.setattr(u, "Pack", lambda **style: style)
    monkeypatch.setattr(u, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(u, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(u, "selection", lambda items=(), value=None, **kw: View(items=list(items), value=value, enabled=True, **kw))


def test_ai_settings_pages_module_holds_no_app_store_or_service():
    assert_page_module_holds_no_app_store_or_service(APP_ROOT / "ai_settings" / "ui" / "pages.py")


def test_build_material_budget_page_renders_fields_and_callback(fake_ui):
    saved = []
    model = MaterialBudgetPageModel(
        heading="gpt-test",
        tokens_value="500000",
        microusd_value="1.5",
        input_value="2.0",
        output_value="8.0",
    )
    built = pages.build_material_budget_page(model, on_save=lambda _w: saved.append(1))
    root = View(*built.children)
    assert "gpt-test" in text_of(root)
    assert built.fields["tokens"].value == "500000"
    assert built.fields["microusd"].value == "1.5"
    assert built.fields["input"].value == "2.0"
    assert built.fields["output"].value == "8.0"
    save_btn = [c for c in built.children if getattr(c, "text", None) == "保存材料预算"][0]
    save_btn.on_press(save_btn)
    assert saved == [1]


def test_build_ai_service_page_marks_sensitive_inputs_and_usb_gating(fake_ui):
    events = []
    model = AIServicePageModel(
        connection_message="status-msg",
        preset_items=("OpenAI", "DeepSeek"),
        preset_value="OpenAI",
        protocol_items=("Responses", "Chat"),
        protocol_value="Responses",
        base_url="https://api.example.invalid/v1",
        auth_items=("使用密钥", "无需密钥（本地）"),
        auth_value="使用密钥",
        output_items=("JSON Schema",),
        output_value="JSON Schema",
        model="m-gen",
        tutor_model="m-tut",
        model_placeholder="手动填写模型 ID",
        discovery_text="disc-msg",
        fetch_enabled=True,
        show_usb_import=False,
    )
    built = pages.build_ai_service_page(
        model,
        on_preset_change=lambda _w: events.append("preset"),
        on_endpoint_change=lambda _w: events.append("endpoint"),
        on_choose_model=lambda tutor: events.append(("choose", tutor)),
        on_fetch_models=lambda _w: events.append("fetch"),
        on_save=lambda _w: events.append("save"),
        on_open_budget=lambda _w: events.append("budget"),
        on_remove_key=lambda _w: events.append("remove"),
        on_prepare_import=lambda _w: events.append("prep"),
        on_complete_import=lambda _w: events.append("comp"),
    )
    assert built.key_input._feedback_sensitive is True
    assert built.url_input._feedback_sensitive is True
    assert built.model_picker.enabled is False and built.tutor_model_picker.enabled is False
    assert "OpenAI：准备从电脑安全导入" not in text_of(View(*built.children))

    built.model_picker.on_change(built.model_picker)
    built.tutor_model_picker.on_change(built.tutor_model_picker)
    assert ("choose", False) in events and ("choose", True) in events

    android_model = AIServicePageModel(**{**model.__dict__, "show_usb_import": True, "fetch_enabled": False})
    android_built = pages.build_ai_service_page(
        android_model,
        on_preset_change=lambda _w: None,
        on_endpoint_change=lambda _w: None,
        on_choose_model=lambda _t: None,
        on_fetch_models=lambda _w: None,
        on_save=lambda _w: None,
        on_open_budget=lambda _w: None,
        on_remove_key=lambda _w: None,
        on_prepare_import=lambda _w: None,
        on_complete_import=lambda _w: None,
    )
    assert android_built.fetch_button.enabled is False
    assert "OpenAI：准备从电脑安全导入" in text_of(View(*android_built.children))


def test_display_helpers():
    assert code_for_label("B", {"a": "A", "b": "B"}) == "b"
    assert code_for_label("Z", {"a": "A"}) == ""
    assert "2 个模型" in discovery_result_text(["m1", "m2"])
    assert "未列出" in discovery_result_text([])
    assert "手动填写" in discovery_error_text(RuntimeError("err"))
    bm = build_budget_page_model({"model": ""}, None, {"tokens": 100, "microusd": 1000000})
    assert bm.heading == "请先保存服务和模型" and bm.input_value == ""
    sm = build_service_page_model(
        {"preset": "Unknown", "protocol": "responses", "base_url": "", "auth": "key", "output_mode": "json_schema", "model": "m", "tutor_model": "t"},
        presets=["OpenAI"],
        protocols={"responses": "Responses"},
        auth_modes={"key": "使用密钥"},
        output_modes={"json_schema": "JSON Schema"},
        connection_message="ok",
        models_running=False,
        show_usb_import=False,
    )
    assert sm.preset_value == "其他 OpenAI 兼容服务"
