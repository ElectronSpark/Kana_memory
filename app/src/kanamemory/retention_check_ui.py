"""A small check-only route; same prompts and grading, no implicit enrollment."""
from copy import deepcopy
from uuid import uuid4

from . import retention_runtime as _ret_rt
from . import ui_components as u
from .navigation import page_view
from .question_instruction_ui import instruction_widgets
from .question_support import build_prompt_block, clean_prompt_preferences, learning_text_role, option_labels
from .retention.ui.pages import (
    CenterCallbacks,
    build_center_page,
    build_check_done_page,
    build_check_result_page,
    build_check_wait_page,
)
from .retention_session_ui import DiagnosticUIMixin


class RetentionCheckUIMixin(DiagnosticUIMixin):
    def retention_checks(self):
        return _ret_rt.make_retention_checks(self)

    @page_view()
    def show_retention_check_center(self, widget=None, **kwargs):
        from .native_study_pages import native_args, retention_center

        svc = _ret_rt.service(self)
        model = svc.load_center()
        callbacks = CenterCallbacks(
                on_continue_diagnostic=self.continue_diagnostic,
                on_continue_check=self.continue_retention_check,
                on_open_scope=self.show_diagnostic_scope,
                on_reentry_scope=lambda: self.show_diagnostic_scope(intent="reentry"),
                on_dismiss_reentry=lambda: (_ret_rt.service(self).dismiss_reentry(), self.continue_learning()),
                on_start_check=self.start_retention_check,
                on_restore_ai_plan=self.restore_diagnostic_ai,
                on_open_scope_form=lambda fid: self.show_diagnostic_scope(form_id=fid),
                on_open_settings=self.show_learning_settings,
        )
        children = build_center_page(model, callbacks)
        self.screen("retention_center", "掌握检查", *children, **native_args(lambda: retention_center(model, callbacks)))

    def start_retention_check(self, family):
        enabled = self.learning_preferences()["enabled"]
        targets = _ret_rt.service(self).pick_check_targets(
            family,
            enabled,
            self.learning_items_available(views=True),  # read only; the lesson used is fetched below
        )
        if not targets:
            self.alert("当前没有可用的新内容检查题。请检查题型设置。")
            return
        try:
            value = self.retention_checks().start(targets, enabled, uuid4().hex)
        except ValueError as exc:
            self.alert(str(exc))
            return
        self.continue_retention_check(value["id"])

    def continue_retention_check(self, episode_id):
        if self.diagnostics().get(episode_id) is not None:
            return self.continue_diagnostic(episode_id)
        value = self.retention_checks().get(episode_id)
        if value is None:
            return self.show_retention_check_center()
        _ret_rt.set_retention_episode_id(self, episode_id)
        if value["status"] == "completed":
            done_model = _ret_rt.service(self).load_check_done(value)
            children = build_check_done_page(
                done_model,
                on_open_detail=self.show_learning_detail,
                on_retry=self.show_retention_check_center,
                on_home=self.show_home,
            )
            self.screen("retention_done", "检查结束", *children)
            return
        enabled = self.learning_preferences()["enabled"]
        row = self.retention_checks().current(episode_id, enabled)
        if row is None:
            self.screen(
                "retention_wait",
                "检查已保存",
                *build_check_wait_page(
                    on_settings=self.show_learning_settings,
                    on_back=self.show_retention_check_center,
                ),
            )
            return
        context = {"episode": episode_id, "row": row}
        _ret_rt.set_retention_context(self, context)
        if row["result"] is not None:
            return self.show_retention_check_result(context)
        # One read per question: words the learner has not learned keep their kana (display only).
        svc = _ret_rt.service(self)
        known, raw_prefs, sys_ja = svc.prompt_context()
        q = row["question"]
        children = [
            u.button("显示答案", lambda w: self.submit_retention_check(context, "", revealed=True), compact=True),
            build_prompt_block(self, q, clean_prompt_preferences(raw_prefs), known_ids=known),
        ]
        children[-1]._feedback_fragment.update(
            {"kind": "retention_check", "episode_id": episode_id, "entry": deepcopy(row), "purpose": "check_only"}
        )
        children.extend(instruction_widgets(u, q, known))
        if q.get("input_mode", "choice") == "choice":
            labels = option_labels(q, known)
            children.extend(u.choice_bank([
                u.button(
                    labels.get(answer, answer),
                    lambda w, a=answer: self.submit_retention_check(context, a),
                    multiline=True,
                )
                for answer in q.get("choices", [])
            ]))
        else:
            def save(widget=None, **kwargs):
                if self.page == "retention_question" and _ret_rt.retention_context(self) is context:
                    self.retention_checks().save_draft(episode_id, row["id"], field.value or "")

            from .answer_input_ui import answer_controls

            can_submit = svc.input_available(q, system_japanese=sys_ja)
            field, controls = answer_controls(
                u,
                q,
                row["draft"],
                save,
                lambda: self.page == "retention_question" and _ret_rt.retention_context(self) is context,
                system_japanese=sys_ja,
                on_submit=(lambda w: self.submit_retention_check(context, w.value or "")) if can_submit else None,
            )
            context["field"] = field
            children.extend(controls)
            if can_submit:
                from .ui_components import mark_native_answer as mark
                children.append(
                    mark(u.button("提交", lambda w: self.submit_retention_check(context, field.value or ""), primary=True),
                         advance="submit")
                )
            else:
                def skip(widget=None):
                    if self.page == "retention_question" and _ret_rt.retention_context(self) is context:
                        self.retention_checks().skip_unavailable_input(episode_id, row["id"])
                        self.continue_retention_check(episode_id)

                children.extend([
                    u.label("这道旧题需要额外的日文输入。可跳过，草稿保留且不计错。", size=13, color=u.MUTED),
                    u.button("跳过这题", skip, primary=True),
                    u.button("作答设置", self.show_learning_settings, compact=True),
                ])
        context["status"] = u.label("", size=12, color=u.MUTED)
        children.append(context["status"])
        self.screen("retention_question", "检查掌握", *children, answer_id=row["id"])

    def submit_retention_check(self, context, answer, *, revealed=False):
        if self.page != "retention_question" or _ret_rt.retention_context(self) is not context:
            return
        from .answer_input_ui import prepare_submission

        ready, answer = prepare_submission(
            context["row"]["question"],
            answer,
            context["status"],
            revealed=revealed,
            field=context.get("field"),
        )
        if not ready:
            return
        try:
            self.retention_checks().submit(
                context["episode"],
                context["row"]["id"],
                answer,
                self.learning_preferences()["enabled"],
                revealed=revealed,
            )
        except ValueError as exc:
            context["status"].text = str(exc)
            return
        self.continue_retention_check(context["episode"])

    def show_retention_check_result(self, context):
        from .answer_autoplay import autoplay_answer
        from .answer_result_ui import answer_furigana_block
        from .spelling_display import near_miss_block

        row = context["row"]
        q = row["question"]
        result = row["result"]
        answer_role = learning_text_role(q, "answer")
        prompt_role = learning_text_role(q, "prompt")
        from .answer_playback import answer_playback
        playback = answer_playback(q, self._learning_answer_audio_text(q))
        text = playback.manual
        model = _ret_rt.service(self).build_check_result(
            q,
            result,
            audio_text=text,
            answer_text_role=answer_role,
            prompt_text_role=prompt_role,
        )
        # After the answer every Japanese word of the result carries its kana (design 11 section 7, rule 9);
        # the answer in its standard spelling with kana above (owner 2026-11-18, answer_furigana).
        answer_widget = answer_furigana_block(self, q, size=20, text_role=learning_text_role(q, "answer"))
        near_widget = near_miss_block(self, q, result, text_role=answer_role)

        def advance(widget=None, **kwargs):
            if self.page != "retention_feedback" or _ret_rt.retention_context(self) is not context:
                return
            self.retention_checks().advance(context["episode"], row["id"])
            self.continue_retention_check(context["episode"])

        children = build_check_result_page(
            model,
            answer_widget=answer_widget,
            near_widget=near_widget,
            on_speak=(lambda w: self.speak_text(text)) if text else None,
            on_advance=advance,
        )
        self.screen("retention_feedback", "检查结果", *children)
        self.retention_checks().expose_many([{"id": q["target_id"], "abilities": [q["ability"]]}], "feedback")
        autoplay_answer(self, playback.keyword, "retention:" + row["id"])
