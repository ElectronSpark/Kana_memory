"""Pure presentation builders for study path browse, detail, reference & notes views."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..content_availability import LIBRARY_DISABLED_TEXT
from ..study_path_display import SECTION_STATES, path_display_snapshot
from ..study_routes import CORE_ROUTE_ID, CORE_ROUTE_TITLE
from .model import (
    NextControlsModel,
    NotesLinkModel,
    OtherRouteNextModel,
    ReferencePageModel,
    RouteListModel,
    RouteRowModel,
    SectionEntryRowModel,
    SectionPageModel,
    SectionRowModel,
    StageRowModel,
    UnitRowModel,
)

# One wording per library state (content_availability); the
# registry's exact state (missing/damaged) is not part of the route row.
ROUTE_REFUSED_TEXT = "路线被拒（前缀不符）"
ROUTE_STATUS = {
    "library_unavailable": LIBRARY_DISABLED_TEXT,
    "refused": ROUTE_REFUSED_TEXT,
    "invalid": "路线规格无效，已跳过",
}
ROUTE_CREATED_NOTICE = "已创建路线，同一进度，不同路线"
ROUTE_DELETED_NOTICE = "已删除路线，学习进度保留"
ROUTE_DELETE_HINT = "只删路线，不删进度：已学内容、复习安排与其他路线都保留。"
RECOMPUTE_QUEUE_TEXT = "重新计算今日队列"
RECOMPUTED_NOTICE = "已按当前进度重新计算；原题、草稿和复习时间不变。"

NOTES_LINKS: tuple[NotesLinkModel, ...] = (
    NotesLinkModel(
        "GENKI：词汇与语法并进",
        "https://genki3.japantimes.co.jp/en/intro/index.html",
        "23课、约1700基本词汇的初级教材实例，不是考试门槛。",
    ),
    NotesLinkModel(
        "Marugoto：课程阶段",
        "https://marugoto.jpf.go.jp/en/about/",
        "国际交流基金的课程系列与阶段介绍。",
    ),
    NotesLinkModel(
        "Irodori：生活场景与小课",
        "https://www.irodori.jpf.go.jp/en/about.html",
        "按生活场景和交际目标组织课程的官方示例。",
    ),
    NotesLinkModel(
        "JLPT：各级能力要求",
        "https://www.jlpt.jp/e/about/levelsummary.html",
        "N5 至 N1 的阅读与听力能力描述。",
    ),
)


def progress_text(progress: Mapping[str, Any], *, sections: bool = True) -> str:
    unit = "节" if sections else "项"
    total = int(progress.get("total", 0))
    added = int(progress.get("added", 0))
    completed = int(progress.get("completed", 0))
    partial = int(progress.get("partial", 0)) if sections else 0
    result = f"初学完成 {completed}/{total} {unit} · 未加入 {max(0, total - added - partial)} {unit}"
    return result + (f" · 部分加入 {partial} {unit}" if partial else "")


def compact_progress_text(progress: Mapping[str, Any], *, sections: bool = True) -> str:
    unit = "节" if sections else "项"
    total = int(progress.get("total", 0))
    added = int(progress.get("added", 0))
    completed = int(progress.get("completed", 0))
    partial = int(progress.get("partial", 0)) if sections else 0
    result = f"完{completed}/{total}{unit} · 未加{max(0, total - added - partial)}"
    return result + (f" · 部分{partial}" if partial else "")


def feedback_fragment(kind: str, value: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "snapshot_scope": "displayed_hierarchy_level",
        "path_snapshot": path_display_snapshot(value, kind),
    }


def section_caption(section: Mapping[str, Any]) -> str:
    status = SECTION_STATES.get(section.get("state"), "未加入")
    progress = compact_progress_text(section.get("progress", {}), sections=False)
    entries = section.get("entries") or ()
    refs = [e for e in entries if e.get("kind") == "reference"]
    if refs and len(refs) == len(entries):
        status = "已读" if section.get("state") == "completed" else "参考"
        progress = progress.replace("完", "已读", 1)
    elif refs:
        read = sum(e.get("state") == "completed" for e in refs)
        practiced = sum(e.get("kind") != "reference" and e.get("state") == "completed" for e in entries)
        pending = sum(e.get("state") == "new" for e in entries)
        progress = (f"已读 {read}/{len(refs)} · 练习完成 {practiced}/{len(entries) - len(refs)}"
                    f" · 未加{pending}")
    prefix = "【拓展】" if section.get("optional") else ""
    return f"{prefix}{section['title']}  {status} · {progress}"


def build_next_controls_model(
    overview: Mapping[str, Any],
    *,
    can_continue: bool,
    route_title_text: str,
    compact: bool,
    offered_next: Mapping[str, Any] | None,
    offered_others: Sequence[Mapping[str, Any]],
) -> NextControlsModel:
    if offered_next:
        location = None
        if not compact:
            joined = " · ".join(str(offered_next.get(key, "")) for key in ("stage_title", "unit_title") if offered_next.get(key))
            location = joined or None
        return NextControlsModel(
            can_continue=can_continue,
            next_section_id=offered_next["id"],
            next_section_title=offered_next["title"],
            next_section_location=location,
            next_section_snapshot=feedback_fragment("study_path_section", offered_next),
            all_added_message=None,
            others=(),
        )
    titles = [row["title"] + " · " + row["next_section"]["title"] for row in offered_others]
    counts = Counter(titles)
    labels = []
    for row, title in zip(offered_others, titles):
        if counts[title] > 1:
            section = row["next_section"]
            context = [str(section.get(k) or "").strip() for k in ("stage_title", "unit_title")]
            title = " · ".join([title, *(value for value in context if value)])
        labels.append(title)
    repeated = Counter(labels)
    other_models = tuple(
        OtherRouteNextModel(
            route_id=row["route_id"],
            section_id=row["next_section"]["id"],
            label=(f"{index + 1}. {label}" if len(labels) <= 3 and repeated[label] > 1 else label),
        )
        for index, (row, label) in enumerate(zip(offered_others, labels))
    )
    return NextControlsModel(
        can_continue=can_continue,
        next_section_id=None,
        next_section_title=None,
        next_section_location=None,
        next_section_snapshot=None,
        all_added_message=(
            f"{route_title_text}在当前复习范围内暂无可加入的小节。"
            if overview.get("next_section")
            else route_title_text + "小节都已加入，可继续复习或选择拓展内容。"
        ),
        others=other_models,
    )


def build_route_list_model(
    rows: Sequence[Mapping[str, Any]],
    shown: str | None,
    libraries: Mapping[str, str],
) -> RouteListModel:
    if len(rows) < 2:
        return RouteListModel(rows=())
    built: list[RouteRowModel] = []
    for row in rows:
        rid = row["route_id"]
        heading = row["title"] + (" · 当前" if row["active"] else "") + ("（正在查看）" if rid == shown else "")
        lines = [heading, "来源：" + libraries.get(row["library_id"], row["library_id"])]
        if row["progress"] is not None:
            summary = row["progress"]
            lines.append(
                progress_text(
                    {
                        "total": summary["required_total_sections"],
                        "added": summary["required_added_sections"],
                        "completed": summary["required_completed_sections"],
                        "partial": summary["required_partial_sections"],
                    }
                )
            )
        if not row["available"]:
            lines.append(ROUTE_STATUS.get(row["status"], "暂不可用"))
        elif not row["enabled"]:
            lines.append("已停用")
        built.append(
            RouteRowModel(
                route_id=rid,
                body_text="\n".join(lines),
                available=bool(row["available"]),
                can_view=bool(row["available"] and rid != shown),
                can_activate=bool(row["available"] and not row["active"] and row["enabled"]),
                show_enable_switch=bool(row["available"] and rid != CORE_ROUTE_ID),
                enabled=bool(row["enabled"]),
                is_local=row["source"] == "local",
                feedback_fragment={
                    "kind": "study_route",
                    "route_id": rid,
                    "status": row["status"],
                    "active": row["active"],
                    "enabled": row["enabled"],
                },
            )
        )
    return RouteListModel(rows=tuple(built))


def build_stage_rows(stages: Sequence[Mapping[str, Any]]) -> tuple[StageRowModel, ...]:
    return tuple(
        StageRowModel(
            stage_id=stage["id"],
            label=f"{stage['title']}  {compact_progress_text(stage.get('progress', {}))}",
            feedback_fragment=feedback_fragment("study_path_stage", stage),
        )
        for stage in stages
    )


def build_unit_rows(units: Sequence[Mapping[str, Any]]) -> tuple[UnitRowModel, ...]:
    return tuple(
        UnitRowModel(
            unit_id=unit["id"],
            label=f"{unit['title']}  {compact_progress_text(unit.get('progress', {}))}",
            feedback_fragment=feedback_fragment("study_path_unit", unit),
        )
        for unit in units
    )


def build_section_rows(sections: Sequence[Mapping[str, Any]]) -> tuple[SectionRowModel, ...]:
    return tuple(
        SectionRowModel(
            section_id=section["id"],
            label=section_caption(section),
            feedback_fragment=feedback_fragment("study_path_section", section),
        )
        for section in sections
    )


def build_section_page_model(
    identity: str,
    section: Mapping[str, Any],
    *,
    external_lines: Sequence[str],
    following_section_id: str | None,
) -> SectionPageModel:
    entries_raw = list(section.get("entries", []))
    references = [entry for entry in entries_raw if entry.get("kind") == "reference"]
    reference_only = bool(references) and len(references) == len(entries_raw)
    progress = progress_text(section.get("progress", {}), sections=False)
    if reference_only:
        progress = progress.replace("初学完成", "已读")
    elif references:
        practice = [entry for entry in entries_raw if entry.get("kind") != "reference"]
        read_count = sum(entry.get("state") == "completed" for entry in references)
        not_added = sum(entry.get("state") == "new" for entry in references)
        unread = len(references) - read_count - not_added
        practice_progress = progress_text({
            "total": len(practice),
            "added": sum(entry.get("state") != "new" for entry in practice),
            "completed": sum(entry.get("state") == "completed" for entry in practice),
        }, sections=False)
        progress = (
            f"参考已读 {read_count}/{len(references)} 项 · 已加入待读 {unread} 项 · 未加入 {not_added} 项\n"
            f"练习{practice_progress}"
        )
    entries: list[SectionEntryRowModel] = []
    for index, entry in enumerate(entries_raw):
        title = entry.get("title") or entry.get("label") or "学习内容"
        if entry.get("kind") == "reference":
            status = {"completed": "已读", "new": "未加入"}.get(entry.get("state"), "已加入待读")
            entries.append(
                SectionEntryRowModel(
                    kind="reference",
                    title=title,
                    status=status,
                    content_id=entry["content_id"],
                    text_role="ui",
                    index=index,
                    feedback_fragment=feedback_fragment("study_path_reference", entry),
                )
            )
        else:
            status = SECTION_STATES.get(entry.get("state"), "未加入")
            role = "study" if entry.get("kind") == "kana" or entry.get("family") == "word" else "ui"
            entries.append(
                SectionEntryRowModel(
                    kind="item",
                    title=title,
                    status=status,
                    content_id=entry.get("content_id"),
                    text_role=role,
                    index=index,
                    feedback_fragment=feedback_fragment("study_path_entry", entry),
                    entry_id=entry.get("id"),
                )
            )
    mark_read_label = None
    # Batch read targets only selected references, unless none is selected.
    selected = [e for e in references if e.get("state") != "new"]
    if any(e.get("state") != "completed" for e in (selected or references)):
        partial = bool(selected) and len(selected) < len(references)
        mark_read_label = "已读已加入的参考内容" if partial else "已读本节参考内容"
    return SectionPageModel(
        section_id=identity,
        title=section["title"],
        progress_line=progress,
        is_optional=bool(section.get("optional")),
        external_prerequisite_lines=tuple(external_lines),
        reference_only=reference_only,
        is_completed=section.get("state") == "completed",
        following_section_id=following_section_id,
        has_new_entries=bool(section.get("new_count", 0)),
        entries=tuple(entries),
        mark_read_label=mark_read_label,
    )


def build_reference_page_model(
    entry_id: str,
    entry: Mapping[str, Any],
    *,
    symbol: str,
    playable: bool,
    audio_label: str | None,
    audio_text: str | None,
    romaji: str | None,
    diagram: Any,
    notes: Sequence[str],
) -> ReferencePageModel:
    script = entry.get("script", "hiragana")
    return ReferencePageModel(
        entry_id=entry_id,
        script_label="平假名" if script == "hiragana" else "片假名",
        symbol=symbol,
        feedback_fragment=feedback_fragment("study_path_reference", entry),
        playable_audio_label=(audio_label or romaji or "读音示范") if playable else None,
        playable_audio_text=audio_text if playable else None,
        romaji=romaji or None,
        diagram=diagram,
        notes=tuple(notes),
    )


def route_display_title(
    route_id: str | None,
    *,
    is_core: bool,
    resolve_title: Callable[[str], str],
) -> str:
    return CORE_ROUTE_TITLE if is_core or not route_id else resolve_title(route_id)
