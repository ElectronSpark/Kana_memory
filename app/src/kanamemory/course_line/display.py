"""The six pages the course line draws itself: every fixed text and the display models (design 13).

Pure: no Toga, no store, no app object. The page names and the captions the
continue action's end pages share come from next_step.display. The rows that
shared builders make from the app (the next content, the replacement action of
材料待核, extra practice) are not part of these models: the outer layer builds
them and hands them to the page.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..next_step.display import DONE_PAGE, HOME, NEW_ROUND, WAIT_PAGE
from .model import PAUSED_ALL_KINDS, CourseAction, CourseActionKind

# 所属内容库已停用
LIBRARY_OFF_TITLE = "所属内容库已停用"
LIBRARY_OFF_TEXT = "剩下的 {count} 项课程所属的内容库已停用、缺失或已被取代，暂不出题。"
LIBRARY_OFF_KEPT = "学习记录、草稿和复习时间均已保留；重新启用该库后即可继续。"
CONTENT_LIBRARIES = "查看内容库"
# 材料待核
MATERIAL_TITLE = "材料待核"
MATERIAL_TEXT = "相关说明已更新，部分旧题仍需核对。"
MATERIAL_KEPT = "原题、草稿和复习时间均已保留。"
# 需要日语语音: the heard-word kind is kept on but this device has no Japanese voice
VOICE_TITLE = "需要日语语音"
VOICE_TEXT = "听力已开启，设备上的日语语音暂不可用。"
VOICE_NOTE = "可以先做阅读。听力草稿和复习时间会保留。"
DEVICE_SETTINGS_CAPTION = "语音与手写"
# 题型已关闭
KINDS_TITLE = "题型已关闭"
KIND_SETTINGS = "题型设置"
PAUSED_NO_HEAD_TEXT = "未完成题目已保留，重新开启对应题型后可继续。"
PAUSED_DISABLED_TEXT = "未完成题目与复习时间已保留，开启对应题型后可继续。"
PAUSED_NON_TYPING_TEXT = ("已开启课程练习免键入。当前没有可直接练的题，可以先看讲解，"
                         "或在题型设置中调整选项。待答题和草稿已保留。")
PAUSED_ALL_KINDS_TEXT = "在题型设置中开启想练的题型，也可以先看讲解。"
PAUSED_NO_QUESTIONS_TEXT = "待学课程在当前设置和已学内容下没有可用题目。可以先阅读讲解，或选一门别的课。"
# 课程学习 (the round is done)
DONE_TITLE = "课程学习"
DONE_TEXT = "本次学习已保存。"
# 稍后继续 / 马上开始 (design 12 N11)
WAIT_TITLE = "稍后继续"
WAIT_NO_DUE = "当前题型没有可答题目。"
WAIT_NOTE = "到期后自动继续，也可以先离开。"
SHORT_WAIT_TITLE = "马上开始"
SHORT_WAIT_TEXT = "题目马上出现，到时自动继续。"
CHECK = "检查并继续"
# 先巩固前置知识
PREREQ_TITLE = "先巩固前置知识"
PREREQ_TEXT = "先接着巩固前置内容，完成后自动回到本项。"
PREREQ_UNAVAILABLE = "前置内容的练习暂不可用，请检查题型或暂停设置。"
PREREQ_READ_ONLY = "先阅读「{title}」"
LEARNING_SETTINGS_CAPTION = "学习设置"
TAUGHT_PREFIX = "已学过、可以接着往后学的前置："
ACKNOWLEDGE = "我已了解前置，继续本课"


@dataclass(frozen=True)
class CourseButton:
    """A button of the course line's own pages: its caption and what it does."""

    caption: str
    action: CourseAction


@dataclass(frozen=True)
class LibraryOffModel:
    """The page 所属内容库已停用; ``libraries`` is None when the app has no content library page."""

    page: str
    title: str
    text: str
    kept: str
    libraries: CourseButton | None
    home: CourseButton


@dataclass(frozen=True)
class MaterialBlockedModel:
    """The page 材料待核 (its replacement action is a handed-in row)."""

    page: str
    title: str
    text: str
    kept: str
    home: CourseButton


@dataclass(frozen=True)
class PausedModel:
    """The paused page, 需要日语语音 or 题型已关闭; the first button is the primary one."""

    page: str
    title: str
    text: str
    note: str | None
    buttons: tuple[CourseButton, ...]
    home: CourseButton


@dataclass(frozen=True)
class DoneModel:
    """The page 课程学习 after the round is done."""

    page: str
    title: str
    text: str
    new_round: CourseButton
    home: CourseButton
    review_line: str | None = None   # the wait page's 下次复习 line, when nothing is answerable now


