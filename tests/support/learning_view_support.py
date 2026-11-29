"""Test helpers for learning view runtime & pitch binding inspection (Design 13 S7.7)."""
from __future__ import annotations

from typing import Any

from kanamemory import learning_runtime


def pitch_context(app: Any) -> dict[str, Any] | None:
    return learning_runtime.pitch_context(app)


def set_pitch_context(app: Any, context: dict[str, Any] | None) -> None:
    learning_runtime.set_pitch_context(app, context)


def kana_intro_question(app: Any) -> Any:
    return learning_runtime.kana_intro_question(app)


def group_switches(app: Any) -> dict[str, Any]:
    return learning_runtime.group_switches(app)


def set_group_switches(app: Any, switches: dict[str, Any]) -> None:
    learning_runtime.state(app).group_switches = dict(switches)


def system_input(app: Any) -> Any:
    return learning_runtime.system_input(app)


def word_size_picker(app: Any) -> Any:
    return learning_runtime.word_size_picker(app)


def grammar_size_picker(app: Any) -> Any:
    return learning_runtime.grammar_size_picker(app)


def prompt_kana_switch(app: Any) -> Any:
    return learning_runtime.prompt_kana_switch(app)


def prompt_number_switch(app: Any) -> Any:
    return learning_runtime.prompt_number_switch(app)


def library_family(app: Any) -> str | None:
    return learning_runtime.library_family(app)


def library_query(app: Any) -> Any:
    return learning_runtime.library_query_control(app)


def library_category(app: Any) -> Any:
    return learning_runtime.library_category_control(app)


def library_owner(app: Any) -> Any:
    return learning_runtime.library_owner_control(app)


def detail_item(app: Any) -> dict[str, Any] | None:
    return learning_runtime.detail_item(app)
