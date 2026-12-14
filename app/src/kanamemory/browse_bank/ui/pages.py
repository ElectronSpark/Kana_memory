"""Pure C4 widget builders for read-only question bank & learning records pages.

Strictly read-only UI: no enroll, pause, resume, bury, reset, or rating buttons.
Zero store access, zero app state, zero private storage access.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import kanamemory.ui_components as u
from kanamemory.typography import configure_study_ranges

from ..model import (
    FAMILY_TABS,
    GRAMMAR_CHECK,
    RECORDS_TABS,
    WORD_CHECKS,
    QuestionBankDetailModel,
    QuestionBankItemModel,
    QuestionBankLessonsModel,
    RecordsBrowseItemDetailModel,
    RecordsBrowseKanaDetailModel,
    RecordsBrowseModel,
)


@dataclass(frozen=True)
class QuestionBankFilterHandles:
    children: tuple[Any, ...]
    query_control: Any
    kind_control: Any
    status_control: Any = None


@dataclass(frozen=True)
class RecordsBrowseHandles:
    children: tuple[Any, ...]
    query_control: Any
    filter_control: Any


def _pagination_rows(
    *,
    range_text: str | None,
    has_previous: bool,
    has_next: bool,
    previous_offset: int,
    next_offset: int,
    on_move: Callable[[int], Any],
) -> list[Any]:
    if not range_text and not has_previous and not has_next:
        return []
    prev_btn = u.button("上一页", lambda _w, off=previous_offset: on_move(off), compact=True, flex=1, margin_right=6)
    next_btn = u.button("下一页", lambda _w, off=next_offset: on_move(off), compact=True, flex=1)
    prev_btn.enabled = has_previous
    next_btn.enabled = has_next
    rows: list[Any] = []
    if range_text:
        rows.append(u.label(range_text, size=12, color=u.MUTED))
    rows.append(u.row(prev_btn, next_btn))
    return rows


def _adjacent_nav_rows(
    *,
    position_line: str | None,
    prev_label: str,
    next_label: str,
    previous_id: str | None,
    next_id: str | None,
    on_move: Callable[[str], Any] | None,
) -> list[Any]:
    if on_move is None or (previous_id is None and next_id is None):
        return []
    prev_btn = u.button(
        prev_label,
        lambda _w, cid=previous_id: on_move(cid) if cid is not None else None,
        compact=True,
        flex=1,
        margin_right=6,
    )
    next_btn = u.button(
        next_label,
        lambda _w, cid=next_id: on_move(cid) if cid is not None else None,
        compact=True,
        flex=1,
    )
    prev_btn.enabled = previous_id is not None
    next_btn.enabled = next_id is not None
    rows: list[Any] = []
    if position_line:
        rows.append(u.label(position_line, size=12, color=u.MUTED))
    rows.append(u.row(prev_btn, next_btn))
    return rows


# ------------------------------------------------------------------ Question Bank Pages


def build_question_bank_unavailable_page(message: str, caption: str, on_return: Callable[[], Any]) -> tuple[Any, ...]:
    return (u.label(message), u.button(caption, lambda _w: on_return(), primary=True))


def build_question_bank_lessons_page(
    model: QuestionBankLessonsModel,
    *,
    on_select_family: Callable[[str], Any],
    on_filter: Callable[[str, str], Any],
    on_open_lesson: Callable[[str], Any],
    on_page_move: Callable[[int], Any],
) -> QuestionBankFilterHandles:
    children: list[Any] = [u.label(model.notice, size=12, color=u.MUTED)]

    tab_btns = [
        u.button(
            caption,
            lambda _w, fam=fam: on_select_family(fam),
            flex=1,
            compact=True,
            selected=model.family == fam,
        )
        for fam, caption in FAMILY_TABS
    ]
    children.append(u.row(*tab_btns[:2]))
    children.append(u.row(*tab_btns[2:]))

    query_input = u.toga.TextInput(
        value=model.query,
        placeholder="搜索课程名、读法、释义",
        style=u.Pack(margin_bottom=6),
    )
    kind_picker = u.selection(
        items=list(model.kind_choices),
        value=model.selected_kind,
        style=u.Pack(margin_bottom=8),
    )

    def trigger(_w: Any = None) -> None:
        on_filter(query_input.value or "", str(kind_picker.value or model.selected_kind))

    query_input.on_confirm = trigger
    kind_picker.on_change = trigger
    count_status = u.label(model.count_line, size=13, color=u.MUTED)

    children.extend(
        [
            query_input,
            u.button("搜索题库", trigger, compact=True),
            kind_picker,
            count_status,
        ]
    )

    if model.empty_text:
        children.append(u.label(model.empty_text, color=u.MUTED))
    else:
        for row in model.rows:
            btn = u.button(
                row.button_text,
                lambda _w, cid=row.content_id: on_open_lesson(cid),
                multiline=True,
                start_aligned=True,
            )
            if row.study_title_length > 0:
                configure_study_ranges(btn, [(0, row.study_title_length)])
            children.append(btn)

    children.extend(
        _pagination_rows(
            range_text=model.range_text,
            has_previous=model.has_previous,
            has_next=model.has_next,
            previous_offset=model.previous_offset,
            next_offset=model.next_offset,
            on_move=on_page_move,
        )
    )
    return QuestionBankFilterHandles(children=tuple(children), query_control=query_input,
                                     kind_control=kind_picker, status_control=count_status)


def build_question_bank_item_page(
    model: QuestionBankItemModel,
    *,
    on_filter: Callable[[str, str], Any],
    on_open_question: Callable[[int], Any],
    on_page_move: Callable[[int], Any],
    on_move_lesson: Callable[[str], Any] | None = None,
) -> QuestionBankFilterHandles:
    children: list[Any] = [
        u.label(model.notice, size=12, color=u.MUTED),
        u.label(model.item_title, size=22, bold=True, color=u.GREEN, text_role="study"),
        u.label(model.item_subtitle, size=13, color=u.MUTED),
    ]
    children.extend(
        _adjacent_nav_rows(
            position_line=model.lesson_position_line,
            prev_label="上一项",
            next_label="下一项",
            previous_id=model.previous_content_id,
            next_id=model.next_content_id,
            on_move=on_move_lesson,
        )
    )
    query_input = u.toga.TextInput(
        value=model.query,
        placeholder="筛选本题库题干、答案或解析",
        style=u.Pack(margin_bottom=6),
    )
    kind_picker = u.selection(
        items=list(model.kind_choices),
        value=model.selected_kind,
        style=u.Pack(margin_bottom=8),
    )

    def trigger(_w: Any = None) -> None:
        on_filter(query_input.value or "", str(kind_picker.value or model.selected_kind))

    query_input.on_confirm = trigger
    kind_picker.on_change = trigger

    children.extend(
        [
            query_input,
            u.button("筛选题目", trigger, compact=True),
            kind_picker,
            u.label(model.summary_line, size=13, color=u.MUTED),
        ]
    )

    if model.empty_text:
        children.append(u.label(model.empty_text, color=u.MUTED))
    else:
        for row in model.rows:
            children.append(
                u.button(
                    row.button_text,
                    lambda _w, idx=row.index: on_open_question(idx),
                    multiline=True,
                    start_aligned=True,
                )
            )

    children.extend(
        _pagination_rows(
            range_text=model.range_text,
            has_previous=model.has_previous,
            has_next=model.has_next,
            previous_offset=model.previous_offset,
            next_offset=model.next_offset,
            on_move=on_page_move,
        )
    )
    return QuestionBankFilterHandles(children=tuple(children), query_control=query_input, kind_control=kind_picker)


def build_question_bank_detail_page(
    model: QuestionBankDetailModel,
    *,
    on_move_question: Callable[[int], Any],
    on_back_to_list: Callable[[], Any],
    on_speak: Callable[[str], Any] | None = None,
) -> tuple[Any, ...]:
    children: list[Any] = [
        u.label(model.notice, size=12, color=u.MUTED),
        u.label(f"{model.item_title} · {model.position_line}", size=18, bold=True, color=u.GREEN, text_role="study"),
        u.label(model.meta_line, size=12, color=u.MUTED),
        u.label("题干与提示", size=14, bold=True, color=u.MUTED),
        u.label(model.prompt_text, size=20, text_role=model.prompt_role),
    ]
    if model.audio_text and on_speak is not None:
        children.append(
            u.button(
                "🔊 试听题目日语（只读）",
                lambda _w, text=model.audio_text: on_speak(text),
                compact=True,
            )
        )
    if model.cue_text:
        children.append(u.label(f"界面提示：{model.cue_text}", size=14, bold=True))
    if model.raw_task_note:
        children.append(u.label(model.raw_task_note, size=12, color=u.MUTED))
    if model.hint_text:
        hint_line = f"中文句意：{model.hint_text}" + (model.hint_folded_note or "")
        children.append(u.label(hint_line, size=13, color=u.MUTED))
    for g in model.gloss_lines:
        children.append(u.label(f"生词提示：{g}", size=13, color=u.MUTED))

    if model.choices:
        children.append(u.label("选项 / 词块", size=14, bold=True, color=u.MUTED))
        for opt in model.choices:
            children.append(u.label(opt, size=15, text_role="study"))

    # Collapsible answer & explanation section (expanded by default, 1-tap toggle to self-check).
    answer_box = u.col()

    def fill_answer() -> None:
        answer_box.clear()
        answer_box.add(u.label("标准答案", size=14, bold=True, color=u.MUTED))
        answer_box.add(u.label(model.answer_text or "（无）", size=18, bold=True, color=u.GREEN, text_role="study"))
        if model.accepted_lines:
            answer_box.add(u.label("其他可接受答案：" + " / ".join(model.accepted_lines), size=13, color=u.MUTED))
        if model.known_wrong_lines:
            answer_box.add(u.label("常见错答说明", size=14, bold=True, color=u.MUTED))
            for kw in model.known_wrong_lines:
                answer_box.add(u.label("· " + kw, size=13, color=u.MUTED))
        if model.feedback_text:
            answer_box.add(u.label("解析", size=14, bold=True, color=u.MUTED))
            answer_box.add(u.label(model.feedback_text, size=14))
        if model.option_notes_text:
            answer_box.add(u.label("逐项选项说明", size=14, bold=True, color=u.MUTED))
            answer_box.add(u.label(model.option_notes_text, size=13, color=u.MUTED))

    fill_answer()
    toggle_btn: Any = None

    def toggle_answer(widget: Any = None, **kwargs: Any) -> None:
        if answer_box.children:
            answer_box.clear()
            if toggle_btn is not None:
                toggle_btn.text = "展开答案与解析"
        else:
            fill_answer()
            if toggle_btn is not None:
                toggle_btn.text = "收起答案与解析"

    toggle_btn = u.button("收起答案与解析", toggle_answer, compact=True)
    children.extend([toggle_btn, answer_box])

    if model.has_previous or model.has_next:
        children.append(u.label("可左右滑动切换上一题 / 下一题", size=12, color=u.MUTED))
    prev_btn = u.button("上一题", lambda _w: on_move_question(model.previous_index), compact=True, flex=1, margin_right=6)
    next_btn = u.button("下一题", lambda _w: on_move_question(model.next_index), compact=True, flex=1)
    prev_btn.enabled = model.has_previous
    next_btn.enabled = model.has_next
    children.append(u.row(prev_btn, next_btn))
    children.append(u.button("返回题目列表", lambda _w: on_back_to_list()))
    return tuple(children)


# ------------------------------------------------------------------ Read-Only Learning Records Pages


def _recall_on_page(cards, rows, mounted, visible, focus, on_replay, on_listen):
    """One reversible look at the current page's reviewed cues. No submission or navigation."""
    panel = u.col()
    listening = focus == "听词"
    grammar = focus == "语法含义"
    start = "先听再想" if listening else f"遮住{focus}回想"
    cancel = None

    def clear():
        nonlocal cancel
        if cancel is not None:
            cancel()
            cancel = None
        panel.clear()

    def current(widget):
        return mounted() and widget in panel.children

    def restore(widget=None):
        if widget is not None and not current(widget):
            return
        clear()
        visible(True)
        unit = "句" if grammar else "词"
        panel.add(u.button(f"{start} · 本页 {len(cards)} {unit}", lambda w: show(w, 0), compact=True), *rows)

    def show(widget, index, *, reveal=False, playback=""):
        nonlocal cancel
        if not current(widget):
            return
        visible(False)
        clear()
        row, (prompt, answer) = cards[index]
        heading = "听词回想" if listening else f"回想{focus}"
        marker = u.label(f"{heading} · {index + 1}/{len(cards)} · 不计分", size=14, color=u.MUTED)
        panel.add(marker, u.label(prompt, size=20))
        if reveal:
            if row.title not in (prompt, answer):
                contextual = focus == "写法" or (focus == "读音" and "【" in prompt)
                title = f"本课词条 · {row.title}" if contextual else row.title
                panel.add(u.label(title, size=20, text_role="study"))
            panel.add(u.label(answer, size=22, text_role="study" if focus in ("读音", "写法") else "ui", bold=True))
            if not listening and row.recall_voice and callable(on_replay):
                def replay(w):
                    if current(w):
                        on_replay((row.recall_voice,), (), current=lambda: current(w))

                marked = focus == "写法" or (focus == "读音" and prompt.endswith("想想标记处的读音"))
                panel.add(u.button("听标记处读音" if marked else "听本课读音", replay, compact=True))
            panel.add(u.button("遮住再听" if listening else "再遮一次",
                               lambda w: show(w, index, playback="playing" if listening else ""), compact=True))
        elif listening:
            if playback == "playing":
                panel.add(u.label("正在播放…", size=14, color=u.MUTED),
                          u.button("停止播放", lambda w: show(w, index), compact=True))
            else:
                if playback == "failed":
                    panel.add(u.label("播放未完成，可以重试或跳过。", size=14))
                if playback == "heard":
                    panel.add(u.button("核对听到的词", lambda w: show(w, index, reveal=True), primary=True))
                caption = {"failed": "重新播放", "heard": "重听"}.get(playback, "播放单词")
                panel.add(u.button(caption, lambda w: show(w, index, playback="playing"),
                                   primary=playback != "heard"))
        else:
            panel.add(u.button(f"核对{focus}", lambda w: show(w, index, reveal=True), primary=True))
        if index + 1 < len(cards):
            panel.add(u.button("下一句" if grammar else "下一个词", lambda w: show(w, index + 1), primary=reveal))
        panel.add(u.button("返回记录列表", restore, compact=True))
        if playback == "playing":
            def completed(heard):
                nonlocal cancel
                if current(marker):
                    cancel = None
                    show(marker, index, playback="heard" if heard else "failed")

            stop = on_listen(row.recall_voice, lambda: current(marker), completed)
            if current(marker):
                cancel = stop

    restore()
    return panel


