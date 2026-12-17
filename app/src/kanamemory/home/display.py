"""今日学习: every fixed text of the home page and its display model (design 13 S3, C2).

Pure: no Toga, no store, no app object. compose() turns the numbers the home
service read into the full captions (S1 note 4: the page adds no wording).
Design 12's rows keep their one model and their one producer
(ArrangementPresenter.home_model and home_focus, with the arrangement's own
wording): HomeModel carries them as fields, the home overview built around them
rather than a second model beside them.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

from ..arrangement.display import FocusRowModel, HomeRowsModel
from ..arrangement.model import RouteFacts
from ..home_counts import next_review_text, review_backlog_hint, show_next_review
from ..arrangement.display import EXTRA_ENTRY, SCOPE_DONE_HINT, SCOPE_DONE_TITLE
from .model import CANCEL_FOCUS, OPEN_EXTRA, OPEN_ORIENTATION, HomeAction, HomeActionKind

# The primary card: the heading, the hint and the primary button.
HEADING_WORK = "接着学"
HEADING_START = "开始今天的学习"
CONTINUE = "继续学习"
START_NEXT = "开始下一小节"
SHOW_ROUTE = "查看学习路线"
GO_ON = "接着已加入的内容往下学。"   # work that no hint line counts
ALL_LEARNED = "内容已完成初学，继续按时复习。"   # after the route's short title
HINT_JOINER = " · "
READY = "现在可答 {count} 题"
TEACHING = "可开始初学 {count} 项"
WAITING = "待到期 {count} 题"
COURSE_GATED = "课程待前置 {count} 项"
MATERIAL_HELD = "材料待核 {count} 题"
INPUT_BLOCKED = "待调整作答方式 {count} 题"
PAUSED_TEXT = "免键入已暂存 {count} 题"
KANA_GATED = "假名待前置 {count} 题"
# The column under the card.
ADD_NEXT = "加入下一小节 · "   # followed by the section title
OTHER_ROUTE = "其他路线："       # followed by the route title, a space and the parts
OTHER_IN_PROGRESS = "进行中 {count} 节"
OTHER_NEXT = "下一小节 "        # followed by the next section's title
OTHER_JOINER = " / "
LINE_NEXT = "加入下一节{line} · "   # a line's add button, in the form of ADD_NEXT: followed by the line's section title
LINE_MARK = " · {mark}"   # after the section name of the line button the suggestion names (both drawn)
ROUTE_PAGE = "学习路线"
ADD_CONTENT = "添加内容"
ORPHANS = "{count} 项所属内容库已停用"
WORD_DRILL = "单词拼写"
WORD_DRILL_LEFT = "继续单词拼写（剩 {count} 词）"
# The label under 学习概况. The core route's short title "主线" keeps the pre-route wording (no space after it).
STATS = "{title}{gap}初学完成 {completed}/{total} 节 · 已加入 {added} 节"
STATS_PARTIAL = " · 部分加入 {partial} 节"


@dataclass(frozen=True)
class HomeButton:
    """A home button: its full caption and what it does."""

    caption: str
    action: HomeAction


class OtherRoute(NamedTuple):
    """Another enabled route with work, as the column lists it (a routes_overview row)."""

    route_id: str
    title: str
    in_progress: int          # its sections in progress
    next_title: str | None    # its next section's title; None without a next section


@dataclass(frozen=True)
class HomeNextLine:
    line: str
    title: str
    mark: str
    button: HomeButton


@dataclass(frozen=True)
class HomeModel:
    """The home page of one refresh: the arrangement's rows, the primary card, the column and the stats label.

    The card: ``rows`` (B10's note, the route progress, today's minutes; the
    invite goes to the column), ``focus`` (the focus row, None without a
    focus), ``heading``, ``hint``, ``primary``, ``next_review_line`` ("下次复习
    …", only while nothing is answerable and something waits). The column:
    the invite (``rows``), ``backlog_line``, ``add_next`` (None when B10's note
    already offers that section), ``other_routes`` (at most two), the
    ``route_page`` and ``add_content`` pair, ``orphans`` and ``word_drill``.
    ``note_add``, ``open_orientation`` and ``cancel_focus`` are the actions of
    design 12's rows (B10's 加入下一小节, the invite, today's minutes and the
    focus line, 取消重点). The numbers behind the texts: ``has_work``,
    ``route`` (the current route: required sections completed and in all, the
    next section), ``added_sections``, ``partial_sections``, ``word_count`` and
    ``next_change_at``, the moment the numbers next change by themselves (the
    outer layer's timer), None without one. Strings, numbers and ids only: no
    row of the overview is kept.
    """

    rows: HomeRowsModel
    focus: FocusRowModel | None
    has_work: bool
    heading: str
    hint: str
    primary: HomeButton
    next_review_line: str | None
    backlog_line: str | None
    add_next: HomeButton | None
    other_routes: tuple[HomeButton, ...]
    route_page: HomeButton
    add_content: HomeButton | None
    orphans: HomeButton | None
    word_drill: HomeButton
    stats_line: str
    route: RouteFacts
    added_sections: int
    partial_sections: int
    word_count: int
    next_change_at: datetime | None
    note_add: HomeAction | None
    open_orientation: HomeAction = OPEN_ORIENTATION
    cancel_focus: HomeAction = CANCEL_FOCUS
    paused_line: str | None = None       # design 12 H10: 暂不复习 N 个部分，其中到期 M 题
    extra_entry: HomeButton | None = None   # design 12 E9: 加练… while a learned state exists
    # The first part of the two-line design: 下一节词汇：… / 下一节语法：…, drawn where add_next is.
    line_next: tuple[HomeButton, ...] = ()
    next_lines: tuple[HomeNextLine, ...] = ()
    note_line: str = ""
    route_title: str = ""
    ready_count: int = 0
    instruction_count: int = 0
    restrictions: tuple[str, ...] = ()
    restriction_actions: tuple[tuple[str, str], ...] = ()
    resume_label: str | None = None


def compose(*, rows: HomeRowsModel, focus: FocusRowModel | None, route: RouteFacts, no_new_content: bool,
            route_id: str, route_title: str, core: bool, has_work: bool, ready: int, waiting: int,
            instruction: int, blocked_content: int, blocked_material: int, blocked_input: int | None,
            blocked_kana: int, next_section: tuple[str, str] | None, others: Sequence[OtherRoute], orphans: int,
            libraries_page: bool, word_count: int, completed: int, total: int, added: int, partial: int | None,
            next_change_at: datetime | None, scope_done: bool = False, paused_line: str | None = None,
            extra_entry: bool = False, line_sections: Sequence[tuple[str, str, str]] = (),
            suggested_section: tuple[str, str] | None = None, recommendation=None, paused_text: int = 0,
            resume_label: str | None = None) -> HomeModel:
    """The home page from the numbers one refresh read (HomeOverviewService.overview).

    ``route_id``: the current route (CORE_ROUTE_ID for the core route), ``core``
    whether it is the core route, ``route_title`` its short title;
    ``next_section``: (id, title) of its next section, None without one;
    ``others``: the other routes to list; ``orphans``: enrolled content of a
    disabled library, listed only when ``libraries_page``; ``completed``,
    ``total``, ``added`` and ``partial``: the overview's required sections.
    ``scope_done``: 只做范围内 acts and nothing inside is left (design 12 H8, H10): the primary button says
    范围内的都做完了 and goes to 继续学习's page of that name instead of offering work it will not serve.
    ``paused_line``: H10's 暂不复习 line; ``extra_entry``: a learned state exists (加练…, E9).
    ``line_sections``: (line title, section id, title) of each line's next section (the first part of the
    two-line design): a button each, except for a section the card already offers (B10's note, or the primary
    button without work); while one of them is the route's next section they take the place of 加入下一小节 · ….
    ``suggested_section``: (id, mark) of the section the add page's suggestion names (study_lines.route_lines
    under the learner's orientation; the mark study_lines.SUGGEST_MARK): while both line buttons are drawn, the
    one of that section ends in · <mark> (no reason line); a suggestion that is neither button's section marks none.
    """
    lines = []
    if ready:
        lines.append(READY.format(count=ready))
    if instruction:
        lines.append(TEACHING.format(count=instruction))
    if waiting:
        lines.append(WAITING.format(count=waiting))
    overview_line_count = len(lines)
    restrictions = tuple((kind, label.format(count=count)) for kind, label, count in (
        ("course", COURSE_GATED, blocked_content),
        ("material", MATERIAL_HELD, blocked_material),
        ("input", INPUT_BLOCKED, blocked_input),
        ("paused", PAUSED_TEXT, paused_text),
        ("kana", KANA_GATED, blocked_kana),
    ) if count)
    lines.extend(label for _, label in restrictions)
    grammar_action = (HomeAction(HomeActionKind.PREVIEW_RECOMMENDATION, route_id=route_id,
                                 recommendation_id=recommendation.entry_id, recommendation=recommendation)
                      if recommendation is not None else None)
    if scope_done:
        caption, hint, then = SCOPE_DONE_TITLE, SCOPE_DONE_HINT, HomeAction(HomeActionKind.CONTINUE)
    elif has_work:
        caption, hint, then = CONTINUE, HINT_JOINER.join(lines) or GO_ON, HomeAction(HomeActionKind.CONTINUE)
    elif grammar_action is not None:
        caption, hint, then = "预览推荐语法", recommendation.title, grammar_action
    elif next_section:
        caption, hint = START_NEXT, next_section[1]
        then = HomeAction(HomeActionKind.ADD_SECTIONS, section_id=next_section[0], route_id=route_id)
    else:
        caption, hint, then = SHOW_ROUTE, route_title + ALL_LEARNED, HomeAction(HomeActionKind.ROUTE_PAGE)
    beside_work = next_section if has_work else None
    # Design 11 V2: a large review backlog earns a hint beside the next section, never a block; while it is
    # drawn, B10's once-per-start prompt is not shown (the two would advise the opposite).
    backlog_line = review_backlog_hint(ready) if beside_work else None
    primary = HomeButton(caption, HomeAction(HomeActionKind.PRIMARY, route_id=route_id, then=then, route=route,
                                             no_new_content=no_new_content and grammar_action is None,
                                             backlog=backlog_line is not None))
    # With work in progress the section is enrolled and queued behind due reviews, not taught at once (review
    # 2026-11-08 2.4); B10's note may already offer the same section first in the card: not twice.
    by_line = beside_work is not None and any(section_id == beside_work[0] for _, section_id, _ in line_sections)
    add_next = (HomeButton(ADD_NEXT + beside_work[1], HomeAction(HomeActionKind.ADD_SECTIONS, section_id=beside_work[0],
                                                                 route_id=route_id))
                if beside_work and not by_line and (rows.note is None or rows.note.section_id != beside_work[0])
                else None)
    if has_work and grammar_action is not None:
        add_next = HomeButton("预览推荐语法 · " + recommendation.title, grammar_action)
    offered = {rows.note.section_id} if rows.note is not None else set()
    if then.kind is HomeActionKind.ADD_SECTIONS:
        offered.add(then.section_id)
    drawn = [(line, section_id, title) for line, section_id, title in line_sections if section_id not in offered]
    marked, mark = suggested_section if suggested_section is not None and len(drawn) == 2 else (None, "")
    next_lines = tuple(HomeNextLine(
        line, title, mark if section_id == marked else "",
        HomeButton(LINE_NEXT.format(line=line) + title
                   + (LINE_MARK.format(mark=mark) if section_id == marked else ""),
                   HomeAction(HomeActionKind.ADD_SECTIONS, section_id=section_id, route_id=route_id)))
        for line, section_id, title in drawn)
    listed = []
    for other in others:
        parts = (([OTHER_IN_PROGRESS.format(count=other.in_progress)] if other.in_progress else [])
                 + ([OTHER_NEXT + other.next_title] if other.next_title is not None else []))
        listed.append(HomeButton(OTHER_ROUTE + other.title + " " + OTHER_JOINER.join(parts),
                                 HomeAction(HomeActionKind.OTHER_ROUTE, route_id=other.route_id)))
    stats = STATS.format(title=route_title, gap="" if core else " ", completed=completed, total=total, added=added)
    note = rows.note
    return HomeModel(
        rows=rows, focus=focus, has_work=has_work,
        heading=HEADING_WORK if has_work else HEADING_START, hint=hint, primary=primary,
        next_review_line=next_review_text(next_change_at) if show_next_review(ready, waiting, next_change_at) else None,
        backlog_line=backlog_line,
        add_next=add_next, other_routes=tuple(listed),
        route_page=HomeButton(ROUTE_PAGE, HomeAction(HomeActionKind.ROUTE_PAGE)),
        add_content=None,
        orphans=(HomeButton(ORPHANS.format(count=orphans), HomeAction(HomeActionKind.LIBRARIES))
                 if orphans and libraries_page else None),
        word_drill=HomeButton(WORD_DRILL_LEFT.format(count=word_count) if word_count else WORD_DRILL,
                              HomeAction(HomeActionKind.WORD_DRILL)),
        stats_line=stats + (STATS_PARTIAL.format(partial=partial) if partial else ""),
        route=route, added_sections=added, partial_sections=partial or 0, word_count=word_count,
        next_change_at=next_change_at,
        # B10's note names the focus scope's route when its section lies there (H6), else none: the current route.
        note_add=(HomeAction(HomeActionKind.ADD_SECTIONS, section_id=note.section_id, route_id=note.route_id or route_id)
                  if note is not None else None),
        paused_line=paused_line, extra_entry=HomeButton(EXTRA_ENTRY, OPEN_EXTRA) if extra_entry else None,
        line_next=tuple(line.button for line in next_lines), next_lines=next_lines,
        note_line=next((line for line, sid, _ in line_sections if note is not None
                        and sid == note.section_id and (note.route_id or route_id) == route_id), ""),
        route_title=route_title,
        ready_count=ready, instruction_count=instruction, restrictions=tuple(lines[overview_line_count:]),
        restriction_actions=restrictions, resume_label=resume_label)
