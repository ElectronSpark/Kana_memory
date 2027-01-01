"""Headless application services for cards, progress/reset, pitch settings & browse."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .. import app_clock
from ..card_management import CardManager
from ..pitch_display import PITCH_DISPLAY_SETTING, clean_pitch_preferences
from ..practice_preferences import WORD_PRACTICE_KINDS
from ..presentation import CATEGORY_LABELS
from .display import CARD_STATES, WORD_COLLECTION_MAP


class CardsViewService:
    """Headless service owning CardManager reads & status updates."""

    def __init__(self, store: Any, repo: Any, *, card_manager_cls: Any = CardManager):
        self._store = store
        self._repo = repo
        self._card_manager_cls = card_manager_cls

    def list_items(self, *, query: str, status_label: str, offset: int, limit: int = 20, weakness: str = "all") -> dict[str, Any]:
        return self._card_manager_cls(self._repo, self._store).list_items(
            query=query,
            status=CARD_STATES[status_label],
            **({"weakness": weakness} if weakness != "all" else {}),
            kind="kana",
            offset=offset,
            limit=limit,
        )

    def detail(self, content_id: str) -> dict[str, Any] | None:
        return self._card_manager_cls(self._repo, self._store).detail(content_id, include_research=True)

    def set_status(self, content_id: str, action: str) -> None:
        self._card_manager_cls(self._repo, self._store).set_status(content_id, action)


class ProgressResetService:
    """Headless service owning progress stats/history reads and data deletion."""

    def __init__(self, store: Any, repo: Any):
        self._store = store
        self._repo = repo

    def stats(self) -> dict[str, Any]:
        return self._store.stats()

    def recent_kana_events(self, *, limit: int = 20) -> list[tuple[str, str, int, str]]:
        records = [
            event
            for event in self._store.review_history(limit=limit, newest_first=True, include_states=False)
            if event["skill"] not in WORD_PRACTICE_KINDS
        ]
        result: list[tuple[str, str, int, str]] = []
        for event in records:
            item = (
                self._repo.get_word(event["content_id"])
                if event["skill"] in WORD_PRACTICE_KINDS
                else self._repo.get_kana(event["content_id"])
            )
            title = (
                (item.get("form") or item.get(event["script"]) or event["content_id"])
                if item
                else event["content_id"]
            )
            when = app_clock.localize(datetime.fromisoformat(event["occurred_at_utc"])).strftime("%m-%d %H:%M")
            result.append((title, event["skill"], event["rating"], when))
        return result

    def clear_learning_data(self) -> None:
        self._store.clear_learning_data()


class PitchSettingsService:
    """Headless service owning pitch display setting persistence."""

    def __init__(self, store: Any):
        self._store = store

    def preferences(self) -> dict[str, bool]:
        return clean_pitch_preferences(self._store.get_setting(PITCH_DISPLAY_SETTING, {}) if self._store else {})

    def set_pitch_display(self, *, contour: bool, number: bool) -> dict[str, bool]:
        value = {"contour": bool(contour), "number": bool(number)}
        self._store.set_setting(PITCH_DISPLAY_SETTING, value)
        return value


class BrowseService:
    """Headless service for kana table and word dictionary pagination."""

    def __init__(self, repo: Any):
        self._repo = repo

    def kana_items(self, filter_value: str) -> list[dict[str, Any]]:
        category = next((k for k, v in CATEGORY_LABELS.items() if v == filter_value), None)
        items = self._repo.kana_list(category=category)
        if filter_value == "基础假名（含浊音、半浊音）":
            items = [item for item in items if item["category"] in {"basic", "dakuten", "handakuten"}]
        return items

    def word_page(
        self,
        *,
        query: str,
        collection_label: str,
        offset: int,
        limit: int = 30,
    ) -> dict[str, Any]:
        collection = WORD_COLLECTION_MAP.get(collection_label)
        return self._repo.word_list_page(query or "", limit=limit, offset=offset, collection=collection)
