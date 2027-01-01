"""The result of a course answer (作答结果) and its detail page: a display model and one action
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
from kanamemory.answer_feedback import build_answer_feedback, feedback_state
from kanamemory.answer_result_ui import entered_answer_row
from kanamemory.example_highlight import configure_example_text
from ..answer_display import ANSWER_LABEL, RECHECK_SAVED, AnswerButton, DetailModel, FeedbackModel
from ..answer_model import AnswerAction

OnAction = Callable[[AnswerAction, object], object]


def reading_instead_page(check, *, active, on_record, on_continue):
    """After a saved cancellation, reading is a one-shot local comparison."""
    options = u.col()
    finished = False
    notice = u.col()
    recorded = None

    def observe():
        nonlocal recorded
        if not active() or recorded is not None:
            return
        recorded = on_record()
        notice.clear()
        if recorded is False:
            notice.add(u.label("原题已变化，未记录读过这句。", size=13, color=u.MUTED))
        elif recorded is None:
            notice.add(u.label("数据库正忙，还没记下你读过这句。继续学习时会再试一次。", size=13),
                       u.button("重试保存阅读记录", lambda w: observe() if w in notice.children else None, compact=True),
                       u.button("不保存阅读记录，继续", lambda w: on_continue()
                                if active() and w in notice.children else None, compact=True))

    def resume(_widget):
        observe()
        if active() and recorded is not None:
            on_continue()

    def choose(value):
        nonlocal finished
        if not active() or finished:
            return
        finished = True
        options.clear()
        options.add(u.label("选对了" if value == check.answer else "再看一下正确选项", size=15),
                    u.label(check.answer, size=19, text_role="study"))

    options.add(*(u.button(value, lambda w, v=value: choose(v), multiline=True, text_role="study")
                  for value in check.options))
    rows = [u.label("本题听力已跳过。阅读自测不计分，不改变复习时间。", size=13, color=u.MUTED),
            u.label(check.sentence, size=20, text_role="study"), u.label(check.title, size=16), *u.answer_space(options), options,
            notice, u.button("继续学习", resume, primary=True)]
    return rows, observe


def _button(button: AnswerButton, on_action: OnAction, **style):
    action = button.action
    return u.button(button.caption, lambda widget: on_action(action, widget), **style)


def _ratings(model, on_action):
    return u.rating_rows(*(_button(b, on_action, **u.rating_style(b.action.rating)) for b in model.ratings))


def _extra_option_notes_row(text: str, *, alongside=None):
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
                       font_size=12, color=u.MUTED, margin_bottom=2,
                       **({"flex": 1} if alongside else {}))
    if alongside:
        explanation, details = alongside
        row = u.col(u.row(explanation, trigger), details, body, margin_bottom=4)
    else:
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


def _recall_groups(panel, captions, play, on_cover, restore):
    """Offer one reviewed group at a time without showing the rest of the answer."""
    def draw(widget, index, revealed=False):
        if widget not in panel.children:
            return
        on_cover(True)
        panel.clear()
        whole = index == len(captions)
        title = "连起来回想" if whole else f"第 {index + 1} / {len(captions)} 组"
        header = u.label(f"{title} · 不计分", size=15, color=u.MUTED)
        status = u.label("", size=13, color=u.MUTED)

        def listen(trigger):
            if trigger not in panel.children:
                return
            if not play(None if whole else index, lambda: header in panel.children):
                status.text = "暂时无法朗读，可直接核对。"

        panel.add(header, *u.answer_space(tail=True),
                  u.button("分组连听" if whole else "听这一组", listen, primary=not revealed))
        if revealed:
            text = "　".join(captions) if whole else captions[index]
            panel.add(u.label(text, size=21, text_role="study"),
                      u.button("再遮一次", lambda w: draw(w, index), compact=True))
        else:
            panel.add(u.button("核对全部" if whole else "核对这一组", lambda w: draw(w, index, True)))
        if not whole:
            caption = "连起来回想" if index + 1 == len(captions) else "下一组"
            panel.add(u.button(caption, lambda w: draw(w, index + 1), primary=revealed))
        if index:
            panel.add(u.button("上一组", lambda w: draw(w, index - 1), compact=True))
        panel.add(status, u.button("返回结果", restore, compact=True))

    return u.button("遮住读音分组练", lambda w: draw(w, 0), compact=True)


def _recall_panel(model, result_rows, after_hint, listen_recall, on_cover, groups=(), *, pinned=False,
                  listening_review=None):
    """Temporarily replace all answer-bearing rows. The original save action stays on the result."""
    meaning = model.meaning_recheck
    spelling = model.spelling_recheck
    focus = "写法" if spelling else meaning.focus if meaning and meaning.focus else "词义"
    quick = meaning or spelling or model.expression_reading
    self_check = bool(meaning and model.question.get("kind") == "grammar_meaning"
                      and model.result.get("correct") is True and model.ratings)
    checks = (quick,) if quick else model.substitution_checks
    panel = u.answer_body(flex=1) if pinned else u.col()

    def gap():
        # Keep the controls as direct children for the stale-press guards.
        return u.answer_space(tail=True) if pinned else []

    def restore(widget=None):
        if widget is not None and widget not in panel.children:
            return
        if widget is not None and on_cover:
            on_cover(False)
        panel.clear()
        caption = ("遮住选项再填一次" if focus == "空缺" else
                   f"再想{focus}" if meaning or spelling else "再试读音" if quick else
                   "练本课读音" if checks and checks[0].focus == "本课读音" else
                   "练句中读音" if checks and checks[0].focus == "句中读音" else
                   "只练错空" if checks and checks[0].focus == "多空" else
                   "只练这一拍" if checks and checks[0].focus == "音高" else
                   "练假名写法" if checks and checks[0].focus == "假名写法" else
                   "只练" + checks[0].focus if checks and checks[0].focus in (
                       "て形词尾", "た形词尾", "助词", "可能形", "意志形") else
                   "遮住示范再填一次" if model.recall_prompt and model.result.get("outcome") == "unresolved" else
                   "只练错处" if checks else "遮住答案再想一次")
        if model.order_recall:
            free = bool(model.order_recall.other_starts and model.result.get("correct") is True)
            actions = u.button("换个开头再排" if free else "遮住答案再排一次", try_order, compact=True)
        elif model.correction_recall:
            actions = u.button("只想标记处的改法", try_correction, compact=True)
        elif self_check:
            actions = u.button(f"没把握？回想{focus}", start, compact=True)
        elif focus in ("听词", "听句", "听音选词"):
            caption = {"听词": "再听辨义", "听句": "重听原句再选", "听音选词": "重听再选词"}[focus]
            actions = u.button(caption, hear_again, compact=True) if listen_recall else None
        elif (meaning or spelling) and listen_recall is not None:
            def launch(_widget, action):
                if actions in panel.children:
                    action(actions)

            actions = u.row(u.button(caption, lambda w: launch(w, start), compact=True, flex=1),
                            u.button("听音回想", lambda w: launch(w, listen), compact=True, flex=1))
        elif checks or model.recall_prompt:
            actions = u.button(caption, start if checks else hide, compact=True)
        else:
            actions = None
        controls = [actions] if actions is not None else []
        if listening_review:
            controls.append(listening_review(panel, listen_recall, on_cover, restore))
        if groups:
            controls.append(_recall_groups(panel, *groups, on_cover, restore))
        panel.add(*result_rows[:after_hint], *controls, *result_rows[after_hint:])

    def try_order(widget):
        if widget not in panel.children:
            return
        if on_cover:
            on_cover(True)
        check = model.order_recall

        def arrange(button, chosen=(), *, free=False):
            if button not in panel.children:
                return
            panel.clear()
            bank = check.full_bank if free else check.pieces
            text = ("" if free else check.prefix) + "".join(bank[i] for i in chosen)
            done = len(chosen) == len(bank)
            panel.add(u.label("再排一次 · 不计分", size=16))
            if free:
                panel.add(u.label("这次句首也能移动。换个开头，用完所有词块。", size=14, color=u.MUTED))
            if text:
                panel.add(u.label(text, size=21, text_role="study"))
            panel.add(*gap())
            if done:
                if free and text in check.other_starts:
                    panel.add(u.label("这个开头也可以。", size=15))
                elif free and text in check.examples:
                    panel.add(u.label("这是原题的开头。试试另一种语序。", size=15),
                              u.label(check.other_starts[0], size=21, text_role="study"))
                elif text in check.examples:
                    panel.add(u.label("和参考语序一致。", size=15))
                else:
                    panel.add(u.label("对照一种参考语序，其他排法不在这里判分。", size=15),
                              u.label((check.other_starts if free else check.examples)[0], size=21, text_role="study"))
                panel.add(u.button("从头再排", lambda w: arrange(w, free=free), compact=True))
                if not free and check.other_starts:
                    panel.add(u.button("换个开头再排", lambda w: arrange(w, free=True), compact=True))
            else:
                if check.prefix and not free and not chosen:
                    panel.add(u.label("句首已给出，接着往下排。", size=14, color=u.MUTED))
                for i, piece in enumerate(bank):
                    if i not in chosen:
                        panel.add(u.button(piece, lambda w, pos=i: arrange(w, (*chosen, pos), free=free),
                                           text_role="study"))
            if chosen:
                panel.add(u.button("撤回一块", lambda w: arrange(w, chosen[:-1], free=free), compact=True))
            panel.add(u.button("返回结果", restore, compact=True))

        arrange(widget, free=bool(check.other_starts and model.result.get("correct") is True))

    def try_correction(widget):
        if widget not in panel.children:
            return
        if on_cover:
            on_cover(True)
        panel.clear()
        check = model.correction_recall

        def compare(trigger):
            if trigger not in panel.children:
                return
            panel.clear()
            panel.add(u.label("原题", size=14, color=u.MUTED),
                      u.label(check.original, size=19, text_role="study"),
                      u.label("一种改法", size=14, color=u.MUTED),
                      u.label(check.example, size=21, text_role="study"),
                      *gap(),
                      u.button("再遮一次", try_correction, compact=True),
                      u.button("返回结果", restore, primary=True))

        panel.add(u.label("想想原题中【】里的部分怎么改（不计分）", size=16),
                  u.label(check.original, size=21, text_role="study"),
                  *gap(),
                  u.button("核对改法", compare, primary=True),
                  u.button("返回结果", restore, compact=True))

    def hear_again(widget):
        if widget not in panel.children:
            return
        if on_cover:
            on_cover(True)
        panel.clear()
        cue = {"听词": "先听，在心里想好词义", "听音选词": "先听，想想这个词怎么写"}.get(focus, quick.title)
        status = u.label(f"{cue}（不计分）", size=16)
        panel.add(status, *gap(), u.button("重听", hear_again, compact=True), u.button("返回结果", restore, compact=True))

        def visible():
            return status in panel.children

        def complete(ok):
            if not visible():
                return
            if ok:
                panel.add(u.button("看选项", options, primary=True))
            else:
                status.text = "没能播完，请重听或返回结果。"

        listen_recall(visible, complete)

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
        panel.add(u.label(f"{hint}（不计分）", size=16), *gap(), replay,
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
            if focus == "发音题":
                cue = "先自己回答，再看选项"
            panel.add(u.label(f"{cue}（不计分）", size=16),
                      u.label(quick.sentence, size=21, text_role="study"),
                      *gap(),
                      (u.button(f"核对{focus}", reveal_again, primary=True) if self_check else
                       u.button("看选项", options, primary=True)),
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
        scope = quick.title.removeprefix("选") if focus in ("理由", "用法", "差异", "空缺") else f"刚才的{focus}"
        if focus == "细节":
            scope = "原文 · " + quick.title.removeprefix("选出答案 · ")
        panel.add(u.label(f"不看选项，回想{scope}（不计分）", size=16),
                  u.label(quick.sentence, size=21, text_role="study"),
                  *gap(),
                  u.button(f"核对{focus}", reveal_again, primary=True),
                  u.button("返回结果", restore, compact=True))

    def reveal_again(widget):
        if widget not in panel.children:
            return
        panel.clear()
        panel.add(u.label(quick.sentence, size=21, text_role="study"),
                  u.label(quick.solution, size=21, text_role="study"))
        if self_check:
            panel.add(u.label("如果刚才是猜对的，返回结果后可选「再学一次」。", size=14, color=u.MUTED))
        panel.add(*gap(), u.button("返回结果", restore, primary=True))

    def practice(index):
        check = checks[index]

        def choose(widget, value):
            if widget not in panel.children:
                return
            panel.clear()
            verdict = "选对了" if value == check.answer else (
                f"参考填法「{check.answer}」" if check.focus == "多空" else
                f"这一拍标{check.answer}" if check.focus == "音高" else
                "听到的是这个词" if focus in ("听词", "听音选词") else
                "对照原句再看一次" if focus == "听句" else
                "读一遍补好的句子" if focus == "空缺" else
                f"再看一遍{focus}" if meaning else "本课读作" if check.focus == "本课读音" else f"这里用「{check.answer}」")
            panel.add(u.label(verdict, size=16), u.label(check.solution, size=21, text_role="study"))
            if value != check.answer and check.contrast_note:
                panel.add(u.label(check.contrast_note, size=15))
            panel.add(*gap())
            if index + 1 < len(checks):
                caption = "继续下一空" if check.focus == "多空" else "再练句尾"
                panel.add(u.button(caption, advance, primary=True))
            elif focus in ("听词", "听句", "听音选词"):
                panel.add(u.button("遮住答案再听一次", hear_again, compact=True))
            elif (meaning or spelling) and value != check.answer:
                panel.add(u.button(f"遮住{focus}再想一次", recall_again, compact=True))
            elif model.recall_prompt:
                panel.add(u.button("遮住答案再想一次", hide, compact=True))
            panel.add(u.button("返回结果", restore))

        def advance(widget):
            if widget in panel.children:
                practice(index + 1)

        def toggle_context(widget):
            if widget not in panel.children:
                return
            if context.children:
                context.clear()
                widget.text = "查看原题提示"
            else:
                context.add(u.label(check.context_hint, size=15, color=u.MUTED))
                widget.text = "收起原题提示"

        panel.clear()
        step = f"{index + 1}/{len(checks)} · " if len(checks) > 1 else ""
        hints = []
        if check.context_hint:
            if check.focus == "多空" and model.question.get("kind") != "pronunciation_application":
                context = u.col()
                hints = [u.button("查看原题提示", toggle_context, compact=True), context]
            else:
                hints = [u.label(check.context_hint, size=15, color=u.MUTED)]
        panel.add(u.label(f"{step}{check.title}（不计分）", size=16),
                  *([u.label(check.sentence, size=21, text_role="study")] if check.sentence else []),
                  *hints, *gap(),
                  *(u.button(value, lambda widget, v=value: choose(widget, v),
                             multiline=bool(meaning or spelling or check.focus == "多空"))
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
                  *gap(),
                  u.button("核对并返回结果", restore, primary=True))

    restore()
    return panel


def _feedback_explanation(model, children, more, *, has_correction, expanded, pair=False):
    """Keep a short takeaway visible. Reveals also show the full example in place."""
    explanation = options = None
    if model.explanation:
        explanation = u.label(model.explanation)
        _apply_highlights(explanation, model.explanation_highlights)
    if model.option_notes:
        options = u.label(model.option_notes, size=14, color=u.MUTED)
    rows = [row for row in (explanation, options) if row is not None]
    if more is children:
        children.extend(rows)
        return
    if not has_correction:
        # Prefer the authored choice comparison. Do not trim furigana or split a qualification.
        for text, row in ((model.option_notes, options), (model.explanation, explanation)):
            if row is not None and len(text) <= 56 and len(text.splitlines()) <= 2:
                rows.remove(row)
                children.append(row)
                break
        else:
            result = model.result
            if (result.get("outcome") == "incorrect" and result.get("correct") is False
                    and not result.get("revealed") and not result.get("assisted")):
                if model.question.get("requires_audio") or model.question.get("audio_text"):
                    tip = "对照答案，回想刚才听到的内容。"
                elif model.question.get("input_mode") == "reorder":
                    tip = "对照参考语序，找出第一处不同的词块。"
                elif model.question.get("input_mode") == "choice":
                    tip = "对照你的选项和正确选项，找出不同的地方。"
                else:
                    tip = "对照示范，从第一处不同的地方再读一遍。"
                children.append(u.label(tip, size=13, color=u.MUTED))
    if not rows:
        return
    body = u.col()

    def toggle(widget):
        if body.children:
            body.clear()
            widget.text = "展开讲解"
        else:
            body.add(*rows)
            widget.text = "收起讲解"

    if expanded:
        # The completed sentence may occur only in the explanation. Keep it
        # next to the answer, above the spacer and the individual audio clips.
        body.add(*rows)
        children.extend((body, u.button("收起讲解", toggle, compact=True)))
        return
    if pair:
        return u.button("展开讲解", toggle, compact=True, flex=1, multiline=True), body
    more.extend((u.button("展开讲解", toggle, compact=True), body))


def feedback_page(model: FeedbackModel, *, answer, speaker, notes: Sequence, on_action: OnAction,
                  near_miss=None, entered_speaker=None, replays=(), chunks=None, listen_recall=None,
                  on_cover=None, on_recheck=None, sentence=None, spoken_group="", listening_review=None) -> list:
    """作答结果. On Android, keep save and rating controls separate from optional panels.

    The reduced probe result never builds any supplementary content.
    """
    if model.reduced:
        children = [build_answer_feedback(model.result, review_allowed=False)]
        if model.answer_text:
            answer_label = u.label(model.answer_text, size=22, bold=True, text_role=model.answer_role,
                                   **({"flex": 1} if speaker else {}))
            children.append(u.row(answer_label, speaker) if speaker else answer_label)
        elif speaker is not None:
            children.append(u.row(speaker))
        if sentence:
            children.append(sentence)
        if model.reduced_note:
            children.append(u.label(model.reduced_note, size=13, color=u.MUTED))
        ratings = _ratings(model, on_action)
        if u.current_platform == "android":
            return [*children, *u.answer_space(), u.answer_dock(*ratings)]
        return [*children, *ratings]
    children = [build_answer_feedback(model.result, structure_error=model.structure_error, distinguish_reveal=True,
                                      reference=model.question.get("answer", ""))]
    phone = u.current_platform == "android"
    pinned = phone and u.has_answer_dock()
    more = [] if phone else children
    if model.accepted_order:
        children.extend((u.label("你的语序也正确", size=14, color=u.MUTED),
                         u.label(model.accepted_order, size=20, text_role=model.answer_role),
                         u.label("另一种语序", size=14, color=u.MUTED)))
    if model.accepted_gap:
        children.append(u.row(u.label("你的答案已接受", size=14, color=u.MUTED),
                              u.label(model.accepted_gap, size=20, bold=True, flex=1, text_role=model.answer_role)))
    state = feedback_state(model.result)
    revealed = state == "assisted" and (model.result.get("outcome") == "revealed" or model.result.get("revealed") is True)
    if model.accepted_gap or (phone and model.answer_kind == ANSWER_LABEL and (state == "incorrect" or revealed)):
        children.append(u.label("参考答案", size=14, color=u.MUTED))
    if spoken_group and speaker:
        group = u.label(spoken_group, size=18, text_role="study", flex=1)
        children.extend((answer, u.speaker_row(group, speaker)))
        speaker = None
    else:
        children.append(u.row(answer, speaker) if speaker and not pinned else answer)
    if sentence and not pinned:
        children.append(sentence)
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
                    if model.reply_alternate:
                        body.add(u.label("也可以这样答", size=13, color=u.MUTED),
                                 u.label(model.reply_alternate, size=18, text_role="study"))
                    widget.text = "收起短答示例"

            more.extend((u.button("查看短答示例", toggle_example, compact=True), body))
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
        if model.question.get("bridge_key") and state == "incorrect":
            expected, actual = model.question["answer"], model.entered_shown
            start = 0
            end = len(actual)
            if model.question["input_mode"] == "reorder":
                while start < min(len(expected), end) and actual[start] == expected[start]:
                    start += 1
                while end > start and end > len(actual) - len(expected) and actual[end-1] == expected[end-len(actual)-1]:
                    end -= 1
            label = u.label(actual, size=17, text_role=model.answer_role)
            _apply_highlights(label, [dict(start=start, end=end, quote=actual[start:end])])
            children.extend((u.label("我的回答", size=13, color=u.MUTED), label))
        else:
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
        more.append(entered_speaker)
    for start in range(0, len(replays), 2):
        more.append(u.row(*(u.button(f"听第 {i + 1} 段", play, flex=1, compact=True)
                            for i, play in enumerate(replays[start:start + 2], start))))
    groups = ()
    if chunks:
        target, parts, together, recall_audio = chunks
        if on_cover and near_miss is None:
            groups = (tuple(text for text, _ in parts), recall_audio)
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

        more.extend([u.button("分拍听读", toggle, compact=True), panel])
    pair = pinned and model.extra_option_notes is not None and not u.narrow_controls()
    alongside = _feedback_explanation(model, children, more, pair=pair, expanded=revealed, has_correction=bool(
        model.known_wrong or model.practice_hint or model.diagnosis or model.unresolved
        or model.needs_teaching or near_miss is not None))
    if model.extra_option_notes is not None:
        more.append(_extra_option_notes_row(model.extra_option_notes, alongside=alongside))
    more.extend(notes)
    recall = None

    def checked(report):
        # Back restores this exact view. Keep its score buttons and original result in place.
        check_reading.text = RECHECK_SAVED
        if (report == "typo" and recall is not None and local_reading
                and local_reading[0].focus in ("本课读音", "句中读音")):
            recall.clear()
            recall.add(*children)

    def open_check(action, widget):
        if on_recheck is not None:
            return on_recheck(action.question_id, checked)
        return on_action(action, widget)

    tools = None
    if pinned:
        if model.reading_recheck:
            check_reading = _button(model.reading_recheck, open_check, compact=True, font_size=13, multiline=True)
            more.append(check_reading)
        tools = u.row(_button(model.tutor, on_action, compact=True, flex=1, font_size=13),
                      _button(model.detail, on_action, compact=True, flex=1, font_size=13),
                      *(control for control in (speaker, sentence) if control is not None), margin_top=10)
        for action in tools.children:
            u.mark_native_answer(action, style="quiet")
    else:
        check_reading = (_button(model.reading_recheck, open_check, compact=True, font_size=13, flex=1)
                         if model.reading_recheck else u.col(flex=1))
        more.append(u.row(check_reading,
                          _button(model.tutor, on_action, compact=True, width=72, font_size=12),
                          _button(model.detail, on_action, compact=True, width=72, font_size=12)))
    if model.unresolved is not None:
        children.append(u.label(model.unresolved, size=13, color=u.MUTED))
    start = len(children)
    if model.ratings is not None:
        children.extend(_ratings(model, on_action))
    else:
        children.append(_button(model.save, on_action, primary=True))
        if model.pause_retry is not None:
            children.append(_button(model.pause_retry, on_action, compact=True, multiline=True))
    dock = []
    cover = on_cover
    if phone:
        actions = children[start:]
        del children[start:]
        if model.ratings is None and model.pause_retry is not None:
            actions.reverse()  # Keep 保存并继续 below the optional retry action.
        holder = u.answer_dock(*actions, tools=tools)
        if tools is not None:
            u.mark_native_answer(holder, first=tools)
        if pinned:
            # Keep the answer at the top and the recall row just above the
            # ratings. Opening a long explanation consumes the spacer first.
            children.extend([*u.answer_space(), *more])
            after_hint = len(children)
            dock = [holder]
        else:
            after_hint = len(children)
            children.extend(more)
            dock = [*u.answer_space(), holder]
        visible_actions = list(holder.children)

        def cover(value):
            # A covered recall must never offer the underlying rating action.
            u.sync_children(holder, [] if value else visible_actions)
            if on_cover:
                on_cover(value)

    local_reading = model.question.get("kind") in ("vocab_recall", "vocab_reading") and model.substitution_checks
    optional = model.recall_prompt or model.expression_reading or model.meaning_recheck or model.spelling_recheck
    if (local_reading or groups or listening_review
            or (model.substitution_checks and model.substitution_checks[0].focus in {"多空", "音高"})
            or ((optional or model.correction_recall or model.order_recall) and near_miss is None)):
        recall = _recall_panel(model, children, after_hint, listen_recall, cover, groups, pinned=pinned,
                               listening_review=listening_review)
        return [recall, *dock]
    return [*children, *dock]


def feedback_detail_page(model: DetailModel, *, rows: Sequence, on_action: OnAction) -> list:
    """详细: the lesson's title, the handed-in rows, 返回结果."""
    return [u.label(model.item_title, size=22, text_role=model.title_role),
            *rows,
            _button(model.back, on_action, primary=True)]


