"""Continuous material preview and explicit enrollment, outside normal queues."""
from .native_widget_controls import form_args as native_form_args
from . import ai_assistant_runtime as _ai_rt
from . import material_runtime as _mat_rt
from . import ui_components as u
from .material_share_ui import MaterialShareUIMixin
from .material_pack_ui import MaterialPackUIMixin
from .materials.display import (
    build_admission_page_model,
    build_candidate_facts_model,
    build_enrollment_page_model,
    build_selection_page_model,
    build_study_lesson_model,
    format_admission_status,
    import_error_message,
)
from .materials.model import BUSY_STATUS, LessonRevisionModel
from .materials.service import classify_selection_lock, record_material_input_error
from .materials.ui.pages import (
    ClipActions,
    build_admission_page,
    build_candidate_facts_page,
    build_enrollment_action_widgets,
    build_enrollment_page,
    build_guide_page,
    build_lesson_revision_page,
    build_material_actions_widgets,
    build_reader_page,
    local_reading_form,
    build_selection_page,
    build_study_done_page,
    build_study_lesson_page,
)
from .navigation import page_view


def _locked(error):
    """A lock timeout on an explicit save: recorded, shown as retryable."""
    return classify_selection_lock(error)


class MaterialStudyUIMixin(MaterialPackUIMixin, MaterialShareUIMixin):
    def refresh_material_selection(self):
        form_context = _ai_rt.form_context(self) or {}
        if form_context.get("mode") != "analyze":
            return
        label = _ai_rt.source_scope_label(self)
        source = _ai_rt.form_fields(self).get("source_text")
        if label is None or source is None:
            return
        text = str(source.value or "")
        if not text.strip():
            label.text = ""
            return
        label.text = _mat_rt.service(self).selection_scope_caption(
            text,
            draft_key=form_context["key"],
        )

    @page_view()
    def show_local_reading(self, widget=None, **kwargs):
        from .materials.clips import with_notice
        from .materials.guides import available_guides
        svc = _mat_rt.service(self)
        try:
            source = with_notice(svc.local_source)()
        except ValueError as exc:
            self.alert(str(exc))
            return
        owner = _mat_rt.begin_selection_page(self)

        def active():
            return self.page == "material_local" and _mat_rt.selection_context(self) is owner

        def open_reader(text, review, message):
            self.show_material_reader(owner, review=review, local=(text, message))

        children = local_reading_form(source, active=active, on_save=with_notice(svc.save_local_source),
                                      on_open=open_reader, guides=available_guides(),
                                      on_import_pack=getattr(self, "read_private_material_pack", None),
                                      on_preview_pack=(self.preview_private_material_pack
                                                       if self.private_material_preview_available() else None),
                                      can_listen=getattr(self.platform, "tts_ready", False),
                                      on_guide=lambda guide, listen: self.show_material_reader(
                                          owner, guide=guide, listen_first=listen))
        self.screen("material_local", "本地阅读与摘录", *children,
                    **native_form_args("material_local", children))

    @page_view()
    def show_material_reader(self, expected, *, review=False, local=None, listen_first=False, from_wait=False, guide=None):
        """Open the local text without modifying the outgoing AI selection."""
        from .materials.clips import listening_sources, matching_lines, original_context, other_contexts, with_notice
        saved_reader = (listen_first and guide is None) or from_wait
        if guide is not None:
            from .materials.guides import available_guides
            if (self.page != "material_local" or _mat_rt.selection_context(self) is not expected
                    or saved_reader or review or local is not None):
                return
            if guide not in available_guides():
                self.alert("精读内容已变化，请重新打开选读。")
                return
            if listen_first and not getattr(self.platform, "tts_ready", False):
                self.alert("暂时无法朗读。可以选择开始精读。")
                return
        elif saved_reader:
            from .material_input import LOCAL_READER, reader_anchor
            if self.page != ("learning_wait" if from_wait else "learning_library") or review or local is not None:
                return
            if listen_first and not getattr(self.platform, "tts_ready", False):
                self.alert("暂时无法朗读。可以从本地阅读与摘录打开原稿。")
                return
            key = LOCAL_READER
            try:
                text = with_notice(_mat_rt.service(self).local_source)()
            except ValueError as exc:
                self.alert(str(exc))
                return
            if not text.strip() or reader_anchor(key, text) != expected:
                self.alert("本地原稿已变化，请重新进入练习。" if from_wait else "本地原稿已变化，请重新打开学习库。")
                return
        elif local is not None:
            if self.page != "material_local" or _mat_rt.selection_context(self) is not expected:
                return
            from .material_input import LOCAL_READER
            key = LOCAL_READER
            text, status = local
        else:
            if (self.page != "ai_form" or _ai_rt.form_context(self) is not expected
                    or expected["mode"] != "analyze" or _mat_rt.file_busy(self) or _ai_rt.has_active_request(self)):
                return
            key = expected["key"]
            status = _ai_rt.form_status(self)
            text = str(_ai_rt.form_fields(self)["source_text"].value or "")
        svc = _mat_rt.service(self)

        def active():
            return _mat_rt.reader_active(self, context, svc)

        def speak(value):
            if active():
                if not getattr(self.platform, "tts_ready", False):
                    raise ValueError("暂时无法朗读，请查看原文或稍后再试。")
                self.speak_text(value)

        def stop():
            if active():
                from .course_answer_runtime import advance_audio_serial
                advance_audio_serial(self)
                self.platform.stop()

        speaker = speak if getattr(self.platform, "tts_ready", False) else None
        if guide is not None:
            context = _mat_rt.begin_selection_page(self)
            children = build_guide_page(guide, active=active, on_back=self.go_back,
                                        on_lookup=with_notice(svc.reader_dictionary), on_speak=speaker, on_stop=stop,
                                        listen_first=listen_first)
            self.screen("material_reader", "短篇精读", *children,
                        **native_form_args("material_reader", children))
            return

        from .materials.model import ReaderPage
        deck = svc.clip_deck()
        try:
            model = (ReaderPage((), 0) if review and not text.strip()
                     else with_notice(svc.local_reader)(text, key))
        except ValueError as exc:
            if saved_reader:
                self.alert(str(exc))
            else:
                status.text = str(exc)
            return
        if not saved_reader and local is None and self.save_ai_form() is False:
            return

        def save(start):
            try:
                svc.bookmark_line(key, text, start)
            except Exception as exc:
                if not _locked(exc):
                    raise
                raise ValueError(BUSY_STATUS) from exc

        actions = ClipActions(
            with_notice(lambda: deck.cards(key, text, model.lines)),
            with_notice(lambda line, word: deck.add(key, text, line, word)),
            with_notice(deck.change), with_notice(deck.undo),
            lambda card, cards: other_contexts(card, model.lines, cards),
            lambda card: original_context(card, model.lines),
            lambda cards: listening_sources(cards, model.lines))
        try:
            children = build_reader_page(model, active=active, on_back=self.go_back, on_mark=save,
                                         on_speak=speaker,
                                         on_lookup=with_notice(svc.reader_dictionary), clips=actions, review=review,
                                         on_support=with_notice(svc.reader_support),
                                         on_word_hints=with_notice(svc.reader_word_hints),
                                         on_grammar_hints=with_notice(svc.reader_grammar_hints),
                                         on_matching_lines=matching_lines,
                                         listen_first=listen_first, on_stop=stop,
                                         return_caption="返回练习" if from_wait else None)
        except ValueError as exc:
            if saved_reader:
                self.alert(str(exc))
            else:
                status.text = str(exc)
            return
        context = _mat_rt.begin_selection_page(self)
        title = "先听原稿" if listen_first else "摘录复习" if review else "本地逐句读"
        self.screen("material_reader", title, *children,
                    **native_form_args("material_reader", children))

    @page_view()
    def show_material_selection(self, widget=None, **kwargs):
        active_context = _ai_rt.form_context(self)
        if self.page != "ai_form" or not active_context or active_context["mode"] != "analyze":
            return
        if _ai_rt.has_active_request(self) or _mat_rt.file_busy(self):
            return
        form_context = active_context.copy()
        text = str(_ai_rt.form_fields(self)["source_text"].value or "")
        svc = _mat_rt.service(self)
        try:
            full = svc.validate_full_selection(text)
        except ValueError as exc:
            _ai_rt.form_status(self).text = str(exc)
            return
        self.save_ai_form()
        saved = svc.current_selection_or_empty(text, draft_key=form_context["key"])
        context = _mat_rt.begin_selection_page(self)
        model = build_selection_page_model(text, svc.paragraph_ranges(text), saved["spans"])

        def apply(full_text=False):
            if self.page != "material_selection" or _mat_rt.selection_context(self) is not context:
                return
            chosen = None if full_text else [(a, b) for control, a, b in controls if control.value]
            try:
                svc.save_selection(
                    form_context["key"],
                    expected_text=text,
                    full_selection=full,
                    chosen_ranges=chosen,
                )
            except ValueError as exc:
                status.text = str(exc)
                return
            except Exception as exc:
                if not _locked(exc):
                    raise
                status.text = BUSY_STATUS
                return
            self.show_ai_form("analyze", input_id=form_context.get("input_id"))

        widgets, controls, status = build_selection_page(
            model,
            on_apply_selected=lambda: apply(False),
            on_apply_full=lambda: apply(True),
        )
        self.screen("material_selection", "选择发送范围", *widgets,
                    **native_form_args("material_selection", widgets))

    async def read_material_file(self, widget=None, **kwargs):
        context = _ai_rt.form_context(self)
        if self.page != "ai_form" or not context or context["mode"] != "analyze":
            return
        if _ai_rt.has_active_request(self):
            _ai_rt.form_status(self).text = "请等待当前材料任务完成后再导入。"
            return
        token = self._page_token
        if _mat_rt.file_busy(self):
            return
        _mat_rt.set_file_busy(self, True)
        phase = "read"
        try:
            data = await self.platform.import_material_text()
            if (
                data is None
                or self.page != "ai_form"
                or self._page_token != token
                or _ai_rt.form_context(self) is not context
            ):
                return
            svc = _mat_rt.service(self)
            phase = "decode"
            text = svc.decode_material_text(data)
            _ai_rt.form_fields(self)["source_text"].value = text
            phase = "save"
            if self.save_ai_form() is False:
                return  # Preserve the form's precise rejection and its input.
            svc.save_material_origin(text, "utf8_file")
            _ai_rt.form_status(self).text = "文本已导入，可编辑后再解析。"
        except Exception as exc:
            record_material_input_error(phase, exc)
            if self.page == "ai_form" and self._page_token == token and _ai_rt.form_context(self) is context:
                _ai_rt.form_status(self).text = import_error_message(phase)
        finally:
            _mat_rt.set_file_busy(self, False)

    def material_study(self):
        return _mat_rt.service(self).study_store()

    def material_study_actions(self, identity):
        svc = _mat_rt.service(self)
        summary = svc.actions_summary(identity, diagnostics=self.diagnostics())
        if summary is None:
            return []

        def append_lessons():
            try:
                svc.extend_study(identity, summary.extension)
            except ValueError as exc:
                self.alert(str(exc))
                return
            self.show_material_study(identity)

        enrollment_widgets = (
            self.material_enrollment_actions(identity)
            if summary.model.has_study_or_check and summary.model.has_targets
            else []
        )
        return build_material_actions_widgets(
            summary.model,
            enrollment_widgets=enrollment_widgets,
            on_senses=lambda: self.show_material_senses(identity),
            on_pretest=lambda: self.start_material_pretest(identity),
            on_study=lambda: self.show_material_study(identity),
            on_extend=append_lessons,
            on_pretest_added=lambda: self.start_material_pretest(identity, append=True),
        )

    @page_view(detail=True, refresh=True)
    def show_material_candidate_facts(self, identity, target_id):
        svc = _mat_rt.service(self)
        item = svc.candidate_fact(identity, target_id)
        if item is None:
            self.alert("相关依据已变化，原检查记录已保留。")
            return
        self.diagnostics().expose_visible([(item["id"], ability) for ability in item["abilities"]])
        model = build_candidate_facts_model(item)

        def speak():
            reading = svc.verify_candidate_reading(identity, target_id, item["reading"])
            if reading and self.page == "material_candidate_facts":
                self.speak_text(reading)

        widgets = build_candidate_facts_page(
            model,
            on_speak=speak,
            on_back=lambda: self.show_material_task(identity),
        )
        self.screen("material_candidate_facts", "核对内容", *widgets,
                    **native_form_args("material_candidate_facts", widgets))

    def material_enrollment_actions(self, identity):
        decision = _mat_rt.service(self).enrollment_action(identity, workflow=self.material_workflow())
        return build_enrollment_action_widgets(
            decision,
            on_enroll=lambda: self.show_material_enrollment(identity),
            on_retain=lambda pid: self.show_ai_proposal(pid),
            on_admission=lambda: self.show_material_ability_admission(identity),
        )

    @page_view(detail=True, refresh=True)
    def show_material_ability_admission(self, identity):
        svc = _mat_rt.service(self)
        options = svc.admission_options(identity)
        context = _mat_rt.begin_admission_page(self)
        pending = {}
        model = build_admission_page_model(options)

        def active():
            return self.page == "material_enrollment" and _mat_rt.admission_context(self) is context

        def refresh(widget=None):
            if widget is not None and not active():
                return
            selected = {
                cid: [ability for ability, control in choices.items() if control.value]
                for cid, choices in controls.items()
            }
            selected = {cid: values for cid, values in selected.items() if values}
            try:
                preview = svc.preview_ability_admission(identity, selected)
            except ValueError as exc:
                pending.clear()
                status.text = str(exc)
                confirm_button.enabled = False
                return
            pending["preview"] = preview
            status.text = format_admission_status(preview)
            confirm_button.enabled = True

        def confirm():
            if not active() or "preview" not in pending:
                return
            try:
                svc.enroll_ability_admission(pending["preview"])
            except ValueError as exc:
                status.text = str(exc)
                return
            except Exception as exc:
                if not _locked(exc):
                    raise
                status.text = BUSY_STATUS
                return
            self.continue_learning()

        widgets, controls, status, confirm_button = build_admission_page(
            model,
            on_toggle=refresh,
            on_confirm=confirm,
            on_cancel=lambda: self.show_material_task(identity),
        )
        _mat_rt.set_admission_controls(self, controls)
        refresh()
        # The visible meaning itself is an exposure, still owned by the
        # candidate. Accepted mappings project its actual timestamp read-only.
        self.diagnostics().expose_visible([(cid, "understanding") for cid in controls])
        self.screen("material_enrollment", "选择已核能力", *widgets,
                    **native_form_args("material_enrollment", widgets))

    def start_material_pretest(self, identity, *, append=False):
        try:
            episode = _mat_rt.service(self).start_pretest(
                identity,
                self.learning_preferences()["enabled"],
                append=append,
            )
        except ValueError as exc:
            self.alert(str(exc))
            return
        self.continue_diagnostic(episode["id"])

    @page_view(detail=True, refresh=True)
    def show_material_study(self, identity):
        svc = _mat_rt.service(self)
        state, revised, error_msg = svc.present_or_revision(identity)
        if state is None:
            if revised:
                owner = _mat_rt.begin_lesson_revision_page(self)

                def refresh():
                    if self.page != "material_study" or _mat_rt.lesson_revision_owner(self) is not owner:
                        return
                    try:
                        svc.refresh_lesson(identity, revised)
                    except ValueError as error:
                        self.alert(str(error))
                        return
                    self.show_material_study(identity)

                widgets = build_lesson_revision_page(
                    LessonRevisionModel(title=revised["item"]["title"]),
                    on_refresh=refresh,
                    on_later=lambda: self.show_material_task(identity),
                )
                self.screen("material_study", "讲解已更新", *widgets,
                            **native_form_args("material_study", widgets))
            else:
                self.alert(error_msg)
            return

        _mat_rt.set_study_id(self, identity)
        row = next((row for row in state["lessons"] if row["completed_at"] is None), None)
        if row is None:
            widgets = build_study_done_page(
                enrollment_widgets=self.material_enrollment_actions(identity),
                on_pretest=lambda: self.start_material_pretest(identity),
                on_back=lambda: self.show_material_task(identity),
            )
            self.screen("material_study", "本批讲解已看完", *widgets,
                        **native_form_args("material_study", widgets))
            return

        item = row["item"]
        model = build_study_lesson_model(identity, state, row)

        def speak(text):
            if self.page != "material_study" or not svc.is_current_lesson(identity, item["id"]):
                return
            svc.record_lesson_tts(identity)
            self.speak_text(text)

        def advance():
            if self.page != "material_study" or _mat_rt.study_id(self) != identity:
                return
            try:
                svc.advance_lesson(identity, item["id"])
            except ValueError as exc:
                self.alert(str(exc))
                return
            self.show_material_study(identity)

        lesson_widget = None
        if not model.dictionary_only:
            from .structured_lesson_ui import teaching_block

            lesson_widget = teaching_block(u, item, speak=speak)

        widgets = build_study_lesson_page(
            model,
            lesson_widget=lesson_widget,
            on_speak=speak,
            on_advance=advance,
            on_later=lambda: self.show_material_task(identity),
        )
        self.screen("material_study", "先看讲解", *widgets,
                    **native_form_args("material_study", widgets))

    @page_view(detail=True, refresh=True)
    def show_material_enrollment(self, identity):
        svc = _mat_rt.service(self)
        try:
            preview, targets_with_admitted = svc.load_enrollment_form(identity)
        except ValueError as exc:
            self.alert(str(exc))
            return
        context = _mat_rt.begin_enrollment_page(self, identity=identity, preview=preview)
        model = build_enrollment_page_model(preview, targets_with_admitted)

        def confirm():
            if self.page != "material_enrollment" or _mat_rt.enrollment_context(self) is not context:
                return
            try:
                selected = {
                    cid: [ability for ability, control in choices.items() if control.value]
                    for cid, choices in controls.items()
                }
                svc.enroll_material(identity, {**preview, "abilities": selected})
            except ValueError as exc:
                status.text = str(exc)
                return
            self.continue_learning()

        widgets, controls, status = build_enrollment_page(
            model,
            on_confirm=confirm,
            on_cancel=lambda: self.show_material_task(identity),
        )
        _mat_rt.set_ability_controls(self, controls)
        self.screen("material_enrollment", "加入相关内容", *widgets,
                    **native_form_args("material_enrollment", widgets))
