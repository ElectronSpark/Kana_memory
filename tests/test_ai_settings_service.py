"""Headless service tests for kanamemory.ai_settings.service (Design 13 S7.5a A3).

Exercises AISettingsAppService with an in-memory settings stub and fake vault —
no Toga, no UI widgets, no network.
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory.ai_connection import AUTH_MODES, OUTPUT_MODES, PROTOCOLS, credential_slot, preset_config
from kanamemory.ai_service import AIServiceError
from kanamemory.ai_settings.model import BUSY_STATUS, CONNECTION_SETTING
from kanamemory.ai_settings.service import AISettingsAppService, is_locked_save_error
from kanamemory.material_budget import SETTINGS as BUDGET_SETTINGS
from support.ai_key_save_support import FAKE, Vault


class _FakeStore:
    def __init__(self, initial=None):
        self._data = dict(initial or {})
        self.fail_on_set = None

    def get_setting(self, key, default=None):
        return self._data.get(key, default)

    def set_setting(self, key, value):
        if self.fail_on_set is not None:
            raise self.fail_on_set
        self._data[key] = value


def _make_service(initial_settings=None, initial_key=""):
    store = _FakeStore(initial_settings)
    vaults = {"openai_api_key": Vault(initial_key)} if initial_key else {}

    def secrets_factory(config=None):
        slot = credential_slot(config or preset_config("OpenAI"))
        return vaults.setdefault(slot, Vault())

    return AISettingsAppService(store, secrets_factory=secrets_factory), store, vaults


def test_connection_status_and_client_builders():
    svc, _store, _vaults = _make_service(initial_key="")
    assert svc.connection_status()["ready"] is False

    svc, _store, _vaults = _make_service(initial_key=FAKE)
    assert svc.connection_status()["ready"] is True
    assert svc.build_client()._key == FAKE
    assert svc.build_client(tutor=True)._key == FAKE


def test_save_device_settings_persists_verifies_and_handles_locks():
    svc, store, vaults = _make_service()
    cfg = preset_config("OpenAI")
    result = svc.save_device_settings(cfg, f'OPENAI_API_KEY="{FAKE}"')
    assert result.ok is True and result.clear_key_input is True
    assert vaults["openai_api_key"].get() == FAKE
    assert store.get_setting(CONNECTION_SETTING) == cfg

    # Non-persistent vault fails read-back verification.
    bad_vault = SimpleNamespace(get=lambda: "", put=lambda _k: None)
    bad_svc = AISettingsAppService(_FakeStore(), secrets_factory=lambda _cfg=None: bad_vault)
    res = bad_svc.save_device_settings(cfg, FAKE)
    assert res.ok is False and "未能正确读取" in res.message

    # Locked SQLite write yields retryable busy notice.
    store.fail_on_set = sqlite3.OperationalError("database is locked")
    locked_res = svc.save_device_settings(cfg, "")
    assert locked_res.ok is False and locked_res.message == BUSY_STATUS


def test_save_material_budget_validates_config_match_and_lock():
    svc, store, _vaults = _make_service(initial_key=FAKE)
    config, model = svc.load_budget_page()
    assert model.heading == config["model"]

    res = svc.save_material_budget(
        config, {"tokens": "400000", "microusd": "0.5", "input": "2.5", "output": "10"}
    )
    assert res.ok is True and "已保存" in res.message
    assert store.get_setting(BUDGET_SETTINGS)

    bad = svc.save_material_budget(
        config, {"tokens": "400000", "microusd": "0.5", "input": "NaN", "output": "10"}
    )
    assert bad.ok is False

    other = preset_config("DeepSeek")
    other["model"] = "other-m"
    other["tutor_model"] = "other-t"
    mismatch = svc.save_material_budget(
        other, {"tokens": "400000", "microusd": "0.5", "input": "2.5", "output": "10"}
    )
    assert mismatch.ok is False and "服务或模型已变化" in mismatch.message

    store.fail_on_set = sqlite3.OperationalError("database is locked")
    locked = svc.save_material_budget(
        config, {"tokens": "400000", "microusd": "0.5", "input": "2.5", "output": "10"}
    )
    assert locked.ok is False and locked.message == BUSY_STATUS


def test_build_form_config_and_key_operations():
    cfg = AISettingsAppService.build_form_config(
        preset="Ollama（本地）",
        protocol_label=PROTOCOLS["ollama"],
        base_url=" http://localhost:11434 ",
        auth_label=AUTH_MODES["none"],
        output_label=OUTPUT_MODES["json_schema"],
        model=" m-large ",
        tutor_model=" m-small ",
    )
    assert cfg["auth"] == "none" and cfg["model"] == "m-large" and cfg["tutor_model"] == "m-small"

    prep, comp, rem = Mock(), Mock(), Mock()
    vault = SimpleNamespace(get=lambda: "", remove=rem, prepare_import=prep, complete_import=comp)
    svc = AISettingsAppService(_FakeStore(), secrets_factory=lambda _cfg=None: vault)
    assert "已准备" in svc.prepare_key_import(cfg)
    assert "已安全导入" in svc.complete_key_import(cfg)
    assert "已移除" in svc.remove_device_key(cfg)
    prep.assert_called_once()
    comp.assert_called_once()
    rem.assert_called_once()

    assert is_locked_save_error(sqlite3.OperationalError("database is locked")) is True
    assert is_locked_save_error(ValueError("database is locked")) is False
    with pytest.raises(AIServiceError):
        svc.resolve_fetch_key(preset_config("OpenAI"), "")
