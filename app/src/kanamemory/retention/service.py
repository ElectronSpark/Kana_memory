"""Headless retention check and diagnostic application service (design 13, S7.1).

Owns store queries, candidate selection, scope preparation, prompt context and
display-model assembly without importing Toga, ui_components or app.
"""
from __future__ import annotations

from .. import course_planning
from ..answer_input import available as answer_input_available
from ..answer_input import system_japanese_enabled
from ..learning_content import get_learning_item
from ..learning_practice_policy import not_relaxed, practice_candidates, practice_metadata_view, question_scaffold
from ..learning_questions import build_learning_question, reorder_cue
from ..material_eligibility import pretest_targets
from ..pitch_practice import answer_label as pitch_answer_label
from ..pitch_practice import is_pitch_question
from ..retention_ai import DiagnosticAIStore
from ..retention_check import RetentionCheckStore
from ..retention_schedule import ACTIVITY, dismiss, visit
from ..retention_scope_form import ScopeFormStore
from ..retention_session import BUDGETS, DiagnosticStore, read_active_diagnostic
from .display import (
    build_center_model,
    build_check_done_model,
    build_check_result_model,
    build_diagnostic_result_model,
    build_diagnostic_summary_model,
    format_budget_line,
    sample_scope_recommendations,
)
from .model import (
    CheckDoneModel,
    CheckResultModel,
    DiagnosticResultModel,
    DiagnosticSummaryModel,
    RetentionCenterModel,
)


def diagnostic_response_cue(question):
    """Whether a fixed initial block or a documented text cue was part of this task."""
    mode = question.get("input_mode", question.get("response"))
    if mode == "reorder":
        return bool(reorder_cue(question))
    if mode in ("text", "typing", "free_text") and practice_metadata_view(question):
        return question_scaffold(question) != "retrieval"
    return None


