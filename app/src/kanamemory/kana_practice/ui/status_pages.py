"""C4 pure page builders for kana practice completion and wait screens (design 13, S6.3).

Draws strictly from display models plus injected widgets and callbacks.
No app, no store, no service imports.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

import kanamemory.ui_components as u

from ..display import (
    BUTTON_HOME,
    BUTTON_RESUME,
    BUTTON_SETTINGS,
    DONE_BUTTON_RECORDS,
    DependencyWaitModel,
    ReviewWaitModel,
    SessionDoneModel,
    SessionWaitModel,
)


def _note_box(text: str):
    return u.col(
        u.label(text, size=12, color=u.MUTED, margin_bottom=0),
        padding=12,
        margin_bottom=12,
        background_color="#E5EEE8",
    )


@dataclass(frozen=True)
class ReviewWaitViews:
    """Built widgets for review_wait along with the live status label and button handles."""

    children: list
    status_label: object
    wait_button: object


def session_done_page(
    model: SessionDoneModel,
    *,
    next_controls: Iterable = (),
    extra_rows: Iterable = (),
    on_primary: Callable[[], object] | None = None,
    on_progress: Callable[[], object] | None = None,
    on_home: Callable[[], object],
) -> list:
    """Build widgets for session_done (word-drill completion or kana batch completion)."""
    children = [u.label(model.headline, size=24, bold=True)]
    if model.note:
        children.append(_note_box(model.note))
    if model.primary_label and on_primary is not None:
        children.append(u.button(model.primary_label, lambda w, **kw: on_primary(), primary=True))
    children.extend(next_controls)
    children.extend(extra_rows)
    if model.show_records and on_progress is not None:
        children.append(u.button(DONE_BUTTON_RECORDS, lambda w, **kw: on_progress()))
    children.append(u.button(BUTTON_HOME, lambda w, **kw: on_home()))
    return children


def session_wait_page(
    model: SessionWaitModel,
    *,
    on_primary: Callable[[], object] | None = None,
    on_settings: Callable[[], object],
    on_home: Callable[[], object],
) -> list:
    """Build widgets for content-blocked or settings-blocked session_wait pages."""
    children = [_note_box(model.note)]
    if model.primary_label and on_primary is not None:
        children.append(u.button(model.primary_label, lambda w, **kw: on_primary(), primary=True))
    children.append(u.button(BUTTON_SETTINGS, lambda w, **kw: on_settings(), primary=model.settings_primary))
    children.append(u.button(BUTTON_HOME, lambda w, **kw: on_home()))
    return children


def dependency_wait_page(
    model: DependencyWaitModel,
    *,
    symbols_widget,
    on_enroll_rule: Callable[[int], object],
    on_resume: Callable[[], object],
    on_settings: Callable[[], object],
    on_home: Callable[[], object],
) -> list:
    """Build widgets for dependency_wait (prerequisite kana or pronunciation rules)."""
    rule_buttons = [
        u.button(title, lambda w, idx=index, **kw: on_enroll_rule(idx), primary=True, multiline=True)
        for index, title in enumerate(model.rule_titles)
    ]
    return [
        symbols_widget,
        *rule_buttons,
        u.label(model.note, size=15, color=u.MUTED),
        u.button(BUTTON_RESUME, lambda w, **kw: on_resume(), primary=True),
        u.button(BUTTON_SETTINGS, lambda w, **kw: on_settings()),
        u.button(BUTTON_HOME, lambda w, **kw: on_home()),
    ]


def review_wait_page(
    model: ReviewWaitModel,
    *,
    next_controls: Iterable = (),
    extra_rows: Iterable = (),
    on_continue: Callable[[], object],
    on_home: Callable[[], object],
) -> ReviewWaitViews:
    """Build widgets for spaced-review session_wait and return live status/button handles."""
    status_label = u.label(model.status_text, size=20, bold=True, color=u.GREEN)
    wait_button = u.button(model.button_label, lambda w, **kw: on_continue(), primary=True)
    children = [
        status_label,
        u.label(model.due_line, size=15, color=u.MUTED),
        _note_box(model.note),
        wait_button,
        *next_controls,
        *extra_rows,
        u.button(BUTTON_HOME, lambda w, **kw: on_home()),
    ]
    return ReviewWaitViews(children=children, status_label=status_label, wait_button=wait_button)
