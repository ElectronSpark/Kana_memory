"""Display models and fixed wording of the add-content page 添加学习内容 (design 13 S2, C2).

Pure, immutable data: strings, numbers, node keys, tuples and the feedback
dicts the page hangs on its widgets (their shapes are a recorded contract).
No widgets, stores, services or callbacks. Every sentence is composed here or
by the service; the page only lays it out. What expanded, open or typed is
the page's own display state and comes in as an argument.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace

from ..grammar_taxonomy import build_grammar_taxonomy_tree, grammar_taxonomy_nodes
from ..study_lines import (
    ABILITY_SHORT,
    GRAMMAR,
    PROGRESS_LINE_TITLES,
    SUGGEST_MARK,
    WORD,
    LineProgress,
    Recommendation,
    RouteLines,
    counts_text,
    iter_node_entries,
    line_progress_compact,
    line_progress_for,
    line_progress_text,
    node_line_progress,
)
from ..study_path_display import SECTION_STATES, path_display_snapshot
from ..study_path_selection import NodeKey, NodeReviewStatus, NodeSelectionStatus

# Fixed wording of the page.
PAGE_TITLE = "学习路线"
NODE_DETAIL = "详情"
ADD_COLUMN_LABEL = "选课"
REVIEW_COLUMN_LABEL = "复习"
REVIEW_COLUMN_HINT = "选课要保存。取消复习勾选会立即暂停，保留进度。"
REVIEW_SAVE_FAILED = "未能保存复习设置，请重试。"
REVIEW_REFRESH_FAILED = "复习设置已保存。练习安排未能刷新，请重新打开学习页。"
SUBMIT = "加入并继续"
SUBMIT_REMOVE = "查看并确认移出（{count} 项）"
SUBMIT_BOTH = "查看并确认加入和移出"
CLEAR = "清空选择"
SHORTCUT = "按顺序选多节"
ADD_PREVIEWED = "加入勾选"
SECTION_COUNT_PLACEHOLDER = "小节数量"
SAVE_ROUTE = "保存为路线"
ROUTE_SAVE_NOTE = "把本次选择保存为个人路线，所需前置自动放进“前置”阶段。只保存路线，不加入学习。"
ROUTE_TITLE_PLACEHOLDER = "路线标题"
CREATE_ROUTE = "创建路线"
CANCEL = "取消"
COUNT_INVALID = "请输入大于 0 的小节数量。"
SELECTION_SAVE_FAILED = "未能保存本次选择，请重试。"
SELECTION_REFRESH_FAILED = "学习计划已保存。练习页面未能刷新，请重新打开后继续。"
REMOVAL_SAVE_FAILED = "未能移出所选学习项，请重试。"
REMOVAL_CASCADE_LABEL = "同时移出依赖它们的下游已加入项（{count} 项）"
REMOVAL_HINT = "取消选课勾选会标记为待移出。确认移出后才会清除进度、作答与复习记录。"
REMOVAL_CONFIRM_TITLE = "确认移出学习项？"
REMOVAL_UNDO = "撤销待移出"
ROUTE_SAVE_FAILED = "未能保存路线，请重试。"
ROUTE_EMPTY = "请先选择要放进路线的学习项。"
UNTITLED = "学习内容"
OUTSIDE_ROUTE = "（路线外）"
PREVIEW_VISIBLE = 5   # section titles the shortcut preview names before "另有 N 节"
# The first part of the two-line design: the quick choices by line, each line's next section, the mark, the
# readiness line and the lessons it misses.
ADD_LINE = {"word": "只勾选词汇", "grammar": "只勾选语法"}   # beside 加入勾选: the next N sections of one line
# The preview's line per quick choice by line: what that button would tick for the same count.
LINE_PREVIEW = "{button}：{count} 节 · {titles}"
LINE_PREVIEW_MORE = " 等"   # after the titles when the button ticks more sections than it names
LINE_PREVIEW_NONE = "{button}：没有可加的小节"
LINE_PREVIEW_VISIBLE = 3
LINE_PREVIEW_JOINER = "、"
LINE_NEXT = "下一节{line}：{title}"
SUGGESTED = " · " + SUGGEST_MARK
SUGGEST_OTHER = SUGGEST_MARK + "：{title}"
MISSING = "还缺：{items}"
MISSING_ITEM = "{title}（{section}）"
MISSING_VISIBLE = 6   # missing lessons named before "等 N 项"
MISSING_MORE = " 等 {count} 项"
ADD_MISSING = "一并加入"
LINE_FILTER_ALL: str | None = None
LINE_FILTER_OPTIONS: tuple[tuple[str | None, str], ...] = (
    (None, "全部"),
    (GRAMMAR, PROGRESS_LINE_TITLES[GRAMMAR]),
    (WORD, PROGRESS_LINE_TITLES[WORD]),
)
PROGRESS_HEADING = "分类进度"
FILTER_EMPTY = "当前分类下暂无内容。"


@dataclass(frozen=True)
class RouteProgressModel:
    """Route-level progress broken down by study line (语法 and 词汇表达) plus active tree filter."""

    lines: tuple[LineProgress, ...] = ()
    active_filter: str | None = None

    @classmethod
    def of(cls, overview: Mapping, active_filter: str | None = None) -> RouteProgressModel:
        return cls(node_line_progress(overview), active_filter)

    @property
    def texts(self) -> tuple[str, ...]:
        return tuple(line_progress_text(item) for item in self.lines)

    @property
    def has_filter(self) -> bool:
        return len(self.lines) > 1 or self.active_filter is not None


@dataclass(frozen=True)
class RouteChoice:
    route_id: str
    caption: str   # 改看<route>


@dataclass(frozen=True)
class RouteSwitch:
    """The route line at the top of the page; only when the learner has other routes."""

    label: str                          # 路线：<route>（同一进度，不同路线）
    choices: tuple[RouteChoice, ...]    # the other enabled routes, in route order


def route_switch(current_title: str, others: Sequence[tuple[str, str]]) -> RouteSwitch:
    """``others``: (route_id, title) of the other enabled routes."""
    return RouteSwitch("路线：" + current_title + "（同一进度，不同路线）",
                       tuple(RouteChoice(rid, "改看" + title) for rid, title in others))


@dataclass(frozen=True)
class NodeModel:
    """One row of the selection tree: a stage, unit, section or entry."""

    key: NodeKey
    depth: int                      # 0 stage, 1 unit, 2 section, 3 entry
    title: str
    status: NodeSelectionStatus     # counts and the check state
    description: str
    snapshot: Mapping[str, object]  # the node's path_display_snapshot fields (read only), for its feedback fragment
    detail: tuple[str, str] | None = None   # an entry's detail page: ("kana" | "learning", content id)
    study_text: bool = False        # an entry title in Japanese study type (kana, reference, word)
    review_status: NodeReviewStatus | None = None
    base_description: str = ""
    line_breakdown: str = ""
    line_filter: str | None = None
    completed_count: int = 0

    @classmethod
    def of(
        cls,
        key: NodeKey,
        value: Mapping,
        depth: int,
        status: NodeSelectionStatus,
        review_status: NodeReviewStatus | None = None,
        *,
        line_filter: str | None = None,
        separate_ids: frozenset[str] = frozenset(),
    ) -> NodeModel:
        title = value.get("title") or value.get("label") or UNTITLED
        progress_node = ({"entries": [e for e in iter_node_entries(value) if e["id"] not in separate_ids]}
                         if separate_ids else value)
        detail, study_text = None, False
        if key[0] == "entry":
            detail = ("kana" if value.get("kind") in {"kana", "reference"} else "learning", value.get("content_id"))
            study_text = value.get("kind") in {"kana", "reference"} or value.get("family") == "word"
            completed_count = 1 if value.get("state") == "completed" else 0
        elif line_filter is not None:
            progress = line_progress_for(progress_node, line_filter)
            completed_count = progress.completed if progress is not None else 0
        else:
            completed_count = sum(1 for item in iter_node_entries(progress_node) if item.get("state") == "completed")
        base = node_description(key, value, status.counts())
        breakdown = node_line_breakdown(key, progress_node, line_filter=line_filter)
        description = _compose_node_description(key, base, status.removed_count, review_status, breakdown)
        # Not copied here: feedback() deep-copies it at every draw, so each fragment is still its own copy (as
        # before the move). The values stay the selection's overview copy's, unchanged after its refresh().
        return cls(key, depth, title, status, description,
                   path_display_snapshot(value, "study_path_" + key[0], copy=False), detail, study_text,
                   review_status, base, breakdown, line_filter, completed_count)

    def with_status(
        self,
        status: NodeSelectionStatus,
        review_status: NodeReviewStatus | None = None,
    ) -> NodeModel:
        """The same row after the selection or review state changed."""
        resolved_review = self.review_status if review_status is None else review_status
        base = (self.base_description or self.description) if self.key[0] == "entry" else group_description(status.counts())
        return replace(
            self,
            status=status,
            review_status=resolved_review,
            base_description=base,
            description=_compose_node_description(
                self.key, base, status.removed_count, resolved_review, self.line_breakdown
            ),
        )

    def _entry_compact_status(self) -> str:
        base = self.base_description or self.description
        if base.startswith("阅读参考 · "):
            short = base.removeprefix("阅读参考 · ")
        elif base == "初学完成":
            short = "已完成"
        else:
            short = base
        parts = ["选修", short] if self.status.optional else [short]
        if self.status.removed_count:
            parts.append("待移出")
        if self.review_status is not None and self.review_status.paused_count:
            parts.append("暂不复习")
        return "·".join(parts)

    def readable_status(self) -> str:
        if self.key[0] == "entry":
            return self._entry_compact_status().replace("·", "，")
        parts = [f"共 {self.status.total_count} 项，已加入 {self.status.added_count} 项"]
        if self.status.optional:
            parts.insert(0, "选修")
        if self.status.separate_count:
            note = f"另有 {self.status.separate_count} 项选修，展开后单独勾选"
            if not self.status.total_count:
                parts.clear()
                note = f"{self.status.separate_count} 项选修，展开后单独勾选"
            parts.append(note)
        if self.completed_count:
            parts.append(f"初学完成 {self.completed_count} 项")
        if self.status.selected_count:
            parts.append(f"待加入 {self.status.selected_count} 项")
        if self.status.removed_count:
            parts.append(f"待移出 {self.status.removed_count} 项")
        if self.review_status is not None and self.review_status.paused_count:
            parts.append(f"暂不复习 {self.review_status.paused_count} 项")
        return "，".join(parts)

    def accessibility_label(self, expanded: bool = False) -> str:
        if self.key[0] == "entry":
            return f"查看{self.title}，{self.readable_status()}"
        action = "已展开，点按收起" if expanded else "已收起，点按展开"
        return f"{self.title}，{action}，{self.readable_status()}"

    def compact_caption(self, expanded: bool = False, *, readable: bool = False) -> str:
        """Single-box compact row caption combining title and live progress/selection status."""
        if self.key[0] == "entry":
            return f"{self.title} · {self._entry_compact_status()}"
        arrow = "▾ " if expanded else "▸ "
        if readable:
            return f"{arrow}{self.title}\n{self.readable_status()}"
        added = self.status.added_count
        total = self.status.total_count
        if self.completed_count > 0:
            if self.completed_count >= added and added > 0:
                progress = f"完{self.completed_count}/{total}"
            else:
                progress = f"完{self.completed_count}·加{added}/{total}"
        else:
            progress = f"{added}/{total}"
        tag = "选修 · " if self.status.optional else ""
        parts = [f"{arrow}{tag}{self.title}  {progress}"]
        if self.status.separate_count:
            if not total:
                parts = [f"{arrow}{self.title}"]
            parts.append(f"另选{self.status.separate_count}项" if total else "展开单独勾选")
        if self.status.selected_count:
            parts.append(f"+选{self.status.selected_count}")
        if self.status.removed_count:
            parts.append(f"-移{self.status.removed_count}")
        if self.review_status is not None and self.review_status.paused_count:
            parts.append(f"停复{self.review_status.paused_count}")
        return " · ".join(parts)

    @property
    def state(self) -> str:
        return self.status.state

    @property
    def enabled(self) -> bool:
        """Whether the box can be ticked: any entry exists under this node."""
        return self.status.enabled

    def counts(self) -> dict[str, int]:
        return self.status.counts()

    def feedback(self, expanded: bool) -> dict:
        """The row's feedback fragment (kind study_path_selection_node)."""
        # A copy: the fragment hangs on a widget and must not share a dict with this model.
        fragment = {"kind": "study_path_selection_node", "node_key": list(self.key),
                    "path_snapshot": deepcopy(self.snapshot),
                    "selection_state": self.state, "counts": self.counts(), "expanded": expanded}
        if self.review_status is not None:
            fragment["review_state"] = self.review_status.state if self.review_status.enabled else "empty"
            fragment["review_counts"] = self.review_status.counts()
        return fragment


