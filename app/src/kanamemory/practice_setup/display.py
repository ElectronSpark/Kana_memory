"""Pure display models and preference derivations for practice setup & word drill setup."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..practice_preferences import (
    DEFAULT_MIXED_KINDS,
    DEFAULT_PRACTICE_SCOPES,
    HANDWRITING_PRACTICE_KINDS,
    LISTENING_PRACTICE_KINDS,
    MIXED_PRACTICE_KINDS,
    PRACTICE_BATCHES,
    PRACTICE_COUNTS,
    PRACTICE_KINDS,
    PRACTICE_SCOPES,
    PRACTICE_SCHEDULES,
    PRACTICE_SCRIPTS,
    PRACTICE_WORD_COLLECTIONS,
    WORD_PRACTICE_KINDS,
    WORD_TABLES,
    clean_preferences,
)
from .model import (
    PracticeRefreshViewModel,
    PracticeReplaceCardModel,
    PracticeSetupFormModel,
    WordDrillFormModel,
    WordDrillRefreshModel,
)

WORD_DRILL_NOTE = "用单词双向练习假名，以较低权重调整相关假名的复习间隔。单词不单独记忆。"
WORD_DRILL_FOOTER = "使用完整词库的主要读音；字源、词义等资料的审核状态可在词条详情查看。"
TEMPORARY_DUE_NOTE = "这些设置仅用于本次到期复习；日常练习方式保持不变。"

PRACTICE_DESCRIPTIONS: dict[str, tuple[str, str, str]] = {
    "adaptive_mixed": (
        "假名题与单词拼写交错练习；单词用于巩固其中的假名。先辨认，熟悉后逐步加入拼写、完整假名表和手写；下方勾选允许出现的题型。",
        "2 · 练习字形",
        "两种字形逐题分开：题目与选项不混排，平假名和片假名分别记录熟悉程度。",
    ),
    "kana_mixed": (
        "根据每项的已有记录，交错安排当前阶段的提问方式，逐步加入其他勾选题型。",
        "2 · 练习字形",
        "每道题与选项统一使用一种字形。",
    ),
    "word_mixed": (
        "用词义题与听力题巩固假名；只记录其中假名的拼写表现。",
        "2 · 作答字形",
        "每道词语题统一用一种字形作答，小假名单独选择。",
    ),
    "kana_choice": ("看字形，从罗马音选项中选出读音。", "2 · 练习字形", "选择题目中显示的假名字形。"),
    "kana_romaji": ("看假名，用英文字母输入对应的罗马音。", "2 · 练习字形", "选择题目中显示的假名字形。"),
    "romaji_kana": ("看罗马音，从选项中选出对应假名。", "2 · 作答字形", "选择假名选项使用的字形。"),
    "romaji_kana_full": (
        "看罗马音，从完整的现代假名表中选出对应假名。",
        "2 · 作答字形",
        "每题只展示一种字形的完整假名表。",
    ),
    "romaji_handwriting": (
        "看罗马音，手写假名并确认识别结果。",
        "2 · 书写字形",
        "无需播放声音；按本题指定的字形书写。",
    ),
    "word_meaning_kana": (
        "看单词的中文或英文词义和罗马音，按顺序选出假名。",
        "2 · 作答字形",
        "所有词语统一用所选字形作答。",
    ),
    "kana_handwriting": (
        "听读音，手写假名并确认识别结果。",
        "2 · 书写字形",
        "按所选字形书写；平、片假名分别复习。",
    ),
    "word_kana": ("听单词，依次点击假名拼出读音。", "2 · 作答字形", "所有词语统一用所选字形作答。"),
}


def _pick_valid(mapping: Mapping[str, Any], value: Any) -> str:
    return value if value in mapping else next(iter(mapping))


def build_word_drill_form_model(
    preferences: Mapping[str, Any],
    *,
    directions: Mapping[str, Any],
    scripts: Mapping[str, Any],
    collections: Mapping[str, Any],
    keyboards: Mapping[str, Any],
    is_android: bool = False,
) -> WordDrillFormModel:
    prefs = preferences if isinstance(preferences, Mapping) else {}
    return WordDrillFormModel(
        count=str(prefs.get("count", "10")),
        direction=_pick_valid(directions, prefs.get("direction")),
        direction_items=tuple(directions),
        script=_pick_valid(scripts, prefs.get("script")),
        script_items=tuple(scripts),
        collection=_pick_valid(collections, prefs.get("collection")),
        collection_items=tuple(collections),
        keyboard=_pick_valid(keyboards, prefs.get("keyboard")),
        keyboard_items=tuple(keyboards),
        note=WORD_DRILL_NOTE,
        footer=WORD_DRILL_FOOTER,
        is_android=is_android,
    )


def build_word_drill_refresh_model(
    *,
    direction: str,
    count_remaining: int,
    needs_update: bool,
    limit: int | None = None,
    pool_counts: Mapping[str, int] | None = None,
    error_text: str | None = None,
    starting: bool = False,
) -> WordDrillRefreshModel:
    show_keyboard = direction != "假名 → 选罗马音"
    show_resume = bool(count_remaining or needs_update)
    resume_text = f"继续单词拼写 · 剩 {count_remaining} 词" if count_remaining else "更新待练单词"
    start_text = "追加一组单词" if show_resume else "开始拼写"
    if error_text is not None:
        return WordDrillRefreshModel(
            show_keyboard=show_keyboard,
            show_resume=show_resume,
            resume_text=resume_text,
            start_text=start_text,
            summary_text=error_text,
            start_enabled=False,
        )
    counts = pool_counts or {"word_count": 0, "question_count": 0}
    q_count = counts["question_count"]
    addable = counts.get("addable", q_count)
    shown_limit = min(limit or 0, addable)
    summary_text = (
        f"范围内 {counts['word_count']} 个词条，{q_count} 种拼写。"
        f"排除待做词后可选 {addable} 种，本次可加入 {shown_limit} 词。"
    )
    return WordDrillRefreshModel(
        show_keyboard=show_keyboard,
        show_resume=show_resume,
        resume_text=resume_text,
        start_text=start_text,
        summary_text=summary_text,
        start_enabled=shown_limit > 0 and not starting,
    )


def build_practice_setup_form_model(
    preferences: Mapping[str, Any],
    *,
    temporary: bool,
    is_android: bool = False,
    kana_depth_button: str = "假名练到哪一步",
) -> PracticeSetupFormModel:
    selected_scopes = preferences.get("scopes", DEFAULT_PRACTICE_SCOPES)
    selected_mixed = preferences.get("mixed_kinds", DEFAULT_MIXED_KINDS)
    return PracticeSetupFormModel(
        temporary=temporary,
        temporary_note=TEMPORARY_DUE_NOTE,
        kind=preferences["kind"],
        kind_items=tuple(PRACTICE_KINDS),
        mixed_kind_items=tuple(
            (kind, title, kind in selected_mixed)
            for title, kind in PRACTICE_KINDS.items()
            if kind not in MIXED_PRACTICE_KINDS
        ),
        script=preferences["script"],
        script_items=tuple(PRACTICE_SCRIPTS),
        word_table=preferences["word_table"],
        word_table_items=tuple(WORD_TABLES),
        word_collection=preferences.get("word_collection", "全部可用词汇"),
        word_collection_items=tuple(PRACTICE_WORD_COLLECTIONS),
        research=bool(preferences["research"]),
        scope_items=tuple((title, title in selected_scopes) for title in PRACTICE_SCOPES),
        count=preferences.get("count", "10 项"),
        count_items=tuple(PRACTICE_COUNTS),
        batch=preferences.get("batch", next(iter(PRACTICE_BATCHES))),
        batch_items=tuple(PRACTICE_BATCHES),
        custom_count=str(preferences.get("custom_count", "10")),
        rounds=str(preferences.get("rounds", "1")),
        schedule=preferences.get("schedule", "间隔复习"),
        schedule_items=tuple(PRACTICE_SCHEDULES),
        kana_depth_button=kana_depth_button,
        is_android=is_android,
    )


def build_practice_replace_card_model() -> PracticeReplaceCardModel:
    return PracticeReplaceCardModel(
        title="还有未完成的练习",
        note="原批次和未提交答案仍已保存。另开批次会结束原批次的续练；已经保存的复习记录会保留。",
        resume_text="继续原练习",
        replace_text="结束原批次并开始",
    )


def format_plan_summary(counts: Mapping[str, Any]) -> dict[str, Any]:
    titles = {mode: title for title, mode in PRACTICE_KINDS.items()}
    return {
        **counts,
        "kind_counts": {titles[mode]: number for mode, number in counts["kind_counts"].items()},
    }


def derive_due_practice_preferences(base_preferences: Mapping[str, Any]) -> dict[str, Any]:
    preferences = clean_preferences(base_preferences)
    preferences.update(
        kind="综合自适应练习",
        script="平假名与片假名（逐题分开）",
        scopes=list(PRACTICE_SCOPES),
        word_collection="全部可用词汇",
        batch=next(iter(PRACTICE_BATCHES)),
        schedule="间隔复习",
    )
    preferences["research"] = False
    return preferences


def derive_new_batch_preferences(
    base_preferences: Mapping[str, Any],
    *,
    on_session_done: bool,
    questions: Sequence[Any],
) -> dict[str, Any]:
    preferences = clean_preferences(base_preferences)
    completed_question = (
        next(
            (question for question in reversed(questions) if not question.metadata.get("not_before_utc")),
            questions[-1],
        )
        if on_session_done and questions
        else None
    )
    completed_config = completed_question.metadata.get("practice_config", {}) if completed_question else {}
    temporary_due = isinstance(completed_config, dict) and completed_config.get("temporary_due_shortcut") is True
    if on_session_done and questions and not temporary_due:
        question = completed_question
        preferences.update(script="片假名" if question.script == "katakana" else "平假名")
        config = question.metadata.get("practice_config")
        if isinstance(config, dict):
            categories = config.get("kana_categories")
            if isinstance(categories, list):
                category_set = {value for value in categories if isinstance(value, str)}
                preferences["scopes"] = [
                    title for title, values in PRACTICE_SCOPES.items() if set(values).intersection(category_set)
                ]
            elif categories is None and question.kind not in WORD_PRACTICE_KINDS:
                preferences["scopes"] = list(
                    PRACTICE_SCOPES if config.get("include_extended") else DEFAULT_PRACTICE_SCOPES
                )
            count = config.get("requested_count", len(questions))
            preferences["count"] = next(
                (title for title, value in PRACTICE_COUNTS.items() if value == count),
                "自定义",
            )
            preferences["custom_count"] = str(count)
            preferences["word_collection"] = next(
                (title for title, value in PRACTICE_WORD_COLLECTIONS.items() if value == config.get("word_collection")),
                "全部可用词汇",
            )
            preferences["word_table"] = next(
                (title for title, value in WORD_TABLES.items() if value == config.get("word_table")),
                "部分假名（较容易）",
            )
            preferences["research"] = config.get("include_research") is True
            preferences["rounds"] = str(config.get("rounds", 1))
            preferences["schedule"] = "间隔复习" if config.get("schedule_mode") == "spaced" else "多轮强化"
            requested_script = config.get("requested_script", question.script)
            preferences["script"] = next(
                (title for title, value in PRACTICE_SCRIPTS.items() if value == requested_script),
                preferences["script"],
            )
        else:
            preferences["rounds"] = "1"
    preferences["batch"] = "只学新内容"
    return clean_preferences(preferences)


def build_practice_refresh_model(
    *,
    kind: str,
    kinds: Sequence[str],
    available_kinds: Sequence[str],
    spaced: bool,
    custom_count_visible: bool,
    new_only: bool,
    appending: bool,
    research: bool,
    categories: Sequence[str],
    script_title: str,
    number_error: str | None,
    scope_inventory: Mapping[str, Mapping[str, int]] | None,
    audio_ready: bool,
    approved_word_count: int,
    plan_counts: Mapping[str, Any] | None,
    plan_error: str | None,
    appending_remaining: int,
    missing_word_candidates: bool,
    starting: bool,
) -> PracticeRefreshViewModel:
    mixed = kind in MIXED_PRACTICE_KINDS
    show_words = any(item in WORD_PRACTICE_KINDS for item in kinds)
    show_kana = any(item not in WORD_PRACTICE_KINDS for item in kinds)
    words_only = show_words and not show_kana

    schedule_hint = (
        "单词不设独立记忆卡或到期时间；拼错时按当前设置追加假名补练。"
        if words_only
        else (
            "各题型和字形分别保留记忆记录，共同安排到期与未测试内容。综合练习按已有记录安排本批题型，熟悉后在之后的综合练习中加入进阶形式。尚未验证的能力不算已掌握。"
            if spaced
            else "根据已有记录安排本批可用题型，再重复指定轮数；单一题型按指定方式练习。集中练习不代表已经长期记住。"
        )
    )
    batch_hint = (
        "从所选词汇组取练习材料，当前队列中已有的词例不重复加入。"
        if words_only
        else (
            "仅加入未学过且不在当前队列中的内容；继续时跳过已关闭的题型，保留其余题目、作答和复习安排。"
            if appending
            else "仅加入未学过的内容；继续已学内容的进阶练习，请选“到期优先”。"
            if new_only
            else "先复习到期内容，再练已解锁的进阶题型，最后补充全新内容。"
            if mixed and spaced
            else "先选有到期题型的内容，再补充有尚未学过题型的内容。"
        )
    )
    start_text = "追加到当前练习" if appending else "开始新批次" if new_only else "开始练习"
    description, caption, hint = PRACTICE_DESCRIPTIONS[kind]
    script_hint = hint + (
        " 平片逐题分开，分别复习。"
        if script_title == "平假名与片假名（逐题分开）" and kind != "adaptive_mixed"
        else ""
    )
    count_caption = "本批单词练习数" if words_only else "本批假名记忆个数"
    count_hint = (
        "单词只是练习材料，拼写结果计入相关假名的熟悉程度。"
        if words_only
        else (
            "记忆个数按不同假名计算；单词辅助题另加，每日不限新增。"
            if show_words
            else "记忆个数按不同假名计算，题目可以更多；每日不限新增。"
        )
    )
    scope_hint = (
        "无法仅凭声音区分的同音假名不出听写题，仍可练习其他已选题型。"
        if "kana_handwriting" in kinds
        else (
            "题目来自所选范围；选项始终区分单个假名和假名组。"
            if kind in {"kana_choice", "romaji_kana"}
            else "题目来自所选范围；可单选或混合练习。"
        )
    )
    scope_inventory_texts: dict[str, str] = {}
    if show_kana and scope_inventory is not None:
        for title, counts in scope_inventory.items():
            scope_inventory_texts[title] = (
                f"学过 {counts['learned']} · 已加入 {counts['queued']} · 尚未加入 {counts['not_included']}"
            )

            if all(k in counts for k in ("hiragana_only", "katakana_only", "both_scripts")):
                scope_inventory_texts[title] += (
                    f"\n仅平假名 {counts['hiragana_only']} · 仅片假名 {counts['katakana_only']} · "
                    f"两者都练 {counts['both_scripts']}"
                )

    before_audio: list[str] = []
    after_model: list[str] = []
    blocked = bool(number_error)
    if number_error:
        before_audio.append(number_error)
    if not kinds:
        blocked = True
        before_audio.append("请至少选择一种提问方式。")
    if show_kana and not categories:
        blocked = True
        before_audio.append("请至少选择一种假名范围。")

    needs_audio = any(item in LISTENING_PRACTICE_KINDS for item in kinds)
    needs_handwriting = any(item in HANDWRITING_PRACTICE_KINDS for item in kinds)

    unavailable = tuple(item for item in kinds if item not in available_kinds)
    if unavailable:
        titles = {mode: title for title, mode in PRACTICE_KINDS.items()}
        after_model.append(
            ("本批暂时跳过：" if mixed else "尚未就绪：") + "、".join(titles[item] for item in unavailable)
        )
        if not mixed or not available_kinds:
            blocked = True
    if show_words and not research and not approved_word_count:
        if not show_kana:
            blocked = True
        after_model.append(
            "词汇资料尚待审核；" + ("本批可继续练假名。" if show_kana else "开启“使用待审核词汇”后可开始。")
        )

    if plan_error is not None:
        count_summary = "题量暂无法计算：" + plan_error
        blocked = True
    else:
        counts = plan_counts or {"total": 0, "due": 0, "new": 0}
        distribution = " · ".join(
            f"{title} {count}题" for title, count in counts.get("kind_counts", {}).items()
        )
        if appending:
            count_summary = (
                (
                    f"预计追加 {counts['total']} 道单词辅助题\n"
                    if words_only
                    else f"预计新增 {counts.get('content_count', counts['total'])} 个记忆项 · {counts['total']} 题\n"
                )
                + f"原队列未完成 {appending_remaining} 题 · 追加后待完成 {appending_remaining + counts['total']} 题"
                + ("\n" + distribution if distribution else "")
            )
        else:
            count_summary = (
                (
                    f"预计 {counts['total']} 道单词辅助题"
                    if words_only
                    else (
                        f"预计 {counts.get('content_count', counts['total'])} 个记忆项 · "
                        f"{'起始' if spaced else '共'} {counts['total']} 题\n"
                        f"到期假名 {counts['due']} 项 · 新学假名 {counts['new']} 项"
                    )
                )
                + ("\n" + distribution if distribution else "")
            )
        if not counts["total"]:
            blocked = True
            if missing_word_candidates:
                after_model.append(
                    "所选词汇组尚无已核对的练习词。可以开启上方“使用待审核词汇”，或改选“基础词”。"
                )
            else:
                after_model.append(
                    "当前题型与字形下没有剩余新内容，可调整范围或切换为到期优先。"
                    if new_only
                    else "当前范围暂无可练习题目，可调整范围或稍后复习。"
                )

    return PracticeRefreshViewModel(
        schedule_hint=schedule_hint,
        show_rounds=not spaced,
        show_custom_count=custom_count_visible,
        batch_hint=batch_hint,
        start_text=start_text,
        description=description,
        show_single_kind_hint=len(kinds) == 1,
        script_label=caption,
        script_hint=script_hint,
        wanted_mixed_kinds=tuple(MIXED_PRACTICE_KINDS.get(kind, ())),
        count_caption=count_caption,
        count_hint=count_hint,
        scope_hint=scope_hint,
        scope_inventory_texts=scope_inventory_texts,
        show_scope=show_kana,
        show_word=show_words,
        service_messages_before_audio=tuple(before_audio),
        needs_audio=needs_audio,
        audio_ready=audio_ready,
        needs_handwriting=needs_handwriting,
        service_messages_after_model=tuple(after_model),
        count_summary=count_summary,
        start_enabled=not blocked and not starting,
    )
