"""Listen, tap and compare. These lesson-side actions never write a review."""
from __future__ import annotations

import random


def _beats(u, row, speak):
    view = u.col()
    beats = row["examples"]
    count = position = 0

    def render(_, *, reveal=False):
        nonlocal position, count
        label, audio = beats[position]
        view.clear()
        if reveal:
            total = len(label.split("・"))
            view.add(u.label(f"你点了 {count} 下 · 共 {total} 拍", size=16, bold=True))
            view.add(u.label(label, size=22, text_role="study"))
            view.add(u.button("换一个词", change, compact=True))
        else:
            view.add(u.label("听完跟着点，每拍一下。", size=15))
            view.add(u.row(u.button("听一听", lambda w: speak(audio), flex=1),
                           u.button(f"点拍子 · {count}", tap, flex=1)))
            view.add(u.row(u.button("重置", reset, compact=True, flex=1),
                           u.button("核对", lambda w: render(w, reveal=True), compact=True, flex=1)))

    def change(widget):
        nonlocal position
        position = (position + 1) % len(beats)
        reset(widget)

    def tap(widget):
        nonlocal count
        count += 1
        widget.text = f"点拍子 · {count}"

    def reset(widget):
        nonlocal count
        count = 0
        render(widget)

    render(None)
    return view


def _check(u, check, speak):
    audio, answer, other, explanation = check
    panel = u.col()
    choices = [answer, other]
    random.shuffle(choices)

    def finish(value):
        panel.clear()
        if value is not None:
            panel.add(u.label("答对了" if value == answer else "再听听", bold=True))
        panel.add(u.label(explanation, size=16))
        panel.add(u.button("再听一次", lambda w: speak(audio), compact=True))

    def start(widget):
        panel.clear()
        panel.add(u.row(*(u.button(text, lambda w, v=text: finish(v), flex=1, multiline=True,
                                   text_role="study") for text in choices)))
        panel.add(u.row(u.button("重听", lambda w: speak(audio), compact=True, flex=1),
                        u.button("不知道", lambda w: finish(None), compact=True, flex=1)))
        speak(audio)

    panel.add(u.button("听一听，选一选", start, compact=True))
    return panel


def card(u, row, speak, *, beats=False):
    body = u.col()
    if beats and speak:
        body.add(_beats(u, row, speak))
    if row.get("check") and speak:
        body.add(_check(u, row["check"], speak))
    if row.get("check") and speak:
        body.add(fold(u, "发音提示", lambda: u.label(row["tip"], size=17)))
    else:
        body.add(u.label(row["tip"], size=17))
    samples = row["examples"]
    if not speak or beats:
        return body
    if samples:
        caption = "听词音 · 轻重随语音而变" if row.get("mode") == "demo" else "点读示范"
        body.add(u.label(caption, size=13, color=u.MUTED))
    width = 5 if len(samples) >= 5 and all(len(label) == 1 for label, _ in samples[:5]) else 2
    for i in range(0, len(samples), width):
        body.add(u.row(*(u.button(label, lambda w, text=text: speak(text), multiline=True, flex=1,
                                  text_role="study") for label, text in samples[i:i + width])))
    return body


def first_example(u, item, **reading_options):
    """Show the authored illustration that a sound lesson refers to before expanding its text."""
    from .card_quote_readings import CardReadings
    from .structured_lessons import lesson_view
    from .structured_lesson_ui import block_widget

    blocks = lesson_view(item).get("blocks", ())
    if not blocks or blocks[0].get("kind") not in {"pitch", "pitch_sequence", "pattern", "flow"}:
        return None
    return block_widget(u, blocks[0], readings=CardReadings(item.get("id"), **reading_options))


def fold(u, caption, build, *, preview=None):
    panel = u.col()
    sample = u.col(preview) if preview is not None else None

    def toggle(widget):
        if panel.children:
            panel.clear()
            if sample is not None:
                sample.add(preview)
            widget.text = caption
        else:
            panel.add(build())
            if sample is not None:
                sample.clear()
            widget.text = "收起" + caption

    button = u.button(caption, toggle, compact=True)
    return u.col(sample, button, panel) if sample is not None else u.col(button, panel)


def links(u, item, speak):
    from .sound_lessons import linked
    return [fold(u, "听读 · " + row["title"], lambda r=row: card(u, r, speak))
            for row in linked(item)]
