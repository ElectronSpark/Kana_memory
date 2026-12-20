"""Shared result typography; grading, revelation and scheduling stay in callers."""


def cloze_practice_hint(question, result):
    """Give one concrete next step, without inferring which gap caused an unreviewed combination."""
    from .multi_cloze import retained_alternatives, verified_slot_results
    if result.get("correct") is True and result.get("answered_text") == question.get("answer"):
        return None
    rows = verified_slot_results(question, result)
    if not rows:
        return None
    retained = retained_alternatives(question, rows)
    if result["correct"] is True:
        return "你的填法也正确。这里展示的是另一种填法。" if retained else None

    def wrong_slots(role):
        numbers = [str(i) for i, row in enumerate(rows, 1) if row["correct"] is False and row["role"] == role]
        return f"第 {'、'.join(numbers)} 空" if numbers else None

    target, background = wrong_slots("primary"), wrong_slots("background")
    if retained and (target or background):
        keep = "、".join(map(str, retained))
        check = "，再看".join(part for part in (target, background) if part)
        return f"核对{check}。第 {keep} 空可以保留你的选择。"
    if target and background:
        return f"先核对{target}，再看{background}。"
    if target:
        return f"{target}是本题要练的空。先对照示范核对这里的用法。"
    if background and result["primary_correct"] is True:
        return f"目标空已填对。对照示范，看看{background}在句中的用法。"
    if background:
        return f"{background}需核对。目标空暂不能判断。"
    return "这次无法定位到某一空。把整句和示范对照。"


def answer_text(question, answer=None):
    """Display structured answers as ordinary Japanese, never their encoding."""
    from .multi_cloze import is_cloze_question, answer_label
    if is_cloze_question(question):
        return answer_label(question, answer)
    return str(question.get('answer', '') if answer is None else answer)


def shown_answer(question, answer=None):
    """answer_text as a result page shows it: a Japanese answer carries kana on every kanji word.

    Design 11 section 7, rule 9 (result_readings): after the answer nothing is left to give away.
    A Chinese meaning is returned as it is. Display only; nothing stored uses this string.
    """
    return shown_text(question, answer_text(question, answer))


def shown_text(question, text):
    """An answer or an entered answer already in its display form, with kana when the answers are Japanese."""
    from .result_readings import annotate, answers_in_japanese
    return annotate(question, text) if isinstance(text, str) and answers_in_japanese(question) else text


def known_wrong_note(question, result):
    """The answer overlay's feedback for the known-wrong answer the learner typed, or "" (design 03).

    Only under a stored wrong verdict; read when the page is drawn, before the template's own feedback.
    The verdict and the stored question never change.
    """
    if not isinstance(result, dict) or result.get("correct") is not False:
        return ""
    from .answer_policy.source import known_wrong_feedback
    entered = result.get("answered_text", "")
    note = known_wrong_feedback(question, entered)
    if note:
        return note
    if question.get("kind") == "targeted_correction":
        from .question_kinds.grammar_production import correction_slot
        slot = correction_slot(question)
        if slot is not None and isinstance(entered, str) and entered.strip():
            return known_wrong_feedback(question, f"{slot[0]}{entered}{slot[2]}")
    return ""


def shown_explanation(question, explanation):
    """The explanation under a result, with kana on the Japanese words the question has readings for.

    A whole line that is exactly a text of the sentence annotations also takes that record's readings where
    the line has none (answer_furigana.explanation_line_segments; design 11 section 7, rule 9).
    """
    from .answer_furigana import explanation_line_segments
    from .result_readings import annotate_explanation
    return annotate_explanation(question, explanation, lambda line: explanation_line_segments(question, line))


def asked_text(question, explanation=""):
    """The Japanese the question was about, with kana, when the result page would not show it; else None.

    A meaning question's result shows a Chinese answer only, and a reading question's shows kana: the
    sentence or the word that was asked then appears here with its readings. Left out when the
    answer or a line of the explanation already is that text.
    """
    from .result_readings import annotate, answers_in_japanese, stimulus, text_contains_echo
    base = stimulus(question)
    if not base:
        return None
    shown = [str(explanation or "")]
    if answers_in_japanese(question):
        shown.append(answer_text(question))
    if question.get("kind") == "grammar_audio_meaning" and text_contains_echo(shown[0], question.get("audio_text")):
        return None
    if any(text_contains_echo(text, base) for text in shown):
        return None
    return annotate(question, base)


def distinct_explanation(explanation, answer):
    """Remove exact answer-only lines, retaining translations and explanations."""
    return "\n".join(line for line in str(explanation or "").splitlines()
                     if line.strip() != str(answer).strip()).strip()


def answer_furigana_block(app, question, answer=None, *, text_role, size, bold=False, reserved_width=0, **style):
    """The answer line of a result page: the answer's standard spelling with kana above its kanji words.

    Owner 2026-11-18 (answer_furigana): one format for the answer; the content's display form is looked
    up here, when the result is shown. Drawn by furigana_ui.cells_widget (one label when nothing has kana).
    size and text_role are the caller's: each page keeps the size its answer label had.
    reserved_width: horizontal dp reserved for an adjacent speaker button in the same row.
    Both imports stay inside: this module's other helpers are pure and are used without Toga.
    The pitch marks (answer_furigana.answer_pitch) follow the learner's switches; none without the app.
    """
    from .answer_furigana import answer_cells, answer_pitch
    from .furigana_ui import cells_widget
    pitch = answer_pitch(getattr(app, "store", None), getattr(app, "learning_store", None), question)
    return cells_widget(app, answer_cells(question, answer, pitch=pitch), size=size, text_role=text_role,
                        bold=bold, reserved_width=reserved_width, **style)


def entered_answer_row(u, text, *, text_role):
    width = (5 * 12 * 96 / 72 + 4) * u.font_scale()
    heading = u.label("我的回答：", size=12, color=u.MUTED, width=width)
    value = u.label(text, size=12, color=u.MUTED, flex=1, text_role=text_role)
    if getattr(u, "current_platform", None) == "android":
        u.mark_native_answer(heading, style="caption", size=14, weight=0)
        u.mark_native_answer(value, style="body", size=16)
    return u.row(heading, value)


def listening_evidence(app, ui, question):
    """Readings on the spoken Japanese, not on a translated answer option."""
    from .answer_furigana import furigana_cells, listening_line_spans
    from .result_readings import listening_words
    from .furigana_ui import cells_widget
    rows = []
    if question["input_mode"] == "choice":
        rows.append(ui.label(question["answer"], size=21, bold=True))
    pairs = listening_words(question)
    for i, line in enumerate(question["audio_text"].split("\n")):
        focus = i == question["bridge_focus"]
        if focus:
            rows.append(ui.label("听音依据", size=13, color=ui.MUTED))
        cells = furigana_cells(line, listening_line_spans(question, line, pairs))
        rows.append(cells_widget(app, cells, size=20 if focus else 16, bold=focus, text_role="study"))
    return ui.col(*rows)
