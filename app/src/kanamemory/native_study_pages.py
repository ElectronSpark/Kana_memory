"""Domain page models for the Android Today, route, library and settings surfaces."""
from __future__ import annotations

from copy import deepcopy
from functools import partial
from toga.platform import current_platform

from .native_ui import Page, node, refresh


def native_args(factory):
    return {"native": factory} if current_platform == "android" else {}


def caption(value, style="muted"):
    return node("text", text=value, style=style)


def section(title, *children, subtitle=None, hero=False, header=()):
    return node("study_section", title=title, subtitle=subtitle or "",
                tone="hero" if hero else "normal", children=list(children), header=list(header))


def row(*children):
    return node("row", children=[{"weight": 1, **child} for child in children])


def form(title, *children):
    return node("card", children=[caption(title, "title"), *children])


def entry(*children):
    return node("study_entry", children=list(children))


def compact(*children):
    return node("study_compact", children=list(children))


def group(title, *children, trailing=()):
    return node("study_group", title=title, children=list(children), header=list(trailing))


class StudyPage:
    """Register only controls built for this showing."""

    def __init__(self, key=None):
        self.actions = {}
        self.inputs = {}
        self.images = {}
        self.private_fields = {}
        self.key = key

    def button(self, identity, label, callback, *, style="secondary", selected=False, enabled=True, description=""):
        if enabled:
            self.actions[identity] = callback
        return node("button", identity, text=label, style=style, selected=selected, enabled=enabled,
                    description=description)

    def field(self, identity, value, callback, *, hint="", submit=None, multiline=False, password=False):
        self.inputs[identity] = callback
        return node("field", identity, text=value, hint=hint, submit=submit, multiline=multiline, password=password)

    def check(self, identity, label, checked, callback, *, enabled=True, mixed=False):
        if enabled:
            self.actions[identity] = callback
        return node("checkbox", identity, text=label, checked=checked, enabled=enabled,
                    **({"mixed": True} if mixed else {}))

    def link(self, identity, caption, callback, *, icon, subtitle="", tile=False):
        return node("study_navigation", identity, action=self.button(identity, caption, callback),
                    icon=icon, subtitle=subtitle, tile=tile,
                    description=" · ".join(filter(None, (caption, subtitle))))

    def page(self, body, *, dock=(), layout="study", overlay=(), overlay_close=None):
        overlay_args = {"overlay": list(overlay), "overlay_close": overlay_close} if overlay else {}
        return Page(body=list(body), actions=self.actions, inputs=self.inputs, dock=list(dock),
                    key=self.key, layout=layout, images=self.images, **overlay_args)


