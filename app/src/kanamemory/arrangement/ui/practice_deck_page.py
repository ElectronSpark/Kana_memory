"""The practice deck's pages and the UI8 result rows (design 12 E5, UI8; a page under design 13 C4).

Input: display models (DeckQuestionModel, DeckResultModel, DeckEndModel,
PracticeResultModel) and callbacks; output: widgets for the caller's screen()
(header 练习). Display state only: the typed text and whether a self-check
answer has been shown. Nothing here judges, records or decides the next page:
on_answer(text), on_reveal(), on_self_check(knew), on_next(), on_leave() and
on_finish() go to the wiring, which asks the deck service. No rating is ever
offered; a miss reads 稍后再练一次 (the model's words).
"""
from __future__ import annotations

from collections.abc import Callable

import kanamemory.ui_components as u
from kanamemory.furigana_ui import cells_widget
from ..display import (DECK_ANSWER_PREFIX, DECK_REORDER_EMPTY, DeckEndModel, DeckQuestionModel, DeckResultModel,
                       PracticeResultModel, is_prominent_cue)
from ..model import DeckAnswerMode


def _answer(line: str, cells, *, size: int):
    """The answer line: with cells (a course answer), 答案： then the standard spelling with kana above it."""
    if not line or not callable(cells):
        return u.label(line, size=size, text_role="study")
    shown = tuple(cells())
    if not any(cell[1] or cell[2:] for cell in shown):   # (surface, kana) or (surface, kana, pitch)
        widget = u.label(DECK_ANSWER_PREFIX + "".join(cell[0] for cell in shown), size=size,
                         text_role="study")
        widget._answer_cells = shown
        return widget
    return u.col(u.label(DECK_ANSWER_PREFIX, size=14, color=u.MUTED, margin_bottom=2),
                 cells_widget(None, shown, size=size, margin_bottom=0), margin_bottom=8)


SHOW_HINT, HIDE_HINT = "中文提示", "收起提示"   # the question page's captions (question_instruction_ui)


def _cue_rows(view) -> list:
    """A task's view (cue, its text role, the Chinese hint, folded) as the question page lays it out (design 12
    N12; question_instruction_ui.instruction_layout, whose captions and sizes it keeps): the cue, then the
    hint as a line under it, or behind 中文提示 when folded. What is visible is decided by the view."""
    text, role, hint, folded = view
    if not text:
        rows = []
    elif is_prominent_cue(text):
        rows = [u.label(text, size=15, bold=True, color=u.INK, text_role=role)]
    else:
        rows = [u.label(text, size=13, color=u.MUTED, text_role=role)]
    if hint and not folded:
        rows.append(u.label(hint, size=13, color=u.MUTED))
    elif hint:
        holder, line = u.col(), u.label(hint, size=13, color=u.MUTED)

        def toggle(widget=None, **kwargs):
            if line in holder.children:
                holder.remove(line)
                widget.text = SHOW_HINT
            else:
                holder.add(line)
                widget.text = HIDE_HINT
        rows.extend((u.button(SHOW_HINT, toggle, compact=True, font_size=12), holder))
    return rows


def practice_result_rows(model: PracticeResultModel, *, on_continue: Callable[[], object] | None = None) -> list:
    """The verdict, the further sentences and, with ``on_continue``, the one button that goes on."""
    rows = []
    if u.current_platform == "android":
        if model.self_check:
            rows.append(u.label("自核 · 已记住" if model.correct else "自核 · 还需要练习", size=18, bold=True))
        else:
            from kanamemory.answer_feedback import build_answer_feedback
            rows.append(build_answer_feedback({"correct": model.correct, "revealed": model.assisted},
                                              distinguish_reveal=True))
    elif model.verdict:
        rows.append(u.label(model.verdict, size=18, bold=True, color=u.GREEN if model.correct else u.INK))
    rows.extend(u.label(line, size=14) for line in model.lines)
    if on_continue is not None:
        rows.append(u.button(model.continue_caption, lambda widget: on_continue(), primary=True))
    return rows


