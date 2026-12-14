"""The result of a course answer (作答结果) and its detail page (design 13 C4): a display model and one action
callback in, the page's children out.

Each function returns the children in the order and with the sizes, colours
and flags the page has; the outer layer hands them to screen() with the
model's page name and title. What shared builders make from the app (the
answer's control and its speaker, the near-miss block, the learner's notes,
the detail page's rows) is handed in already built and stands where the page
has it. Course actions go through ``on_action(action, button)``. Temporary
recall controls only change the visible rows and never see the app or store.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

import kanamemory.ui_components as u
from kanamemory.answer_feedback import build_answer_feedback
from kanamemory.answer_result_ui import entered_answer_row
from kanamemory.example_highlight import configure_example_text
from ..answer_display import RECHECK_SAVED, AnswerButton, DetailModel, FeedbackModel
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


def _recall_panel(model, result_rows, after_hint, listen_recall, on_cover):
    """Temporarily replace all answer-bearing rows. The original save action stays on the result."""
    meaning = model.meaning_recheck
    spelling = model.spelling_recheck
    focus = "写法" if spelling else meaning.focus if meaning and meaning.focus else "词义"
    quick = meaning or spelling or model.expression_reading
    checks = (quick,) if quick else model.substitution_checks
    panel = u.col()

    def restore(widget=None):
        if widget is not None and widget not in panel.children:
            return
        if widget is not None and on_cover:
            on_cover(False)
        panel.clear()
        caption = (f"再想{focus}" if meaning or spelling else "再试读音" if quick else
                   "练本课读音" if checks and checks[0].focus == "本课读音" else
                   "练假名写法" if checks and checks[0].focus == "假名写法" else
                   "只练错处" if checks else "遮住答案再想一次")
        if (meaning or spelling) and listen_recall is not None:
            def launch(_widget, action):
                if actions in panel.children:
                    action(actions)

            actions = u.row(u.button(caption, lambda w: launch(w, start), compact=True, flex=1),
                            u.button("听音回想", lambda w: launch(w, listen), compact=True, flex=1))
        else:
            actions = u.button(caption, start if checks else hide, compact=True)
        panel.add(*result_rows[:after_hint], actions, *result_rows[after_hint:])

    def listen(_widget):
        if on_cover:
            on_cover(True)
        panel.clear()

        def visible():
            return replay in panel.children

        def play(_button):
            if visible():
                listen_recall(visible)

        replay = u.button("重听", play, compact=True)
        hint = "听这个词，想想原句里的写法" if spelling else "听这个词，想想本课的意思"
        panel.add(u.label(f"{hint}（不计分）", size=16), replay,
                  u.button("看题面", start, primary=True), u.button("返回结果", restore, compact=True))
        play(replay)

    def start(widget):
        if widget not in panel.children:
            return
        if on_cover:
            on_cover(True)
        if quick:
            panel.clear()
            cue = "先想" + quick.title.removeprefix("选") if meaning or spelling else "先在心里读一遍"
            panel.add(u.label(f"{cue}（不计分）", size=16),
                      u.label(quick.sentence, size=21, text_role="study"),
                      u.button("看选项", options, primary=True),
                      u.button("返回结果", restore, compact=True))
        else:
            practice(0)

    def options(widget):
        if widget in panel.children:
            practice(0)

    def recall_again(widget):
        if widget not in panel.children:
            return
        panel.clear()
        scope = quick.title.removeprefix("选") if focus in ("理由", "用法", "差异") else f"刚才的{focus}"
        panel.add(u.label(f"不看选项，回想{scope}（不计分）", size=16),
                  u.label(quick.sentence, size=21, text_role="study"),
                  u.button(f"核对{focus}", reveal_again, primary=True),
                  u.button("返回结果", restore, compact=True))

    def reveal_again(widget):
        if widget not in panel.children:
            return
        panel.clear()
        panel.add(u.label(quick.sentence, size=21, text_role="study"),
                  u.label(quick.solution, size=21, text_role="study"),
                  u.button("返回结果", restore, primary=True))

    def practice(index):
        check = checks[index]

        def choose(widget, value):
            if widget not in panel.children:
                return
            panel.clear()
            verdict = "选对了" if value == check.answer else (
                f"再看一遍{focus}" if meaning else "本课读作" if check.focus == "本课读音" else f"这里用「{check.answer}」")
            panel.add(u.label(verdict, size=16), u.label(check.solution, size=21, text_role="study"))
            if spelling and value != check.answer and check.contrast_note:
                panel.add(u.label(check.contrast_note, size=15))
            if index + 1 < len(checks):
                panel.add(u.button("再练句尾", advance, primary=True))
            elif (meaning or spelling) and value != check.answer:
                panel.add(u.button(f"遮住{focus}再想一次", recall_again, compact=True))
            elif model.recall_prompt:
                panel.add(u.button("遮住答案再想一次", hide, compact=True))
            panel.add(u.button("返回结果", restore))

        def advance(widget):
            if widget in panel.children:
                practice(index + 1)

        panel.clear()
        step = f"{index + 1}/{len(checks)} · " if len(checks) > 1 else ""
        panel.add(u.label(f"{step}{check.title}（不计分）", size=16),
                  u.label(check.sentence, size=21, text_role="study"),
                  *(u.button(value, lambda widget, v=value: choose(widget, v), multiline=bool(meaning or spelling))
                    for value in check.options),
                  u.button("返回结果", restore, compact=True))

    def hide(widget):
        if widget not in panel.children:
            return
        if on_cover:
            on_cover(True)
        task, sentence = model.recall_prompt
        panel.clear()
        panel.add(u.label(task, size=16),
                  u.label(sentence, size=21, text_role="study"),
                  u.label("在心里答一次，核对后再继续。这次不计分。", size=14, color=u.MUTED),
                  u.button("核对并返回结果", restore, primary=True))

    restore()
    return panel


def feedback_page(model: FeedbackModel, *, answer, speaker, notes: Sequence, on_action: OnAction,
                  near_miss=None, entered_speaker=None, replays=(), chunks=None, listen_recall=None,
                  on_cover=None, on_recheck=None) -> list:
    """作答结果: the verdict, the answer (with its speaker beside it when there is one), the Japanese that was
    asked, the line about teaching first, the entered answer (unless replaced by near_miss), the pitch judge's
    remark and suggested check, any known-wrong note, any near-miss block, the explanation, any per-option
    notes, the learner's notes, 问 AI and 详细 at the right, why the answer does not count, and the rating buttons — or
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
    children = [build_answer_feedback(model.result, structure_error=model.structure_error, distinguish_reveal=True),
                u.row(answer, speaker) if speaker else answer]
    if reply := model.reply_label:
        children.append(u.label(f"看选项前的短答 · {reply}。本题按选择计分。", size=14, color=u.MUTED))
        if model.reply_example:
            prompt, example = model.reply_example
            body = u.col()

            def toggle_example(widget):
                if body.children:
                    body.clear()
                    widget.text = "查看短答示例"
                else:
                    body.add(u.label(prompt, size=15), u.label(example, size=17, text_role="study"))
                    widget.text = "收起短答示例"

            children.extend((u.button("查看短答示例", toggle_example, compact=True), body))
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
    # A concrete correction already tells the learner where to look.
    if model.practice_hint is not None and near_miss is None and not model.known_wrong:
        children.append(u.label(model.practice_hint, size=13, color=u.MUTED))
    after_hint = len(children)
    if model.known_wrong is not None:
        children.append(u.label(model.known_wrong))
        after_hint = len(children)
    if near_miss is not None:
        children.append(near_miss)
    if entered_speaker is not None:
        children.append(entered_speaker)
    for start in range(0, len(replays), 2):
        children.append(u.row(*(u.button(f"听第 {i + 1} 段", play, flex=1, compact=True)
                                for i, play in enumerate(replays[start:start + 2], start))))
    if chunks:
        target, parts, together = chunks
        panel = u.col()

        def toggle(widget):
            if panel.children:
                panel.clear()
                widget.text = "分拍听读"
                return
            widget.text = "收起分拍"
            panel.add(u.label(target, size=17, text_role="study"))
            for i, (caption, play) in enumerate(parts, 1):
                panel.add(u.row(u.label(caption, size=16, flex=1, text_role="study"),
                                u.button(f"听第 {i} 组", play, compact=True)))
            panel.add(u.button("分组连听", together, compact=True))

        children.extend([u.button("分拍听读", toggle, compact=True), panel])
    if model.explanation is not None:
        exp_label = u.label(model.explanation)
        _apply_highlights(exp_label, model.explanation_highlights)
        children.append(exp_label)
    if model.option_notes is not None:
        children.append(u.label(model.option_notes, size=14, color=u.MUTED))
    if model.extra_option_notes is not None:
        children.append(_extra_option_notes_row(model.extra_option_notes))
    children.extend(notes)
    recall = None

    def checked(report):
        # Back restores this exact view. Keep its score buttons and original result in place.
        check_reading.text = RECHECK_SAVED
        if report == "typo" and recall is not None and local_reading and local_reading[0].focus == "本课读音":
            recall.clear()
            recall.add(*children)

    def open_check(action, widget):
        if on_recheck is not None:
            return on_recheck(action.question_id, checked)
        return on_action(action, widget)

    check_reading = (_button(model.reading_recheck, open_check, compact=True, font_size=13, flex=1)
                     if model.reading_recheck else u.col(flex=1))
    children.append(u.row(check_reading,
                          _button(model.tutor, on_action, compact=True, width=72, font_size=12),
                          _button(model.detail, on_action, compact=True, width=72, font_size=12)))
    if model.unresolved is not None:
        children.append(u.label(model.unresolved, size=13, color=u.MUTED))
    if model.ratings is not None:
        children.extend([u.row(*[_button(button, on_action, flex=1, multiline=True) for button in model.ratings[:2]]),
                         u.row(*[_button(button, on_action, flex=1, multiline=True) for button in model.ratings[2:]])])
    else:
        children.append(_button(model.save, on_action, primary=True))
    local_reading = model.question.get("kind") == "vocab_recall" and model.substitution_checks
    optional = model.recall_prompt or model.expression_reading or model.meaning_recheck or model.spelling_recheck
    if local_reading or (optional and near_miss is None):
        recall = _recall_panel(model, children, after_hint, listen_recall, on_cover)
        return [recall]
    return children


