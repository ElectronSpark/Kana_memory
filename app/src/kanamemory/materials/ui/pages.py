"""Pure widget builders for material study, references and share inbox.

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
    ReadingGuide,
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

def reader_shortcuts(actions):
    if not actions:
        return ()
    return (u.row(*(u.button(caption, action, compact=True, flex=1, multiline=True)
                    for caption, action in actions)),)


def local_reading_form(text, *, active, on_save, on_open, guides=(), on_guide=None, can_listen=False,
                       on_import_pack=None, on_preview_pack=None):
    source = u.toga.MultilineTextInput(value=text, placeholder="粘贴有权使用的日文对白、漫画台词或带时间码的字幕，最多 4000 字",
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

    def source_changed(_widget, **kwargs):
        nonlocal restore
        if restore is not None and source.value and active():
            restore = None
            slot.clear()
            message.text = "已输入新内容，无法撤销上次清除。"

    source.on_change = source_changed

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
            token = object()
            old = (token, saved, source.value)
            save("")
            restore = old
            source.value = ""
            message.text = "原稿已清除，摘录保留。"
            slot.clear()
            slot.add(u.button("撤销清除", lambda widget: undo(widget, token), compact=True))
        except ValueError as exc:
            message.text = str(exc)

    def undo(widget, expected):
        nonlocal restore
        if not active() or restore is None or restore[0] is not expected:
            return
        if source.value:
            source_changed(widget)
            return
        try:
            _, previous, draft = restore
            save(previous)
            restore = None
            source.value = draft
            slot.clear()
            message.text = "已恢复原稿。"
        except ValueError as exc:
            message.text = str(exc)

    chooser = []
    if guides and on_guide:
        options = {f"{i}　{g.title}": g for i, g in enumerate(guides, 1)}
        picker = u.selection(items=list(options), value=next(iter(options)))

        def read(_widget, listen=False):
            if active() and picker.value in options:
                on_guide(options[picker.value], listen)

        buttons = [("开始精读", read)]
        if can_listen:
            buttons.append(("先听再读", lambda widget: read(widget, True)))
        narrow = u.narrow_controls()
        layout, style = (u.col, {}) if narrow else (u.row, {"flex": 1})
        chooser = [u.label("选读短篇", size=16, bold=True), picker,
                   layout(*(u.button(label, fn, **style) for label, fn in buttons)),
                   u.label("只在本次练习自评，不会替换下方原稿。", size=13, color=u.MUTED)]
    async def import_pack(widget, **kwargs):
        if active() and on_import_pack:
            await on_import_pack(widget, **kwargs)

    imports = [u.button("打开私用学习包", import_pack, compact=True)] if on_import_pack else []
    async def preview_pack(widget, **kwargs):
        if active() and on_preview_pack:
            await on_preview_pack(widget, **kwargs)
    if on_preview_pack:
        imports.append(u.button("私包学习预览", preview_pack, compact=True))
    return [*chooser, *imports, source, u.button("保存并逐句读", lambda _w: open_page(False), primary=True),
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
    original: Callable | None = None
    sentences: Callable | None = None


def _single_reading(text):
    return (bool(text) and len(text) <= 48 and text[0] != "ー"
            and all("ぁ" <= c <= "ゖ" or "ァ" <= c <= "ヺ" or c == "ー" for c in text))


def _reader_picker(units, button, picked, results, *, limit=48):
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
                picked(first, position + 1)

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
            nav.append(button("前一段", lambda: panel in results.children and render(offset - size, first),
                              compact=True, flex=1))
        if stop < len(units) and (limit is None or first is None or len("".join(units[first:stop])) < limit):
            nav.append(button("后一段", lambda: panel in results.children and render(stop, first),
                              compact=True, flex=1))
        if first is not None:
            nav.append(button("重选", lambda: panel in results.children and render(first // size * size),
                              compact=True, flex=1))
        if nav:
            panel.add(u.row(*nav))

    render(0)


def _reader_word_hints(extra, groups, button, speak, add, record):
    """Show one spelling at a time and disclose its dictionary senses separately."""
    if not groups:
        return
    choices = u.col()
    detail = u.col()
    extra.add(u.label("词典候选，读音和词义需结合上下文判断。", size=13, color=u.MUTED), choices, detail)

    def select(term, hits):
        if detail not in extra.children:
            return
        detail.clear()
        card = u.col()
        detail.add(card)
        record()

        def live():
            return detail in extra.children and card in detail.children

        senses = u.col()

        def reveal():
            if not live() or trigger not in senses.children:
                return
            senses.clear()
            for word in hits:
                _, reading, gloss = word
                if len(hits) > 1:
                    senses.add(u.label(reading, size=14, text_role="study"))
                senses.add(u.label(gloss or "暂无释义", size=14))
                if add:
                    senses.add(button("摘录这个词", lambda w=word: live() and add(w), compact=True))

        for reading in dict.fromkeys(word[1] for word in hits):
            row = [u.label(f"{term}　{reading}", size=17, text_role="study", flex=1)]
            if speak and _single_reading(reading):
                row.append(button("听读音", lambda r=reading: live() and speak(r), compact=True))
            card.add(u.row(*row))
        trigger = button("看词义", reveal, compact=True)
        senses.add(trigger)
        card.add(senses)

    for term, hits in groups:
        choices.add(button(f"{term} · 看读音", lambda t=term, h=hits: select(t, h), compact=True,
                           text_role="study"))


def _reading_panel():
    # The nested reader shares the viewport with its return action.
    return u.answer_body(flex=1) if u.current_platform == "android" else u.col()


def build_guide_page(guide: ReadingGuide, *, active, on_back, on_lookup, on_speak, on_stop, listen_first=False):
    """A separate visit. Keep the local editor, saved position, and assessment queue untouched."""
    panel = _reading_panel()
    serial = 0
    outcomes = {}
    helped = set()
    playing = False

    def speak(value):
        nonlocal playing
        on_speak(value)
        playing = True

    def stop():
        nonlocal playing
        if playing:
            on_stop()
            playing = False

    def reset():
        nonlocal serial
        stop()
        serial += 1
        panel.clear()
        current = serial
        return lambda: current == serial and active()

    def drill(new, listen=False):
        live = reset()

        def lookup(value):
            helped.add(new)
            return on_lookup(value)

        panel.add(*build_reader_page(
            guide.transfer if new else guide.passage, active=live, on_back=lambda _: show(new), listen_first=listen,
            on_mark=None, on_lookup=lookup, on_speak=speak if on_speak else None,
            on_stop=stop, return_caption="返回短篇"))

    def show(new=False):
        live = reset()
        page = guide.transfer if new else guide.passage
        status = u.label("", size=13, color=u.MUTED)
        u.announce_changes(status)

        def button(text, action, **style):
            def press(_widget):
                if live():
                    try:
                        action()
                    except ValueError as exc:
                        status.text = str(exc)
            return u.button(text, press, **style)

        def report(clear):
            outcomes[new] = (clear, new in helped)
            render_outcome()

        def leave():
            reset()
            on_back(None)

        heading = u.label("换句自测" if new else guide.title, size=18, bold=True)
        u.announce_changes(heading, heading=True)
        panel.add(heading, u.label("先想一想，谁做了什么？", size=14, color=u.MUTED))
        for line in page.lines:
            panel.add(u.label(line.text, size=21, text_role="study"))

        def actions(pairs):
            controls = {}
            for offset in range(0, len(pairs), 2):
                pair = pairs[offset:offset + 2]
                vertical = len(pair) == 1 or u.narrow_controls()
                for label, action in pair:
                    controls[label] = button(label, action, compact=True, **({} if vertical else {"flex": 1}))
                widgets = [controls[label] for label, _ in pair]
                if vertical:
                    panel.add(*widgets)
                else:
                    panel.add(u.row(*widgets))
            return controls

        for space in u.answer_space(tail=True):
            panel.add(space)
        tools = [("逐句读与查词", lambda: drill(new))]
        if on_speak and all(line.speech for line in page.lines):
            spoken = " ".join(line.speech for line in page.lines)
            tools.append(("听全文", lambda: speak(spoken)))
        actions(tools)
        if not new:
            groups = [
                ("看主句", (guide.main_clause,)),
                ("修饰与省略", (*guide.modifiers, *guide.omissions)),
                ("看读音", (guide.reading,)),
                ("看译文", (guide.translation,)),
                ("相关语法", tuple(f"{title}　{meaning}" for title, meaning in guide.related)),
                ("出处与许可", (guide.attribution, guide.license)),
            ]
            detail = u.col()
            opened = None

            def toggle(key):
                nonlocal opened
                if opened:
                    triggers[opened].text = opened
                detail.clear()
                opened = None if opened == key else key
                if opened:
                    if key != "出处与许可":
                        helped.add(False)
                    triggers[key].text = "收起" + key
                    for row in dict(groups)[key]:
                        detail.add(u.label(row, size=16, text_role="study"))

            triggers = actions([(title, lambda key=title: toggle(key)) for title, rows in groups if rows])
            panel.add(detail)
        assessment = u.label("只作自评，不计入课程成绩。", size=13, color=u.MUTED)
        u.announce_changes(assessment)

        def render_outcome():
            clear, assisted = outcomes[new]
            result = "理解了" if clear else "还没读懂"
            assessment.text = f"本次自评 · {result}" + ("（用过提示）" if assisted else "")

        if new in outcomes:
            render_outcome()
        panel.add(assessment)
        actions([("还没读懂", lambda: report(False)), ("理解了", lambda: report(True))])
        panel.add(button("回看原文" if new else "换一句试试", lambda: show(not new), primary=True),
                  status, button("返回选读", leave, compact=True))

    if listen_first:
        drill(False, listen=True)
    else:
        show()
    return [panel]


class _ReaderVisit:
    """Own playback and invalidate controls whenever a sentence or reader panel changes."""

    def __init__(self, panel, active, on_speak, on_stop):
        self.panel, self.active = panel, active
        self.on_speak, self.on_stop = on_speak, on_stop
        self.generation = 0
        self.played = False

    def speak(self, text):
        self.on_speak(text)
        self.played = True

    def close(self):
        self.generation += 1
        if self.played and self.on_stop:
            self.on_stop()
        self.played = False

    def start_page(self):
        self.close()
        current = self.generation
        self.panel.clear()
        status = u.label("", size=13, color=u.MUTED)
        u.announce_changes(status)

        def button(title, action, **kwargs):
            def handle(_widget):
                if current == self.generation and self.active():
                    try:
                        action()
                    except ValueError as exc:
                        status.text = str(exc)
            return u.button(title, handle, **kwargs)

        return button, status


def build_reader_page(
    model: ReaderPage, *, active: Callable, on_back: Callable, on_mark: Callable | None,
    on_speak: Callable | None, on_lookup: Callable, clips: ClipActions | None = None, review=False,
    on_support: Callable | None = None, listen_first=False, on_stop: Callable | None = None,
    on_word_hints: Callable | None = None, return_caption: str | None = None,
    on_matching_lines: Callable | None = None, on_grammar_hints: Callable | None = None,
) -> list[Any]:
    """One anchored sentence, with optional audio and dictionary help off the main path."""
    panel = _reading_panel()
    skipped = set()
    review_origin = None
    lookups = ReaderLookups()
    # Per-visit self reports by line. Never record a voice sample, text or grade.
    retold: dict[int, bool] = {}
    contextual_recalls: dict[tuple[str, int], bool] = {}
    # One explicitly chosen dictionary candidate per exact occurrence, for this reader visit only.
    recall_later = {}
    listen_later: set[int] = set()
    visit = _ReaderVisit(panel, active, on_speak, on_stop)
    start_page, speak = visit.start_page, visit.speak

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

    def listen_clips(queue, resume):
        marked = set()

        def show(position, revealed=False):
            item, text, speech = queue[position]
            button, status = start_page()
            panel.add(u.label(f"摘录复听 {position + 1} / {len(queue)} · 不改复习日期", size=14, color=u.MUTED))

            def present():
                if not any(card.item == item for card in clips.cards()):
                    raise ValueError("这条摘录已变化，请返回摘录复习。")
                return True

            if revealed:
                panel.add(u.label(text, size=21, text_role="study"))
            panel.add(button("听这一句", lambda: present() and speak(speech), primary=True),
                      button("遮住原句" if revealed else "核对原句",
                             lambda: (revealed or present()) and show(position, not revealed), compact=True))

            def toggle():
                if item in marked:
                    marked.remove(item)
                else:
                    marked.add(item)
                show(position, revealed)

            panel.add(button("取消再听" if item in marked else "标记再听", toggle, compact=True))
            nav = []
            if position:
                nav.append(button("上一句", lambda: show(position - 1), flex=1, compact=True))
            if position + 1 < len(queue):
                nav.append(button("下一句", lambda: show(position + 1), flex=1, primary=True))
            if nav:
                panel.add(u.row(*nav))
            if marked:
                panel.add(button(f"只听标记的 {len(marked)} 句",
                                 lambda: listen_clips(tuple(row for row in queue if row[0] in marked), resume),
                                 compact=True))
            panel.add(button("返回摘录复习", resume, compact=True), status)

        show(0)

    def practice(show_all=False, reveal=False, message="", *, form_first=False, expected=None, in_sentence=False):
        nonlocal review_origin
        cards = clips.cards()
        queue = [c for c in cards if (show_all or c.due) and c.item not in skipped]
        listen_queue = tuple(queue)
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
            future = [c.item.due for c in cards if not c.due]
            if future:
                first = min(future)
                panel.add(u.label(f"下次到期 {first} · {future.count(first)} 条", size=14, color=u.MUTED))
        else:
            card = queue[0]
            item = card.item
            if not card.due:
                panel.add(u.label("下次复习 " + item.due, size=13))
            audible = bool(card.speech and on_speak)
            word = bool(item.reading and item.reading != item.text)
            source = clips.original(card) if clips.original else None
            masked = in_sentence and source and not reveal
            if masked:
                panel.add(u.label("根据原句想想空缺的词 · 不计分", size=14, color=u.MUTED),
                          u.label(source.masked, size=21, text_role="study"))
                if on_speak and source.speech:
                    panel.add(button("听原句", lambda: speak(source.speech), compact=True))
                panel.add(button("核对原句和摘录",
                                 lambda: practice(show_all, True, expected=item, in_sentence=True), primary=True))
            elif audible and (reveal or not form_first):
                panel.add(button("听摘录", lambda: speak(card.speech), primary=True))
            if masked:
                panel.add(button("返回摘录提示", lambda: practice(show_all, expected=item), compact=True))
            elif not reveal and word and (form_first or not audible):
                panel.add(u.label(item.text, size=22, text_role="study"),
                          button("核对读音和词义", lambda: practice(show_all, True, expected=item), primary=True))
            elif not reveal and audible:
                panel.add(button("看摘录", lambda: practice(show_all, True, expected=item)))
                if word:
                    panel.add(button("先看词形", lambda: practice(show_all, form_first=True, expected=item), compact=True))
            else:
                if source and in_sentence:
                    panel.add(u.label(source.sentence, size=20, text_role="study"),
                              u.label("以下是摘录时选择的词典候选，请结合原句核对。", size=13, color=u.MUTED))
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
                    narrow = u.narrow_controls()
                    layout, style = (u.col, {}) if narrow else (u.row, {"flex": 1})
                    panel.add(layout(button("3 天后再练", lambda: change("three_days"), compact=True,
                                            multiline=True, **style),
                                     button("一周后再练", lambda: change("week"), compact=True,
                                            multiline=True, **style)))
                panel.add(button("移出摘录", lambda: change("remove"), compact=True))
            if source and not masked:
                panel.add(button("遮住词，读原句", lambda: practice(show_all, expected=item, in_sentence=True),
                                 compact=True))

            def change(action):
                due = clips.change(item, action)
                practice(False, message="已移出摘录。" if action == "remove" else f"已安排在 {due} 再练。")

            def skip():
                skipped.add(item)
                practice(show_all)

            panel.add(button("跳过这条", skip, compact=True))
            if on_speak and clips.sentences:
                def start_listening():
                    sentences = clips.sentences(listen_queue)
                    if not sentences:
                        raise ValueError("没有可朗读的原句。词摘录需要对应的原稿。")
                    listen_clips(sentences, lambda: practice(show_all, reveal, message, form_first=form_first,
                                                            expected=item, in_sentence=in_sentence))

                panel.add(button("逐句复听摘录", start_listening, compact=True))

        def restart():
            skipped.clear()
            practice(not show_all)

        if cards:
            panel.add(button("只练到期" if show_all else "查看全部摘录", restart, compact=True))
        panel.add(u.label("摘录只在个人记录和备份中保存，不改变课程进度。", size=12, color=u.MUTED), status)

    def undo(show_all):
        clips.undo()
        practice(show_all)

    def parse_sentence(index):
        """Learner-selected spans remain local to this visit. Never infer a missing subject."""
        units = model.lines[index].units
        spans = {}

        def rebuild(step=0):
            """Reveal the learner's main clause first, irrespective of the order on the page."""
            button, status = start_page()
            line = model.lines[index]
            cursor, pieces = 0, []
            for role, (first, stop) in sorted(spans.items(), key=lambda pair: pair[1]):
                pieces.append("".join(units[cursor:first]))
                if step == 2 or (step == 1 and role == "主句"):
                    pieces.append("【" + "".join(units[first:stop]) + "】")
                else:
                    pieces.append("〔" + role + "〕")
                cursor = stop
            pieces.append("".join(units[cursor:]))
            panel.add(u.label(("先想主句 · 不计分", "把修饰语放回去", "对照自己选的两处")[step], size=15),
                      u.label("".join(pieces), size=21, text_role="study"))
            if on_speak and line.speech:
                panel.add(button("听完整句", lambda: speak(line.speech), compact=True))
            if step < 2:
                panel.add(button(("核对主句", "核对修饰语")[step], lambda: rebuild(step + 1), primary=True))
            else:
                panel.add(button("再还原一次", rebuild, compact=True))
            panel.add(button("回到拆句", show, compact=True), status)

        def show(picking=None, masked=None, context=False):
            button, _ = start_page()
            panel.add(u.label("自己拆句 · 仅本次自查", size=14, bold=True))
            if masked:
                start, end = spans[masked]
                panel.add(u.label("".join(units[:start]) + "＿＿" + "".join(units[end:]),
                                  size=21, text_role="study"))
                panel.add(button(f"核对{masked}", show, primary=True))
            else:
                panel.add(u.label(model.lines[index].text, size=21, text_role="study"))
                if picking:
                    def select(start, end):
                        spans[picking] = start, end
                        show()

                    result = u.col()
                    panel.add(u.label(f"选出{picking}", size=14), result)
                    _reader_picker(units, button, select, result, limit=None)
                    panel.add(button("取消选取", show, compact=True))
                else:
                    for role, prompt in (("主句", "句子主要说了什么？先找句尾的谓语。"),
                                         ("修饰语", "哪一段在说明后面的词？试试去掉它。")):
                        panel.add(u.label(prompt, size=14, color=u.MUTED))
                        buttons = [button(("重选" if role in spans else "选") + role,
                                          lambda r=role: show(picking=r), compact=True, flex=1)]
                        if role in spans:
                            start, end = spans[role]
                            panel.add(u.label("".join(units[:start]) + "【" + "".join(units[start:end]) + "】"
                                              + "".join(units[end:]), size=17, text_role="study"))
                            buttons.append(button(f"遮住{role}", lambda r=role: show(masked=r),
                                                  compact=True, flex=1))
                        panel.add(u.row(*buttons))
                        if role in spans and on_matching_lines:
                            phrase = "".join(units[start:end])
                            matches = on_matching_lines(model.lines, index, phrase)
                            if matches:
                                panel.add(button(f"换句回想{role}片段 · {len(matches)} 句",
                                                 lambda m=matches: compare_lines(index, None, m, on_parse=show),
                                                 compact=True))
                    if len(spans) == 2:
                        (_, stop), (first, _) = sorted(spans.values())
                        if stop <= first:
                            panel.add(button("分两步还原原句", rebuild, primary=True))
                        else:
                            panel.add(u.label("两处有重叠。重选不重叠的部分后，可以分步还原。", size=13, color=u.MUTED))
                    if len(model.lines) > 1:
                        panel.add(button("收起上下句" if context else "看上下句找省略",
                                         lambda: show(context=not context), compact=True))
                        if context:
                            panel.add(u.label("谁做的？对谁说的？原文没交代时可以保留疑问。", size=14))
                            for i, title in ((index - 1, "上句"), (index + 1, "下句")):
                                if 0 <= i < len(model.lines):
                                    panel.add(u.label(title + " · " + model.lines[i].text,
                                                      size=16, text_role="study"))
            panel.add(button("结束拆句", lambda: draw(index, False), compact=True))

        show()

    def draw_candidate(button, index, start, word, revealed):
        form, reading, gloss = word
        source = model.lines[index].text
        marked = source[:start] + "【" + form + "】" + source[start + len(form):]
        panel.add(u.label("想想标记处的读音和意思 · 不计分", size=14, color=u.MUTED),
                  u.label(marked, size=21, text_role="study"))
        if revealed:
            panel.add(u.label("你选择的词典候选，请结合上下文判断。", size=13, color=u.MUTED))
            if reading and reading != form:
                panel.add(u.label(reading, size=19, text_role="study"))
            if gloss:
                panel.add(u.label(gloss, size=16))
            if on_speak and _single_reading(reading):
                panel.add(button("听读音", lambda: speak(reading), compact=True))

    def word_recall(index, lookup, word, revealed=False):
        """Practice the candidate the reader chose, without asserting its sense in this sentence."""
        button, _ = start_page()
        value, _, start = lookup
        draw_candidate(button, index, start, word, revealed)
        if revealed:
            panel.add(button("再遮一次", lambda: word_recall(index, lookup, word), compact=True))
        else:
            panel.add(button("核对词典候选", lambda: word_recall(index, lookup, word, True), primary=True))
        key = index, start, value

        def toggle():
            if recall_later.get(key) == word:
                del recall_later[key]
            else:
                recall_later[key] = word
            word_recall(index, lookup, word, revealed)

        caption = ("取消稍后回想" if recall_later.get(key) == word else
                   "换成这个候选" if key in recall_later else "稍后回想这个词")
        panel.add(button(caption, toggle, compact=True),
                  u.label("只在本次阅读保留，离开后清空。", size=13, color=u.MUTED))
        panel.add(button("回到查词结果", lambda: draw(index, False, lookup=lookup), compact=True))

    def revisit_words(origin):
        keys = tuple(recall_later)

        def turn(position, revealed=False):
            button, _ = start_page()
            if position == len(keys):
                remaining = len(recall_later)
                panel.add(u.label(f"已回想 {len(keys)} 处，保留 {remaining} 处。", size=17))
                if remaining:
                    panel.add(button(f"再想保留的 {remaining} 处", lambda: revisit_words(origin), primary=True))
            else:
                key = keys[position]
                index, start, _ = key
                panel.add(u.label(f"本次查词回想 · {position + 1}/{len(keys)} · 第 {index + 1} 句", size=14))
                draw_candidate(button, index, start, recall_later[key], revealed)

                def advance(remove):
                    if remove:
                        del recall_later[key]
                    turn(position + 1)

                if revealed:
                    panel.add(u.row(button("想起了，移出", lambda: advance(True), flex=1),
                                    button("保留再想", lambda: advance(False), flex=1)))
                else:
                    panel.add(button("核对词典候选", lambda: turn(position, True), primary=True))
            panel.add(button("回到刚才读的位置", lambda: draw(origin, False), compact=True))

        if keys:
            turn(0)

    def recall_fragment(index, location, captions, reveal=False):
        button, status = start_page()
        line = model.lines[index]
        panel.add(u.label("按原句补回画线处 · 不计分", size=14, color=u.MUTED),
                  u.label(location.marked if reveal else location.masked, size=21, text_role="study"))
        if reveal:
            for caption in captions:
                panel.add(u.label(caption, size=15))
        if on_speak and line.speech:
            panel.add(button("听完整句", lambda: speak(line.speech), compact=True))
        panel.add(button("再遮一次" if reveal else "核对原句",
                         lambda: recall_fragment(index, location, captions, not reveal), primary=True),
                  button("回到例句讲解", lambda: draw(index, False, reopen_support=True), compact=True), status)

    def read_marked(index, aid, position=0, reveal=False):
        button, _ = start_page()
        parts = aid.reading_locations
        _, reading = aid.word_readings[position]
        panel.add(u.label(f"回想标记处的读音 · {position + 1}/{len(parts)} · 不计分", size=14, color=u.MUTED),
                  u.label(parts[position].marked, size=21, text_role="study"))
        if reveal:
            panel.add(u.label(reading, size=20, text_role="study"))
            if on_speak and _single_reading(reading):
                panel.add(button("听读音", lambda: speak(reading), compact=True))
            panel.add(button("再遮一次", lambda: read_marked(index, aid, position), compact=True))
        else:
            panel.add(button("核对这一处", lambda: read_marked(index, aid, position, True), primary=True))
        if position + 1 < len(parts):
            panel.add(button("下一处", lambda: read_marked(index, aid, position + 1), primary=reveal))
        if position:
            panel.add(button("上一处", lambda: read_marked(index, aid, position - 1), compact=True))
        panel.add(button("回到本句讲解", lambda: draw(index, False, reopen_support=True), compact=True))

    def replay_marked(origin, position=0, reveal=False):
        """Local listening only. Never move the source bookmark or create a clip."""
        if not listen_later:
            draw(origin, True)
            return
        queue = sorted(listen_later)
        if not 0 <= position < len(queue):
            return
        button, status = start_page()
        index = queue[position]
        line = model.lines[index]

        def remove():
            listen_later.discard(index)
            replay_marked(origin, min(position, len(listen_later) - 1))

        panel.add(u.label(f"复听 {position + 1} / {len(queue)} · 原稿第 {index + 1} 句", size=14, color=u.MUTED))
        if reveal:
            panel.add(u.label(line.text, size=22, text_role="study"))
        panel.add(u.row(button("听这一句", lambda: speak(line.speech), flex=1),
                        button("隐藏原文" if reveal else "看原文",
                               lambda: replay_marked(origin, position, not reveal), flex=1)))
        nav = []
        if position:
            nav.append(button("上一条复听", lambda: replay_marked(origin, position - 1), flex=1, compact=True))
        if position + 1 < len(queue):
            nav.append(button("下一条复听", lambda: replay_marked(origin, position + 1), flex=1, primary=True))
        if nav:
            panel.add(u.row(*nav))
        panel.add(button("移出复听", remove, compact=True),
                  button(f"回到原稿第 {origin + 1} 句", lambda: draw(origin, True), compact=True),
                  u.label("复听列表仅本次有效，不会加入摘录。", size=12, color=u.MUTED), status)

    def compare_lines(origin, previous, matches, position=0, reveal=False, *, on_parse=None):
        button, status = start_page()
        match = matches[position]
        recall_key = (previous[0], match.source) if on_parse is None and previous[1] else None
        panel.add(u.label(f"同一写法 · {position + 1} / {len(matches)} · 原稿第 {match.source + 1} 句", size=14),
                  u.label("回想遮住的部分。写法相同，读音和意思可能不同。", size=14),
                  u.label(match.sentence if reveal else match.masked, size=21, text_role="study"))
        if recall_key is not None and not reveal:
            panel.add(u.label("先用自己的话说说这个词放在新句里是什么意思。", size=14))
        if on_speak and match.speech:
            panel.add(button("听整句", lambda: speak(match.speech), compact=True))

        def move(i, show=False):
            compare_lines(origin, previous, matches, i, show, on_parse=on_parse)

        if reveal:
            source = "刚才拆解" if on_parse else "刚才查词"
            panel.add(u.label(f"{source}的第 {origin + 1} 句", size=13, color=u.MUTED),
                      u.label(model.lines[origin].text, size=18, text_role="study"),
                      button("再遮一次", lambda: move(position), compact=True),
                      button("到原稿读这句", lambda: draw(match.source, False), compact=True))
            if recall_key is not None:
                def rate_recall(value):
                    if value is None:
                        contextual_recalls.pop(recall_key, None)
                    else:
                        contextual_recalls[recall_key] = value
                    move(position, True)

                panel.add(u.label("这次能说清它在新句里的意思吗？词典义项可回到查词结果查看。",
                                  size=14),
                          u.row(button("能说清", lambda: rate_recall(True), compact=True, flex=1),
                                button("还不确定", lambda: rate_recall(False), compact=True, flex=1)))
                if recall_key in contextual_recalls:
                    panel.add(u.label("本处自评 · " + ("能说清" if contextual_recalls[recall_key] else "还不确定"),
                                      size=13, color=u.MUTED),
                              button("清除本处自评", lambda: rate_recall(None), compact=True))
        else:
            panel.add(button("核对原句", lambda: move(position, True), primary=True))
        nav = []
        if position:
            nav.append(button("前一处", lambda: move(position - 1), flex=1, compact=True))
        if position + 1 < len(matches):
            nav.append(button("后一处", lambda: move(position + 1), flex=1, compact=True))
        if nav:
            panel.add(u.row(*nav))
        if on_parse:
            panel.add(button("回到拆句", on_parse, compact=True), status)
        else:
            panel.add(button("回到查词结果", lambda: draw(origin, False, lookup=previous), compact=True), status)

    def retell(index, *, reveal=False):
        button, status = start_page()
        line = model.lines[index]

        def rate(got_it):
            if got_it is None:
                retold.pop(index, None)
            else:
                retold[index] = got_it
            draw(index, False)

        panel.add(u.label(f"第 {index + 1} 句 · 复述大意", size=16, bold=True))
        if reveal:
            panel.add(u.label(line.text, size=22, text_role="study"),
                      u.label("意思和原句一致吗？留意谁做了什么，有没有否定。不要求逐字一样。", size=15),
                      u.row(button("说清了", lambda: rate(True), flex=1),
                            button("还不确定", lambda: rate(False), flex=1)))
        else:
            panel.add(u.label("用自己的话说说这句的意思。可以用中文，也可以用日语。", size=16),
                      button("对照原句", lambda: retell(index, reveal=True), primary=True))
        if index in retold:
            panel.add(button("清除这句自评", lambda: rate(None), compact=True))
        panel.add(u.label("不录音。只在本次阅读保留每句最后的自评，不影响复习。", size=13, color=u.MUTED),
                  button("返回这句", lambda: draw(index, False), compact=True), status)

    def draw(index, hidden=None, *, lookup=None, reopen_support=False):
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
        reported = None

        def show_lookups():
            if reported is not None:
                checked = sum(i in lookups.counts for i in retold)
                reported.text = f"本次自评 · {len(retold)} 句中说清了 {sum(retold.values())} 句，查过词 {checked} 句。"
                if contextual_recalls:
                    reported.text += (f" 换句回想 · 自报能说清 {sum(contextual_recalls.values())}/"
                                      f"{len(contextual_recalls)} 处。")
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

        def locate(*, time_only=False):
            extra.clear()
            labels = [f"{i + 1}　{part.timestamp}" if time_only else
                      f"{i + 1}　{part.timestamp + '　' if part.timestamp else ''}{part.text[:24]}"
                      for i, part in enumerate(model.lines)]
            picker = u.selection(items=labels, value=labels[index])

            def jump():
                if picker in extra.children and picker.value in labels:
                    draw(labels.index(picker.value), True if time_only else None)

            extra.add(picker, button("读这一句", jump, compact=True))
            if time_only:
                return
            for i in range(max(index - 1, 0), min(index + 2, len(model.lines))):
                extra.add(u.label(model.lines[i].text, size=18 if i == index else 15,
                                  bold=i == index, text_role="study"))

        def record_lookup(found):
            lookups.record(index, found=found)
            show_lookups()

        def support():
            extra.clear()
            aid = on_support(line.text)

            def fragment_hint(position, location, title, captions):
                body = u.col()
                caption = f"片段 {position + 1} · {location.quote}"

                def toggle():
                    if body not in extra.children:
                        return
                    if body.children:
                        body.clear()
                        trigger.text = caption
                        return
                    body.add(u.label(location.marked, size=17, text_role="study"))
                    if title != location.quote:
                        body.add(u.label(title, size=15, text_role="study"))
                    for value in captions:
                        body.add(u.label(value, size=14))
                    if location.masked:
                        retry = button("遮住这处再想",
                                       lambda: body in extra.children and retry in body.children
                                       and recall_fragment(index, location, captions), compact=True)
                        body.add(retry)
                    trigger.text = "收起" + caption

                trigger = button(caption, toggle, compact=True, text_role="study")
                extra.add(trigger, body)

            if not aid:
                extra.add(u.label("例句库没有这句的讲解。可以用本地词典查词。", size=13, color=u.MUTED))
                candidates = on_grammar_hints(line.text) if on_grammar_hints else ()
                if candidates:
                    extra.add(u.label("课名中有相同写法，具体用法请结合原句判断。", size=13, color=u.MUTED))
                    for pos, (location, captions) in enumerate(candidates):
                        fragment_hint(pos, location, location.quote, captions)
                if on_word_hints and line.terms:
                    _reader_word_hints(extra, on_word_hints(line.text), button, speak if on_speak else None,
                                       add if clips else None, lambda: record_lookup(True))
                return

            for pos, (title, captions) in enumerate(aid.hints):
                location = aid.locations[pos] if pos < len(aid.locations) else None
                if location:
                    fragment_hint(pos, location, title, captions)
                else:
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

            if (aid.reading_locations and len(aid.reading_locations) == len(aid.word_readings)
                    and "【" not in line.text and "】" not in line.text):
                recall = button("逐处回想读音", lambda: recall in extra.children and read_marked(index, aid),
                                compact=True)
                extra.add(recall)
            disclosure("句中读音", "\n".join(f"{s}　{r}" for s, r in aid.word_readings), "study")
            disclosure("整句读音", aid.reading, "study")
            disclosure("语序参考（实验）", aid.order, "ui")
            disclosure("整句译文", aid.translation, "ui")

        def dictionary(previous=None):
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
                if results not in extra.children:
                    return
                shortcuts.clear()
                def picked(first, stop):
                    search("".join(line.units[first:stop]), start=len("".join(line.units[:first])))
                _reader_picker(line.units, button, picked, results)

            def search(value, cached=None, start=None):
                if results not in extra.children:
                    return
                results.clear()
                if not shortcuts.children:
                    suggest()
                query.value = value
                if cached is None:
                    try:
                        hits = on_lookup(value)
                    except ValueError as exc:
                        results.add(u.label(str(exc), size=13))
                        return
                    record_lookup(bool(hits))
                else:
                    hits = cached
                if start is None and value and line.text.find(value) == line.text.rfind(value):
                    start = line.text.find(value)
                if not hits:
                    results.add(u.label("没查到。试试原形或假名。", size=13))
                current = u.col()
                results.add(current)

                def live():
                    return results in extra.children and current in results.children

                matches = on_matching_lines(model.lines, index, value) if on_matching_lines else ()
                if matches:
                    current.add(button(f"在另 {len(matches)} 句里回想",
                                       lambda: live() and compare_lines(index, (value, hits, start), matches),
                                       compact=True))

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
                    if (start is not None and start >= 0 and value and value == form and form != reading
                            and reading and line.text.startswith(form, start) and "【" not in line.text
                            and "】" not in line.text):
                        current.add(button("放回原句回想",
                            lambda w=(form, reading, gloss): live() and word_recall(index, (value, hits, start), w),
                            compact=True))

            extra.add(u.row(query, button("查词", lambda: search(query.value or ""), compact=True)))
            if line.units:
                extra.add(button("从原句选词", pick, compact=True))
            suggest()
            extra.add(shortcuts, results)
            if previous:
                search(*previous)

        position = f"第 {index + 1} / {len(model.lines)} 句"
        if line.timestamp:
            position += f" · {line.timestamp}"
        panel.add(u.label(position, size=13, color=u.MUTED))
        if not hidden:
            panel.add(u.label(line.text, size=22, text_role="study"))
        if hidden:
            for space in u.answer_space(tail=True):
                panel.add(space)
        if can_speak:
            panel.add(u.row(button("听这一句", lambda: speak(line.speech), flex=1),
                            button("看原文" if hidden else "隐藏原文", lambda: draw(index, not hidden), flex=1)))
        elif hidden:
            panel.add(u.label("这句暂时无法朗读。可看原文或跳过。", size=14),
                      button("看原文", lambda: draw(index, False)))
        elif listen_first:
            panel.add(button("隐藏原文", lambda: draw(index, True), compact=True))
        if hidden and on_speak:
            neighbors = []
            for pos, title in ((index - 1, "听前一句"), (index + 1, "听后一句")):
                if 0 <= pos < len(model.lines) and model.lines[pos].speech:
                    neighbors.append(button(title, lambda i=pos: speak(model.lines[i].speech), flex=1, compact=True))
            if neighbors:
                panel.add(u.row(*neighbors))
        previous = button("上一句", lambda: draw(index - 1, listen_first or hidden), flex=1, compact=True)
        following = button("下一句", lambda: draw(index + 1, listen_first or hidden), flex=1, primary=True)
        previous.enabled = index > 0
        following.enabled = index + 1 < len(model.lines)
        panel.add(u.row(previous, following))
        if hidden and on_speak:
            later = u.col()

            def render_later():
                later.clear()
                row = u.row()

                def toggle_later():
                    if row not in later.children:
                        return
                    if index in listen_later:
                        listen_later.remove(index)
                    else:
                        listen_later.add(index)
                    render_later()

                if can_speak:
                    row.add(button("取消复听" if index in listen_later else "稍后复听", toggle_later,
                                   compact=True, flex=1))
                if listen_later:
                    row.add(button(f"只复听 {len(listen_later)} 句",
                                   lambda: row in later.children and replay_marked(index), compact=True, flex=1))
                later.add(row)

            if can_speak or listen_later:
                render_later()
                panel.add(later)
        if hidden and line.timestamp:
            panel.add(button("按时间选句", lambda: locate(time_only=True), compact=True))
        if not hidden:
            panel.add(u.row(button("上下文与选句", locate, flex=1, compact=True),
                            button("本地词典", dictionary, flex=1, compact=True)))
            if on_support:
                panel.add(button("查本地例句讲解", support, compact=True))
            practice_actions = []
            if len(line.units) > 1:
                practice_actions.append(button("自己拆句", lambda: parse_sentence(index), flex=1, compact=True))
            practice_actions.append(button("再复述一次" if index in retold else "试着复述",
                                           lambda: retell(index), flex=1, compact=True))
            panel.add(u.row(*practice_actions))
            if retold or contextual_recalls:
                reported = u.label("", size=13, color=u.MUTED)
                panel.add(reported)
                pending = [i for i, ok in retold.items() if not ok and i != index]
                if pending:
                    target = pending[0]
                    panel.add(button(f"回看没说清的第 {target + 1} 句",
                                     lambda: draw(target, listen_first), compact=True))
        panel.add(extra)
        if lookup and not hidden:
            dictionary(lookup)
        elif reopen_support and on_support and not hidden:
            support()
        if review_origin is not None:
            show_all, item = review_origin
            panel.add(button("回到这条摘录", lambda: practice(show_all, True, expected=item), primary=True))
        if clips and not hidden:
            panel.add(u.row(button("摘录原句", add, compact=True, flex=1),
                            button("摘录复习", practice, compact=True, flex=1)),
                      u.label("选中的词句会存入个人记录和备份。", size=12, color=u.MUTED))
        show_lookups()
        if recall_later and not hidden:
            panel.add(button(f"回想查过的词 · {len(recall_later)} 处", lambda: revisit_words(index), compact=True))
        if on_mark:
            panel.add(button("记住位置", mark, compact=True))
        panel.add(status, notice, summary)

    def leave(widget):
        if active():
            visit.close()
            listen_later.clear()
            recall_later.clear()
            retold.clear()
            contextual_recalls.clear()
            on_back(widget)

    if review and clips:
        practice()
    else:
        draw(model.initial)
    back = return_caption or ("返回学习库" if listen_first else "返回原稿")
    return [panel, u.button(back, leave, compact=True)]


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
