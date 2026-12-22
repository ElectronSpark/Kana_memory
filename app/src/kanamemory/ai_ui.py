"""Explicit, resumable AI authoring and practice, separate from SRS queues."""
from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from uuid import uuid4

from .native_widget_controls import form_args as native_form_args
from . import ai_assistant_runtime as _ai_rt
from . import material_runtime as _mat_rt
from . import ui_components as u
from .ai_assistant import display as _display
from .ai_assistant.model import AI_DRAFT_BUSY_STATUS, AI_PRACTICE_PAGES
from .ai_assistant.ui import authoring_pages as _authoring_pages
from .ai_assistant.ui import material_pages as _material_pages
from .ai_assistant.ui import practice_pages as _practice_pages
from .ai_service_ui import AIServiceUIMixin
from .ai_ui_state import AI_FORM_SETTING, AI_PREVIEW_SETTING
from .material_reference_ui import MaterialReferenceUIMixin
from .material_request_outcome import record_failure, refresh_failure
from .material_study_ui import MaterialStudyUIMixin
from .navigation import page_view
from .question_support import build_prompt_block, learning_text_role, prompt_audio_text
from .retention_check_ui import RetentionCheckUIMixin
from .tutor_ui import TutorUIMixin

__all__ = ["AIUIMixin", "AI_PRACTICE_PAGES", "AI_DRAFT_BUSY_STATUS", "AI_FORM_SETTING", "AI_PREVIEW_SETTING", "focus_scope"]


def focus_scope(page):
    """The focus scope's content (StoreArrangement.scope_contents), None without one or without the study path."""
    arrangement = getattr(page, "study_arrangement", None)
    return arrangement().scope_contents() if callable(arrangement) else None