def build_records_browse_page(
    model: RecordsBrowseModel,
    *,
    on_select_tab: Callable[[str], Any],
    on_filter: Callable[[str, str], Any],
    on_open_course_detail: Callable[[str], Any],
    on_open_kana_detail: Callable[[str], Any],
    on_page_move: Callable[[int], Any],
    on_replay: Callable[..., Any] | None = None,
    on_listen: Callable[..., Any] | None = None,
    active: Callable[[], bool] = lambda: True,
) -> RecordsBrowseHandles:
    mounted = active
    list_visible = True

    def set_list_visible(value):
        nonlocal list_visible
        list_visible = value
        if not value:
            u.dismiss_keyboard(query_input)

    def list_active():
        return list_visible and mounted()

    children: list[Any] = [
        u.label(model.notice, size=12, color=u.MUTED),
        u.label(model.summary_line, size=14, bold=True),
        u.label(model.kana_summary_line, size=13, color=u.MUTED),
    ]
    tab_btns = [
        u.button(
            caption,
            lambda _w, tab=tab: on_select_tab(tab) if list_active() else None,
            flex=1,
            compact=True,
            selected=model.active_tab == tab,
        )
        for tab, caption in RECORDS_TABS
    ]
    children.append(u.row(*tab_btns))

    placeholder = {
        "course": "搜索课程名或读音",
        "kana": "搜索假名或罗马音",
        "history": "搜索作答记录关键词",
    }.get(model.active_tab, "搜索记录")
    query_input = u.toga.TextInput(value=model.query, placeholder=placeholder, style=u.Pack(margin_bottom=6))
    filter_picker = u.selection(
        items=list(model.filter_choices),
        value=model.status_filter,
        style=u.Pack(margin_bottom=8),
    )

    def trigger(_w: Any = None) -> None:
        if not list_active():
            return
        if _w is not query_input:
            u.dismiss_keyboard(query_input)
        on_filter(query_input.value or "", str(filter_picker.value or model.status_filter))

    u.bind_enter_submit(query_input, trigger, active=list_active)
    filter_picker.on_change = trigger

    children.extend(
        [
            query_input,
            u.button("筛选记录", trigger, compact=True),
            filter_picker,
            u.label(model.count_line, size=13, color=u.MUTED),
        ]
    )

    if model.active_tab == "course" and model.status_filter in WORD_CHECKS:
        children.append(u.label("待评分和现在可练的词排在前面，同类按最近评分排列。复习时间不变。", size=13, color=u.MUTED))
    if model.active_tab == "course" and model.status_filter == GRAMMAR_CHECK:
        children.append(u.label("只看每课上次理解题。选义时未答对、用过提示或选择再学的课列在这里。复习时间不变。",
                                size=13, color=u.MUTED))
    if model.empty_text:
        children.append(u.label(model.empty_text, color=u.MUTED))
    elif model.active_tab == "course":
        for row in model.course_rows:
            children.append(
                u.button(
                    row.button_text,
                    lambda _w, cid=row.content_id: on_open_course_detail(cid) if list_active() else None,
                    multiline=True,
                    start_aligned=True,
                )
            )
    elif model.active_tab == "kana":
        for row in model.kana_rows:
            children.append(
                u.button(
                    row.button_text,
                    lambda _w, cid=row.content_id: on_open_kana_detail(cid) if list_active() else None,
                    multiline=True,
                    start_aligned=True,
                )
            )
    else:
        for row in model.history_rows:
            children.append(
                u.col(
                    u.label(f"[{row.source_label}] {row.title}", size=15, bold=True, text_role="study"),
                    u.label(row.detail_line, size=13),
                    u.label(row.time_line, size=12, color=u.MUTED),
                    margin_bottom=6,
                )
            )

    children.extend(
        _pagination_rows(
            range_text=model.range_text,
            has_previous=model.has_previous,
            has_next=model.has_next,
            previous_offset=model.previous_offset,
            next_offset=model.next_offset,
            on_move=lambda offset: on_page_move(offset) if list_active() else None,
        )
    )
    focus, field = {
        "选写法待确认": ("写法", "spelling_recall"),
        "词义待确认": ("词义", "meaning_recall"),
        "听词待确认": ("听词", "listening_recall"),
        GRAMMAR_CHECK: ("语法含义", "grammar_recall"),
    }.get(model.status_filter, ("读音", "kana_recall"))
    cards = [(row, card) for row in model.course_rows if (card := getattr(row, field))
             and (focus != "听词" or (row.recall_voice and callable(on_listen)))]
    if cards and model.active_tab == "course":
        children = [_recall_on_page(cards, children, mounted, set_list_visible, focus, on_replay, on_listen)]
    return RecordsBrowseHandles(children=tuple(children), query_control=query_input, filter_control=filter_picker)


