"""Pure constants, presentation models, and runtime state for feedback views (Design 13 S7.6a)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CATEGORIES = {
    "看不懂／不清楚": "unclear",
    "语料或解释有误": "content",
    "读音或播放": "audio",
    "布局显示": "layout",
    "操作异常": "bug",
    "其他": "other",
}
STATUSES = {"待处理": "open", "已解决": "resolved", "已归档": "archived"}
FILTERS = {"全部状态": None, **STATUSES}
PAGE_SIZE = 12
EXPORT_FORMATS = {"ZIP 文件（含截图）": "zip", "复制到剪贴板": "text"}
# Export progress -> registered diagnostic stage; "idle" (finished or superseded) is not recorded.
EXPORT_DIAGNOSTIC_STAGES = {"preparing": "read", "delivery": "commit", "archiving": "cleanup"}

FIELD_LABELS = {
    "title": "词形／标题",
    "reading": "读法",
    "meaning": "含义",
    "summary": "概述",
    "rule": "规则",
    "example": "示例",
    "translation": "译文",
    "chinese_translation": "译文",
    "contrast": "对比",
    "text": "日语原句",
    "explanation": "说明",
    "prompt": "题面",
    "task": "要求",
    "answer": "答案",
    "feedback": "答后说明",
    "rubric": "整题答案、变体与选项",
    "prerequisites": "前置学习项",
    "link": "引用关系",
}
KINDS = {
    "lesson": "学习项",
    "example": "共享例句",
    "reference": "引用",
    "question": "题目",
    "lexical_example": "词库例句",
}
BATCH_STATES = {
    "prepared": "等待发送",
    "running": "正在检查",
    "completed": "报告已准备",
    "failed": "未收到有效报告，不会自动重发",
    "transport_unknown": "结果不明，不会自动重发",
    "cancelled": "已取消未发送的检查",
}
ANALYSIS_JOB_STATUS_TEXT = {
    "running": "正在检查；可返回继续学习。",
    "prepared": "检查尚未发送。",
    "transport_unknown": "上次请求结果不明，不会自动重发。",
    "failed": "检查未完成，原反馈已保留。",
    "cancelled": "未发送的检查已取消。",
}


@dataclass(frozen=True)
class FeedbackEditorModel:
    page_title: str
    incomplete_warning: bool
    has_screenshot: bool
    preview_json: str


@dataclass(frozen=True)
class FeedbackRecordRowModel:
    index: int
    identity: str
    page_title: str
    preview: str
    meta_line: str
    is_archived: bool
    archive_action: str
    archive_label: str
    selected: bool


@dataclass(frozen=True)
class FeedbackManagerModel:
    query: str
    status_caption: str
    total_line: str
    export_format_caption: str
    export_archive_default: bool
    latest_batch_id: str | None
    rows: tuple[FeedbackRecordRowModel, ...]
    has_previous: bool
    has_next: bool
    previous_offset: int
    next_offset: int


@dataclass(frozen=True)
class FeedbackDetailModel:
    identity: str
    page_title: str
    note: str
    category_caption: str
    status_caption: str
    is_archived: bool
    archive_action: str
    archive_label: str
    export_format_caption: str
    export_archive_default: bool
    has_screenshot: bool
    preview_json: str


@dataclass(frozen=True)
class FeedbackFragmentItemModel:
    binding_id: str
    caption: str
    selected: bool
    value: str
    opened: bool


@dataclass(frozen=True)
class FeedbackAnalysisReportModel:
    job: dict[str, Any]
    button_label: str
    summary: str
    issues: tuple[tuple[str, str], ...]
    maintenance: str


@dataclass(frozen=True)
class FeedbackAnalysisJobRowModel:
    is_completed: bool
    report: FeedbackAnalysisReportModel | None
    status_text: str


@dataclass(frozen=True)
class FeedbackBatchFragmentModel:
    binding_id: str
    caption: str


@dataclass(frozen=True)
class FeedbackBatchRecordModel:
    index: int
    record_id: str
    heading: str
    fragments: tuple[FeedbackBatchFragmentModel, ...]


@dataclass(frozen=True)
class FeedbackBatchJobRowModel:
    heading: str
    stale_warning: bool
    open_feedback_id: str | None


@dataclass(frozen=True)
class FeedbackPageBinding:
    editor: dict[str, Any] | None = None
    detail: dict[str, Any] | None = None
    manager_state: dict[str, Any] | None = None
    selected: set[str] | None = None
    manager_controls: dict[str, Any] | None = None
    selection_label: Any = None
    bulk_buttons: list[Any] | None = None
    page_switches: list[tuple[str, Any]] | None = None
    export_controls: dict[str, Any] | None = None
    export_status: Any = None
    export_actions: Any = None
    analysis_view: dict[str, Any] | None = None
    batch_view: dict[str, Any] | None = None


@dataclass
class FeedbackRuntimeState:
    delete_pending: bool = False
    export_defaults: dict[str, Any] = field(default_factory=lambda: {"format": "zip", "archive": True})
    export_pending: bool = False
    export_job: Any = None
    export_state: dict[str, Any] = field(default_factory=lambda: {"stage": "idle", "timings_ms": {}})
    analysis_consents: set[str] = field(default_factory=set)
    batch_running: bool = False
    batch_consents: set[str] = field(default_factory=set)