def feedback_detail_page(model: DetailModel, *, rows: Sequence, on_action: OnAction) -> list:
    """详细: the lesson's title, the handed-in rows, 返回结果."""
    return [u.label(model.item_title, size=22, text_role=model.title_role),
            *rows,
            _button(model.back, on_action, primary=True)]


def reading_recheck_page(check, *, compose, on_submit, on_recognition, on_return, active,
                         system_japanese=False, on_play=None, on_compare=None, on_hide_audio=None) -> list:
    """Show the isolated input through the normal composer, with no model answer above it."""
    current = check
    report = check.self_report
    reports = dict(check.report_options)
    field = None
    status = u.label("", size=13, color=u.MUTED)
    reflection = u.col()
    controls = u.col()

    def show_reflection(expanded=False):
        reflection.clear()
        if current.answered is not None:
            if current.self_report in reports:
                reflection.add(u.label(f"原题自评 · {reports[current.self_report]}", size=13, color=u.MUTED))
            return
        if expanded:
            reflection.add(u.label("原题自评 · 核对后保存，不影响评分", size=12, color=u.MUTED))
            for key, title in reports.items():
                reflection.add(u.button(title, lambda w, value=key: select_report(w, value), compact=True))
            reflection.add(u.button("跳过自评", lambda w: select_report(w, None), compact=True))
            return
        caption = f"原题自评 · {reports[report]}（修改）" if report else "补充原题自评（可选）"
        reflection.add(u.button(caption, lambda w: show_reflection(True) if active() and w in reflection.children else None,
                                compact=True, font_size=13))
        if report in ("guessed", "unsure"):
            reflection.add(u.label("想一想这个词怎么读，再核对。原题仍算选对。", size=13, color=u.MUTED))
        elif report == "confused":
            reflection.add(u.label("先回想你记混的读音，再核对这个词。", size=13, color=u.MUTED))
        elif report == "forgot" and current.question["input_mode"] == "choice":
            reflection.add(u.label("先辨认读音，下次再试着写。", size=13, color=u.MUTED))
        elif report == "typo":
            hint = "再写一次，核对输入。" if current.question["input_mode"] == "text" else "选出原本想写的读音。"
            reflection.add(u.label(hint, size=13, color=u.MUTED))

    def select_report(widget, value):
        nonlocal report
        if not active() or current.answered is not None or widget not in reflection.children:
            return
        report = value
        # A learner may open the note after starting to type. Never discard that input.
        if (value == "forgot" and current.recognition is not None and field is not None
                and not field.value):
            change_mode(None)
        else:
            show_reflection()

    audio_token = None

    def add_audio(result):
        nonlocal audio_token
        if on_play is None or not result.standard_audio:
            return
        audio_token = token = object()

        def visible():
            return active() and result is current and audio_token is token

        def play(entered):
            if visible():
                on_play(result, entered)

        def compare(_widget):
            if visible():
                on_compare(result, visible)

        buttons = [u.button("听标准读音", lambda _w: play(False), flex=1, compact=True)]
        entered = result.entered_audio
        selected = result.question.get("input_mode") == "choice"
        if entered:
            buttons.append(u.button("听所选读音" if selected else "听输入读音", lambda _w: play(True), flex=1, compact=True))
        controls.add(u.row(*buttons))
        if entered and on_compare is not None:
            controls.add(u.button("连听所选和标准" if selected else "连听输入和标准", compare, compact=True, font_size=13))

    def offer_contrast(result, contrast):
        # This small practice step is local to this view. It never calls on_submit.
        started = done = False
        part = "这一段" if contrast.segment else "这一拍"

        def pick(value):
            nonlocal done
            if done or not active() or result is not current:
                return
            done = True
            controls.clear()
            message = f"{part}选对了。" if value == contrast.answer else f"{part}是「{contrast.answer}」。"
            controls.add(u.label(message, size=15), u.label(result.question["answer"], size=22, text_role="study"))
            add_audio(result)

        def begin(_widget):
            nonlocal started, audio_token
            if started or not active() or result is not current:
                return
            started = True
            audio_token = None
            if on_hide_audio is not None:
                on_hide_audio()
            controls.clear()
            controls.add(u.label(contrast.prompt, size=22, text_role="study"),
                         u.row(*(u.button(option, lambda _w, value=option: pick(value), flex=1, text_role="study")
                                 for option in contrast.options)))

        caption = f"再练原题的{part}" if result.original_contrast else f"只练{part}"
        controls.add(u.button(caption, begin, compact=True))

    def show_result(result):
        writing = result.question["input_mode"] == "text"
        if result.correct is True:
            message = "这次写对了。" if writing else "这次辨认正确。"
        elif result.error_category == "spelling":
            message = "读音相同。核对一下这个词的假名写法。"
        elif result.correct is False:
            message = ("这次写出的读音与本课不同。" if writing else "所选读音与本课不同。")
        else:
            message = "这次还不能确认读音。请对照本课读法。"
        controls.add(u.label(message, size=15))
        if result.correct is not True:
            controls.add(entered_answer_row(u, result.answered, text_role="study"))
        controls.add(u.label("本题读音", size=13, color=u.MUTED),
                     u.label(result.question["answer"], size=22, text_role="study"))
        add_audio(result)
        contrast = result.contrast or result.original_contrast
        if contrast is not None:
            offer_contrast(result, contrast)

    def submit(question, answer):
        nonlocal current
        if not active() or question is not current.question or current.answered is not None:
            return
        try:
            result = on_submit(question, answer, self_report=report) if report else on_submit(question, answer)
        except ValueError as exc:
            status.text = str(exc)
            return
        if result is None:
            return
        current = result
        status.text = ""
        draw()

    def change_mode(widget):
        nonlocal current
        if not active() or current.answered is not None or (widget is not None and widget not in controls.children):
            return
        choice = on_recognition()
        if choice is not None:
            current = choice
            status.text = ""
            draw()

    def draw():
        nonlocal field
        if field is not None:
            u.dismiss_keyboard(field)
            field = None
        controls.clear()
        show_reflection()
        question = current.question
        if current.answered is not None:
            show_result(current)
        elif question["input_mode"] == "choice":
            controls.add(u.label("选出这个词的读音。", size=14),
                         *[u.button(answer, lambda _w, value=answer: submit(question, value),
                                    compact=True, text_role="study") for answer in question["choices"]])
        else:
            # This projection is only for the keyboard. The original
            # reviewed question remains the source of the local judgement.
            public = {**question, "task": "写出假名读法。"}

            def editing():
                return active() and current.question is question and current.answered is None

            controls.add(u.label("写出这个词的假名读音。", size=14))
            if current.recognition is not None:
                controls.add(u.button("改练辨认", change_mode, compact=True, font_size=13))
            field, keys, confirm = compose(public, status, editing, lambda answer: submit(question, answer),
                                           system_japanese=system_japanese)
            controls.add(*keys, u.button("核对读音", confirm, primary=True))

    def leave(widget=None):
        if active():
            if field is not None:
                u.dismiss_keyboard(field)
            on_return(widget)

    draw()
    return [u.label(check.reason, size=13, color=u.MUTED),
            u.label(check.question["prompt"], size=30, bold=True, text_role="study"),
            reflection, status, controls,
            u.button("返回答题结果", leave)]