class ListeningPanel:
    """Keep response controls out of the widget tree until the stimulus finishes."""

    def __init__(self):
        self.heard = False
        self.status = u.label("先听题目，播放完成后可作答。", size=13, color=u.MUTED)
        self.body = u.col()
        self.responses = []
        self.field = None

    def widgets(self, responses, retry, skip):
        self.responses = responses
        self.body.add(u.button("跳过听力", lambda w: skip(), compact=True))
        return [u.prompt_replay(lambda w: retry()), self.status, self.body]

    def completed(self, success):
        if not success:
            self.status.text = "重听未完成，可重试。" if self.heard else "播放未完成，可重试或跳过听力。"
            return
        self.status.text = ""
        if not self.heard:
            self.heard = True
            u.sync_children(self.body, self.responses)
            if self.field is not None:
                u.focus_answer(self.field, lambda: self.heard and self.field in self.body.children)


class _QuestionForm:
    """One question: options, a text field or the self-check steps; holds only what is on the screen."""

    def __init__(self, model: DeckQuestionModel, *, on_answer: Callable[[str], object],
                 on_reveal: Callable[[], object], on_self_check: Callable[[bool], object],
                 on_play: Callable[[str], object] | None, on_leave: Callable[[], object]):
        self._model = model
        self._on_answer, self._on_reveal, self._on_self_check = on_answer, on_reveal, on_self_check
        self._on_play, self._on_leave = on_play, on_leave
        self._self_check = u.col()
        self.field = None
        self._used: list[int] = []
        self._block_buttons: list[tuple[int, object]] = []
        self._reorder_line = None
        self._undo_button = None
        self._submit_button = None

    def widgets(self, *, listening=None, skip=None) -> list:
        model = self._model
        rows = [u.label(model.progress, size=12, color=u.MUTED)]
        if model.note:
            rows.append(u.label(model.note, size=13, color=u.MUTED))
        if model.cue is not None:
            # Design 12 N12: the task as the ordinary question page shows it (short cue, gloss or fold).
            rows.extend(_cue_rows(model.cue()))
        elif model.task:
            rows.append(u.label(model.task, size=14))
        cued_reorder = listening is None and model.mode is DeckAnswerMode.REORDER and callable(model.reorder_prompt)
        if cued_reorder:
            self._reorder_line = u.label(model.reorder_prompt(()), size=20, text_role="study")
            rows.append(self._reorder_line)
        elif listening is None:
            # Design 12 N12: the prompt as the ordinary question page draws it (readings, emphasised target);
            # a view that gives None (or none given): the prompt as a plain label.
            drawn = model.prompt_view() if model.prompt_view is not None else None
            rows.extend([u.label(model.prompt, size=22, text_role="study")] if drawn is None else drawn)
        if listening is None and model.audio_text and self._on_play is not None:
            rows.append(u.button(model.play_caption, lambda widget: self._on_play(model.audio_text)))
        start = len(rows)
        if model.mode is DeckAnswerMode.CHOICE:
            rows.extend(u.button(option, lambda widget, value=option: self._on_answer(value), text_role="study")
                        for option in model.options)
            u.choice_bank(rows[start:])
            targets = rows[start:]
            rows.append(u.button(model.reveal_caption, lambda widget: self._on_reveal()))
        elif model.mode is DeckAnswerMode.REORDER:
            labels = dict(model.option_labels)
            if not cued_reorder:
                self._reorder_line = u.label(DECK_REORDER_EMPTY, size=20, text_role="ui")
                rows.append(self._reorder_line)
            for index, option in enumerate(model.options):
                if index == model.reorder_cue_index:
                    continue
                button = u.button(labels.get(option, option),
                                  lambda widget, i=index: self._add_block(i), text_role="study")
                self._block_buttons.append((index, button))
                rows.append(button)
            self._undo_button = u.button(model.undo_caption, lambda widget: self._undo_block())
            self._undo_button.enabled = False
            self._submit_button = u.button(model.submit_caption, lambda widget: self._submit_reorder(), primary=True)
            targets = [self._submit_button]
            self._refresh_reorder()
            rows.extend([self._undo_button, self._submit_button,
                         u.button(model.reveal_caption, lambda widget: self._on_reveal())])
        elif model.mode is DeckAnswerMode.TEXT:
            self.field = u.toga.TextInput(placeholder=model.input_hint, style=u.text_style(font_size=18, margin_bottom=8))
            self._input_status = u.label("", size=12, color=u.MUTED)
            u.announce_changes(self._input_status)
            u.bind_enter_submit(self.field, lambda widget: self._submit())
            if listening is None:
                u.focus_answer(self.field, lambda: True)
            else:
                listening.field = self.field
            submit = u.button(model.submit_caption, lambda widget: self._submit(), primary=True)
            targets = [submit]
            u.bind_keyboard_companion(self.field, submit)
            rows.extend([self.field, self._input_status, submit,
                         u.button(model.reveal_caption, lambda widget: self._on_reveal())])
        else:
            self._self_check.add(u.button(model.show_answer_caption, lambda widget: self._show_answer(), primary=True))
            rows.append(self._self_check)
            targets = [self._self_check]
        if listening is not None:
            rows[start:] = listening.widgets(rows[start:], lambda: self._on_play(model.audio_text), skip)
            targets = [listening.body]
        rows[start:start] = u.answer_space(*targets)
        rows.append(u.button(model.leave_caption, lambda widget: self._on_leave()))
        return rows

    def _refresh_reorder(self) -> None:
        model = self._model
        parts = [model.options[i] for i in self._used]
        if callable(model.reorder_prompt):
            self._reorder_line.text = model.reorder_prompt(parts)
        else:
            labels = dict(model.option_labels)
            self._reorder_line.text = "".join(labels.get(part, part) for part in parts) or DECK_REORDER_EMPTY
        for index, button in self._block_buttons:
            button.enabled = index not in self._used
        if self._undo_button is not None:
            self._undo_button.enabled = bool(self._used)
        if model.reorder_all_required or (callable(model.reorder_prompt) and model.reorder_cue_index is not None):
            remaining = len(self._block_buttons) - len(self._used)
            self._submit_button.enabled = not remaining
            self._submit_button.text = (f"{model.submit_caption}（还差 {remaining} 块）"
                                        if remaining else model.submit_caption)

    def _add_block(self, index: int) -> None:
        if index in self._used or not 0 <= index < len(self._model.options):
            return
        self._used.append(index)
        self._refresh_reorder()

    def _undo_block(self) -> None:
        if not self._used:
            return
        self._used.pop()
        self._refresh_reorder()

    def _submit_reorder(self) -> None:
        if self._submit_button.enabled is False:
            return
        self._on_answer("".join(self._model.options[i] for i in self._used))

    def _submit(self) -> None:
        if not u.defer_composing_submission(self.field, self._input_status):
            self._on_answer(str(self.field.value or ""))

    def _show_answer(self) -> None:
        self._self_check.clear()
        self._self_check.add(_answer(self._model.answer, self._model.answer_cells, size=20),
                             u.button(self._model.self_right_caption, lambda widget: self._on_self_check(True),
                                      primary=True),
                             u.button(self._model.self_wrong_caption, lambda widget: self._on_self_check(False)))