def home_page(app, showing):
    from .arrangement.model import Orientation
    from .home.model import HomeActionKind, choose_orientation
    from .home_runtime import run_action
    from .study_goal import current, _restore_goal

    model = showing.native_model
    failed = getattr(showing, "overview_failed", False)
    loading = getattr(showing, "loading_course_overview", False)
    p = StudyPage()
    retry = (p.button("home.retry", "学习概况暂时不可用，点此重试", lambda: app.refresh_home_actions(),
                      style="quiet") if failed else None)
    if model is None:
        if loading or failed:
            queued = getattr(showing, "continue_after_path", False)
            body = [section("今日学习", *([retry] if failed else []), hero=True,
                            header=[p.button("home.records", "学习记录", app.show_progress, style="quiet")])]
            return p.page(body, dock=[p.button("home.primary", "正在准备练习…" if queued else "继续学习",
                                               app.continue_initial_home, style="primary")])
        return None

    def action(identity, label, command, **kwargs):
        return p.button(identity, label, partial(run_action, app, command, open_word_drill=app.open_home_word_drill),
                        **kwargs)

    def add_section(identity, command, label="加入", *, description=""):
        from .study_path_display import route_kwargs

        add = app._add_section_note if command.section_note else app._add_study_sections
        return p.button(identity, label, partial(add, (command.section_id,),
                                                start_learning=False, **route_kwargs(command.route_id)),
                        description=description)

    def subsection(identity, title, command, *, line="", mark=""):
        heading = f"{line} · {title}" if line else title
        items = [entry(
            p.button(identity + ".preview", heading,
                     partial(app.show_study_section, command.section_id, command.route_id)),
            add_section(identity + ".add", command, description=f"加入{line}小节 · {title}"),
        )]
        if mark:
            items.append(caption(mark))
        return items

    mode = "学习方式" if model.rows.invite else ("广度优先" if model.rows.breadth else "深度优先")
    minutes = model.rows.total_minutes
    record_label = "记录" if minutes is None else f"约 {minutes} 分 · 记录"
    top = [action("home.orientation", mode, model.open_orientation, style="quiet"),
           p.button("home.records", record_label, app.show_progress, style="quiet")]
    body = [retry] if failed else []
    if model.rows.invite:
        body.append(section("首次选择学习方式", caption(model.rows.invite_text),
                            row(action("home.breadth", model.rows.choose_breadth,
                                       choose_orientation(Orientation.BREADTH)),
                                action("home.thorough", model.rows.keep_thorough,
                                       choose_orientation(Orientation.THOROUGH)))))
    ready, instruction = model.ready_count, model.instruction_count
    metrics = []
    # Returning home disarms the live goal. Read its validated checkpoint
    # without arming a sitting or treating a future review as completion.
    store = getattr(app, "store", None)
    goal = (current(store) or _restore_goal(app)) if store is not None else None
    resume = model.resume_label
    if goal is not None:
        pending = goal.objectives.difference(goal.completed)
        metrics.append(caption(f"本轮还剩 {len(pending)} 张 · 待回访 {len(goal.revisits)} 张", "body"))
        if not goal.done:
            resume = resume or "继续学习"
    if not (loading or failed):
        metrics.append(caption(f"可答 {ready} 题", "body"))
        metrics.append(caption(f"新课及新方向 {instruction} 项", "body"))
        metrics.append(caption(f"待到期 {model.waiting_count} 题", "body"))
    if resume:
        headline = resume
    elif ready and instruction:
        headline = "优先学新知识" if model.rows.breadth else "优先复习"
    elif ready or instruction:
        headline = "本轮可学"
    elif model.restrictions:
        headline = "当前学习受限"
    elif model.waiting_count:
        headline = "等待复习"
    else:
        headline = model.hint or "本轮可学"
    if model.next_review_line:
        metrics.append(caption(model.next_review_line, "body"))
    body.insert(0, section(headline, node("study_metrics", children=metrics), hero=True, header=top))
    if model.restrictions:
        repairs = {
            "course": app.show_study_path_add, "material": app.show_ai_inbox,
            "input": app.show_learning_settings, "paused": app.show_learning_settings, "kana": app.show_practice_setup,
        }
        body.append(section("可学情况", *(
            p.button(f"home.restriction.{kind}", label, repairs[kind], style="quiet")
            for kind, label in model.restriction_actions)))

    route = model.route
    route_header = [caption(model.route_title, "title")]
    if route.total:
        route_header.append(caption(f"第 {route.position} / {route.total} 节"))
    route_header.append(action("home.route", model.route_page.caption, model.route_page.action, style="quiet"))
    route_body = [node("progress", value=route.completed, max=route.total)] if route.total else []
    route_stats = [caption(f"初学\u00a0{route.completed}\u00a0节 · 已加入\u00a0{model.added_sections}\u00a0节")]
    if model.rows.recent_lessons is not None:
        route_stats.append(caption(f"近\u00a07\u00a0天新学\u00a0{model.rows.recent_lessons}\u00a0课"))
    route_body.append(node("study_metrics", children=route_stats))
    if not (loading or failed):
        route_body.append(caption(f"部分加入 {model.partial_sections} 节"))
    route_body.extend(action(f"home.other.{other.action.route_id}", other.caption, other.action, style="quiet")
                      for other in model.other_routes)
    body.insert(1, section("", *route_body, header=route_header))

    unfinished = []
    if model.word_count:
        unfinished.append(("home.pending.word", model.word_drill.caption, app.open_home_word_drill))
    check_ids = set()
    for kind, identity, remaining in showing.native_checks:
        if identity in check_ids:
            continue
        check_ids.add(identity)
        if kind == "diagnostic":
            callback, title = app.continue_diagnostic, "继续掌握检查"
        else:
            callback, title = app.continue_retention_check, "继续新内容检查"
        label = title + (f" · 剩 {remaining} 项" if remaining else "")
        unfinished.append((f"home.pending.{kind}", label, partial(callback, identity)))
    if showing.shared_count:
        unfinished.append(("home.pending.share", f"分享收件箱 · {showing.shared_count} 项", app.show_material_share_inbox))
    if unfinished:
        shown = unfinished if showing.show_all_pending else unfinished[:2]
        visible = [p.button(identity, label, callback) for identity, label, callback in shown]
        if len(unfinished) > 2:
            def toggle_pending():
                showing.show_all_pending = not showing.show_all_pending
                refresh(app)

            more = p.button("home.pending.all", "收起" if showing.show_all_pending else f"全部 {len(unfinished)} 项",
                            toggle_pending, style="quiet")
            visible.append(more)
        body.append(section("待继续", *visible))

    next_rows = []
    if model.add_next is not None:
        item = model.add_next
        if item.action.kind is HomeActionKind.ADD_SECTIONS:
            next_rows.append(add_section("home.next.offer", item.action, item.caption))
        else:
            next_rows.append(action("home.next.offer", item.caption, item.action))
    if model.rows.note is not None and model.note_add is not None:
        note = model.rows.note
        next_rows.extend(subsection("home.next.note", note.title, model.note_add, line=model.note_line, mark=note.mark))
    for item in model.next_lines:
        command = item.button.action
        if command.kind is HomeActionKind.ADD_SECTIONS:
            next_rows.extend(subsection(f"home.next.{item.line}", item.title, command, line=item.line, mark=item.mark))
    selector = p.button("home.selection", "自选", app.show_study_path_add, style="quiet")
    if next_rows:
        body.append(group("下一节", *next_rows, trailing=(selector,)))
    else:
        body.append(p.button("home.selection", "自选要加入的内容", app.show_study_path_add, style="quiet"))
    if not (ready or instruction):
        options = [p.button("home.new_check", "检查掌握情况", app.show_retention_check_center)]
        if model.extra_entry is not None:
            options.insert(0, action("home.extra", model.extra_entry.caption, model.extra_entry.action))
        body.append(section("现在还可以", *options))
    if model.focus is not None or model.paused_line:
        scope = []
        if model.focus is not None:
            scope.append(entry(action("home.focus", model.focus.line, model.open_orientation),
                               action("home.focus.clear", model.focus.cancel, model.cancel_focus, style="quiet")))
            if model.focus.outside_due_line:
                scope.append(caption(model.focus.outside_due_line))
        if model.paused_line:
            scope.append(action("home.paused", model.paused_line, model.open_orientation, style="quiet"))
        body.append(section("学习范围", *scope))
    if model.orphans is not None:
        body.append(action("home.library.unavailable", model.orphans.caption, model.orphans.action))

    reopen = resume is not None
    if loading or failed:
        primary = p.button("home.primary", resume or "继续学习", app.continue_initial_home, style="primary")
    elif reopen:
        primary = p.button("home.primary", resume, app.continue_study_path, style="primary")
    else:
        primary = action("home.primary", model.primary.caption, model.primary.action, style="primary")
    then = model.primary.action.then
    if ready and not reopen and then and then.kind is HomeActionKind.CONTINUE:
        refresh_queue = p.button("home.refresh", "刷新并开始",
                                 partial(app.continue_study_path, _refresh_queue=True),
                                 description="刷新本轮可答的课程题并开始，保留作答进度和复习时间")
        return p.page(body, dock=[row({**refresh_queue, "weight": 5}, {**primary, "weight": 6})])
    return p.page(body, dock=[primary])


