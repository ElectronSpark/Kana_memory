"""Application service for learning settings, kana intro, and library views."""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import nullcontext
from copy import deepcopy
from typing import Any

from .. import assessment_policy
from .. import learning_dependencies
from .. import practice_round
from ..ai_materials import AIMaterialStore
from ..answer_input import SETTING as ANSWER_INPUT_SETTING, system_japanese_enabled
from ..content_library_rules import CORE_LIBRARY_ID
from ..content_library_service import library_titles
from ..kana_diagrams import kana_diagram
from ..kana_learning_intro import (
    finish_introduction,
    initial_familiarity,
    intro_content,
    select_initial_familiarity,
)
from ..kana_reading_rules import dependencies_for_kana
from ..kana_rule_evidence import teaching_overlay
from ..learning_questions import (
    PREFERENCE_VERSION,
    PRONUNCIATION_KINDS,
    SENTENCE_READING_KIND,
    SOUND_PREFERENCE_VERSION,
    stored_enabled_kinds,
)
from ..personal_content_versions import resolve as personal_version, teaching_source
from ..question_support import clean_prompt_preferences, lesson_title_role
from . import display as _display
from .model import LEARNING_PREFS, PROMPT_PREFS, LearningLibraryPageModel


class LearningViewService:
    """Application-layer operations over StudyStore/LearningStore for learning views."""

    def __init__(self, store: Any, learning_store: Any, *, repo: Any = None):
        self._store = store
        self._learning_store = learning_store
        self._repo = repo

    def ensure_kana_intro_checkpoint(self, session: Any, question: Any, assisted: Iterable[int]) -> None:
        """Persist a just-created queue before teaching can return from show_question."""
        sid, index = session.session_id, session.question_index
        pending = self._store.load_session_progress()
        if pending is not None:
            if (
                pending["session_id"] != sid
                or pending["question_index"] != index
                or pending["questions"][index] != question
            ):
                raise ValueError("The introduction no longer belongs to the active question")
            return
        questions = self._store.get_session_questions(sid)
        if (
            index != 0
            or session.session_right != 0
            or not questions
            or questions[0] != question
            or self._store.session_lane(sid) != self._store.practice_lane
        ):
            raise ValueError("The introduction does not match a newly started queue")
        self._store.save_session_progress(sid, index, session.session_right, assisted, {})
        pending = self._store.load_session_progress()
        if pending is None or pending["session_id"] != sid or pending["question_index"] != index:
            raise ValueError("The introduction no longer belongs to the active question")

    def kana_intro_context(self, question: Any) -> tuple[dict[str, Any], dict[str, Any] | None, Any, list[Any]]:
        data = intro_content(self._repo, question)
        familiarity = initial_familiarity(self._store, question)
        if familiarity is None:
            return data, None, None, []
        kana_entry = self._repo.get_kana(data["content_id"])
        diagram = kana_diagram(kana_entry, data["script"]) if familiarity["level"] != "some" else None
        rule_deps = dependencies_for_kana(kana_entry)
        return data, familiarity, diagram, rule_deps

    def select_kana_familiarity(
        self,
        session_id: str,
        question_index: int,
        question: Any,
        level: str,
        *,
        fair_new: bool,
    ) -> None:
        select_initial_familiarity(self._store, session_id, question_index, question, level, fair_new=fair_new)

    def finish_kana_intro(
        self,
        session_id: str,
        question_index: int,
        question: Any,
        *,
        fair_new: bool,
    ) -> None:
        finish_introduction(self._store, session_id, question_index, question, fair_new=fair_new)

    def practice_lane(self) -> str:
        return getattr(self._store, "practice_lane", "main")

    def saved_learning_kinds(self, kind_labels: Mapping[str, str]) -> list[str]:
        enabled = stored_enabled_kinds(self._store.get_setting(LEARNING_PREFS, {}))
        if not isinstance(enabled, list):
            return []
        return [k for k in kind_labels if k in enabled]

    def set_learning_kinds(self, enabled: Sequence[str]) -> None:
        self._store.set_setting(
            LEARNING_PREFS,
            {"enabled": [kind for kind in enabled if kind != SENTENCE_READING_KIND],
             SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION},
        )
        practice_round.interrupt_operations(self._store)

    def system_japanese(self) -> bool:
        return bool(system_japanese_enabled(self._store))

    def set_system_japanese(self, enabled: bool) -> None:
        self._store.set_setting(ANSWER_INPUT_SETTING, {"system_japanese": enabled is True})
        practice_round.interrupt_operations(self._store)

    def spelling_mode(self) -> str:
        from ..spelling_input import default_mode
        return default_mode(self._store)

    def set_spelling_mode(self, mode: str) -> None:
        from ..spelling_input import MODES, SETTING
        if mode in MODES and self._store.get_setting(SETTING, None) != mode:
            self._store.set_setting(SETTING, mode)

    def non_typing_only(self) -> bool:
        from ..answer_input import course_non_typing
        return course_non_typing(self._store)

    def set_non_typing_only(self, enabled: bool) -> None:
        from ..answer_input import COURSE_NON_TYPING
        if type(enabled) is bool and enabled != self.non_typing_only():
            self._store.set_setting(COURSE_NON_TYPING, enabled)
            practice_round.interrupt_operations(self._store)

    def group_course_operations(self) -> bool:
        from ..course_operation_group import enabled
        return enabled(self._store)

    def operation_counts(self):
        sample = practice_round.operation_sample(self._store)
        return dict(sample.counts) if sample else {}

    def saved_operation_baseline(self):
        from ..course_operation_group import BASELINE
        return self._store.get_setting(BASELINE)

    def operation_baseline(self):
        from ..course_operation_group import BASELINE, operation_totals, validate_baseline
        sample = practice_round.operation_sample(self._store)
        candidate = operation_totals(sample, grouped=False)
        trial = operation_totals(sample, grouped=True)
        saved = self._store.get_setting(BASELINE)
        validate_baseline(saved)
        extras = {grouped: self.operation_details(grouped) for grouped in (False, True)}

        def update(keep, *, include_trial=False, save_timing=False, save_exit=False):
            nonlocal saved
            if saved != self._store.get_setting(BASELINE):
                return False
            if keep and (sample is not practice_round.operation_sample(self._store)
                         or candidate != operation_totals(sample, grouped=False)
                         or trial != operation_totals(sample, grouped=True)):
                return False
            details = extras[include_trial]
            current = self.operation_details(include_trial)
            if keep and ((save_timing and details[0] != current[0]) or (save_exit and details[1] != current[1])):
                return False
            metadata = {}
            if save_timing and details[0]:
                metadata["timing"] = list(details[0])
            if save_exit and details[1] and details[1][1]:
                metadata["exit_reason"] = details[1][1]
            if include_trial:
                if not keep or not saved or not trial or "trial" in saved:
                    return False
                value = dict(saved, trial={**trial, **metadata})
            elif keep:
                if not candidate or saved:
                    return False
                value = {**candidate, **metadata}
            else:
                value = None
            validate_baseline(value)
            try:
                self._store.set_setting(BASELINE, value)
            except Exception as exc:
                from ..draft_debounce import is_database_locked
                if not is_database_locked(exc):
                    raise
                return False
            saved = value
            return True

        return saved, candidate, trial, update

    def operation_details(self, grouped):
        sample = practice_round.operation_sample(self._store)
        return sample.timing.get(grouped) if sample else None, practice_round.operation_exit(self._store, grouped)

    def operation_responses(self):
        sample = practice_round.operation_sample(self._store)
        return dict(sample.responses) if sample else {}

    def operation_instructions(self):
        sample = practice_round.operation_sample(self._store)
        return dict(sample.instructions) if sample else {}

    def operation_input_checks(self):
        sample = practice_round.operation_sample(self._store)
        return dict(sample.input_checks) if sample else {}

    def operation_experiences(self):
        sample = practice_round.operation_sample(self._store)
        return dict(sample.experiences) if sample else {}

    def operation_recognition(self):
        sample = practice_round.operation_sample(self._store)
        return dict(sample.recognition) if sample else {}

    def operation_waits(self):
        sample = practice_round.operation_sample(self._store)
        return sample.wait_summary() if sample else None

    def operation_difficulties(self):
        from ..course_operation_group import OPERATION_LABELS
        sample = practice_round.operation_sample(self._store)
        if not sample:
            return {}
        return {(trial, OPERATION_LABELS[before], OPERATION_LABELS[after], tag): count
                for (trial, before, after, tag), count in sample.difficulties.items()}

    def last_exit(self):
        return practice_round.last_exit(self._store)

    def set_exit_reason(self, token, reason):
        return practice_round.set_exit_reason(self._store, token, reason)

    def set_group_course_operations(self, enabled: bool) -> None:
        from ..course_operation_group import SETTING
        if type(enabled) is bool and enabled != self.group_course_operations():
            self._store.set_setting(SETTING, enabled)
            # Changing the preference ends the streak, not the unfinished answer.
            practice_round.interrupt_operations(self._store, keep_pending=True)

    def listen_read_enabled(self) -> bool:
        from ..bridge_dispatch import mode
        return mode(self._store) == "limited"

    def set_listen_read(self, enabled: bool) -> None:
        from ..bridge_dispatch import SETTING
        self._store.set_setting(SETTING, "limited" if enabled else "off")
        practice_round.interrupt_operations(self._store)

    def grammar_first(self) -> bool:
        from ..arrangement.services.preferences import ArrangementPreferences
        return ArrangementPreferences(self._store).grammar_first()

    def set_grammar_first(self, enabled: bool) -> None:
        from ..arrangement.services.preferences import ArrangementPreferences
        ArrangementPreferences(self._store).set_grammar_first(enabled)

    def word_intake_mode(self) -> str:
        from ..adaptive_word_intake import setting
        return setting(self._store)

    def current_intake_override(self):
        return practice_round.current_intake_override(self._store)

    def set_short_intake(self, expected, enabled):
        return practice_round.set_short_intake(self._store, expected, enabled)

    def set_word_intake_mode(self, mode: str) -> None:
        from ..adaptive_word_intake import CAPACITIES, OFF, SETTING
        self._store.set_setting(SETTING, mode if mode in CAPACITIES else OFF)
        practice_round.interrupt_operations(self._store)

    def learning_steps_preset(self) -> str:
        return self._store.learning_steps_preset()

    def set_learning_steps_preset(self, preset: str) -> str:
        return self._store.set_learning_steps_preset(preset)

    def intro_batch_sizes(self) -> dict[str, int]:
        return self._learning_store.intro_batch_sizes()

    def set_intro_batch_sizes(self, word: int, grammar: int) -> None:
        self._learning_store.set_intro_batch_sizes({"version": 1, "word": int(word), "grammar": int(grammar)})

    def prompt_preferences(self) -> dict[str, bool]:
        return clean_prompt_preferences(self._store.get_setting(PROMPT_PREFS, {}))

    def set_prompt_preferences(self, *, furigana: bool, number: bool) -> None:
        self._store.set_setting(PROMPT_PREFS, {"furigana": bool(furigana), "number": bool(number)})

    # --- Learning library, detail, dependencies & enrollment ---

    def items_available(
        self,
        *,
        family: str | None,
        list_catalogue: Callable[..., Sequence[dict[str, Any]]],
    ) -> list[dict[str, Any]]:
        def keep(item: Mapping[str, Any]) -> bool:
            return family is None or item.get("family") == family

        read = getattr(self._learning_store, "read_operation", None)
        with read() if callable(read) else nullcontext():
            items = {item["id"]: item for item in (list_catalogue() if family is None else list_catalogue(family))}
            catalogue = set(items)
            for item in self._learning_store.list_items():
                if keep(item):
                    items.setdefault(item["id"], item)
            for item in AIMaterialStore(self._store).retained_items():
                if keep(item):
                    items.setdefault(item["id"], item)
            return [
                personal_version(self._store, teaching_overlay(item), owned=True)
                if item["id"] in catalogue
                else personal_version(self._store, teaching_source(item))
                for item in items.values()
            ]

    def build_library_page_model(
        self,
        loaded: Sequence[dict[str, Any]],
        *,
        family: str,
        offset: int,
        query: str,
        category: str,
        library: str,
    ) -> LearningLibraryPageModel:
        availability = self._learning_store.availability()
        titles = library_titles(self._store)
        enrolled_ids = {item["id"] for item in self._learning_store.list_items()}
        return _display.build_learning_library_model(
            loaded,
            family=family,
            offset=offset,
            query=query,
            category=category,
            library=library,
            titles=titles,
            availability=availability,
            core_library_id=CORE_LIBRARY_ID,
            enrolled_ids=enrolled_ids,
            get_item_state=self._learning_store.get_item,
            title_role_fn=lesson_title_role,
        )

    def resolve_detail_item(
        self,
        item: Any,
        *,
        available_views_fn: Callable[[], Sequence[dict[str, Any]]],
        get_catalogue_item: Callable[[str], dict[str, Any] | None],
    ) -> dict[str, Any] | None:
        if not isinstance(item, str):
            return item
        found = self._learning_store.get_item(item)
        if found is not None:
            return found
        match = next((entry for entry in available_views_fn() if entry["id"] == item), None)
        if match is not None:
            return deepcopy(match)
        return get_catalogue_item(item)

    def teaching_allowed(self, item: Mapping[str, Any]) -> bool:
        return bool(assessment_policy.teaching_allowed(item, store=self._store))

    def prepare_detail(self, item: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
        verified = self.teaching_allowed(item)
        enrolled = self._learning_store.get_item(item["id"])
        if (
            verified
            and enrolled
            and enrolled["stage"] == "intro"
            and (enrolled.get("checkpoint") or {}).get("initial_familiarity")
        ):
            self._learning_store.mark_instruction_exposed(
                item["id"], expected_introduction_id=enrolled["introduction_id"]
            )
        return verified, enrolled

    def dependency_plan(self, item_id: str, available_views: Sequence[dict[str, Any]]) -> dict[str, Any]:
        return learning_dependencies.build_dependency_plan(
            [item_id], available_views, self._learning_store, allow_unresolved=True
        )

    def availability_refusal(self, item: Mapping[str, Any]) -> str | None:
        return self._learning_store.availability().refusal(
            item["id"], {"dictionary_only": item.get("dictionary_only") is True}
        )

    def enroll_with_prerequisites(
        self,
        item: dict[str, Any],
        available_views: Sequence[dict[str, Any]],
        *,
        stamp_detail_exposure: bool,
    ) -> list[dict[str, Any]]:
        plan = self._learning_store.enroll_with_prerequisites([item], available_views)
        practice_round.restart(self._store, lane="main", same_round=True)
        if stamp_detail_exposure:
            saved = self._learning_store.get_item(item["id"])
            if saved:
                self._learning_store.mark_instruction_exposed(
                    item["id"], expected_introduction_id=saved["introduction_id"]
                )
        enrolled_items: list[dict[str, Any]] = []
        for content_id in plan["ordered_ids"]:
            saved = self._learning_store.get_item(content_id)
            if saved:
                enrolled_items.append(saved)
        return enrolled_items

    def enable_pronunciation_kinds(self, saved_kinds_fallback: Sequence[str]) -> None:
        raw = self._store.get_setting(LEARNING_PREFS, {})
        updated = dict(raw) if isinstance(raw, dict) else {}
        prior = updated.get("enabled")
        enabled = (
            prior
            if isinstance(prior, list) and all(isinstance(kind, str) for kind in prior)
            else list(saved_kinds_fallback)
        )
        updated["enabled"] = list(dict.fromkeys([*enabled, *PRONUNCIATION_KINDS]))
        self._store.set_setting(LEARNING_PREFS, updated)

    def feedback_related_items(
        self,
        question: Mapping[str, Any] | None,
        target_item: Mapping[str, Any],
        *,
        get_catalogue_item: Callable[[str], dict[str, Any] | None],
        max_prerequisites: int = 6,
    ) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, Any], ...]]:
        """Read-only knowledge points involved in an answered question and the target's prerequisites.

        Returns ``(question_items, prerequisite_items)`` deduplicated and excluding
        ``target_item["id"]``. Never writes to the store or fabricates dictionary senses.
        """
        from ..learning_questions import question_requires
        from ..question_support import learning_question_display

        target_id = target_item.get("id")
        if not isinstance(target_id, str) or not target_id:
            return (), ()
        seen: set[str] = {target_id}

        def resolve(cid: str) -> dict[str, Any] | None:
            if not isinstance(cid, str) or not cid.startswith(("grammar:", "word:")):
                return None
            found = self._learning_store.get_item(cid)
            if found is None:
                found = get_catalogue_item(cid)
            if (
                not isinstance(found, Mapping)
                or not isinstance(found.get("title"), str)
                or not found["title"].strip()
                or not isinstance(found.get("instruction"), Mapping)
                or not found["instruction"]
                or not self.teaching_allowed(found)
            ):
                return None
            return dict(found)

        question_ids: list[str] = []
        if isinstance(question, Mapping):
            catalogue_target = get_catalogue_item(target_id) or target_item
            try:
                required = question_requires(catalogue_target, question) or ()
            except (ValueError, KeyError, TypeError):
                required = ()
            ordered_required = sorted(
                (cid for cid in required if isinstance(cid, str) and cid.startswith(("grammar:", "word:"))),
                key=lambda cid: (0 if cid.startswith("grammar:") else 1, cid),
            )
            question_ids.extend(ordered_required)
            try:
                display_q = learning_question_display(question)
            except (ValueError, KeyError, TypeError):
                display_q = {}
            if isinstance(display_q, Mapping):
                for part in display_q.get("background_glosses") or ():
                    if isinstance(part, Mapping):
                        cid = part.get("target_id")
                        if isinstance(cid, str) and cid.startswith(("grammar:", "word:")):
                            question_ids.append(cid)

        question_items: list[dict[str, Any]] = []
        for cid in question_ids:
            if cid in seen:
                continue
            resolved = resolve(cid)
            if resolved is not None:
                seen.add(cid)
                question_items.append(resolved)

        def deps_of(entry: Mapping[str, Any]) -> tuple[str, ...]:
            cid = entry.get("id")
            direct = [d for d in (entry.get("depends_on") or ()) if isinstance(d, str)]
            bundled = list(learning_dependencies.bundled_dependencies(cid)) if isinstance(cid, str) else []
            return tuple(dict.fromkeys([*direct, *bundled]))

        prerequisite_items: list[dict[str, Any]] = []
        visited_deps: set[str] = {target_id}
        frontier: list[str] = list(deps_of(target_item))
        while frontier and len(prerequisite_items) < max_prerequisites:
            cid = frontier.pop(0)
            if cid in visited_deps:
                continue
            visited_deps.add(cid)
            resolved = resolve(cid)
            if resolved is None:
                continue
            if cid not in seen:
                seen.add(cid)
                prerequisite_items.append(resolved)
            for nxt in deps_of(resolved):
                if nxt not in visited_deps:
                    frontier.append(nxt)

        return tuple(question_items), tuple(prerequisite_items)
