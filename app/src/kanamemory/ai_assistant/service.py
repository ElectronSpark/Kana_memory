"""Headless application service for AI assistant authoring, workflow, and practice (Design 13 S7.5b).

Owns every read/write of ``store`` and ``learning_store`` for ``ai_ui.py``.
Imports neither Toga, ``ui_components``, nor ``app``.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from hashlib import sha256
import json
from typing import Any
from uuid import uuid4

from ..ai_ui_state import AI_FORM_SETTING, AI_PREVIEW_SETTING, MAX_FORM_DRAFTS, validate_ai_form_value
from ..diagnostic_events import record_error
from ..draft_debounce import persist_with_lock_notice
from .display import rank_analyze_catalog


class AIAssistantAppService:
    """Coordinates store, learning_store, and workflow repositories without UI."""

    def __init__(self, store: Any, learning_store: Any = None) -> None:
        self._store = store
        self._learning_store = learning_store

    # --- Repository factories -------------------------------------------------------------------

    def material_workflow(self):
        from ..material_workflow import MaterialWorkflowStore

        svc = MaterialWorkflowStore(self._store)
        svc.recover_interrupted()
        return svc

    def material_verification(self):
        from ..material_verification import MaterialVerificationStore

        return MaterialVerificationStore(self._store)

    def material_revision(self):
        from ..material_revision import MaterialRevisionStore

        return MaterialRevisionStore(self._store)

    def ai_material_store(
        self,
        *,
        reference_ids: Sequence[str] | set[str] = (),
        read_only: bool = False,
        targets_available: Sequence[dict[str, Any]] | None = None,
        example_store: Any = None,
    ):
        from ..ai_materials import AIMaterialStore

        if read_only:
            return AIMaterialStore(self._store)
        return AIMaterialStore(self._store, targets_available, example_store)

    def ai_practice_store(self):
        from ..ai_practice_store import AIPracticeStore

        return AIPracticeStore(self._store)

    # --- Budget & review helpers ----------------------------------------------------------------

    def authorize_budget(self, job_id: str, token: str, provider: Any) -> Any:
        from ..material_budget import authorize

        return authorize(self._store, job_id, token, provider)

    def settle_budget(self, job_id: str, token: str, usage: Mapping[str, Any]) -> Any:
        from ..material_budget import settle

        return settle(self._store, job_id, token, usage)

    def refresh_unsent_review(self, identity: str) -> Any:
        from ..material_reference import refresh_unsent_review

        return refresh_unsent_review(self._store, identity)

    # --- Material usage & source copies ---------------------------------------------------------

    def read_usage_state(self) -> dict[str, Any]:
        from ..material_usage import read

        return read(self._store)

    def change_material_usage(
        self,
        proposal_id: str,
        selection: dict[str, Any],
        *,
        enabled: bool,
        request_id: str,
        expected_generation: int,
        expected_usage_sha256: str,
    ) -> Any:
        from ..material_usage import MaterialUsageStore

        return MaterialUsageStore(self._store).change(
            proposal_id,
            selection,
            enabled=enabled,
            request_id=request_id,
            expected_generation=expected_generation,
            expected_usage_sha256=expected_usage_sha256,
        )

    def material_source_store(self):
        from ..material_source_resolution import MaterialSourceStore

        return MaterialSourceStore(self._store)

    # --- Learning scope & targets ---------------------------------------------------------------

    def build_scope(
        self,
        enabled_kinds: Sequence[str],
        *,
        request: bool = False,
        scope_contents: Any = None,
    ) -> dict[str, Any]:
        from ..ai_questions import build_learning_scope

        extra = {} if scope_contents is None else {"scope_contents": scope_contents}
        return build_learning_scope(
            self._learning_store,
            enabled_kinds,
            limit=24 if request else None,
            **extra,
        )

    def get_learning_item(self, item_id: str) -> dict[str, Any] | None:
        if not item_id or self._learning_store is None:
            return None
        return self._learning_store.get_item(item_id)

    def load_target(
        self,
        item_id: str | None,
        *,
        fallback_items: Callable[[set[str]], Sequence[dict[str, Any]]],
    ) -> dict[str, Any] | None:
        if not item_id:
            return None
        saved = self._learning_store.get_item(item_id)
        if saved:
            # Keep the taught content version, without copying dates, checkpoints
            # or scheduler units into an example-generation request.
            for key in (
                "stage",
                "introduction_id",
                "checkpoint",
                "exposure_group",
                "introduced_at_utc",
                "retrieval_at_utc",
                "units",
            ):
                saved.pop(key, None)
            return saved
        return next((item for item in fallback_items({item_id}) if item["id"] == item_id), None)

    def enrolled_item_ids(self) -> set[str]:
        return {item["id"] for item in self._learning_store.list_items()}

    def can_teach_retained(self, retained: Mapping[str, Any]) -> bool:
        from ..assessment_policy import teaching_allowed

        return bool(teaching_allowed(retained, store=self._store))

    # --- Form drafts, shared inputs & generation requests ---------------------------------------

    def read_form_setting_raw(self) -> dict[str, Any]:
        raw = self._store.get_setting(AI_FORM_SETTING, {})
        return dict(raw) if isinstance(raw, dict) else {}

    def focused_question_scope(self, enabled, context):
        from ..ai_questions import build_learning_scope, focused_scope
        from ..ai_ui_state import focused_form_key

        identity, ability, revision = (context[name] for name in ("target_id", "ability", "revision"))
        if context["key"] != focused_form_key(identity, ability, revision):
            raise ValueError("本题加练目标已变化，请重新打开。")
        scope = build_learning_scope(self._learning_store, enabled, target_ids=[identity], limit=24)
        result = focused_scope(scope, identity, ability, revision)
        if self._learning_store.prerequisite_status(identity)["blocked"]:
            raise ValueError("请先完成本项的前置课程。")
        return result

    def last_form_target(self) -> dict[str, Any] | None:
        value = validate_ai_form_value(self._store.get_setting(AI_FORM_SETTING, {})) or {}
        return value.get("last")

    def has_unfinished_input(self) -> bool:
        try:
            value = validate_ai_form_value(self._store.get_setting(AI_FORM_SETTING, {})) or {}
        except ValueError:
            return False
        saved = value.get("drafts", {}).get(value.get("last", {}).get("key"), {})
        return bool(
            saved
            and not saved.get("request_finished")
            and (saved.get("source_text", "").strip() or saved.get("topic", "").strip() or saved.get("request_id"))
        )

    def open_shared_draft(self, input_id: str) -> str:
        from ..material_share import MaterialShareStore, draft_key

        MaterialShareStore(self._store).open_draft(input_id)
        return draft_key(input_id)

    def persist_form_draft(
        self,
        context: Mapping[str, Any],
        entered: Mapping[str, str],
        *,
        debouncer: Any,
        on_notice: Callable[[str], None],
        busy_status: str,
    ) -> bool | None:
        raw = self.read_form_setting_raw()
        drafts = dict(raw.get("drafts", {}))
        if context["key"] not in drafts and len(drafts) >= MAX_FORM_DRAFTS:
            completed = next((key for key, draft in drafts.items()
                              if key.startswith("questions:focus/") and draft.get("request_finished")), None)
            if completed is None:
                on_notice("输入草稿已满，请先处理或舍弃已有分享草稿。")
                return False
            del drafts[completed]
        if context.get("input_id"):
            from ..material_share import MaterialShareStore

            shared = MaterialShareStore(self._store).get(context["input_id"])
            if shared is None or shared["status"] == "discarded":
                on_notice("这份草稿已舍弃。")
                return False
        saved = dict(drafts.pop(context["key"], {}))
        values = {key: value[: 4000 if key == "source_text" else 200] for key, value in entered.items()}
        if "source_text" in entered and len(entered["source_text"]) > 4000:
            on_notice("原文超过 4000 字，尚未保存；请先分段。")
            return False
        if any(saved.get(key) != value for key, value in values.items()):
            for key in ("request_id", "request_fingerprint", "request_finished"):
                saved.pop(key, None)
        saved.update(values)
        drafts[context["key"]] = saved
        if (
            persist_with_lock_notice(
                lambda: self._store.set_setting(AI_FORM_SETTING, {"last": deepcopy(dict(context)), "drafts": drafts}),
                record=lambda exc: record_error("ai_form_draft", "save", exc),
                debouncer=debouncer,
                key=context["key"],
                value=(deepcopy(dict(context)), dict(entered)),
                notice=lambda: on_notice(busy_status),
            )
            is False
        ):
            return False
        return True

    def build_generation_request(
        self,
        context: Mapping[str, Any],
        *,
        count_raw: str,
        source_raw: str,
        topic_raw: str,
        target: dict[str, Any] | None,
        scope: dict[str, Any] | None,
        analyze_items: Callable[[str], list[dict[str, Any]]],
        save_form: Callable[[], Any],
        workflow_for_request: Callable[[str], dict[str, Any] | None],
    ) -> dict[str, Any]:
        value = str(count_raw or "").strip()
        limit = 8 if context["mode"] == "analyze" else 10
        if not value.isdecimal() or not 1 <= int(value) <= limit:
            raise ValueError(f"数量请输入 1—{limit}。")
        source = str(source_raw or "")
        if context["mode"] == "analyze" and (not source.strip() or len(source) > 4000):
            raise ValueError("请提供 1—4000 字的日文。")
        selection = None
        if context["mode"] == "analyze":
            from ..material_input import current_selection, selected_text

            selection = current_selection(self._store, source, draft_key=context["key"])
            source = selected_text(selection)
        topic = str(topic_raw or "").strip()
        if len(topic) > 200:
            raise ValueError("侧重点请控制在 200 字以内。")
        items = analyze_items(source) if context["mode"] == "analyze" else []
        if context["mode"] == "examples" and target is None:
            raise ValueError("该学习项暂不可用，请重新选择。")
        if scope is not None and not scope["targets"]:
            raise ValueError("还没有符合当前题型的独立作答记录，请先完成一些本地学习。")
        if context["mode"] == "questions" and self._store.get_setting(AI_PREVIEW_SETTING, None):
            raise ValueError("上次生成的题目尚待确认，请先从 AI 中心继续或舍弃。")
        request: dict[str, Any] = {
            "mode": context["mode"],
            "count": int(value),
            "topic": topic,
            "source_text": source,
            "target": deepcopy(target),
            "scope": scope,
        }
        if context["mode"] == "analyze":
            request["catalog"] = rank_analyze_catalog(items, source, self.enrolled_item_ids())
        if save_form() is False:
            raise ValueError("输入草稿尚未保存，请处理提示后重试。")
        raw = self._store.get_setting(AI_FORM_SETTING, {})
        saved = raw["drafts"][context["key"]]
        fingerprint = sha256(
            json.dumps({"request": request, "source_selection": selection}, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        old_job = (
            workflow_for_request(saved["request_id"])
            if context["mode"] != "questions" and saved.get("request_id")
            else None
        )
        if (
            saved.get("request_fingerprint") != fingerprint
            or saved.get("request_finished")
            or old_job
            and old_job["status"] in {"failed", "cancelled", "transport_unknown"}
        ):
            saved["request_id"] = uuid4().hex
        saved.update(request_fingerprint=fingerprint, request_finished=False)
        request["request_id"] = saved["request_id"]
        self._store.set_setting(AI_FORM_SETTING, raw)
        return request

    def mark_form_request_finished(self, request_id: str) -> None:
        raw = self._store.get_setting(AI_FORM_SETTING, {})
        for saved in raw.get("drafts", {}).values():
            if saved.get("request_id") == request_id:
                saved["request_finished"] = True
        self._store.set_setting(AI_FORM_SETTING, raw)

    def find_staged_proposal_for_request(self, request_id: str) -> dict[str, Any] | None:
        from ..ai_materials import AIMaterialStore

        return next(
            (row for row in AIMaterialStore(self._store).list_proposals() if row["request_id"] == request_id),
            None,
        )

    def begin_material_job(
        self,
        workflow: Any,
        request: dict[str, Any],
        context: Mapping[str, Any],
        raw_source_text: str,
        *,
        budget_context: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        from ..material_input import current_selection, input_kind

        selection = (
            current_selection(self._store, raw_source_text, draft_key=context["key"])
            if request["mode"] == "analyze"
            else None
        )
        kind = input_kind(self._store, selection["text"]) if selection else "target"
        if selection and context.get("input_id"):
            from ..material_share import MaterialShareStore

            shared = MaterialShareStore(self._store).get(context["input_id"])
            if shared and shared["text"] == selection["text"]:
                kind = "share"
        job = workflow.create(request, source_selection=selection, input_kind=kind)
        attempt = workflow.begin(job["id"], budget_context=budget_context)
        return job, attempt

    # --- Preview, related targets & practice preferences ----------------------------------------

    def read_question_preview(self) -> dict[str, Any] | None:
        return self._store.get_setting(AI_PREVIEW_SETTING, None)

    def write_question_preview(self, value: dict[str, Any] | None) -> None:
        self._store.set_setting(AI_PREVIEW_SETTING, value)

    def prompt_display_preferences(self) -> dict[str, Any]:
        from ..question_support import clean_prompt_preferences

        return clean_prompt_preferences(self._store.get_setting("prompt_display_v1", {}))

    def system_japanese_enabled(self) -> bool:
        from ..answer_input import system_japanese_enabled

        return bool(system_japanese_enabled(self._store))

    def related_targets(self, proposal: Mapping[str, Any], retained: Mapping[str, Any]) -> list[str]:
        """Recover targets from durable references, including old proposals."""
        shown = {item["id"] for item in proposal["items"]}
        referenced = list(dict.fromkeys(ref["target_id"] for ref in proposal["example_pack"]["references"]))
        requested = set()
        raw = self._store.get_setting(AI_FORM_SETTING, {})
        for key, draft in (raw.get("drafts", {}) if isinstance(raw, dict) else {}).items():
            if key.startswith("examples:") and draft.get("request_id") == proposal["request_id"]:
                requested.add(key.split(":", 1)[1])
        return [
            identity
            for identity in referenced
            if identity not in shown and (identity in retained or identity in requested or len(referenced) == 1)
        ]
