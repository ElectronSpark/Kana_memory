"""Pure display projections for browse, cards, progress, notices & settings (Design 13 S7.8b)."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..practice_preferences import PRACTICE_KINDS
from ..presentation import CATEGORY_LABELS
from .model import (
    CardDetailModel,
    CardIntervalRowModel,
    CardListEntryModel,
    CardsBrowseModel,
    CardSkillRowModel,
    CardSpellingRowModel,
    ChineseVoiceEntry,
    KanaBrowseModel,
    ModelControlsModel,
    NoticesPageModel,
    ProgressEventModel,
    ProgressPageModel,
    SettingsPageModel,
    WordsBrowseModel,
)

CARD_STATES: dict[str, str] = {
    "全部状态": "all",
    "已到期": "due",
    "未开始": "new",
    "学习中": "learning",
    "复习中": "review",
    "重新学习": "relearning",
    "已暂停": "suspended",
    "今日暂缓": "buried",
}

WORD_COLLECTION_CHOICES: tuple[str, ...] = (
    "全部词汇",
    "基础听词",
    "英语借词候选",
    "核心词候选",
    "日常补充",
)

WORD_COLLECTION_MAP: dict[str, str] = {
    "英语借词候选": "english_loanwords",
    "核心词候选": "japanese_core",
    "基础听词": "foundation_listening",
    "日常补充": "everyday_supplement",
}

WORDS_HELP_NOTE = (
    "可搜索不同写法、读音及罗马音。点假名或词条先看摘要，再选择详情。"
    "基础词的主要读音经 AI 辅助核对；其他词汇和词源、音译、例句保留审核状态。"
)

MODEL_STATE_LABELS: dict[str, str] = {
    "ready": "已下载，可离线识别",
    "checking": "正在检查日语模型…",
    "not_downloaded": "尚未下载日语模型",
    "downloading": "正在下载日语模型…",
    "error": "模型尚未就绪",
    "unavailable": "请在安卓版本使用",
}

RATING_LABELS: dict[int, str] = {
    1: "再学一次",
    2: "有些困难",
    3: "记住了",
    4: "很轻松",
}


def model_label(model_state: str) -> str:
    return MODEL_STATE_LABELS.get(model_state, model_state)


def services_summary(model_state: str, tts_ready: bool) -> str:
    return f"手写模型：{model_label(model_state)}\n日语语音：{'可用（合成音）' if tts_ready else '尚未就绪'}"


def build_model_controls_model(
    model_state: str,
    model_message: str,
    *,
    compact: bool = False,
) -> ModelControlsModel:
    status_text = "手写模型：" + model_label(model_state)
    if model_state == "ready" and compact:
        return ModelControlsModel(
            status_text=status_text,
            compact_ready=True,
            message="",
            show_download=False,
            download_text="",
            download_enabled=False,
            show_recheck=False,
        )
    message = model_message
    if not message:
        if model_state == "not_downloaded":
            message = "首次联网下载，完成后可离线识别。"
        elif model_state == "downloading":
            message = "请保持联网；完成后会自动启用识别。"
    show_download = model_state not in {"ready", "unavailable"}
    download_text = {
        "downloading": "模型下载中…",
        "checking": "检查模型中…",
        "error": "重试下载日语模型",
    }.get(model_state, "下载日语手写模型")
    download_enabled = model_state not in {"downloading", "checking"}
    show_recheck = model_state not in {"downloading", "checking", "unavailable"}
    return ModelControlsModel(
        status_text=status_text,
        compact_ready=False,
        message=message,
        show_download=show_download,
        download_text=download_text,
        download_enabled=download_enabled,
        show_recheck=show_recheck,
    )


def build_settings_page_model(
    *,
    service_message: str,
    pitch: Mapping[str, bool],
    chinese_voices: Sequence[tuple[str, str, str]],
    version: str,
    build_date: str,
) -> SettingsPageModel:
    return SettingsPageModel(
        service_message=service_message,
        pitch_contour=bool(pitch.get("contour", True)),
        pitch_number=bool(pitch.get("number", True)),
        chinese_voices=tuple(
            ChineseVoiceEntry(language=lang, title=title, detail=detail)
            for lang, title, detail in chinese_voices
        ),
        version_footer=f"KanaMemory {version} · {build_date}",
    )


def build_kana_browse_model(*, large_table: bool) -> KanaBrowseModel:
    choices = ("全部", "基础假名（含浊音、半浊音）") + tuple(
        title for category, title in CATEGORY_LABELS.items() if category not in {"basic", "dakuten", "handakuten"}
    )
    guidance = (
        ("可横向滑动表格",)
        if large_table
        else (
            "横向为元音，纵向按辅音行排列。点按字形查看详情。",
            "行名沿用五十音分组；し、ち、つ等以格内罗马音为准。",
        )
    )
    return KanaBrowseModel(filter_choices=choices, large_table=large_table, guidance_lines=guidance)


def build_words_browse_model() -> WordsBrowseModel:
    return WordsBrowseModel(collection_choices=WORD_COLLECTION_CHOICES, help_note=WORDS_HELP_NOTE)


def build_cards_browse_model() -> CardsBrowseModel:
    return CardsBrowseModel(
        state_choices=tuple(CARD_STATES),
        note="同一内容统一暂停或暂缓；各题型、平片假名保留各自记录。尚未测试的能力不算已掌握。",
    )


def build_card_list_entries(items: Sequence[Mapping[str, Any]]) -> tuple[CardListEntryModel, ...]:
    return tuple(
        CardListEntryModel(
            content_id=item["content_id"],
            title=item["title"],
            subtitle=item["subtitle"],
            summary_line=(
                item["state_label"]
                + (" · 已到期" if item["due"] else "")
                + f" · 已复习 {item['review_count']} 次"
            ),
        )
        for item in items
    )


def build_card_detail_model(
    item: Mapping[str, Any],
    *,
    format_due: Callable[[str | None], str],
    content_id: str = "",
) -> CardDetailModel:
    titles = {value: title for title, value in PRACTICE_KINDS.items()}
    status_line = (
        "词中已练 · 独立题型尚未测试" if item.get("word_spelling_only") else item["state_label"]
    ) + (" · 已到期" if item["due"] else "")
    cards = tuple(
        CardSkillRowModel(
            header=f"{titles.get(card['skill'], card['skill'])} · {'片假名' if card['script'] == 'katakana' else '平假名'}",
            due_line=f"{card.get('state_label', card['state'])} · 下次 {format_due(card.get('due_at_utc'))}",
            counts_line=(
                f"复习 {card['review_count']} 次 · 无提示通过 {card.get('success_count', 0)} 次 · "
                f"需重学 {card.get('failure_count', 0)} 次 · 提示 {card.get('assisted_count', 0)} 次"
            ),
        )
        for card in item["cards"]
    )
    spelling_rows = tuple(
        CardSpellingRowModel(
            header=f"{evidence['symbol']} · {'片假名' if evidence['script'] == 'katakana' else '平假名'}",
            counts_line=f"拼对 {evidence['success_count']} 次 · 拼错 {evidence['failure_count']} 次",
            status_line="待巩固" if evidence["weak"] else "已纳入熟悉程度",
        )
        for evidence in (item.get("word_spelling_summary") or ())
    )
    interval_rows = tuple(
        CardIntervalRowModel(
            header=(
                f"{event['expected']} · {'拼对' if event['result'] == 'correct' else '拼错'} · "
                f"{'片假名' if event['script'] == 'katakana' else '平假名'}"
            ),
            skill_line=titles.get(event["skill"], event["skill"]),
            due_shift_line=f"{format_due(event['before_due_at_utc'])} → {format_due(event['after_due_at_utc'])}",
        )
        for event in (item.get("word_interval_history") or ())[:4]
    )
    history_lines = tuple(
        f"{format_due(event['occurred_at_utc'])} · {titles.get(event['skill'], event['skill'])}\n"
        f"{RATING_LABELS[event['rating']]}" + (" · 使用提示" if event["assisted"] else "")
        for event in (item.get("history") or ())[:8]
    )
    return CardDetailModel(
        content_id=str(item.get("content_id") or content_id),
        kind=item["kind"],
        title=item["title"],
        subtitle=item["subtitle"],
        status_line=status_line,
        suspended=bool(item["suspended"]),
        buried=item["state"] == "buried",
        cards=cards,
        word_spelling_rows=spelling_rows,
        word_interval_rows=interval_rows,
        history_lines=history_lines,
    )


def build_progress_page_model(
    *,
    has_course_store: bool,
    course_heading: str,
    course_button_text: str,
    kana_heading: str,
    kana_lines: str,
    recent_heading: str,
    events: Sequence[tuple[str, str, int, str]],
    empty_text: str,
) -> ProgressPageModel:
    titles = {value: title for title, value in PRACTICE_KINDS.items()}
    rows = tuple(
        ProgressEventModel(
            title=title,
            meta_line=f" · {titles.get(skill, skill)}\n{RATING_LABELS.get(rating, '')} · {when}",
        )
        for title, skill, rating, when in events
    )
    return ProgressPageModel(
        has_course_store=has_course_store,
        course_heading=course_heading,
        course_button_text=course_button_text,
        kana_heading=kana_heading,
        kana_lines=kana_lines,
        kana_note="假名按题型和字形保留记忆记录；单词用于练习其中的假名。识别失败、语音失败和未提交的题目不记作遗忘。",
        recent_heading=recent_heading,
        events=rows,
        empty_text=empty_text,
    )


def build_notices_page_model(text: str, page: int) -> NoticesPageModel:
    pages = max(1, (len(text) + 4999) // 5000)
    clamped = max(0, min(page, pages - 1))
    return NoticesPageModel(
        page_label=f"第 {clamped + 1} / {pages} 页",
        body=text[clamped * 5000 : (clamped + 1) * 5000],
        has_prev=bool(clamped),
        has_next=clamped + 1 < pages,
    )
