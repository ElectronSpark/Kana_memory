"""Pure widget builders for kana introduction & wait screens (Design 13 C4, S7.7a)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import kanamemory.ui_components as u
from kanamemory.lesson_diagram_ui import diagram_widget
from kanamemory.structured_lesson_ui import block_widget
from kanamemory.typography import configure_study_ranges

from ..model import KanaFamiliarityPageModel, KanaIntroPageModel, KanaIntroWaitModel


def build_kana_familiarity_page(
    model: KanaFamiliarityPageModel,
    *,
    on_speak: Callable[[str], Any],
    on_select: Callable[[str], Any],
) -> tuple[Any, ...]:
    cue = u.label(model.prompt, size=24)
    configure_study_ranges(cue, list(model.study_ranges))
    children: list[Any] = [u.label(model.script_label, size=15, color=u.MUTED), cue]
    if model.audio_text is not None:
        audio = model.audio_text
        children.append(u.speaker_button(lambda _w: on_speak(audio), "试听"))
    children.append(u.label("你对这一项有多熟悉？", size=18))
    for option in model.options:
        children.append(
            u.button(
                option.caption,
                lambda _w, level=option.level: on_select(level),
                primary=option.primary,
            )
        )
    children.append(u.label("熟悉的内容先试一题，再按实际作答安排复习。", size=13, color=u.MUTED))
    return tuple(children)


def build_kana_intro_page(
    model: KanaIntroPageModel,
    *,
    rule_widgets: Sequence[Any],
    on_speak: Callable[[str], Any],
    on_finish: Callable[[Any], Any],
) -> tuple[Any, ...]:
    children: list[Any] = [
        u.label(model.symbol, size=42, color=u.GREEN, bold=True, text_role="study"),
        u.label(model.subtitle, size=19),
    ]
    if model.audio_text and model.audio_label is not None:
        audio = model.audio_text
        children.append(
            u.row(
                u.label(model.audio_label, flex=1),
                u.speaker_button(lambda _w: on_speak(audio)),
            )
        )
    if model.diagram:
        children.append(diagram_widget(u, model.diagram))
    if model.note:
        children.append(block_widget(u, {"kind": "points", "label": "记住这一点", "items": [model.note]}))
    children.extend(rule_widgets)
    if model.example is not None:
        ex = model.example
        children.extend(
            [
                u.row(
                    u.label(ex.heading_text, size=17, text_role="study", flex=1),
                    u.speaker_button(lambda _w: on_speak(ex.speak_text), ex.speak_label),
                ),
                u.label(ex.meaning, size=14, color=u.MUTED),
            ]
        )
    children.append(u.button("学好了，稍后试一题", on_finish, primary=True))
    return tuple(children)


def build_kana_intro_wait_page(
    model: KanaIntroWaitModel,
    *,
    next_content_widgets: Sequence[Any],
    on_check: Callable[[Any], Any],
    on_home: Callable[[Any], Any],
) -> tuple[Any, ...]:
    return (
        u.label(model.due_text, size=19),
        u.label("刚学的内容已保存，到期后自动继续。也可以先离开。", color=u.MUTED),
        u.button("检查并继续", on_check, primary=True),
        *next_content_widgets,
        u.button("回到今日", on_home),
    )
