"""Android route views over the existing study-path selection session."""
from __future__ import annotations

from functools import partial

from . import native_ui
from .admission import display as labels
from .native_study_pages import StudyPage, caption, entry, form, node, row, section
from .native_widget_controls import UnsupportedWidget, widget_part, widget_parts
from .study_path_display import SECTION_STATES, active_route, route_key, route_kwargs, route_title
from .study_routes import CORE_ROUTE_ID
from .study_path_views.display import ROUTE_DELETE_HINT, build_route_list_model


def _outline(children, *, depth=0, header=False):
    return node("study_outline", depth=depth, children=children,
                **({"columns": ["选课", "复习"]} if header else {}))


class RoutePage:
    def __init__(self, app, add_page, session, *, shown, select=False, start_after_submit=True):
        self.app = app
        self.add = add_page
        self.session = session
        self.shown = shown
        self.select = select
        self.start_after_submit = start_after_submit
        self.manage = False
        self.delete = None
        self.renaming = None
        self.rename_text = ""
        self.collection = {}
        self.collection_title = ""

    def _collect(self, identity):
        if identity in self.collection:
            del self.collection[identity]
        elif self.session.selection.entry_state(identity) in ("added", "completed"):
            self.collection[identity] = None
        native_ui.request_refresh(self.app)

    def _cancel_collection(self):
        self.collection.clear()
        self.collection_title = ""
        native_ui.request_refresh(self.app)

    def _store_collection(self):
        from .admission_runtime import peek_showing
        showing = peek_showing(self.app)
        if not self.collection or not showing or showing.operations.session is not self.session:
            return
        result = showing.operations.save_collection(self.collection_title, tuple(self.collection))
        if not result.ok:
            if result.message:
                self.app.alert(result.message)
            return
        self._cancel_collection()
        self.app.alert("已保存个人路线，当前路线和选课不变。")

    def _edit_title(self, rid, title):
        self.delete = None
        self.rename_text = title
        self.update("renaming", rid)

    def _save_title(self, rid):
        if self.renaming == rid and self.app.rename_study_route(rid, self.rename_text, self.shown):
            self._edit_title(None, "")

    def update(self, part, value):
        setattr(self, part, value)
        native_ui.request_refresh(self.app)

    def page(self):
        p = StudyPage(f"route:{self.shown}")
        overview = self.session.selection.overview
        route = route_kwargs(self.shown)
        plan = self.add.last_plan
        service = self.app.study_path_service()
        title = route_title(service, self.shown)
        is_current = route_key(self.shown) == route_key(active_route(service))
        count = overview.get("required_added_sections", 0)
        partial_count = overview.get("required_partial_sections", 0)
        current = section("当前路线" if is_current else "浏览路线", caption(title, "title"),
                          caption(f"已加入 {count} 节 · 部分加入 {partial_count} 节"),
                          p.button("route.manage", "收起管理" if self.manage else "切换与管理",
                                   partial(self.update, "manage", not self.manage), style="quiet"))
        body = [current]
        if self.manage:
            body += self._route_manager(p)
        recommendation = self.add._recommendation
        next_section = overview.get("next_section")
        continue_buttons = []
        if is_current:
            continue_buttons.append(p.button("route.current.continue", "继续已加入的学习", self.app.continue_study_path))
        if next_section:
            identity = str(next_section["id"])
            next_buttons = [p.button("route.current.details", next_section["title"],
                                     partial(self.app.show_study_section, identity, **route))]
            if is_current:
                next_buttons.append(p.button("route.current.learn", "学习下一小节",
                                             partial(self.app._add_study_sections, (identity,), **route)))
            body.append(section("当前进度" if is_current else "下一小节", *next_buttons, *continue_buttons))
        elif not self.select:
            body.extend(continue_buttons)

        if self.select:
            controls = [
                p.button("route.selection.exit", "返回目录", partial(self.update, "select", False), style="quiet"),
                p.button("route.selection.clear", labels.CLEAR, self.add.clear, style="quiet"),
                p.button("route.selection.count", "按数量", self.add.toggle_shortcut,
                         selected=self.add.shortcut_open, style="quiet"),
            ]
            hidden = self.session.pending_changes().outside_filter_text
            routes = getattr(plan, "routes_line", None) if self.session.selection.selected_entry_ids else None
            body.append(section("自选内容", row(*controls), caption(plan.summary, "body"),
                                *([caption(routes, "body")] if routes else []),
                                *([caption(hidden, "body")] if hidden else []),
                                *([caption(plan.workload_text)] if plan.workload_text else [])))
            if self.add.shortcut_open:
                body.append(form("按顺序选多节", *widget_parts(p, [self.add.shortcut], "route.count")))
            if plan.prerequisite_count or (plan.removal and plan.removal.active):
                body.append(section("加入前检查", *widget_parts(p, [self.add.dependencies], "route.check")))
            if self.add.lines.children:
                body.append(section("背景词建议", *widget_parts(p, [self.add.lines], "route.supplement")))
            if self.add.recommendation_box.children:
                body.append(section("推荐语法", *widget_parts(p, [self.add.recommendation_box], "route.proposal")))
        elif recommendation is not None:
            body.append(section("推荐语法",
                                p.button("route.recommendation", recommendation.title,
                                         partial(self.app.show_study_path_add,
                                                 recommendation_id=recommendation.entry_id,
                                                 expected_recommendation=recommendation, **route))))
        if self.add._route_progress is not None:
            if self.add._route_progress.texts:
                body.extend(caption(line) for line in self.add._route_progress.texts)
            if self.add._route_progress.has_filter:
                body.append(row(*(p.button(f"route.tree.filter.{key or 'all'}", label,
                                           partial(self.add.set_line_filter, key), selected=self.add.line_filter == key)
                                  for key, label in labels.LINE_FILTER_OPTIONS)))

        if self.add.header_slot.children:
            extra = self._route_scope(p)
            if extra:
                body.append(section("范围设定", *extra))
        if self.select and self.collection:
            body.append(form(f"收藏为个人路线 · 已选 {len(self.collection)} 项",
                             caption("仅保存标记的课程及必要前置，不改变选课和复习。"),
                             p.field("route.collect.title", self.collection_title,
                                     partial(setattr, self, "collection_title"), hint="个人路线名称"),
                             row(p.button("route.collect.save", "保存收藏路线", self._store_collection),
                                 p.button("route.collect.cancel", "取消收藏", self._cancel_collection))))
        body.append(section("路线目录", *self._tree(p)))
        if self.select and plan.can_save_route:
            body.append(form("个人路线",
                                p.button("route.create", labels.SAVE_ROUTE, self.add.toggle_route_save),
                                *widget_parts(p, [self.add.route_save_form], "route.create.form")))
        body.append(row(p.button("route.notes", "课程说明", self.app.show_study_path_notes, style="quiet"),
                        p.button("route.library", "自由查阅学习库", self.app.show_learning_library, style="quiet")))
        action_label = plan.action_caption
        if not self.start_after_submit and not (plan.removal and plan.removal.active):
            action_label = "加入所选内容"
        dock = [
            p.button("route.submit", action_label, self.add.submit, style="primary", enabled=plan.can_submit)
            if self.select else p.button("route.selection.open", "自选要加入的内容",
                                         partial(self.update, "select", True), style="primary")
        ]
        return p.page(body, dock=dock)

    __call__ = page

    def _tick(self, key):
        self.select = True
        self.add.tick(key)

    def _route_scope(self, p):
        from .arrangement.model import FocusScope
        from .study_path_runtime import StudyPathRuntimeMixin
        from .study_path_ui import focus_models
        scope = FocusScope("route", self.shown)
        model = focus_models(self.app, scope, include_pause=False)[0]
        if model is None:
            return []

        def update():
            StudyPathRuntimeMixin.study_arrangement(self.app).focus.with_scope(None if model.current else model.scope)
            self.app._refresh_study_path_header(self.shown)

        rows = [caption(value) for value in (*model.lines, *model.pause_lines)]
        if model.caption:
            rows.append(p.button("route.scope.focus", model.caption, update))
        return rows

    def _route_manager(self, p):
        app = self.app
        service = app.study_path_service()
        from .study_path_view_runtime import service as view_service
        from .study_path_views import display

        overview = service.routes_overview()["routes"]
        other = {item["route_id"]: item.get("next_section") for item in overview}
        model = build_route_list_model(overview, self.shown, view_service(app).library_titles())
        body = []
        for item in model.rows:
            rid = item.route_id
            key = "route.manage." + rid
            actions = []
            if next_section := other.get(rid):
                actions.append(caption("下一小节 · " + next_section["title"]))
            if item.can_view:
                actions.append(p.button(key + ".view", "查看", partial(app.show_study_path, route_id=rid)))
            if item.can_activate:
                actions.append(p.button(key + ".activate", "设为当前", partial(app.set_study_route_active, rid)))
            if item.available and item.show_enable_switch:
                actions.append(p.check(key + ".enabled", "启用此路线", item.enabled,
                                       partial(app.set_study_route_enabled, rid, not item.enabled)))
            if item.is_local:
                if self.renaming == rid:
                    actions.extend([
                        p.field(key + ".name", self.rename_text, partial(setattr, self, "rename_text"),
                                hint="个人路线名称"),
                        row(p.button(key + ".save", "保存名称", partial(self._save_title, rid)),
                            p.button(key + ".cancel", "取消", partial(self._edit_title, None, ""))),
                    ])
                elif self.delete == rid:
                    actions.extend([
                        caption(ROUTE_DELETE_HINT),
                        row(p.button(key + ".delete.confirm", "确认删除路线",
                                     partial(app.delete_study_route, rid, shown=self.shown), style="danger"),
                            p.button(key + ".delete.cancel", "取消", partial(self.update, "delete", None))),
                    ])
                else:
                    title = next(o["title"] for o in overview if o["route_id"] == rid)
                    actions.append(p.button(key + ".rename", "改名", partial(self._edit_title, rid, title)))
                    actions.append(p.button(key + ".delete", "删除路线", partial(self.update, "delete", rid),
                                            style="quiet"))
            body.append(section("", *actions, subtitle=item.body_text))
        if not body:
            body.append(caption(display.ROUTE_STATUS.get("active", "当前路线")))
        return body

    def _tree(self, p):
        from .admission.display import NodeModel

        items = self.add.native_tree
        if not items:
            return [caption(labels.FILTER_EMPTY)]
        result = []
        header = True
        for item in items:
            if not isinstance(item, NodeModel):
                parent, shown, total, _depth = item
                result.append(p.button(f"route.tree.{parent[0]}.{parent[1]}.more",
                                       f"展开更多（已显示 {shown}/{total} 项）", partial(self.add.show_more, parent)))
                continue
            key = f"route.tree.{item.key[0]}.{item.key[1]}"
            opened = item.key in self.add.expanded
            open_action = partial(self.add.open_detail, item.detail) if item.detail else partial(self.add.expand, item.key)
            title = item.title if item.detail else ("收起 · " if opened else "展开 · ") + item.title
            primary = p.button(key + ".open", title, open_action)
            actions = []
            if not item.detail:
                actions.append(p.button(key + ".detail", "详情", partial(self.add.open_node_detail, item.key),
                                        style="quiet"))
            if (self.select and item.key[0] == "entry" and
                    self.session.selection.entry_state(item.key[1]) in ("added", "completed")):
                eid = item.key[1]
                actions.append(p.button(key + ".collect", "取消收藏此课" if eid in self.collection else "收藏此课",
                                        partial(self._collect, eid), style="quiet"))
            contents = [entry(primary, *actions), caption(item.readable_status())]
            selectable = self.select or item.depth > 0
            if selectable:
                check, _, _, _ = self.add.node_controls[item.key]
                controls = [p.check(key + ".selected", f"选择{item.title}", check.value,
                                    partial(self._tick, item.key), enabled=item.enabled,
                                    mixed=getattr(check, "_study_selection_state", None) == "partial")]
                review = self.add.review_controls.get(item.key)
                if review is not None:
                    controls.append(p.check(key + ".review", f"复习{item.title}", review.value,
                                            partial(self.add.tick_review, item.key), enabled=review.enabled,
                                            mixed=getattr(review, "_study_review_state", None) == "partial"))
                contents = controls + contents
            result.append(_outline(contents, depth=item.depth, header=selectable and header))
            if selectable:
                header = False
        return result