def _compose_node_description(
    key: NodeKey,
    base: str,
    removed_count: int,
    review_status: NodeReviewStatus | None,
    line_breakdown: str = "",
) -> str:
    text = with_review_description(key, _with_entry_removal_mark(key, base, removed_count), review_status)
    return f"{text}\n{line_breakdown}" if line_breakdown else text


def node_line_breakdown(key: NodeKey, value: Mapping, *, line_filter: str | None = None) -> str:
    """Compact per-line completion breakdown under stage/unit rows (or filtered stage/unit/section rows)."""
    kind = key[0]
    if kind == "entry":
        return ""
    if line_filter is not None:
        progress = line_progress_for(value, line_filter)
        if progress is None:
            return ""
        return line_progress_compact(progress, include_added=False)
    if kind not in {"stage", "unit"}:
        return ""
    items = node_line_progress(value)
    if not items:
        return ""
    return "\n".join(line_progress_compact(item, include_added=True) for item in items)


def _with_entry_removal_mark(key: NodeKey, base: str, removed_count: int) -> str:
    if key[0] == "entry" and removed_count:
        return base + " · 待移出"
    return base


def with_review_description(key: NodeKey, base: str, review_status: NodeReviewStatus | None) -> str:
    """Append a concise paused-review indicator only when at least one item under the node is paused."""
    if review_status is None or not review_status.paused_count:
        return base
    if key[0] == "entry" or review_status.reviewed_count == 0:
        return base + " · 暂不复习"
    return base + f" · 暂不复习 {review_status.paused_count} 项"


