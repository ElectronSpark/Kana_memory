"""Render a listening view. No question session, playback or storage access."""
from __future__ import annotations

from collections.abc import Callable

import kanamemory.ui_components as u

from ..listening import ListeningActions, ListeningView, Recovery, Stage


def listening_panel(options: list[tuple[str, str]], *, text_role: str, cue: Callable[[], str],
                    skip_label: str, actions: ListeningActions, initial: ListeningView):
    """Return the three page children and a renderer for subsequent transitions."""
    panel = u.col()
    controls = [u.button(label, lambda _w, answer=value: actions.submit(answer),
                         multiline=True, text_role=text_role) for value, label in options]
    alternative = u.col()
    previous = None

    def short_reply(prompt):
        field = u.toga.TextInput(placeholder="中文或日文均可", style=u.Pack(flex=1))
        note = u.label("可跳过。只有接下来的选择题计分。", size=13, color=u.MUTED)

        def open_choices(_widget, *, save=False, confirmed=False):
            if not actions.accepting_reply():
                return
            def before_choices():
                if not confirmed:
                    u.dismiss_keyboard(field)

            error = actions.finish_reply((field.value or "") if save else None, before_choices)
            if error:
                note.text = error.message
                if error.refocus:
                    u.keep_above_keyboard(field)

        buttons = u.row(u.button("记下短答", lambda w: open_choices(w, save=True), flex=1),
                        u.button("直接看选项", open_choices, flex=1, compact=True))
        u.sync_children(panel, [u.label(prompt, size=17), u.row(field), note, buttons])
        u.bind_keyboard_companion(field, note, buttons)
        u.bind_enter_submit(field, lambda w: open_choices(w, save=True, confirmed=True),
                            active=actions.accepting_reply)

    def render(view: ListeningView):
        nonlocal previous
        old, previous = previous, view
        if old is None or old.recovery != view.recovery:
            alternative.clear()
            if view.recovery is Recovery.RETRY:
                alternative.add(u.button("重试保存播放状态", lambda w: actions.retry(), compact=True, height=48))
            elif view.recovery is Recovery.READING:
                alternative.add(u.button("跳过听力，改做阅读（不计分）", lambda w: actions.reading(),
                                         compact=True, multiline=True))
        if old is not None and old.stage == view.stage:
            return
        if view.stage is Stage.HIDDEN:
            u.sync_children(panel, [u.button("显示选项", lambda w: actions.preview(), compact=True)])
        elif view.stage is Stage.REPLY:
            short_reply(view.prompt)
        elif view.stage in (Stage.PREVIEW, Stage.CHOICE):
            for control in controls:
                control.enabled = view.stage is Stage.CHOICE
            rows = []
            if view.stage is Stage.PREVIEW:
                rows.append(u.label("播放成功后可作答。", size=13, color=u.MUTED))
            elif view.cue:
                rows.append(u.label(cue(), size=14))
            u.sync_children(panel, [*rows, *controls])
        else:
            panel.clear()

    render(initial)
    return (panel, alternative, u.button(skip_label, lambda w: actions.skip(), compact=True)), render
