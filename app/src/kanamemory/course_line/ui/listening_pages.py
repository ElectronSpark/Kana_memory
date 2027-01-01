"""Render a listening view. No question session, playback or storage access."""
from __future__ import annotations

from collections.abc import Callable

import kanamemory.ui_components as u

from ..listening import ListeningActions, ListeningView, Recovery, Stage


def listening_panel(options: list[tuple[str, str]], *, text_role: str, cue: Callable[[], str],
                    skip_label: str, actions: ListeningActions, initial: ListeningView, replay=None,
                    short_labels=()):
    """Return the three page children and a renderer for subsequent transitions."""
    panel = u.col()
    previous = None

    def choose(answer):
        if previous is not None and previous.stage is Stage.CHOICE:
            actions.submit(answer)

    controls = [u.button(short_labels[i] if short_labels else label, lambda _w, answer=value: choose(answer),
                         multiline=True, text_role=text_role) for i, (value, label) in enumerate(options)]

    def show_full(widget):
        if widget in panel.children and previous.stage is Stage.CHOICE:
            for control, (_, label) in zip(controls, options):
                control.text = label
            panel.remove(widget)

    alternative = u.col()
    u.choice_bank(controls)
    option_status = None

    def short_reply(prompt):
        field = u.toga.TextInput(placeholder="中文或日文均可", style=u.Pack(flex=1))
        u.use_answer_keyboard(field)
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
            rows.extend(controls)
            if short_labels and view.stage is Stage.CHOICE:
                rows.append(u.button("看完整选项", show_full, compact=True))
            u.sync_children(panel, rows)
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


def review_button(review, panel, play, cover, restore, *, bank, choices, edit):
    """One unscored listening exercise over the answer page. Retire each drawing on navigation."""
    parts = review.parts

    def draw(*children):
        if cover:
            cover(True)
        panel.clear()
        panel.add(u.label("听练 · 不计分", size=14, color=u.MUTED), *children,
                  u.button("返回结果", restore, compact=True))

    def button(title, action, *, study=False):
        def press(widget):
            if widget in panel.children:
                action()
        return u.button(title, press, compact=True, multiline=True, text_role="study" if study else "ui")

    def hear(cue, heard, audio=None):
        status = u.label(cue, size=18, bold=True)
        u.announce_changes(status)
        pending = True
        retry = button("重听", lambda: hear(cue, heard, audio))
        draw(status, retry)

        def visible():
            return status in panel.children

        def finished(ok):
            nonlocal pending
            if not pending or not visible():
                return
            pending = False
            if ok:
                heard()
            else:
                status.text = "没能播完，请重听或返回结果。"

        play(visible, finished, part=audio)

    def again():
        hear(review.cue, menu)

    def menu():
        actions = []
        if review.goal:
            actions.append(button(review.goal, choose))
        if parts:
            actions.append(button("听后补全", lambda: predict(0)))
        if bank:
            actions.append(button("听音排序", arrange))
        draw(u.label(review.cue, size=17), *actions, button("重听整段", again))

    def predict(index):
        # Play just the lead-in, then let the learner supply the next phrase before revealing it.
        def pause():
            draw(u.label(f"在心里补出第 {index + 2} 段", size=18),
                 button("听下一段", lambda: hear("听听原话", compare, parts[index + 1])),
                 button("重听这一段", lambda: predict(index)), button("换种练法", menu))

        def compare():
            next_part = ([button("接着练", lambda: predict(index + 1))] if index + 2 < len(parts) else [])
            draw(u.label(parts[index], size=16, text_role="study"),
                 u.label(parts[index + 1], size=20, bold=True, text_role="study"),
                 *next_part, button("再补一次", lambda: predict(index)), button("换种练法", menu))

        hear(f"听第 {index + 1} 段，想想接下来怎么说", pause, parts[index])

    def check(value, reference, *, study=True):
        draw(u.label("与原题一致" if value == reference else "对照原题参考", size=16),
             u.label(reference, size=20, bold=True, text_role="study" if study else "ui"),
             button("重听整段", again), button("换种练法", menu))

    def choose():
        study = review.goal == "选回应"
        draw(u.label(review.cue, size=17),
             *(button(option, lambda s=option: check(s, review.reference, study=study), study=study)
               for option in choices()), button("重听整段", again))

    def arrange(draft=None):
        current = draft or {}
        used = current.get("used", ())
        controls = []
        if used:
            controls.append(u.label("　".join(current["parts"]), size=18, text_role="study"))
        if len(used) == len(bank):
            controls.append(button("核对顺序", lambda: check(current["answer"], "".join(review.order))))
        else:
            for i, text in enumerate(bank):
                if i in used:
                    continue
                block = button(text, lambda i=i: arrange(edit(current, i)), study=True)
                u.describe_android(block, f"第 {i + 1} 个词块，{text}")
                controls.append(block)
        if used:
            controls.extend((button("撤回一块", lambda: arrange(edit(current))),
                             button("重置", arrange)))
        controls.append(button("重听整段", lambda: hear(review.cue, lambda: arrange(current))))
        draw(u.label("按听到的顺序点选", size=16), *controls)

    return button("分段听练" if parts else "再听一遍练习", again)
