"""The page 添加学习内容 (design 13 S2, C4): a display model and the operations of one showing in, widgets out.

AddPage owns every widget of the page and its display-only state: which
nodes are expanded, whether 按顺序选多节 and the prerequisites are open, the
route-save form, the typed section count and route title. A tick, 清空选择,
加入勾选, the section-count preview and the prerequisites line go to the
operations object (the add-content service bound to this showing) and the
page draws what comes back. 加入并继续, 创建路线, an entry's detail page,
改看<路线> and alerts are callbacks to the outer layer, which decides what
follows (C7). ``live()`` (this page is on screen and is the app's current add
page) guards exactly the actions that were guarded before the page moved
here; expanding, the two toggles, typing, the detail and the route switch
have no guard, and a 清空选择 of a page that was left still empties its choice.
The page sees no app object, store or service, and decides nothing the
model does not carry. The two lines (the first part of the two-line design)
are drawn from the plan's LinesModel under the main button: each line's next
section, the mark 建议先加, the readiness line and 一并加入 (a tick, guarded
like one); 只勾选词汇 / 只勾选语法 sit beside 加入勾选.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from typing import Protocol

from kanamemory.typography import configure_study_ranges
import kanamemory.ui_components as u
from kanamemory.tree_checkbox import tree_checkbox, update_review_checkbox, update_tree_checkbox
from ..display import (ADD_COLUMN_LABEL, ADD_LINE, ADD_MISSING, ADD_PREVIEWED, CANCEL, CLEAR, CREATE_ROUTE,
                       FILTER_EMPTY, LINE_FILTER_OPTIONS, NODE_DETAIL, PROGRESS_HEADING, REMOVAL_HINT, REMOVAL_UNDO,
                       REVIEW_COLUMN_HINT, REVIEW_COLUMN_LABEL, ROUTE_SAVE_NOTE, ROUTE_TITLE_PLACEHOLDER, SAVE_ROUTE,
                       SECTION_COUNT_PLACEHOLDER, SHORTCUT, SUBMIT, AddDelta, AddPageModel, LinesModel, NodeModel,
                       PlanModel, Prerequisites, RemovalModel, RouteProgressModel, ShortcutPreview, window_items)

Key = tuple[str, str]
_ASK = object()   # draw a plan without a prerequisites line: ask the operations for it
CHILD_PAGE_SIZE = 30   # direct children shown per page under a large expanded node (e.g. 176-unit stages)


class Operations(Protocol):
    """What the page asks of the service bound to its session (admission.service.AddOperations)."""

    def rows(self, expanded: Collection[Key]) -> tuple[NodeModel, ...]: ...
    def set_line_filter(
        self, line_filter: str | None, *, expanded: Collection[Key]
    ) -> tuple[tuple[NodeModel, ...], RouteProgressModel]: ...
    def toggle(self, key: Key) -> AddDelta: ...
    def toggle_review(self, key: Key) -> AddDelta: ...
    def clear(self, *, replan: bool = True) -> AddDelta | None: ...
    def undo_removals(self) -> AddDelta: ...
    def pending_changes(self): ...
    def select_next(self, count_text: str, line: str | None = None) -> AddDelta: ...
    def select_entries(self, entry_ids) -> AddDelta: ...
    def unselect_supplement(self, entry_id: str) -> AddDelta: ...
    def select_optional_word(self, entry_id: str, *, selected: bool = True) -> AddDelta: ...
    def select_recommendation(self, entry_id: str) -> AddDelta: ...
    def preview_sections(self, count_text: str) -> ShortcutPreview: ...
    def prerequisites(self, *, open: bool) -> Prerequisites | None: ...
    def selection_feedback(self) -> dict | None: ...
    def refresh(self, *, expanded: Collection[Key], preview_text: str | None = None,
                prerequisites_open: bool = False) -> AddPageModel: ...
    def replan(self, *, prerequisites_open: bool = False) -> tuple[PlanModel, Prerequisites | None]: ...


class AddPage:
    """One showing of 添加学习内容; ``widgets()`` are the children the outer layer mounts."""

    def __init__(self, model: AddPageModel, operations: Operations, *, live: Callable[[], bool],
                 on_submit: Callable[[dict], object], on_save_route: Callable[[str], object],
                 on_detail: Callable[[tuple[str, str]], object], on_switch_route: Callable[[str], object],
                 alert: Callable[[str], object],
                 header_widgets: Sequence = (),
                 footer_widgets: Sequence = (),
                 show_route_switch: bool = True,
                 on_node_detail: Callable[[Key], object] | None = None):
        """``on_submit(shown)``: 加入并继续 with the page's display state (keyword arguments of the service's
        submit); ``on_save_route(title)``: 创建路线; ``on_detail(detail)``: an entry's NodeModel.detail;
        ``on_switch_route(route_id)``: 改看<路线>; ``on_node_detail(key)``: stage/unit/section detail page."""
        self._ops, self._live, self._alert = operations, live, alert
        self._on_submit, self._on_save_route = on_submit, on_save_route
        self._on_detail, self._on_switch_route = on_detail, on_switch_route
        self._on_node_detail = on_node_detail
        self._route_switch = model.route_switch if show_route_switch else None
        self._on_route = model.on_route
        self._has_header = bool(header_widgets)
        self._has_footer = bool(footer_widgets)
        self._has_review = bool(model.has_review) or any(
            isinstance(row, NodeModel) and row.review_status is not None for row in model.nodes)
        self._android = u.current_platform == "android"
        self._readable_rows = self._android and u.narrow_controls()
        # Display state.
        self.expanded = set(model.expanded)
        self._gap_return: tuple[str, str, str, int] | None = None
        self.line_filter: str | None = model.line_filter
        self._route_progress: RouteProgressModel | None = model.route_progress
        self._recommendation = model.recommendation
        self._recommendation_notice = model.recommendation_notice
        self.shortcut_open = self.prerequisites_open = self.removal_open = self.route_save_open = False
        # Widgets, in the page's order.
        self.header_slot = u.col(*header_widgets)
        self.progress_box = u.col()
        self.summary = u.label("", size=15, bold=True, color=u.GREEN, margin_bottom=2)
        self.workload = u.label("", size=12, color=u.MUTED, margin_bottom=3)
        self.routes = u.label("", size=12, color=u.MUTED, margin_bottom=3)   # the closure line, mounted on a non-core route only
        self.action = u.button(SUBMIT, self.submit, primary=True, dense=True, font_size=14,
                               height=48 if self._android else 38, multiline=self._android, margin_bottom=3)
        self.filter_bar = u.col()
        header_width = 48 if self._android else 36
        self.tree_header = u.row(
            u.label(ADD_COLUMN_LABEL, size=11, bold=True, color=u.MUTED, width=header_width,
                    margin_left=2, margin_right=4 if self._android else 2, margin_bottom=0),
            u.label(REVIEW_COLUMN_LABEL, size=11, bold=True, color=u.MUTED, width=header_width,
                    margin_right=4, margin_bottom=0),
            u.label(REVIEW_COLUMN_HINT, size=11, color=u.MUTED, flex=1, margin_bottom=0),
            align_items="center",
            margin_top=2,
            margin_bottom=1,
        )
        self.tree = u.col()
        self.lines = u.col()     # each line's next section (two-line design)
        self.dependencies = u.col()
        self.pending = u.label("", size=12, color=u.MUTED, margin_bottom=2)
        self.recommendation_box = u.col()
        self.shortcut = u.col()
        self.section_count = u.toga.TextInput(value="1", placeholder=SECTION_COUNT_PLACEHOLDER,
                                              style=u.Pack(margin_bottom=4))
        self.section_preview = u.col()
        self.section_count.on_change = lambda w: self.preview_sections()
        self.route_save = u.button(SAVE_ROUTE, self.toggle_route_save, compact=True, dense=True, margin_top=4, margin_bottom=2)
        self.route_save_form = u.col()
        self.footer_slot = u.col(*footer_widgets)
        self.route_title = None              # the title field, once the form was opened
        self.node_controls: dict = {}        # key -> (check, heading, block, NodeModel), in display order
        self.review_controls: dict = {}      # key -> review checkbox widget (when review controls are enabled)
        self._row_headings: dict = {}        # group key -> heading Button (updated in place on expand/collapse)
        self._child_limits: dict[Key, int] = {}
        self._child_page_size = CHILD_PAGE_SIZE
        self._expanding = False
        # The tree is filled while detached: mounted per-row additions trigger whole-window layouts.
        self._draw_progress(model.route_progress)
        self._draw_filter_bar()
        self._draw_tree(model.nodes)
        self._draw_plan(model.plan, model.prerequisites)

    def widgets(self) -> list:
        header = [self.header_slot] if self._has_header else []
        switch = self._switch_widgets()
        routes = [self.routes] if self._on_route else []
        tree_legend = [self.tree_header] if self._has_review else []
        footer = [self.footer_slot] if self._has_footer else []
        return [*header, *switch, self.progress_box, self.recommendation_box, self.summary, *routes,
                self.workload, self.pending, self.action, self.lines,
                u.row(u.button(CLEAR, self.clear, flex=1, compact=True, dense=True, multiline=self._android,
                               height=48 if self._android else 34, margin_right=6, margin_bottom=2),
                      u.button(SHORTCUT, self.toggle_shortcut, flex=1, compact=True, dense=True, multiline=True,
                               height=48 if self._android else 34, margin_bottom=2)),
                self.shortcut, self.dependencies, self.filter_bar, *tree_legend, self.tree,
                self.route_save, self.route_save_form, *footer]

    def shown(self) -> dict:
        """The display state the service needs for a rebase or 加入并继续."""
        return dict(expanded=self.expanded, preview_text=self._count_text() if self.shortcut_open else None,
                    prerequisites_open=self.prerequisites_open)

    # ------------------------------------------------------------ what the learner does
    def tick(self, key: Key) -> None:
        if not self._live():
            return
        delta = self._ops.toggle(key)
        self._draw_delta(delta)
        if key in self.node_controls and all(row.key != key for row in delta.nodes):
            self._draw_row(key)   # the pressed box flipped natively although its state stayed: paint it back

    def tick_review(self, key: Key) -> None:
        if not self._live():
            return
        toggle = getattr(self._ops, "toggle_review", None)
        if not callable(toggle):
            return
        delta = toggle(key)
        self._draw_delta(delta)
        if key in self.node_controls and all(row.key != key for row in delta.nodes):
            self._draw_row(key)   # the pressed box flipped natively although its state stayed: paint it back
        if delta.rejection:
            self._alert(delta.rejection)

    def expand(self, key: Key, *, _widget=None) -> None:
        if self._expanding:
            return
        if _widget is not None and self._row_headings.get(key) is not _widget:
            return
        self._expanding = True
        try:
            self.expanded.symmetric_difference_update({key})
            if key not in self.expanded:
                self._child_limits.pop(key, None)
            self._sync_tree(self._read_rows())
            self._draw_feedback()
        finally:
            self._expanding = False

    def set_line_filter(self, line_filter: str | None) -> None:
        """Switch between 全部, 语法 and 词汇表达 in the selection tree without changing staged selection."""
        if self._expanding or line_filter == self.line_filter:
            return
        setter = getattr(self._ops, "set_line_filter", None)
        if not callable(setter):
            return
        self._expanding = True
        try:
            self._child_limits.clear()
            rows, progress = setter(line_filter, expanded=self.expanded, **self._window_options())
            self.line_filter = progress.active_filter
            self._draw_progress(progress)
            self._draw_filter_bar()
            self._draw_recommendation()
            self._draw_lines(self.last_plan.lines if self.last_plan.valid else None)
            self._draw_tree(rows)
            self._draw_pending()
            self._draw_feedback()
        finally:
            self._expanding = False

    def show_more(self, parent_key: Key) -> None:
        """Append the next page of direct children under a large expanded node in place."""
        if self._expanding or parent_key not in self.expanded:
            return
        self._expanding = True
        try:
            current = self._child_limits.get(parent_key, self._child_page_size)
            self._child_limits[parent_key] = current + self._child_page_size
            self._sync_tree(self._read_rows())
            self._draw_feedback()
        finally:
            self._expanding = False

    def clear(self, widget=None) -> None:
        if not self._live():
            self._ops.clear(replan=False)   # a 清空选择 of a page that was left empties the choice only (step A)
            return
        self._draw_delta(self._ops.clear())

    def undo_removals(self, widget=None) -> None:
        if self._live():
            self._draw_delta(self._ops.undo_removals())

    def toggle_shortcut(self, widget=None) -> None:
        self.shortcut_open = not self.shortcut_open
        drawing = self._shortcut_drawing = object()
        def choose(line=None):
            if self._shortcut_drawing is drawing and self.shortcut_open:
                self._add_sections(line)
        self.shortcut.clear()
        if self.shortcut_open:
            touch = {"height": 48, "multiline": True} if self._android else {}
            self.shortcut.add(self.section_count, u.button(ADD_PREVIEWED, lambda w: choose(), compact=True,
                                                           **touch),
                              u.row(*(u.button(ADD_LINE[line], lambda w, l=line: choose(l), flex=1,
                                               compact=True, margin_right=8 if line == "word" else 0, **touch)
                                      for line in ADD_LINE)),
                              self.section_preview)
            self.preview_sections()
        self._draw_feedback()

    def preview_sections(self) -> None:
        """The section count changed (or the shortcut opened)."""
        self._draw_preview(self._ops.preview_sections(self._count_text()))

    def _add_sections(self, line=None) -> None:
        """Tick only the sections shown by the current shortcut, optionally restricted by line."""
        if not self._live():
            return
        delta = self._ops.select_next(self._count_text(), line)
        if delta.rejection:
            if delta.refresh_preview:
                self.rebase()
            self._alert(delta.rejection)
            return
        self._draw_delta(delta)

    def add_missing(self, entry_ids) -> None:
        """一并加入: tick the lessons a line's next section misses."""
        if not self._live():
            return
        self._draw_delta(self._ops.select_entries(tuple(entry_ids)))

    def _select_recommendation(self, entry_id: str, *, optional=False, selected=True) -> None:
        if not self._live():
            return
        if optional:
            delta = self._ops.select_optional_word(entry_id, selected=selected)
        else:
            delta = self._ops.select_recommendation(entry_id)
        if delta.rejection:
            self.rebase()
            self._alert(delta.rejection)
            return
        self._recommendation_notice = None
        self._draw_delta(delta)

    def toggle_prerequisites(self, widget=None) -> None:
        self.prerequisites_open = not self.prerequisites_open
        self._draw_prerequisites()
        self._draw_feedback()

    def toggle_removal_details(self, widget=None) -> None:
        self.removal_open = not self.removal_open
        self._draw_prerequisites()
        self._draw_feedback()

    def toggle_cascade_dependents(self, enabled: bool) -> None:
        if not self._live():
            return
        setter = getattr(self._ops, "set_cascade_dependents", None)
        if not callable(setter):
            return
        self._draw_delta(setter(bool(enabled)))

    def submit(self, widget=None) -> None:
        if self._live():
            self._on_submit(self.shown())

    def toggle_route_save(self, widget=None) -> None:
        if not self._live():
            return
        self.route_save_form.clear()
        self.route_save_open = not self.route_save_open
        if not self.route_save_open:
            return
        self.route_title = u.toga.TextInput(placeholder=ROUTE_TITLE_PLACEHOLDER, style=u.Pack(margin_bottom=6))
        u.use_done_key(self.route_title)
        self.route_save_form.add(
            u.label(ROUTE_SAVE_NOTE, size=12, color=u.MUTED),
            self.route_title,
            u.row(u.button(CREATE_ROUTE, self.save_route, primary=True, flex=1, compact=True, margin_right=8),
                  u.button(CANCEL, self.toggle_route_save, flex=1, compact=True)))

    def save_route(self, widget=None) -> None:
        if self._live():
            self._on_save_route(str(getattr(self.route_title, "value", "") or ""))

    def open_detail(self, detail: tuple[str, str]) -> None:
        self._on_detail(detail)

    def open_node_detail(self, key: Key) -> None:
        if self._on_node_detail is not None:
            self._on_node_detail(key)

    def switch_route(self, route_id: str) -> None:
        self._on_switch_route(route_id)

    def set_header(self, widgets: Sequence) -> None:
        """Replace the top route-level controls in place (focus/pause change or Back rebase)."""
        self.header_slot.clear()
        if widgets:
            self.header_slot.add(*widgets)

    # ------------------------------------------------------------ what the outer layer asks
    def rebase(self) -> AddPageModel | None:
        """Back, and a failed continue after 加入并继续: re-read and redraw the whole page."""
        if self._live():
            model = self._ops.refresh(**self.shown(), **self._window_options())
            self.redraw(model)
            return model
        return None

    def refresh_plan(self) -> PlanModel | None:
        """Redraw only the plan/lines (e.g. after background line readiness finishes) without rebuilding the tree."""
        if not self._live():
            return None
        replan = getattr(self._ops, "replan", None)
        if not callable(replan):
            model = self.rebase()
            return None if model is None else model.plan
        plan, prerequisites = replan(prerequisites_open=self.prerequisites_open)
        self._draw_plan(plan, prerequisites)
        return plan

    def redraw(self, model: AddPageModel) -> None:
        """A whole page model (a rebase): the progress card, filter bar, tree, open preview and plan."""
        prior_filter = self.line_filter
        prior_layout = self._readable_rows
        self._readable_rows = self._android and u.narrow_controls()
        self.line_filter = model.line_filter
        self._recommendation = model.recommendation
        self._recommendation_notice = model.recommendation_notice
        self._draw_progress(model.route_progress)
        self._draw_filter_bar()
        if (prior_layout == self._readable_rows and prior_filter == model.line_filter
                and self.node_controls and model.nodes):
            self._sync_tree(model.nodes)
        else:
            self._draw_tree(model.nodes)
        if model.preview is not None:
            self._draw_preview(model.preview)
        self._draw_plan(model.plan, model.prerequisites)

    # ------------------------------------------------------------ drawing
    def _draw_recommendation(self) -> None:
        # Android may deliver a second tap after the first selection has
        # replaced these controls, while the same add page is still live.
        drawing = self._recommendation_drawing = object()
        def choose(_widget):
            if self._recommendation_drawing is drawing:
                self._select_recommendation(proposal.entry_id)
        def supplement(entry_id, *, selected=True):
            if self._recommendation_drawing is drawing:
                self._select_recommendation(entry_id, optional=True, selected=selected)
        self.recommendation_box.clear()
        if self._recommendation_notice:
            self.recommendation_box.add(u.label(self._recommendation_notice, size=12, color=u.MUTED))
        proposal = self._recommendation
        if proposal is None or self.line_filter is not None:
            return
        selected = set(self.last_plan.feedback.get("selected_entry_ids", ()))
        prerequisites = set(self.last_plan.feedback.get("prerequisite_entry_ids", ()))
        selected.update(prerequisites)
        touch = {"height": 48, "multiline": True} if self._android else {}
        self.recommendation_box.add(u.label(proposal.summary, size=13, bold=True))
        if proposal.background is not None:
            self.recommendation_box.add(u.label(proposal.background.label, size=12, color=u.MUTED))
        if proposal.review_words or proposal.pending_words:
            body = u.col()

            def recall_word(word):
                panel = u.col()

                def render(revealed):
                    panel.clear()
                    if revealed:
                        for label, value in word.recall:
                            panel.add(u.label(f"{label} · {value}", size=16,
                                              text_role="study" if label == "读音" else "ui"))

                    def flip(widget):
                        if (self._recommendation_drawing is drawing and panel in body.children
                                and widget in panel.children):
                            render(not revealed)

                    caption = "再遮一次" if revealed else "核对" + "和".join(k for k, _ in word.recall) + "（不计分）"
                    panel.add(u.button(caption, flip, compact=True, **touch))

                render(False)
                return panel

            def toggle_words(widget):
                if self._recommendation_drawing is not drawing:
                    return
                if body.children:
                    body.clear()
                    widget.text = "查看背景词建议"
                    return
                if proposal.review_words:
                    body.add(u.label("现在可以练。以下词的部分项目还缺少独立答对的记录，可按需复习。", size=12))
                    for word in proposal.review_words:
                        body.add(u.label(word.label, size=13))
                        if word.recall:
                            body.add(recall_word(word))
                if proposal.pending_words:
                    body.add(u.label("这些词课已加入，尚未完成初学。", size=12))
                    for word in proposal.pending_words:
                        body.add(u.label(f"{word.title} · {word.action_label}", size=13))
                widget.text = "收起背景词建议"

            self.recommendation_box.add(u.button("查看背景词建议", toggle_words, compact=True, **touch), body)
        if proposal.entry_id in selected:
            self.recommendation_box.add(u.label("这门语法已在计划中", size=12, color=u.GREEN))
        else:
            self.recommendation_box.add(u.button("勾选这门语法", choose, compact=True, **touch))
        for word in proposal.optional_words:
            if word.entry_id in selected:
                self.recommendation_box.add(u.label(f"已在计划中 · {word.title}", size=12, color=u.GREEN))
                self.recommendation_box.add(u.label("完成词课初学后再练相关语法题。", size=12, color=u.MUTED))
                if word.entry_id not in prerequisites and self.last_plan.feedback.get("valid", True):
                    self.recommendation_box.add(u.button(f"取消勾选 {word.title}",
                        lambda _w, eid=word.entry_id: supplement(eid, selected=False), compact=True, **touch))
            else:
                self.recommendation_box.add(u.button(word.label,
                    lambda _w, entry_id=word.entry_id: supplement(entry_id), compact=True, **touch))
                if word.action_label:
                    self.recommendation_box.add(u.label(word.action_label, size=12, color=u.MUTED))

    def _draw_progress(self, progress: RouteProgressModel | None) -> None:
        self._route_progress = progress
        self.progress_box.clear()
        if progress is None or not progress.lines:
            return
        active = progress.active_filter
        line_labels = [
            u.label(
                text,
                size=12,
                bold=(active == item.line),
                color=u.GREEN if active == item.line else (u.MUTED if active is not None else u.INK),
                margin_bottom=1,
            )
            for item, text in zip(progress.lines, progress.texts)
        ]
        card = u.col(
            u.label(PROGRESS_HEADING, size=13, bold=True, color=u.GREEN, margin_bottom=1),
            *line_labels,
            padding=7,
            margin_top=2,
            margin_bottom=3,
            background_color=u.WHITE,
        )
        self.progress_box.add(card)

    def _draw_filter_bar(self) -> None:
        self.filter_bar.clear()
        progress = self._route_progress
        if progress is None or not progress.has_filter:
            return
        buttons = []
        last_index = len(LINE_FILTER_OPTIONS) - 1
        for index, (value, label) in enumerate(LINE_FILTER_OPTIONS):
            selected = value == self.line_filter
            button = u.button(
                label,
                lambda w, v=value: self.set_line_filter(v),
                primary=selected,
                flex=1,
                compact=True,
                dense=True,
                multiline=self._android,
                height=48 if self._android else 34,
                margin_right=4 if index < last_index else 0,
                margin_bottom=0,
            )
            self._describe_button(button, f"{label}，当前筛选" if selected else f"筛选{label}")
            buttons.append(button)
        self.filter_bar.add(u.row(*buttons, margin_top=2, margin_bottom=2))
    def _switch_widgets(self) -> list:
        """The route line at the top; [] for the core route alone."""
        switch = self._route_switch
        if switch is None:
            return []
        return [u.label(switch.label, size=14, bold=True),
                *(u.button(choice.caption, lambda w, r=choice.route_id: self.switch_route(r), compact=True,
                           multiline=True) for choice in switch.choices)]

    def _window_options(self) -> dict:
        if callable(getattr(self._ops, "window_rows", None)):
            return {"window": (self._child_limits, self._child_page_size)}
        return {}

    def _read_rows(self) -> tuple:
        options = self._window_options()
        if options:
            return self._ops.window_rows(self.expanded, options["window"])
        return self._ops.rows(self.expanded)

    def _window_items(self, rows: tuple) -> list:
        if any(not isinstance(row, NodeModel) for row in rows):
            return list(rows)  # The service already windowed these before creating the models.
        return window_items(rows, expanded=self.expanded, limits=self._child_limits, page_size=self._child_page_size,
                            outline=lambda row: (row.key, row.depth))

    def _more_block(self, parent_key: Key, shown: int, total: int, depth: int):
        remaining = total - shown
        step = min(self._child_page_size, remaining)
        caption = f"展开更多（已显示 {shown}/{total} 项，再显示 {step} 项）"
        button = u.button(caption, lambda w, p=parent_key: self.show_more(p),
                          compact=True, dense=True, multiline=True, flex=1,
                          height=48 if self._android else 34, margin_bottom=0)
        return u.row(button, align_items="center",
                     margin_top=1, margin_right=2, margin_left=2 + depth * 8, margin_bottom=2)

    def _draw_tree(self, rows: tuple[NodeModel, ...]) -> None:
        self.node_controls = {}
        self.review_controls = {}
        self._row_headings = {}
        self.native_tree = self._window_items(rows)
        blocks = [
            self._row_block(item) if isinstance(item, NodeModel) else self._more_block(*item)
            for item in self.native_tree
        ]
        self.tree.clear()
        if blocks:
            self.tree.add(*blocks)
        elif self.line_filter is not None:
            self.tree.add(u.label(FILTER_EMPTY, size=13, color=u.MUTED, margin_top=6, margin_bottom=6))

    def _sync_tree(self, rows: tuple[NodeModel, ...]) -> None:
        """Incrementally sync tree rows in place without destroying unchanged rows or the clicked button."""
        old_nodes = self.node_controls
        old_reviews = self.review_controls
        old_headings = self._row_headings
        self.node_controls = {}
        self.review_controls = {}
        self._row_headings = {}
        blocks = []
        self.native_tree = self._window_items(rows)
        for item in self.native_tree:
            if not isinstance(item, NodeModel):
                blocks.append(self._more_block(*item))
                continue
            key = item.key
            existing = old_nodes.get(key)
            has_review = item.review_status is not None
            if (existing is not None and has_review == (key in old_reviews)
                    and (existing[3].detail, existing[3].depth) == (item.detail, item.depth)):
                check, heading_widget, block, old_row = existing
                self.node_controls[key] = (check, heading_widget, block, item)
                if has_review:
                    self.review_controls[key] = old_reviews[key]
                now_expanded = key in self.expanded
                old_expanded = bool(getattr(block, "_feedback_fragment", {}).get("expanded"))
                changed = item is not old_row and item != old_row
                heading = old_headings.get(key)
                if heading is not None:
                    self._row_headings[key] = heading
                    if not changed and (item is not old_row or old_expanded != now_expanded):
                        self._update_row_heading(heading, item)
                if changed:
                    self._draw_row(key, item)
                elif old_expanded != now_expanded:
                    block._feedback_fragment = item.feedback(now_expanded)
                blocks.append(block)
            else:
                blocks.append(self._row_block(item))
        u.sync_children(self.tree, blocks)

    def _row_block(self, row: NodeModel):
        has_review = row.review_status is not None
        control_height = 48 if self._android else 34
        control_style = {"height": control_height}
        check = tree_checkbox(
            u,
            lambda w, k=row.key: self.tick(k),
            width=48 if self._android else 36 if has_review else 38,
            height=control_height,
            margin_right=4 if self._android or not has_review else 2,
        )
        review_check = (
            tree_checkbox(u, lambda w, k=row.key: self.tick_review(k), width=48 if self._android else 36,
                          height=control_height, margin_right=4)
            if has_review
            else None
        )
        caption = row.compact_caption(row.key in self.expanded, readable=self._readable_rows)
        if row.detail is not None:
            heading = u.button(caption, lambda w, d=row.detail: self.open_detail(d), dense=True, multiline=True,
                               flex=1, margin_bottom=0, start_aligned=True, **control_style)
            if row.study_text and row.title:
                configure_study_ranges(heading, [(0, len(row.title))])
        else:
            heading = u.button(caption, lambda w, k=row.key: self.expand(k, _widget=w), dense=True, multiline=True,
                               flex=1, margin_bottom=0, start_aligned=True, **control_style)
            self._row_headings[row.key] = heading
        heading._study_caption = caption
        row_children = [check]
        if review_check is not None:
            row_children.append(review_check)
        row_children.append(heading)
        detail_button = None
        if row.detail is None and self._on_node_detail is not None and row.key[0] in {"stage", "unit", "section"}:
            detail_button = u.button("查看详情" if self._readable_rows else NODE_DETAIL,
                                     lambda w, k=row.key: self.open_node_detail(k),
                                     compact=True, dense=True, multiline=self._android,
                                     **({} if self._readable_rows else {"width": 48 if self._android else 44}),
                                     font_size=12, margin_left=3, margin_bottom=0,
                                     **control_style)
            self._describe_button(detail_button, f"查看{row.title}详情")
            if not self._readable_rows:
                row_children.append(detail_button)
        block_style = dict(margin_top=1, margin_right=2, margin_left=2 + row.depth * 8, margin_bottom=1,
                           background_color=u.ENTRY_BACKGROUNDS[row.depth % len(u.ENTRY_BACKGROUNDS)])
        if detail_button is not None and self._readable_rows:
            block = u.col(u.row(*row_children, align_items="center"), detail_button, **block_style)
        else:
            block = u.row(*row_children, align_items="center", **block_style)
        self.node_controls[row.key] = (check, heading, block, row)
        if review_check is not None:
            self.review_controls[row.key] = review_check
        self._draw_row(row.key)
        return block

    def _draw_row(self, key: Key, row: NodeModel | None = None) -> None:
        """Project one row model into its checkbox(es), compact heading caption and feedback."""
        check, heading, block, shown = self.node_controls[key]
        if row is None:
            row = shown
        else:
            self.node_controls[key] = (check, heading, block, row)
            self.native_tree = [row if isinstance(item, NodeModel) and item.key == key else item
                                for item in self.native_tree]
        title = f"选修，{row.title}" if row.status.optional else row.title
        if (getattr(check, "_study_render_status", None) != (row.status, title)
                or bool(check.value) != (getattr(check, "_study_selection_state", None) in {"all", "added"})
                or check.enabled != row.enabled):
            update_tree_checkbox(check, u, row.state, row.counts(), title)
            check._study_render_status = (row.status, title)
        check._study_selection_key = key
        review_check = self.review_controls.get(key)
        if review_check is not None and row.review_status is not None:
            review_title = f"{title}，选修项单独控制" if row.status.separate_count else title
            if (getattr(review_check, "_study_review_render_status", None) != (row.review_status, review_title)
                    or bool(review_check.value) != (getattr(review_check, "_study_review_state", None) == "all")
                    or review_check.enabled != row.review_status.enabled):
                update_review_checkbox(review_check, u, row.review_status, review_title)
                review_check._study_review_render_status = (row.review_status, review_title)
            review_check._study_review_key = key
        self._update_row_heading(heading, row)
        block._feedback_fragment = row.feedback(key in self.expanded)

    def _update_row_heading(self, button, row: NodeModel) -> None:
        expanded = row.key in self.expanded
        caption = row.compact_caption(expanded, readable=self._readable_rows)
        if getattr(button, "_study_caption", button.text) != caption:
            button.text = caption
            if self._android and "\n" in caption:
                # Toga's Button text setter strips a hard line break even after wrapping was enabled.
                button._impl.native.setText(caption)
                button.refresh()
            button._study_caption = caption
            if row.detail is not None and row.study_text and row.title:
                configure_study_ranges(button, [(0, len(row.title))])
        if self._android:
            self._describe_button(button, row.accessibility_label(expanded))

    def _describe_button(self, button, description: str) -> None:
        if self._android and getattr(button, "_study_description", None) != description:
            button._impl.native.setContentDescription(description)
            button._study_description = description

    def _draw_delta(self, delta: AddDelta) -> None:
        """Repaint only the drawn rows the delta names, then the plan when updated."""
        for row in delta.nodes:
            if row.key in self.node_controls:
                self._draw_row(row.key, row)
        if delta.plan is not None:
            self._draw_plan(delta.plan)
        else:
            self._draw_feedback()
        if delta.notice:
            self._alert(delta.notice)

    def _draw_plan(self, plan: PlanModel, prerequisites=_ASK) -> None:
        """``prerequisites``: the line a whole page model brought; a delta asks for it."""
        self.last_plan = plan
        self._draw_recommendation()
        self._draw_pending()
        self.route_save.enabled = plan.can_save_route
        if self.action.text != plan.action_caption:
            self.action.text = plan.action_caption
        if plan.removal is None or not plan.removal.active:
            self.removal_open = False
        if not plan.valid:
            self.action.enabled = False
            self.summary.text = plan.summary
            self.workload.text = ""
            self._draw_prerequisites(None, plan.removal)
            self._draw_lines(None)
            self.tree._feedback_fragment = dict(plan.feedback)
            self._draw_feedback()
            return
        self.summary.text = plan.summary
        if plan.routes_line is not None:
            self.routes.text = plan.routes_line
        self.workload.text = plan.workload_text
        self.workload._feedback_fragment = plan.workload_feedback
        self.action.enabled = plan.can_submit
        self._draw_lines(plan.lines)
        self._draw_prerequisites(prerequisites, plan.removal)
        self._draw_feedback()

    def _draw_pending(self) -> None:
        reader = getattr(self._ops, "pending_changes", None)
        text = reader().outside_filter_text if callable(reader) else ""
        if self.pending.text != text:
            self.pending.text = text

    def _optional_word_rows(self, row, drawing):
        """Keep the first two shortcuts. Browsing the others never changes the plan."""
        panel = u.col()
        details = dict(row.word_details)
        remaining = dict(row.word_more)
        touch = {"height": 48, "multiline": True} if self._android else {}

        def current(widget):
            return self._lines_drawing is drawing and self._live() and widget in panel.children

        def select(widget, entry_id):
            if current(widget):
                self.add_missing((entry_id,))

        def toggle(widget, body, captions):
            if not current(widget):
                return
            if body.children:
                body.clear()
                widget.text = f"查看另外 {len(captions)} 门课"
            else:
                body.add(*(u.label(caption, size=13, color=u.MUTED) for caption in captions))
                widget.text = "收起其余课程"

        def show(limit, widget=None):
            if widget is not None and not current(widget):
                return
            panel.clear()
            for entry_id, caption in row.word_choices[:limit]:
                panel.add(u.button(caption, lambda w, eid=entry_id: select(w, eid), compact=True, **touch))
                if entry_id in details:
                    panel.add(u.label(details[entry_id], size=12, color=u.MUTED))
                if extra := remaining.get(entry_id):
                    body = u.col()
                    panel.add(u.button(f"查看另外 {len(extra)} 门课",
                                       lambda w, b=body, labels=extra: toggle(w, b, labels), compact=True), body)
            count = len(row.word_choices) - limit
            if count > 0:
                panel.add(u.button(f"查看更多选补词（还有 {count} 个）", lambda w: show(limit + 3, w), compact=True))
            if limit > 2:
                panel.add(u.button("收起更多选补词", lambda w: show(2, w), compact=True))

        show(2)
        return panel

    def _selected_word_rows(self, words, drawing):
        panel = u.col()

        def live(widget):
            return self._lines_drawing is drawing and self._live() and widget in panel.children

        def withdraw(widget, entry_id):
            if not live(widget):
                return
            delta = self._ops.unselect_supplement(entry_id)
            if delta.rejection:
                self.rebase()
                self._alert(delta.rejection)
                return
            self._draw_delta(delta)

        def render(count):
            panel.clear()
            if not count:
                panel.add(u.button(f"查看本次选补 · {len(words)} 个词",
                                   lambda w: live(w) and render(4), compact=True))
                return
            panel.add(u.label("取消只影响本次勾选。其他课程需要的前置会保留。", size=13, color=u.MUTED))
            for key, title in words[:count]:
                panel.add(u.button(f"取消选补「{title}」", lambda w, k=key: withdraw(w, k),
                                   compact=True, multiline=True, height=48))
            if count < len(words):
                panel.add(u.button(f"再看 {min(4, len(words) - count)} 个词",
                                   lambda w: live(w) and render(count + 4), compact=True))
            panel.add(u.button("收起本次选补", lambda w: live(w) and render(0), compact=True))

        render(0)
        return panel

    def _pair_rows(self, pairs, drawing):
        panel = u.col()

        def current(w):
            return self._lines_drawing is drawing and self._live() and w in panel.children

        def toggle(w):
            if not current(w):
                return
            if w is not trigger:
                panel.clear()
                panel.add(trigger)
                return
            panel.clear()
            panel.add(u.label("只算两个词一起学才多出的题。选一组会勾选这两个词，保存前可取消。", size=13, color=u.MUTED))
            for ids, title, gain in pairs:
                panel.add(u.label(gain, size=14),
                          u.button(title, lambda w, keys=ids: current(w) and self.add_missing(keys),
                                   compact=True, multiline=True, height=48))
            panel.add(u.button("收起两词选补", toggle, compact=True))

        trigger = u.button("看看两词一起学的收益", toggle, compact=True)
        panel.add(trigger)
        return panel

    def _gap_rows(self, row, drawing):
        gaps = row.lesson_gaps
        panel = u.col()

        def live(widget):
            return self._lines_drawing is drawing and self._live() and widget in panel.children

        def read(widget, gap, limit):
            if live(widget) and gap.content_id:
                self._gap_return = (row.section_id, gap.entry_id, gap.content_id, limit)
                self.open_detail(("learning", gap.content_id))

        def offer_another():
            # Only reuse a reviewed recommendation. Section counts alone do
            # not prove that the learner can start another course today.
            proposal = self._recommendation
            if proposal is None or self.line_filter is not None or not proposal.ready_questions:
                return
            feedback = self.last_plan.feedback
            if (proposal.entry_id in feedback.get("selected_entry_ids", ())
                    or proposal.entry_id in feedback.get("prerequisite_entry_ids", ())
                    or any(g.entry_id == proposal.entry_id for g in gaps)):
                return

            def choose(widget):
                if live(widget) and self.line_filter is None and self._recommendation == proposal:
                    self._select_recommendation(proposal.entry_id)

            panel.add(u.button(f"也可勾选「{proposal.title}」 · 可练理解 {proposal.ready_questions} 题",
                               choose, compact=True, multiline=True, height=56))

        def show(limit, widget=None):
            if widget is not None and not live(widget):
                return
            panel.clear()
            if not limit:
                if widget is not None:
                    self._gap_return = None
                panel.add(u.button(f"查看缺题的 {len(gaps)} 门课", lambda w: show(5, w), compact=True))
                return
            offer_another()
            if any(g.actions for g in gaps[:limit]):
                panel.add(u.label("每项列出一种补词办法。只勾选你点的词，保存前可以取消。", size=13, color=u.MUTED))
            for gap in gaps[:limit]:
                panel.add(u.label(gap.text, size=14))
                if gap.content_id:
                    panel.add(u.button(gap.detail_caption, lambda w, item=gap: read(w, item, limit),
                                       compact=True, multiline=True, height=56))
                for ids, caption in gap.actions:
                    panel.add(u.button(caption, lambda w, keys=ids: live(w) and self.add_missing(keys),
                                       compact=True, multiline=True, height=56))
            if limit < len(gaps):
                panel.add(u.button(f"再看 {min(5, len(gaps) - limit)} 门课", lambda w: show(limit + 5, w),
                                   compact=True))
            panel.add(u.button("收起缺题课程", lambda w: show(0, w), compact=True))

        # Back re-reads the plan before the outer page restores its scroll
        # position. Rebuild up to the actual lesson, even after reordering.
        limit = 0
        if self._gap_return:
            for index, gap in enumerate(gaps):
                if (row.section_id, gap.entry_id, gap.content_id) == self._gap_return[:3]:
                    limit = max(self._gap_return[3], (index // 5 + 1) * 5)
                    break
            if not limit and self._gap_return[0] == row.section_id:
                self._gap_return = None
        show(limit)
        return panel

    def _draw_lines(self, lines: LinesModel | None) -> None:
        drawing = self._lines_drawing = object()
        def tick(ids):
            if self._lines_drawing is drawing:
                self.add_missing(ids)

        blocks = []
        if lines is not None and lines.selected_words:
            blocks.append(self._selected_word_rows(lines.selected_words, drawing))
        for row in (lines.rows if lines is not None else ()):
            blocks.append(u.label(row.text, size=14, bold=row.suggested, color=u.GREEN if row.suggested else u.INK))
            if row.readiness:
                blocks.append(u.label(row.readiness, size=12, color=u.MUTED))
            if row.lesson_gaps:
                blocks.append(self._gap_rows(row, drawing))
            if row.missing:
                blocks.append(u.label(row.missing, size=12, color=u.MUTED))
                blocks.append(u.button(ADD_MISSING, lambda w, ids=row.missing_ids: tick(ids), compact=True))
            if row.word_choices:
                blocks.append(self._optional_word_rows(row, drawing))
            if row.word_pairs:
                blocks.append(self._pair_rows(row.word_pairs, drawing))
        if lines is not None and lines.suggestion:
            blocks.append(u.label(lines.suggestion, size=14, bold=True, color=u.GREEN))
        if lines is not None and lines.reason:
            blocks.append(u.label(lines.reason, size=12, color=u.MUTED))
        self.lines.clear()
        if blocks:
            self.lines.add(*blocks)

    def _draw_prerequisites(self, prerequisites=_ASK, removal: RemovalModel | None = _ASK) -> None:
        if prerequisites is _ASK:
            prerequisites = self._ops.prerequisites(open=self.prerequisites_open)
        if removal is _ASK:
            last = getattr(self, "last_plan", None)
            removal = None if last is None else last.removal
        if removal is not None and removal.active and self.removal_open and not removal.open:
            reader = getattr(self._ops, "removal_details", None)
            if callable(reader):
                removal = reader(open=True)
        self.dependencies.clear()
        blocks = []
        if prerequisites is not None and prerequisites.count:
            blocks.append(u.button(prerequisites.caption, self.toggle_prerequisites, compact=True))
            blocks.extend(u.label(title, size=14) for title in prerequisites.titles)
        if removal is not None and removal.active:
            blocks.append(u.label(REMOVAL_HINT, size=12, color=u.MUTED))
            blocks.append(u.button(REMOVAL_UNDO, self.undo_removals, compact=True, multiline=self._android,
                                   height=48 if self._android else 46))
            if removal.dependent_count:
                cascade_switch = u.switch(removal.cascade_label, value=removal.cascade_dependents)
                cascade_switch.on_change = lambda widget: self.toggle_cascade_dependents(bool(widget.value))
                blocks.append(cascade_switch)
            blocks.append(u.button(removal.caption, self.toggle_removal_details, compact=True))
            if removal.open:
                if removal.record_summary:
                    blocks.append(u.label(removal.record_summary, size=13, bold=True))
                blocks.extend(u.label(title, size=14) for title in removal.titles)
                if removal.cascade_dependents and removal.dependent_titles:
                    blocks.extend(
                        u.label("连带下游：" + title, size=14, color=u.MUTED)
                        for title in removal.dependent_titles
                    )
                elif removal.dependent_titles:
                    blocks.extend(
                        u.label("受影响下游（保留）：" + title, size=13, color=u.MUTED)
                        for title in removal.dependent_titles
                    )
        if blocks:
            self.dependencies.add(*blocks)

    def _draw_preview(self, preview: ShortcutPreview) -> None:
        self.section_preview.clear()
        self.section_preview._feedback_fragment = dict(preview.feedback)
        if preview.error:
            self.section_preview.add(u.label(preview.error, size=13, color=u.MUTED))
            return
        self.section_preview.add(u.label(preview.heading, size=14))
        for title in preview.titles:
            self.section_preview.add(u.label(title, size=13))
        if preview.remainder:
            self.section_preview.add(u.label(preview.remainder, size=13, color=u.MUTED))
        if preview.complete:
            self.section_preview.add(u.label(preview.complete, size=14, color=u.MUTED))
        for line in preview.lines:   # what 只勾选词汇 / 只勾选语法 would tick
            self.section_preview.add(u.label(line.text, size=13))

    def _draw_feedback(self) -> None:
        """The tree's fragment: the selection's (from the last plan) and the page's display fields."""
        display = {
            "expanded_node_ids": [list(key) for key in sorted(self.expanded)],
            "visible_node_ids": [list(key) for key in self.node_controls],
            "shortcut_open": self.shortcut_open,
            "prerequisites_open": self.prerequisites_open,
            "line_filter": self.line_filter,
        }
        selection = self._ops.selection_feedback()
        if selection is None:
            self.tree._feedback_fragment.update(display)
            return
        self.tree._feedback_fragment = {**selection, **display}

    def _count_text(self) -> str:
        return str(self.section_count.value or "")
