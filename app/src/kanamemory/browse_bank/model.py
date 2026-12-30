"""Pure presentation models and constants for read-only question bank & learning records browsing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

ALL_FAMILIES = "all"
ALL_KINDS = "全部题型"
FAMILY_TABS: tuple[tuple[str, str], ...] = (
    (ALL_FAMILIES, "全部"),
    ("word", "单词"),
    ("grammar", "语法"),
    ("pronunciation", "读音规则"),
)
LESSONS_PAGE_SIZE = 20
QUESTIONS_PAGE_SIZE = 15
RECORDS_PAGE_SIZE = 15
HISTORY_PAGE_SIZE = 20

RECORDS_TABS: tuple[tuple[str, str], ...] = (
    ("course", "课程记录"),
    ("kana", "假名记录"),
    ("history", "最近作答"),
)
# Match the latest primary event first. The two use tasks share a schedule.
WORD_CHECKS = {
    "读音待确认": ("reading", None), "词义待确认": ("understanding", None), "听词待确认": ("listening", None),
    "选写法待确认": ("use", "vocab_orthography"), "假名回忆待确认": ("use", "vocab_recall"),
}
EARLY_WORDS = "初学词回访"
NEXT_DAY_CHECK = "次日读音回访"
SENTENCE_CHECK = "听句待确认"
GRAMMAR_CHECK = "语法选义待确认"
FACT_CHECK = "原文细节待确认"
COURSE_STATUS_CHOICES: tuple[str, ...] = (
    "全部状态", "学习中", "已加入复习", "有暂停", "有待练", EARLY_WORDS, *WORD_CHECKS,
    SENTENCE_CHECK, GRAMMAR_CHECK, FACT_CHECK, NEXT_DAY_CHECK,
)
KANA_STATUS_CHOICES: tuple[str, ...] = ("全部状态", "已到期", "未学", "学习中", "复习中", "重学", "已暂停", "今日暂缓")
COURSE_HISTORY_LIMIT = 80
COURSE_HISTORY_CHOICES = ("课程评分", "课程错答", "课程提示或揭晓", "短答后选择", "课程未计分")
HISTORY_SOURCE_CHOICES: tuple[str, ...] = ("全部来源", *COURSE_HISTORY_CHOICES, "假名评分", "词汇评分", "未评级作答")

INPUT_MODE_LABELS = {
    "choice": "选择题",
    "reorder": "词块排序",
    "text": "输入作答",
    "free_text": "输入作答",
    "sentence_production": "整句输入",
    "multi_cloze": "多空词库",
    "pitch": "音高作答",
}

ABILITY_LABELS = {
    "understanding": "理解",
    "reading": "读法",
    "use": "提取与使用",
    "listening": "听辨理解",
    "application": "应用",
}

STAGE_LABELS = {
    "intro": "初次学习",
    "guide": "引导练习",
    "bridge": "待独立练习",
    "check": "学习中",
    "done": "已加入复习",
}

RATING_LABELS = {1: "再学一次", 2: "有些困难", 3: "记住了", 4: "很轻松"}

READ_ONLY_BANK_NOTICE = "核心库只读，修改仅保存在本机。"
READ_ONLY_RECORDS_NOTICE = "只读浏览：查看课程记录、假名卡片与作答历史，暂不支持在此修改学习进度。"


# --- Question Bank Models ---


@dataclass(frozen=True)
class QuestionBankLessonRow:
    content_id: str
    title: str
    subtitle: str
    button_text: str
    study_title_length: int
    question_count: int


@dataclass(frozen=True)
class QuestionBankLessonsModel:
    notice: str
    family: str
    query: str
    selected_kind: str
    kind_choices: tuple[str, ...]
    count_line: str
    rows: tuple[QuestionBankLessonRow, ...]
    empty_text: str | None
    offset: int
    has_previous: bool
    has_next: bool
    previous_offset: int
    next_offset: int
    range_text: str | None
    matched_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuestionBankQuestionRow:
    index: int  # 0-based index inside the filtered lesson question list
    kind: str
    variant: int
    button_text: str
    study_prefix_length: int


@dataclass(frozen=True)
class QuestionBankItemModel:
    notice: str
    content_id: str
    item_title: str
    item_subtitle: str
    query: str
    selected_kind: str
    kind_choices: tuple[str, ...]
    summary_line: str
    rows: tuple[QuestionBankQuestionRow, ...]
    empty_text: str | None
    offset: int
    has_previous: bool
    has_next: bool
    previous_offset: int
    next_offset: int
    range_text: str | None
    lesson_position_line: str | None = None
    previous_content_id: str | None = None
    next_content_id: str | None = None


@dataclass(frozen=True)
class QuestionBankDetailModel:
    notice: str
    content_id: str
    item_title: str
    position_line: str
    meta_line: str
    prompt_text: str
    prompt_role: str
    audio_text: str | None
    cue_text: str
    raw_task_note: str | None
    hint_text: str | None
    hint_folded_note: str | None
    gloss_lines: tuple[str, ...]
    choices: tuple[str, ...]
    answer_text: str
    accepted_lines: tuple[str, ...]
    known_wrong_lines: tuple[str, ...]
    feedback_text: str | None
    option_notes_text: str | None
    has_previous: bool
    has_next: bool
    previous_index: int
    next_index: int


# --- Read-Only Learning Records Models ---


@dataclass(frozen=True)
class RecordsBrowseCourseRow:
    content_id: str
    title: str
    subtitle: str
    summary_line: str
    button_text: str
    kana_recall: tuple[str, str] | None = None  # public prompt and reviewed reading, no learner input
    spelling_recall: tuple[str, str] | None = None  # marked kana and its exact written form
    meaning_recall: tuple[str, str] | None = None  # public kana prompt and original meaning
    listening_recall: tuple[str, str] | None = None  # neutral instruction, answer after successful replay
    recall_voice: str = ""
    grammar_recall: tuple[str, str] | None = None  # original marked sentence and reviewed meaning
    voice_groups: tuple[tuple[str, ...], tuple[int, ...]] | None = None
    reading_hint: tuple[int, str] | None = None


@dataclass(frozen=True)
class RecordsBrowseKanaRow:
    content_id: str
    title: str
    subtitle: str
    summary_line: str
    button_text: str


class ReplyCheck(Protocol):
    """In-memory comparison only. No access to a learner or to course storage."""
    def label(self, text: str) -> str | None: ...


@dataclass(frozen=True)
class RecordsBrowseHistoryRow:
    source_label: str
    title: str
    detail_line: str
    time_line: str
    response: str = ""
    final_choice: bool = False
    reply_recall: tuple[str, str] | None = None
    recall_voice: str = ""
    reply_note: str = ""
    revisit_reply: bool = False
    reply_check: ReplyCheck | None = None
    filled_sentence: bool = False
    choice_comparison: str = ""
    reply_alternate: str = ""
    attempt_detail: str = ""


@dataclass(frozen=True)
class RecordsBrowseModel:
    notice: str
    summary_line: str
    kana_summary_line: str
    active_tab: str
    query: str
    status_filter: str
    filter_choices: tuple[str, ...]
    count_line: str
    course_rows: tuple[RecordsBrowseCourseRow, ...]
    kana_rows: tuple[RecordsBrowseKanaRow, ...]
    history_rows: tuple[RecordsBrowseHistoryRow, ...]
    empty_text: str | None
    offset: int
    has_previous: bool
    has_next: bool
    previous_offset: int
    next_offset: int
    range_text: str | None
    matched_course_ids: tuple[str, ...] = ()
    matched_kana_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecordsBrowseAbilityDetail:
    title_line: str
    stats_line: str
    schedule_line: str | None
    latest_rating_line: str | None
    answer_lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecordsBrowseItemDetailModel:
    notice: str
    content_id: str
    title: str
    subtitle: str
    prerequisite_line: str
    unavailable_note: str | None
    abilities: tuple[RecordsBrowseAbilityDetail, ...]
    has_question_bank: bool
    position_line: str | None = None
    previous_content_id: str | None = None
    next_content_id: str | None = None
    progress_lines: tuple[str, ...] = ()
    rule_review: tuple[str, ...] = ()
    rule_example: tuple[str, str] | None = None


@dataclass(frozen=True)
class RecordsBrowseKanaCard:
    header: str
    due_line: str
    counts_line: str


@dataclass(frozen=True)
class RecordsBrowseKanaDetailModel:
    notice: str
    content_id: str
    title: str
    subtitle: str
    status_line: str
    cards: tuple[RecordsBrowseKanaCard, ...]
    history_lines: tuple[str, ...]
    position_line: str | None = None
    previous_content_id: str | None = None
    next_content_id: str | None = None


# --- Runtime Shell State (non-UI) ---


@dataclass
class QuestionBankState:
    family: str = ALL_FAMILIES
    query: str = ""
    selected_kind: str = ALL_KINDS
    offset: int = 0
    lesson_ids: tuple[str, ...] = ()
    item_id: str | None = None
    item_query: str = ""
    item_kind: str = ALL_KINDS
    item_offset: int = 0
    detail_index: int = 0
    item_entries: tuple[dict[str, Any], ...] = ()


@dataclass
class RecordsBrowseState:
    active_tab: str = "course"
    query: str = ""
    status_filter: str = COURSE_STATUS_CHOICES[0]
    offset: int = 0
    course_ids: tuple[str, ...] = ()
    kana_ids: tuple[str, ...] = ()