def node_description(key: NodeKey, value: Mapping, counts: Mapping[str, int]) -> str:
    if key[0] == "entry":
        state = value.get("state", "new")
        if value.get("kind") == "reference":
            return "阅读参考 · " + ("已读" if state == "completed" else "未加入" if state == "new" else "已加入")
        return SECTION_STATES.get(state, "未加入")
    return group_description(counts)


def group_description(counts: Mapping[str, int]) -> str:
    if counts.get("separate_count") and not counts["total_count"]:
        return f"{counts['separate_count']} 项选修，展开后单独勾选"
    result = f"已加入 {counts['added_count']}/{counts['total_count']} 项"
    if counts.get("separate_count"):
        result += f" · 另有 {counts['separate_count']} 项选修，展开后单独勾选"
    if counts["new_count"]:
        result += f" · 可选 {counts['new_count']} 项"
    if counts["selected_count"]:
        result += f"\n本次已选 {counts['selected_count']} 项"
    if counts.get("removed_count"):
        result += f"\n本次待移出 {counts['removed_count']} 项"
    return result


def tree_nodes(overview: Mapping, *, expanded=None) -> Iterator[tuple[NodeKey, Mapping, int]]:
    """Rows in tree order; with expanded keys, skip the children of closed branches."""
    for stage in overview["stages"]:
        stage_key = ("stage", stage["id"])
        yield stage_key, stage, 0
        if expanded is not None and stage_key not in expanded:
            continue
        for unit in stage["units"]:
            unit_key = ("unit", unit["id"])
            yield unit_key, unit, 1
            if expanded is not None and unit_key not in expanded:
                continue
            for section in unit["sections"]:
                section_key = ("section", section["id"])
                yield section_key, section, 2
                if expanded is not None and section_key not in expanded:
                    continue
                for entry in section["entries"]:
                    yield ("entry", entry["id"]), entry, 3


