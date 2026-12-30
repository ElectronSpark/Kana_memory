"""Device-local AI service setup; discovery never sends learning records."""
import asyncio

from .native_widget_controls import form_args as native_form_args
from . import ai_settings_runtime as _ai_settings_rt
from .ai_connection import AUTH_MODES, OUTPUT_MODES, PROTOCOLS, fetch_models, preset_config, validate_token
from .ai_service import AIServiceError
from .ai_settings import display as _display
from .ai_settings.model import BUSY_STATUS, CONNECTION_SETTING, MODEL_PLACEHOLDER
from .ai_settings.service import AISettingsAppService, is_locked_save_error as _locked
from .ai_settings.ui import pages as _pages
from .navigation import page_view
from .native_ui import request_refresh


class AIServiceUIMixin:
    def _ai_secrets(self, config=None):
        return _ai_settings_rt.default_secrets(self, config)

    def clear_ai_secret_input(self):
        _ai_settings_rt.clear_secret_input(self)
        rt = _ai_settings_rt.peek_runtime(self)
        if rt is None or rt.native_form is None:
            return
        rt.discovery_token = None
        rt.form_loading = True
        try:
            discarded = rt.native_form.discard_address_draft()
        finally:
            rt.form_loading = False
        if discarded:
            self._change_ai_endpoint()

    def ai_connection_status(self):
        return _ai_settings_rt.service(self).connection_status(validate_token_fn=validate_token)

    def ai_client(self):
        return _ai_settings_rt.service(self).build_client(tutor=False)

    def tutor_client(self):
        return _ai_settings_rt.service(self).build_client(tutor=True)

    def material_budget_context(self):
        return _ai_settings_rt.service(self).material_budget_context()

    @page_view()
    def show_material_budget_settings(self, widget=None):
        config, model = _ai_settings_rt.service(self).load_budget_page()
        built = _pages.build_material_budget_page(model, on_save=self._save_material_budget)
        _ai_settings_rt.bind_budget_page(self, config, built.fields, built.status_label)
        self.screen("material_budget_settings", "材料调用预算", *built.children,
                    **native_form_args("material_budget_settings", built.children))

    def _save_material_budget(self, widget=None):
        page = _ai_settings_rt.peek_page(self)
        if page is None or page.budget_config is None or page.budget_fields is None:
            return
        raw_values = {key: control.value for key, control in page.budget_fields.items()}
        result = _ai_settings_rt.service(self).save_material_budget(page.budget_config, raw_values)
        if page.budget_status is not None:
            page.budget_status.text = result.message

    @page_view()
    def show_ai_service_settings(self, widget=None):
        from .native_service_settings import ServiceSettingsPage
        from .native_study_pages import native_args

        rt = _ai_settings_rt.runtime(self)
        rt.discovery_token = object()
        rt.form_loading = True
        try:
            model = _ai_settings_rt.service(self).build_service_page(
                connection_message=self.ai_connection_status()["message"],
                models_running=rt.models_running,
                show_usb_import=getattr(self.platform, "_context", None) is not None,
            )
            built = _pages.build_ai_service_page(
                model,
                on_preset_change=self._change_ai_preset,
                on_endpoint_change=self._change_ai_endpoint,
                on_choose_model=self._choose_ai_model,
                on_fetch_models=self._fetch_ai_models,
                on_save=self._save_ai_device_settings,
                on_open_budget=self.show_material_budget_settings,
                on_remove_key=self._remove_ai_device_key,
                on_prepare_import=self._prepare_ai_key_import,
                on_complete_import=self._complete_ai_key_import,
            )
            native_form = ServiceSettingsPage(built, address_dependents=(built.protocol_input, built.auth_input,
                                                                        built.format_input, built.model_input,
                                                                        built.tutor_model_input))
            native = native_args(native_form.page)
            _ai_settings_rt.bind_service_page(self, built, native_form=native_form if native else None)
        finally:
            rt.form_loading = False
        self.screen("ai_service", "AI 服务", *built.children, **native)

    def _ai_form_config(self, *, require_models=True):
        rt = _ai_settings_rt.runtime(self)
        model_ctrl = _ai_settings_rt.model_input(self)
        tutor_ctrl = _ai_settings_rt.tutor_model_input(self)
        return AISettingsAppService.build_form_config(
            preset=rt.preset_input.value,
            protocol_label=rt.protocol_input.value,
            base_url=rt.url_input.value,
            auth_label=rt.auth_input.value,
            output_label=rt.format_input.value,
            model=None if model_ctrl is None else model_ctrl.value,
            tutor_model=None if tutor_ctrl is None else tutor_ctrl.value,
            require_models=require_models,
        )

    def _choose_ai_model(self, tutor):
        rt = _ai_settings_rt.peek_runtime(self)
        if rt is None:
            return
        picker = rt.tutor_model_picker if tutor else rt.model_picker
        target = _ai_settings_rt.tutor_model_input(self) if tutor else _ai_settings_rt.model_input(self)
        if picker is not None and target is not None and picker.value and picker.value != MODEL_PLACEHOLDER:
            target.value = picker.value

    def _change_ai_preset(self, widget=None):
        rt = _ai_settings_rt.runtime(self)
        if rt.form_loading:
            return
        value = preset_config(rt.preset_input.value)
        rt.form_loading = True
        try:
            rt.url_input.value = value["base_url"]
            rt.protocol_input.value = PROTOCOLS[value["protocol"]]
            rt.auth_input.value = AUTH_MODES[value["auth"]]
            rt.format_input.value = OUTPUT_MODES[value["output_mode"]]
            _ai_settings_rt.model_input(self).value = value["model"]
            _ai_settings_rt.tutor_model_input(self).value = value["tutor_model"]
            if rt.native_form is not None:
                rt.native_form.set_default_address(value["base_url"])
        finally:
            rt.form_loading = False
        self._change_ai_endpoint()

    def _change_ai_endpoint(self, widget=None):
        rt = _ai_settings_rt.runtime(self)
        if rt.form_loading:
            return
        rt.discovery_token = object()
        rt.key_input.value = ""
        for picker in (rt.model_picker, rt.tutor_model_picker):
            picker.items = [MODEL_PLACEHOLDER]
            picker.enabled = False
        rt.fetch_button.enabled = not rt.models_running
        rt.discovery_label.text = _display.ENDPOINT_CHANGED_DISCOVERY_TEXT
        _ai_settings_rt.connection_label(self).text = _display.ENDPOINT_CHANGED_CONNECTION_TEXT

    async def _fetch_ai_models(self, widget=None):
        rt = _ai_settings_rt.runtime(self)
        if rt.models_running:
            return
        rt.models_running = True
        token = rt.discovery_token = object()
        page_token = self._page_token

        def current():
            return token is rt.discovery_token and self._page_token == page_token and self.page == "ai_service"

        try:
            config = self._ai_form_config(require_models=False)
            raw = rt.key_input.value or ""
            key = _ai_settings_rt.service(self).resolve_fetch_key(
                config, raw, validate_token_fn=validate_token
            )
            rt.fetch_button.enabled = False
            rt.discovery_label.text = _display.FETCHING_MODELS_TEXT
            request_refresh(self)
            models = await asyncio.to_thread(fetch_models, config, key)
            if not current():
                return
            for picker in (rt.model_picker, rt.tutor_model_picker):
                picker.items = [MODEL_PLACEHOLDER, *models]
                picker.value = MODEL_PLACEHOLDER
                picker.enabled = bool(models)
            rt.discovery_label.text = _display.discovery_result_text(models)
        except AIServiceError as exc:
            if current():
                rt.discovery_label.text = _display.discovery_error_text(exc)
        except Exception:
            if current():
                rt.discovery_label.text = "获取失败，可继续手动填写模型 ID。"
        finally:
            rt.models_running = False
            if rt.fetch_button is not None:
                rt.fetch_button.enabled = True
                if rt.discovery_label.text == _display.FETCHING_MODELS_TEXT:
                    rt.discovery_label.text = _display.DEFAULT_DISCOVERY_TEXT
                if self.page == "ai_service":
                    request_refresh(self)

    def _save_ai_device_settings(self, widget=None):
        rt = _ai_settings_rt.runtime(self)
        label = _ai_settings_rt.connection_label(self)
        try:
            config = self._ai_form_config()
            raw = rt.key_input.value or ""
            result = _ai_settings_rt.service(self).save_device_settings(
                config, raw, validate_token_fn=validate_token
            )
            if result.clear_key_input:
                rt.key_input.value = ""
            if result.ok and rt.native_form is not None:
                rt.form_loading = True
                try:
                    rt.native_form.set_default_address(config["base_url"])
                finally:
                    rt.form_loading = False
            label.text = result.message
        except AIServiceError as exc:
            label.text = str(exc)
        except Exception as exc:
            label.text = BUSY_STATUS if _locked(exc) else "配置未保存，请检查输入后重试。"

    def _remove_ai_device_key(self, widget=None):
        rt = _ai_settings_rt.runtime(self)
        rt.key_input.value = ""
        label = _ai_settings_rt.connection_label(self)
        try:
            config = self._ai_form_config(require_models=False)
            label.text = _ai_settings_rt.service(self).remove_device_key(config)
        except AIServiceError as exc:
            label.text = str(exc)
        except Exception:
            self.alert("无法移除密钥，请稍后重试。")

    def _prepare_ai_key_import(self, widget=None):
        label = _ai_settings_rt.connection_label(self)
        try:
            config = self._ai_form_config(require_models=False)
            label.text = _ai_settings_rt.service(self).prepare_key_import(config)
        except AIServiceError as exc:
            label.text = str(exc)

    def _complete_ai_key_import(self, widget=None):
        label = _ai_settings_rt.connection_label(self)
        try:
            config = self._ai_form_config(require_models=False)
            label.text = _ai_settings_rt.service(self).complete_key_import(config)
        except AIServiceError as exc:
            label.text = str(exc)
