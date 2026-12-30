"""Headless application services for practice setup and word-drill setup."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .. import practice_inventory
from .. import practice_kind_policy
from .. import practice_round
from .. import practice_worker
from .. import word_romaji_practice
from ..content import ContentRepository
from ..domain import StudyStore, practice_plan_counts
from ..practice_preferences import MIXED_PRACTICE_KINDS, PRACTICE_SCOPES, clean_preferences
from .display import format_plan_summary


class WordDrillSetupService:
    """Headless service owning store/repo reads & writes for word-drill setup."""

    def __init__(self, store: Any, repo: Any):
        self._store = store
        self._repo = repo

    def load_preferences(self) -> dict[str, Any]:
        prefs = self._store.get_setting("word_drill_preferences", {})
        return prefs if isinstance(prefs, dict) else {}

    def save_preferences(self, values: Mapping[str, Any]) -> None:
        self._store.set_setting("word_drill_preferences", dict(values))

    def load_progress(self, *, lane: str | None = None, lazy_questions: bool = False) -> Any:
        if lane is not None and lazy_questions:
            return self._store.load_session_progress(lane=lane, lazy_questions=True)
        if lane is not None:
            return self._store.load_session_progress(lane=lane)
        if lazy_questions:
            return self._store.load_session_progress(lazy_questions=True)
        return self._store.load_session_progress()

    def pool_counts(self, *, script: str, word_collection: str, word_direction: str) -> dict[str, int]:
        return word_romaji_practice.word_romaji_pool_counts(
            self._repo,
            script=script,
            word_collection=word_collection,
            word_direction=word_direction,
        )

    def preview_pool(self, cache, key, pending):
        if key not in cache:
            script, collection, direction = key
            cache[key] = word_romaji_practice.spelling_index(
                self._repo, script=script, word_collection=collection, word_direction=direction)
        return word_romaji_practice.preview_counts(cache[key], pending)

    def session_append_token(self, session_id: str) -> Any:
        return self._store.session_append_token(session_id)

    def can_build_in_background(self) -> bool:
        return isinstance(self._repo, ContentRepository) and isinstance(self._store, StudyStore)

    def study_revision(self, revision_fn: Callable[[Any], Any] | None = None) -> Any:
        fn = revision_fn or practice_worker.study_revision
        return fn(self._store)

    async def build_in_background(
        self,
        builder: Callable[..., Any],
        options: dict[str, Any],
        *,
        build_in_background_fn: Callable[..., Any] | None = None,
    ) -> tuple[Any, Any]:
        fn = build_in_background_fn or practice_worker.build_in_background
        return await fn(self._repo, self._store, builder, options)

    def build_sync(self, builder: Callable[..., Any], options: dict[str, Any]) -> Any:
        return builder(self._repo, self._store, **options)

    def commit_session(
        self,
        *,
        session_id: str | None,
        append_token: Any,
        questions: Sequence[Any],
        prepared: Any,
        seed: int,
    ) -> str | None:
        if session_id:
            if prepared is not None:
                self._store.append_prepared_session(session_id, prepared, expected_token=append_token)
            else:
                self._store.append_session(session_id, questions, seed=seed, expected_token=append_token)
            practice_round.restart(self._store)
            return None
        new_sid = (
            self._store.start_prepared_session(prepared)
            if prepared is not None
            else self._store.start_session(questions, seed=seed)
        )
        practice_round.restart(self._store)
        return new_sid


class PracticeSetupService:
    """Headless service owning store/repo reads & writes for kana/word practice setup."""

    def __init__(self, store: Any, repo: Any):
        self._store = store
        self._repo = repo

    def load_initial_preferences(self) -> dict[str, Any]:
        return clean_preferences(self._store.get_setting("practice_preferences", {}))

    def practice_lane(self) -> str:
        return getattr(self._store, "practice_lane", "main")

    def set_practice_lane(self, lane: str) -> None:
        if self.practice_lane() != lane:
            from ..practice_round import interrupt_operations
            interrupt_operations(self._store)
        self._store.practice_lane = lane

    def plan_summary(
        self,
        config: tuple[Any, ...],
        *,
        kinds: Sequence[str],
        rounds: int,
        schedule_mode: str,
        handwriting_available: bool,
        audio_available: bool,
        word_collection: str | None,
        new_only: bool,
        plan_counts_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        kind, script, research, word_table, categories, count = config
        fn = plan_counts_fn or practice_plan_counts
        counts = fn(
            self._repo,
            self._store,
            kinds=kinds,
            rounds=rounds,
            schedule_mode=schedule_mode,
            adaptive=kind in MIXED_PRACTICE_KINDS or script == "both",
            handwriting_available=handwriting_available,
            audio_available=audio_available,
            script=script,
            limit=count,
            seed=0,
            include_research=research,
            word_table=word_table,
            kana_categories=categories,
            word_collection=word_collection,
            new_only=new_only,
        )
        return format_plan_summary(counts)

    def load_progress(self) -> Any:
        return self._store.load_session_progress()

    def scope_inventory(
        self,
        script: str,
        *,
        inventory_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        fn = inventory_fn or practice_inventory.kana_scope_inventory
        return fn(self._repo, self._store, script=script, scopes=PRACTICE_SCOPES)

    def save_kind_switches(
        self,
        preferences: Mapping[str, Any],
        *,
        regular_preferences: Mapping[str, Any],
        persist: bool,
        update_queue: bool,
    ) -> None:
        practice_kind_policy.save_kind_switches(
            self._store,
            preferences,
            regular_preferences=regular_preferences,
            persist=persist,
            update_queue=update_queue,
        )

    def session_append_token(self, session_id: str) -> Any:
        return self._store.session_append_token(session_id)

    def can_build_in_background(self) -> bool:
        return isinstance(self._repo, ContentRepository) and isinstance(self._store, StudyStore)

    def study_revision(self, revision_fn: Callable[[Any], Any] | None = None) -> Any:
        fn = revision_fn or practice_worker.study_revision
        return fn(self._store)

    async def build_in_background(
        self,
        builder: Callable[..., Any],
        options: dict[str, Any],
        *,
        build_in_background_fn: Callable[..., Any] | None = None,
    ) -> tuple[Any, Any]:
        fn = build_in_background_fn or practice_worker.build_in_background
        return await fn(self._repo, self._store, builder, options)

    def build_sync(self, builder: Callable[..., Any], options: dict[str, Any]) -> Any:
        return builder(self._repo, self._store, **options)

    def commit_session(
        self,
        *,
        append_session_id: str | None,
        append_token: Any,
        questions: Sequence[Any],
        prepared: Any,
        seed: int,
    ) -> str:
        if append_session_id:
            if prepared is not None:
                self._store.append_prepared_session(append_session_id, prepared, expected_token=append_token)
            else:
                self._store.append_session(append_session_id, questions, seed=seed, expected_token=append_token)
            return append_session_id
        return (
            self._store.start_prepared_session(prepared)
            if prepared is not None
            else self._store.start_session(questions, seed=seed)
        )

    def restart_round(self) -> None:
        practice_round.restart(self._store)

    def approved_word_count(self) -> int:
        return self._repo.approved_word_count()

    def has_practice_word_candidates(self, collection: str) -> bool:
        return bool(self._repo.practice_word_candidates(collection=collection))