def _windowed_route(stages, expanded, limits, page_size):
    """Slice sibling lists before walking the visible tree, preserving deep links."""
    levels = (("stage", "units"), ("unit", "sections"), ("section", "entries"), ("entry", None))
    open_ids = {}
    for kind, identity in expanded:
        open_ids.setdefault(kind, set()).add(identity)

    def visit(children, parent, depth):
        kind, field = levels[depth]
        count = len(children)
        end = count
        if parent is not None and count > page_size:
            end = min(count, max(0, limits.get(parent, page_size)))
            if kind in open_ids:
                # A restored expansion below the fold must remain reachable.
                for pos in range(count - 1, end - 1, -1):
                    if children[pos]["id"] in open_ids[kind]:
                        end = pos + 1
                        break
            if end < count:
                limits[parent] = end
        for index in range(end):
            value = children[index]
            key = (kind, value["id"])
            yield key, value, depth
            if field and key in expanded:
                yield from visit(value[field], key, depth + 1)
        if end < count:
            yield parent, end, count, depth

    yield from visit(stages, None, 0)


def visible_rows(
    selection,
    expanded,
    review=None,
    *,
    line_filter: str | None = None,
    window=None,
    previous=None,
) -> tuple:
    """The rows whose ancestors are all expanded, in tree order (``selection``: a StudyPathSelection)."""
    rows = []
    if line_filter == GRAMMAR:
        taxonomy = getattr(selection, "grammar_taxonomy", None)
        if taxonomy is None:
            taxonomy = build_grammar_taxonomy_tree(selection.overview)
        source = grammar_taxonomy_nodes(taxonomy, expanded=expanded)
    else:
        source = tree_nodes(selection.overview, expanded=expanded)
    source = (row for row in source if line_filter is None or selection.has_line(row[0], line_filter))
    if window is not None and window[1] > 0 and line_filter is None and expanded is not None:
        source = _windowed_route(selection.overview["stages"], expanded, *window)
    elif window is not None:
        limits, page_size = window
        source = window_items(list(source), expanded=expanded, limits=limits, page_size=page_size,
                              outline=lambda row: (row[0], row[2]))
    for row in source:
        if len(row) == 4:  # The more-control marker emitted by window_items.
            rows.append(row)
            continue
        key, value, depth = row
        review_status = None if review is None else review.node_status(key, line_filter=line_filter)
        status = selection.node_status(key, line_filter=line_filter)
        old = previous.get(key) if previous else None
        if old is not None and old.status == status and old.review_status == review_status:
            rows.append(old)
            continue
        rows.append(
            NodeModel.of(
                key,
                value,
                depth,
                status,
                review_status,
                line_filter=line_filter,
                separate_ids=selection.separate_choices(key) if status.separate_count else frozenset(),
            )
        )
    return tuple(rows)


def window_items(rows, *, expanded, limits, page_size, outline):
    """Limit the direct children of large parents, retaining pre-expanded deep links."""
    if not rows or page_size <= 0:
        return list(rows)
    outlines = [outline(row) for row in rows]
    stack = []
    parent_of = []
    direct_children = {}
    for index, (key, depth) in enumerate(outlines):
        del stack[depth:]
        parent = stack[-1] if stack else None
        parent_of.append(parent)
        if parent is not None:
            direct_children.setdefault(parent, []).append(index)
        stack.append(key)

    active_limits = {}
    for parent, indices in direct_children.items():
        if len(indices) <= page_size:
            continue
        limit = limits.get(parent, page_size)
        for position, index in enumerate(indices, start=1):
            if outlines[index][0] in expanded:
                limit = max(limit, position)
        if limit < len(indices):
            limits[parent] = limit
            active_limits[parent] = limit
    if not active_limits:
        return list(rows)

    items, seen_count, emitted_more = [], {}, set()
    skip_depth = None
    for index, row in enumerate(rows):
        _, depth = outlines[index]
        if skip_depth is not None and depth > skip_depth:
            continue
        skip_depth = None
        parent = parent_of[index]
        if parent in active_limits:
            count = seen_count.get(parent, 0) + 1
            seen_count[parent] = count
            limit = active_limits[parent]
            if count > limit:
                if parent not in emitted_more:
                    emitted_more.add(parent)
                    items.append((parent, limit, len(direct_children[parent]), depth))
                skip_depth = depth
                continue
        items.append(row)
    return items