def reading_recheck_page(check, *, compose, on_submit, on_recognition, on_return, active,
                         system_japanese=False, on_play=None, on_compare=None, on_hide_audio=None,
                         on_draft=None) -> list:
    """Show the isolated input through the normal composer, with no model answer above it."""
    current = check
    report = check.self_report if check.answered is not None else (check.draft or {}).get("report")
    reports = dict(check.report_options)
    field = None
    status = u.label("", size=13, color=u.MUTED)
    reflection = u.col()
    controls = u.col()
    retry = u.col()
    switch_prompt = u.col()

    def try_again(widget):
        if widget in retry.children:
            save()

    def save(widget=None):
        if on_draft is None or not active() or current.answered is not None:
            return
        if widget is not None and widget is not field:
            return
        switch_prompt.clear()
        text = (field.value or "") if field is not None else ""
        script = getattr(field, "kana_script", None)
        retry.clear()
        if on_draft(current.question, text, script, report):
            status.text = ""
        else:
            status.text = "短练草稿未保存，离开可能丢失本次输入。"
            retry.add(u.button("重试保存草稿", try_again, compact=True))

    def show_reflection(expanded=False):
        reflection.clear()
        if current.answered is not None:
            if current.self_report in reports:
                reflection.add(u.label(f"原题自评 · {reports[current.self_report]}", size=13, color=u.MUTED))
            return
        if expanded:
            reflection.add(u.label("原题自评 · 核对后记录，不影响评分", size=12, color=u.MUTED))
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
            save()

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

        narrow = u.narrow_controls()
        style = {} if narrow else {"flex": 1}
        buttons = [u.button("听标准读音", lambda _w: play(False), compact=True, **style)]
        entered = result.entered_audio
        selected = result.question.get("input_mode") == "choice"
        if entered:
            buttons.append(u.button("听所选读音" if selected else "听输入读音", lambda _w: play(True),
                                    compact=True, **style))
        controls.add(u.col(*buttons) if narrow else u.row(*buttons))
        if entered and on_compare is not None:
            controls.add(u.button("连听所选和标准" if selected else "连听输入和标准", compare, compact=True, font_size=13))

    def offer_recall(result):
        parts = result.recall_beats
        if not parts:
            return

        def step(widget, count):
            nonlocal audio_token
            if widget not in controls.children or not active() or result is not current:
                return
            if count == 0:
                audio_token = None
                if on_hide_audio is not None:
                    on_hide_audio()
            controls.clear()
            if count == len(parts):
                show_result(result)
                return
            shown = " ".join(parts[:count] + ("○",) * (len(parts) - count))
            controls.add(u.label(f"先回想完整读音，共 {len(parts)} 拍（不计分）", size=15),
                         u.label(shown, size=22, text_role="study"))
            if count < len(parts) - 1:
                controls.add(u.button("提示下一拍", lambda w: step(w, count + 1), compact=True))
            if count:
                controls.add(u.button("重新遮住", lambda w: step(w, 0), compact=True))
            controls.add(u.button("核对整个词", lambda w: step(w, len(parts)), primary=True))

        controls.add(u.button("按拍回想整个词", lambda w: step(w, 0), compact=True))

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
            if value != contrast.answer:
                offer_recall(result)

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
        else:
            offer_recall(result)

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
        retry.clear()
        status.text = ""
        draw()

    def change_mode(widget):
        if not active() or current.answered is not None or (widget is not None and widget not in controls.children):
            return
        if field is not None and field.value:
            before = field.value
            def resolve(button, discard=False):
                if not active() or button not in switch_prompt.children or current.answered is not None:
                    return
                switch_prompt.clear()
                if discard and field is not None and field.value == before:
                    switch()

            switch_prompt.clear()
            switch_prompt.add(u.label("改练辨认会清空已写的读音。", size=14),
                              u.button("继续写", resolve, compact=True),
                              u.button("清空并改练辨认", lambda w: resolve(w, True), compact=True))
            return
        switch()

    def switch():
        nonlocal current
        switch_prompt.clear()
        choice = on_recognition(report)
        if choice is None:
            show_reflection()
            status.text = "未能切换，已保留当前输入。请稍后重试。"
            return
        current = choice
        retry.clear()
        status.text = ""
        draw()

    def draw():
        nonlocal field
        switch_prompt.clear()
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
                controls.add(u.button("改练辨认", change_mode, compact=True, font_size=13), switch_prompt)
            options = {"draft": current.draft, "save": save} if on_draft is not None else {}
            field, keys, confirm = compose(public, status, editing, lambda answer: submit(question, answer),
                                           system_japanese=system_japanese, **options)
            controls.add(*keys, u.button("核对读音", confirm, primary=True))
            u.focus_answer(field, editing)

    def leave(widget=None):
        if active():
            if retry.children:
                save()
            if field is not None:
                u.dismiss_keyboard(field)
            on_return(widget)

    draw()
    if check.draft:
        status.text = "已恢复上次的短练草稿。"
    return [u.label(check.reason, size=13, color=u.MUTED),
            u.label(check.question["prompt"], size=30, bold=True, text_role="study"),
            reflection, status, retry, *u.answer_space(controls), controls,
            u.button("返回答题结果", leave)]
