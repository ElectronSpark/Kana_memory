"""Pure display projections for browse, cards, progress, notices & settings."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..kanji_profiles import (
    CATEGORY_ALL,
    COMPARISON_CATEGORIES,
    COMPARISON_CATEGORY_LABELS,
    SCOPE_ALL,
    SCOPE_COURSE,
    SCOPE_HISTORICAL,
    comparison_category_label,
    get_kanji_profile,
    kanji_catalog_caption,
    kanji_profiles_metadata,
    search_kanji_catalog,
    mainland_simplified_line,
    simplification_detail_line,
    traditional_form_line,
    word_form_variants,
)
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
    KanjiCatalogEntryModel,
    KanjiCatalogPageModel,
    KanjiDetailPageModel,
    KanjiDetailWordLinkModel,
    ModelControlsModel,
    NoticesPageModel,
    ProgressEventModel,
    ProgressPageModel,
    SettingsPageModel,
    WordsBrowseModel,
    WordScriptSupplementModel,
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
    guidance = {
        "not_downloaded": "本人版没有联网权限。手写模型由设备服务提供，准备好后请点“重新检查模型”。",
        "unavailable": "手写识别仅支持安卓设备。请在安卓版本中，待设备服务可用后点“重新检查模型”。",
        "downloading": "设备服务下载完成后会自动重新检查模型，核验通过前无法使用手写识别。",
    }.get(model_state)
    if guidance:
        detail = (model_message or "").strip()
        if detail in guidance:
            message = guidance
        elif guidance not in detail:
            message = f"{guidance}\n{detail}"
        else:
            message = detail
    show_download = model_state not in {"ready", "unavailable"}
    download_text = {
        "downloading": "模型下载中…",
        "checking": "检查模型中…",
        "error": "重试下载日语模型",
    }.get(model_state, "下载日语手写模型")
    download_enabled = model_state not in {"downloading", "checking"}
    show_recheck = model_state not in {"downloading", "checking"}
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


_WORD_ONLY_STATUS = '词中已练 · 独立题型尚未测试'


def _list_status(item: Mapping[str, Any]) -> str:
    if not item.get("word_spelling_only"):
        return item["state_label"]
    note = _WORD_ONLY_STATUS
    if item.get("state") == "new":
        return note
    return item["state_label"] + " · " + note


def build_card_list_entries(items: Sequence[Mapping[str, Any]]) -> tuple[CardListEntryModel, ...]:
    return tuple(
        CardListEntryModel(
            content_id=item["content_id"],
            title=item["title"],
            subtitle=item["subtitle"],
            summary_line=(
                _list_status(item)
                + (" · 已到期" if item["due"] else "")
                + f" · 已复习 {item['review_count']} 次"
            ),
        )
        for item in items
    )


def _last_review_text(card: Mapping[str, Any]) -> str:
    from ..app_clock import localize

    stamp = card.get("last_review_at_utc")
    if stamp:
        try:
            return localize(stamp).strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError, AttributeError, OverflowError):
            return "时间未知"
    return "尚未练习" if card.get("review_count") == 0 else "时间未知"


def _due_change(before, after):
    from datetime import datetime, timezone

    try:
        a, b = (datetime.fromisoformat(value.replace("Z", "+00:00")) for value in (before, after))
        if a.utcoffset() is None or b.utcoffset() is None:
            return "时差未知"
        delta = b.astimezone(timezone.utc) - a.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return "时差未知"
    if not delta:
        return "未变"
    duration = abs(delta)
    hours, rest = divmod(duration.days * 86400 + duration.seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    parts = [f"{n}{unit}" for n, unit in ((hours, "小时"), (minutes, "分钟")) if n]
    if seconds or duration.microseconds:
        value = f"{seconds}.{duration.microseconds:06d}".rstrip("0").rstrip(".")
        parts.append(value + "秒")
    return ("提前" if delta.days < 0 else "延后") + "".join(parts)


def build_card_detail_model(
    item: Mapping[str, Any],
    *,
    format_due: Callable[[str | None], str],
    content_id: str = "",
) -> CardDetailModel:
    titles = {value: title for title, value in PRACTICE_KINDS.items()}
    status_line = (
        _WORD_ONLY_STATUS if item.get("word_spelling_only") else item["state_label"]
    ) + (" · 已到期" if item["due"] else "")
    script_labels = {"hiragana": "平假名", "katakana": "片假名"}
    cards = tuple(
        CardSkillRowModel(
            header=f"{titles.get(card['skill'], card['skill'])} · {script_labels.get(card.get('script'), '字形未知')}",
            due_line=(
                f"{card.get('state_label', card['state'])} · 下次 {format_due(card.get('due_at_utc'))}"
                f"\n上次复习：{_last_review_text(card)}"
            ),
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
            due_shift_line=(
                f"{format_due(event['before_due_at_utc'])} → {format_due(event['after_due_at_utc'])}"
                f" · {_due_change(event['before_due_at_utc'], event['after_due_at_utc'])}"
            ),
        )
        for event in (item.get("word_interval_history") or ())[:4]
    )
    recent = (item.get("history") or ())[:8]
    hinted = sum(bool(event["assisted"]) for event in recent)
    history_lines = tuple(
        f"{format_due(event['occurred_at_utc'])} · {titles.get(event['skill'], event['skill'])} · "
        f"{script_labels.get(event.get('script'), '字形未知')}\n"
        f"{RATING_LABELS[event['rating']]}" + (" · 使用提示" if event["assisted"] else "")
        for event in recent
    )
    # StudyQueries returns newest first. Slice once, then project each card.
    from dataclasses import replace
    cards = tuple(
        replace(row, recent_lines=tuple(
            line for event, line in zip(recent, history_lines)
            if card.get("script") in script_labels
            and (event["skill"], event.get("script")) == (card["skill"], card["script"])
        ))
        for card, row in zip(item["cards"], cards)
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
        history_summary=(f"最近 {len(recent)} 条评分 · 用提示 {hinted} 条 · "
                         f"未用提示 {len(recent) - hinted} 条"),
        spelling_history=tuple(
            f"{format_due(event['occurred_at_utc'])} · {event['symbol']} · "
            f"{'片假名' if event['script'] == 'katakana' else '平假名'} · "
            f"{'拼对' if event['result'] == 'correct' else '拼错'}"
            for event in (item.get("word_spelling_evidence") or ())
            if event.get("content_id") == (item.get("content_id") or content_id)
            and event.get("result") in ("correct", "incorrect")
        )[:8],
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


KANJI_PAGE_SIZE = 20


def build_word_script_supplement_model(written_form: str | None) -> WordScriptSupplementModel | None:
    """Build the dual-script replacement supplement model for a Japanese word containing kanji."""
    variants = word_form_variants(written_form)
    if variants is None:
        return None
    simp_line = (
        f"{variants.zh_cn_simplified_form}（与日语原形相同）"
        if variants.simplified_same_as_ja
        else variants.zh_cn_simplified_form
    )
    trad_line = (
        f"{variants.zh_traditional_form}（与日语原形相同）"
        if variants.traditional_same_as_ja
        else variants.zh_traditional_form
    )
    exp_simp = (
        f"叠字展开：{variants.iteration_expanded_simplified}"
        if variants.iteration_expanded_simplified
        else None
    )
    exp_trad = (
        f"叠字展开：{variants.iteration_expanded_traditional}"
        if variants.iteration_expanded_traditional
        else None
    )
    note_line = f"说明：{variants.note_zh}" if variants.note_zh else None
    return WordScriptSupplementModel(
        form=variants.form,
        simplified_line=simp_line,
        traditional_line=trad_line,
        expanded_simplified_line=exp_simp,
        expanded_traditional_line=exp_trad,
        note_line=note_line,
        disclaimer=variants.disclaimer,
        kanji_characters=variants.kanji_list,
    )


def build_kanji_catalog_model(
    *,
    scope: str = SCOPE_COURSE,
    category: str = CATEGORY_ALL,
    query: str = "",
    offset: int = 0,
    historical_chars: Sequence[str] = (),
    page_size: int = KANJI_PAGE_SIZE,
    include_notes: bool = False,
) -> KanjiCatalogPageModel:
    meta = kanji_profiles_metadata()
    hist_count = len(dict.fromkeys(ch for ch in historical_chars if isinstance(ch, str) and ch))
    scope_choices: list[tuple[str, str]] = [
        (SCOPE_COURSE, f"学习包汉字 ({meta['course_characters']})"),
        (SCOPE_ALL, f"全部词典 ({meta['total_characters']})"),
    ]
    if hist_count:
        scope_choices.append((SCOPE_HISTORICAL, f"历史字音 ({hist_count})"))

    valid_scopes = {key for key, _ in scope_choices}
    active_scope = scope if scope in valid_scopes else SCOPE_COURSE

    result = search_kanji_catalog(
        scope=active_scope,
        category=category,
        query=query,
        historical_chars=historical_chars,
        include_notes=include_notes,
    )
    total = len(result.identities)
    safe_size = max(1, int(page_size))
    clamped_offset = max(0, min(int(offset), max(0, total - 1)))
    if clamped_offset % safe_size:
        clamped_offset = (clamped_offset // safe_size) * safe_size
    page_items = result.entries(clamped_offset, safe_size)

    category_choices: list[str] = []
    label_to_key: list[tuple[str, str]] = []
    selected_label = ""
    for key, label in COMPARISON_CATEGORIES:
        item_label = f"{label} ({result.counts.get(key, 0)})"
        category_choices.append(item_label)
        label_to_key.append((item_label, key))
        if key == category:
            selected_label = item_label
    if not selected_label and category_choices:
        selected_label = category_choices[0]

    if total == 0:
        count_line = "共 0 字"
    else:
        start_num = clamped_offset + 1
        end_num = min(total, clamped_offset + len(page_items))
        count_line = f"共 {total} 字 · 显示第 {start_num}–{end_num} 字"

    entries = tuple(
        KanjiCatalogEntryModel(
            character=str(p.get("character") or ""),
            caption=kanji_catalog_caption(p),
        )
        for p in page_items
        if p.get("character")
    )
    return KanjiCatalogPageModel(
        scope=active_scope,
        scope_choices=tuple(scope_choices),
        category=category if category in COMPARISON_CATEGORY_LABELS else CATEGORY_ALL,
        category_choices=tuple(category_choices),
        category_label_to_key=tuple(label_to_key),
        selected_category_label=selected_label,
        query=(query or "").strip(),
        count_line=(count_line + " · " + result.component_notice if result.component_notice else count_line),
        offset=clamped_offset,
        entries=entries,
        has_previous=clamped_offset > 0,
        has_next=clamped_offset + safe_size < total,
        previous_offset=max(0, clamped_offset - safe_size),
        next_offset=clamped_offset + safe_size,
        matched_characters=result.identities,
        include_notes=include_notes,
        note_matches=result.note_matches,
    )


def build_kanji_detail_model(
    character: str,
    *,
    position_line: str | None = None,
    previous_character: str | None = None,
    next_character: str | None = None,
) -> KanjiDetailPageModel:
    profile = get_kanji_profile(character)
    codepoint = f"U+{ord(character):04X}" if len(character) == 1 else ""
    if profile is None:
        return KanjiDetailPageModel(
            character=character,
            codepoint=codepoint,
            has_profile=False,
            scope_badge="",
            category_badge="",
            simplification_status_line="",
            mainland_simplified_line="",
            traditional_form_line="",
            orthography_note=None,
            false_friend_warning=None,
            on_readings_line=None,
            kun_readings_line=None,
            mandarin_pinyin_line=None,
            meanings_line=None,
            attributes_line=None,
            course_words=(),
            lexicon_words=(),
            lexicon_word_count=0,
            position_line=position_line,
            previous_character=previous_character,
            next_character=next_character,
        )

    scope_badge = "学习包核心汉字" if profile.get("in_course_pack") else "词典收录汉字"
    category_badge = comparison_category_label(profile.get("comparison_category"))

    on_vals = [str(x) for x in (profile.get("on_readings") or ()) if x]
    kun_vals = [str(x) for x in (profile.get("kun_readings") or ()) if x]
    py_vals = [str(x) for x in (profile.get("mandarin_pinyin") or ()) if x]
    zh_vals = [str(x) for x in (profile.get("meanings_zh") or ()) if x]
    en_vals = [str(x) for x in (profile.get("meanings_en") or ()) if x]

    attrs: list[str] = []
    if profile.get("joyo"):
        attrs.append("常用汉字")
    elif profile.get("jinmeiyo"):
        attrs.append("人名用汉字")
    grade = profile.get("grade")
    if isinstance(grade, int) and 1 <= grade <= 6:
        attrs.append(f"小学{grade}年级")
    elif isinstance(grade, int) and grade > 6:
        attrs.append("中学常用")
    jlpt = profile.get("jlpt")
    if isinstance(jlpt, int) and jlpt > 0:
        attrs.append(f"JLPT 旧{jlpt}级" if jlpt <= 4 else f"JLPT N{jlpt}")
    strokes = profile.get("strokes")
    if isinstance(strokes, int) and strokes > 0:
        attrs.append(f"{strokes}画")

    meanings_line: str | None = None
    if zh_vals:
        meanings_line = "字义：" + "；".join(zh_vals)
    elif en_vals:
        meanings_line = "英文释义：" + "; ".join(en_vals[:5])

    course_links: list[KanjiDetailWordLinkModel] = []
    for entry in profile.get("course_words") or ():
        if not isinstance(entry, Mapping) or not entry.get("id"):
            continue
        form = str(entry.get("form") or "")
        reading = str(entry.get("reading") or "")
        meaning = str(entry.get("meaning") or "")
        head = f"{form}（{reading}）" if reading and reading != form else form
        caption = f"{head} · {meaning}" if meaning else head
        course_links.append(KanjiDetailWordLinkModel(target_id=str(entry["id"]), caption=caption, kind="course"))

    lex_links: list[KanjiDetailWordLinkModel] = []
    # Render every usable loaded detail in the existing scroll view.
    # A dictionary total alone is never a navigation target.
    for entry in profile.get("lexicon_words") or ():
        if not isinstance(entry, Mapping) or not str(entry.get("id") or "").strip():
            continue
        form = str(entry.get("form") or "").strip()
        if not form:
            continue
        reading = str(entry.get("reading") or "")
        gloss = str(entry.get("gloss") or "")
        head = f"{form}（{reading}）" if reading and reading != form else form
        caption = f"{head} · {gloss}" if gloss else head
        lex_links.append(KanjiDetailWordLinkModel(target_id=str(entry["id"]), caption=caption, kind="lexicon"))

    ortho_note = profile.get("orthography_note_zh")
    warning = profile.get("false_friend_warning_zh")
    return KanjiDetailPageModel(
        character=character,
        codepoint=str(profile.get("codepoint") or codepoint),
        has_profile=True,
        scope_badge=scope_badge,
        category_badge=category_badge,
        simplification_status_line=simplification_detail_line(profile),
        mainland_simplified_line=mainland_simplified_line(profile),
        traditional_form_line=traditional_form_line(profile),
        orthography_note=str(ortho_note) if isinstance(ortho_note, str) and ortho_note.strip() else None,
        false_friend_warning=str(warning) if isinstance(warning, str) and warning.strip() else None,
        on_readings_line=("音读：" + "、".join(on_vals)) if on_vals else None,
        kun_readings_line=("训读：" + "、".join(kun_vals)) if kun_vals else None,
        mandarin_pinyin_line=("普通话拼音：" + "、".join(py_vals)) if py_vals else None,
        meanings_line=meanings_line,
        attributes_line=(" · ".join(attrs)) if attrs else None,
        course_words=tuple(course_links),
        lexicon_words=tuple(lex_links),
        lexicon_word_count=max(len(lex_links), int(profile.get("lexicon_word_count") or 0)),
        position_line=position_line,
        previous_character=previous_character,
        next_character=next_character,
    )