def practice_hub(app, *, katakana=None):
    from .extra_practice_runtime import open_extra

    def extra():
        if app._activate_practice_lane("main") is not False:
            return open_extra(app)

    p = StudyPage()
    return p.page([
        group("想加强什么",
                p.link("practice.tutor", "针对性练习 · 问 AI", app.show_tutor_center,
                       icon="✧", subtitle="看看最近反复卡在哪里"),
                p.link("practice.check", "掌握检查", app.show_retention_check_center,
                       icon="✓", subtitle="试做一组或查看上次结果"),
                p.link("practice.extra", "加练已学内容", extra,
                       icon="↺", subtitle="也可以只练未到期的题"),
                trailing=(p.button("practice.orientation", "学习安排", app.show_study_orientation, style="quiet"),)),
        compact(caption("专项练习", "title")),
        group("", p.link("practice.verbs", "形式与变化", lambda: app.show_verb_drill(),
                         subtitle="活用 · 数字 · 敬语 · 口语缩约 · 音变与派生构词", icon="形"),
              *([p.link("practice.katakana", "片假名专项", katakana, icon="カ")] if katakana else [])),
        group("",
              p.link("practice.kana", "假名专项", app.show_practice_setup, icon="あ"),
              p.link("practice.spelling", "单词拼写", app.show_word_drill_setup, icon="✎"),
              p.link("practice.course", "课程学习", app.continue_learning, icon="▤"),
              p.link("practice.ai", "AI 练习与语料", app.show_ai_center, icon="▱")),
        group("", p.link("practice.romaji", "罗马音转假名", app.show_romaji_input_tool, icon="あ")),
    ])


