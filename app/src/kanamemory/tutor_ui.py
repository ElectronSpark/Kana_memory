"""Resumable, bounded tutoring beside the existing deterministic practice lanes.

Network work runs away from the UI thread. A response is useful only while the
same page, request and learning context are still current; navigation never
silently appends a late question. Generated practice is not a new SRS unit.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy

from .native_widget_controls import form_args as native_form_args
from . import tutor_runtime as _tutor_rt
from . import ui_components as u
from .answer_result_ui import answer_furigana_block
from .navigation import page_view
from .question_instruction_ui import instruction_widgets, question_answer_space
from .question_support import (
    build_prompt_block,
    learning_question_display,
    learning_text_role,
    option_labels,
    prompt_audio_text,
)
from .tutor.display import (
    assistant_exposed_targets,
    build_background_gloss_model,
    build_center_model,
    build_chat_model,
    build_feedback_model,
    build_loading_model,
    build_message_models,
    build_reorder_model,
    build_wait_model,
    collect_exposed_targets,
    should_request_model,
    split_tutor_history as _split_tutor_history,
    tutor_message_targets as _tutor_message_targets,
)
from .tutor.model import TUTOR_BUSY_STATUS, TUTOR_CHAT_INVALID_STATUS, TUTOR_PAGES
from .tutor.service import presented_attempt as _presented_attempt
from .tutor.service import profile_target_ids as _profile_target_ids
from .tutor.ui.pages import (
    build_background_gloss_label,
    build_center_page,
    build_chat_page,
    build_empty_wait_page,
    build_feedback_page,
    build_loading_page,
    build_message_nodes,
    build_profile_page,
    build_reorder_controls,
    build_review_panel,
    build_suggestion_button,
    build_unavailable_input_controls,
    build_wait_page,
)
from .tutor_runtime import current_question_ids as _current_question_ids
from .tutor_runtime import page_draft_debouncer


INVALID_ANSWER = "这次输入尚未保存。请缩短至 4000 字以内，或删除不支持的字符。"


class TutorUIMixin:
    def tutor_store(self):
        return _tutor_rt.tutor_store(self)

    def _tutor_context(self):
        queue_kinds = self._queue_kinds if hasattr(self, "_queue_kinds") else None
        audio_ready = bool(self.platform.tts_ready) if queue_kinds is not None else False
        handwriting_ready = (self.model_state == "ready") if queue_kinds is not None else False
        return _tutor_rt.service(self).prepare_context(
            self.learning_preferences()["enabled"],
            queue_kinds=queue_kinds,
            audio_ready=audio_ready,
            handwriting_ready=handwriting_ready,
        )

    def _tutor_row(self, row_id):
        return next((row for row in self.tutor_store().snapshot()["entries"] if row["id"] == row_id), None)

    @page_view()
    def show_tutor_center(self, widget=None, **kwargs):
        from .native_study_pages import StudyPage, native_args, section

        self.tutor_store().start()
        state = self.tutor_store().snapshot()
        model = build_center_model(state)
        widgets = build_center_page(
            model,
            on_continue=self.continue_tutor,
            on_ask=lambda: self.show_tutor_chat(general=True),
            on_resume_chat=lambda: self.show_tutor_chat(),
            on_profile=self.show_tutor_profile,
            on_settings=self.show_ai_service_settings,
        )
        ai_ready = self.ai_connection_status().get("ready")

        def choose_online(widget=None):
            if self.page == "tutor_center":
                return self.continue_tutor(use_ai=True, force_ai=True)

        if ai_ready:
            widgets.append(u.button("问 AI · 帮我选下一题", choose_online, compact=True))
        focus = _tutor_rt.service(self).current_review_focus()
        if focus:
            review, title = focus
            def cancel(widget=None):
                if self.page == "tutor_center":
                    self._change_review_focus(review, cancel=True)
                    self.show_tutor_center()
            widgets.append(u.button(f"取消复习重点 · {title}", cancel, compact=True, multiline=True))
        def native():
            p = StudyPage()
            primary = p.button("tutor.continue", model.primary_caption, self.continue_tutor, style="primary")
            coach = [p.button("tutor.ask", "问 AI", lambda: self.show_tutor_chat(general=True))]
            if model.show_resume_chat:
                coach.append(p.button("tutor.resume.chat", "继续上次对话", self.show_tutor_chat))
            if ai_ready:
                coach.append(p.button("tutor.ask.next", "问 AI · 帮我选下一题", choose_online))
            profiles = [p.button("tutor.profile", "学习画像", self.show_tutor_profile),
                        p.button("tutor.settings", "AI 服务", self.show_ai_service_settings)]
            if focus:
                profiles.append(p.button("tutor.focus.cancel", f"取消复习重点 · {title}", cancel))
            return p.page([section("主动提问", *coach), section("学习画像与重点", *profiles)], dock=[primary])

        self.screen("tutor_center", "针对性练习", *widgets, **native_args(native))

    @page_view(replace=True)
    def continue_tutor(self, widget=None, *, use_ai=False, force_ai=False, **kwargs):
        if _tutor_rt.busy(self):
            return
        self.tutor_store().start()
        context = self._tutor_context()
        row = self.tutor_store().current(self.learning_preferences()["enabled"], context["scope"])
        if row:
            self.show_tutor_question(row)
            return
        harness = context.get("harness", {})
        if harness.get("action") in {"instruction", "continue_course"}:
            target = harness.get("target_id")
            if target:
                # The course controller retains its own first-study, pending
                # question and prerequisite ordering. Never enroll by AI guess.
                self.continue_learning()
            else:
                self.show_study_path_add()
            return
        correction = bool(context.get("correction_row_id"))
        if context.get("decision") == "disabled" or context.get("decision") == "wait" and not correction:
            self._show_tutor_wait(context)
            return
        state = self.tutor_store().snapshot()
        # Only the explicit model-selection action opts into an online request.
        needs_model, correction, native_routes = should_request_model(context, state, force_ai=force_ai)
        if (
            use_ai
            and needs_model
            and self.ai_connection_status().get("ready")
            and (context.get("scope", {}).get("targets") or correction or native_routes)
        ):
            self.start_tutor_request("next", context=context)
            return
        self._tutor_use_local(context)

    def _show_tutor_wait(self, context):
        model = build_wait_model(context)
        widgets = build_wait_page(model, on_continue=self.continue_tutor, on_back=self.show_ai_center)
        self.screen("tutor_wait", "稍后再练", *widgets,
                    **native_form_args("tutor_wait", widgets))

    def _tutor_use_local(self, context=None):
        context = context or self._tutor_context()
        candidate = next(iter(context.get("candidates", [])), None)
        if candidate and candidate.get("native_lane"):
            self._tutor_resume_native(candidate)
            return
        question = _tutor_rt.service(self).local_next_question(context)
        if question is None:
            if context.get("decision") in {"wait", "disabled"}:
                self._show_tutor_wait(context)
            else:
                self.screen("tutor_wait", "暂时没有合适的题目", *build_empty_wait_page(on_back=self.show_ai_center))
            return
        self.tutor_store().append_question(question, context["scope"], self.learning_preferences()["enabled"], source="local")
        row = self.tutor_store().current(self.learning_preferences()["enabled"], context["scope"])
        if row:
            self.show_tutor_question(row)
        else:
            self._show_tutor_wait(self._tutor_context())

    def _tutor_resume_native(self, candidate):
        from .tutor_native_routes import resume_native_route

        if not resume_native_route(self, candidate):
            self._show_tutor_wait(self._tutor_context())

    def show_tutor_question(self, current):
        queued = _tutor_rt.peek_answer_draft(self)
        if queued is not None and not current.get("result"):
            pending = queued.pending_for(current["id"])
            if pending is not None and "answer" in pending:
                live = {key: pending[key] for key in ("answer", "kana_script") if key in pending}
                current = {**current, "draft": {**(current.get("draft") or {}), **live}}
        _tutor_rt.set_current(self, deepcopy(current))
        _tutor_rt.set_answer_input(self, None)
        if current.get("result"):
            self.show_tutor_feedback(current["result"])
            return
        q, draft = current["question"], current.get("draft") or {}
        _tutor_rt.set_answer_state(self, deepcopy(draft))
        row_id = current["id"]
        svc = _tutor_rt.service(self)
        status_label = u.label("", size=12, color=u.MUTED)
        _tutor_rt.set_status(self, status_label)

        def active():
            return (self.page == "tutor_question" and _tutor_rt.status(self) is status_label
                    and (_tutor_rt.current(self) or {}).get("id") == row_id)

        from .learning_questions import missing_listening_audio
        if missing_listening_audio(q):
            def skip_missing(widget):
                if not active() or TutorUIMixin.flush_tutor_answer_draft(self) is False:
                    return
                from .draft_debounce import is_database_locked
                try:
                    self.tutor_store().skip_unavailable_input(row_id)
                except (KeyError, ValueError):
                    status_label.text = "题目已变化，请返回后继续。"
                    return
                except Exception as exc:
                    if not is_database_locked(exc):
                        raise
                    status_label.text = "数据库正忙，暂未跳过。请再试一次。"
                    return
                self.continue_tutor()

            self.screen("tutor_question", "针对性练习", u.label("这道题缺少录音，本题不计分。"),
                        u.button("跳过听力", skip_missing, primary=True), status_label, answer_id=row_id)
            return

        def submit(answer, *, revealed=False):
            if active():
                self.submit_tutor_answer(answer, revealed=revealed, row_id=row_id)

        def play_prompt(widget=None):
            if active():
                self.play_tutor_prompt(row_id=row_id, on_heard=heard)

        focus_field = None

        def heard():
            if active():
                first_play = not actions[0].enabled
                actions[0].enabled = True
                if first_play and focus_field is not None:
                    u.focus_answer(focus_field, active)
                if panel is not None and list(panel.children) != options:
                    panel.clear()
                    panel.add(*options)

        panel = None
        options = []
        actions = [
            u.button("显示答案", lambda w: submit("", revealed=True),
                     compact=True, font_size=12, flex=1),
            u.button("问 AI", lambda w: self.open_tutor_question(source="tutor", question_id=row_id) if active() else None,
                     compact=True, font_size=12, flex=1),
        ]
        actions[0].enabled = not q.get("audio_text") or bool(draft.get("audio_ok"))
        from .question_presentation import has_public_prompt
        public_prompt = has_public_prompt(q)
        if public_prompt and prompt_audio_text(q):
            actions.append(u.speaker_button(play_prompt, "朗读题干"))
        children = []
        prompt = None
        # One read per displayed question: words the learner has not learned keep their kana (display only).
        course_known = svc.known_word_ids()
        if q.get("audio_text"):
            children.append(u.prompt_replay(play_prompt))
        elif public_prompt and q.get("input_mode") not in {"pitch_fill", "pitch_identify"}:
            prefs = svc.prompt_preferences()
            if q.get("input_mode") == "multi_cloze":
                from .multi_cloze_ui import prompt_view

                prompt = prompt_view(self, u, q, draft, prefs, known_ids=course_known)
            else:
                prompt = build_prompt_block(self, q, prefs, size=20, known_ids=course_known)
            prompt._feedback_fragment.update({
                "kind": "tutor_question",
                "row_id": row_id,
                "question": deepcopy(q),
                "draft": deepcopy(draft),
            })
            children.append(prompt)
        children.extend(instruction_widgets(u, q, course_known, active=active))
        children.append(u.row(*actions))
        # As on the course page, never show an unbound snapshot gloss before grading.
        display_info = learning_question_display(q) if public_prompt else {}
        if display_info.get("context_hint"):
            children.append(u.label(display_info["context_hint"], size=13, color=u.MUTED))
        if display_info.get("background_glosses"):
            known = svc.independent_ready_ids()
            gloss_model = build_background_gloss_model(display_info["background_glosses"], known)
            if gloss_model is not None:
                children.append(build_background_gloss_label(gloss_model))
        mode = q.get("input_mode", "choice")
        if mode in {"pitch_fill", "pitch_identify"}:
            def save_pitch(updated):
                self.tutor_store().save_draft(row_id, updated)
                _tutor_rt.answer_state(self).update(deepcopy(updated))

            controls = self.learning_pitch_controls(
                q,
                draft,
                on_change=save_pitch,
                on_submit=submit,
                is_active=active,
            )
            controls._feedback_fragment = {
                "kind": "tutor_question",
                "row_id": row_id,
                "question": deepcopy(q),
                "draft": deepcopy(draft),
            }
            children.append(controls)
        elif mode == "multi_cloze":
            from .multi_cloze_ui import controls as cloze_controls

            def save_cloze(updated):
                self.tutor_store().save_draft(row_id, updated)
                _tutor_rt.answer_state(self).update(deepcopy(updated))

            def submit_cloze(answer):
                submit(answer)
                return not active()

            children.append(
                cloze_controls(
                    self,
                    u,
                    q,
                    draft,
                    save_cloze,
                    submit_cloze,
                    active,
                    prompt=prompt,
                    known_ids=course_known,
                )
            )
        elif mode == "choice":
            # Captions may carry kana (all options or none); the callbacks keep the raw choice.
            labels = option_labels(q, course_known)
            options = [
                u.button(
                    labels.get(choice, choice),
                    lambda w, answer=choice: submit(answer),
                    multiline=True,
                    text_role=learning_text_role(q, "choice"),
                )
                for choice in q.get("choices", [])
            ]
            u.choice_bank(options)
            if q.get("audio_text") and not draft.get("audio_ok"):
                panel = u.col(u.label("先听题目，播放完成后显示选项。", size=13, color=u.MUTED))
                children.extend(u.answer_space(panel))
                children.append(panel)
            else:
                children.extend(u.answer_space(*options))
                children.extend(options)
        elif mode == "reorder":
            from .word_blocks import (reorder_blanks_left, reorder_cue_index, reorder_filled_prompt,
                                      reorder_labels, reorder_undo_notice)
            choices = q.get("choices", [])
            used = draft.get("parts", [])
            labels = reorder_labels(choices)
            fixed = reorder_cue_index(q)
            composed = None
            if fixed is not None:
                composed = reorder_filled_prompt(q, [choices[i] for i in used], labels=labels, used=used)
            reorder_model = build_reorder_model(
                choices, used, labels, fixed=fixed, remaining=reorder_blanks_left(q, used), prompt=composed,
                undo_notice=reorder_undo_notice(q, used),
            )
            widgets = build_reorder_controls(
                reorder_model,
                on_add_part=lambda idx: self.add_tutor_part(idx, row_id=row_id) if active() else None,
                on_delete_part=lambda: self.delete_tutor_part(row_id=row_id) if active() else None,
                on_submit=submit,
            )
            if composed and prompt is not None:
                children.remove(prompt)
                widgets[0]._feedback_fragment = prompt._feedback_fragment
            children.extend(widgets)
        else:
            from .answer_input_ui import answer_controls

            sys_ja = svc.system_japanese_enabled()
            can_submit = svc.input_available(q, system_japanese=sys_ja)
            def change_script(field):
                _tutor_rt.answer_state(self)["kana_script"] = field.kana_script
                self.save_tutor_answer(field)

            answer_input, controls = answer_controls(
                u,
                q,
                draft.get("answer", ""),
                self.save_tutor_answer,
                active,
                system_japanese=sys_ja,
                saved_script=draft.get("kana_script"), on_script_change=change_script,
                on_submit=(lambda w: submit(w.value or "")) if can_submit else None,
            )
            _tutor_rt.set_answer_input(self, answer_input)
            if can_submit:
                focus_field = answer_input
                send = u.button("提交", lambda w: submit(answer_input.value or ""), primary=True)
                children.extend(question_answer_space(u, q, send))
                children.extend(controls)
                children.append(send)
            else:
                children.extend(controls)
                def skip():
                    if active() and TutorUIMixin.flush_tutor_answer_draft(self) is not False:
                        self.tutor_store().skip_unavailable_input(row_id)
                        self.continue_tutor()

                children.extend(
                    build_unavailable_input_controls(on_skip=skip, on_settings=self.show_learning_settings)
                )
        children.append(status_label)
        self.screen("tutor_question", "针对性练习", *children, answer_id=row_id)
        if focus_field is not None and actions[0].enabled:
            u.focus_answer(focus_field, active)
        if draft.get("presented") is not True:
            self.tutor_store().save_draft(row_id, {"presented": True})
            _tutor_rt.answer_state(self)["presented"] = True
            _tutor_rt.current(self).setdefault("draft", {})["presented"] = True
        if q.get("audio_text"):
            # The sound is the prompt (播放题目): start it once when shown.
            from .answer_autoplay import autoplay_prompt

            async def play():
                if not active():
                    return
                started = TutorUIMixin.play_tutor_prompt(self, row_id=row_id, automatic=True, on_heard=heard)
                if started is not None:
                    await started

            autoplay_prompt(
                self,
                ("tutor", row_id),
                play,
                heard=lambda: bool((_tutor_rt.answer_state(self) or {}).get("audio_ok"))
                or not active(),
            )

    def save_tutor_answer(self, widget=None, **kwargs):
        answer_input = _tutor_rt.answer_input(self)
        if self.page != "tutor_question" or answer_input is None or (widget is not None and widget is not answer_input):
            return
        status = _tutor_rt.status(self)
        if not _tutor_rt.service(self).valid_answer_text(answer_input.value or ""):
            if status is not None:
                status.text = INVALID_ANSWER
            return False
        if status is not None and status.text == INVALID_ANSWER:
            status.text = ""
        state = _tutor_rt.answer_state(self)
        state["answer"] = answer_input.value or ""
        # Same save_draft as before, coalesced to at most one write per 0.25 s;
        # flush_tutor_drafts forces it before submit, navigation and exit.
        row_id = _tutor_rt.current(self)["id"]
        return _tutor_rt.queue_answer_draft(
            self, row_id, state, lambda: TutorUIMixin.flush_tutor_answer_draft(self))

    def flush_tutor_answer_draft(self):
        """Synchronously persist a pending typed tutor answer.

        None: nothing pending; False: a lock timeout, shown as a retry status.
        """
        draft = _tutor_rt.peek_answer_draft(self)
        if draft is None:
            return None
        result = None
        while (pending := draft.flush_now()) is not None:
            row_id, snapshot = pending
            # The queued input owns its text even if a retained page has
            # been remounted. The store merges durable, positive help flags.
            result = TutorUIMixin._persist_tutor_answer(self, row_id, snapshot)
            if result is False:
                break
        return result

    def _persist_tutor_answer(self, row_id, state):
        status = _tutor_rt.status(self)

        def busy():
            if status is not None and self.page == "tutor_question":
                status.text = TUTOR_BUSY_STATUS

        saved = _tutor_rt.service(self).persist_answer_draft(
            row_id,
            state,
            debouncer=_tutor_rt.peek_answer_draft(self),
            on_busy=busy,
        )
        if saved is False:
            return False
        if status is not None and getattr(status, "text", None) == TUTOR_BUSY_STATUS:
            status.text = ""
        return saved

    def flush_tutor_drafts(self):
        """Forced flush of the tutor answer and chat drafts; False if one failed."""
        results = (TutorUIMixin.flush_tutor_answer_draft(self), TutorUIMixin.flush_tutor_chat_draft(self))
        return False if any(result is False for result in results) else None

    def add_tutor_part(self, index, *, row_id):
        self._edit_tutor_part(index, row_id)

    def delete_tutor_part(self, *, row_id):
        self._edit_tutor_part(None, row_id)

    def _edit_tutor_part(self, index, row_id):
        from .word_blocks import proposed_blocks, reorder_cue_index
        from .draft_debounce import is_database_locked
        current = _tutor_rt.current(self)
        if self.page != "tutor_question" or not current or current["id"] != row_id:
            return
        question = current["question"]
        if index is not None and index == reorder_cue_index(question):
            return
        used = _tutor_rt.answer_state(self).get("parts", [])
        proposal = proposed_blocks(question["choices"], {"used": used}, index, fixed=reorder_cue_index(question))
        if proposal is None:
            return
        # Tutor snapshots store positions under "parts", unlike a course draft.
        try:
            saved = self.tutor_store().save_draft(row_id, {"parts": proposal["used"]})
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            _tutor_rt.status(self).text = "数据库正忙，词块尚未保存，请重试。"
            return
        self.show_tutor_question({**current, "draft": saved})

    def play_tutor_prompt(self, widget=None, *, row_id, automatic=False, on_heard=None, **kwargs):
        """Only the latest successful playback on this page can unlock an answer."""
        current = _tutor_rt.current(self)
        if self.page != "tutor_question" or not current or current["id"] != row_id:
            return
        q = current["question"]
        from .learning_questions import missing_listening_audio
        if missing_listening_audio(q):
            return
        from .question_presentation import has_public_prompt
        text = q.get("audio_text") or (prompt_audio_text(q) if has_public_prompt(q) else None)
        if not text:
            return
        token = self._page_token
        if not automatic:
            from .course_answer_runtime import advance_audio_serial
            advance_audio_serial(self)
        serial = getattr(self, "_audio_serial", 0)
        from .answer_autoplay import AUDIO_FOCUS_RETRY
        failed = "播放失败，本题尚未评分。请检查日语语音后重试。"
        unsaved = "语音已播放，但播放状态未保存。请重试；本题尚未评分。"

        def active():
            return (token == self._page_token and self.page == "tutor_question"
                    and current is _tutor_rt.current(self) and getattr(self, "_audio_serial", 0) == serial)

        async def play():
            from .diagnostic_events import record_error
            from .native_answer_ui import refresh

            if not active():
                return
            try:
                await self.platform.play(text)
            except Exception as exc:
                if active() and not getattr(exc, "app_stopped", False):
                    record_error("tutor_audio", "play", exc)
                    _tutor_rt.status(self).text = AUDIO_FOCUS_RETRY if getattr(exc, "audio_focus_denied", False) else failed
                    refresh(self)
                return
            if active():
                state = _tutor_rt.answer_state(self)
                try:
                    self.tutor_store().save_draft(row_id, {"audio_ok": True})
                except Exception as exc:
                    record_error("tutor_audio", "save", exc)
                    _tutor_rt.status(self).text = unsaved
                    refresh(self)
                    return
                state.update(audio_ok=True)
                if _tutor_rt.status(self).text in (failed, AUDIO_FOCUS_RETRY, unsaved, "请先成功播放题目。"):
                    _tutor_rt.status(self).text = ""
                if on_heard:
                    on_heard()
                refresh(self)

        if automatic:
            return play()
        self.loop.create_task(play())

    def submit_tutor_answer(self, answer, *, revealed=False, row_id=None):
        current = _tutor_rt.current(self)
        if self.page != "tutor_question" or not current or row_id is not None and current["id"] != row_id:
            return
        # The typed draft reaches storage before the answer is graded.
        if TutorUIMixin.flush_tutor_answer_draft(self) is False:
            return
        q = current["question"]
        status = _tutor_rt.status(self)
        from .learning_questions import missing_listening_audio
        if missing_listening_audio(q):
            status.text = "题目缺少录音，无法评分。"
            return
        if not revealed and not _tutor_rt.service(self).valid_answer_text(answer or ""):
            status.text = INVALID_ANSWER
            return
        from .answer_input_ui import prepare_submission

        ready, answer = prepare_submission(
            q,
            answer,
            status,
            revealed=revealed,
            field=_tutor_rt.answer_input(self),
        )
        if not ready:
            return
        if not revealed and not str(answer or "").strip():
            status.text = "请先作答。"
            return
        if q.get("audio_text") and not (_tutor_rt.answer_state(self) or {}).get("audio_ok"):
            status.text = "请先成功播放题目。"
            return
        try:
            context = self._tutor_context()
            result = self.tutor_store().submit(
                current["id"],
                str(answer or ""),
                self.learning_preferences()["enabled"],
                context["scope"],
                revealed=revealed,
            )
        except (KeyError, ValueError):
            status.text = "题型或学习范围已变化，原题和草稿已保留。"
            return
        except Exception as exc:
            from .draft_debounce import is_database_locked
            if not is_database_locked(exc):
                raise
            status.text = "数据库正忙，本题尚未提交，请重试。"
            return
        self.platform.stop()
        _tutor_rt.set_current(self, self._tutor_row(current["id"]))
        self.show_tutor_feedback(result)

    def show_tutor_feedback(self, result):
        from .answer_autoplay import autoplay_answer
        from .learning_pitch_ui import answer_diagram
        from .pitch_practice import answer_label, is_pitch_question
        from .spelling_display import near_miss_block

        current = _tutor_rt.current(self)
        q, row_id = current["question"], current["id"]
        pitch = is_pitch_question(q)
        from .answer_playback import answer_playback
        playback = answer_playback(q, self._learning_answer_audio_text(q))
        text = playback.manual
        answer = (
            answer_diagram(self, q, reveal=True)
            if pitch
            else answer_furigana_block(
                self, q, size=20, flex=1, reserved_width=60 if text else 0,
                text_role=learning_text_role(q, "answer"),
            )
        )
        answer._feedback_fragment = {"kind": "tutor_feedback", "question": deepcopy(q), "result": deepcopy(result)}

        def play_answer(widget=None, **kwargs):
            if self.page == "tutor_feedback" and _tutor_rt.current(self)["id"] == row_id:
                self.tutor_store().mark_exposed(q["target_id"])
                self.speak_text(text)

        near = near_miss_block(self, q, result, text_role=learning_text_role(q, "answer"))
        entered = result.get("answered_text", "")
        pitch_entered = answer_label(q, entered) if pitch and entered else None
        item = _tutor_rt.service(self).get_learning_item(q["target_id"])
        model = build_feedback_model(
            q,
            result,
            has_answer_audio=bool(text),
            has_near_miss=near is not None,
            has_detail_item=bool(item),
            pitch_entered_label=pitch_entered,
        )
        widgets = build_feedback_page(
            model,
            answer_widget=answer,
            near_miss_widget=near,
            on_play_answer=play_answer,
            on_ask=lambda: self.open_tutor_question(source="tutor", question_id=row_id, after_answer=True),
            on_detail=lambda: self.show_learning_detail(item, answer_context=(deepcopy(q), deepcopy(result))),
            on_finish=lambda: self.finish_tutor_question(row_id=row_id),
        )
        self.screen("tutor_feedback", "训练反馈", *widgets)
        # Reopening frozen feedback is another answer exposure even when the
        # automatic speaker deduplicates playback after returning to this page.
        self.tutor_store().mark_exposed(q["target_id"])
        autoplay_answer(self, playback.keyword, ("tutor", row_id))

    def finish_tutor_question(self, widget=None, *, row_id=None, **kwargs):
        current = _tutor_rt.current(self)
        if self.page != "tutor_feedback" or row_id is not None and current["id"] != row_id:
            return
        self.tutor_store().complete(current["id"])
        self.continue_tutor()

    def _tutor_origin_row(self, origin):
        row = _tutor_rt.service(self).origin_row(
            origin,
            tutor_row_lookup=self._tutor_row,
            enabled_kinds_getter=lambda: self.learning_preferences()["enabled"],
            ai_scope_getter=self._ai_scope,
        )
        if row is None and origin.get("source") == "learning":
            from .course_answer_runtime import answer_session
            from .day0_practice import is_day0_question
            session = answer_session(self)
            q = session.question
            if is_day0_question(q) and q.get("id") == origin.get("question_id"):
                view = session.feedback_view
                result = view[1] if view and view[0] == q["id"] else None
                return {"question": q, "draft": session.state, "result": result}
        return row

    def _tutor_unanswered_rows(self):
        """Read pending destinations without advancing any practice lane."""
        return _tutor_rt.service(self).unanswered_rows()

    def _mark_visible_tutor_help(self, target_ids, *, abilities_by_target=None, sources=None):
        _tutor_rt.service(self).mark_visible_help(
            self._tutor_unanswered_rows(),
            _tutor_rt.current_question_ids(self),
            target_ids,
            abilities_by_target=abilities_by_target,
            sources=sources,
            on_learning_draft=lambda qid, draft: _tutor_rt.sync_course_draft(self, qid, draft),
        )

    def open_tutor_question(self, *, source, question_id, after_answer=False):
        if source not in {"learning", "ai", "tutor"}:
            return
        expected = {
            "learning": {"learning_question", "learning_feedback"},
            "ai": {"ai_question", "ai_feedback"},
            "tutor": {"tutor_question", "tutor_feedback"},
        }
        if self.page not in expected[source] or _tutor_rt.current_question_ids(self).get(source) != question_id:
            return
        # Help reads/updates the origin's stored draft: persist typing first.
        if source == "learning" and self.page == "learning_question" and self.flush_learning_draft() is False:
            return
        if source == "ai" and self.page == "ai_question" and self.flush_ai_answer_draft() is False:
            return
        if TutorUIMixin.flush_tutor_drafts(self) is False:
            if self.page != "tutor_question":
                self.alert("提问草稿尚未保存，请重试。")
            return
        from .draft_debounce import is_database_locked
        try:
            self._open_tutor_origin(source, question_id, after_answer)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            self.alert("数据库正忙，暂时无法打开提问。请重试。")

    def _open_tutor_origin(self, source, question_id, after_answer):
        origin = {"source": source, "question_id": question_id, "target_id": "", "after_answer": bool(after_answer)}
        row = self._tutor_origin_row(origin)
        if row is None:
            return
        origin["target_id"] = row["question"]["target_id"]
        origin["after_answer"] = bool(row.get("result"))
        self.tutor_store().start()
        state = self.tutor_store().snapshot()
        draft = state.get("chat_draft", "") if state.get("chat_context") == origin else ""
        self.tutor_store().save_chat_draft(draft, origin)
        self.show_tutor_chat()

    def _visible_tutor_history(self, state, origin, row):
        # Apply answer protection before splitting or offering an expansion.
        show_history = (
            origin.get("source") == "general"
            or bool(origin.get("after_answer"))
            or bool(row and (row.get("draft", {}).get("assisted") or row.get("result")))
        )
        if not show_history:
            return []
        messages = [
            message
            for message in state.get("messages", [])
            if not origin.get("target_id") or origin["target_id"] in _tutor_message_targets(message)
        ]
        current_ids = _tutor_rt.current_question_ids(self)
        unassisted = {
            pending["question"]["target_id"]
            for source, pending in self._tutor_unanswered_rows()
            if not pending.get("draft", {}).get("assisted") and _presented_attempt(source, pending, current_ids)
        }
        return [message for message in messages if not _tutor_message_targets(message).intersection(unassisted)]

    def _tutor_message_nodes(self, messages, origin):
        nodes = build_message_nodes(build_message_models(messages, origin))
        for target_id in assistant_exposed_targets(messages):
            self.tutor_store().mark_exposed(target_id)
        return nodes

    def toggle_tutor_chat_history(self, widget=None, **kwargs):
        previous_ids = _tutor_rt.history_previous_ids(self)
        toggle = _tutor_rt.history_toggle(self)
        if self.page != "tutor_chat" or not previous_ids or widget is not None and widget is not toggle:
            return
        # Change only this container: retain the actual input widget, keyboard,
        # suggestions and in-flight work. Toggling never sends a question.
        self.save_tutor_chat_input()
        history_box = _tutor_rt.history_box(self)
        history_box.clear()
        expanded = not _tutor_rt.history_expanded(self)
        _tutor_rt.set_history_expanded(self, expanded)
        if expanded:
            state = self.tutor_store().snapshot()
            origin = _tutor_rt.chat_origin(self)
            messages = self._visible_tutor_history(state, origin, self._tutor_origin_row(origin))
            previous = [message for message in messages if message["id"] in previous_ids]
            history_box.add(*self._tutor_message_nodes(previous, origin))
        toggle.text = "收起之前的对话" if expanded else "之前的对话"

    @page_view()
    def show_tutor_chat(self, widget=None, *, general=False, **kwargs):
        # A repaint can otherwise replace unsaved text with the last stored value.
        if TutorUIMixin.flush_tutor_chat_draft(self) is False:
            if self.page != "tutor_chat":
                self.alert("提问草稿尚未保存，请重试。")
            return
        from .draft_debounce import is_database_locked
        try:
            self._draw_tutor_chat(general)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            self.alert("数据库正忙，暂时无法打开提问。请重试。")

    def _draw_tutor_chat(self, general):
        from .native_study_pages import StudyPage, caption, native_args, section
        from .native_widget_controls import set_value, widget_parts

        self.tutor_store().start()
        state = self.tutor_store().snapshot()
        if general:
            origin = {"source": "general", "question_id": "", "target_id": "", "after_answer": False}
            if state.get("chat_context") != origin:
                self.tutor_store().save_chat_draft("", origin)
                state = self.tutor_store().snapshot()
        origin = state.get("chat_context") or {
            "source": "general",
            "question_id": "",
            "target_id": "",
            "after_answer": False,
        }
        origin_copy = deepcopy(origin)
        row = self._tutor_origin_row(origin_copy)
        latest, previous = _split_tutor_history(self._visible_tutor_history(state, origin_copy, row))
        for target_id in assistant_exposed_targets(latest):
            self.tutor_store().mark_exposed(target_id)
        model = build_chat_model(
            state=state,
            origin=origin_copy,
            row=row,
            latest_messages=latest,
            has_previous_history=bool(previous),
            memory_notice=_tutor_rt.memory_notice(self),
        )
        def here(callback):
            def guarded(widget=None, **kwargs):
                if self.page == "tutor_chat" and _tutor_rt.chat_input(self) is controls.chat_input:
                    return callback(widget, **kwargs)
            return guarded

        widgets, controls = build_chat_page(
            model,
            on_change=self.save_tutor_chat_input,
            on_send=here(self.send_tutor_message),
            on_diagnostic=here(self.diagnostic_from_tutor),
            on_continue_after=here(self.continue_after_tutor_explanation),
            on_back=here(self.tutor_chat_back),
            on_toggle_history=here(self.toggle_tutor_chat_history),
        )
        _tutor_rt.set_chat_page_state(
            self,
            origin=origin_copy,
            chat_input_widget=controls.chat_input,
            chat_status_widget=controls.chat_status,
            suggestions_box_widget=controls.suggestions_box,
            history_box_widget=controls.history_box,
            history_previous_ids_set={message["id"] for message in previous},
            history_toggle_widget=controls.history_toggle,
        )
        # No network request on opening, resuming or redrawing a chat.
        _tutor_rt.cancel_suggestions_task(self)
        if row and row.get("result") and origin_copy.get("after_answer"):
            from .tutor_review import ASK
            panel = u.col()
            def review(widget=None):
                self._show_answer_review(row, panel, here)
            widgets.insert(widgets.index(controls.suggestions_box),
                           u.col(u.button("最近总卡在哪？", here(review), compact=True), panel))
            if any(m.get("role") == "user" and m.get("text", "").startswith(ASK) for m in latest):
                review()
        if self.ai_connection_status().get("ready"):
            def suggest(widget):
                box = controls.suggestions_box
                box.clear()
                try:
                    task_loop = asyncio.get_running_loop()
                except RuntimeError:
                    task_loop = self.loop
                _tutor_rt.replace_suggestions_task(
                    self, task_loop.create_task(self._load_tutor_suggestions(
                        deepcopy(origin_copy), deepcopy(row), self._page_token, box)))
            controls.suggestions_box.add(u.button("问 AI · 推荐问法", here(suggest), compact=True))
        def native():
            p = StudyPage()
            body = [
                section("导师" if message.is_assistant else "我的问题", caption(message.text, "body"))
                for message in model.latest_messages
            ]
            if not body and model.empty_history_hint:
                body.append(caption(model.empty_history_hint))
            if controls.history_toggle is not None:
                body[:0] = widget_parts(p, [controls.history_toggle, controls.history_box], "tutor.history")
            body.extend(widget_parts(p, widgets[3:3 + int(model.show_diagnostic_button)], "tutor.practice"))
            if row and row.get("result") and origin_copy.get("after_answer"):
                index = widgets.index(controls.suggestions_box)
                body.extend(widget_parts(p, [widgets[index - 1]], "tutor.review"))
            body.extend(widget_parts(p, [controls.suggestions_box], "tutor.suggestions"))
            if controls.chat_status.text:
                body.append(caption(controls.chat_status.text))
            dock = [
                p.field("tutor.question", str(controls.chat_input.value or ""),
                        lambda value: set_value(controls.chat_input, value), hint="继续提问…", multiline=True),
                p.button("tutor.send", "发送", here(self.send_tutor_message), style="primary"),
            ]
            if model.finished:
                body.append(p.button("tutor.continue.after", "继续练习", here(self.continue_after_tutor_explanation)))
            else:
                body.append(p.button("tutor.chat.back", model.back_caption, here(self.tutor_chat_back), style="quiet"))
            return p.page(body, dock=dock)

        self.screen("tutor_chat", "问 AI", *widgets, **native_args(native))

    def _change_review_focus(self, review, *, cancel):
        from .draft_debounce import is_database_locked
        try:
            saved = _tutor_rt.service(self).change_review_focus(review, cancel=cancel)
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            self.alert("数据库正忙，复习重点尚未保存，请重试。")
            return
        if not saved:
            self.alert("近期作答已变化，请重新查看建议。")

    def _show_answer_review(self, row, panel, here):
        from .answer_result_ui import shown_answer
        from .pitch_practice import answer_label, is_pitch_question
        from .question_presentation import has_public_prompt
        from .records.model import ABILITY_LABELS
        from .tutor.display import recall_description, review_description
        from .tutor_review import ASK
        q = row["question"]
        review, current = _tutor_rt.service(self).review_summary(q)
        panel.clear()
        if not review:
            panel.add(u.label("这道题暂时没有可用的复习记录。", size=13))
            return
        selected = current == review.key
        caption = None
        if selected:
            caption = "取消本题复习重点"
        elif review.status == "repeat":
            caption = "替换现有重点 · 优先复习 3 天" if current else "确认优先复习 3 天"
        summary = review_description(review, ABILITY_LABELS.get(review.ability, "本题"))
        if selected and review.pending_id:
            summary += " 已确认，保存作答后按有效记录调整。"
        history = recall_description(review.history)
        if history:
            summary += "\n" + history
        def change(widget):
            self._change_review_focus(review, cancel=selected)
            self._show_answer_review(row, panel, here)
        def ask(widget):
            self.use_tutor_suggestion(ASK + " " + summary + " 请用一句中文和一组简短日文对照解释。")
        prompt = q.get("prompt", "") if has_public_prompt(q) else ""
        answer = answer_label(q) if is_pitch_question(q) else shown_answer(q)
        panel.add(*build_review_panel(summary, prompt=prompt, answer=answer, focus_caption=caption,
                                     on_focus=here(change), on_ask=here(ask)))
        available, notice = _tutor_rt.service(self).generation_availability(
            review, self.learning_preferences()["enabled"])
        if notice:
            panel.add(u.label(notice, size=13, color=u.MUTED))
        if available:
            def generate(widget):
                if self.save_tutor_chat_input():
                    self.show_ai_form("questions", target_id=review.target, ability=review.ability,
                                      revision=review.revision)
            panel.add(u.button("换个语境练习", here(generate), compact=True))

    async def _load_tutor_suggestions(self, origin, row, token, box):
        from .tutor_suggestions import generate_suggestions

        question = (row or {}).get("question") or {}
        key = (
            origin.get("source"),
            origin.get("question_id"),
            bool((row or {}).get("result")),
            question.get("kind"),
            question.get("target_id"),
        )
        try:
            suggestions = _tutor_rt.get_cached_suggestions(self, key)
            if suggestions is None:
                suggestions = await asyncio.to_thread(
                    generate_suggestions,
                    self.tutor_client(),
                    kind=question.get("kind", ""),
                    target=question.get("target_id", ""),
                    after_answer=bool((row or {}).get("result")),
                    general=origin.get("source") == "general",
                )
                _tutor_rt.put_cached_suggestions(self, key, suggestions)
            if self.page != "tutor_chat" or self._page_token != token or box is not _tutor_rt.suggestions_box(self):
                return

            def use(text):
                if self.page == "tutor_chat" and box is _tutor_rt.suggestions_box(self):
                    self.use_tutor_suggestion(text)

            for text in suggestions:
                box.add(build_suggestion_button(text, use))
            from .native_ui import request_refresh
            request_refresh(self)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            # Suggestions are optional; failure must not disturb immediate input.
            from .diagnostic_events import record_error

            record_error("tutor_suggestions", "request", exc)

    def use_tutor_suggestion(self, text):
        if self.page != "tutor_chat" or _tutor_rt.busy(self):
            return
        chat_input = _tutor_rt.chat_input(self)
        existing = str(chat_input.value or "")
        if existing.strip():
            # The learner can decide whether to replace their own draft.
            _tutor_rt.chat_status(self).text = "输入框已有问题；清空后可选用建议。"
            return
        chat_input.value = text
        self.save_tutor_chat_input()

    def save_tutor_chat_input(self, widget=None, **kwargs):
        """on_change (widget given): coalesce; explicit call: save now, return success.

        The same save_chat_draft runs as before. Send/back/continue/toggle call
        it explicitly, so they still stop on an unsaved draft.
        """
        chat_input = _tutor_rt.chat_input(self)
        if self.page != "tutor_chat" or widget is not None and widget is not chat_input:
            return False
        text = str(chat_input.value or "")
        origin = _tutor_rt.chat_origin(self)
        draft = _tutor_rt.peek_chat_draft(self)
        if widget is not None:
            draft = _tutor_rt.ensure_chat_draft_debouncer(
                self,
                lambda: TutorUIMixin.flush_tutor_chat_draft(self),
            )
            if draft is not None:
                draft.accept(deepcopy(origin), text)
                return True
        elif draft is not None and draft.pending is not None and draft.pending[0] != origin:
            if TutorUIMixin.flush_tutor_chat_draft(self) is False:
                return False
        elif draft is not None:
            draft.flush_now()  # Superseded by the current text written below.
        return TutorUIMixin._persist_tutor_chat(self, text, origin)

    def flush_tutor_chat_draft(self):
        """Synchronously persist a pending chat draft; None if nothing pending."""
        draft = _tutor_rt.peek_chat_draft(self)
        pending = draft.flush_now() if draft is not None else None
        if pending is None:
            return None
        origin, text = pending
        return TutorUIMixin._persist_tutor_chat(self, text, origin)

    def _persist_tutor_chat(self, text, origin):
        draft = _tutor_rt.peek_chat_draft(self)
        status = _tutor_rt.chat_status(self) if self.page == "tutor_chat" else None

        def busy():
            if status is not None:
                status.text = TUTOR_BUSY_STATUS

        try:
            # Only a lock timeout requeues the text; an invalid draft cannot
            # succeed on retry and keeps its explicit status instead.
            saved = _tutor_rt.service(self).persist_chat_draft(
                text,
                origin,
                debouncer=draft,
                on_busy=busy,
            )
        except ValueError:
            if draft is not None:
                draft.mark_failed()
            if status is not None:
                status.text = TUTOR_CHAT_INVALID_STATUS
            return False
        if saved is False:
            return False
        if status is not None and getattr(status, "text", None) in {TUTOR_BUSY_STATUS, TUTOR_CHAT_INVALID_STATUS}:
            status.text = ""
        return True

    def _mark_tutor_origin_assisted(self, origin):
        row = self._tutor_origin_row(origin)
        _tutor_rt.service(self).mark_origin_assisted(
            origin,
            row,
            on_learning_draft=lambda qid, draft: _tutor_rt.sync_course_draft(self, qid, draft),
        )

    def _tutor_chat_context(self, context, origin):
        return _tutor_rt.service(self).build_chat_context(context, origin, self._tutor_origin_row(origin))

    def send_tutor_message(self, widget=None, **kwargs):
        if self.page != "tutor_chat" or _tutor_rt.busy(self):
            return
        chat_input = _tutor_rt.chat_input(self)
        chat_status = _tutor_rt.chat_status(self)
        message = str(chat_input.value or "").strip()
        if not message:
            chat_status.text = "先写下想问的问题。"
            return
        if len(message) > 2000:
            chat_status.text = "问题请控制在 2000 字以内。"
            return
        if not self.ai_connection_status().get("ready"):
            chat_status.text = "请先在 AI 服务中配置本地模型或在线服务。"
            return
        if not self.save_tutor_chat_input():
            return
        from .draft_debounce import is_database_locked
        try:
            self._mark_tutor_origin_assisted(_tutor_rt.chat_origin(self))
        except (KeyError, ValueError):
            chat_status.text = "题目已变化，问题尚未发送。请返回题目后重试。"
            return
        except Exception as exc:
            if not is_database_locked(exc):
                raise
            chat_status.text = "数据库正忙，问题尚未发送。请重试。"
            return
        self.start_tutor_request("ask", message=message)

    def tutor_chat_back(self, widget=None, **kwargs):
        if self.page == "tutor_chat" and not self.save_tutor_chat_input():
            return
        origin = self.tutor_store().snapshot().get("chat_context") or {}
        if origin.get("source") == "learning":
            current = _tutor_rt.service(self).resume_course_origin(origin, self.learning_preferences()["enabled"])
            if current:
                self.continue_learning(_selected_current=current)
            else:
                self.continue_learning()
        elif origin.get("source") == "ai":
            self.continue_ai_practice()
        elif origin.get("source") == "tutor":
            row = self._tutor_origin_row(origin)
            if row and row["status"] == "completed":
                self.continue_after_tutor_explanation()
            else:
                self.continue_tutor(use_ai=False)
        else:
            self.show_tutor_center()

    def continue_after_tutor_explanation(self, widget=None, **kwargs):
        if self.page == "tutor_chat" and not self.save_tutor_chat_input():
            return
        self.continue_tutor(use_ai=False)

    def start_tutor_request(self, intent="next", *, context=None, message=""):
        from .ai_service import AIServiceError

        if _tutor_rt.busy(self):
            return
        context = context or self._tutor_context()
        base_fingerprint = context["context_fingerprint"]
        state = self.tutor_store().snapshot()
        origin = deepcopy(state.get("chat_context") or {}) if intent == "ask" else {}
        if intent == "ask":
            context = self._tutor_chat_context(context, origin)
        try:
            saved, request, request_fingerprint = _tutor_rt.service(self).prepare_request(
                intent=intent,
                context=context,
                base_fingerprint=base_fingerprint,
                origin=origin,
                state=state,
                message=message,
            )
        except (ValueError, AIServiceError):
            if intent == "ask":
                _tutor_rt.chat_status(self).text = "当前题目暂不能请求讲解，请返回练习后重试。"
            else:
                self._tutor_use_local(context)
            return
        # A process may have stopped after the response was durably saved but
        # before rendering it. Replay the local result, never pay for it twice.
        if saved["status"] == "completed" and saved.get("response"):
            self._tutor_accept_response(saved["response"], context, intent, message, origin, saved["request_id"])
            return
        loading_model = build_loading_model(intent)
        widgets, loading_status = build_loading_page(
            loading_model,
            on_cancel=self.cancel_tutor_request,
            on_local=self.tutor_continue_local,
        )
        _tutor_rt.begin_request_state(
            self,
            req_id=saved["request_id"],
            intent=intent,
            loading_status_widget=loading_status,
        )
        self.screen("tutor_loading", loading_model.title, *widgets,
                    **native_form_args("tutor_loading", widgets))
        token = self._page_token
        _tutor_rt.set_request_task(
            self,
            self.loop.create_task(
                self._run_tutor_request(
                    request,
                    context,
                    base_fingerprint,
                    request_fingerprint,
                    token,
                    intent,
                    message,
                    origin,
                )
            ),
        )

    async def _run_tutor_request(self, request, context, base_fingerprint, request_fingerprint, token, intent, message, origin):
        request_id = request["request_id"]
        saved = False
        phase = "request"
        try:
            response = await asyncio.to_thread(self.tutor_client().tutor, request)
            if (
                self.page != "tutor_loading"
                or self._page_token != token
                or _tutor_rt.request_id(self) != request_id
            ):
                return
            current = self._tutor_context()
            if current["context_fingerprint"] != base_fingerprint:
                self.tutor_store().cancel_request(request_id)
                _tutor_rt.set_busy(self, False)
                _tutor_rt.loading_status(self).text = "学习范围已变化，已保留原题和草稿。请取消后继续。"
                return
            phase = "save"
            if not self.tutor_store().finish_request(request_id, request_fingerprint, response):
                return
            saved = True
            _tutor_rt.set_busy(self, False)
            self._tutor_accept_response(response, context, intent, message, origin, request_id)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            from .diagnostic_events import record_error

            record_error("tutor_request", "refresh" if saved else phase, exc)
            if self.page == "tutor_loading" and self._page_token == token:
                if not saved:
                    try:
                        self.tutor_store().cancel_request(request_id)
                    except Exception as failure:
                        record_error("tutor_request", "record_failure", failure)
                _tutor_rt.set_busy(self, False)
                _tutor_rt.loading_status(self).text = (
                    "回复已保存，但显示未完成；请返回后继续，无需重新请求。"
                    if saved
                    else "暂时未取得可用回复。原题和输入已保存，可以取消后重试。"
                )
        finally:
            _tutor_rt.release_busy_if_matching(self, request_id)

    def _tutor_accept_response(self, response, context, intent, message, origin, request_id):
        # Recheck saved replies too: an older dispatcher response must not
        # reveal a native answer without that queue's assistance bookkeeping.
        if (
            intent == "next"
            and any(c.get("native_lane") for c in context.get("candidates", []))
            and response.get("action") != "retrieve"
        ):
            self._tutor_use_local(context)
            return
        store = self.tutor_store()
        notice = _tutor_rt.service(self).apply_memory_updates(request_id, response, context)
        _tutor_rt.set_memory_notice(self, notice)
        action = response.get("action")
        if intent == "ask" or action == "explain":
            correction_row_id = context.get("correction_row_id", "") if intent == "next" else ""
            if intent == "ask" and origin.get("source") == "tutor" and origin.get("after_answer"):
                row = self._tutor_origin_row(origin)
                if row and (row.get("result") or {}).get("outcome") in {"incorrect", "revealed", "unresolved"}:
                    correction_row_id = row["id"]
            target_id = (
                origin.get("target_id")
                or (context.get("question") or {}).get("target_id")
                or response.get("target_id")
                or (context.get("target") or {}).get("id", "")
            )
            exposed = collect_exposed_targets(response, context, origin, target_id)
            self._mark_visible_tutor_help(exposed)
            if intent != "ask":
                origin = {
                    "source": "tutor" if correction_row_id else "general",
                    "question_id": correction_row_id,
                    "target_id": (context.get("question") or {}).get("target_id", target_id),
                    "after_answer": bool(correction_row_id),
                }
            store.commit_chat_response(
                request_id,
                message,
                target_id=target_id,
                exposed_target_ids=sorted(exposed),
                chat_context=origin,
                coached_row_id=correction_row_id,
            )
            self.show_tutor_chat()
            return
        if action == "retrieve":
            candidate = next(
                (item for item in context["candidates"] if item["candidate_id"] == response["candidate_id"]),
                None,
            )
            if candidate and candidate.get("native_lane"):
                self._tutor_resume_native(candidate)
                return
            question = candidate["question"] if candidate else None
            source = "local"
        elif action == "generate":
            question, source = response.get("question"), "ai"
        else:
            question, source = None, "local"
        if question is None:
            self._tutor_use_local(self._tutor_context())
            return
        store.append_question(question, context["scope"], self.learning_preferences()["enabled"], source=source)
        current = store.current(self.learning_preferences()["enabled"], context["scope"])
        if current:
            self.show_tutor_question(current)
        else:
            self._show_tutor_wait(self._tutor_context())

    def cancel_tutor_request(self, widget=None, *, navigate=True, **kwargs):
        request_id, task, intent = _tutor_rt.clear_request_for_cancel(self)
        if request_id:
            self.tutor_store().cancel_request(request_id)
        if task is not None and not task.done():
            task.cancel()
        if navigate:
            if intent == "ask":
                self.show_tutor_chat()
            else:
                self.show_tutor_center()

    def tutor_continue_local(self, widget=None, **kwargs):
        self.cancel_tutor_request(navigate=False)
        self.continue_tutor(use_ai=False)

    @page_view()
    def show_tutor_profile(self, widget=None, **kwargs):
        self.tutor_store().start()
        context = self._tutor_context()
        state = self.tutor_store().snapshot()
        model, exposed = _tutor_rt.service(self).load_profile(
            context,
            state,
            target_ids_fn=_profile_target_ids,
        )
        widgets = build_profile_page(
            model,
            on_correct_note=self.correct_tutor_note,
            on_retract_evidence=self.retract_tutor_evidence,
            on_back=self.show_tutor_center,
        )
        # Save assistance before rendering any recalled answer. Only already
        # presented attempts of the displayed ability lose independent credit;
        # unseen future questions and frozen results are preserved.
        if exposed:
            self._mark_visible_tutor_help(set(exposed), abilities_by_target=exposed)
            self.retention_checks().expose_many(
                [{"id": cid, "abilities": sorted(abilities)} for cid, abilities in exposed.items()],
                "summary",
            )
            for cid in exposed:
                self.tutor_store().mark_exposed(cid)
        self.screen("tutor_profile", "当前学习画像", *widgets,
                    **native_form_args("tutor_profile", widgets))

    def correct_tutor_note(self, claim_id, text):
        _tutor_rt.service(self).correct_note(claim_id, text)
        self.show_tutor_profile()

    def retract_tutor_evidence(self, event_id):
        _tutor_rt.service(self).retract_evidence(event_id)
        self.show_tutor_profile()

    def tutor_back(self):
        """Return from chat/requests without advancing or recreating a question."""
        if self.page == "tutor_loading":
            self.cancel_tutor_request()
        elif self.page == "tutor_chat":
            self.tutor_chat_back()
        elif self.page in {"tutor_question", "tutor_feedback"}:
            if _tutor_rt.leave_confirmation_active(self):
                return True
            _tutor_rt.set_leave_confirmation_active(self, True)
            self.platform.stop()
            # The dialog says typed answers are saved: make that true now.
            TutorUIMixin.flush_tutor_answer_draft(self)
            token = self._page_token

            async def confirm():
                try:
                    accepted = await self.main_window.dialog(
                        u.toga.ConfirmDialog("返回首页？", "练习和已输入的答案已保存，可以稍后继续。")
                    )
                    if accepted and self._page_token == token:
                        self.leave_tutor_home()
                finally:
                    _tutor_rt.set_leave_confirmation_active(self, False)

            self.loop.create_task(confirm())
        else:
            self.leave_tutor_home()
        return True

    def leave_tutor_home(self, widget=None, **kwargs):
        _tutor_rt.leave_home(self)