def selection_feedback(plan: Mapping) -> dict:
    """The selection tree's fragment for a plan (the page adds its display fields)."""
    return {"kind": "study_path_selection", "version": 1, "valid": True,
            "snapshot_scope": "selection_and_visible_nodes",
            "selected_entry_ids": list(plan["selected_entry_ids"]),
            "prerequisite_entry_ids": list(plan["prerequisite_entry_ids"]),
            "selected_count": plan["selected_count"], "prerequisite_count": plan["prerequisite_count"],
            "total_count": plan["total_count"], "section_count": plan["section_count"]}


@dataclass(frozen=True)
class LessonGapRow:
    text: str
    entry_id: str
    content_id: str | None
    detail_caption: str
    actions: tuple[tuple[tuple[str, ...], str], ...]


@dataclass(frozen=True)
class LineRow:
    """One line's next section on the add page (the first part of the two-line design).

    ``text``: 下一节词汇：<title>, with · 建议先加 when it is the suggestion;
    ``readiness``: estimated count after learning the planned background, "" without a table;
    ``missing``: 还缺：<lesson>（<section>）、…, "" while the section is ready;
    ``missing_ids``: the entries 一并加入 ticks.
    """

    line: str
    section_id: str
    text: str
    suggested: bool = False
    readiness: str = ""
    missing: str = ""
    missing_ids: tuple[str, ...] = ()
    word_choices: tuple[tuple[str, str], ...] = ()
    word_details: tuple[tuple[str, str], ...] = ()
    word_more: tuple[tuple[str, tuple[str, ...]], ...] = ()
    lesson_gaps: tuple[LessonGapRow, ...] = ()
    word_pairs: tuple[tuple[tuple[str, str], str, str], ...] = ()


def _gap_actions(gap):
    actions = {}
    for offer in gap.supplements:
        ids = tuple(word.entry_id for word in offer.words)
        titles = "和".join(f"「{word.title}」" for word in offer.words)
        _, gains = actions.setdefault(ids, (titles, []))
        gains.append(f"{ABILITY_SHORT.get(offer.ability, offer.ability)} {offer.count} 题")
    return tuple((ids, f"选补{titles} · 学后预计可练{'、'.join(gains)}")
                 for ids, (titles, gains) in actions.items())


def _pair_choice(pair):
    title = f"勾选「{pair.titles[0]}」和「{pair.titles[1]}」"
    counts = "、".join(f"{ABILITY_SHORT.get(key, key)} +{n}" for key, n in pair.gains)
    examples = "、".join(f"「{name}」" for name in pair.lesson_titles[:2])
    if len(pair.lesson_titles) > 2:
        examples += f"等 {len(pair.lesson_titles)} 门课"
    return pair.entry_ids, title, f"{examples}预计多练{counts}"


def _gap_text(gap):
    def names(abilities):
        return "、".join(ABILITY_SHORT.get(key, key) for key in abilities)

    notes = []
    if gap.unavailable:
        notes.append(f"当前题型缺{names(gap.unavailable)}题")
    if gap.background:
        notes.append(f"{names(gap.background)}题还缺背景知识")
    if gap.available:
        counts = "、".join(f"{ABILITY_SHORT.get(key, key)} {n} 题" for key, n in gap.available)
        notes.append(f"按计划学后可先练{counts}")
    else:
        notes.append("可先看讲解")
    return f"「{gap.title}」" + "。".join(notes) + "。"