def settings_hub(app, model):
    p = StudyPage()
    return p.page([
        group("学习偏好",
                p.link("settings.scheduler", "调度器设置", app.show_scheduler_settings,
                       icon="序", subtitle="学习节奏 · 复习间隔 · 选题依据"),
                p.link("settings.learning", "学习安排与题型", app.show_learning_settings,
                       icon="学", subtitle="学习步骤 · 单词拼写默认输入方式"),
                p.link("settings.display", "显示", app.show_prompt_settings, icon="あ", subtitle="单手作答 · 正误触感 · 注音与音高"),
                p.link("settings.voice", "语音与手写", app.show_settings, icon="声")),
        group("数据与服务",
                p.link("settings.progress", "学习数据", app.show_learning_data,
                       icon="录", subtitle="记录管理、备份与恢复"),
                p.link("settings.library", "内容库", app.show_content_libraries,
                       icon="库", subtitle="导入、启用与版本管理"),
                p.link("settings.ai", "AI 服务", app.show_ai_service_settings, icon="AI")),
        group("帮助与反馈",
                p.link("settings.feedback", "反馈记录", app.show_feedback_manager, icon="⋯"),
                p.link("settings.sources", "关于与资料", app.show_notices, icon="i",
                       subtitle=f"{model.version} · {model.build_number}")),
    ])


