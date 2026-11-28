"""Pure display models and fixed Chinese copy for kana practice feedback and status pages (design 13, S6.3).

Pure module: stdlib and kana_practice.model only. No Toga, no ui_components,
no store, no app.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .model import SessionDoneSummary

FEEDBACK_TITLE_WORD = "拼写反馈"
FEEDBACK_TITLE_KANA = "作答结果"

DONE_TITLE_WORD = "本组单词完成"
DONE_TITLE_KANA = "本批完成"
DONE_NOTE_WORD = "拼写记录已保存；符合条件的假名复习时间已调整。"
DONE_BUTTON_WORD_AGAIN = "再练一组单词"
DONE_BUTTON_RECORDS = "查看复习记录"
BUTTON_HOME = "回到今日"
BUTTON_SETTINGS = "练习设置"
BUTTON_RESUME = "检查并继续"
BUTTON_WAIT_CONTINUE = "检查并继续复习"
BUTTON_CONTENT_UPDATE = "使用更新后的题目"

CONTENT_BLOCKED_TITLE = "题目内容已更新"
CONTENT_BLOCKED_NOTE = "原题和草稿已保存。更新后继续使用原有学习记录。"
SETTINGS_BLOCKED_TITLE = "题型已暂停"
SETTINGS_BLOCKED_NOTE = "未完成的题目和草稿已保留。开启题型后可继续。"

DEPENDENCY_TITLE_RULES = "先学所需规则"
DEPENDENCY_TITLE_KANA = "先完成前置假名"
DEPENDENCY_NOTE_RULES = "原题与进度已保留。先看规则讲解，再继续练习。"
DEPENDENCY_NOTE_KANA = "原题与进度已保留。请检查这些假名是否已暂停，或相应题型是否可用。"

REVIEW_WAIT_TITLE = "本轮先歇一会儿"


@dataclass(frozen=True)
class FeedbackAction:
    """One rating or save button shown on the kana/word feedback page."""

    rating: int | None
    label: str
    primary: bool
    enabled: bool


@dataclass(frozen=True)
class KanaFeedbackModel:
    """Complete display model for the kana or word-spelling feedback page."""

    title: str
    word_practice: bool
    feedback_info: dict
    expected_answer: str
    answered_text: str
    correct: bool
    assisted: bool
    comparison_text_role: str
    comparison_size: int | None
    audio_text: str
    audio_caption: str
    mismatch_note: str | None = None
    notes: tuple[str, ...] = ()
    rule_ids: tuple[str, ...] = ()
    actions: tuple[FeedbackAction, ...] = ()


@dataclass(frozen=True)
class SessionDoneModel:
    """Display model for the completed kana batch or word-drill page."""

    title: str
    lane: str
    headline: str
    note: str | None = None
    primary_label: str | None = None
    show_records: bool = True


@dataclass(frozen=True)
class SessionWaitModel:
    """Display model for content-blocked or settings-blocked session_wait pages."""

    kind: str  # "content_blocked" | "settings_blocked"
    title: str
    note: str
    lane: str
    primary_label: str | None = None
    settings_primary: bool = False


@dataclass(frozen=True)
class DependencyWaitModel:
    """Display model for dependency_wait (prerequisite kana or pronunciation rules)."""

    title: str
    symbols_text: str
    rule_titles: tuple[str, ...]
    note: str


@dataclass(frozen=True)
class ReviewWaitModel:
    """Display model for the spaced-review waiting page."""

    title: str
    status_text: str
    due_line: str
    note: str
    button_label: str = BUTTON_WAIT_CONTINUE


def session_done_model(summary: SessionDoneSummary, *, practised_text: str = "") -> SessionDoneModel:
    """Build the display model for session_done from a SessionDoneSummary."""
    if summary.lane == "word_romaji":
        return SessionDoneModel(
            title=DONE_TITLE_WORD,
            lane=summary.lane,
            headline=f"完成 {summary.answered} 词 · 答对 {summary.session_right} 词",
            note=DONE_NOTE_WORD,
            primary_label=DONE_BUTTON_WORD_AGAIN,
            show_records=False,
        )
    extra = ""
    if summary.skipped:
        extra = f"\n跳过 {summary.skipped} 题（保留原有进度）"
    if practised_text:
        extra += "\n" + practised_text
    completion = (
        (f"练习 {summary.item_count} 个假名记忆项 · " if summary.item_count else "")
        + f"完成 {summary.answered} 题\n答对 {summary.session_right} 题"
    )
    return SessionDoneModel(
        title=DONE_TITLE_KANA,
        lane=summary.lane,
        headline=completion + extra,
        note=None,
        primary_label=None,
        show_records=True,
    )


def content_blocked_model(lane: str) -> SessionWaitModel:
    return SessionWaitModel(
        kind="content_blocked",
        title=CONTENT_BLOCKED_TITLE,
        note=CONTENT_BLOCKED_NOTE,
        lane=lane,
        primary_label=BUTTON_CONTENT_UPDATE,
        settings_primary=False,
    )


def settings_blocked_model(lane: str) -> SessionWaitModel:
    return SessionWaitModel(
        kind="settings_blocked",
        title=SETTINGS_BLOCKED_TITLE,
        note=SETTINGS_BLOCKED_NOTE,
        lane=lane,
        primary_label=None,
        settings_primary=True,
    )


def dependency_wait_model(symbols: tuple[str, ...], rule_titles: tuple[str, ...]) -> DependencyWaitModel:
    has_rules = bool(rule_titles)
    return DependencyWaitModel(
        title=DEPENDENCY_TITLE_RULES if has_rules else DEPENDENCY_TITLE_KANA,
        symbols_text=" · ".join(dict.fromkeys(symbols)),
        rule_titles=tuple(rule_titles),
        note=DEPENDENCY_NOTE_RULES if has_rules else DEPENDENCY_NOTE_KANA,
    )


def review_wait_model(
    wait_until: datetime,
    *,
    local_today,
    waiting_count: int,
    status_text: str,
) -> ReviewWaitModel:
    due = wait_until.strftime("%H:%M:%S")
    if wait_until.date() != local_today:
        due = wait_until.strftime("%m月%d日 %H:%M:%S")
    return ReviewWaitModel(
        title=REVIEW_WAIT_TITLE,
        status_text=status_text,
        due_line=f"下一题可在 {due} 开始",
        note=f"已保存 {waiting_count} 道后续复习题，到期后自动继续。也可以先回到今日。",
    )
