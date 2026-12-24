"""Render a listening view. No question session, playback or storage access."""
from __future__ import annotations

from collections.abc import Callable

import kanamemory.ui_components as u

from ..listening import ListeningActions, ListeningView, Recovery, Stage


def listening_panel(options: list[tuple[str, str]], *, text_role: str, cue: Callable[[], str],
                    skip_label: str, actions: ListeningActions, initial: ListeningView, replay=None):
    """Return the three page children and a renderer for subsequent transitions."""
    panel = u.col()
    previous = None

    def choose(answer):
        if previous is not None and previous.stage is Stage.CHOICE:
            actions.submit(answer)

    controls = [u.button(label, lambda _w, answer=value: choose(answer),
                         multiline=True, text_role=text_role) for value, label in options]
    alternative = u.col()
    u.choice_bank(controls)
    option_status = None

    def short_reply(prompt):
        field = u.toga.TextInput(placeholder="中文或日文均可", style=u.Pack(flex=1))
        note = u.label("可跳过。只有接下来的选择题计分。", size=13, color=u.MUTED)
        heading = u.label(prompt, size=17)
        u.announce_changes(heading, heading=True)
        u.announce_changes(note)

        def open_choices(_widget, *, save=False, confirmed=False):
            if not actions.accepting_reply() or (save and u.defer_composing_submission(field, note)):
                return
            def before_choices():
                if not confirmed:
                    u.dismiss_keyboard(field)

            error = actions.finish_reply((field.value or "") if save else None, before_choices)
            if error:
                note.text = error.message
                if error.refocus:
                    u.keep_above_keyboard(field)

        narrow = u.narrow_controls()
        layout, style = (u.col, {}) if narrow else (u.row, {"flex": 1})
        buttons = layout(u.button("记下短答", lambda w: open_choices(w, save=True), multiline=True, **style),
                         u.button("直接看选项", open_choices, compact=True, multiline=True, **style))
        u.sync_children(panel, [heading, u.row(field), note, buttons])
        # Keep the first action reachable without requiring both stacked buttons to fit above the IME.
        u.bind_keyboard_companion(field, note, buttons.children[0] if narrow else buttons)
        u.bind_enter_submit(field, lambda w: open_choices(w, save=True, confirmed=True),
                            active=actions.accepting_reply)

    def render(view: ListeningView):
        nonlocal option_status, previous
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
        for control in controls:
            control.enabled = view.stage is Stage.CHOICE
        if view.stage is Stage.HIDDEN:
            u.sync_children(panel, [u.button("显示选项", lambda w: actions.preview(), compact=True)])
        elif view.stage is Stage.REPLY:
            short_reply(view.prompt)
        elif view.stage in (Stage.PREVIEW, Stage.CHOICE):
            rows = []
            if view.stage is Stage.PREVIEW:
                option_status = u.label("播放成功后可作答。", size=13, color=u.MUTED)
                u.announce_changes(option_status)
                rows.append(option_status)
            elif old is not None and old.stage is Stage.PREVIEW:
                option_status.text = "播放完成，可作答。"
                rows.append(option_status)
            elif view.cue:
                option_status = u.label(cue(), size=14)
                u.announce_changes(option_status)
                rows.append(option_status)
            u.sync_children(panel, [*rows, *controls])
        else:
            panel.clear()

    render(initial)
    if replay is not None:
        play = u.button("🔊", replay, flex=1, height=52, font_size=16, compact=True)
        u.mark_native_answer(play, repeatable=True)
        u.describe_android(play, "播放题目")
        skip = u.mark_native_answer(u.button(skip_label, lambda w: actions.skip(), compact=True,
                                              multiline=True, flex=1), style="quiet")
        tools = u.row(skip, play)
        tools._native_answer_dock = True
        tools._native_answer_before_bank = True
    else:
        tools = u.button(skip_label, lambda w: actions.skip(), compact=True)
    return (panel, alternative, tools), render