class LibraryPage:
    """Query edits, tool visibility and filter disclosure belong to one library visit."""

    def __init__(self, app, model, *, saved_listening=None, draft=None, remember=None, restore_scroll=True):
        self.app = app
        self.model = model
        self.draft = model.query if draft is None else draft
        self.panel = None
        self.saved_listening = saved_listening
        self.remember = remember
        self.restore_scroll = restore_scroll

    def visit(self):
        from .learning.model import NativeLibraryVisit

        m = self.model
        return NativeLibraryVisit(m.family, m.page_feedback_fragment["offset"], m.query,
                                  self.draft, m.category, m.library)

    def open_kana(self):
        return self.app.show_kana(library_tab=self.apply, library_return=self.visit())

    def apply(self, *, family=None, offset=0, draft=None, category=None, library=None):
        m = self.model
        return self.app.show_learning_library(family=family or m.family, offset=offset,
                                              query=self.draft if draft is None else draft,
                                              category=m.category if category is None else category,
                                              library=m.library if library is None else library)

    def toggle(self, target):
        self.panel = None if self.panel == target else target
        refresh(self.app)

    def save_query(self, text):
        self.draft = text
        if self.remember is not None:
            self.remember(self.visit())

    def _filters(self, p):
        from .learning.model import ALL_LIBRARIES

        m = self.model
        categories = [p.button(f"library.filter.category.{i}", value, partial(self.apply, category=value),
                               selected=value == m.category) for i, value in enumerate(m.categories)]
        children = [caption("主题", "title"), node("grid", children=categories, columns=2)]
        if m.multiple_libraries:
            owners = [p.button(f"library.filter.owner.{i}", value, partial(self.apply, library=value),
                               selected=value == m.library) for i, value in enumerate(m.library_names)]
            children += [caption("所属库", "title"), node("grid", children=owners, columns=2)]
        children.append(p.button("library.filters.clear", "重置筛选",
                                 partial(self.apply, draft="", category="全部主题", library=ALL_LIBRARIES),
                                 style="quiet"))
        return section("筛选", *children)

    def _tools(self, p):
        app = self.app
        specs = [
            ("查阅", [("words", "查找全部词库", app.show_words if self.model.show_all_words_button else None),
                    ("characters", "汉字详解", getattr(app, "show_character_catalog", None)),
                    ("examples", "例句库", app.show_example_library), ("ai", "AI 学习助手", app.show_ai_center)]),
            ("阅读与听力", [("reader", "本地阅读与摘录", getattr(app, "show_local_reading", None)),
                       ("listen", "先听上次原稿", partial(self.saved_listening, None) if self.saved_listening else None),
                       ("shares", "分享收件箱", app.show_material_share_inbox)]),
            ("学习数据与转换", [("bank", "学习题库", app.show_question_bank),
                          ("records", "学习记录浏览", app.show_records_browse),
                          ("romaji", "罗马音转假名", app.show_romaji_input_tool)]),
        ]
        icons = {"words": "▤", "characters": "字", "examples": "文", "ai": "✧",
                 "reader": "▱", "listen": "♪", "shares": "⋯", "bank": "✓", "records": "◷", "romaji": "あ"}
        return [group(title, *(p.link(f"library.tools.{identity}", label, callback, icon=icons[identity])
                               for identity, label, callback in actions if callback is not None))
                for title, actions in specs]

    def page(self):
        from .learning.model import ALL_LIBRARIES

        m, app = self.model, self.app
        p = StudyPage(f"library:{m.family}:{m.page_feedback_fragment['offset']}")
        if self.remember is not None:
            self.remember(self.visit())
        tabs = [p.button("library.tab.kana", "假名", self.open_kana)]
        tabs.extend(p.button(f"library.tab.{family}", title, partial(self.apply, family=family),
                             selected=m.family == family)
                    for family, title in (("word", "单词"), ("grammar", "语法"), ("pronunciation", "读音规则")))
        filters = [value for value, default in ((m.category, "全部主题"), (m.library, ALL_LIBRARIES))
                   if value != default]
        tools_button = p.button("library.tools", "收起工具" if self.panel == "tools" else "工具",
                                partial(self.toggle, "tools"), selected=self.panel == "tools", style="quiet")
        search = p.button("library.search", "搜索", self.apply, style="quiet")
        filtered = bool(filters or m.query.strip())
        filter_button = p.button("library.filters", f"筛选 {len(filters)}" if filters else "筛选",
                                 partial(self.toggle, "filters"), selected=self.panel == "filters", style="quiet")
        body = [
            node("study_tabs", children=tabs),
            node("study_search", key="library.query.row", children=[
                {"weight": 1, "gap": 0, **p.field("library.query", self.draft, self.save_query,
                                                  hint="日文、读音、罗马音或中文", submit="library.search")},
                {"gap": 0, **search}]),
            compact(caption(next((tab["text"] for tab in tabs if tab["selected"]), "学习库"), "title"),
                    filter_button, tools_button),
        ]
        if filtered:
            reset = p.button("library.reset", "重置",
                             partial(self.apply, draft="", category="全部主题", library=ALL_LIBRARIES), style="quiet")
            body.append(compact(caption(" · ".join(filters) if filters else m.query), reset))
        if self.panel == "filters":
            body.append(self._filters(p))
        body.append(caption(m.count_line))
        if m.next_item is not None:
            body.append(group("", p.link("library.learn.next", "学习下一项",
                                         lambda: app.enroll_learning(deepcopy(m.next_item)),
                                         icon="▷", subtitle="按当前筛选顺序")))
        if not m.entries and not m.unavailable_rows:
            body.append(caption("没有匹配的课程，试试其他关键词或重置筛选。" if filtered
                                else "这个分类暂无可用课程。"))
        for other in m.other_tab_counts:
            body.append(p.button(f"library.more.{other.family}", other.label, partial(self.apply, family=other.family)))
        results = []
        for item in m.entries:
            def open_detail(record=item.item):
                return app.show_learning_detail(deepcopy(record))

            key = f"library.item.{item.item['id']}"
            title = item.item["title"]
            reading = item.reading if item.reading != title else ""
            status = " · ".join(filter(None, (item.displayed_status, item.library_label)))
            action = p.button(key, title, open_detail, description=" · ".join(
                filter(None, (title, reading, item.meaning, status))))
            controls = [action]
            if (item.reading and not item.item.get("personal_reading", {}).get("pending")
                    and getattr(getattr(app, "platform", None), "tts_ready", False)):
                controls.append(p.button(key + ".audio", "试听", partial(app.speak_text, item.reading),
                                         style="quiet", description=f"试听 {title}"))
            results.append(node("study_library_item", key, children=controls, reading=reading, meaning=item.meaning,
                                status=status, study=bool(item.study_title_length)))
        if results:
            body.append(group("", *results))
        pager = []
        if m.has_previous:
            pager.append(p.button("library.previous", "上一页", partial(self.apply, offset=m.previous_offset,
                                                                     draft=m.query)))
        if m.has_next:
            pager.append(p.button("library.next", "下一页", partial(self.apply, offset=m.next_offset, draft=m.query)))
        if pager:
            body.append(row(*pager))
        if m.unavailable_heading:
            body.append(section(m.unavailable_heading, *(caption(item.text) for item in m.unavailable_rows)))
        overlay = []
        if self.panel == "tools":
            close = p.button("library.tools.close", "收起", partial(self.toggle, "tools"), style="quiet")
            overlay = [compact(caption("学习库工具", "title"), close), *self._tools(p)]
        rendered = p.page(body, overlay=overlay, overlay_close="library.tools.close")
        rendered.restore_root_scroll = self.restore_scroll
        return rendered


