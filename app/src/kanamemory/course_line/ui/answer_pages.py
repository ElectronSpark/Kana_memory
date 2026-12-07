"""The result of a course answer (作答结果) and its detail page (design 13 C4): a display model and one action
callback in, the page's children out.

Each function returns the children in the order and with the sizes, colours
and flags the page has; the outer layer hands them to screen() with the
model's page name and title. What shared builders make from the app (the
answer's control and its speaker, the near-miss block, the learner's notes,
the detail page's rows) is handed in already built and stands where the page
has it. Every button hands its AnswerAction to ``on_action(action, button)``
(button: the pressed control). The pages keep no state, see no app object,
store or service, and decide nothing the model does not carry.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

import kanamemory.ui_components as u
from kanamemory.answer_feedback import build_answer_feedback
from kanamemory.answer_result_ui import entered_answer_row
from kanamemory.example_highlight import configure_example_text
from ..answer_display import AnswerButton, DetailModel, FeedbackModel
from ..answer_model import AnswerAction

OnAction = Callable[[AnswerAction, object], object]


def _button(button: AnswerButton, on_action: OnAction, **style):
    action = button.action
    return u.button(button.caption, lambda widget: on_action(action, widget), **style)


def _extra_option_notes_row(text: str):
    count = len([line for line in text.splitlines() if line.strip()])
    title = f"其他选项说明（{count} 项）"
    body = u.col()
    opened = False

    def toggle(widget=None, **kwargs):
        nonlocal opened
        opened = not opened
        body.clear()
        if opened:
            body.add(u.label(text, size=14, color=u.MUTED))
        trigger.text = title + (" ▾" if opened else " ▸")

    trigger = u.button(title + " ▸", toggle, compact=True, multiline=True,
                       font_size=12, color=u.MUTED, margin_bottom=2)
    row = u.col(trigger, body, margin_bottom=4)
    row._extra_option_notes = True
    return row


def _apply_highlights(widget, highlights) -> None:
    """Apply target-span emphasis when offsets still match ``widget.text`` (desktop wrap may insert newlines)."""
    if not highlights:
        return
    text = str(widget.text)
    if all(0 <= h["start"] < h["end"] <= len(text) and text[h["start"]:h["end"]] == h["quote"] for h in highlights):
        configure_example_text(widget, highlights)


def feedback_page(model: FeedbackModel, *, answer, speaker, notes: Sequence, on_action: OnAction,
                  near_miss=None) -> list:
    """作答结果: the verdict, the answer (with its speaker beside it when there is one), the Japanese that was
    asked, the line about teaching first, the entered answer (unless replaced by near_miss), the pitch judge's
    remark, any known-wrong note, any near-miss block, the explanation, any per-option notes, the learner's
    notes, 问 AI and 详细 at the right, why the answer does not count, and the rating buttons in two rows — or
    保存并继续 alone. When ``model.reduced`` is True (probe-first), only the verdict and the four ratings."""
    if model.reduced:
        children = [build_answer_feedback(model.result)]
        if model.answer_text:
            answer_label = u.label(model.answer_text, size=22, bold=True, text_role=model.answer_role,
                                   **({"flex": 1} if speaker else {}))
            children.append(u.row(answer_label, speaker) if speaker else answer_label)
        elif speaker is not None:
            children.append(u.row(speaker))
        if model.reduced_note:
            children.append(u.label(model.reduced_note, size=13, color=u.MUTED))
        children.extend([
            u.row(*[_button(button, on_action, flex=1, multiline=True) for button in model.ratings[:2]]),
            u.row(*[_button(button, on_action, flex=1, multiline=True) for button in model.ratings[2:]])])
        return children
    children = [build_answer_feedback(model.result, structure_error=model.structure_error),
                u.row(answer, speaker) if speaker else answer]
    if model.asked:
        asked_kwargs = {"size": 15, "color": u.MUTED, "text_role": model.asked_role}
        if model.asked_highlights:
            asked_kwargs["wrap"] = False
        asked_label = u.label(model.asked, **asked_kwargs)
        _apply_highlights(asked_label, model.asked_highlights)
        children.append(asked_label)
    if model.needs_teaching is not None:
        children.append(u.label(model.needs_teaching, size=14, color=u.MUTED))
    if model.entered_shown is not None and near_miss is None:
        children.append(entered_answer_row(u, model.entered_shown, text_role=model.answer_role))
    if model.diagnosis is not None:
        children.append(u.label(model.diagnosis, size=13, color=u.MUTED))
    if model.known_wrong is not None:
        children.append(u.label(model.known_wrong))
    if near_miss is not None:
        children.append(near_miss)
    if model.explanation is not None:
        exp_label = u.label(model.explanation)
        _apply_highlights(exp_label, model.explanation_highlights)
        children.append(exp_label)
    if model.option_notes is not None:
        children.append(u.label(model.option_notes, size=14, color=u.MUTED))
    if model.extra_option_notes is not None:
        children.append(_extra_option_notes_row(model.extra_option_notes))
    children.extend(notes)
    children.append(u.row(u.col(flex=1),
                          _button(model.tutor, on_action, compact=True, width=72, font_size=12),
                          _button(model.detail, on_action, compact=True, width=72, font_size=12)))
    if model.unresolved is not None:
        children.append(u.label(model.unresolved, size=13, color=u.MUTED))
    if model.ratings is not None:
        children.extend([u.row(*[_button(button, on_action, flex=1, multiline=True) for button in model.ratings[:2]]),
                         u.row(*[_button(button, on_action, flex=1, multiline=True) for button in model.ratings[2:]])])
    else:
        children.append(_button(model.save, on_action, primary=True))
    return children


def feedback_detail_page(model: DetailModel, *, rows: Sequence, on_action: OnAction) -> list:
    """详细: the lesson's title, the handed-in rows, 返回结果."""
    return [u.label(model.item_title, size=22, text_role=model.title_role),
            *rows,
            _button(model.back, on_action, primary=True)]
