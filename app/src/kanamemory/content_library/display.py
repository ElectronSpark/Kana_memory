"""Pure presentation builders for Settings -> 内容库 & precheck views (Design 13 S7.6b)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .. import content_library_rules as rules
from .. import content_library_signing as signing
from ..content_availability import LIBRARY_CHANGE_NOTE
from ..library_file_open import FILE_CHOICE, NO_NAME, with_name
from .model import (
    BUNDLED_REPLACED_NOTE,
    FAMILY_TITLES,
    IMPORTED_CORE_SELECTED_NOTE,
    LISTED,
    PENDING_NOTE,
    REGISTRY_SIGNATURE_TEXT,
    RESTART_HOW,
    RESTART_NOW,
    RESTART_NOW_HINT,
    SOURCE_WARNINGS,
    LibrariesPageModel,
    LibraryRowModel,
    LibraryVersionsPageModel,
    PrecheckDiffSectionModel,
    PrecheckIdentityModel,
    PrecheckOriginBlockModel,
    PrecheckPageModel,
    RefusalBlockModel,
    RestartNoticeModel,
    StatusBlockModel,
    StyledLine,
    VersionGroupModel,
    VersionItemModel,
)


def message_text(error: Any) -> str:
    text = str(error).splitlines()[0] if str(error) else "操作未能完成，请重试。"
    return text[:180]


def short_sha(value: str | None) -> str:
    return value[:12] if value else "无"


def time_text(value: str | None) -> str:
    return value.replace("T", " ").replace("+00:00", " UTC") if value else "无"


def family_line(families: Mapping[str, int]) -> str:
    parts = [f"{FAMILY_TITLES.get(name, name)} {count}" for name, count in families.items() if count]
    return "内容：" + ("、".join(parts) if parts else "无")


def restart_hint(*, can_restart: bool) -> str:
    return RESTART_NOW_HINT if can_restart else RESTART_HOW


def build_restart_notice_model(note: str | None, *, can_restart: bool) -> RestartNoticeModel:
    extra = note or ""
    if can_restart:
        return RestartNoticeModel(text=PENDING_NOTE + extra, can_restart=True, button_label=RESTART_NOW)
    return RestartNoticeModel(text=PENDING_NOTE + extra + RESTART_HOW, can_restart=False, button_label=RESTART_NOW)


def _row_origin_lines(row: Mapping[str, Any]) -> tuple[StyledLine, ...]:
    if row["source_kind"] == "bundled":
        version = f" · 内置内容版本 {row['bundled_version']}" if row.get("bundled_version") else ""
        return (StyledLine("来源：内置（随应用安装与校验）" + version, size=12, muted=True),)
    status = row["signature_status"]
    lines = [
        StyledLine(
            f"来源：导入文件 {row['source_name'] or '（无文件名）'} · 导入时间 {time_text(row['installed_at_utc'])}"
            f" · sha256 {short_sha(row['source_sha256'])}",
            size=12,
            muted=True,
        ),
        StyledLine(
            "签名："
            + REGISTRY_SIGNATURE_TEXT[status]
            + (
                f" · 公钥指纹 {signing.display_fingerprint(row['key_fingerprint'])}"
                f"（{row.get('public_key_id') or ''}）"
                if row.get("key_fingerprint")
                else ""
            ),
            size=12,
            muted=True,
        ),
    ]
    if status in SOURCE_WARNINGS:
        lines.append(StyledLine(SOURCE_WARNINGS[status], size=12, muted=False))
    return tuple(lines)


def format_replaced_note(replaced: Mapping[str, Any] | None) -> str | None:
    if not replaced:
        return None
    if replaced.get("selected_kind") == "file" and replaced.get("selected_version"):
        return IMPORTED_CORE_SELECTED_NOTE.format(
            selected_version=replaced["selected_version"],
            replaced_version=replaced["replaced_version"],
        )
    return BUNDLED_REPLACED_NOTE.format(
        bundled_version=replaced.get("selected_version") or replaced["bundled_version"],
        replaced_version=replaced["replaced_version"],
    )


def build_libraries_page_model(
    rows: Sequence[Mapping[str, Any]],
    *,
    working: bool,
    status_phase: str | None,
    status_file_name: str | None,
    wait_note: str,
    pending: bool,
    restart_note: str | None,
    can_restart: bool,
    mismatch: bool,
    replaced: Mapping[str, Any] | None,
    error_text: str | None = None,
) -> LibrariesPageModel:
    status_block = (
        StatusBlockModel(phase=status_phase or "", file_name=status_file_name or "", wait_note=wait_note)
        if working
        else None
    )
    if error_text is not None:
        return LibrariesPageModel(
            working=working,
            status_block=status_block,
            error_text="无法读取内容库设置：" + error_text,
            restart_notice=None,
            mismatch_note=None,
            replaced_note=None,
            has_imported=False,
            empty_intro_text="",
            rows=(),
            footer_note="",
        )
    restart_notice = build_restart_notice_model(restart_note, can_restart=can_restart) if (pending and not working) else None
    mismatch_note = "内容库目录与本次启动载入的目录不一致，导入的库暂未载入；请重启应用。" if mismatch else None
    replaced_note = format_replaced_note(replaced)
    has_imported = any(row["source_kind"] == "file" or row.get("has_imported_versions") for row in rows)
    row_models: list[LibraryRowModel] = []
    for index, row in enumerate(rows):
        ignored_reasons = tuple(
            f"已忽略：{route_id} · {reason}" for route_id, reason in row.get("routes_ignored_reasons", ())[:LISTED]
        )
        stats_line = f"已学 {row['learned']} 项 · 暂不可用的已学项 {row['orphaned']} 项" + (
            f" · {row['status_text']}" if row.get("status_text") else ""
        )
        version_count = int(row.get("version_count", 0 if row["source_kind"] == "bundled" else 1))
        core_note = (
            ("核心库始终启用，内建版本不可删除" if version_count else "核心库始终启用，不可移除")
            if row["is_core"]
            else None
        )
        if row["is_core"]:
            version_count_line = (
                f"已保留 {version_count} 个导入版本（含内建核心库共 {version_count + 1} 个可选）"
                if version_count
                else "当前仅含内建核心库"
            )
        else:
            version_count_line = f"已保留 {version_count} 个版本" if version_count else None
        can_select_bundled = bool(row.get("can_select_bundled", row["is_core"] and row["source_kind"] != "bundled"))
        row_models.append(
            LibraryRowModel(
                index=index,
                library_id=row["library_id"],
                title=row["title"],
                meta_line=f"{row['library_id']} · 版本 {row['version']} · {row['check']}",
                origin_lines=_row_origin_lines(row),
                family_line=family_line(row["families"]),
                route_count_line=f"本库路线 {row['route_count']} 条" if row.get("route_count") else None,
                ignored_count_line=f"已忽略路线 {row['routes_ignored']} 条" if row.get("routes_ignored") else None,
                ignored_reasons=ignored_reasons,
                stats_line=stats_line,
                core_note=core_note,
                show_switch=bool(not row["is_core"] and not working),
                enabled=bool(row["enabled"]),
                show_remove=bool(row["removable"] and not working),
                version_count_line=version_count_line,
                show_versions_button=bool(not working and (version_count > 0 or row["is_core"])),
                show_quick_bundled_button=bool(row["is_core"] and not working),
                quick_bundled_enabled=can_select_bundled,
                quick_bundled_label="快速选择内建核心库" if can_select_bundled else "当前已使用内建核心库",
            )
        )
    return LibrariesPageModel(
        working=working,
        status_block=status_block,
        error_text=None,
        restart_notice=restart_notice,
        mismatch_note=mismatch_note,
        replaced_note=replaced_note,
        has_imported=has_imported,
        empty_intro_text="导入" + FILE_CHOICE + "后，其课程会与内置内容合并；进度与内容分开保存。",
        rows=tuple(row_models),
        footer_note="库文件只含数据，不含代码；版本切换、安装与移除在重启后生效，"
        + LIBRARY_CHANGE_NOTE
        + "。已学内容的记录、到期与草稿不随库变化。",
    )


def _version_item_model(
    item: Mapping[str, Any],
    *,
    batch_mode: bool,
    selected_keys: set[str],
    working: bool,
) -> VersionItemModel:
    is_bundled = bool(item.get("is_bundled"))
    is_active = bool(item.get("is_active"))
    is_loaded = bool(item.get("is_loaded"))
    removable = bool(item.get("removable", not is_bundled))
    state = item.get("state", "ready")
    badges: list[str] = []
    if is_bundled:
        badges.append("内建")
    if is_active:
        badges.append("当前使用" if is_loaded or state != "pending_restart" else "已选 · 重启后生效")
    elif is_loaded:
        badges.append("本次启动已载入")
    if state == "damaged":
        badges.append("校验失败")
    prefix = "内建核心库 · " if is_bundled else ""
    title_line = f"{prefix}版本 {item['library_version']}" + (" · " + " · ".join(badges) if badges else "")
    meta_lines: list[StyledLine] = []
    if is_bundled:
        meta_lines.append(StyledLine("来源：应用随附内建资源（不可删除）", size=12, muted=True))
    else:
        meta_lines.append(
            StyledLine(
                f"导入时间：{time_text(item.get('installed_at_utc'))} · 文件：{item.get('source_name') or '（无文件名）'}",
                size=12,
                muted=True,
            )
        )
        sig_status = item.get("signature_status", "unsigned")
        meta_lines.append(
            StyledLine(
                f"内容 sha256 {short_sha(item.get('content_sha256'))} · 签名：{REGISTRY_SIGNATURE_TEXT.get(sig_status, sig_status)}",
                size=12,
                muted=True,
            )
        )
        if item.get("families"):
            meta_lines.append(StyledLine(family_line(item["families"]), size=12, muted=True))
    key = item["version_key"]
    return VersionItemModel(
        version_key=key,
        title_line=title_line,
        meta_lines=tuple(meta_lines),
        is_bundled=is_bundled,
        is_active=is_active,
        removable=removable,
        selected_for_delete=key in selected_keys,
        show_select_button=bool(not is_active and not batch_mode and not working),
        show_delete_button=bool(removable and not batch_mode and not working),
        show_batch_toggle=bool(removable and batch_mode and not working),
        non_deletable_note="内建核心库不可删除" if is_bundled else None,
    )


def build_versions_page_model(
    data: Mapping[str, Any],
    *,
    sort_mode: str,
    descending: bool,
    batch_mode: bool,
    selected_keys: set[str],
    pending: bool,
    restart_note: str | None,
    can_restart: bool,
    working: bool = False,
) -> LibraryVersionsPageModel:
    mode = sort_mode if sort_mode in rules.VERSION_SORT_MODES else "import_time"
    raw_versions = list(data.get("versions") or ())
    deletable_keys = {item["version_key"] for item in raw_versions if item.get("removable", not item.get("is_bundled"))}
    inactive_deletable = {
        item["version_key"]
        for item in raw_versions
        if item.get("removable", not item.get("is_bundled")) and not item.get("is_active")
    }
    valid_selected = selected_keys & deletable_keys
    if mode == "version_grouped":
        grouped = rules.group_library_versions(raw_versions, descending=descending)
        groups = tuple(
            VersionGroupModel(
                heading=f"版本 {group_ver}（共 {len(members)} 份）",
                items=tuple(
                    _version_item_model(item, batch_mode=batch_mode, selected_keys=valid_selected, working=working)
                    for item in members
                ),
            )
            for group_ver, members in grouped
        )
    else:
        ordered = rules.sort_library_versions(raw_versions, mode=mode, descending=descending)
        groups = (
            VersionGroupModel(
                heading=None,
                items=tuple(
                    _version_item_model(item, batch_mode=batch_mode, selected_keys=valid_selected, working=working)
                    for item in ordered
                ),
            ),
        )
    is_core = bool(data.get("is_core"))
    on_bundled = is_core and data.get("active_kind") == "bundled"
    if mode == "import_time":
        direction_label = "最新导入优先 ↓" if descending else "最早导入优先 ↑"
    elif mode == "version":
        direction_label = "版本号降序 ↓" if descending else "版本号升序 ↑"
    else:
        direction_label = "新版本与新导入优先 ↓" if descending else "旧版本与早导入优先 ↑"
    restart_notice = build_restart_notice_model(restart_note, can_restart=can_restart) if (pending and not working) else None
    imported_count = sum(1 for item in raw_versions if not item.get("is_bundled"))
    subtitle = (
        f"{data['library_id']} · 当前版本 {data['active_version']} · 已导入 {imported_count} 个版本"
        + ("（另含不可删除的内建核心库）" if is_core else "")
    )
    footer_note = (
        "所有库默认选中最晚导入的版本；应用更新时核心库自动选择版本号最新的版本，所有已导入版本均保留直到手动删除。"
        if is_core
        else "导入新版本时默认选中最晚导入的版本；删除非当前版本会立即释放空间，切换或删除当前版本在重启后生效。"
    )
    return LibraryVersionsPageModel(
        library_id=data["library_id"],
        title=f"{data['title']} · 版本管理",
        subtitle=subtitle,
        is_core=is_core,
        restart_notice=restart_notice,
        show_quick_bundled=is_core,
        quick_bundled_label="快速选择内建核心库" if not on_bundled else "当前已使用内建核心库",
        quick_bundled_enabled=bool(is_core and not on_bundled and not working),
        sort_mode=mode,
        descending=bool(descending),
        sort_direction_label=direction_label,
        batch_mode=bool(batch_mode and bool(deletable_keys)),
        has_deletable=bool(deletable_keys),
        has_inactive_deletable=bool(inactive_deletable),
        selected_count=len(valid_selected),
        groups=groups,
        footer_note=footer_note,
    )


def replaceable_ids(check: Any, differences: Mapping[str, Any]) -> tuple[str, ...]:
    """Conflicting ids the pack declares in overrides (section 6.3 b); core packs never need it."""
    if check.replaces_core:
        return ()
    overrides = set(differences.get("overrides", ()))
    return tuple(cid for cid in check.conflicting_ids if cid in overrides)


def _route_lines(check: Any) -> tuple[StyledLine, ...]:
    if not check.route_count and not check.route_errors:
        return ()
    outside = (
        len(check.route_external_required)
        + len(check.route_external_optional)
        + len(check.route_external_undeclared)
    )
    rows: list[StyledLine] = [StyledLine(f"本库路线 {check.route_count} 条", size=14)]
    for route_id, count in check.route_entry_counts[:LISTED]:
        rows.append(StyledLine(f"路线 {route_id}：{count} 个条目", size=12, muted=True))
    if outside:
        rows.append(
            StyledLine(
                f"路线引用本库以外的身份 {outside} 项（必需 {len(check.route_external_required)} · "
                f"可选 {len(check.route_external_optional)} · 未声明 {len(check.route_external_undeclared)}）",
                size=14,
            )
        )
    for route_id, reason in check.route_errors[:LISTED]:
        rows.append(StyledLine(f"路线规格有误（将被忽略）：{route_id} · {reason}", size=12, muted=True))
    return tuple(rows)


def _refusal_block(check: Any, signature: Any, differences: Mapping[str, Any]) -> RefusalBlockModel | None:
    package_errors = differences.get("revision_errors", ())
    sentences: list[str] = []
    details: list[StyledLine] = []
    if check.bundled_error:
        sentences.append(check.bundled_error + "。")
    if check.same_version_error:
        sentences.append(check.same_version_error + "。")
    if signature.refused:
        sentences.append(signature.refusal_reason() + "。请向库作者重新获取文件。")
        details.append(StyledLine("签名状态：" + signature.status_text(), size=12, muted=False))
    if package_errors:
        sentences.append(
            f"包错误：{len(package_errors)} 项与已安装内容同 ID、同修订号但内容不同，不能安装。"
            "请向库作者索取修订号已更新的版本。"
        )
        details.extend(
            StyledLine("包错误：" + content_id + "（同修订号但内容不同）", size=12, muted=True)
            for content_id in package_errors[:LISTED]
        )
    if check.merge_errors:
        sentences.append("与已安装的内容库合并时出错，不能安装：" + "；".join(check.merge_errors) + "。")
    if not sentences:
        return None
    return RefusalBlockModel(heading="不能安装", sentences=tuple(sentences), details=tuple(details))


def _difference_sections(check: Any, differences: Mapping[str, Any]) -> tuple[PrecheckDiffSectionModel, ...]:
    sections: list[PrecheckDiffSectionModel] = []
    overrides = set(differences.get("overrides", ()))
    if check.conflicting_ids:
        lines: list[StyledLine] = []
        for content_id in check.conflicting_ids[:LISTED]:
            note = (
                "本库声明替代；核心库与已安装库优先，未确认前仍以已安装版本为准"
                if content_id in overrides
                else "保留已安装库的版本"
            )
            lines.append(StyledLine(f"冲突：{content_id}（{note}）", size=12, muted=True))
        if len(check.conflicting_ids) > LISTED:
            lines.append(StyledLine(f"另有 {len(check.conflicting_ids) - LISTED} 项冲突未列出", size=12, muted=True))
        sections.append(PrecheckDiffSectionModel(heading="同 ID 冲突", lines=tuple(lines)))
    misc_lines: list[StyledLine] = [
        StyledLine("包错误：" + content_id + "（同修订号但内容不同）", size=12, muted=True)
        for content_id in differences.get("revision_errors", ())[:LISTED]
    ]
    misc_lines.extend(
        StyledLine("依赖的库未安装：" + library_id, size=12, muted=True) for library_id in check.missing_libraries
    )
    if misc_lines:
        sections.append(PrecheckDiffSectionModel(heading=None, lines=tuple(misc_lines)))
    upgrade = differences.get("upgrade")
    if upgrade is not None:
        up_lines: list[StyledLine] = [StyledLine(line, size=13) for line in upgrade.lines()]
        up_lines.extend(
            StyledLine("内容有变化的已学项：" + content_id, size=12, muted=True)
            for content_id in upgrade.fingerprint_changed_learned[:LISTED]
        )
        up_lines.extend(
            StyledLine("将变为孤儿的已学项：" + content_id, size=12, muted=True)
            for content_id in upgrade.removed_learned[:LISTED]
        )
        for content_id, replaced_by in upgrade.retired_learned[:LISTED]:
            target = f"，由 {replaced_by} 取代" if replaced_by else ""
            up_lines.append(StyledLine(f"不再提供的已学项：{content_id}{target}", size=12, muted=True))
        up_lines.extend(
            StyledLine(f"别名：{old} → {new}", size=12, muted=True) for old, new in upgrade.aliases[:LISTED]
        )
        sections.append(
            PrecheckDiffSectionModel(
                heading=f"升级差异（相对已安装版本 {upgrade.previous_version}）",
                lines=tuple(up_lines),
                note="已学项沿用保存的教案快照、草稿与到期；只有未开始的项按新版本入学。",
            )
        )
    elif overrides:
        sections.append(
            PrecheckDiffSectionModel(
                heading=None,
                lines=(
                    StyledLine(
                        f"本库声明替代其他库同 ID 内容 {len(overrides)} 项；核心库优先，未确认前不生效。",
                        size=13,
                    ),
                ),
            )
        )
    return tuple(sections)


def build_precheck_page_model(
    manifest: Mapping[str, Any],
    check: Any,
    *,
    source_name: str | None,
    source_sha256: str | None,
    signature: Any,
    differences: Mapping[str, Any],
    can_trust: bool,
) -> PrecheckPageModel:
    refusal = _refusal_block(check, signature, differences)
    replaces = f"（替换已安装的 {check.replaces_version}）" if check.replaces_version and not refusal else ""
    identity = PrecheckIdentityModel(
        title=manifest["title"],
        subtitle=f"{manifest['library_id']} · 版本 {manifest['library_version']}{replaces}",
        file_name_line=f"文件名：{source_name or NO_NAME}",
    )
    if refusal is not None:
        return PrecheckPageModel(identity=identity, refusal=refusal)
    blocking = check.blocking_reasons()
    replaceable = replaceable_ids(check, differences)
    duplicate_warning = getattr(check, "duplicate_warning", None)
    older_core_note = getattr(check, "older_core_note", None)
    notes: list[str] = [
        "安装后重启应用生效；重启前仍按当前内容出题。进度记录不会改动。",
        "导入后默认选中本次导入的版本，原有已导入版本均保留，可在版本管理中切换或删除。",
    ]
    if differences.get("stays_disabled"):
        notes.append("这个内容库目前已停用：更新后仍保持停用，需要时请在内容库页重新启用。")
    if check.replaces_core:
        notes.append("这是核心库文件：导入后默认切换为本次导入版本，原有版本与内建核心库均保留，可随时一键切回内建核心库。")
    if older_core_note:
        notes.append(older_core_note)
    origin_lines: list[StyledLine] = [
        StyledLine(f"导入时间：{time_text(differences.get('checked_at'))}（检查时间；安装时另行记录）", size=13),
        StyledLine(f"文件 sha256：{short_sha(source_sha256)}（前 12 位）", size=13),
    ]
    for line in signature.lines():
        origin_lines.append(StyledLine(line, size=12, muted=signature.status == "valid"))
    origin_block = PrecheckOriginBlockModel(
        heading="来源",
        lines=tuple(origin_lines),
        show_trust_button=bool(signature.trust is not None and signature.trust.can_confirm and can_trust),
    )
    if blocking:
        install_label = "仍然安装（相关项标为依赖缺失、不可加入）"
    elif duplicate_warning:
        install_label = "确认重复导入"
    else:
        install_label = "安装"
    return PrecheckPageModel(
        identity=identity,
        refusal=None,
        summary_family_line=family_line(rules.count_families(manifest["provides"]["items"]))
        + f" · 新增内容 {check.new_item_count} 项",
        signature_status_line="签名状态：" + signature.status_text(),
        blocking_line=("默认不安装：" + "；".join(blocking)) if blocking else None,
        install_label=install_label,
        install_primary=not bool(blocking) and not bool(duplicate_warning),
        install_multiline=bool(blocking) or bool(duplicate_warning),
        install_accept_missing=bool(blocking),
        override_button_label=(
            f"安装并接受本库声明的替代（{len(replaceable)} 项，以本库版本为准）"
            if (replaceable and not blocking)
            else None
        ),
        notes=tuple(notes),
        precheck_counts=(
            f"与其他已安装库相同的内容 {len(check.same_fingerprint_ids)} 项",
            f"同 ID 但内容不同（冲突） {len(check.conflicting_ids)} 项 · 默认保留已安装库的版本",
            f"未满足的必需引用 {len(check.missing_required_references)} 项",
            f"可选引用缺失 {len(check.missing_optional_references)} 项",
            f"将被本库标为不再提供的已学项 {len(check.retired_learned_ids)} 项",
        ),
        route_lines=_route_lines(check),
        missing_required_lines=tuple("缺少：" + cid for cid in check.missing_required_references[:10]),
        warning_lines=tuple("提示：" + warning for warning in check.warnings),
        origin_block=origin_block,
        difference_sections=_difference_sections(check, differences),
        duplicate_warning=duplicate_warning,
        requires_duplicate_confirmation=bool(duplicate_warning),
        older_core_note=older_core_note,
    )


def format_library_file_error(
    error: Any,
    *,
    sentence: str | None,
    is_version_refusal: bool,
    file_name: str | None = None,
    prefix: str = "无法读取内容库：",
) -> str:
    if sentence is not None and is_version_refusal:
        return with_name(file_name, sentence)
    if file_name:
        return f"{file_name}：" + (sentence or prefix + message_text(error))
    return prefix + (sentence or message_text(error))