def kana_library(controls, on_tab=None):
    from .native_widget_controls import UnsupportedWidget, widget_parts

    p = StudyPage()
    try:
        body = widget_parts(p, controls, "kana.library")
    except UnsupportedWidget:
        return None
    if on_tab is not None:
        tabs = [p.button("kana.tab.current", "假名", lambda: None, selected=True, enabled=False)]
        tabs.extend(p.button(f"kana.tab.{family}", title, partial(on_tab, family=family))
                    for family, title in (("word", "单词"), ("grammar", "语法"), ("pronunciation", "读音规则")))
        body.insert(0, node("study_tabs", children=tabs))
    return p.page(body)


def retention_center(model, cb):
    from .retention.model import CenterMode

    p = StudyPage()
    body = []
    if model.active_id and model.mode in {CenterMode.ACTIVE_DIAGNOSTIC, CenterMode.ACTIVE_CHECK}:
        resume = cb.on_continue_diagnostic if model.mode is CenterMode.ACTIVE_DIAGNOSTIC else cb.on_continue_check
        body.append(section("上次未完成", caption(f"剩 {model.active_remaining} 项"),
                            p.button("check.resume", "继续检查", partial(resume, model.active_id), style="primary")))
    else:
        choices = []
        if model.show_reentry:
            choices.extend([p.button("check.reentry", "由浅到深检查", cb.on_reentry_scope),
                            p.button("check.dismiss", "继续原计划", cb.on_dismiss_reentry)])
        choices.extend([p.button("check.scope", "检查已学内容", cb.on_open_scope),
                        p.button("check.word", "试做 3 项新单词", partial(cb.on_start_check, "word")),
                        p.button("check.grammar", "试做 3 项新语法", partial(cb.on_start_check, "grammar"))])
        body.append(section("选择检查方式", *choices))
        records = []
        if model.latest_diagnostic_id:
            records.append(p.button("check.last.diagnostic", "上次掌握检查结果",
                                    partial(cb.on_continue_diagnostic, model.latest_diagnostic_id)))
        if model.latest_check_id:
            records.append(p.button("check.last.retention", "上次检查结果",
                                    partial(cb.on_continue_check, model.latest_check_id)))
        if model.saved_ai_plan_id:
            records.append(p.button("check.saved.ai", "上次 AI 检查建议",
                                    partial(cb.on_restore_ai_plan, model.saved_ai_plan_id)))
        for form in model.recent_forms:
            records.append(p.button(f"check.draft.{form.form_id}", form.title,
                                    partial(cb.on_open_scope_form, form.form_id)))
        if records:
            body.append(section("检查记录", *records))
    body.append(p.button("check.settings", "练习设置", cb.on_open_settings, style="quiet"))
    return p.page(body)