@dataclass(frozen=True)
class LinesModel:
    """Both lines' rows, and the suggestion when it is no line's next section (with its reason)."""

    rows: tuple[LineRow, ...] = ()
    suggestion: str = ""
    reason: str = ""
    selected_words: tuple[tuple[str, str], ...] = ()

    @classmethod
    def of(cls, lines: RouteLines, *, show_suggestion: bool = True, selected_words=()) -> LinesModel:
        suggestion = lines.suggestion if show_suggestion else None
        rows = []
        marked = False
        for item in lines.lines:
            suggested = (suggestion is not None and suggestion.line is not None
                         and suggestion.section_id == item.section_id)
            marked = marked or suggested
            readiness = missing = ""
            missing_ids: tuple[str, ...] = ()
            choices = []
            details = []
            more_lessons = []
            if item.verdict is not None:
                readiness = counts_text(item.verdict.counts) if item.verdict.counts else ""
                if item.line == GRAMMAR:
                    counts = dict(item.verdict.counts)
                    if not counts or (item.verdict.unavailable and not any(counts.values())):
                        readiness = "当前题型下暂无可估算的基础题，可先看讲解。"
                    elif item.verdict.unavailable:
                        if counts.get("application") == 0 and counts.get("understanding"):
                            readiness += "。可先练理解，应用题暂不可用。"
                        elif counts.get("understanding") == 0 and counts.get("application"):
                            readiness += "。可先练应用，理解题暂不可用。"
                        else:
                            missing_types = "、".join(f"{n} 门缺{ABILITY_SHORT[key]}题"
                                                     for key, n in item.verdict.unavailable)
                            readiness += f"。当前题型下，{missing_types}。"
                if item.verdict.selection_gains:
                    net = "、".join(f"{ABILITY_SHORT.get(key, key)} +{n}"
                                   for key, n in item.verdict.selection_gains)
                    readiness += f"\n本次所选和必要前置学完后，本节预计多练{net}。"
                for word in (*item.verdict.optional_words, *item.verdict.additional_optional_words):
                    more = "、".join(f"{ABILITY_SHORT.get(key, key)} +{n}" for key, n in word.gains)
                    choices.append((word.entry_id, f"选补 {word.title}（学后预计{more}）"))
                    if word.lesson_gains:
                        targets = "、".join(f"「{title}」{n} 题" for title, n in word.lesson_gains[:2])
                        if len(word.lesson_gains) > 2:
                            targets += f"等 {len(word.lesson_gains)} 项"
                            more_lessons.append((word.entry_id, tuple(
                                f"「{title}」{n} 题" for title, n in word.lesson_gains[2:])))
                        details.append((word.entry_id, f"可多练{targets}"))
                if not item.verdict.ready and item.verdict.missing:
                    named = [MISSING_ITEM.format(title=m.title, section=m.section_title)
                             for m in item.verdict.missing[:MISSING_VISIBLE]]
                    more = len(item.verdict.missing) - MISSING_VISIBLE
                    missing = MISSING.format(items="、".join(named)) + (MISSING_MORE.format(count=more) if more > 0 else "")
                    missing_ids = tuple(m.entry_id for m in item.verdict.missing)
            rows.append(LineRow(item.line, item.section_id,
                                LINE_NEXT.format(line=item.line_title, title=item.title) + (SUGGESTED if suggested else ""),
                                suggested, readiness, missing, missing_ids, tuple(choices), tuple(details),
                                tuple(more_lessons),
                                tuple(LessonGapRow(_gap_text(g), g.entry_id, g.content_id,
                                                   f"看「{g.title}」讲解", _gap_actions(g))
                                      for g in item.verdict.lesson_gaps) if item.verdict else (),
                                tuple(_pair_choice(p) for p in item.verdict.word_pairs) if item.verdict else ()))
        other = ""
        if suggestion is not None and suggestion.line is not None and not marked:
            other = SUGGEST_OTHER.format(title=suggestion.title)
        return cls(tuple(rows), other, suggestion.reason if suggestion is not None else "", tuple(selected_words))


@dataclass(frozen=True)
class RemovalModel:
    """Staged removal of already enrolled entries and optional cascade of enrolled dependents."""

    direct_count: int = 0
    dependent_count: int = 0
    total_count: int = 0
    cascade_dependents: bool = False
    open: bool = False
    titles: tuple[str, ...] = ()
    dependent_titles: tuple[str, ...] = ()
    record_count: int | None = None

    @property
    def active(self) -> bool:
        return self.direct_count > 0

    @property
    def caption(self) -> str:
        return ("收起" if self.open else "查看") + f"待移出内容（{self.total_count} 项）"

    @property
    def cascade_label(self) -> str:
        return REMOVAL_CASCADE_LABEL.format(count=self.dependent_count)

    @property
    def record_summary(self) -> str:
        return "" if self.record_count is None else f"将清除 {self.record_count} 条作答与复习记录。"


@dataclass(frozen=True)
class PendingChanges:
    added: int
    removed: int
    added_outside_filter: int
    removed_outside_filter: int

    @property
    def outside_filter_text(self) -> str:
        if not (self.added_outside_filter or self.removed_outside_filter):
            return ""
        parts = []
        if self.added_outside_filter:
            parts.append(f"待加入 {self.added_outside_filter} 项")
        if self.removed_outside_filter:
            parts.append(f"待移出 {self.removed_outside_filter} 项")
        return "当前筛选之外还有" + "、".join(parts) + "，也会列入本次确认。"


def removal_confirm_label(destination: str, *, adds: bool = False) -> str:
    if destination == "apply":
        return "确认加入和移出" if adds else "确认移出并清除记录"
    return "移出并返回上一页" if destination == "back" else "移出并返回主界面"


def removal_summary(removal: RemovalModel) -> str:
    if not removal.active:
        return ""
    if removal.cascade_dependents and removal.dependent_count:
        return f"待移出 {removal.direct_count} 项 · 连带移出下游 {removal.dependent_count} 项（共 {removal.total_count} 项）"
    if removal.dependent_count:
        return f"待移出 {removal.direct_count} 项（另有 {removal.dependent_count} 项下游依赖）"
    return f"待移出 {removal.direct_count} 项"


