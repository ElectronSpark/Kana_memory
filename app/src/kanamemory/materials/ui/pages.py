"""Pure widget builders for material study, references and share inbox (design 13 C4, S7.3).

Holds no reference to app, store or services: accepts only frozen models and
callbacks, and builds Toga widgets through ``kanamemory.ui_components``.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u

from ..model import (
    REFERENCE_STATES,
    AdmissionPageModel,
    CandidateFactsModel,
    EnrollmentActionModel,
    EnrollmentPageModel,
    LessonRevisionModel,
    MaterialActionsModel,
    ReaderLookups,
    ReaderPage,
    ReferenceClaimFormModel,
    ReferenceSourceFormModel,
    ReferencesPageModel,
    SelectionPageModel,
    SensesPageModel,
    ShareInboxModel,
    StudyLessonModel,
)


# --- Share inbox -----------------------------------------------------------------------------------------

def build_share_notice_button(count: int, on_open: Callable[[Any], Any]):
    return u.button(f"收到 {count} 份分享文本", on_open, multiline=True)


def build_share_inbox_page(
    model: ShareInboxModel,
    *,
    on_open: Callable[[str], Any],
    on_discard: Callable[[str], Any],
    on_page: Callable[[int], Any],
    on_refresh: Callable[[Any], Any],
    on_back: Callable[[Any], Any],
) -> list[Any]:
    children: list[Any] = []
    if model.sync_error:
        children.append(u.label("部分系统分享尚未取回，可稍后刷新；已有内容仍在。", size=13, color=u.MUTED))
    if not model.items:
        children.append(u.label("从其他 App 分享日文纯文本到这里，再选择要解析的部分。", size=15))
    for item in model.items:
        children.append(
            u.col(
                u.label(item.preview, size=17, text_role="study"),
                u.row(
                    u.button(item.action_label, lambda w, sid=item.identity: on_open(sid), flex=1),
                    u.button("舍弃草稿", lambda w, sid=item.identity: on_discard(sid), compact=True),
                ),
                margin_bottom=12,
                padding=10,
                background_color=u.ENTRY_BACKGROUNDS[0],
            )
        )
    if model.has_prev:
        children.append(u.button("上一页", lambda w: on_page(max(0, model.offset - 12))))
    if model.has_next:
        children.append(u.button("下一页", lambda w: on_page(model.offset + 12)))
    children.extend([
        u.button("刷新", on_refresh, compact=True),
        u.button("返回 AI 中心", on_back),
    ])
    return children


# --- Selection, actions, candidate facts, admission, study & enrollment ----------------------------------

def local_reading_form(text, *, active, on_save, on_open):
    source = u.toga.MultilineTextInput(value=text, placeholder="粘贴有权使用的日文，最多 4000 字",
                                       style=u.Pack(height=190, margin_bottom=8))
    message = u.label("", size=13, color=u.MUTED)
    saved = text
    restore = None
    slot = u.col()

    def save(value):
        nonlocal saved
        if value != saved:
            on_save(saved, value)
            saved = value

    def open_page(review):
        nonlocal restore
        if not active():
            return
        try:
            if not review:
                value = str(source.value or "")
                if not value.strip():
                    raise ValueError("请先粘贴日文。")
                save(value)
                restore = None
                slot.clear()
            on_open(saved, review, message)
        except ValueError as exc:
            message.text = str(exc)

    def clear(_widget):
        nonlocal restore
        if not active():
            return
        try:
            if not saved and not source.value:
                return
            old = (saved, source.value)
            save("")
            restore = old
            source.value = ""
            message.text = "原稿已清除，摘录保留。"
            slot.clear()
            slot.add(u.button("撤销清除", undo, compact=True))
        except ValueError as exc:
            message.text = str(exc)

    def undo(_widget):
        nonlocal restore
        if not active() or restore is None:
            return
        if source.value:
            message.text = "已输入新内容，清空输入框后可恢复。"
            return
        try:
            save(restore[0])
            source.value = restore[1]
            restore = None
            slot.clear()
            message.text = "已恢复原稿。"
        except ValueError as exc:
            message.text = str(exc)

    return [source, u.button("保存并逐句读", lambda _w: open_page(False), primary=True),
            u.label("保留最近一篇原稿，随个人记录备份。不会发送给 AI。", size=13, color=u.MUTED),
            u.button("摘录复习", lambda _w: open_page(True)),
            u.label("复习使用上次保存的原稿。", size=12, color=u.MUTED),
            message, u.button("清除本地原稿", clear, compact=True), slot]


@dataclass(frozen=True)
class ClipActions:
    cards: Callable
    add: Callable
    change: Callable
    undo: Callable
    contexts: Callable | None = None


def _single_reading(text):
    return (bool(text) and len(text) <= 48 and text[0] != "ー"
            and all("ぁ" <= c <= "ゖ" or "ァ" <= c <= "ヺ" or c == "ー" for c in text))


def _reader_picker(units, button, search, results):
    size = 12

    def render(offset, first=None):
        results.clear()
        panel = u.col()
        results.add(panel)

        def choose(position):
            if panel not in results.children:
                return
            if first is None:
                render(position, position)
            else:
                search("".join(units[first:position + 1]))

        stop = min(offset + size, len(units))
        if first is None:
            title = "点第一个字"
        else:
            title = f"从「{units[first]}」起，点最后一个字。单字再点一次。"
        panel.add(u.label(title, size=14),
                  u.label(f"第 {offset + 1}–{stop} 字 / 共 {len(units)} 字", size=12, color=u.MUTED))
        for start in range(offset, stop, 4):
            panel.add(u.row(*(button(units[pos] if units[pos].strip() else "空格",
                                     lambda i=pos: choose(i), compact=True, flex=1, text_role="study")
                              for pos in range(start, min(stop, start + 4)))))
        nav = []
        if offset > (first or 0):
            nav.append(button("前一段", lambda: render(offset - size, first), compact=True, flex=1))
        if stop < len(units) and (first is None or len("".join(units[first:stop])) < 48):
            nav.append(button("后一段", lambda: render(stop, first), compact=True, flex=1))
        if first is not None:
            nav.append(button("重选", lambda: render(first // size * size), compact=True, flex=1))
        if nav:
            panel.add(u.row(*nav))

    render(0)


def build_reader_page(
    model: ReaderPage, *, active: Callable, on_back: Callable, on_mark: Callable,
    on_speak: Callable | None, on_lookup: Callable, clips: ClipActions | None = None, review=False,
    on_support: Callable | None = None, listen_first=False, on_stop: Callable | None = None,
) -> list[Any]:
    """One anchored sentence, with optional audio and dictionary help off the main path."""
    panel = u.col()
    generation = 0
    skipped = set()
    review_origin = None
    lookups = ReaderLookups()
    played = False

    def speak(text):
        nonlocal played
        on_speak(text)
        played = True

    def silence():
        nonlocal played
        if played and on_stop:
            on_stop()
        played = False

    def start_page():
        nonlocal generation
        silence()
        generation += 1
        current = generation
        panel.clear()
        status = u.label("", size=13, color=u.MUTED)

        def button(title, action, **kwargs):
            def handle(_widget):
                if current == generation and active():
                    try:
                        action()
                    except ValueError as exc:
                        status.text = str(exc)
            return u.button(title, handle, **kwargs)

        return button, status

    def read_from_review(index, show_all, item):
        nonlocal review_origin
        review_origin = (show_all, item)
        draw(index)

    def try_contexts(options, show_all, item, index=0, reveal=False):
        if not options:
            raise ValueError("原稿和已摘录的句子里没有合适的另一句。")
        button, status = start_page()
        example = options[index]
        panel.add(u.label(f"换句自查 · {index + 1} / {len(options)}", size=14),
                  u.label("试着补上相同写法。词义可能不同，自己核对即可。", size=14),
                  u.label(example.sentence if reveal else example.masked, size=21, text_role="study"))
        if on_speak and example.speech:
            panel.add(button("听整句", lambda: speak(example.speech), compact=True))
        if not reveal:
            panel.add(button("核对原句", lambda: try_contexts(options, show_all, item, index, True), primary=True))
        elif example.source is not None:
            panel.add(button("读这句上下文", lambda: read_from_review(example.source, show_all, item), compact=True))
        if index + 1 < len(options):
            panel.add(button("换一句", lambda: try_contexts(options, show_all, item, index + 1), compact=True))
        panel.add(button("回到摘录", lambda: practice(show_all, True, expected=item), compact=True), status)

    def practice(show_all=False, reveal=False, message="", *, form_first=False, expected=None):
        nonlocal review_origin
        cards = clips.cards()
        queue = [c for c in cards if (show_all or c.due) and c.item not in skipped]
        review_origin = None
        button, status = start_page()
        panel.add(u.label(f"到期 {sum(c.due for c in cards)} 条 · 共 {len(cards)} 条", size=14))
        # A day boundary, an edit or a return from reading may change the front of the queue.
        # Never carry a reveal action across to the new first card.
        if expected is not None:
            queue = [c for c in queue if c.item == expected]
            if not queue:
                panel.add(u.label("这条摘录已变化，请重新打开。", size=15),
                          button("重新打开摘录", lambda: practice(show_all), primary=True), status)
                return
        if message:
            panel.add(u.label(message, size=14), button("撤销", lambda: undo(show_all), compact=True))
        if not queue:
            panel.add(u.label("还没有摘录。可在逐句阅读时加入词或原句。" if not cards else
                              "这一轮已结束。跳过的摘录下次仍可练。", size=15))
        else:
            card = queue[0]
            item = card.item
            if not card.due:
                panel.add(u.label("下次复习 " + item.due, size=13))
            audible = bool(card.speech and on_speak)
            word = bool(item.reading and item.reading != item.text)
            if audible and (reveal or not form_first):
                panel.add(button("听摘录", lambda: speak(card.speech), primary=True))
            if not reveal and word and (form_first or not audible):
                panel.add(u.label(item.text, size=22, text_role="study"),
                          button("核对读音和词义", lambda: practice(show_all, True, expected=item), primary=True))
            elif not reveal and audible:
                panel.add(button("看摘录", lambda: practice(show_all, True, expected=item)))
                if word:
                    panel.add(button("先看词形", lambda: practice(show_all, form_first=True, expected=item), compact=True))
            else:
                panel.add(u.label(item.text, size=22, text_role="study"))
                if item.reading and item.reading != item.text:
                    panel.add(u.label(item.reading, size=17, text_role="study"))
                if item.gloss:
                    panel.add(u.label(item.gloss, size=15))
                if card.source is not None:
                    panel.add(button("回到原句", lambda: read_from_review(card.source, show_all, item), compact=True))
                if clips.contexts and (card.source is not None or not (item.reading or item.gloss)):
                    panel.add(button("换句自查", lambda: try_contexts(clips.contexts(card, cards), show_all, item),
                                     compact=True))
                if card.due:
                    panel.add(button("明天再练", lambda: change("tomorrow"), primary=True))
                panel.add(button("移出摘录", lambda: change("remove"), compact=True))

            def change(action):
                clips.change(item, action)
                practice(False, message="已移出摘录。" if action == "remove" else "已留到下个学习日。")

            def skip():
                skipped.add(item)
                practice(show_all)

            panel.add(button("跳过这条", skip, compact=True))

        def restart():
            skipped.clear()
            practice(not show_all)

        if cards:
            panel.add(button("只练到期" if show_all else "查看全部摘录", restart, compact=True))
        panel.add(u.label("摘录只在个人记录和备份中保存，不改变课程进度。", size=12, color=u.MUTED), status)

    def undo(show_all):
        clips.undo()
        practice(show_all)

    def draw(index, hidden=None):
        if not 0 <= index < len(model.lines):
            return
        button, status = start_page()
        line = model.lines[index]
        can_speak = bool(on_speak and line.speech)
        if hidden is None:
            hidden = listen_first
        hidden = hidden and (can_speak or listen_first)
        extra = u.col()
        notice = u.col()
        summary = u.col()

        def show_lookups():
            summary.clear()
            if not lookups.counts:
                return

            def expand():
                if trigger not in summary.children:
                    return
                summary.clear()
                summary.add(u.label(f"涉及 {len(lookups.counts)} 句，未查到 {lookups.empty} 次。"
                                    "重复查词也计次，仅统计本次阅读。", size=13, color=u.MUTED))
                for pos in lookups.frequent():
                    def revisit(i=pos):
                        if close in summary.children:
                            draw(i, listen_first or hidden)

                    summary.add(button(f"回到第 {pos + 1} 句 · 查词 {lookups.counts[pos]} 次", revisit, compact=True))
                summary.add(close)

            trigger = button(f"本次查词 {sum(lookups.counts.values())} 次", expand, compact=True)
            close = button("收起查词记录", lambda: close in summary.children and show_lookups(), compact=True)
            summary.add(trigger)

        def add(word=None):
            if not clips.add(line, word):
                status.text = "已在摘录里，保留原复习日期。"
                return
            notice.clear()
            status.text = "已加入摘录。"

            def revert():
                if undo_button not in notice.children:
                    return
                clips.undo()
                notice.clear()
                status.text = "已撤销加入。"

            undo_button = button("撤销加入", revert, compact=True)
            notice.add(undo_button)

        def mark():
            try:
                on_mark(line.start)
            except ValueError as exc:
                status.text = str(exc)
            else:
                status.text = f"已记住第 {index + 1} 句。原文不变时从这里继续。"

        def locate():
            extra.clear()
            labels = [f"{i + 1}　{part.text[:24]}" for i, part in enumerate(model.lines)]
            picker = u.selection(items=labels, value=labels[index])

            def jump():
                if picker.value in labels:
                    draw(labels.index(picker.value))

            extra.add(picker, button("读这一句", jump, compact=True))
            for i in range(max(index - 1, 0), min(index + 2, len(model.lines))):
                extra.add(u.label(model.lines[i].text, size=18 if i == index else 15,
                                  bold=i == index, text_role="study"))

        def support():
            extra.clear()
            aid = on_support(line.text)
            if not aid:
                extra.add(u.label("例句库没有这句的讲解。可以用本地词典查词。", size=13, color=u.MUTED))
                return
            for title, captions in aid.hints:
                extra.add(u.label(title, size=16, text_role="study"))
                for caption in captions:
                    extra.add(u.label(caption, size=14))

            def disclosure(title, value, role):
                if not value:
                    return
                body = u.col()

                def toggle():
                    if body.children:
                        body.clear()
                        trigger.text = title
                    else:
                        body.add(u.label(value, size=16, text_role=role))
                        trigger.text = "收起" + title

                trigger = button(title, toggle, compact=True)
                extra.add(trigger, body)

            disclosure("句中读音", "\n".join(f"{s}　{r}" for s, r in aid.word_readings), "study")
            disclosure("整句读音", aid.reading, "study")
            disclosure("语序参考（实验）", aid.order, "ui")
            disclosure("整句译文", aid.translation, "ui")

        def dictionary():
            extra.clear()
            query = u.toga.TextInput(placeholder="输入日文或假名", style=u.Pack(flex=1))
            results = u.col()
            shortcuts = u.col()

            def suggest():
                shortcuts.clear()
                for start in range(0, len(line.terms), 2):
                    shortcuts.add(u.row(*(button(term, lambda value=term: search(value), flex=1,
                                                  compact=True, text_role="study")
                                          for term in line.terms[start:start + 2])))

            def pick():
                shortcuts.clear()
                _reader_picker(line.units, button, search, results)

            def search(value):
                if results not in extra.children:
                    return
                results.clear()
                if not shortcuts.children:
                    suggest()
                query.value = value
                try:
                    hits = on_lookup(value)
                except ValueError as exc:
                    results.add(u.label(str(exc), size=13))
                    return
                lookups.record(index, found=bool(hits))
                show_lookups()
                if not hits:
                    results.add(u.label("没查到。试试原形或假名。", size=13))
                current = u.col()
                results.add(current)

                def live():
                    return results in extra.children and current in results.children

                for form, reading, gloss in hits:
                    caption = f"{form}　{reading}" if reading and form != reading else form
                    current.add(u.label(caption, size=17, text_role="study"), u.label(gloss, size=14))
                    actions = []
                    if on_speak and _single_reading(reading):
                        actions.append(button("听读音", lambda r=reading: live() and speak(r),
                                              compact=True, flex=1))
                    if clips:
                        actions.append(button("摘录这个词", lambda w=(form, reading, gloss): live() and add(w),
                                              compact=True, flex=1))
                    if actions:
                        current.add(u.row(*actions))

            extra.add(u.row(query, button("查词", lambda: search(query.value or ""), compact=True)))
            if line.units:
                extra.add(button("从原句选词", pick, compact=True))
            suggest()
            extra.add(shortcuts, results)

        panel.add(u.label(f"第 {index + 1} / {len(model.lines)} 句", size=13, color=u.MUTED))
        if not hidden:
            panel.add(u.label(line.text, size=22, text_role="study"))
        if can_speak:
            panel.add(u.row(button("听这一句", lambda: speak(line.speech), flex=1),
                            button("看原文" if hidden else "隐藏原文", lambda: draw(index, not hidden), flex=1)))
        elif hidden:
            panel.add(u.label("这句暂时无法朗读。可看原文或跳过。", size=14),
                      button("看原文", lambda: draw(index, False)))
        elif listen_first:
            panel.add(button("隐藏原文", lambda: draw(index, True), compact=True))
        previous = button("上一句", lambda: draw(index - 1, listen_first or hidden), flex=1, compact=True)
        following = button("下一句", lambda: draw(index + 1, listen_first or hidden), flex=1, primary=True)
        previous.enabled = index > 0
        following.enabled = index + 1 < len(model.lines)
        panel.add(u.row(previous, following))
        if not hidden:
            panel.add(u.row(button("上下文与选句", locate, flex=1, compact=True),
                            button("本地词典", dictionary, flex=1, compact=True)))
            if on_support:
                panel.add(button("查本地例句讲解", support, compact=True))
        panel.add(extra)
        if review_origin is not None:
            show_all, item = review_origin
            panel.add(button("回到这条摘录", lambda: practice(show_all, True, expected=item), primary=True))
        if clips and not hidden:
            panel.add(u.row(button("摘录原句", add, compact=True, flex=1),
                            button("摘录复习", practice, compact=True, flex=1)),
                      u.label("选中的词句会存入个人记录和备份。", size=12, color=u.MUTED))
        show_lookups()
        panel.add(button("记住位置", mark, compact=True), status, notice, summary)

    def leave(widget):
        if active():
            silence()
            on_back(widget)

    if review and clips:
        practice()
    else:
        draw(model.initial)
    return [panel, u.button("返回学习库" if listen_first else "返回原稿", leave, compact=True)]


def build_selection_page(
    model: SelectionPageModel,
    *,
    on_apply_selected: Callable[[], Any],
    on_apply_full: Callable[[], Any],
) -> tuple[list[Any], list[tuple[Any, int, int]], Any]:
    rows: list[Any] = []
    controls: list[tuple[Any, int, int]] = []
    for paragraph in model.paragraphs:
        check = u.toga.Switch("", value=paragraph.checked)
        controls.append((check, paragraph.start, paragraph.end))
        rows.append(u.row(check, u.label(paragraph.text, size=17, flex=1, text_role="study")))
    status = u.label("", size=12, color=u.MUTED)
    widgets = [
        *rows,
        status,
        u.button("使用所选段落", lambda w: on_apply_selected(), primary=True),
        u.button("使用全文", lambda w: on_apply_full(), compact=True),
    ]
    return widgets, controls, status


def build_enrollment_action_widgets(
    model: EnrollmentActionModel,
    *,
    on_enroll: Callable[[], Any],
    on_retain: Callable[[str], Any],
    on_admission: Callable[[], Any],
) -> list[Any]:
    if model.kind == "enroll":
        return [u.button("加入学习计划", lambda w: on_enroll(), compact=True)]
    if model.kind == "retain":
        proposal_id = model.proposal_id or ""
        return [u.button("选择保留材料", lambda w, pid=proposal_id: on_retain(pid), compact=True)]
    if model.kind == "admission":
        return [u.button("加入已核能力", lambda w: on_admission(), compact=True)]
    return [
        u.label(
            "可先检查和查看已核说明；正式加入前还需补齐相应能力的教案与已核例句。",
            size=13,
            color=u.MUTED,
        )
    ]


def build_material_actions_widgets(
    model: MaterialActionsModel,
    *,
    enrollment_widgets: list[Any],
    on_senses: Callable[[], Any],
    on_pretest: Callable[[], Any],
    on_study: Callable[[], Any],
    on_extend: Callable[[], Any],
    on_pretest_added: Callable[[], Any],
) -> list[Any]:
    sense_actions = [u.button("选择对应词义", lambda w: on_senses())] if model.show_sense_button else []
    if not model.has_study_or_check:
        return sense_actions
    children: list[Any] = [
        *sense_actions,
        u.label(f"可检查 {model.check_count} 项相关内容", size=14),
        u.button(model.check_label, lambda w: on_pretest()),
    ]
    if model.has_targets:
        children.extend([
            u.button(model.study_label, lambda w: on_study()),
            *enrollment_widgets,
        ])
        if model.extension_count:
            children.append(
                u.button(f"追加新核实内容（{model.extension_count} 项）", lambda w: on_extend())
            )
    if model.extra_check_count:
        children.append(
            u.button(f"只检查新增内容（{model.extra_check_count} 项）", lambda w: on_pretest_added())
        )
    return children


def build_candidate_facts_page(
    model: CandidateFactsModel,
    *,
    on_speak: Callable[[], Any],
    on_back: Callable[[], Any],
) -> list[Any]:
    children: list[Any] = [
        u.label(model.title, size=24, text_role="study"),
        u.label(model.meaning, size=17),
    ]
    if model.reading:
        children.append(
            u.row(
                u.label(model.reading, size=18, text_role="study"),
                u.speaker_button(lambda w: on_speak()),
            )
        )
    children.append(u.button("回到材料", lambda w: on_back(), compact=True))
    return children


def build_admission_page(
    model: AdmissionPageModel,
    *,
    on_toggle: Callable[[Any], Any],
    on_confirm: Callable[[], Any],
    on_cancel: Callable[[], Any],
) -> tuple[list[Any], dict[str, dict[str, Any]], Any, Any]:
    controls: dict[str, dict[str, Any]] = {}
    rows: list[Any] = []
    status = u.label("", size=14, color=u.MUTED)
    for item in model.items:
        choices: dict[str, Any] = {}
        for option in item.abilities:
            control = u.switch(option.label, value=True)
            control.on_change = on_toggle
            choices[option.ability] = control
        controls[item.candidate_id] = choices
        rows.append(
            u.col(
                u.label(item.title, size=21, bold=True, text_role="study"),
                u.label(item.meaning, size=16),
                *choices.values(),
                *([u.label(item.waiting_text, size=12, color=u.MUTED)] if item.waiting_text else []),
            )
        )
    confirm_button = u.button("加入并继续学习", lambda w: on_confirm(), primary=True)
    widgets = [
        u.label("使用已核实的课程教案学习所选能力。", size=15),
        *rows,
        status,
        confirm_button,
        u.button("暂不加入", lambda w: on_cancel()),
    ]
    return widgets, controls, status, confirm_button


def build_lesson_revision_page(
    model: LessonRevisionModel,
    *,
    on_refresh: Callable[[], Any],
    on_later: Callable[[], Any],
) -> list[Any]:
    return [
        u.label(model.title, size=22, bold=True, text_role="study"),
        u.button("使用已核实的新讲解", lambda w: on_refresh(), primary=True),
        u.button("稍后继续", lambda w: on_later(), compact=True),
    ]


def build_study_done_page(
    *,
    enrollment_widgets: list[Any],
    on_pretest: Callable[[], Any],
    on_back: Callable[[], Any],
) -> list[Any]:
    return [
        u.button("检查相关内容", lambda w: on_pretest(), primary=True),
        *enrollment_widgets,
        u.button("回到材料", lambda w: on_back()),
    ]


def build_study_lesson_page(
    model: StudyLessonModel,
    *,
    lesson_widget: Any = None,
    on_speak: Callable[[str], Any],
    on_advance: Callable[[], Any],
    on_later: Callable[[], Any],
) -> list[Any]:
    caption = u.label(model.progress_text, size=13, color=u.MUTED)
    caption._feedback_fragment = dict(model.feedback_fragment)
    if model.dictionary_only:
        lesson = u.col(
            u.label(model.title, size=24, bold=True, text_role="study"),
            *(
                [
                    u.row(
                        u.label(model.reading, size=18, flex=1, text_role="study"),
                        u.speaker_button(lambda w, text=model.reading: on_speak(text)),
                    )
                ]
                if model.reading
                else []
            ),
            u.label(model.meaning, size=17),
            *(
                [u.label("这是所列词典义项；原句中的具体用法另行核验。", size=12, color=u.MUTED)]
                if model.show_dictionary_note
                else []
            ),
        )
    else:
        lesson = lesson_widget
    return [
        caption,
        lesson,
        u.button("继续", lambda w: on_advance(), primary=True),
        u.button("稍后继续", lambda w: on_later(), compact=True),
    ]


def build_enrollment_page(
    model: EnrollmentPageModel,
    *,
    on_confirm: Callable[[], Any],
    on_cancel: Callable[[], Any],
) -> tuple[list[Any], dict[str, dict[str, Any]], Any]:
    controls: dict[str, dict[str, Any]] = {}
    rows: list[Any] = []
    for item in model.items:
        choices: dict[str, Any] = {}
        for option in item.abilities:
            control = u.switch(option.label, value=option.checked)
            control.enabled = option.enabled
            choices[option.ability] = control
        controls[item.target_id] = choices
        rows.append(
            u.col(
                u.label(item.title, size=19, bold=True, text_role=item.text_role),
                *choices.values(),
            )
        )
    status = u.label("", size=13, color=u.MUTED)
    widgets = [
        u.label(model.message, size=16),
        *rows,
        status,
        u.button(model.confirm_label, lambda w: on_confirm(), primary=True),
        u.button("暂不加入", lambda w: on_cancel()),
    ]
    return widgets, controls, status


# --- Senses & secondary reference workspace --------------------------------------------------------------

def build_senses_page(
    model: SensesPageModel,
    *,
    on_choose: Callable[[int, str], Any],
    on_cancel: Callable[[], Any],
) -> tuple[list[Any], Any]:
    children: list[Any] = []
    status = u.label("", size=13, color=u.MUTED)
    for group in model.groups:
        children.append(u.label(group.title, size=22, bold=True, text_role="study"))
        children.append(u.label(group.meaning, size=16))
        for option in group.options:
            children.append(
                u.button(
                    option.caption,
                    lambda w, idx=group.row_index, sid=option.source_id: on_choose(idx, sid),
                    multiline=True,
                )
            )
        if not group.options:
            children.append(u.label("原义项依据已变化，暂保留待核。", size=14, color=u.MUTED))
    children.extend([
        status,
        u.button("暂不选择", lambda w: on_cancel(), compact=True),
    ])
    return children, status


def build_references_page(
    model: ReferencesPageModel,
    *,
    on_senses: Callable[[], Any],
    on_add_source: Callable[[], Any],
    on_open_claim: Callable[[str], Any],
    on_page: Callable[[int], Any],
    on_back: Callable[[], Any],
) -> list[Any]:
    children: list[Any] = []
    if model.show_sense_button:
        children.append(u.button("选择对应词义", lambda w: on_senses()))
    children.extend([
        u.button("添加参考摘录", lambda w: on_add_source()),
        u.label(model.source_count_text, size=13, color=u.MUTED),
    ])
    for row in model.rows:
        children.append(
            u.button(row.caption, lambda w, cid=row.claim_id: on_open_claim(cid), multiline=True)
        )
    if model.has_prev:
        children.append(u.button("上一页", lambda w: on_page(max(0, model.offset - 12))))
    if model.has_next:
        children.append(u.button("下一页", lambda w: on_page(model.offset + 12)))
    children.append(u.button("回到材料", lambda w: on_back()))
    return children


@dataclass(frozen=True)
class ReferenceSourceControls:
    label: Any
    locator: Any
    body: Any
    note: Any


def build_reference_source_page(
    model: ReferenceSourceFormModel,
    *,
    on_change: Callable[[Any], Any],
    on_save: Callable[[], Any],
    on_save_draft: Callable[[], Any],
    on_back: Callable[[], Any],
) -> tuple[list[Any], ReferenceSourceControls]:
    label = u.toga.TextInput(placeholder="词典、书名或参考资料名称", value=model.label)
    locator = u.toga.TextInput(placeholder="网址，或版本与页码", value=model.locator)
    body = u.toga.MultilineTextInput(
        placeholder="粘贴可核对的原文摘录",
        value=model.text,
        style=u.Pack(height=220),
    )
    note = u.label("", size=13, color=u.MUTED)
    for control in (label, locator, body):
        control.on_change = on_change
    widgets = [
        label,
        locator,
        body,
        u.label(
            "参考与学习原文分开。尚未发送的 AI 复核会使用这些摘录；已完成的意见保留原版本。",
            size=12,
            color=u.MUTED,
        ),
        note,
        u.button("保存参考", lambda w: on_save(), primary=True),
        u.button("保存草稿", lambda w: on_save_draft(), compact=True),
        u.button("返回", lambda w: on_back()),
    ]
    return widgets, ReferenceSourceControls(label=label, locator=locator, body=body, note=note)


@dataclass(frozen=True)
class ReferenceClaimControls:
    source: Any
    reference_text: Any
    excerpt: Any
    state: Any
    reason: Any
    notes: dict[str, Any]
    comparison: Any
    note: Any


def build_reference_claim_page(
    model: ReferenceClaimFormModel,
    *,
    on_change: Callable[[Any], Any],
    on_save: Callable[[], Any],
    on_back: Callable[[], Any],
) -> tuple[list[Any], ReferenceClaimControls]:
    labels = list(model.source_labels)
    source = u.selection(items=labels, value=labels[model.initial_source_index + 1])
    reference_text = u.label(model.initial_reference_text, size=13)
    excerpt = u.toga.MultilineTextInput(
        placeholder="粘贴所选参考中支持或反对本字段的连续原文",
        value=model.initial_excerpt,
        style=u.Pack(height=110),
    )
    state = u.selection(items=list(REFERENCE_STATES), value=model.initial_state_label)
    reason = u.toga.MultilineTextInput(
        placeholder="说明具体依据与适用范围",
        value=model.initial_reason,
        style=u.Pack(height=80),
    )
    comparison = u.toga.MultilineTextInput(
        placeholder="与独立复核是否相符；有分歧时说明如何依据参考解决",
        value=model.initial_comparison,
        style=u.Pack(height=80),
    )

    def source_changed(widget=None):
        index = labels.index(source.value) - 1
        reference_text.text = model.source_texts[index] if index >= 0 else ""
        on_change(widget)

    source.on_change = source_changed

    children: list[Any] = [
        u.label(model.facet_label, bold=True),
        u.label(model.claim_value_text, size=14),
        source,
        reference_text,
        excerpt,
        state,
        reason,
    ]
    notes: dict[str, Any] = {}
    for field in model.check_fields:
        control = u.toga.TextInput(placeholder=field.label, value=field.value)
        notes[field.key] = control
        children.extend([u.label(field.label, size=12, color=u.MUTED), control])
    if model.model_note:
        children.append(u.label(model.model_note, size=13))
    children.append(comparison)
    note = u.label(model.stale_draft_notice or "", size=13)
    children.append(note)

    for control in (excerpt, state, reason, comparison, *notes.values()):
        control.on_change = on_change

    children.extend([
        u.button("保存本项核据", lambda w: on_save(), primary=True),
        u.button("返回", lambda w: on_back()),
    ])
    return children, ReferenceClaimControls(
        source=source,
        reference_text=reference_text,
        excerpt=excerpt,
        state=state,
        reason=reason,
        notes=notes,
        comparison=comparison,
        note=note,
    )