class RouteDetail:
    """Keep one admission draft along the open route branch, including across Back."""

    @staticmethod
    def current(app, route_id):
        source = getattr(getattr(app, "_native_ui", None), "source", None)
        if isinstance(source, RouteDetail) and route_key(source.shown) == route_key(route_id):
            return source
        return None

    def __init__(self, app, children, key, heading, route_id):
        self.app, self.children, self.key, self.heading = app, children, key, heading
        self.shown = route_id or CORE_ROUTE_ID
        parent = getattr(getattr(app, "_native_ui", None), "source", None)
        if not isinstance(parent, (RoutePage, RouteDetail)) or parent.shown != self.shown:
            parent = None
        self.root = parent.root if isinstance(parent, RouteDetail) else parent
        self.session = parent.session if parent else None
        self.start_after_submit = parent.start_after_submit if parent else True
        self._sync_pauses = self.session is not None
        self._return_from_preview = False

    def preview(self, service, selection_key):
        model = service.resume(self.session, selection_key)
        self._return_from_preview = True
        return model

    def _toggle(self, key, *, review=False):
        service = self.app.study_admission().service
        if review:
            result = service.toggle_review(self.session, key)
        else:
            result = service.toggle(self.session, key)
            if self.root is not None:
                self.root.select = True
        if result.rejection or result.notice:
            self.app.alert(result.rejection or result.notice)

    def _checks(self, p, key, title):
        session = self.session
        tag = f"route.detail.{key[0]}.{key[1]}"
        status = session.selection.node_status(key, line_filter=session.line_filter)
        review = session.review.node_status(key, line_filter=session.line_filter) if session.review else None
        return [
            p.check(tag + ".selected", f"选课，{title}", status.enabled and status.checked_count == status.total_count,
                    partial(self._toggle, key), enabled=status.enabled, mixed=0 < status.checked_count < status.total_count),
            p.check(tag + ".review", f"复习，{title}", review is not None and review.state == "all",
                    partial(self._toggle, key, review=True), enabled=review is not None and review.enabled,
                    mixed=review is not None and review.state == "partial"),
        ]

    def __call__(self):
        p = StudyPage(self.key)
        service = self.app.study_admission().service
        if self.session is None:
            self.session, _ = service.open(route_id=self.shown)
        elif self._return_from_preview:
            # Add-only submission normally opens learning without refreshing the saved route.
            # Rebase once on return, retaining only choices that are still pending.
            service.refresh(self.session, expanded=())
            self._return_from_preview = False
        elif self._sync_pauses:
            service.sync_review(self.session)
        self._sync_pauses = False
        selection = self.session.selection
        parts, dock = [], []
        header = True
        try:
            for child in self.children:
                part = widget_part(p, child, self.key)
                if part is None:
                    continue
                key = getattr(child, "_study_node", None)
                if key and selection.has_line(key) and route_key(self.shown) == self.session.route_id:
                    if header and self.session.line_filter:
                        parts.append(caption("仅操作" + dict(labels.LINE_FILTER_OPTIONS)[self.session.line_filter]))
                    title = part.get("text") or selection.entry_title(key[1]) or "学习内容"
                    if key[0] == "entry" and part["kind"] == "row":
                        # The retained status label can predate a submission. Keep the study
                        # text and its readings, with the current status on a quieter line.
                        state = SECTION_STATES.get(selection.entry_state(key[1]), "未加入")
                        part = node("column", children=[part["children"][0], caption(state)])
                    part = _outline([*self._checks(p, key, title), part], header=header)
                    header = False
                parts.append(part)
        except UnsupportedWidget:
            return None
        pending = [f"{label} {count}" for label, count in (("待加入", selection.selected_count),
                                                          ("待移出", selection.removed_count)) if count]
        if pending:
            dock.append(p.button("route.detail.preview", "查看选择 · " + " · ".join(pending),
                                 partial(self.app.show_study_path_add, route_id=self.shown), style="primary"))
        return p.page([form(self.heading, *parts)], dock=dock)


def orientation_view(app, children, model):
    p = StudyPage()
    cards_end = 1 + int(model.chosen is None) + int(bool(model.notice)) + len(model.orientations)
    try:
        choice = widget_parts(p, children[1:cards_end], "orientation.mode")
        level = widget_parts(p, children[cards_end + 1:cards_end + 3], "orientation.depth")
        focus = widget_parts(p, children[cards_end + 3:-1], "orientation.focus")
        confirm = widget_parts(p, children[-1:], "orientation.confirm")
    except UnsupportedWidget:
        return None
    body = [
        section("每一轮从哪里开始", *choice),
        form("题型与假名学习深度", *level,
             p.button("orientation.types", "题型与新学节奏", app.show_learning_settings, style="quiet")),
        form("当前范围", *focus,
             p.button("orientation.ai.focus", "管理 AI 建议的复习重点", app.show_tutor_center, style="quiet")),
    ]
    return p.page(body, dock=confirm)