def build_records_browse_item_detail_page(
    model: RecordsBrowseItemDetailModel,
    *,
    on_open_question_bank: Callable[[str], Any] | None = None,
    on_move_item: Callable[[str], Any] | None = None,
) -> tuple[Any, ...]:
    children: list[Any] = [
        u.label(model.notice, size=12, color=u.MUTED),
        u.label(model.title, size=24, bold=True, color=u.GREEN, text_role="study"),
        u.label(model.subtitle, size=13, color=u.MUTED),
        u.label(model.prerequisite_line, size=13, color=u.MUTED),
    ]
    if model.unavailable_note:
        children.append(u.label(model.unavailable_note, size=12, color=u.MUTED))
    for line in model.progress_lines:
        children.append(u.label(line, size=14))
    children.append(u.label("各能力学习记录（只读）", size=15, bold=True))
    if not model.abilities:
        children.append(u.label("本课暂无能力记录。", color=u.MUTED))
    for ab in model.abilities:
        rows = [
            u.label(ab.title_line, size=15, bold=True),
            u.label(ab.stats_line, size=13, color=u.MUTED),
        ]
        for line in ab.answer_lines:
            rows.append(u.label(line, size=13, color=u.MUTED))
        if ab.schedule_line:
            rows.append(u.label(ab.schedule_line, size=13, color=u.MUTED))
        if ab.latest_rating_line:
            rows.append(u.label(ab.latest_rating_line, size=13, color=u.MUTED))
        children.append(u.col(*rows, margin_bottom=8))
    if model.has_question_bank and on_open_question_bank is not None:
        children.append(
            u.button(
                "查看本课题库（只读）",
                lambda _w, cid=model.content_id: on_open_question_bank(cid),
                compact=True,
            )
        )
    children.extend(
        _adjacent_nav_rows(
            position_line=model.position_line,
            prev_label="上一项",
            next_label="下一项",
            previous_id=model.previous_content_id,
            next_id=model.next_content_id,
            on_move=on_move_item,
        )
    )
    return tuple(children)


