"""Unified test accessors for practice_setup & word_drill_setup bindings and runtime state (Design 13 S7.8a)."""
from __future__ import annotations

from typing import Any

from kanamemory import practice_setup_runtime as _rt


def word_drill_page(app: Any) -> Any:
    return _rt.peek_word_drill_page(app)


def practice_setup_page(app: Any) -> Any:
    return _rt.peek_practice_setup_page(app)


def practice_setup_state(app: Any) -> Any:
    return _rt.peek_state(app)


def is_starting_practice(app: Any) -> bool:
    return _rt.is_starting(app)


def set_starting_practice(app: Any, value: bool) -> None:
    _rt.set_starting(app, value)


def practice_start_token(app: Any) -> Any:
    return _rt.start_token(app)


def set_practice_start_token(app: Any, value: Any) -> None:
    _rt.state(app).start_token = value


def practice_start_task(app: Any) -> Any:
    return _rt.start_task(app)


def set_practice_start_task(app: Any, value: Any) -> None:
    _rt.state(app).start_task = value


def practice_setup_preferences(app: Any) -> dict[str, Any]:
    return _rt.practice_setup_preferences(app)


def practice_setup_temporary(app: Any) -> bool:
    return _rt.practice_setup_temporary(app)


def set_practice_setup_context(app: Any, *, temporary: bool, preferences: dict[str, Any]) -> None:
    from dataclasses import replace

    page = practice_setup_page(app)
    if page is not None:
        _rt.bind_practice_setup_page(app, replace(page, temporary=temporary, preferences=preferences))
    else:
        app._practice_setup_temporary = temporary
        app._practice_setup_preferences = preferences


# --- Word drill widget accessors ---


def word_drill_count_input(app: Any) -> Any:
    page = word_drill_page(app)
    return page.count_input if page is not None else app.word_drill_count_input


def word_drill_direction_picker(app: Any) -> Any:
    page = word_drill_page(app)
    return page.direction_picker if page is not None else app.word_drill_direction_picker


def word_drill_script_picker(app: Any) -> Any:
    page = word_drill_page(app)
    return page.script_picker if page is not None else app.word_drill_script_picker


def word_drill_collection_picker(app: Any) -> Any:
    page = word_drill_page(app)
    return page.collection_picker if page is not None else app.word_drill_collection_picker


def word_drill_keyboard_picker(app: Any) -> Any:
    page = word_drill_page(app)
    return page.keyboard_picker if page is not None else app.word_drill_keyboard_picker


def word_drill_keyboard_slot(app: Any) -> Any:
    page = word_drill_page(app)
    return page.keyboard_slot if page is not None else app.word_drill_keyboard_slot


def word_drill_summary(app: Any) -> Any:
    page = word_drill_page(app)
    return page.summary if page is not None else app.word_drill_summary


def word_drill_start_button(app: Any) -> Any:
    page = word_drill_page(app)
    return page.start_button if page is not None else app.word_drill_start_button


def word_drill_resume_button(app: Any) -> Any:
    page = word_drill_page(app)
    return page.resume_button if page is not None else app.word_drill_resume_button


def word_drill_resume_slot(app: Any) -> Any:
    page = word_drill_page(app)
    return page.resume_slot if page is not None else app.word_drill_resume_slot


# --- Practice setup widget accessors ---


def kind_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.kind_picker if page is not None else app.kind_picker


def mixed_kind_switches(app: Any) -> dict[str, Any]:
    page = practice_setup_page(app)
    return page.mixed_kind_switches if page is not None else app.mixed_kind_switches


def practice_kinds_slot(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_kinds_slot if page is not None else app.practice_kinds_slot


def practice_mode_hint(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_mode_hint if page is not None else app.practice_mode_hint


def script_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.script_picker if page is not None else app.script_picker


def word_table_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.word_table_picker if page is not None else app.word_table_picker


def practice_word_collection_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_word_collection_picker if page is not None else app.practice_word_collection_picker


def research_switch(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.research_switch if page is not None else app.research_switch


def scope_switches(app: Any) -> dict[str, Any]:
    page = practice_setup_page(app)
    return page.scope_switches if page is not None else app.scope_switches


def scope_inventory_labels(app: Any) -> dict[str, Any]:
    page = practice_setup_page(app)
    return page.scope_inventory_labels if page is not None else app.scope_inventory_labels


def count_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.count_picker if page is not None else app.count_picker


def batch_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.batch_picker if page is not None else app.batch_picker


def batch_hint(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.batch_hint if page is not None else app.batch_hint


def custom_count_input(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.custom_count_input if page is not None else app.custom_count_input


def custom_count_slot(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.custom_count_slot if page is not None else app.custom_count_slot


def rounds_input(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.rounds_input if page is not None else app.rounds_input


def rounds_slot(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.rounds_slot if page is not None else app.rounds_slot


def schedule_picker(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.schedule_picker if page is not None else app.schedule_picker


def schedule_hint(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.schedule_hint if page is not None else app.schedule_hint


def practice_scope_card(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_scope_card if page is not None else app.practice_scope_card


def practice_scope_slot(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_scope_slot if page is not None else app.practice_scope_slot


def practice_scope_hint(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_scope_hint if page is not None else app.practice_scope_hint


def practice_description(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_description if page is not None else app.practice_description


def practice_script_label(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_script_label if page is not None else app.practice_script_label


def practice_script_hint(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_script_hint if page is not None else app.practice_script_hint


def practice_word_card(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_word_card if page is not None else app.practice_word_card


def practice_word_slot(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_word_slot if page is not None else app.practice_word_slot


def practice_services(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_services if page is not None else app.practice_services


def practice_start_button(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_start_button if page is not None else app.practice_start_button


def practice_replace_slot(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_replace_slot if page is not None else app.practice_replace_slot


def practice_count_summary(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_count_summary if page is not None else app.practice_count_summary


def practice_count_caption(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_count_caption if page is not None else app.practice_count_caption


def practice_count_hint(app: Any) -> Any:
    page = practice_setup_page(app)
    return page.practice_count_hint if page is not None else app.practice_count_hint