@dataclass(frozen=True)
class WaitModel:
    """The page 稍后继续, or 马上开始 when ``short`` is True (no check/next/extra/settings controls)."""

    page: str
    title: str
    when: str
    note: str
    check: CourseButton | None
    settings: CourseButton | None
    home: CourseButton
    short: bool = False
    open_word: CourseButton | None = None


@dataclass(frozen=True)
class PrerequisiteModel:
    """The page 先巩固前置知识. With a due time it shows ``due_label`` and ``due_note``; without one (and
    without unread read-only prerequisites), ``unavailable`` and the ``settings`` button. ``taught_line``
    only when a dependency is already taught."""

    page: str
    title: str
    item_title: str
    text: str
    due_label: str | None
    due_note: str | None
    unavailable: str | None
    settings: CourseButton | None
    taught_line: str | None
    check: CourseButton
    acknowledge: CourseButton
    home: CourseButton
    readable: tuple[CourseButton, ...] = ()


def _button(caption: str, kind: CourseActionKind) -> CourseButton:
    return CourseButton(caption, CourseAction(kind))


def library_off_model(count, *, libraries: bool) -> LibraryOffModel:
    """The model of 所属内容库已停用 for ``count`` waiting items; ``libraries``: the app has a content library page."""
    return LibraryOffModel(page=WAIT_PAGE, title=LIBRARY_OFF_TITLE, text=LIBRARY_OFF_TEXT.format(count=count),
                           kept=LIBRARY_OFF_KEPT,
                           libraries=_button(CONTENT_LIBRARIES, CourseActionKind.CONTENT_LIBRARIES) if libraries else None,
                           home=_button(HOME, CourseActionKind.HOME))


def material_blocked_model() -> MaterialBlockedModel:
    """The model of 材料待核."""
    return MaterialBlockedModel(page=WAIT_PAGE, title=MATERIAL_TITLE, text=MATERIAL_TEXT, kept=MATERIAL_KEPT,
                                home=_button(HOME, CourseActionKind.HOME))


def paused_model(text: str, *, voice: bool) -> PausedModel:
    """The paused page: 需要日语语音 when ``voice`` (``text`` is not shown then), else 题型已关闭 with ``text``."""
    if voice:
        return PausedModel(page=WAIT_PAGE, title=VOICE_TITLE, text=VOICE_TEXT, note=VOICE_NOTE,
                           buttons=(_button(DEVICE_SETTINGS_CAPTION, CourseActionKind.DEVICE_SETTINGS),
                                    _button(KIND_SETTINGS, CourseActionKind.LEARNING_SETTINGS)),
                           home=_button(HOME, CourseActionKind.HOME))
    return PausedModel(page=WAIT_PAGE, title=KINDS_TITLE, text=text, note=None,
                       buttons=(_button(KIND_SETTINGS, CourseActionKind.LEARNING_SETTINGS),),
                       home=_button(HOME, CourseActionKind.HOME))


def practice_unavailable_model(reason: str, text: str, reference: tuple[str, str] | None = None) -> PausedModel:
    """Give an honest recovery path when independent practice is unavailable."""
    settings = _button(KIND_SETTINGS, CourseActionKind.LEARNING_SETTINGS)
    browse = _button("浏览课程", CourseActionKind.BROWSE_COURSES)
    reading = ()
    if reference is not None:
        content_id, title = reference
        reading = (CourseButton(f"阅读「{title}」的讲解",
                                CourseAction(CourseActionKind.READ_COURSE_REFERENCE, content_id)),)
    if reason == PAUSED_ALL_KINDS:
        title = "题型全部关闭"
        buttons = (settings, *reading, browse)
    else:
        title = "暂时没有可用练习"
        buttons = (*reading, browse, settings)
    return PausedModel(WAIT_PAGE, title, text, None, buttons, _button(HOME, CourseActionKind.HOME))


def done_model(review_line: str | None = None) -> DoneModel:
    """The model of 课程学习 after the round is done."""
    return DoneModel(page=DONE_PAGE, title=DONE_TITLE, text=DONE_TEXT,
                     new_round=_button(NEW_ROUND, CourseActionKind.NEW_ROUND),
                     home=_button(HOME, CourseActionKind.HOME), review_line=review_line)


def exchange_wait_model() -> WaitModel:
    return WaitModel(page=WAIT_PAGE, title="更新练习", when="还有题目需要检查",
                     note="本轮进度已保留，可以继续检查或稍后再练。",
                     check=_button(CHECK, CourseActionKind.CHECK_WAIT),
                     settings=_button(KIND_SETTINGS, CourseActionKind.LEARNING_SETTINGS),
                     home=_button(HOME, CourseActionKind.HOME))


