"""Native diagnostic navigation over the durable session service."""
import asyncio
from copy import deepcopy
from time import monotonic
from uuid import uuid4

from . import retention_runtime as _ret_rt
from . import ui_components as u
from .answer_result_ui import answer_furigana_block
from .navigation import page_view
from .question_instruction_ui import instruction_widgets
from .question_support import build_prompt_block, clean_prompt_preferences, learning_text_role, option_labels
from .retention.display import (
    build_diagnostic_wait_model,
    group_scope_items,
    result_view,
    scope_group_mark,
    visible_scope_exposures,
)
from .retention.model import BUDGET_LABELS, DIAGNOSTIC_PAGES, PURPOSE_LABELS, RUNNING_PAGES
from .retention.ui.pages import (
    DiagnosticResultCallbacks,
    DiagnosticSummaryCallbacks,
    build_diagnostic_replace_error_page,
    build_diagnostic_result_page,
    build_diagnostic_summary_page,
    build_diagnostic_wait_page,
)
from .retention_ai_ui import DiagnosticAIUIMixin
from .retention_dialogue_ui import DiagnosticDialogueUIMixin
from .retention_session import BUDGETS, LIVE

__all__ = [
    "BUDGET_LABELS",
    "DIAGNOSTIC_PAGES",
    "DiagnosticUIMixin",
    "PURPOSE_LABELS",
    "RUNNING_PAGES",
    "result_view",
]


def _current_question(app, context):
    return (app.page == "diagnostic_question" and _ret_rt.diagnostic_context(app) is context
            and not _ret_rt.diagnostic_background(app))


def _typed_draft(context):
    field = context["field"]
    draft = {"answer": field.value or ""}
    if context.get("script_changed") or "kana_script" in context["row"]["draft"]:
        draft["kana_script"] = field.kana_script
    return draft


