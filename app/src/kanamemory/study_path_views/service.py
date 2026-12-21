"""Headless service for study path view queries and actions (Design 13 S7.6c).

Imports neither Toga, ``ui_components``, nor ``app``.
"""
from __future__ import annotations

from typing import Any

from .display import build_reference_page_model
from .model import ReferencePageModel


class StudyPathViewService:
    """Owns store/repo reads for study path browse, reference, and queue controls."""

    def __init__(self, store: Any, repo: Any = None) -> None:
        self._store = store
        self._repo = repo

    def library_titles(self) -> dict[str, str]:
        from ..content_library_service import library_titles

        return library_titles(self._store)

    def planned_round_running(self, *, lane: str = "main") -> bool:
        from ..practice_round import planned_round_running

        return bool(planned_round_running(self._store, lane=lane))

    def restart_main_round(self) -> None:
        from ..practice_round import restart

        restart(self._store, lane="main", same_round=True)

    def build_reference_model(self, entry_id: str, entry: dict[str, Any]) -> ReferencePageModel:
        from ..kana_audio import kana_audio_plan
        from ..kana_diagrams import kana_diagram
        from ..presentation import payload
        from ..romanization import kana_learning_romaji

        item = (self._repo.get_kana(entry["content_id"]) if self._repo is not None else None) or {}
        script = entry.get("script", "hiragana")
        symbol = item.get(script) or entry.get("title") or entry["content_id"]
        plan = kana_audio_plan(item)
        romaji = kana_learning_romaji(item)
        diagram = kana_diagram(item, script)
        notes = list(dict.fromkeys(payload(item).get("special_context", item.get("special_context", []))))
        return build_reference_page_model(
            entry_id,
            entry,
            symbol=symbol,
            playable=bool(plan.playable),
            audio_label=plan.label,
            audio_text=plan.text,
            romaji=romaji,
            diagram=diagram,
            notes=notes,
        )
