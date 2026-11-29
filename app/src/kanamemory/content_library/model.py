"""Pure constants, presentation models, and runtime state for content libraries (Design 13 S7.6b)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CONTENT_LIBRARY_PAGES = frozenset({"content_libraries", "content_library_precheck", "content_library_versions"})
# The process keeps the content it started with (content_pack). On Android leaving the app and coming
# back does not end that process (the system keeps it; a new window reuses it), so say what a restart is.
RESTART_HOW = "重启指完全关闭应用再打开：电脑上关闭窗口；手机上在最近任务中划掉本应用。只切到后台再回来不算重启。"
# Where the platform can restart the process itself (process_restart): the libraries page offers it.
RESTART_NOW = "立即重启"
RESTART_NOW_HINT = "可在内容库页点「立即重启」。"
PENDING_NOTE = "内容库有变更，重启应用后生效；重启前仍按当前内容出题。"
# Multi-version App-update notice: shown until the next library change.
BUNDLED_REPLACED_NOTE = (
    "应用更新后已自动选择版本号最新的核心库：内建核心库（版本 {bundled_version}，原 {replaced_version}）；"
    "此前导入的版本已保留，可在版本管理中随时切换或删除。"
)
IMPORTED_CORE_SELECTED_NOTE = (
    "应用更新后已自动选择版本号最新的核心库：导入版本 {selected_version}（原 {replaced_version}）；"
    "其余导入版本与内建核心库均已保留，可随时切换。"
)
SORT_MODE_OPTIONS = (
    ("import_time", "按导入时间"),
    ("version", "按版本号"),
    ("version_grouped", "按版本号分组"),
)
# After a saved change that needs a restart, the app restarts at once through 立即重启's own path; the
# notice says library_activity.RESTARTING meanwhile. One sentence after today's note when that automatic
# restart did not happen, by why.
NO_AUTO_RESTART = {
    "unsupported": "应用没有自动重启：这台设备上应用不能自行重启。",
    "blocked": "应用没有自动重启：备份、恢复或练习正在进行。",
    "refused": "应用没有自动重启：还有未保存的内容或进行中的操作，应用未能正常关闭。",
    "failed": "应用没有自动重启：重启时出错。",
}
FAMILY_TITLES = {"word": "词汇", "grammar": "语法", "pronunciation": "读音规则", "kana": "假名", "other": "其他"}
LISTED = 10
REGISTRY_SIGNATURE_TEXT = {
    "unsigned": "未签名",
    "unverified": "签名未验证",
    "verified": "签名已验证",
    "valid": "签名有效（公钥已信任）",
    "untrusted_key": "签名有效但公钥未信任",
}
SOURCE_WARNINGS = {
    "unsigned": "警告：未签名，无法确认作者和内容是否被改动。",
    "unverified": "警告：安装时未验证签名，来源未确认。",
    "untrusted_key": "警告：签名公钥未信任，来源未确认。",
}


@dataclass(frozen=True)
class StyledLine:
    text: str
    size: int = 13
    muted: bool = False


@dataclass(frozen=True)
class RestartNoticeModel:
    text: str
    can_restart: bool
    button_label: str = RESTART_NOW


@dataclass(frozen=True)
class StatusBlockModel:
    phase: str
    file_name: str
    wait_note: str


@dataclass(frozen=True)
class LibraryRowModel:
    index: int
    library_id: str
    title: str
    meta_line: str
    origin_lines: tuple[StyledLine, ...]
    family_line: str
    route_count_line: str | None
    ignored_count_line: str | None
    ignored_reasons: tuple[str, ...]
    stats_line: str
    core_note: str | None
    show_switch: bool
    enabled: bool
    show_remove: bool
    version_count_line: str | None = None
    show_versions_button: bool = False
    show_quick_bundled_button: bool = False
    quick_bundled_enabled: bool = False
    quick_bundled_label: str = "快速选择内建核心库"


@dataclass(frozen=True)
class VersionItemModel:
    version_key: str
    title_line: str
    meta_lines: tuple[StyledLine, ...]
    is_bundled: bool
    is_active: bool
    removable: bool
    selected_for_delete: bool
    show_select_button: bool
    show_delete_button: bool
    show_batch_toggle: bool
    non_deletable_note: str | None = None


@dataclass(frozen=True)
class VersionGroupModel:
    heading: str | None
    items: tuple[VersionItemModel, ...]


@dataclass(frozen=True)
class LibraryVersionsPageModel:
    library_id: str
    title: str
    subtitle: str
    is_core: bool
    restart_notice: RestartNoticeModel | None
    show_quick_bundled: bool
    quick_bundled_label: str
    quick_bundled_enabled: bool
    sort_mode: str
    descending: bool
    sort_direction_label: str
    batch_mode: bool
    has_deletable: bool
    has_inactive_deletable: bool
    selected_count: int
    groups: tuple[VersionGroupModel, ...]
    footer_note: str


@dataclass(frozen=True)
class LibrariesPageModel:
    working: bool
    status_block: StatusBlockModel | None
    error_text: str | None
    restart_notice: RestartNoticeModel | None
    mismatch_note: str | None
    replaced_note: str | None
    has_imported: bool
    empty_intro_text: str
    rows: tuple[LibraryRowModel, ...]
    footer_note: str


@dataclass(frozen=True)
class PrecheckIdentityModel:
    title: str
    subtitle: str
    file_name_line: str


@dataclass(frozen=True)
class RefusalBlockModel:
    heading: str
    sentences: tuple[str, ...]
    details: tuple[StyledLine, ...]


@dataclass(frozen=True)
class PrecheckOriginBlockModel:
    heading: str
    lines: tuple[StyledLine, ...]
    show_trust_button: bool
    trust_button_label: str = "核对指纹无误，信任此公钥"


@dataclass(frozen=True)
class PrecheckDiffSectionModel:
    heading: str | None
    lines: tuple[StyledLine, ...]
    note: str | None = None


@dataclass(frozen=True)
class PrecheckPageModel:
    identity: PrecheckIdentityModel
    refusal: RefusalBlockModel | None
    summary_family_line: str = ""
    signature_status_line: str = ""
    blocking_line: str | None = None
    install_label: str = "安装"
    install_primary: bool = True
    install_multiline: bool = False
    install_accept_missing: bool = False
    override_button_label: str | None = None
    notes: tuple[str, ...] = ()
    precheck_counts: tuple[str, ...] = ()
    route_lines: tuple[StyledLine, ...] = ()
    missing_required_lines: tuple[str, ...] = ()
    warning_lines: tuple[str, ...] = ()
    origin_block: PrecheckOriginBlockModel | None = None
    difference_sections: tuple[PrecheckDiffSectionModel, ...] = ()
    duplicate_warning: str | None = None
    requires_duplicate_confirmation: bool = False
    older_core_note: str | None = None


@dataclass
class ContentLibraryState:
    service_key: int | None = None
    service_value: Any = None
    inspection: Any = None
    differences: dict[str, Any] | None = None
    switches: dict[str, Any] = field(default_factory=dict)
    request_active: bool = False
    reverting: bool = False
    version_library_id: str | None = None
    version_sort_mode: str = "import_time"
    version_descending: bool = True
    version_batch_mode: bool = False
    version_selected: set[str] = field(default_factory=set)
