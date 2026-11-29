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
    LISTED,
    PENDING_NOTE,
    REGISTRY_SIGNATURE_TEXT,
    RESTART_HOW,
    RESTART_NOW,
    RESTART_NOW_HINT,
    SOURCE_WARNINGS,
    LibrariesPageModel,
    LibraryRowModel,
    PrecheckDiffSectionModel,
    PrecheckIdentityModel,
    PrecheckOriginBlockModel,
    PrecheckPageModel,
    RefusalBlockModel,
    RestartNoticeModel,
    StatusBlockModel,
    StyledLine,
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
    replaced_note = BUNDLED_REPLACED_NOTE.format(**replaced) if replaced else None
    has_imported = any(row["source_kind"] == "file" for row in rows)
    row_models: list[LibraryRowModel] = []
    for index, row in enumerate(rows):
        ignored_reasons = tuple(
            f"已忽略：{route_id} · {reason}" for route_id, reason in row.get("routes_ignored_reasons", ())[:LISTED]
        )
        stats_line = f"已学 {row['learned']} 项 · 暂不可用的已学项 {row['orphaned']} 项" + (
            f" · {row['status_text']}" if row.get("status_text") else ""
        )
        core_note = (
            "核心库始终启用" + ("，不可移除" if not row["removable"] else "")
            if row["is_core"]
            else None
        )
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
        footer_note="库文件只含数据，不含代码；安装与移除在重启后生效，"
        + LIBRARY_CHANGE_NOTE
        + "。已学内容的记录、到期与草稿不随库变化。",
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
    notes: list[str] = ["安装后重启应用生效；重启前仍按当前内容出题。进度记录不会改动。"]
    if differences.get("stays_disabled"):
        notes.append("这个内容库目前已停用：更新后仍保持停用，需要时请在内容库页重新启用。")
    if check.replaces_core:
        notes.append("这是核心库文件：安装后其教学数据与词典将替换内置内容；移除即恢复内置库。")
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
    return PrecheckPageModel(
        identity=identity,
        refusal=None,
        summary_family_line=family_line(rules.count_families(manifest["provides"]["items"]))
        + f" · 新增内容 {check.new_item_count} 项",
        signature_status_line="签名状态：" + signature.status_text(),
        blocking_line=("默认不安装：" + "；".join(blocking)) if blocking else None,
        install_label="仍然安装（相关项标为依赖缺失、不可加入）" if blocking else "安装",
        install_primary=not bool(blocking),
        install_multiline=bool(blocking),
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