def removal_confirm_message(
    removal: RemovalModel,
    *,
    selected_count: int = 0,
    prerequisite_count: int = 0,
    destination: str = "home",
    outside_filter_text: str = "",
) -> str:
    if removal.cascade_dependents and removal.dependent_count:
        lead = (
            f"将把 {removal.direct_count} 个已取消的学习项及 {removal.dependent_count} 个依赖它们的下游已加入项"
            f"（共 {removal.total_count} 项）移出学习计划，并彻底清除这些项的学习进度与复习记录"
            "（移出后可按新路径重新加入学习）。"
        )
    elif removal.dependent_count:
        lead = (
            f"将把 {removal.direct_count} 个已加入的学习项移出学习计划，并彻底清除这些项的学习进度与复习记录"
            f"（另有 {removal.dependent_count} 个下游已加入项依赖它们，本次未勾选连带移出，将继续保留）。"
        )
    else:
        lead = (
            f"将把 {removal.direct_count} 个已加入的学习项移出学习计划，并彻底清除这些项的学习进度与复习记录"
            "（移出后可按新路径重新加入学习）。"
        )
    titles = (*removal.titles, *(removal.dependent_titles if removal.cascade_dependents else ()))
    names = "、".join(f"「{title}」" for title in titles[:3])
    examples = ""
    if names:
        others = f"以及另外 {removal.total_count - 3} 项" if removal.total_count > 3 else ""
        examples = f"\n将清除{names}{others}的学习进度。"
    pause = "\n如果只想暂停复习，可取消本次移出，使用「暂不复习」保留进度。"
    extra = ""
    if destination == "apply":
        if selected_count:
            extra = f"\n同时会加入本次新勾选的 {selected_count} 项学习内容。"
            if prerequisite_count:
                extra += f"另需加入 {prerequisite_count} 项前置内容。"
        tail = "取消可留在学习路线页继续调整。"
    elif destination == "back":
        if selected_count:
            extra = f"\n（本次返回仅执行移出；已勾选的 {selected_count} 项新内容尚未加入。）"
        tail = "确认后返回上一页。取消可留在学习路线页继续调整。"
    else:
        if selected_count:
            extra = f"\n（本次返回仅执行移出；已勾选的 {selected_count} 项新内容尚未加入。）"
        tail = "确认后返回主界面。取消可留在学习路线页继续调整。"
    records = "\n" + removal.record_summary if removal.record_summary else ""
    hidden = "\n" + outside_filter_text if outside_filter_text else ""
    return f"{lead}{examples}{records}{extra}{hidden}{pause}\n\n{tail}"


@dataclass(frozen=True)
class PlanModel:
    """What the page shows about planning the current selection.

    ``valid`` False: planning failed; ``summary`` is the error, the workload
    line is emptied but its feedback is left as it was (``workload`` None),
    the prerequisites are cleared and the closure line is left as it was.
    """

    summary: str
    can_submit: bool
    can_save_route: bool
    feedback: Mapping                  # the selection tree's fragment, without the page's display fields
    valid: bool = True
    routes_line: str | None = None     # the closure line of a non-core route; None: not shown or left as it was
    workload_text: str = ""
    workload: Mapping | None = None    # admission_workload.admission_snapshot
    prerequisite_count: int = 0
    lines: LinesModel | None = None    # the two lines (two-line design); None: not shown (a failed plan)
    removal: RemovalModel | None = None
    action_caption: str = SUBMIT

    @classmethod
    def planned(cls, plan: Mapping, workload: Mapping, workload_text: str, *, routes_line: str | None,
                can_save_route: bool, lines: LinesModel | None = None,
                removal: RemovalModel | None = None) -> PlanModel:
        feedback = selection_feedback(plan)
        has_add = bool(plan["total_count"])
        summary = plan["summary"]
        if has_add and plan["prerequisite_count"]:
            summary = (f"待加入 {plan['total_count']} 项（勾选 {plan['selected_count']} 项、"
                       f"必要前置 {plan['prerequisite_count']} 项） · 涉及 {plan['section_count']} 小节")
        has_remove = bool(removal is not None and removal.active)
        if has_remove:
            rem_text = removal_summary(removal)
            summary = f"{summary}\n{rem_text}" if has_add else rem_text
            action_caption = SUBMIT_BOTH if has_add else SUBMIT_REMOVE.format(count=removal.total_count)
            feedback = {
                **feedback,
                "removed_count": removal.total_count,
                "direct_removed_count": removal.direct_count,
                "dependent_removed_count": removal.dependent_count,
                "cascade_dependents": removal.cascade_dependents,
            }
        else:
            action_caption = SUBMIT
        return cls(summary, has_add or has_remove, can_save_route, feedback,
                   routes_line=routes_line, workload_text=workload_text, workload=workload,
                   prerequisite_count=plan["prerequisite_count"], lines=lines,
                   removal=removal if has_remove else None, action_caption=action_caption)

    @classmethod
    def failed(cls, error: str, selected: Sequence[str], *, can_save_route: bool,
               removal: RemovalModel | None = None) -> PlanModel:
        has_remove = bool(removal is not None and removal.active)
        return cls(error, False, can_save_route, {"kind": "study_path_selection", "version": 1, "valid": False,
                                                  "selected_entry_ids": list(selected), "error": error},
                   valid=False, removal=removal if has_remove else None)

    @property
    def workload_feedback(self) -> dict | None:
        """The workload line's fragment (kind admission_workload); None: keep the one it has."""
        return None if self.workload is None else {"kind": "admission_workload", "version": 1,
                                                    "snapshot": deepcopy(self.workload)}


