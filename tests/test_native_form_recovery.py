import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import toga

from kanamemory import ai_service_ui, ai_settings_runtime
from kanamemory.admission.display import NodeModel
from kanamemory.ai_connection import AUTH_MODES, OUTPUT_MODES, PROTOCOLS, preset_config
from kanamemory.ai_settings.display import FETCHING_MODELS_TEXT
from kanamemory.ai_settings.model import CONNECTION_SETTING, MODEL_PLACEHOLDER
from kanamemory.native_route_pages import RoutePage
from kanamemory.native_service_settings import ServiceSettingsPage
from kanamemory.native_study_pages import StudyPage
from kanamemory.native_widget_controls import widget_part
from kanamemory.study_path_selection import NodeSelectionStatus


class SelectionControl:
    """Only the platform's selected position is synthetic. Toga still owns its ListSource and handler."""

    def __init__(self, interface):
        self.interface = interface
        self.selected = None

    def source_clear(self):
        self.selected = None

    def source_insert(self, *, index, item):
        if self.selected is None:
            self.select_item(index=index, item=item)

    def get_selected_index(self):
        return self.selected

    def get_enabled(self):
        return True

    def select_item(self, *, index, item):
        if self.selected != index:
            self.selected = index
            self.interface.on_change()


@pytest.mark.parametrize("accessor", [None, "caption"])
def test_selection_uses_toga_values_and_labels_for_default_and_custom_sources(accessor):
    selection = object.__new__(toga.Selection)
    selection._id = "selection"
    selection._accessor = accessor
    selection._impl = SelectionControl(selection)
    selection.refresh = Mock()
    selection.on_change = None
    labels = ["Alpha", "Beta\nAdditional text"]
    selection.items = labels if accessor is None else [{accessor: label} for label in labels]
    changed = []
    selection.on_change = lambda widget: changed.append(widget.value)

    page = StudyPage()
    rendered = widget_part(page, selection, "form")
    assert rendered["title"] == "Alpha"
    assert [(child["text"], child["selected"]) for child in rendered["children"]] == [("Alpha", True), ("Beta", False)]
    action = page.actions[rendered["children"][1]["id"]]
    action()
    action()
    expected = labels[1] if accessor is None else selection.items[1]
    assert selection.value == expected and changed == [expected]
    assert widget_part(StudyPage(), selection, "form")["title"] == "Beta"


def test_form_enter_action_and_selectable_readonly_result():
    control = object.__new__(toga.TextInput)
    control._id = "result"
    control._impl = SimpleNamespace(get_enabled=lambda: True, get_readonly=lambda: False,
                                    get_value=lambda: "あいう", get_placeholder=lambda: "")
    control.on_confirm = None
    page = StudyPage()
    assert widget_part(page, control, "form")["submit"] is None
    assert page.actions == {}

    handled = []
    control.on_confirm = handled.append
    with_confirm = widget_part(page, control, "form")
    page.actions[with_confirm["submit"]]()
    assert handled == [control]

    control._impl.get_readonly = lambda: True
    page = StudyPage()
    readonly = widget_part(page, control, "form")
    assert (readonly["id"], readonly["kind"], readonly["text"], readonly["selectable"]) == (
        "form.result", "text", "あいう", True,
    )
    assert not page.inputs and not page.actions


@pytest.mark.parametrize("select", [False, True])
def test_route_copies_mixed_selection_and_review_without_using_boolean_as_the_state(select):
    key = ("unit", "sample")
    item = NodeModel(key, 1, "示例", NodeSelectionStatus(2, 2, 1), "", {})
    selection = SimpleNamespace(value=False, _study_selection_state="partial")
    review = SimpleNamespace(value=False, enabled=True, _study_review_state="partial")
    builder = SimpleNamespace(native_tree=[item], expanded=set(), node_controls={key: (selection, None, None, None)},
                              review_controls={key: review}, expand=Mock(), open_node_detail=Mock(), tick=Mock(),
                              tick_review=Mock())
    page = StudyPage()
    route = RoutePage(None, builder, None, shown="core", select=select)
    projection = route._tree(page)
    assert projection[0]["columns"] == ["选课", "复习"]
    checks = [child for child in projection[0]["children"] if child["kind"] == "checkbox"]
    assert len(checks) == 2
    for control in checks:
        assert control["mixed"] and not control["checked"]
        page.actions[control["id"]]()
    builder.tick.assert_called_once_with(key)
    builder.tick_review.assert_called_once_with(key)
    assert route.select