def deck_question_page(model: DeckQuestionModel, *, on_answer: Callable[[str], object],
                       on_reveal: Callable[[], object], on_self_check: Callable[[bool], object],
                       on_leave: Callable[[], object], on_play: Callable[[str], object] | None = None,
                       listening: ListeningPanel | None = None, on_skip: Callable[[], object] | None = None) -> list:
    """One deck question; the caller shows it under model.header."""
    return _QuestionForm(model, on_answer=on_answer, on_reveal=on_reveal, on_self_check=on_self_check,
                         on_play=on_play, on_leave=on_leave).widgets(listening=listening, skip=on_skip)


def deck_result_page(model: DeckResultModel, *, on_next: Callable[[], object],
                     on_leave: Callable[[], object],
                     on_play: Callable[[str], object] | None = None) -> list:
    """The result of one deck answer: UI8 result, the answer (with speaker when audio exists) and explanation."""
    rows = practice_result_rows(model.result)
    speaker = (u.speaker_button(lambda widget=None: on_play(model.audio_text), model.play_caption)
               if model.audio_text and on_play is not None else None)
    if model.answer_line:
        answer = _answer(model.answer_line, model.answer_cells, size=18)
        rows.append(u.row(answer, speaker) if speaker is not None else answer)
    elif speaker is not None:
        rows.append(u.row(speaker))
    if model.explanation:
        rows.append(u.label(model.explanation, size=14, color=u.MUTED))
    actions = []
    if model.next_caption:   # none after the last question when the mode cannot serve more (design 12 N13)
        actions.append(u.button(model.next_caption, lambda widget: on_next(), primary=True))
    actions.append(u.button(model.leave_caption, lambda widget: on_leave()))
    rows.extend([*u.answer_space(actions[0]), *actions])
    return rows


def deck_end_page(model: DeckEndModel, *, on_finish: Callable[[], object]) -> list:
    """The end of a deck."""
    return [u.label(model.title, size=20, bold=True), u.label(model.summary, size=15),
            u.button(model.finish_caption, lambda widget: on_finish(), primary=True)]
