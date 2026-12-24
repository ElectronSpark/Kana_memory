"""The short cue above a question's controls, with its Chinese hint under it."""
from .question_control_help import (
    context_choice_help as context_choice_help, control_help as control_help, instruction_view as instruction_view,
    listening_choice_cue as listening_choice_cue, single_gap_help as single_gap_help,
)
from .question_presentation import prominent_instruction, response_operation

SHOW_HINT, HIDE_HINT = "中文提示", "收起提示"


def reading_editor_by_prompt(ui, question):
    """Keep the Android reading editor next to the prompt in every input mode."""
    return (getattr(ui, "current_platform", None) == "android"
            and question.get("input_mode") in ("text", "typing", "free_text")
            and (question.get("kind") == "vocab_reading"
                 or (question.get("kind") == "vocab_usage" and response_operation(question) == "word_reading")))


def question_answer_space(ui, question, *targets):
    if reading_editor_by_prompt(ui, question):
        # A flex spacer would first lower the editor, then collapse on focus.
        # The scroll container still reveals a covered editor on short screens.
        return []
    return ui.answer_space(*targets)


def instruction_layout(ui, view, *, operation_help=None, active=None, on_hint=None, on_instruction=None,
                       typed_gap=False):
    """Widgets for an instruction_view: the public cue and the Chinese hint as a line under it.

    Only when the view says folded (a question the content marks as
    answerable from context) does the hint wait behind a button and leave the
    tree while it is closed. A formal answer page can record the first
    opening separately. Operation help never invokes that callback.
    """
    text, role, hint, folded = view
    android = getattr(ui, "current_platform", None) == "android"
    compact_gap = typed_gap and android
    prominent = prominent_instruction(text)
    format_cue = ""
    target_cue = compact_gap and hint and not folded
    if compact_gap and text.partition(" · ")[0] == "补一处":
        text = text.partition(" · ")[2]
    if target_cue:
        text, format_cue, hint = hint, text, ""
        role = "ui"
    children = []
    hint_button = None
    if hint and folded:
        holder = ui.col()
        line = ui.label(hint, size=13, color=ui.MUTED)

        def toggle(widget=None, **kwargs):
            if active and not active():
                return
            if line in holder.children:
                holder.remove(line)
                widget.text = SHOW_HINT
            elif on_hint is None or on_hint():
                holder.add(line)
                widget.text = HIDE_HINT

        hint_style = dict(width=88, height=48, multiline=True) if android else {}
        hint_button = ui.button(SHOW_HINT, toggle, compact=True, font_size=12, **hint_style)
        if android:
            from .ui_components import mark_native_answer
            mark_native_answer(hint_button, style="answer_help", size=12)
    if text or (compact_gap and operation_help and active):
        if target_cue:
            cue_style = dict(size=18 if len(text) > 14 else 20, bold=True, color=ui.INK)
        elif prominent:
            cue_style = dict(size=15, bold=True, color=ui.INK)
        else:
            cue_style = dict(size=13, color=ui.MUTED)
        if operation_help and active:
            body = ui.col()
            if on_instruction:
                on_instruction(False)

            def toggle_help(widget):
                if not active():
                    return
                if body.children:
                    body.clear()
                    widget.text = "怎么答"
                else:
                    body.add(ui.label(operation_help, size=14))
                    widget.text = "收起说明"
                    if on_instruction:
                        on_instruction(True)

            # Android wraps text at the allocated width. An unsized button
            # beside a flex label would get zero width, even when enabled.
            cue = [ui.label(text, **cue_style, text_role=role, flex=1)] if text else []
            help_style = dict(width=88, height=48, multiline=True) if android else {}
            button = ui.button("怎么答", toggle_help, compact=True, font_size=12, **help_style)
            if android:
                from .ui_components import mark_native_answer
                mark_native_answer(button, style="answer_help", size=12)
                if hint_button is not None and role == "ui" and len(text) <= 7:
                    cue.append(hint_button)
                    hint_button = None
            children.append(ui.row(*cue, button))
            if format_cue:
                children.append(ui.label(format_cue, size=13, color=ui.MUTED, text_role=role))
            children.append(body)
        else:
            children.append(ui.label(text, **cue_style, text_role=role))
            if format_cue:
                children.append(ui.label(format_cue, size=13, color=ui.MUTED, text_role=role))
    if hint and not folded:
        children.append(ui.label(hint, size=13, color=ui.MUTED))
    elif hint:
        if hint_button is not None:
            children.append(hint_button)
        children.append(holder)
    return children


def instruction_widgets(ui, question, known_ids=None, *, active=None, on_hint=None, on_instruction=None,
                        offer_help=True):
    """Widgets for the public cue and the Chinese hint under it (instruction_view laid out by instruction_layout)."""
    view = instruction_view(question, known_ids)
    return instruction_layout(ui, view,
                              operation_help=control_help(question, view[0]) if active and offer_help else None,
                              active=active,
                              on_hint=on_hint, on_instruction=on_instruction)
