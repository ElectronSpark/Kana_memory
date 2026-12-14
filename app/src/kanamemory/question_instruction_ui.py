"""The short cue above a question's controls, with its Chinese hint under it."""
from .question_presentation import (
    CONTEXT_CHOICE, CONTEXT_WORD_BANK, has_public_prompt, prominent_instruction, question_presentation,
    kana_meaning_cue, response_instruction, writing_cue,
)

SHOW_HINT, HIDE_HINT = "中文提示", "收起提示"


def instruction_view(question, known_ids=None):
    """What a question page shows of the task: (cue, its text role, the Chinese hint, whether it is folded).

    The one place that decides it (question_presentation); the ordinary
    question page and the practice decks (design 12 N12) lay it out with
    instruction_layout. With known_ids, kanji words of the cue the learner has
    not learned carry inline kana (question_readings rule 8); the stored task
    is unchanged.
    """
    presentation = question_presentation(question)
    text, role = response_instruction(question, presentation)
    public = has_public_prompt(question)
    hint = presentation["folded_hint"]
    if public and not hint and (cue := kana_meaning_cue(question)):
        return cue, "ui", "", False
    if not public:
        from .question_kinds.grammar_audio_meaning import shown_before_answer
        if not shown_before_answer(question, text):
            text, role = "听句 · 选义", "ui"
        hint = ""
    if text and public and known_ids is not None:
        from .question_readings import instruction_label
        source = presentation["instruction"]
        if text == source:
            text = instruction_label(question, text, known_ids) or text
        elif source == question.get("task") and question.get("kind") in ("grammar_transform", "controlled_sentence_production"):
            annotated = instruction_label(question, source, known_ids)
            if annotated:
                rendered = writing_cue(question, source, annotated=annotated)
                if rendered:
                    text = rendered[0]
    return text, role, hint, bool(hint and presentation.get("fold_hint"))


def listening_choice_cue(question):
    """Repeat only a public question or a known action after the optional short reply."""
    text, _, _, _ = instruction_view(question)
    if question.get("kind") == "listening_comprehension":
        if text.startswith("听句子回答："):
            return "请选择 · " + text.removeprefix("听句子回答：")
        if text == "听句 · 选词义":
            return "现在选句中关键词的意思。"
    if question.get("kind") == "grammar_audio_meaning":
        if text == "听句 · 选读音":
            return "现在选听到的读音。"
        if text == "听句 · 选作用":
            return "现在选关键表达的作用。"
        if text == "听句 · 选义" or text.startswith("听句 · 选义 · "):
            return "现在选关键表达的意思。"
        if text.endswith("听录音，B 说的表达是什么意思？"):
            return "现在选 B 所说表达的意思。"
        if text == "听对话 · 选第二句的表达含义":
            return "现在选第二句中关键表达的意思。"
        # The optional reply can ask for a different detail (e.g. a number).
        # Return to the original speaker and goal without copying the scene.
        for suffix, cue in (
            ("听录音，A 想知道什么？", "请选择 · A 想知道什么？"),
            ("听录音，A 想做什么？", "请选择 · A 想做什么？"),
            ("听录音，B 的回答是什么意思？", "请选择 · B 的回答是什么意思？"),
        ):
            if text.endswith(suffix):
                return cue
    return "现在按原题选答案。"


def context_choice_help(question):
    """Control instructions only. Never look at the sentence, answers or hints."""
    if not has_public_prompt(question) or question.get("kind") != "vocab_context_choice":
        return None
    mode, task = question.get("input_mode", "choice"), question.get("task")
    if mode == "choice" and task == CONTEXT_CHOICE:
        return "读句子，选最合适的一项。点选后直接提交。"
    if mode == "multi_cloze" and task == CONTEXT_WORD_BANK:
        return "按编号选词，选完一处会跳到下一处。点编号可重选，填完再提交。"
    return None


def control_help(question, cue):
    """Explain only the visible controls. No example is drawn from the current exercise."""
    if not has_public_prompt(question) or question.get("requires_audio"):
        return None
    mode = question.get("input_mode")
    if mode == "multi_cloze":
        spec = question.get("multi_cloze")
        slots = spec.get("slots") if isinstance(spec, dict) else None
        if isinstance(slots, list) and 2 <= len(slots) <= 6 and cue == f"选填空 · {len(slots)} 处":
            return "点编号可以改填。「撤销 ②」只清空第 ② 处。填完再点提交。"
    if mode == "reorder" and question.get("kind") in ("grammar_reorder", "vocab_usage"):
        if cue == "重排 · 第一个词块已给出":
            return "句首已固定。依次点下方词块填空，文字相同的词块也各用一次。「撤回末项」只退回最后选的一块。"
        if cue in ("重排", "重排 · 不用变形"):
            return "按顺序点词块，排好后点提交。点错时用「撤回末项」退回最后一块。"
    return context_choice_help(question)


def instruction_layout(ui, view, *, operation_help=None, active=None, on_hint=None, on_instruction=None):
    """Widgets for an instruction_view: the public cue and the Chinese hint as a line under it.

    Only when the view says folded (a question the content marks as
    answerable from context) does the hint wait behind a button and leave the
    tree while it is closed. A formal answer page can record the first
    opening separately. Operation help never invokes that callback.
    """
    text, role, hint, folded = view
    children = []
    if text:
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

            style = dict(size=15, bold=True, color=ui.INK) if prominent_instruction(text) else dict(size=13, color=ui.MUTED)
            children.extend((ui.row(ui.label(text, **style, text_role=role, flex=1),
                                    ui.button("怎么答", toggle_help, compact=True, font_size=12)), body))
        elif prominent_instruction(text):
            children.append(ui.label(text, size=15, bold=True, color=ui.INK, text_role=role))
        else:
            children.append(ui.label(text, size=13, color=ui.MUTED, text_role=role))
    if hint and not folded:
        children.append(ui.label(hint, size=13, color=ui.MUTED))
    elif hint:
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
        children.extend((ui.button(SHOW_HINT, toggle, compact=True, font_size=12), holder))
    return children


def instruction_widgets(ui, question, known_ids=None, *, active=None, on_hint=None, on_instruction=None):
    """Widgets for the public cue and the Chinese hint under it (instruction_view laid out by instruction_layout)."""
    view = instruction_view(question, known_ids)
    return instruction_layout(ui, view,
                              operation_help=control_help(question, view[0]) if active else None, active=active,
                              on_hint=on_hint, on_instruction=on_instruction)