class ServiceFormApp(ai_service_ui.AIServiceUIMixin):
    def __init__(self):
        self.page = "ai_service"
        self._page_token = 1
        self.settings = {}
        self.store = SimpleNamespace(get_setting=self.settings.get, set_setting=self.settings.__setitem__)
        self._native_ui = SimpleNamespace(request_refresh=Mock())
        self.default = preset_config("Ollama（本地）")
        fields = SimpleNamespace(
            preset_input=self.control("preset", self.default["preset"]),
            protocol_input=self.control("protocol", PROTOCOLS[self.default["protocol"]]),
            url_input=self.control("address", self.default["base_url"]),
            auth_input=self.control("auth", AUTH_MODES[self.default["auth"]]),
            format_input=self.control("format", OUTPUT_MODES[self.default["output_mode"]]),
            model_input=self.control("model", "reader"), tutor_model_input=self.control("tutor", "coach"),
            model_picker=self.control("picker", MODEL_PLACEHOLDER), tutor_model_picker=self.control("tutor_picker", MODEL_PLACEHOLDER),
            key_input=self.control("key", ""), discovery_label=SimpleNamespace(text=""),
            connection_label=SimpleNamespace(text=""), fetch_button=SimpleNamespace(enabled=True), children=(),
        )
        self.form = ServiceSettingsPage(fields, address_dependents=(fields.protocol_input, fields.auth_input,
                                                                   fields.format_input, fields.model_input,
                                                                   fields.tutor_model_input))
        self.runtime = ai_settings_runtime.bind_service_page(self, fields, native_form=self.form)

    @staticmethod
    def control(identity, value):
        return SimpleNamespace(id=identity, value=value, enabled=True)

    def _ai_secrets(self, config=None):
        return SimpleNamespace(get=lambda: "")


def test_native_address_discards_unsaved_changes_and_keeps_the_saved_and_preset_defaults():
    app = ServiceFormApp()
    app.form.edit_address("http://127.0.0.1:8123/v1")
    app.form.edit_key("synthetic-secret")
    app.runtime.auth_input.value = AUTH_MODES["key"]
    assert app._ai_form_config()["base_url"] == "http://127.0.0.1:8123/v1"
    app.clear_ai_secret_input()
    assert app._ai_form_config()["base_url"] == app.default["base_url"]
    assert app._ai_form_config()["auth"] == "none"
    assert app.runtime.key_input.value == ""
    assert app.settings == {}

    app.form.edit_address("http://127.0.0.1:8124/v1/")
    app._save_ai_device_settings()
    saved = app.settings[CONNECTION_SETTING]["base_url"]
    assert saved == "http://127.0.0.1:8124/v1"
    app.form.edit_address("http://127.0.0.1:8125/v1")
    app.form.edit_address("")
    assert app._ai_form_config()["base_url"] == saved
    app.form.edit_address("http://127.0.0.1:8126/v1")
    app.clear_ai_secret_input()
    assert app._ai_form_config()["base_url"] == saved

    app.runtime.preset_input.value = "LM Studio（本地）"
    app._change_ai_preset()
    preset = preset_config("LM Studio（本地）")
    app.form.edit_address("http://127.0.0.1:8127/v1")
    app.clear_ai_secret_input()
    assert app._ai_form_config(require_models=False)["base_url"] == preset["base_url"]
    assert app.settings[CONNECTION_SETTING]["base_url"] == saved
    assert "127.0.0.1" not in json.dumps(app.form.page().body)


@pytest.mark.parametrize("already_returned", [True, False])
def test_model_discovery_clears_busy_state_on_feedback_return_and_rejects_stale_models(monkeypatch, already_returned):
    app = ServiceFormApp()
    returned_refreshes = []
    app._native_ui.request_refresh.side_effect = lambda: returned_refreshes.append(app._page_token)

    async def run():
        started = asyncio.Event()
        release = asyncio.Event()

        async def delayed(fetch, config, key):
            assert config["base_url"] == app.default["base_url"] and key == ""
            started.set()
            await release.wait()
            return ["stale-model"]

        monkeypatch.setattr(ai_service_ui.asyncio, "to_thread", delayed)
        task = asyncio.create_task(app._fetch_ai_models())
        await started.wait()
        assert not app.runtime.fetch_button.enabled and app.runtime.discovery_label.text == FETCHING_MODELS_TEXT

        app.clear_ai_secret_input()
        app.page, app._page_token = "report_editor", 2
        if already_returned:
            app.page, app._page_token = "ai_service", 3
        release.set()
        await task

        assert app.runtime.fetch_button.enabled and app.runtime.discovery_label.text != FETCHING_MODELS_TEXT
        assert "stale-model" not in getattr(app.runtime.model_picker, "items", ())
        assert returned_refreshes == ([1, 3] if already_returned else [1])
        app.page, app._page_token = "ai_service", 3

        async def fresh(fetch, config, key):
            return ["fresh-model"]

        monkeypatch.setattr(ai_service_ui.asyncio, "to_thread", fresh)
        await app._fetch_ai_models()
        assert app.runtime.model_picker.items == [MODEL_PLACEHOLDER, "fresh-model"]
        assert app.runtime.fetch_button.enabled and app.settings == {}

    asyncio.run(run())