def queue_note(head, selection, *, refill):
    """Presentation only. Never infer why a replacement was selected from its predecessor."""
    if head.get("draft") or head.get("result") or head.get("day0_practice"):
        return ""
    if refill:
        return "上轮已答完，仍有已选新内容可学，已自动接续。"
    if not selection or selection[0] != (head.get("question") or {}).get("id"):
        return ""
    if head.get("type") == "instruction":
        if (head.get("content", {}).get("checkpoint") or {}).get("instruction_exposed_at_utc"):
            return ""
        return {"opening": "广度优先，先学一项已选的新内容。",
                "lesson": "广度优先，在复习之间穿插一项新内容。"}.get(selection[1], "")
    if selection[1] == "check" and head.get("content", {}).get("stage") in ("bridge", "check"):
        return "广度优先，讲解后的间隔已到，先试着独立回想。"
    if (head.get("dispatch_priority") or (None,))[0] == 3:
        return {"breadth_review": "广度优先，穿插复习已学内容。",
                "depth_review": "深度优先，优先巩固到期内容。"}.get(selection[1], "")
    return ""


def wait_model(when: str | None, *, short: bool = False, adaptive_intake: bool = False, exposure: bool = False,
               difficult_count: int = 0, intake_mode: str = "", active_count: int = 0,
               due_first: bool = False, initial_recall: bool = False) -> WaitModel:
    """The model of 稍后继续 (or 马上开始 when ``short``); ``when`` is the due label (None: no due time)."""
    if adaptive_intake:
        mode = {"normal": "自动", "short": "时间紧"}.get(intake_mode)
        prefix = f"新词穿插 · {mode}\n" if mode else ""
        if mode and active_count and (difficult_count or due_first):
            prefix += f"有 {active_count} 个新词正在初学。"
        if difficult_count:
            reason = f"有 {difficult_count} 个新词最近评为「再学一次」或「有些困难」。"
        elif due_first:
            reason = "已有到期复习，先缓一缓新词。"
        elif active_count:
            reason = f"有 {active_count} 个新词正在初学，先巩固一下。"
        else:
            reason = "新词穿插会优先复习已学内容。"
        return WaitModel(
            page=WAIT_PAGE, title="已有内容快可以练了", when=when or WAIT_NO_DUE,
            note=prefix + reason + "到点自动继续。先学一个新词只对这次生效。",
            check=_button(CHECK, CourseActionKind.CHECK_WAIT), settings=None,
            home=_button(HOME, CourseActionKind.HOME), open_word=_button("先学一个新词", CourseActionKind.OPEN_ONE_WORD),
        )
    if short:
        return WaitModel(page=WAIT_PAGE, title=SHORT_WAIT_TITLE,
                         when=WAIT_NO_DUE if when is None else when, note=SHORT_WAIT_TEXT,
                         check=None, settings=None, home=_button(HOME, CourseActionKind.HOME), short=True)
    note = ("刚学完，隔一会儿再试着回想。" if initial_recall else "") + WAIT_NOTE
    if exposure and not initial_recall:
        note = "刚看过相关内容，先隔一会儿再独立回想。" + WAIT_NOTE
    return WaitModel(page=WAIT_PAGE, title=WAIT_TITLE, when=WAIT_NO_DUE if when is None else when, note=note,
                     check=_button(CHECK, CourseActionKind.CHECK_WAIT),
                     settings=_button(KIND_SETTINGS, CourseActionKind.LEARNING_SETTINGS),
                     home=_button(HOME, CourseActionKind.HOME), short=False)


def prerequisite_model(content: dict, due_label: str | None, taught, readable=()) -> PrerequisiteModel:
    """The model of 先巩固前置知识 for the waiting ``content``; ``due_label`` is the due time's label (None: the
    head has no due time), ``taught`` the titles of dependencies already taught, ``readable`` the (id, title)
    pairs of unread read-only prerequisites (J6 R2)."""
    due = due_label is not None
    read_buttons = tuple(
        CourseButton(PREREQ_READ_ONLY.format(title=title), CourseAction(CourseActionKind.READ_ONLY_LESSON, cid))
        for cid, title in readable)
    show_unavailable = not due and not read_buttons
    acknowledge = CourseAction(CourseActionKind.ACKNOWLEDGE_PREREQUISITES, content["id"],
                               content.get("instruction_scope"))
    return PrerequisiteModel(
        page=WAIT_PAGE, title=PREREQ_TITLE, item_title=content["title"], text=PREREQ_TEXT,
        due_label=due_label, due_note=WAIT_NOTE if due else None,
        unavailable=PREREQ_UNAVAILABLE if show_unavailable else None,
        settings=_button(LEARNING_SETTINGS_CAPTION, CourseActionKind.LEARNING_SETTINGS) if show_unavailable else None,
        taught_line=TAUGHT_PREFIX + "、".join(taught) if taught else None,
        check=_button(CHECK, CourseActionKind.CHECK_WAIT),
        acknowledge=CourseButton(ACKNOWLEDGE, acknowledge),
        home=_button(HOME, CourseActionKind.HOME),
        readable=read_buttons)
