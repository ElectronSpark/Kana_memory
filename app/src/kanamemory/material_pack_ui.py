"""Private-pack reading entry; no AI upload, source replacement or enrolment."""
from . import material_runtime as rt
from .materials.service import record_material_input_error
from .materials.ui.pages import build_reader_page
from .native_widget_controls import form_args
from .navigation import page_view


class MaterialPackUIMixin:
    def private_material_preview_available(self):
        bridge = getattr(self, "_private_material_preview_bridge", None)
        if bridge is None:
            return False
        from .materials.recovery_bridge import PrivateRecoveryBridge
        if type(bridge) is PrivateRecoveryBridge:
            return bridge.available
        return getattr(bridge, "enabled", None) is True and callable(getattr(bridge, "resolve", None))

    async def preview_private_material_pack(self, widget=None, **kwargs):
        """Optional local candidate binding; bytes alone never authorize practice."""
        if (not self.private_material_preview_available() or self.page != "material_local"
                or rt.file_busy(self)):
            return False
        bridge = self._private_material_preview_bridge
        from .materials.recovery_bridge import PrivateRecoveryBridge
        recovery = type(bridge) is PrivateRecoveryBridge
        if recovery and bridge.has_draft:
            # No ordinary file picker or preview permission is needed to show
            # the same owner's neutral recovery gate.
            return bridge.show_original(self)
        owner, token = rt.selection_context(self), self._page_token
        svc, learning = rt.service(self), self.learning_store
        runtime = rt.runtime(self)
        opening = bridge.begin_preview() if recovery else None
        if recovery and opening is None:
            return False

        def here():
            return (self.page == "material_local" and self._page_token == token
                    and rt.selection_context(self) is owner and self.store is svc.store
                    and self.learning_store is learning and getattr(self, "_private_material_preview_bridge", None) is bridge
                    and (not recovery or bridge.preview_current(opening))
                    and self.private_material_preview_available())

        runtime.file_busy = True
        try:
            data = await self.platform.import_material_pack()  # Existing explicit user picker.
            if data is None or not here():
                return False
            candidate = bridge.resolve(data)  # Trusted local producer binding, never reconstructed from package bytes.
            if not here():
                return False
            if not isinstance(candidate, dict):
                self.alert("该包尚未绑定当前任务、明确选段和私有档案；仍可使用整包阅读。")
                return False
            from .materials.private_host import PrivateMaterialHost
            host, ids, current = candidate.get("host"), candidate.get("entry_ids"), candidate.get("active")
            if not isinstance(ids, (list, tuple)):
                raise ValueError("Explicit segment selection is missing")
            ids = tuple(ids)  # Freeze before identity/source callbacks.
            if (not isinstance(host, PrivateMaterialHost) or host._app is not self
                    or not callable(current) or not host._scope()):
                raise ValueError("Private preview binding unavailable")

            def candidate_active():
                # Source permission survives the intended picker -> reader
                # transition; each stage separately binds its own page/lease.
                def owner_current():
                    return (self.store is svc.store and self.learning_store is learning
                            and getattr(self, "_private_material_preview_bridge", None) is bridge
                            and getattr(bridge, "enabled", None) is True and host._scope())
                if not owner_current():
                    return False
                try:
                    return current() is True and owner_current()
                except Exception:
                    return False

            def active():
                return here() and candidate_active() and here()

            if not active():
                return False
            def picked_bytes():
                if not active():
                    raise ValueError("Candidate is no longer current")
                chosen = host._read_bytes()
                if not active() or chosen != data:
                    raise ValueError("Picked package no longer matches the candidate")
                return chosen

            picked_bytes()
            preview = svc.preview_private_material_import(host._read_job, picked_bytes, ids, active=active)
            if not active():
                return False
            if recovery:
                return bridge.mount_preview(self, preview, current, candidate_active)
            return host.show(import_preview=preview, candidate_active=candidate_active)
        except Exception:
            if here():
                self.alert("预览未打开；选择或绑定已变化，原稿与学习记录保留。")
            return False
        finally:
            if recovery:
                bridge.end_preview(opening)
            runtime.file_busy = False  # Do not reset another profile's new runtime.

    async def read_private_material_pack(self, widget=None, **kwargs):
        if self.page != "material_local" or rt.file_busy(self):
            return
        owner, token = rt.selection_context(self), self._page_token
        svc = rt.service(self)
        rt.set_file_busy(self, True)
        try:
            data = await self.platform.import_material_pack()
            if (data is None or self.page != "material_local" or self._page_token != token
                    or rt.selection_context(self) is not owner or self.store is not svc.store):
                return
            model = svc.private_pack_reader(data)
            self.show_private_material_pack(model)
        except Exception as exc:
            record_material_input_error("private_pack", exc)
            if (self.page == "material_local" and self._page_token == token
                    and rt.selection_context(self) is owner and self.store is svc.store):
                # Do not echo filesystem paths or imported text from parser errors.
                self.alert("私用包未打开。请检查格式、审校状态及关联课程；原稿和学习记录未改变。")
        finally:
            rt.set_file_busy(self, False)

    @page_view()
    def show_private_material_pack(self, model):
        svc = rt.service(self)
        context = rt.begin_selection_page(self)

        def active():
            return rt.reader_active(self, context, svc)

        def speak(text):
            if active() and getattr(self.platform, "tts_ready", False):
                self.speak_text(text)

        def stop():
            if active():
                from .course_answer_runtime import advance_audio_serial
                advance_audio_serial(self)
                self.platform.stop()

        widgets = build_reader_page(model.page, active=active, on_back=self.go_back, on_mark=None,
                                    on_speak=speak if getattr(self.platform, "tts_ready", False) else None,
                                    on_lookup=svc.reader_dictionary, on_support=model.support,
                                    on_stop=stop)
        # Existing private-reader privacy/redaction and back handling apply.
        self.screen("material_reader", "私用材料", *widgets, **form_args("material_reader", widgets))