class RetentionService:
    """Headless coordinator over RetentionCheckStore, DiagnosticStore & ScopeFormStore."""

    def __init__(
        self,
        store,
        learning_store=None,
        *,
        repo=None,
        examples=None,
        examples_factory=None,
        material_study_factory=None,
        checks_factory=None,
        diagnostics_factory=None,
        diagnostic_ai_factory=None,
        scope_forms_factory=None,
    ):
        self.store = store
        self.learning_store = learning_store
        self.repo = repo
        self._examples = examples
        self._examples_factory = examples_factory
        self._material_study_factory = material_study_factory
        self._checks_factory = checks_factory
        self._diagnostics_factory = diagnostics_factory
        self._diagnostic_ai_factory = diagnostic_ai_factory
        self._scope_forms_factory = scope_forms_factory

    @property
    def examples(self):
        if self._examples is not None:
            return self._examples
        return self._examples_factory() if self._examples_factory is not None else None

    def checks(self) -> RetentionCheckStore:
        return self._checks_factory() if self._checks_factory is not None else RetentionCheckStore(self.store)

    def diagnostics(self) -> DiagnosticStore:
        if self._diagnostics_factory is not None:
            return self._diagnostics_factory()
        return DiagnosticStore(self.store, self.learning_store, repo=self.repo, examples=self.examples)

    def diagnostic_ai(self) -> DiagnosticAIStore:
        return self._diagnostic_ai_factory() if self._diagnostic_ai_factory is not None else DiagnosticAIStore(self.diagnostics())

    def scope_forms(self) -> ScopeFormStore:
        return self._scope_forms_factory() if self._scope_forms_factory is not None else ScopeFormStore(self.store)

    def has_active_diagnostic(self) -> bool:
        return isinstance(self.store.get_setting("retention_active_v2", None), str)

    def dismiss_reentry(self) -> None:
        dismiss(self.store)

    def record_visit(self) -> None:
        visit(self.store)

    def load_center(self) -> RetentionCenterModel:
        active_diag = self.diagnostics().active()
        active_check = self.checks().active()
        if active_diag or active_check:
            return build_center_model(
                active_diagnostic=active_diag,
                active_check=active_check,
                activity=None,
                latest_finished_diagnostic=None,
                latest_completed_check=None,
                saved_ai_plan=None,
                recent_forms=[],
            )
        return build_center_model(
            active_diagnostic=None,
            active_check=None,
            activity=self.store.get_setting(ACTIVITY, {}),
            latest_finished_diagnostic=self.diagnostics().latest_finished(),
            latest_completed_check=self.checks().latest_completed(),
            saved_ai_plan=self.diagnostic_ai().latest(),
            recent_forms=self.scope_forms().recent(),
        )

    def home_check_shortcuts(self):
        checks = []
        for kind, current in (("diagnostic", read_active_diagnostic(self.store)), ("check", self.checks().active())):
            if current is not None:
                remaining = sum(not item["completed"] for item in current["entries"])
                checks.append((kind, current["id"], remaining))
        return tuple(checks)

    def pick_check_targets(self, family: str, enabled_kinds, available_items) -> list[str]:
        known = self.store.queries.instruction_ready_ids()
        system_japanese = system_japanese_enabled(self.store)
        availability = self.learning_store.availability()
        enrolled = {item["id"] for item in self.learning_store.list_items()}
        recent = self.checks().recent_targets()
        from ..question_delta import disabled_slots, for_store
        overrides = for_store(self.store)
        targets: list[str] = []
        for item in available_items:
            if (
                item["family"] != family
                or item.get("domain") == "pronunciation"
                or item["id"] in enrolled
                or item["id"] in recent
            ):
                continue
            local = get_learning_item(item["id"])
            if local is None:
                continue
            # A check never takes the relaxed tier (design 11 section 5, D4).
            for candidate in practice_candidates(
                local,
                enabled_kinds,
                known_background_ids=known,
                system_japanese=system_japanese,
                availability=availability,
                admit=not_relaxed, disabled_slots=disabled_slots(self.learning_store, local, index=overrides),
            ):
                q = build_learning_question(local, candidate["kind"], variant=candidate["variant"])
                if q.get("input_mode", "choice") in ("choice", "text", "typing", "free_text") and not q.get(
                    "audio_text"
                ):
                    targets.append(item["id"])
                    break
            if len(targets) == 3:
                break
        return targets

    def load_check_done(self, episode_value: dict) -> CheckDoneModel:
        titles: dict[str, str] = {}
        for row in episode_value["entries"]:
            cid = row["question"]["target_id"]
            if cid not in titles:
                item = get_learning_item(cid)
                if item:
                    titles[cid] = item["title"]
        return build_check_done_model(episode_value["entries"], titles)

    def prompt_context(self) -> tuple[set[str], dict, bool]:
        known = course_planning.known_ids(self.store.queries)
        prefs = self.store.get_setting("prompt_display_v1", {})
        sys_ja = system_japanese_enabled(self.store)
        return known, prefs, sys_ja

    def input_available(self, question: dict, *, system_japanese: bool | None = None) -> bool:
        sys_ja = system_japanese_enabled(self.store) if system_japanese is None else system_japanese
        return answer_input_available(question, system_japanese=sys_ja)

    def build_check_result(
        self,
        question: dict,
        result: dict,
        *,
        audio_text: str,
        answer_text_role: str | None,
        prompt_text_role: str | None,
    ) -> CheckResultModel:
        return build_check_result_model(
            question,
            result,
            audio_text=audio_text,
            answer_text_role=answer_text_role,
            prompt_text_role=prompt_text_role,
        )

    def diagnostic_scope_items(self) -> list[dict]:
        # 08 section 8.2: content of a disabled/missing library is outside the scope.
        rows = self.store.queries.diagnostic_scope_rows(exclude=self.learning_store.availability().unavailable_ids)
        return [dict(row) for row in rows]

    def prepare_diagnostic_scope(
        self,
        *,
        scope_ids=None,
        intent: str = "active",
        message: str = "",
        form_id: str | None = None,
    ) -> dict:
        active = self.diagnostics().active()
        if active:
            return {"kind": "continue_episode", "episode_id": active["id"]}
        saved = self.scope_forms().get(form_id) if form_id else None
        if saved is None and scope_ids is None and not message and intent == "active":
            saved = next((v for v in self.scope_forms().recent() if v["intent"] == intent), None)
        if saved and saved["episode_id"]:
            return {"kind": "continue_episode", "episode_id": saved["episode_id"]}
        if saved:
            scope_ids, intent, message = saved["restriction"], saved["intent"], saved["message"]
        items = self.diagnostic_scope_items()
        if scope_ids is not None:
            items = [x for x in items if x["content_id"] in scope_ids]
        recommended = sample_scope_recommendations(items)
        saved = saved or self.scope_forms().create(
            restriction=scope_ids,
            intent=intent,
            selected=recommended[:6],
            message=message,
        )
        return {
            "kind": "show_scope",
            "items": items,
            "recommended": recommended,
            "intent": intent,
            "message": message,
            "saved": saved,
        }

    def budget_line(self, episode_value: dict) -> str:
        _, cap, limit_ms = BUDGETS[episode_value["budget"]]
        return format_budget_line(
            episode_value["entries"],
            cap=cap,
            limit_ms=limit_ms,
            used_ms=episode_value["used_ms"],
            purpose=episode_value["purpose"],
        )

    def diagnostic_answer_audio_text(self, episode_value: dict, question: dict, fallback_text: str) -> str:
        if episode_value.get("material_id") and question.get("family") == "word":
            item = next(
                (
                    entry
                    for entry in pretest_targets(
                        self.store,
                        episode_value["material_id"],
                        repo=self.repo,
                        examples=self.examples,
                    )
                    if entry["id"] == question["target_id"] and entry["revision"] == question["revision"]
                ),
                None,
            )
            return item.get("reading", "") if item else ""
        return fallback_text

    def build_diagnostic_result(
        self,
        episode_value: dict,
        row: dict,
        *,
        fallback_audio_text: str,
        answer_text_role: str | None,
        prompt_text_role: str | None,
    ) -> DiagnosticResultModel:
        q = row["question"]
        result = row["result"]
        audio_text = self.diagnostic_answer_audio_text(episode_value, q, fallback_audio_text)
        pitch = is_pitch_question(q)
        pitch_entered = pitch_answer_label(q, result["answered_text"]) if pitch and result.get("answered_text") else None
        return build_diagnostic_result_model(
            episode_value,
            row,
            audio_text=audio_text,
            is_pitch=pitch,
            pitch_entered_label=pitch_entered,
            answer_text_role=answer_text_role,
            prompt_text_role=prompt_text_role,
        )

    def load_diagnostic_summary(self, episode_value: dict) -> DiagnosticSummaryModel:
        titles = {r["content_id"]: r["title"] for r in self.diagnostic_scope_items()}
        material = None
        has_material_teaching = False
        if episode_value["intent"] == "material" and self._material_study_factory is not None:
            mstudy = self._material_study_factory()
            material = mstudy.for_diagnostic(episode_value["id"])
            if material:
                titles.update({row["item"]["id"]: row["item"]["title"] for row in material.get("lessons", [])})
                titles.update(
                    {
                        item["id"]: item["title"]
                        for item in pretest_targets(
                            self.store,
                            material["id"],
                            repo=self.repo,
                            examples=self.examples,
                        )
                    }
                )
                has_material_teaching = bool(mstudy.teaching_targets(material["id"]))
        for cid in episode_value["scope_ids"]:
            if cid not in titles:
                item = get_learning_item(cid)
                if item:
                    titles[cid] = item["title"]
        return build_diagnostic_summary_model(
            episode_value,
            titles,
            material_id=material["id"] if material else None,
            has_material_teaching=has_material_teaching,
            cue_for=diagnostic_response_cue,
        )