class ProgressPage:
    def __init__(self, app, model, groups, *, load_groups=None):
        self.app = app
        self.model = model
        self.groups = groups
        self.load_groups = load_groups
        self.selected = "overview"
        self.explain = False

    def select(self, tab):
        if tab != "overview" and self.load_groups is not None:
            self.load_groups()
            self.load_groups = None
        self.selected = tab
        refresh(self.app)

    def toggle_explain(self):
        self.explain = not self.explain
        refresh(self.app)

    def page(self):
        from .native_widget_controls import UnsupportedWidget, widget_parts

        p = StudyPage()
        app = self.app
        options = (("overview", "概况"), ("course", "课程"), ("kana", "假名"))
        body = [row(*(p.button("records.tab." + key, name, partial(self.select, key), selected=key == self.selected)
                      for key, name in options))]
        if self.selected != "overview":
            try:
                parts = widget_parts(p, self.groups.get(self.selected, ()), f"records.{self.selected}")
            except UnsupportedWidget:
                return None
            return p.page([*body, form(dict(options)[self.selected], *parts)])
        m = self.model
        if m is not None:
            today = m.days[-1]
            stats = [
                caption(f"{today.total} 分钟", "title"),
                node("study_metrics", children=[caption(f"新内容 {today.new} 分"), caption(f"课程复习 {today.course} 分"),
                                               caption(f"假名 {today.kana} 分")]),
                p.button("records.explain", "收起统计说明" if self.explain else "统计说明", self.toggle_explain, style="quiet"),
            ]
            if self.explain:
                stats.extend([caption(m.note), caption(m.units_note), caption(m.days_heading, "title"),
                              *(caption(item.line) for item in m.days)])
                if m.lines_line:
                    stats.append(caption(m.lines_line))
            body.append(section("今日学习", *stats))
            body.append(section("主线进度", caption(m.route_line), caption(f"初学完成 {m.route_completed} / {m.route_total} 节"),
                                *([node("progress", value=m.route_completed, max=m.route_total)] if m.route_total else []),
                                caption(f"已加入 {m.route_added} 节 · 部分加入 {m.route_partial} 节"),
                                caption(m.learned_line),
                                p.button("records.route", "学习路线", app.show_study_path, style="quiet")))
            body.append(section("复习与回看", *(caption(item.line) for item in m.reviews)))
        body.append(section("查阅记录",
                            p.button("records.browse", "浏览记录", app.show_records_browse),
                            p.button("records.cards", "管理记忆卡片", app.show_cards)))
        return p.page(body)