class AIUIMixin(MaterialReferenceUIMixin, MaterialStudyUIMixin, RetentionCheckUIMixin, TutorUIMixin, AIServiceUIMixin):
    def material_workflow(self):
        return _ai_rt.service(self).material_workflow()

    def material_verification(self):
        return _ai_rt.service(self).material_verification()

    def material_revision(self):
        return _ai_rt.service(self).material_revision()

    @page_view(detail=True, refresh=True)
    def show_material_usage(self, proposal_id):
        from .material_usage import allowed, flags
        from .material_workflow import digest

        svc = _ai_rt.service(self)
        proposal = self.ai_material_store(read_only=True).get(proposal_id)
        if not proposal:
            self.alert("材料已不可用。")
            return
        state = svc.read_usage_state()
        permission = flags(state, proposal)
        model = _display.build_usage_page_model(
            proposal_id,
            proposal,
            state,
            is_allowed=lambda group, row_id: allowed(state, proposal, group, row_id, _flags=permission),
        )
        request_ids = {False: uuid4().hex, True: uuid4().hex}
        built_holder = []

        def change(enabled):
            built = built_holder[0]
            selection = {
                "source": bool(built.source_switch.value),
                **{group: [cid for cid, ctrl in rows.items() if ctrl.value] for group, rows in built.controls.items()},
            }
            try:
                svc.change_material_usage(
                    proposal_id,
                    selection,
                    enabled=enabled,
                    request_id=request_ids[enabled],
                    expected_generation=state["generation"],
                    expected_usage_sha256=digest(state),
                )
            except ValueError as exc:
                self.alert(str(exc))
                return
            self.show_material_usage(proposal_id)

        built = _material_pages.build_material_usage_page(
            model,
            on_disable=lambda _w: change(False),
            on_enable=lambda _w: change(True),
            on_source_copies=lambda _w: self.show_material_source_copies(proposal_id),
            on_back=lambda _w: self.show_ai_proposal(proposal_id),
        )
        built_holder.append(built)
        self.screen("material_usage", "材料使用设置", *built.children,
                    **native_form_args("material_usage", built.children))

    @page_view(detail=True, refresh=True)
    def show_material_source_copies(self, proposal_id, *, offset=0):
        from .material_usage import allowed
        from .material_workflow import digest

        svc = _ai_rt.service(self)
        source_store = svc.material_source_store()
        try:
            candidates = source_store.candidates(proposal_id)
        except ValueError as exc:
            self.alert(str(exc))
            return
        state = svc.read_usage_state()
        known = {p["id"]: p for p in self.ai_material_store(read_only=True).list_proposals()}
        usage_sha = digest(state)
        shown = candidates[offset : offset + 12]
        model = _display.build_source_copies_page_model(
            proposal_id,
            candidates,
            offset=offset,
            known_proposals=known,
            is_owner_allowed=lambda prop, grp, rid: allowed(state, prop, grp, rid),
            usage_sha256=usage_sha,
        )
        request_ids = {False: uuid4().hex, True: uuid4().hex}
        built_holder = []

        def decide(external):
            controls = built_holder[0].controls
            chosen = [row for row in shown if controls[(row["group"], row["id"])].value]
            if not chosen:
                self.alert("请选择需要处理的副本。")
                return
            expected = {
                "proposal_id": proposal_id,
                "generation": state["generation"],
                "usage_sha256": usage_sha,
                "rows": chosen,
            }
            try:
                source_store.decide(expected, external=external, request_id=request_ids[external])
            except ValueError as exc:
                self.alert(str(exc))
                return
            self.show_material_source_copies(proposal_id, offset=offset)

        built = _material_pages.build_material_source_copies_page(
            model,
            on_open_proposal=self.show_ai_proposal,
            on_decide=decide,
            on_prev=lambda: self.show_material_source_copies(proposal_id, offset=max(0, offset - 12)),
            on_next=lambda: self.show_material_source_copies(proposal_id, offset=offset + 12),
            on_back=lambda: self.show_material_usage(proposal_id),
        )
        built_holder.append(built)
        self.screen("material_source_copies", "例句库副本", *built.children,
                    **native_form_args("material_source_copies", built.children))

    @page_view(detail=True, refresh=True)
    def show_material_revision(self, identity):
        from .material_revision import conflict_claims

        report = self.current_material_verification(identity)
        record = self.material_revision().get(identity)
        conflicts = () if record else list(conflict_claims(report))
        model = _display.build_revision_page_model(identity, record, conflicts)
        children = _material_pages.build_material_revision_page(
            model,
            on_view_child=self.show_material_task,
            on_start_revision=lambda claim_ids: self.start_material_revision(identity, claim_ids),
            on_back=lambda: self.show_material_task(identity),
        )
        self.screen("material_revision", "材料修订", *children,
                    **native_form_args("material_revision", children))

    @staticmethod
    def _material_field_text(value):
        return _display.material_field_text(value)

    def start_material_revision(self, identity, claim_ids):
        if _ai_rt.has_active_request(self):
            self.alert("请等待当前材料任务完成。")
            return
        if not self.ai_connection_status().get("ready"):
            self.alert("请先配置 AI 服务。")
            return
        try:
            record = self.material_revision().begin(
                identity,
                claim_ids,
                self.ai_material_store(read_only=True),
                repo=self.repo,
                examples=self.example_store(),
                budget_context=self.material_budget_context(),
            )
        except ValueError as exc:
            self.alert(str(exc))
            return
        operation = object()
        run = {"id": identity, "token": record["token"], "operation": operation, "stage": "revision"}
        _ai_rt.set_request_operation(self, operation)
        _ai_rt.set_material_run(self, run)
        self.show_material_task(identity)
        _ai_rt.set_request_task(self, self.loop.create_task(self._run_material_revision(record, run, self._page_token)))

    async def _run_material_revision(self, record, run, page_token):
        svc = _ai_rt.service(self)
        response = None
        provider = None
        completed = False
        phase = "save"
        try:
            provider = self.ai_client()
            svc.authorize_budget(run["id"], run["token"], provider)
            phase = "request"
            response = await asyncio.to_thread(provider.revise_material, deepcopy(record["request"]))
            phase = "save"
            svc.settle_budget(run["id"], run["token"], getattr(provider, "last_usage", {}))
            job = self.material_workflow().get(run["id"])
            parent = self.ai_material_store(read_only=True).get(job["proposal_id"])
            reference_ids = self._ai_material_reference_ids(parent)
            issues = {row["claim_id"]: row for row in record["request"]["issues"]}
            for change in response.get("changes", []):
                if issues.get(change.get("claim_id"), {}).get("facet") == "target_id":
                    target = json.loads(change["value_json"])
                    if isinstance(target, str):
                        reference_ids.add(target)
            result = self.material_revision().complete(
                run["id"],
                run["token"],
                response,
                self.ai_material_store(reference_ids=reference_ids),
                model=getattr(provider, "model", "configured-provider"),
                repo=self.repo,
                examples=self.example_store(),
            )
            completed = bool(result)
            if result and self.page == "material_task" and self._page_token == page_token:
                self.show_material_revision(run["id"])
        except asyncio.CancelledError:
            if not completed:
                record_failure(
                    self.material_workflow, run, code="revision_interrupted", delivery_unknown=True, operation="material_revision"
                )
            if self.page == "material_task" and self._page_token == page_token:
                refresh_failure(self.show_material_task, run["id"], self.alert, operation="material_revision")
        except Exception as exc:
            from .diagnostic_events import record_error

            record_error("material_revision", "refresh" if completed else phase, exc)
            if not completed:
                record_failure(
                    self.material_workflow,
                    run,
                    code="revision_unfinished",
                    delivery_unknown=response is None,
                    operation="material_revision",
                )
            if completed and self.page == "material_task" and self._page_token == page_token:
                self.alert("修订结果已保存，但页面未刷新；请重新打开材料任务。")
            elif self.page == "material_task" and self._page_token == page_token:
                refresh_failure(self.show_material_task, run["id"], self.alert, operation="material_revision")
        finally:
            try:
                if provider is not None:
                    svc.settle_budget(run["id"], run["token"], getattr(provider, "last_usage", {}))
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("material_revision", "save", exc)
            finally:
                if _ai_rt.clear_request_if_matching(self, run["operation"]) and self.page == "ai_form":
                    self._set_ai_form_busy(False)

    def current_material_verification(self, identity):
        job = self.material_workflow().get(identity)
        proposal = self.ai_material_store(read_only=True).get(job["proposal_id"]) if job and job["proposal_id"] else None
        return (
            self.material_verification().current(identity, proposal, repo=self.repo, examples=self.example_store())
            if proposal
            else None
        )

    def check_material_locally(self, identity):
        job = self.material_workflow().get(identity)
        proposal = self.ai_material_store(read_only=True).get(job["proposal_id"]) if job else None
        if proposal is None:
            self.alert("该批材料已不可用。")
            return None
        report = self.material_verification().prepare(job, proposal, repo=self.repo, examples=self.example_store())
        self.show_material_task(identity)
        return report

    def start_material_review(self, identity):
        if _ai_rt.has_active_request(self):
            self.alert("请等待当前材料任务完成。")
            return
        if not self.ai_connection_status().get("ready"):
            self.alert("请先配置 AI 服务。")
            return
        report = self.material_verification().get(identity) or self.check_material_locally(identity)
        if report is None:
            return
        try:
            _ai_rt.service(self).refresh_unsent_review(identity)
            report = self.material_verification().get(identity)
            attempt = self.material_workflow().begin(identity, "review", budget_context=self.material_budget_context())
        except ValueError as exc:
            self.alert(str(exc))
            return
        operation = object()
        run = {"id": identity, "token": attempt, "operation": operation, "stage": "review"}
        _ai_rt.set_request_operation(self, operation)
        _ai_rt.set_material_run(self, run)
        self.show_material_task(identity)
        token = self._page_token
        _ai_rt.set_request_task(self, self.loop.create_task(self._run_material_review(report, run, token)))

    async def _run_material_review(self, report, run, page_token):
        svc = _ai_rt.service(self)
        response = None
        provider = None
        completed = False
        phase = "save"
        try:
            provider = self.ai_client()
            svc.authorize_budget(run["id"], run["token"], provider)
            phase = "request"
            response = await asyncio.to_thread(provider.verify_material, deepcopy(report["review_request"]))
            phase = "save"
            svc.settle_budget(run["id"], run["token"], getattr(provider, "last_usage", {}))
            result = self.material_workflow().complete_review(
                run["id"], run["token"], response, model=getattr(provider, "model", "configured-provider")
            )
            completed = bool(result)
            if result and self.page == "material_task" and self._page_token == page_token:
                self.show_material_task(run["id"])
        except asyncio.CancelledError:
            if not completed and _ai_rt.material_run(self) is run:
                record_failure(
                    self.material_workflow, run, code="review_interrupted", delivery_unknown=True, operation="material_review"
                )
            if self.page == "material_task" and self._page_token == page_token:
                refresh_failure(self.show_material_task, run["id"], self.alert, operation="material_review")
        except Exception as exc:
            from .diagnostic_events import record_error

            record_error("material_review", "refresh" if completed else phase, exc)
            if not completed:
                record_failure(
                    self.material_workflow,
                    run,
                    code="review_unfinished",
                    delivery_unknown=response is None,
                    operation="material_review",
                )
            if completed and self.page == "material_task" and self._page_token == page_token:
                self.alert("核验结果已保存，但页面未刷新；请重新打开材料任务。")
            elif self.page == "material_task" and self._page_token == page_token:
                refresh_failure(self.show_material_task, run["id"], self.alert, operation="material_review")
        finally:
            try:
                if provider is not None:
                    svc.settle_budget(run["id"], run["token"], getattr(provider, "last_usage", {}))
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("material_review", "save", exc)
            finally:
                if _ai_rt.clear_request_if_matching(self, run["operation"]) and self.page == "ai_form":
                    self._set_ai_form_busy(False)

    def ai_material_store(self, *, reference_ids=(), read_only=False):
        svc = _ai_rt.service(self)
        if read_only:
            return svc.ai_material_store(read_only=True)
        return svc.ai_material_store(
            read_only=False,
            targets_available=self.example_targets_available(reference_ids=set(reference_ids)),
            example_store=self.example_store(),
        )

    @staticmethod
    def _ai_material_reference_ids(material):
        """Resolve only supplied identities; stage still validates the full payload."""
        pack = material.get("example_pack") if isinstance(material, dict) else None
        refs = pack.get("references") if isinstance(pack, dict) else None
        return (
            {ref["target_id"] for ref in refs if isinstance(ref, dict) and isinstance(ref.get("target_id"), str)}
            if isinstance(refs, list)
            else set()
        )

    def ai_practice_store(self):
        return _ai_rt.service(self).ai_practice_store()

    def _ai_scope(self, *, request=False):
        # Design 12 H2: a model request puts the focus scope first (one settings read without a scope).
        scope = focus_scope(self) if request else None
        return _ai_rt.service(self).build_scope(
            self.learning_preferences()["enabled"],
            request=request,
            scope_contents=scope,
        )

    def _ai_target(self, item_id):
        return _ai_rt.service(self).load_target(
            item_id,
            fallback_items=lambda ids: self.example_targets_available(reference_ids=ids),
        )

    def resume_ai_input(self, widget=None, **kwargs):
        try:
            last = _ai_rt.service(self).last_form_target()
        except ValueError:
            self.alert("上次输入暂不可用，请重新选择任务。")
            return
        if last:
            extra = {name: last[name] for name in ("ability", "revision") if name in last}
            self.show_ai_form(last["mode"], target_id=last["target_id"], input_id=last.get("input_id"), **extra)

    def _ai_unfinished_input(self):
        return _ai_rt.service(self).has_unfinished_input()

    @page_view()
    def show_ai_center(self, widget=None, **kwargs):
        svc = _ai_rt.service(self)
        scope = self._ai_scope()
        counts = self.ai_practice_store().counts(self.learning_preferences()["enabled"], scope)
        pending = self.ai_material_store(read_only=True).list_proposals(status="pending")
        jobs = self.material_workflow().list()
        shared = self.shared_material_rows()
        model = _display.build_center_page_model(
            shared_count=len(shared),
            is_android=getattr(self.platform, "name", None) == "android",
            has_jobs=bool(jobs),
            remaining_questions=counts["remaining"],
            has_preview=bool(svc.read_question_preview()),
            has_unfinished_input=self._ai_unfinished_input(),
            pending_proposals_count=len(pending),
        )
        children = _authoring_pages.build_ai_center_page(
            model,
            on_tutor=lambda _w: self.show_tutor_center(),
            on_shared_inbox=self.show_material_share_inbox,
            on_material_tasks=self.show_material_tasks,
            on_retention_check=self.show_retention_check_center,
            on_continue_practice=self.continue_ai_practice,
            on_question_preview=self.show_ai_question_preview,
            on_resume_input=self.resume_ai_input,
            on_form_questions=lambda _w: self.show_ai_form("questions"),
            on_target_picker=self.show_ai_target_picker,
            on_form_analyze=lambda _w: self.show_ai_form("analyze"),
            on_inbox=self.show_ai_inbox,
            on_service_settings=self.show_ai_service_settings,
        )
        self.screen("ai_center", "AI 学习助手", *children,
                    **native_form_args("ai_center", children))

    @page_view()
    def show_ai_target_picker(self, widget=None, *, query="", offset=0, **kwargs):
        self._render_ai_target_picker(query, offset)

    def _render_ai_target_picker(self, query="", offset=0):
        model = _display.build_target_picker_model(self.example_targets_available(), query=query, offset=offset)
        built = _authoring_pages.build_ai_target_picker_page(
            model,
            on_search=lambda text: self._render_ai_target_picker(text),
            on_choose_target=lambda target: self.show_ai_form("examples", target_id=target),
            on_prev=lambda: self._render_ai_target_picker(query, offset - 12),
            on_next=lambda: self._render_ai_target_picker(query, offset + 12),
        )
        _ai_rt.bind_target_picker(self, built.query_input)
        self.screen("ai_target_picker", "为哪一项生成例句", *built.children,
                    **native_form_args("ai_target_picker", built.children))

    @page_view()
    def show_ai_form(self, mode, *, target_id=None, input_id=None, ability=None, revision=None):
        self.cancel_ai_generation(navigation=True)
        if mode not in {"questions", "examples", "analyze"}:
            raise ValueError("Unknown AI activity")
        if mode == "examples" and not target_id:
            self.show_ai_target_picker()
            return
        target = self._ai_target(target_id) if mode == "examples" else None
        if mode == "examples" and target is None:
            self.alert("该学习项暂不可用。")
            return
        svc = _ai_rt.service(self)
        key = mode + ":" + (target_id or "")
        if input_id is not None:
            if mode != "analyze" or target_id is not None:
                raise ValueError("分享材料只支持原文解析。")
            try:
                key = svc.open_shared_draft(input_id)
            except ValueError as exc:
                self.alert(str(exc))
                return
        context = {"mode": mode, "target_id": target_id, "key": key}
        if input_id is not None:
            context["input_id"] = input_id
        available_targets_count = None
        defaults = {}
        if mode == "questions" and any(v is not None for v in (target_id, ability, revision)):
            from .ai_ui_state import focused_form_key
            from .records.model import ABILITY_LABELS
            try:
                key = focused_form_key(target_id, ability, revision)
                context.update(key=key, ability=ability, revision=revision)
                scope = svc.focused_question_scope(self.learning_preferences()["enabled"], context)
            except ValueError as exc:
                self.alert(str(exc))
                return
            item = scope["targets"][0]
            label = ABILITY_LABELS.get(ability, "本题")
            target = {**item, "title": f"{item['title']} · {label}"}
            available_targets_count = 1
            defaults = {"count": "2", "topic": "每题换一个日常场景，只考这一项。优先用熟词和短句。"}
        elif mode == "questions":
            available_targets_count = len(self._ai_scope(request=True)["targets"])
        raw = svc.read_form_setting_raw()
        saved = raw.get("drafts", {}).get(key, defaults) if isinstance(raw, dict) else defaults
        model = _display.build_form_page_model(
            mode,
            target=target,
            saved=saved,
            available_targets_count=available_targets_count,
        )
        built = _authoring_pages.build_ai_form_page(
            model,
            on_change=self.save_ai_form,
            on_import_file=self.read_material_file,
            on_select_scope=self.show_material_selection,
            on_read=lambda _w, ctx=context: self.show_material_reader(ctx),
            on_clips=lambda _w, ctx=context: self.show_material_reader(ctx, review=True),
            on_generate=lambda _w, ctx=context: self.start_ai_generation(form_context=ctx),
            on_cancel=lambda _w, ctx=context: self.cancel_ai_generation(form_context=ctx),
        )
        _ai_rt.bind_form_page(
            self,
            context=context,
            fields=built.fields,
            status=built.status_label,
            generate_button=built.generate_button,
            cancel_button=built.cancel_button,
            connection_slot=built.connection_slot,
            source_scope_label=built.source_scope_label,
        )
        if mode == "analyze":
            self.refresh_material_selection()
        self.refresh_ai_form_connection()
        self.screen("ai_form", model.screen_title, *built.children,
                    **native_form_args("ai_form", built.children))
        # The scope label already reflects this text; refresh again only when it changes.
        _ai_rt.set_form_selection_marker(self, (key, saved.get("source_text", "")) if mode == "analyze" else None)
        if _ai_rt.has_active_request(self):
            self._set_ai_form_busy(True)
            built.status_label.text = "材料仍在生成，结果会保存到材料任务。"

    def refresh_ai_form_connection(self):
        """Refresh only the local connection notice on a restored input form."""
        self.refresh_material_selection()
        slot = _ai_rt.connection_slot(self)
        if slot is None:
            return
        status = self.ai_connection_status()
        _authoring_pages.populate_connection_slot(
            slot,
            ready=bool(status.get("ready")),
            message=status.get("message"),
            on_configure=self.show_ai_service_settings,
        )
        form_status = _ai_rt.form_status(self)
        if status.get("ready") and form_status is not None and form_status.text == "请先配置 AI 服务。":
            # This is a local configuration gate, not generation/request progress.
            form_status.text = ""

    def save_ai_form(self, widget=None, **kwargs):
        """on_change (widget given): coalesce; explicit call: save now, False if not saved.

        The same draft as before is written, at most 0.25 s after typing; the
        submit path, show_material_selection, file import (explicit calls) and
        every page change (app.flush_drafts) write it first.
        """
        context = _ai_rt.form_context(self)
        fields = _ai_rt.form_fields(self)
        if (
            self.page != "ai_form"
            or not context
            or "count" not in fields
            or "topic" not in fields
            or widget is not None
            and all(widget is not control for control in fields.values())
        ):
            return
        values = {key: str(control.value or "") for key, control in fields.items()}
        draft = _ai_rt.peek_debouncer(self, "form")
        if widget is not None:
            draft = _ai_rt.ensure_debouncer(self, "form", lambda: AIUIMixin.flush_ai_form_draft(self))
            if draft is not None:
                draft.accept(context["key"], (deepcopy(context), values))
                return
        elif draft is not None and draft.pending is not None:
            if draft.pending[0] == context["key"]:
                draft.flush_now()  # Superseded by the current fields written below.
            else:
                AIUIMixin.flush_ai_form_draft(self)  # Another form's text: never drop it.
        return AIUIMixin._persist_ai_form(self, context, values)

    def flush_ai_form_draft(self):
        """Synchronously persist a pending (debounced) AI form draft; None if none."""
        draft = _ai_rt.peek_debouncer(self, "form")
        pending = draft.flush_now() if draft is not None else None
        if pending is None:
            return None
        context, values = pending[1]
        return AIUIMixin._persist_ai_form(self, context, values)

    def _persist_ai_form(self, context, entered):
        current = _ai_rt.form_context(self)
        visible = self.page == "ai_form" and isinstance(current, dict) and current.get("key") == context["key"]
        status = _ai_rt.form_status(self) if visible else None

        def say(text):
            if status is not None:
                status.text = text

        saved = _ai_rt.service(self).persist_form_draft(
            context,
            entered,
            debouncer=_ai_rt.peek_debouncer(self, "form"),
            on_notice=say,
            busy_status=AI_DRAFT_BUSY_STATUS,
        )
        if saved is False:
            return False
        if status is not None and getattr(status, "text", None) == AI_DRAFT_BUSY_STATUS:
            status.text = ""
        marker = (context["key"], entered.get("source_text"))
        if visible and "source_text" in entered and marker != _ai_rt.form_selection_marker(self):
            # Re-segmenting up to 4000 characters runs once per changed, saved text.
            _ai_rt.set_form_selection_marker(self, marker)
            self.refresh_material_selection()

    def _ai_request(self):
        context = _ai_rt.form_context(self)
        fields = _ai_rt.form_fields(self)
        source_raw = str(fields["source_text"].value or "") if "source_text" in fields else ""
        target = self._ai_target(context["target_id"]) if context["mode"] == "examples" else None
        scope = None
        if "ability" in context:
            scope = _ai_rt.service(self).focused_question_scope(self.learning_preferences()["enabled"], context)
        elif context["mode"] == "questions":
            scope = self._ai_scope(request=True)
        return _ai_rt.service(self).build_generation_request(
            context,
            count_raw=str(fields["count"].value or ""),
            source_raw=source_raw,
            topic_raw=str(fields["topic"].value or ""),
            target=target,
            scope=scope,
            analyze_items=lambda source: self.example_targets_available(source_text=source),
            save_form=self.save_ai_form,
            workflow_for_request=lambda req_id: self.material_workflow().for_request(req_id),
        )

    def _set_ai_form_busy(self, busy):
        gen_btn = _ai_rt.generate_button(self)
        cancel_btn = _ai_rt.cancel_button(self)
        if gen_btn is not None:
            gen_btn.enabled = not busy
        if cancel_btn is not None:
            cancel_btn.enabled = busy
        for control in _ai_rt.form_fields(self).values():
            control.enabled = not busy

    def _finish_ai_form_request(self, request_id, *, update_view=True):
        _ai_rt.service(self).mark_form_request_finished(request_id)
        if update_view:
            self._set_ai_form_busy(False)
            status = _ai_rt.form_status(self)
            if status is not None:
                status.text = "生成完成，内容已保存为待确认建议。"

    def start_ai_generation(self, widget=None, *, form_context=None, **kwargs):
        context = _ai_rt.form_context(self)
        if form_context is not None and form_context is not context:
            return
        if self.page != "ai_form" or _ai_rt.has_active_request(self):
            return
        status = _ai_rt.form_status(self)
        if _mat_rt.file_busy(self):
            status.text = "请先完成文本文件导入。"
            return
        try:
            request = self._ai_request()
        except ValueError as exc:
            status.text = str(exc)
            return
        svc = _ai_rt.service(self)
        if request["mode"] != "questions":
            # A process may stop after staging but before marking the request
            # complete. Recover that local proposal without another API call.
            saved = svc.find_staged_proposal_for_request(request["request_id"])
            if saved:
                self._finish_ai_form_request(request["request_id"])
                job = self.material_workflow().for_request(request["request_id"])
                if job:
                    self.show_material_task(job["id"])
                else:
                    self.show_ai_proposal(saved["id"])
                return
        if not self.ai_connection_status().get("ready"):
            status.text = "请先配置 AI 服务。"
            return
        operation, token = object(), self._page_token
        material_run = None
        if request["mode"] != "questions":
            try:
                workflow = self.material_workflow()
                fields = _ai_rt.form_fields(self)
                raw_source = str(fields["source_text"].value or "") if request["mode"] == "analyze" else ""
                job, attempt = svc.begin_material_job(
                    workflow,
                    request,
                    context,
                    raw_source,
                    budget_context=self.material_budget_context(),
                )
                material_run = {"id": job["id"], "token": attempt, "operation": operation}
            except ValueError as exc:
                status.text = str(exc)
                return
        _ai_rt.set_material_run(self, material_run)
        _ai_rt.set_request_operation(self, operation)
        self._set_ai_form_busy(True)
        status.text = "正在生成…"
        status._feedback_fragment = {"kind": "ai_request", "request": deepcopy(request)}
        _ai_rt.set_request_task(
            self,
            self.loop.create_task(self._run_ai_generation(request, operation, token, material_run=material_run)),
        )

    async def _run_ai_generation(self, request, operation, token, *, material_run=None):
        svc = _ai_rt.service(self)
        response = None
        provider = None
        completed = False
        phase = "save"
        try:
            provider = self.ai_client()
            if material_run is not None:
                svc.authorize_budget(material_run["id"], material_run["token"], provider)
            phase = "request"
            response = await asyncio.to_thread(provider.generate, request)
            phase = "save"
            if material_run is not None:
                svc.settle_budget(material_run["id"], material_run["token"], getattr(provider, "last_usage", {}))
            visible = self.page == "ai_form" and self._page_token == token and _ai_rt.request_operation(self) is operation
            if material_run is not None:
                saved = self.material_workflow().complete_generation(
                    material_run["id"],
                    material_run["token"],
                    response,
                    self.ai_material_store(reference_ids=self._ai_material_reference_ids(response)),
                )
                if saved is None:
                    return
                target = saved["proposal_id"]
            elif not visible:
                return
            elif request["mode"] == "questions":
                from .ai_questions import validate_question_proposals

                enabled = self.learning_preferences()["enabled"]
                context = _ai_rt.form_context(self)
                focused = "ability" in context
                validate_question_proposals(response.get("questions"), request["scope"], enabled, focused=focused)
                scope = (svc.focused_question_scope(enabled, context)
                         if "ability" in context else self._ai_scope())
                questions = validate_question_proposals(
                    response.get("questions"),
                    scope,
                    self.learning_preferences()["enabled"],
                    self.ai_practice_store().all_questions(),
                    focused=focused,
                )
                if not questions:
                    raise ValueError("没有通过检查的题目。")
                svc.write_question_preview({"request_id": request["request_id"], "questions": questions})
                target = None
            else:
                proposal = self.ai_material_store(reference_ids=self._ai_material_reference_ids(response)).stage(
                    "text" if request["mode"] == "analyze" else "examples",
                    request["source_text"],
                    response.get("items", []),
                    response.get("example_pack"),
                    response.get("segments", []),
                    request["request_id"],
                )
                target = proposal["id"]
            completed = True
            self._finish_ai_form_request(request["request_id"], update_view=visible)
            if self.page == "ai_form":
                self._set_ai_form_busy(False)
            _ai_rt.set_request_operation(self, None)
            _ai_rt.set_material_run(self, None)
            if visible:
                if material_run is not None:
                    self.show_material_task(material_run["id"])
                elif target:
                    self.show_ai_proposal(target)
                else:
                    self.show_ai_question_preview()
        except asyncio.CancelledError:
            if not completed and material_run is not None and _ai_rt.material_run(self) is material_run:
                # Explicit cancellation has already fenced its attempt. A
                # process/lifecycle interruption has unknown remote delivery.
                record_failure(
                    self.material_workflow,
                    material_run,
                    code="request_interrupted",
                    delivery_unknown=True,
                    operation="ai_generation",
                )
            return
        except Exception as exc:
            from .diagnostic_events import record_error

            record_error("ai_generation", "refresh" if completed else phase, exc)
            if completed:
                if self.page == "ai_form" and self._page_token == token:
                    status = _ai_rt.form_status(self)
                    if status is not None:
                        status.text = "生成结果已保存，但页面未完成刷新；请从 AI 中心继续，无需重新生成。"
                return
            if material_run is not None:
                record_failure(
                    self.material_workflow,
                    material_run,
                    code="validation_error" if isinstance(exc, (ValueError, TypeError)) else "generation_error",
                    delivery_unknown=response is None,
                    operation="ai_generation",
                )
            if self.page == "ai_form" and self._page_token == token and _ai_rt.request_operation(self) is operation:
                from .feedback_context import sanitize_feedback_fragment

                evidence, fallback, is_validation = _display.classify_generation_error(exc, request, response)
                # Raw provider output never becomes a stored UI fragment:
                # redact secrets and enforce feedback limits before attachment.
                sanitized = sanitize_feedback_fragment(evidence)
                status = _ai_rt.form_status(self)
                status._feedback_fragment = sanitized
                status.text = _display.format_validation_detail_message(
                    fallback, sanitized, is_validation=is_validation, has_response=response is not None
                )
        finally:
            try:
                if material_run is not None and provider is not None:
                    svc.settle_budget(material_run["id"], material_run["token"], getattr(provider, "last_usage", {}))
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("ai_generation", "save", exc)
            finally:
                if _ai_rt.clear_request_if_matching(self, operation) and self.page == "ai_form":
                    self._set_ai_form_busy(False)

    def cancel_ai_generation(self, widget=None, *, form_context=None, navigation=False, shutdown=False, **kwargs):
        if form_context is not None and form_context is not _ai_rt.form_context(self):
            return
        if not _ai_rt.has_active_request(self):
            return
        material_run = _ai_rt.material_run(self)
        if material_run:
            if navigation:
                return
            workflow = self.material_workflow()
            if shutdown:
                workflow.fail(material_run["id"], material_run["token"], code="app_closed", delivery_unknown=True)
            else:
                workflow.cancel(material_run["id"])
            _ai_rt.set_material_run(self, None)
        _ai_rt.set_request_operation(self, None)
        task = _ai_rt.request_task(self)
        if task is not None and not task.done():
            task.cancel()
        if self.page == "ai_form":
            status = _ai_rt.form_status(self)
            if status is not None:
                status.text = "已取消，输入已保留。"
            self._set_ai_form_busy(False)

    def cancel_material_task(self, identity):
        run = _ai_rt.material_run(self)
        if run and run["id"] == identity:
            self.cancel_ai_generation()
        else:
            self.material_workflow().cancel(identity)
        self.show_material_task(identity)

    @page_view()
    def show_material_tasks(self, widget=None, *, offset=0, **kwargs):
        jobs = self.material_workflow().list()
        model = _display.build_tasks_page_model(jobs, offset=offset)
        children = _material_pages.build_material_tasks_page(
            model,
            on_new_analyze=lambda: self.show_ai_form("analyze"),
            on_open_task=self.show_material_task,
            on_prev=lambda: self.show_material_tasks(offset=max(0, offset - 12)),
            on_next=lambda: self.show_material_tasks(offset=offset + 12),
        )
        self.screen("material_tasks", "材料任务", *children,
                    **native_form_args("material_tasks", children))

    @staticmethod
    def _material_task_status(job):
        return _display.material_task_status(job)

    @page_view(detail=True, refresh=True)
    def show_material_task(self, identity):
        from .material_budget import totals as budget_totals
        from .material_revision import conflict_claims

        workflow = self.material_workflow()
        job = workflow.get(identity)
        if job is None:
            self.alert("该材料任务已不可用。")
            return
        _ai_rt.bind_material_task(self, identity)
        budget = workflow.budget(job.get("revision_of", identity))
        budget_line = _display.format_budget_line(budget, budget_totals(budget)) if budget else None
        proposal = self.ai_material_store(read_only=True).get(job["proposal_id"]) if job["proposal_id"] else None
        report = self.current_material_verification(identity) if job["proposal_id"] else None
        study_widgets = self.material_study_actions(identity) if report is not None else ()
        revision = self.material_revision().get(identity) if report is not None else None
        has_conflicts = bool(conflict_claims(report)) if report is not None else False
        model = _display.build_task_page_model(
            identity,
            job,
            budget_line=budget_line,
            proposal=proposal,
            report=report,
            has_revision=bool(revision),
            has_conflicts=has_conflicts,
        )
        children = _material_pages.build_material_task_page(
            model,
            study_action_widgets=study_widgets,
            on_open_proposal=self.show_ai_proposal,
            on_open_usage=self.show_material_usage,
            on_open_references=lambda: self.show_material_references(identity),
            on_check_locally=lambda: self.check_material_locally(identity),
            on_open_verification=lambda: self.show_material_verification(identity),
            on_start_review=lambda: self.start_material_review(identity),
            on_open_revision=self.show_material_revision,
            on_refresh=lambda: self.show_material_task(identity),
            on_cancel=lambda: self.cancel_material_task(identity),
            on_back_to_list=self.show_material_tasks,
        )
        self.screen("material_task", "材料任务", *children,
                    **native_form_args("material_task", children))

    @page_view(detail=True, refresh=True)
    def show_material_verification(self, identity, *, offset=0):
        report = self.current_material_verification(identity)
        if report is None:
            self.alert("尚无核验记录。")
            return
        model = _display.build_verification_page_model(identity, report["claims"], offset=offset)
        children = _material_pages.build_material_verification_page(
            model,
            on_prev=lambda: self.show_material_verification(identity, offset=max(0, offset - 12)),
            on_next=lambda: self.show_material_verification(identity, offset=offset + 12),
            on_back=lambda: self.show_material_task(identity),
        )
        self.screen("material_verification", "核验详情", *children,
                    **native_form_args("material_verification", children))

    @page_view()
    def show_ai_inbox(self, widget=None, *, show_all=False, offset=0, **kwargs):
        proposals = self.ai_material_store(read_only=True).list_proposals(status=None if show_all else "pending")
        model = _display.build_inbox_page_model(proposals, show_all=show_all, offset=offset)
        children = _authoring_pages.build_ai_inbox_page(
            model,
            on_toggle_all=lambda: self.show_ai_inbox(show_all=not show_all),
            on_open_proposal=self.show_ai_proposal,
            on_prev=lambda: self.show_ai_inbox(show_all=show_all, offset=offset - 12),
            on_next=lambda: self.show_ai_inbox(show_all=show_all, offset=offset + 12),
        )
        self.screen("ai_inbox", "待确认内容", *children,
                    **native_form_args("ai_inbox", children))

    @page_view(detail=True, refresh=True)
    def show_ai_proposal(self, proposal_id):
        self._render_ai_proposal(proposal_id)

    def _render_ai_proposal(self, proposal_id):
        material_store = self.ai_material_store(read_only=True)
        proposal = material_store.get(proposal_id)
        if proposal is None:
            self.alert("这批内容已不可用。")
            return
        # One fresh snapshot per render, never cached across keep/discard/import.
        retained = {item["id"]: item for item in material_store.retained_items()}
        job = self.material_workflow().for_request(proposal["request_id"])
        original_segs = None
        if job:
            from .material_workflow import original_segments

            original_segs = original_segments(job, proposal)

        ref_ids = self._ai_material_reference_ids(proposal)
        known = {item["id"]: item for item in self.example_targets_available(reference_ids=ref_ids)}
        known.update({item["id"]: item for item in proposal["items"]})
        pack = proposal["example_pack"]
        reference_service = self.ai_material_store(reference_ids=ref_ids)
        eligible_refs = reference_service.eligible_reference_ids(proposal)
        active_refs = {r["id"] for e in pack["examples"] for r in self.example_store().references(e["id"])}

        svc = _ai_rt.service(self)

        def retained_actions_for(item_id):
            row = retained.get(item_id)
            is_enrolled = bool(svc.get_learning_item(item_id)) if row else False
            can_teach = bool(row and not is_enrolled and not row["instruction_missing"] and svc.can_teach_retained(row))
            return _display.build_retained_target_actions(item_id, row, is_enrolled=is_enrolled, can_teach=can_teach)

        model = _display.build_proposal_page_model(
            proposal_id,
            proposal,
            original_segments=original_segs,
            known=known,
            related_target_ids=self._ai_related_targets(proposal, retained),
            eligible_refs=eligible_refs,
            active_refs=active_refs,
            retained_actions_for=retained_actions_for,
        )

        example_header_widgets = {}
        ref_hint_widgets = {}
        for example in pack["examples"]:
            refs = [ref for ref in pack["references"] if ref["example_id"] == example["id"]]
            spans = [span for ref in refs for span in ref["spans"]]
            example_header_widgets[example["id"]] = (
                self.example_text(example, {"spans": spans}),
                self.natural_translation_label(example["text"], example.get("translation", ""), size=14),
                *self.order_translation_rows(
                    example["text"], example.get("translation", ""), explicit=example.get("order_translation")
                ),
            )
            already = self.translation_display_values(example["text"], example.get("translation", ""))
            for ref in refs:
                ref_hint_widgets[ref["id"]] = tuple(
                    self.example_hint_rows(
                        [{"kind": key, "text": value} for key, value in ref.get("hint", {}).items()],
                        already_shown=already,
                    )
                )

        built = _authoring_pages.build_ai_proposal_page(
            model,
            example_header_widgets=example_header_widgets,
            ref_hint_widgets=ref_hint_widgets,
            is_active_controls=lambda controls: _ai_rt.review_controls(self) is controls,
            on_usage=lambda: self.show_material_usage(proposal_id),
            on_candidate=lambda cid: self.show_ai_candidate((proposal_id, cid)),
            on_enroll=self.enroll_ai_item,
            on_more_examples=lambda cid: self.show_ai_form("examples", target_id=cid),
            on_view_target=self.open_ai_target,
            on_decide=lambda keep: self.decide_ai_proposal(keep, proposal_id=proposal_id),
            on_activate_refs=lambda rids: self.activate_ai_material_references(proposal_id, rids),
            on_back_inbox=self.show_ai_inbox,
        )
        _ai_rt.bind_proposal_page(self, proposal_id, built.review_controls)
        self.screen("ai_proposal", "确认新内容", *built.children,
                    **native_form_args("ai_proposal", built.children))

    def _ai_related_targets(self, proposal, retained):
        """Recover targets from durable references, including old proposals."""
        return _ai_rt.service(self).related_targets(proposal, retained)

    def open_ai_target(self, item_id):
        item = self._ai_target(item_id)
        if item:
            self.open_example_target(item)
        else:
            self.alert("该学习项暂不可用。")

    @page_view(detail=True, refresh=True)
    def show_ai_candidate(self, selection):
        """Inspect a staged lesson without retaining it or creating a card."""
        from .learning_questions import learning_order_translation_source
        from .learning_ui import KIND_LABELS
        from .structured_lesson_ui import teaching_block

        proposal_id, item_id = selection
        proposal = self.ai_material_store(read_only=True).get(proposal_id)
        item = next((row for row in (proposal or {}).get("items", []) if row["id"] == item_id), None)
        if item is None:
            self.alert("这条建议暂不可用。")
            return
        known_titles = (
            {row["id"]: row.get("title", row["id"]) for row in self.learning_items_available() + proposal["items"]}
            if item.get("depends_on")
            else {}
        )
        model = _display.build_candidate_page_model(
            proposal_id, item, known_titles=known_titles, kind_labels=KIND_LABELS
        )
        instruction = item["instruction"]
        example_widgets = (
            self.annotated_sentence(instruction["example"], size=18),
            self.natural_translation_label(instruction["example"], instruction["translation"], size=14),
            *self.order_translation_rows(
                instruction["example"], instruction["translation"], explicit=instruction.get("order_translation")
            ),
        )
        question_order_widgets = {}
        for section_idx, (kind, variants) in enumerate(item["question_templates"].items()):
            for index, question in enumerate(variants):
                reference = question.get("order_translation")
                source = learning_order_translation_source(dict(question, kind=kind)) if isinstance(reference, dict) else None
                if source:
                    question_order_widgets[(section_idx, index)] = tuple(
                        self.order_translation_rows(source, "", explicit=reference, show_source=True)
                    )
        children = _authoring_pages.build_ai_candidate_page(
            model,
            teaching_widget=teaching_block(u, item),
            example_widgets=example_widgets,
            question_order_widgets=question_order_widgets,
        )
        self.screen("ai_candidate", "待确认学习项", *children,
                    **native_form_args("ai_candidate", children))

    def decide_ai_proposal(self, keep, *, proposal_id=None):
        active_id = _ai_rt.proposal_id(self)
        if self.page != "ai_proposal" or proposal_id is not None and proposal_id != active_id:
            return
        selected = {
            kind: [identity for identity, control in controls.items() if control.value]
            for kind, controls in _ai_rt.review_controls(self).items()
        }
        if not any(selected.values()):
            self.alert("请先选择要处理的内容。")
            return
        try:
            material_store = self.ai_material_store(read_only=True)
            if keep:
                proposal = material_store.get(active_id)
                material_store = self.ai_material_store(reference_ids=self._ai_material_reference_ids(proposal))
            method = material_store.keep if keep else material_store.discard
            method(
                active_id,
                item_ids=selected["items"],
                example_ids=selected["examples"],
                reference_ids=selected["references"],
            )
        except ValueError as exc:
            self.alert(str(exc))
            return
        from . import example_runtime as _example_rt

        _example_rt.invalidate_cache(self)
        self._render_ai_proposal(active_id)

    def activate_ai_material_references(self, proposal_id, reference_ids):
        proposal = self.ai_material_store(read_only=True).get(proposal_id)
        if proposal is None:
            return
        try:
            self.ai_material_store(reference_ids=self._ai_material_reference_ids(proposal)).activate_references(
                proposal_id, reference_ids
            )
        except ValueError as exc:
            self.alert(str(exc))
            return
        from . import example_runtime as _example_rt

        _example_rt.invalidate_cache(self)
        self._render_ai_proposal(proposal_id)

    def enroll_ai_item(self, item_id):
        saved = _ai_rt.service(self).get_learning_item(item_id)
        if saved:
            self.show_learning_detail(saved)
            return
        readiness = self.ai_material_store(read_only=True).ready_for_learning(item_id)
        if not readiness["ready"]:
            self.alert("\n".join(readiness["missing"]))
            return
        item = next((row for row in self.learning_items_available() if row["id"] == item_id), None)
        if item:
            self.enroll_learning(item)

    @page_view()
    def show_ai_question_preview(self, widget=None, **kwargs):
        preview = _ai_rt.service(self).read_question_preview()
        if not preview:
            self.show_ai_form("questions")
            return
        _ai_rt.bind_question_preview(self, preview)
        model = _display.build_question_preview_model(preview)
        children = _practice_pages.build_ai_question_preview_page(
            model,
            on_accept=self.accept_ai_questions,
            on_discard=self.discard_ai_questions,
        )
        self.screen("ai_question_preview", "题目已准备好", *children)

    def accept_ai_questions(self, widget=None, **kwargs):
        svc = _ai_rt.service(self)
        preview = svc.read_question_preview()
        if not preview:
            return
        try:
            self.ai_practice_store().append(preview["questions"], self._ai_scope(), self.learning_preferences()["enabled"])
        except ValueError:
            self.alert("学习状态或题型已变化，请重新生成符合当前设置的题目。")
            return
        svc.write_question_preview(None)
        self.continue_ai_practice()

    def discard_ai_questions(self, widget=None, **kwargs):
        _ai_rt.service(self).write_question_preview(None)
        self.show_ai_center()

    @page_view(replace=True)
    def continue_ai_practice(self, widget=None, **kwargs):
        svc = _ai_rt.service(self)
        enabled, scope = self.learning_preferences()["enabled"], self._ai_scope()
        current = self.ai_practice_store().current(enabled, scope)
        if current is None:
            counts = self.ai_practice_store().counts(enabled, scope)
            done_model = _display.build_practice_done_model(counts)
            children = _practice_pages.build_ai_practice_done_page(
                done_model,
                on_generate_more=lambda _w: self.show_ai_form("questions"),
                on_leave=self.leave_ai_practice,
            )
            self.screen("ai_practice_done", "本次 AI 练习已保存", *children)
            return
        question = current["question"]
        if current.get("result"):
            _ai_rt.bind_practice_question(self, current=current)
            self.show_ai_feedback(current["result"])
            return

        prompt_block = build_prompt_block(self, question, svc.prompt_display_preferences(), size=20)
        answer_ctrl = None
        typed_controls = ()

        def active_input():
            return (self.page == "ai_question" and _ai_rt.current_question_id(self) == current["id"]
                    and answer_ctrl is not None and _ai_rt.answer_input(self) is answer_ctrl)

        def submit_input(widget=None):
            if active_input():
                self.submit_ai_answer(answer_ctrl.value, question_id=current["id"])

        if question.get("input_mode", "choice") != "choice":
            from .answer_input_ui import answer_controls

            answer_ctrl, typed_controls = answer_controls(
                u,
                question,
                current.get("draft", {}).get("answer", ""),
                self.save_ai_answer,
                active_input,
                system_japanese=svc.system_japanese_enabled(),
                on_submit=submit_input,
            )
        model = _display.build_question_page_model(
            current,
            has_prompt_audio=bool(prompt_audio_text(question)),
            choice_text_role=learning_text_role(question, "choice"),
        )
        qid = current["id"]
        built = _practice_pages.build_ai_question_page(
            model,
            prompt_block=prompt_block,
            typed_controls=typed_controls,
            on_reveal=lambda: self.reveal_ai_answer(question_id=qid),
            on_tutor=lambda: self.open_tutor_question(source="ai", question_id=qid),
            on_play_prompt=lambda: self.play_ai_prompt(question_id=qid),
            on_submit_choice=lambda answer: self.submit_ai_answer(answer, question_id=qid),
            on_submit_typed=submit_input,
        )
        _ai_rt.bind_practice_question(self, current=current, answer_input=answer_ctrl, question_status=built.status_label)
        self.screen("ai_question", "AI 练习", *built.children, answer_id=qid)
        if answer_ctrl is not None:
            u.focus_answer(answer_ctrl, active_input)
        if current.get("draft", {}).get("presented") is not True:
            self.ai_practice_store().save_draft(current["id"], {"presented": True})
            current.setdefault("draft", {})["presented"] = True

    def save_ai_answer(self, widget=None, **kwargs):
        """on_change: the same save_draft as before, at most 0.25 s later.

        Submit, show answer and every page change (app.flush_drafts) force it.
        """
        if self.page != "ai_question":
            return
        cur = _ai_rt.current(self)
        ans = _ai_rt.answer_input(self)
        row_id, value = cur["id"], {"answer": ans.value or ""}
        draft = _ai_rt.ensure_debouncer(self, "answer", lambda: AIUIMixin.flush_ai_answer_draft(self))
        if draft is None:
            return AIUIMixin._persist_ai_answer(self, row_id, value)
        draft.accept(row_id, value)

    def flush_ai_answer_draft(self):
        """Synchronously persist a pending typed AI answer; None if none pending."""
        draft = _ai_rt.peek_debouncer(self, "answer")
        pending = draft.flush_now() if draft is not None else None
        if pending is None:
            return None
        return AIUIMixin._persist_ai_answer(self, *pending)

    def _persist_ai_answer(self, row_id, value):
        from .diagnostic_events import record_error
        from .draft_debounce import persist_with_lock_notice

        current = _ai_rt.current(self) or {}
        status = _ai_rt.question_status(self) if self.page == "ai_question" and current.get("id") == row_id else None

        def busy():
            if status is not None:
                status.text = AI_DRAFT_BUSY_STATUS

        saved = persist_with_lock_notice(
            lambda: self.ai_practice_store().save_draft(row_id, value),
            record=lambda exc: record_error("ai_practice_draft", "save", exc),
            debouncer=_ai_rt.peek_debouncer(self, "answer"),
            key=row_id,
            value=deepcopy(value),
            notice=busy,
        )
        if saved is False:
            return False
        if status is not None and getattr(status, "text", None) == AI_DRAFT_BUSY_STATUS:
            status.text = ""
        return saved

    def flush_ai_drafts(self):
        """Forced flush of the AI answer and AI form drafts; False if one was not saved."""
        results = (AIUIMixin.flush_ai_answer_draft(self), AIUIMixin.flush_ai_form_draft(self))
        return False if any(result is False for result in results) else None

    def submit_ai_answer(self, answer, *, question_id=None, revealed=False):
        cur = _ai_rt.current(self)
        if self.page != "ai_question" or cur is None or question_id is not None and question_id != cur["id"]:
            return
        # The typed draft reaches storage before the answer is graded (as before).
        AIUIMixin.flush_ai_answer_draft(self)
        status = _ai_rt.question_status(self)
        if not str(answer or "").strip() and not revealed:
            status.text = "请先作答。"
            return
        try:
            result = self.ai_practice_store().submit(
                cur["id"],
                answer,
                self.learning_preferences()["enabled"],
                self._ai_scope(),
                revealed=revealed,
            )
        except ValueError:
            status.text = "当前题型或学习范围已变化，请返回 AI 中心继续。"
            return
        self.show_ai_feedback(result)

    def reveal_ai_answer(self, widget=None, *, question_id=None, **kwargs):
        cur = _ai_rt.current(self)
        self.submit_ai_answer(cur.get("draft", {}).get("answer", ""), question_id=question_id, revealed=True)

    def show_ai_feedback(self, result):
        from .ai_questions import order_translation_source
        from .answer_autoplay import autoplay_answer
        from .answer_result_ui import answer_furigana_block, distinct_explanation, shown_explanation, shown_text

        cur = _ai_rt.current(self)
        question = cur["question"]
        # Like every result page (design 11 section 7, rule 9): the Japanese shown after the answer carries
        # kana. A generated question has no reading entry, so only its target word and course words that the
        # course reads one way are marked; the comparisons below keep the plain strings.
        from .answer_playback import answer_playback
        playback = answer_playback(question, self._learning_answer_audio_text(question))
        audio_text = playback.manual
        answer_block = answer_furigana_block(
            self,
            question,
            result.get("answer", question["answer"]),
            size=20,
            flex=1,
            reserved_width=60 if audio_text else 0,
            text_role=learning_text_role(question, "answer"),
        )

        def play_answer(widget=None, **kwargs):
            active = _ai_rt.current(self)
            if self.page == "ai_feedback" and active is not None and active["question"] is question:
                self.speak_text(audio_text)

        answer_text = result.get("answer", question["answer"])
        entered_text = (
            shown_text(question, result["answered_text"])
            if result.get("answered_text") and not result.get("correct") and result["answered_text"] != answer_text
            else None
        )
        explanation = distinct_explanation(result.get("explanation"), answer_text)
        explanation_text = (
            shown_explanation(question, explanation)
            if explanation and explanation != str(answer_text).strip()
            else None
        )
        reference = question.get("order_translation")
        source = order_translation_source(question) if isinstance(reference, dict) else None
        order_widgets = (
            tuple(self.order_translation_rows(source, "", explicit=reference, show_source=True)) if source else ()
        )
        target = _ai_rt.service(self).get_learning_item(question["target_id"])
        qid = cur["id"]
        model = _display.build_feedback_page_model(
            qid,
            question,
            result,
            has_answer_audio=bool(audio_text),
            entered_answer_text=entered_text,
            answer_text_role=learning_text_role(question, "answer"),
            explanation_text=explanation_text,
            has_detail_target=bool(target),
        )
        children = _practice_pages.build_ai_feedback_page(
            model,
            answer_block=answer_block,
            order_translation_widgets=order_widgets,
            on_play_answer=play_answer,
            on_tutor=lambda: self.open_tutor_question(source="ai", question_id=qid, after_answer=True),
            on_detail=lambda: self.show_learning_detail(target),
            on_finish=lambda: self.finish_ai_question(question_id=qid),
        )
        self.screen("ai_feedback", "训练反馈", *children)
        autoplay_answer(self, playback.keyword, ("ai", qid))

    def finish_ai_question(self, widget=None, *, question_id=None, **kwargs):
        cur = _ai_rt.current(self)
        if self.page != "ai_feedback" or cur is None or question_id is not None and question_id != cur["id"]:
            return
        self.ai_practice_store().complete(cur["id"])
        self.continue_ai_practice()

    def play_ai_prompt(self, widget=None, *, question_id=None, **kwargs):
        cur = _ai_rt.current(self)
        if self.page != "ai_question" or cur is None or question_id is not None and question_id != cur["id"]:
            return
        text = prompt_audio_text(cur["question"])
        if not text:
            return
        self.speak_text(text)

    def leave_ai_practice(self, widget=None, **kwargs):
        _ai_rt.leave_ai_practice_home(self)

    def request_ai_practice_exit(self):
        if self.page in {"ai_practice_done", "retention_done", "retention_wait"}:
            AIUIMixin.leave_ai_practice(self)
            return True
        if _ai_rt.leave_confirmation_active(self):
            return True
        _ai_rt.set_leave_confirmation_active(self, True)
        token = self._page_token

        async def confirm():
            try:
                confirmed = await self.main_window.dialog(_practice_pages.make_exit_confirm_dialog())
                if confirmed and self._page_token == token:
                    AIUIMixin.leave_ai_practice(self)
            finally:
                _ai_rt.set_leave_confirmation_active(self, False)

        self.loop.create_task(confirm())
        return True