class DiagnosticUIMixin(DiagnosticAIUIMixin, DiagnosticDialogueUIMixin):
    def diagnostics(self):
        return _ret_rt.make_diagnostics(self)

    def _diagnostic_scope_items(self):
        return _ret_rt.service(self).diagnostic_scope_items()

    @page_view()
    def show_diagnostic_scope(self, widget=None, *, scope_ids=None, intent="active", message="", form_id=None, **kwargs):
        if self.page == "diagnostic_scope":
            self._save_diagnostic_scope()
        plan = _ret_rt.service(self).prepare_diagnostic_scope(
            scope_ids=scope_ids,
            intent=intent,
            message=message,
            form_id=form_id,
        )
        if plan["kind"] == "continue_episode":
            return self.continue_diagnostic(plan["episode_id"])
        items = plan["items"]
        recommended = plan["recommended"]
        intent = plan["intent"]
        message = plan["message"]
        saved = plan["saved"]
        context = {
            "items": items,
            "selected": set(recommended[:6]),
            "recommended": recommended,
            "expanded": set(),
            "exposed": set(),
            "request_id": uuid4().hex,
            "intent": intent,
            "offsets": {},
        }
        _ret_rt.set_diagnostic_scope(self, context)
        purpose = u.selection(items=list(PURPOSE_LABELS), value=next(iter(PURPOSE_LABELS)))
        budget = u.selection(items=list(BUDGET_LABELS), value=next(iter(BUDGET_LABELS)))
        context.update(purpose=purpose, budget=budget, tree=u.col(), status=u.label("", size=12, color=u.MUTED))
        context["count"] = u.label("", size=14)
        self._restore_scope_controls(context, saved)

        def change_budget(widget=None, **kw):
            if _ret_rt.diagnostic_scope(self) is not context or context.get("restoring"):
                return
            self._scope_changed(context)
            self._render_diagnostic_scope()

        budget.on_change = change_budget
        purpose.on_change = lambda w, **kw: self._scope_changed(context)
        self._render_diagnostic_scope()
        ai_controls = self.diagnostic_ai_controls(context, message=message)
        children = (
            purpose,
            budget,
            context["count"],
            context["tree"],
            context["status"],
            u.button("开始检查", lambda w: self.start_diagnostic(context), primary=True),
            *ai_controls,
            u.button("返回", self.show_retention_check_center),
        )
        from .native_widget_controls import form_args
        self.screen("diagnostic_scope", "检查掌握情况", *children,
                    **form_args("diagnostic_scope", children))
        if saved["ai_plan"]:
            job = self.diagnostic_ai().get(saved["ai_plan"])
            if job and job["status"] == "completed":
                self._show_diagnostic_ai_result(context, job, self._diagnostic_ai_values(context))

    def _render_diagnostic_scope(self):
        context = _ret_rt.diagnostic_scope(self)
        box = context["tree"]
        box.clear()
        limit = BUDGETS[BUDGET_LABELS[context["budget"].value]][0]
        context["count"].text = f"已选 {len(context['selected'])} 项 / 最多 {limit} 项"
        missing = context["selected"] - {item["content_id"] for item in context["items"]}
        if missing:
            def clear_missing(widget=None):
                context["selected"].difference_update(missing)
                self._scope_changed(context)
                self._render_diagnostic_scope()

            box.add(u.button(f"取消 {len(missing)} 项当前不可用的选择", clear_missing, compact=True))
        if not context["items"]:
            box.add(u.label("还没有已加入的内容。可以返回，先试做新内容。", size=14))
            return
        for title, items in group_scope_items(context["items"]):
            selected = sum(x["content_id"] in context["selected"] for x in items)
            mark = scope_group_mark(selected, len(items))

            def toggle(widget=None, name=title):
                if _ret_rt.diagnostic_scope(self) is not context:
                    return
                if name in context["expanded"]:
                    context["expanded"].remove(name)
                else:
                    context["expanded"].add(name)
                self._scope_changed(context)
                self._render_diagnostic_scope()

            box.add(
                u.button(
                    f"{'▾' if title in context['expanded'] else '▸'} {mark} {title}  {selected}/{len(items)}",
                    toggle,
                    multiline=True,
                )
            )
            if title not in context["expanded"]:
                continue
            offset = context["offsets"].get(title, 0)
            visible = items[offset : offset + 30]
            exposed = visible_scope_exposures(visible)
            try:
                self.diagnostics().expose_visible(exposed)
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("diagnostic_scope", "save", exc)
                context["status"].text = "显示记录暂未保存，请重试。"
                continue
            context["exposed"].update(exposed)
            for item in visible:
                cid = item["content_id"]
                switch = u.toga.Switch(
                    str(item["title"]),
                    value=cid in context["selected"],
                    style=u.Pack(margin_left=14, margin_bottom=6),
                )

                def choose(widget, target=cid, **kw):
                    if _ret_rt.diagnostic_scope(self) is not context or context.get("restoring"):
                        return
                    if widget.value and target not in context["selected"] and len(context["selected"]) >= limit:
                        context["restoring"] = True
                        try:
                            widget.value = False
                        finally:
                            context["restoring"] = False
                        context["status"].text = "已到本轮数量上限，可取消一项或选择深入检查。"
                        return
                    if widget.value:
                        context["selected"].add(target)
                    else:
                        context["selected"].discard(target)
                    self._scope_changed(context)
                    context["count"].text = f"已选 {len(context['selected'])} 项 / 最多 {limit} 项"

                switch.on_change = choose
                box.add(switch)
            if len(items) > 30:
                def move(widget=None, name=title, next_offset=offset + 30, total=len(items)):
                    context["offsets"][name] = 0 if next_offset >= total else next_offset
                    self._scope_changed(context)
                    self._render_diagnostic_scope()

                box.add(u.button("下一页" if offset + 30 < len(items) else "回到第一页", move, compact=True))
        self._scope_changed(context)

    def start_diagnostic(self, context):
        if self.page != "diagnostic_scope" or _ret_rt.diagnostic_scope(self) is not context:
            return
        ids = [x["content_id"] for x in context["items"] if x["content_id"] in context["selected"]]
        try:
            self._save_diagnostic_scope(context)
            value = self.diagnostics().start(
                ids,
                self.learning_preferences()["enabled"],
                context["request_id"],
                purpose=PURPOSE_LABELS[context["purpose"].value],
                budget=BUDGET_LABELS[context["budget"].value],
                intent=context["intent"],
                exposed_units=context["exposed"],
                _after_start=lambda db, episode: self.scope_forms().started(context["form_id"], episode),
            )
        except ValueError as exc:
            context["status"].text = str(exc)
            return
        self.continue_diagnostic(value["id"])

    def _stop_diagnostic_timer(self):
        handle = _ret_rt.diagnostic_timer(self)
        if handle is not None:
            handle.cancel()
        _ret_rt.set_diagnostic_timer(self, None)

    def _flush_diagnostic_time(self, *, pause=False, at=None):
        self._save_diagnostic_input()
        start = _ret_rt.diagnostic_tick_at(self)
        context = _ret_rt.diagnostic_context(self)
        if start is None or context is None:
            return None
        elapsed = min(600000, max(0, round(((monotonic() if at is None else at) - start) * 1000)))
        value = self.diagnostics().consume(context["episode"], elapsed, pause=pause)
        self._stop_diagnostic_timer()
        _ret_rt.set_diagnostic_tick_at(self, None)
        return value

    def _arm_diagnostic_timer(self, context):
        self._stop_diagnostic_timer()
        if _ret_rt.diagnostic_background(self):
            return
        if _ret_rt.diagnostic_tick_at(self) is None:
            _ret_rt.set_diagnostic_tick_at(self, monotonic())
        if not callable(getattr(self.loop, "call_later", None)):
            return

        async def watch():
            while self.page in RUNNING_PAGES and _ret_rt.diagnostic_context(self) is context:
                await asyncio.sleep(5)
                if (
                    self.page not in RUNNING_PAGES
                    or _ret_rt.diagnostic_context(self) is not context
                    or _ret_rt.diagnostic_background(self)
                ):
                    return
                now = monotonic()
                previous = _ret_rt.diagnostic_tick_at(self)
                if previous is None:
                    return
                try:
                    self._save_diagnostic_input()
                    value = self.diagnostics().consume(
                        context["episode"],
                        min(600000, max(0, round((now - previous) * 1000))),
                    )
                except Exception as exc:
                    from .diagnostic_events import record_error

                    record_error("diagnostic_time", "save", exc)
                    context["status"].text = "检查时间暂未保存，请稍后重试。"
                    continue
                _ret_rt.set_diagnostic_tick_at(self, now)
                self._diagnostic_budget_label(context, value)
                if value["status"] == "budget" and context["row"]["result"] is None and self.page != "diagnostic_dialogue":
                    _ret_rt.set_diagnostic_timer(self, None)
                    self.continue_diagnostic(context["episode"])
                    return

        # create_task also wakes Toga Android's cooperative event loop.
        _ret_rt.set_diagnostic_background(self, False)
        _ret_rt.set_diagnostic_timer(self, self.loop.create_task(watch()))

    def diagnostic_visibility(self, foreground, at=None):
        _ret_rt.set_diagnostic_background(self, not foreground)
        _ret_rt.cancel_visit_retry(self)
        if foreground:
            _ret_rt.record_foreground_visit(self)
        if self.page not in RUNNING_PAGES:
            return
        if not foreground:
            context = _ret_rt.diagnostic_context(self)
            if context:
                # Playback can resolve after the pause, even when saving the
                # pause failed and the same question is still mounted.
                context["play_attempt"] = context.get("play_attempt", 0) + 1
            pause_at = monotonic() if at is None else at
            _ret_rt.set_diagnostic_pause_at(self, pause_at)
            self._stop_diagnostic_timer()
            try:
                self._flush_diagnostic_time(pause=True, at=pause_at)
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("diagnostic_time", "save", exc)
                ctx = _ret_rt.diagnostic_context(self)
                if ctx is not None:
                    ctx["status"].text = "暂停记录暂未保存。"
        else:
            context = _ret_rt.diagnostic_context(self)
            if context:
                try:
                    self._flush_diagnostic_time(pause=True, at=_ret_rt.diagnostic_pause_at(self))
                except Exception as exc:
                    from .diagnostic_events import record_error

                    record_error("diagnostic_time", "save", exc)
                    context["status"].text = "暂停记录暂未保存，请稍后重试。"
                    return
                if self.page == "diagnostic_dialogue":
                    self.show_diagnostic_dialogue(context["episode"], context["row"]["id"])
                else:
                    self.continue_diagnostic(context["episode"])

    def _save_diagnostic_input(self):
        if self.page == "diagnostic_dialogue":
            if not self._save_diagnostic_dialogue():
                raise ValueError("提问草稿未保存。")
            return
        context = _ret_rt.diagnostic_context(self)
        if self.page in RUNNING_PAGES and context and context.get("field") is not None and context["row"]["result"] is None:
            self.diagnostics().save_draft(context["episode"], context["row"]["id"], _typed_draft(context))

    def diagnostic_leaving(self, next_page=None):
        if self.page == "diagnostic_scope":
            try:
                self._save_diagnostic_scope()
            except Exception as exc:
                self.alert("范围草稿未保存：" + str(exc))
                return False
        if self.page not in RUNNING_PAGES:
            return True
        try:
            self._flush_diagnostic_time(pause=next_page not in RUNNING_PAGES)
            return True
        except Exception as exc:
            self.alert("检查进度暂未保存：" + str(exc))
            return False

    def diagnostic_back(self, widget=None, **kwargs):
        if self.page == "diagnostic_dialogue":
            self.diagnostic_dialogue_back()
            return True
        if self.page in RUNNING_PAGES:
            context = _ret_rt.diagnostic_context(self)

            async def confirm():
                approved = await self.main_window.dialog(
                    u.toga.ConfirmDialog("暂停检查？", "题目和输入会保留，可从首页继续。")
                )
                if approved and self.page in RUNNING_PAGES and _ret_rt.diagnostic_context(self) is context:
                    self._diagnostic_home()

            self.loop.create_task(confirm())
            return True
        if self.diagnostic_leaving():
            self.back_stack.discard(DIAGNOSTIC_PAGES)
            self.show_retention_check_center()
        return True

    def _diagnostic_budget_label(self, context, value):
        context["budget"].text = _ret_rt.service(self).budget_line(value)

    def diagnostic_permission_control(self, context):
        value = self.diagnostics().get(context["episode"])
        if value.get("material_id"):
            return u.col()
        switch = u.toga.Switch("调整复习", value=value["purpose"] == "check_and_adjust", style=u.Pack(margin_bottom=6))

        def change(widget, **kwargs):
            if self.page not in RUNNING_PAGES or _ret_rt.diagnostic_context(self) is not context:
                return
            saved = False
            try:
                self._flush_diagnostic_time()
                self.diagnostics().set_purpose(context["episode"], "check_and_adjust" if widget.value else "check_only")
                saved = True
                self.continue_diagnostic(context["episode"])
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("diagnostic_permission", "refresh" if saved else "save", exc)
                context["status"].text = (
                    "设置已保存，但界面未刷新；请返回后继续检查。" if saved else "设置未保存：" + str(exc)
                )
                self._arm_diagnostic_timer(context)

        switch.on_change = change
        return switch

    def replace_diagnostic_question(self, identity):
        from .diagnostic_replacement import replace

        service = self.diagnostics()
        value = service.get(identity)
        old = next((r for r in value["entries"] if r.get("content_retirement")), None) if value else None
        if old is None:
            return self.continue_diagnostic(identity)
        try:
            replace(service, identity, old["id"], self.learning_preferences()["enabled"])
        except (ValueError, KeyError) as exc:
            self.screen(
                "diagnostic_wait",
                "原题与草稿已保存",
                *build_diagnostic_replace_error_page(
                    str(exc),
                    on_back=lambda w: self.continue_diagnostic(identity),
                    on_settings=self.show_learning_settings,
                    on_finish=lambda w: self.finish_diagnostic(identity),
                ),
            )
            return
        self.continue_diagnostic(identity)

    @page_view(replace=True)
    def continue_diagnostic(self, identity):
        self._flush_diagnostic_time(pause=True)
        service = self.diagnostics()
        value = service.get(identity)
        if value is None:
            return self.show_retention_check_center()
        row = service.current(identity, self.learning_preferences()["enabled"])
        if row is None:
            if value["status"] in LIVE:
                wait_model = build_diagnostic_wait_model(value["entries"])
                self.screen(
                    "diagnostic_wait",
                    "检查已保存",
                    *build_diagnostic_wait_page(
                        wait_model,
                        on_replace=lambda w: self.replace_diagnostic_question(identity),
                        on_settings=self.show_learning_settings,
                        on_pause=self.show_retention_check_center,
                        on_finish=lambda w: self.finish_diagnostic(identity),
                    ),
                )
                return
            return self.show_diagnostic_summary(value)
        row = service.present(identity, row["id"])
        context = {
            "episode": identity,
            "row": row,
            "budget": u.label("", size=12, color=u.MUTED),
            "status": u.label("", size=12, color=u.MUTED),
        }
        _ret_rt.set_diagnostic_context(self, context)
        self._diagnostic_budget_label(context, service.get(identity))
        if row["result"] is not None:
            self.show_diagnostic_result(context)
            self._arm_diagnostic_timer(context)
            return
        q = row["question"]
        # One read per question: words the learner has not learned keep their kana (display only).
        known, raw_prefs, sys_ja = _ret_rt.service(self).prompt_context()
        prefs = clean_prompt_preferences(raw_prefs)
        from .question_presentation import has_public_prompt
        if not has_public_prompt(q):
            # Old audio snapshots can carry the transcript as the prompt.
            # Retain only the reporting hook, never draw a text fallback.
            prompt = u.col()
            prompt._feedback_fragment = {}
        elif q.get("input_mode") == "multi_cloze":
            from .multi_cloze_ui import prompt_view

            prompt = prompt_view(self, u, q, row["draft"], prefs, known_ids=known)
        else:
            prompt = build_prompt_block(self, q, prefs, known_ids=known)
        prompt._feedback_fragment.update(
            {"kind": "diagnostic", "episode_id": identity, "entry": deepcopy(row), "purpose": row["purpose"]}
        )
        heard = bool(row["draft"].get("audio_ok"))
        reveal = u.button("显示答案", lambda w: self.submit_diagnostic(context, "", revealed=True), compact=True)
        reveal.enabled = not q.get("audio_text") or heard
        children = [
            context["budget"],
            self.diagnostic_permission_control(context),
            u.row(
                reveal,
                self.diagnostic_help_controls(context),
            ),
            prompt,
        ]
        def active():
            return _current_question(self, context)

        def open_translation():
            busy = "中文提示尚未展开，请重试。"
            try:
                service.save_draft(identity, row["id"], {}, translation_opened=True)
            except Exception:
                context["status"].text = busy
                return False
            if context["status"].text == busy:
                context["status"].text = ""
            return True

        children.extend(instruction_widgets(u, q, known, active=active, on_hint=open_translation))
        audio_panel = None
        options = []
        if q.get("audio_text"):
            failed = "播放未完成，可重试。"
            unsaved = "播放记录未保存，请重试。"

            async def play(widget=None, automatic=False):
                if not active() or (automatic and context.get("play_attempt")):
                    return
                attempt = context["play_attempt"] = context.get("play_attempt", 0) + 1
                from .diagnostic_events import record_error

                try:
                    await self.platform.play(q["audio_text"])
                    success = True
                except Exception as exc:
                    if not active() or attempt != context["play_attempt"] or getattr(exc, "app_stopped", False):
                        return
                    record_error("diagnostic_audio", "play", exc)
                    success = False
                if active() and attempt == context["play_attempt"]:
                    if success:
                        try:
                            service.save_draft(identity, row["id"], {"audio_ok": True})
                        except Exception as exc:
                            record_error("diagnostic_audio", "save", exc)
                            context["status"].text = unsaved
                        else:
                            context["audio_ok"] = True
                            reveal.enabled = True
                            if context["status"].text in (failed, unsaved, "请先播放题目。"):
                                context["status"].text = ""
                            if audio_panel is not None and list(audio_panel.children) != options:
                                audio_panel.clear()
                                audio_panel.add(*options)
                    else:
                        context["status"].text = failed
                    from .native_answer_ui import refresh
                    refresh(self)

            children.append(u.prompt_replay(play))
        if q.get("input_mode") in {"pitch_fill", "pitch_identify"}:
            children.append(
                self.learning_pitch_controls(
                    q,
                    row["draft"],
                    on_change=lambda draft: service.save_draft(identity, row["id"], draft),
                    on_submit=lambda answer: self.submit_diagnostic(context, answer),
                    is_active=active,
                )
            )
        elif q.get("input_mode") == "multi_cloze":
            from .multi_cloze_ui import controls as cloze_controls

            def submit_cloze(answer):
                self.submit_diagnostic(context, answer)
                return self.page != "diagnostic_question" or _ret_rt.diagnostic_context(self) is not context

            children.append(
                cloze_controls(
                    self,
                    u,
                    q,
                    row["draft"],
                    lambda draft: service.save_draft(identity, row["id"], draft),
                    submit_cloze,
                    active,
                    prompt=prompt,
                    known_ids=known,
                )
            )
        elif q.get("input_mode") == "reorder":
            from .word_blocks import reorder_cue_index
            if reorder_cue_index(q) is not None:
                # Reuse the original prompt's diagnostic metadata on the live composition.
                children.remove(prompt)
                children.append(self.diagnostic_word_blocks(context, {},
                                                            fragment=prompt._feedback_fragment))
            else:
                children.append(self.diagnostic_word_blocks(context, {}))
        elif q.get("input_mode", "choice") == "choice":
            labels = option_labels(q, known)
            options = [
                u.button(
                    labels.get(answer, answer),
                    lambda w, a=answer: self.submit_diagnostic(context, a),
                    multiline=True, text_role=learning_text_role(q, "choice"),
                )
                for answer in q.get("choices", [])
            ]
            u.choice_bank(options)
            if q.get("audio_text") and not heard:
                # Keep the answers out of both the visual and accessibility trees.
                audio_panel = u.col(u.label("先听题目，播放完成后显示选项。", size=13, color=u.MUTED))
                children.append(audio_panel)
            else:
                children.extend(options)
        else:
            from .answer_input_ui import answer_controls

            def save(widget=None, **kw):
                if not active():
                    return
                try:
                    service.save_draft(identity, row["id"], _typed_draft(context))
                    if context["status"].text.startswith("输入未保存："):
                        context["status"].text = ""
                except Exception as exc:
                    context["status"].text = "输入未保存：" + str(exc)

            def save_script(widget):
                context["script_changed"] = True
                save()

            field, controls = answer_controls(
                u,
                q,
                row["draft"].get("answer", ""),
                save,
                active,
                system_japanese=sys_ja,
                saved_script=row["draft"].get("kana_script"),
                on_script_change=save_script,
                on_submit=lambda w: self.submit_diagnostic(context, w.value or ""),
            )
            context["field"] = field
            children.extend(controls)
            from .ui_components import mark_native_answer as mark
            children.append(
                mark(u.button("提交", lambda w: self.submit_diagnostic(context, field.value or ""), primary=True),
                     advance="submit")
            )
        children.extend([context["status"], u.button("暂停检查", lambda w: self.diagnostic_back() if active() else None,
                                                    compact=True)])
        self.screen("diagnostic_question", "检查掌握", *children, answer_id=row["id"])
        self._arm_diagnostic_timer(context)
        if q.get("audio_text"):
            # The sound is the prompt (the prompt block hides its text): start it once when shown.
            from .answer_autoplay import autoplay_prompt

            autoplay_prompt(
                self,
                ("diagnostic", identity, row["id"]),
                lambda: play(automatic=True),
                heard=lambda: bool(row["draft"].get("audio_ok") or context.get("audio_ok"))
                or _ret_rt.diagnostic_context(self) is not context,
            )

    def diagnostic_word_blocks(self, context, labels=None, *, fragment=None):
        """labels: raw block -> caption with kana (option_labels); drafts and answers keep the raw blocks."""
        from .word_blocks import can_undo_block, proposed_blocks, reorder_cue_index, reorder_filled_prompt, reorder_labels
        row = context["row"]
        q = row["question"]
        used = list(row["draft"].get("used", []))
        labels = reorder_labels(q["choices"], labels)
        fixed = reorder_cue_index(q)
        indices = [i for i in range(len(q["choices"])) if i != fixed]
        composed = u.label("", size=20, text_role="study")
        if fragment is not None:
            composed._feedback_fragment = fragment

        def render():
            parts = [q["choices"][i] for i in used]
            self._show_reorder_remaining(submit, q, used)
            if fixed is not None:
                composed.text = reorder_filled_prompt(q, parts, labels=labels, used=used)
            else:
                composed.text = "".join(labels.get(part, part) for part in parts) or "按顺序点选词块"
            for i, button in zip(indices, chip_buttons):
                button.enabled = i not in used
            undo.enabled = can_undo_block(used, fixed)

        def edit(index=None):
            if self.page != "diagnostic_question" or _ret_rt.diagnostic_context(self) is not context:
                return
            proposed = proposed_blocks(q["choices"], {"used": used}, index, fixed=fixed)
            if proposed is None:
                return
            draft = {key: proposed[key] for key in ("used", "answer")}
            try:
                self.diagnostics().save_draft(context["episode"], row["id"], draft)
            except Exception as exc:
                context["status"].text = "输入未保存：" + str(exc)
                return
            used[:] = proposed["used"]
            context["status"].text = ""
            render()

        def send(widget):
            if submit.enabled:
                self.submit_diagnostic(context, "".join(q["choices"][i] for i in used))

        specs = [(labels.get(q["choices"][i], q["choices"][i]), lambda w, index=i: edit(index), i not in used)
                 for i in indices]
        chip_buttons, chip_rows = self._reorder_chip_rows(specs)
        undo = u.button("撤回末项", lambda w: edit(), compact=True)
        submit = u.button("提交", send, primary=True)
        render()
        return u.col(composed, *chip_rows, undo, submit)

    def submit_diagnostic(self, context, answer, *, revealed=False):
        if not _current_question(self, context):
            return
        row = context["row"]
        if (row["question"].get("audio_text")
                and not (row["draft"].get("audio_ok") or context.get("audio_ok"))):
            context["status"].text = "请先播放题目。"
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
            value = self._flush_diagnostic_time()
            if value and value["status"] == "budget":
                return self.continue_diagnostic(context["episode"])
            self.diagnostics().submit(
                context["episode"],
                context["row"]["id"],
                answer,
                self.learning_preferences()["enabled"],
                revealed=revealed,
            )
        except Exception as exc:
            context["status"].text = str(exc)
            self._arm_diagnostic_timer(context)
            return
        self.continue_diagnostic(context["episode"])

    def show_diagnostic_result(self, context):
        from .answer_autoplay import autoplay_answer
        from .learning_pitch_ui import answer_diagram
        from .pitch_practice import is_pitch_question
        from .spelling_display import near_miss_block

        row = context["row"]
        q = row["question"]
        result = row["result"]
        value = self.diagnostics().get(context["episode"])
        answer_role = learning_text_role(q, "answer")
        prompt_role = learning_text_role(q, "prompt")
        from .answer_playback import AnswerPlayback, answer_playback
        model = _ret_rt.service(self).build_diagnostic_result(
            value,
            row,
            fallback_audio_text=self._learning_answer_audio_text(q),
            answer_text_role=answer_role,
            prompt_text_role=prompt_role,
        )
        pitch = is_pitch_question(q)
        answer_widget = (
            answer_diagram(self, q, answer=result["answered_text"])
            if pitch and model.viewed_result.get("correct") is True
            else answer_diagram(self, q, reveal=True)
            if pitch
            else answer_furigana_block(self, q, size=20, text_role=learning_text_role(q, "answer"))
        )
        near_widget = near_miss_block(self, q, model.viewed_result, text_role=answer_role)
        playback = (AnswerPlayback(model.audio_text) if value.get("material_id") and q.get("family") == "word"
                    else answer_playback(q, model.audio_text))
        text = playback.manual

        def expose_answer_audio():
            abilities = {(q["target_id"], q["ability"])}
            if q.get("family") == "word":
                abilities.add((q["target_id"], "reading"))
            self.diagnostics().expose_visible(abilities)

        def play_answer(widget=None):
            if (
                self.page != "diagnostic_feedback"
                or _ret_rt.diagnostic_context(self) is not context
                or self._page_token != view_token
            ):
                return
            try:
                expose_answer_audio()
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("diagnostic_audio", "save", exc)
                context["status"].text = "播放记录未保存，请重试。"
                return
            self.speak_text(text)

        detail = (
            (lambda w: self.show_material_candidate_facts(value["material_id"], q["target_id"]))
            if q["target_id"].startswith("material-candidate:")
            else (lambda w: self.show_learning_detail(q["target_id"]))
        )

        def advance(rating=None):
            if self.page != "diagnostic_feedback" or _ret_rt.diagnostic_context(self) is not context:
                return
            try:
                self._flush_diagnostic_time()
                self.diagnostics().advance(
                    context["episode"],
                    row["id"],
                    self.learning_preferences()["enabled"],
                    rating=rating,
                )
            except Exception as exc:
                context["status"].text = str(exc)
                self._arm_diagnostic_timer(context)
                return
            self.continue_diagnostic(context["episode"])

        children = build_diagnostic_result_page(
            model,
            budget_widget=context["budget"],
            permission_widget=self.diagnostic_permission_control(context),
            answer_widget=answer_widget,
            near_widget=near_widget,
            help_widget=self.diagnostic_help_controls(context),
            mid_widgets=self.diagnostic_mid_controls(context),
            status_widget=context["status"],
            cb=DiagnosticResultCallbacks(
                on_play_answer=play_answer if text else None,
                on_detail=detail,
                on_advance=advance,
                on_pause=self.diagnostic_back,
            ),
        )
        self.screen("diagnostic_feedback", "检查结果", *children)
        view_token = self._page_token
        if autoplay_answer(self, playback.keyword, "diagnostic:" + row["id"]):
            expose_answer_audio()

    def finish_diagnostic(self, identity):
        self._flush_diagnostic_time(pause=True)
        self.diagnostics().stop(identity)
        self.continue_diagnostic(identity)

    def show_diagnostic_summary(self, value):
        summary_model = _ret_rt.service(self).load_diagnostic_summary(value)
        children = build_diagnostic_summary_page(
            summary_model,
            DiagnosticSummaryCallbacks(
                on_open_dialogue=lambda entry: self.show_diagnostic_dialogue(value["id"], entry),
                on_continue_learning=self.continue_learning,
                on_open_material_task=self.show_material_task,
                on_open_material_study=self.show_material_study,
                on_open_center=self.show_retention_check_center,
                on_home=self._diagnostic_home,
            ),
        )
        self.screen("diagnostic_done", "检查结束", *children)

    def _diagnostic_home(self, widget=None):
        if not self.diagnostic_leaving():
            return
        _ret_rt.return_home(self)