def build_records_browse_kana_detail_page(
    model: RecordsBrowseKanaDetailModel,
    *,
    on_move_kana: Callable[[str], Any] | None = None,
) -> tuple[Any, ...]:
    children: list[Any] = [
        u.label(model.notice, size=12, color=u.MUTED),
        u.label(model.title, size=30, bold=True, color=u.GREEN, text_role="study"),
        u.label(model.subtitle, size=14),
        u.label(model.status_line, size=14, bold=True),
        u.label("各题型记忆记录（只读）", size=15, bold=True),
    ]
    if not model.cards:
        children.append(u.label("尚未产生记忆记录。", color=u.MUTED))
    for card in model.cards:
        children.append(
            u.col(
                u.label(card.header, size=15, bold=True),
                u.label(card.due_line, size=13),
                u.label(card.counts_line, size=12, color=u.MUTED),
                margin_bottom=8,
            )
        )
    if model.history_lines:
        children.append(u.label("最近作答（只读）", size=15, bold=True))
        for line in model.history_lines:
            children.append(u.label(line, size=12, color=u.MUTED))
    children.extend(
        _adjacent_nav_rows(
            position_line=model.position_line,
            prev_label="上一项",
            next_label="下一项",
            previous_id=model.previous_content_id,
            next_id=model.next_content_id,
            on_move=on_move_kana,
        )
    )
    return tuple(children)