@dataclass(frozen=True)
class Prerequisites:
    """查看/收起前置内容 and, while open, the prerequisite titles (outside the route marked （路线外）)."""

    count: int
    open: bool
    titles: tuple[str, ...] = ()

    @property
    def caption(self) -> str:
        return ("收起" if self.open else "查看") + f"前置内容（{self.count} 项）"


@dataclass(frozen=True)
class ShortcutPreview:
    """The preview under the section-count field of 按顺序选多节; it never selects."""

    feedback: Mapping                  # kind study_path_add_preview
    error: str = ""                    # COUNT_INVALID when the text is not a count
    heading: str = ""                  # 将勾选 N 节
    titles: tuple[str, ...] = ()       # at most PREVIEW_VISIBLE section titles
    remainder: str = ""                # 另有 N 节
    complete: str = ""                 # <route>小节都已加入。
    lines: tuple[LinePreview, ...] = ()   # below the block above: one per quick choice by line (none when invalid)

    @classmethod
    def invalid(cls, requested_text: str) -> ShortcutPreview:
        return cls(_preview_feedback(requested_text), error=COUNT_INVALID)

    @classmethod
    def planned(cls, requested_text: str, count: int, sections: Sequence, visible: Sequence[Mapping],
                complete_title: str | None = None, lines: Sequence[LinePreview] = (), names=None) -> ShortcutPreview:
        """``visible``: the first sections as section dicts; ``complete_title``: the route title when none is left;
        ``lines``: what each quick choice by line would tick for the same count (LinePreview.of); ``names``: the
        route's study_lines.SectionNames (the titles shown are the sections' names), None: the plain titles."""
        feedback = {**_preview_feedback(requested_text), "valid": True,
                    "requested_count": count, "planned_count": len(sections),
                    "selection_rule": "next_new_main_sections_in_catalogue_order",
                    "visible_sections": [path_display_snapshot(section, "study_path_section") for section in visible],
                    "additional_count": max(0, len(sections) - len(visible))}
        if lines:
            feedback["line_sections"] = {line.line: list(line.section_ids) for line in lines}
        remainder = f"另有 {len(sections) - PREVIEW_VISIBLE} 节" if len(sections) > PREVIEW_VISIBLE else ""
        complete = complete_title + "小节都已加入。" if not sections and complete_title is not None else ""
        return cls(feedback, heading=f"将勾选 {len(sections)} 节",
                   titles=tuple(names(section) if names is not None else section["title"] for section in visible),
                   remainder=remainder, complete=complete,
                   lines=tuple(lines))


@dataclass(frozen=True)
class LinePreview:
    """One quick choice by line in the preview: the sections its button would tick (all of them, by id) and its
    text, 「只勾选词汇：N 节 · <title>、<title>、<title>」 (「 等」 after more than three) or 没有可加的小节."""

    line: str                          # study_lines.WORD / GRAMMAR
    text: str
    section_ids: tuple[str, ...]

    @classmethod
    def of(cls, line: str, section_ids: Sequence[str], titles: Sequence[str]) -> LinePreview:
        """``titles``: the titles of the first sections (at least LINE_PREVIEW_VISIBLE of them when there are)."""
        button = ADD_LINE[line]
        if not section_ids:
            return cls(line, LINE_PREVIEW_NONE.format(button=button), ())
        count = len(section_ids)
        text = LINE_PREVIEW.format(button=button, count=count,
                                   titles=LINE_PREVIEW_JOINER.join(titles[:LINE_PREVIEW_VISIBLE]))
        if count > LINE_PREVIEW_VISIBLE:
            text += LINE_PREVIEW_MORE
        return cls(line, text, tuple(section_ids))


def _preview_feedback(requested_text: str) -> dict:
    return {"kind": "study_path_add_preview", "snapshot_scope": "displayed_batch_preview",
            "requested_text": requested_text, "valid": False}


@dataclass(frozen=True)
class AddDelta:
    """The answer to a tick, 清空选择 or 加入勾选: only the rows whose state changed, and the new plan.

    ``rejection`` explains why the requested state could not be saved. ``notice`` reports a saved change
    whose follow-up refresh failed. Either can accompany row states from a fresh read.
    """

    nodes: tuple[NodeModel, ...] = ()
    plan: PlanModel | None = None
    rejection: str = ""
    notice: str = ""
    refresh_preview: bool = False


@dataclass(frozen=True)
class AddPageModel:
    """The whole page: on opening, and after a rebase (Back, 加入并继续)."""

    nodes: tuple[NodeModel, ...]        # the visible rows, in tree order
    expanded: frozenset[NodeKey]        # on opening: the branch of the preselected node
    plan: PlanModel
    on_route: bool                      # a non-core route: the closure line is shown
    route_switch: RouteSwitch | None = None   # on opening only, and only with other routes
    preview: ShortcutPreview | None = None    # after a rebase while 按顺序选多节 is open
    # The prerequisites line of ``plan`` (None after a failed plan), read with the page: a rebase before
    # 加入并继续 reads the titles before the enrollment is written, as the page always did.
    prerequisites: Prerequisites | None = None
    has_review: bool = False
    route_progress: RouteProgressModel | None = None
    line_filter: str | None = None
    recommendation: Recommendation | None = None
    recommendation_notice: str | None = None
