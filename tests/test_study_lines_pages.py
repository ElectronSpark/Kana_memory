"""The two-line design's first part on the pages: the add page's lines and quick choices, the home's line buttons
and the mark on B10's note (fake UI and the add-content service over a fake path service; no course content).

The add page: each line's next section, the mark 建议先加, the readiness line
现在能出：…, the missing lessons and 一并加入 (a tick), the three quick choices
(加入勾选 by route order, 只勾选词汇, 只勾选语法) and the preview's line for each
quick choice by line, and the page without a readiness
table or after a failed plan. The service: the lines of a plan (the selection
counts as known), adding by line, 一并加入 and the readiness job. The home:
加入下一节词汇 · … / 加入下一节语法 · … where 加入下一小节 · … stood, never twice the
section the card offers. B10's note: the mark and the reason.
"""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from kanamemory import ui_components as component_ui
from kanamemory.admission import display
from kanamemory.admission.assembly import StoreAdmission
from kanamemory.admission.display import AddDelta, AddPageModel, LineRow, LinesModel, PlanModel, Prerequisites
from kanamemory.admission.ui import add_page
from kanamemory import admission_workload
from kanamemory.arrangement.display import HomeRowsModel, SectionNote
from kanamemory.arrangement.model import RouteFacts
from kanamemory.arrangement.ui.section_note import section_note_rows
from kanamemory.home.display import compose
from kanamemory.home.model import HomeActionKind
from kanamemory.home.ui import home_page
from kanamemory.route_mix.readiness import Readiness
from kanamemory.study_lines import GRAMMAR, WORD, route_lines
from kanamemory.study_routes import CORE_ROUTE_ID
from support.fake_ui import View, descendants


@pytest.fixture
def fake_ui(monkeypatch):
    def label(text, **style):
        return View(text=text, style=style)

    def button(text, handler, **style):
        return View(text=text, on_press=handler, style=style)

    def text_input(placeholder="", **kw):
        field = View(**kw)
        field.placeholder = placeholder
        return field

    monkeypatch.setattr(component_ui, "label", label)
    monkeypatch.setattr(component_ui, "button", button)
    monkeypatch.setattr(component_ui, "col", lambda *children, **kw: View(*children, style=kw))
    monkeypatch.setattr(component_ui, "row", lambda *children, **kw: View(*children, style=kw))
    monkeypatch.setattr(component_ui.toga, "TextInput", text_input)
    monkeypatch.setattr(component_ui, "current_platform", "windows-fake")
    return View


def texts(widget):
    return [str(node.text) for node in descendants(widget) if node.text]


def press(widget, caption):
    control = next(node for node in descendants(widget) if node.text == caption and node.on_press)
    control.on_press(control)


# ------------------------------------------------------------------ the add-content service

# Stage a (unit u: s0 [e0, e0b] words, s1 [e1] grammar), stage b (unit u3: s3 [e3] a word).
TREE = [("a", "u", "s0", "认识假名", [("e0", "手紙", "word"), ("e0b", "新しい", "word")]),
        ("a", "u", "s1", "表达身份", [("e1", "名前", "grammar")]),
        ("b", "u3", "s3", "稍后再见", [("e3", "また", "word")])]


class LinePaths:
    """A path service over TREE for the add-content service: reads, plans, plan_next by line and readiness."""

    def __init__(self, readiness=None):
        self.states = {eid: "new" for *_, entries in TREE for eid, _, _ in entries}
        self.readiness = readiness
        self.log, self.jobs = [], []

    def enroll(self, *ids):
        self.states.update(dict.fromkeys(ids, "added"))

    def overview(self, route_id=None):
        stages = []
        for stage_id, unit_id, section_id, title, entries in TREE:
            if not stages or stages[-1]["id"] != stage_id:
                stages.append({"id": stage_id, "title": stage_id, "units": []})
            units = stages[-1]["units"]
            if not units or units[-1]["id"] != unit_id:
                units.append({"id": unit_id, "title": unit_id, "sections": []})
            rows = [{"id": eid, "title": name, "kind": "learning", "family": family, "content_id": "word:" + eid,
                     "state": self.states[eid]} for eid, name, family in entries]
            units[-1]["sections"].append({"id": section_id, "title": title, "unit_id": unit_id, "entries": rows,
                                          "new_count": sum(row["state"] == "new" for row in rows)})
        sections = [s for stage in stages for unit in stage["units"] for s in unit["sections"]]
        return {"stages": stages, "next_section": next((s for s in sections if s["new_count"]), None)}

    def preview_entries(self, ids, route_id=None, *, removing=()):
        selected = [eid for eid in ids if self.states[eid] == "new"]
        return {"selected_entry_ids": selected, "prerequisite_entry_ids": [], "entry_ids": selected,
                "selected_count": len(selected), "prerequisite_count": 0, "total_count": len(selected),
                "section_count": 1, "summary": f"已选 {len(selected)} 项"}

    def plan_next(self, count, route_id=None, line=None):
        from kanamemory.study_lines import next_sections
        self.log.append(("plan_next", count, line))
        return next_sections(self.overview(), count, line)

    @contextmanager
    def read_operation(self, *, now=None):
        read = SimpleNamespace(service=self, check_active=lambda: None, overview=self.overview,
                               preview_entries=self.preview_entries, plan_next=self.plan_next)
        yield read

    def line_readiness(self, content_ids, *, kinds=None):
        self.log.append(("line_readiness", tuple(content_ids)))
        return self.readiness

    def line_readiness_job(self, content_ids):
        self.jobs.append(tuple(content_ids))
        return lambda: True


GRAMMAR_NEEDS_E3 = Readiness({"word:e1": {"application": [("t1", ["word:e3"])], "understanding": [("t2", [])]},
                              "word:e0": {}, "word:e0b": {}})


def service_of(paths, *, breadth=False, monkeypatch):
    snapshot = {"new_item_count": 0, "new_direction_count": 0, "new_reference_count": 0,
                "pending_intro_count": 0, "ready_unit_count": 0, "waiting_unit_count": 0}
    monkeypatch.setattr(admission_workload, "admission_snapshot", lambda ctx, plan, **kw: dict(snapshot))
    service = StoreAdmission.for_store(object(), object(), paths=lambda: paths).service
    service._breadth = lambda: breadth
    return service


def test_native_branch_shares_both_columns_without_committing_enrollment(fake_ui, monkeypatch):
    from kanamemory import native_route_pages as native
    from kanamemory.study_path_views import display
    from kanamemory.study_path_views.ui import pages

    paths = LinePaths()
    paths.enroll("e0")
    service = service_of(paths, monkeypatch=monkeypatch)
    paused, opened = set(), []

    def pause(members, value):
        (paused.update if value else paused.difference_update)(members)
        return paused

    service._paused_members = lambda: paused
    service._set_review_paused = pause
    session, _ = service.open()
    root = native.RoutePage(None, None, session, shown=CORE_ROUTE_ID, start_after_submit=False)
    app = SimpleNamespace(_native_ui=SimpleNamespace(source=root), study_admission=lambda: SimpleNamespace(service=service),
                          show_study_path_add=lambda **kw: opened.append(kw))

    def project(p, widget, key):
        if widget.on_press:
            return p.button(key + widget.text, widget.text, lambda: widget.on_press(widget))
        if widget.children:
            return native.row(*(native.caption(child.text) for child in widget.children))
        return native.caption(widget.text)

    def last_row(page):
        rows = [part for part in page.body[0]["children"] if part["kind"] == "study_outline"]
        return rows[-1]["children"]

    monkeypatch.setattr(native, "widget_part", project)
    unit = paths.overview()["stages"][0]["units"][0]
    stage_rows = pages.build_stage_page("", focus_widgets=[], unit_rows=display.build_unit_rows([unit]),
                                       on_open_unit=opened.append)
    stage = native.RouteDetail(app, stage_rows, "stage:a", "单元", None)
    page = stage()
    row = page.body[0]["children"][-1]
    assert row["columns"] == ["选课", "复习"] and not page.dock
    add, review, title = row["children"]
    assert add["mixed"] and not add["checked"] and review["checked"]
    page.actions[title["id"]]()
    assert opened == ["u"] and not session.selection.selected_count
    app._native_ui.source = stage
    unit_rows = pages.build_unit_page("", focus_widgets=[], has_remaining=True,
                                      section_rows=display.build_section_rows(unit["sections"]),
                                      on_open_unit_add=opened.append, on_open_section=opened.append)
    branch = native.RouteDetail(app, unit_rows, "unit:u", "小节", None)
    page = branch()
    assert sum("columns" in part for part in page.body[0]["children"]) == 1
    page.actions["route.detail.section.s1.selected"]()
    assert root.select and session.selection.selected_entry_ids == ["e1"]
    app._native_ui.source = branch
    model = display.build_section_page_model("s0", unit["sections"][0], external_lines=[], following_section_id=None)
    rows = pages.build_section_page(model, focus_widgets=[], on_continue=opened.append, on_add_following=opened.append,
                                    on_open_section_add=opened.append, on_open_kana_detail=opened.append,
                                    on_mark_read=opened.append)
    leaf = native.RouteDetail(app, rows, "section:s0", "本节内容", None)
    app._native_ui.source = leaf
    leaf().actions["route.detail.entry.e0b.selected"]()
    assert last_row(stage())[0]["checked"]
    leaf().actions["route.detail.entry.e0.review"]()
    assert paused == {"word:e0"} and session.selection.selected_entry_ids == ["e0b", "e1"]
    assert last_row(stage())[1]["mixed"]
    leaf().actions["route.detail.entry.e0.selected"]()
    assert session.selection.removed_entry_ids == ["e0"] and paths.states["e0"] == "added"
    preview = leaf()
    assert "待加入 2" in preview.dock[0]["text"] and "待移出 1" in preview.dock[0]["text"]
    preview.actions["route.detail.preview"]()
    current = native.RouteDetail.current(app, **opened[-1])
    assert current.session is session and not current.start_after_submit
    assert native.RouteDetail.current(app, "other") is None
    assert current.preview(service, None).plan.removal.active
    assert service.submit(session, expanded=()).outcome == "rejected"
    assert paths.states["e0"] == "added"
    assert "待移出 1" in leaf().dock[0]["text"]
    current.preview(service, ("section", "s0"))
    assert session.selection.selected_entry_ids == ["e0b", "e1"] and not session.selection.removed_count
    paths.enroll("e0b", "e1")
    restored = leaf()
    assert not restored.dock and not session.selection.selected_count
    assert last_row(restored)[-1]["children"][-1]["text"] == "已加入"
    assert last_row(stage())[0]["checked"]


def test_native_direct_detail_scopes_to_active_filter_and_disables_unavailable_review(monkeypatch):
    from kanamemory import native_route_pages as native

    paths = LinePaths()
    service = service_of(paths, monkeypatch=monkeypatch)
    service._paused_members = None
    app = SimpleNamespace(study_admission=lambda: SimpleNamespace(service=service), show_study_path_add=lambda: None)
    monkeypatch.setattr(native, "widget_part", lambda *args: native.caption("内容"))
    detail = native.RouteDetail(app, [SimpleNamespace(_study_node=("unit", "u")),
                                      SimpleNamespace(_study_node=("section", "s1"))], "stage:a", "单元", None)
    detail()
    detail.session.line_filter = WORD
    page = detail()
    assert "route.detail.section.s1.selected" not in page.actions
    assert "route.detail.unit.u.review" not in page.actions
    page.actions["route.detail.unit.u.selected"]()
    assert detail.session.selection.selected_entry_ids == ["e0", "e0b"]


def test_home_refresh_and_delayed_read_use_the_same_device_kinds():
    from kanamemory.home.service import HomeOverviewService

    seen = []
    path = LinePaths().overview()
    service = SimpleNamespace(line_readiness=lambda ids, *, kinds: seen.append(tuple(kinds())))
    enabled = ("grammar_meaning",)
    lines = HomeOverviewService._lines(service, path, kinds=enabled)
    snapshot = (path, None, HomeOverviewService.line_view(lines), enabled)
    assert not HomeOverviewService.lines_changed(service, snapshot)
    assert seen == [enabled, enabled]


@pytest.mark.parametrize(("enabled", "message"), [
    (("understanding",), "理解 1／应用 0。可先练理解，应用题暂不可用"),
    (("application",), "理解 0／应用 1。可先练应用，理解题暂不可用"),
    ((), "可先看讲解"),
])
def test_grammar_preview_distinguishes_absent_kinds_from_a_missing_word(enabled, message):
    table = Readiness({"word:e1": {key: [(key, ())] for key in enabled}, "word:e0": {}, "word:e0b": {}},
                      expected={"word:e1": ("understanding", "application")})
    lines = route_lines(LinePaths().overview(), readiness=table)
    row = LinesModel.of(lines).rows[1]
    assert message in row.readiness
    assert not row.word_choices and not row.missing_ids
    assert not lines.lines[1].verdict.ready


def test_mixed_grammar_section_does_not_hide_a_lesson_with_no_application_tasks():
    route = LinePaths().overview()
    from kanamemory.study_lines import route_sections
    section = next(s for s in route_sections(route) if s["id"] == "s1")
    section["entries"].append({"id": "other", "kind": "learning", "family": "grammar", "state": "new"})
    table = Readiness({"word:e1": {"understanding": [("a", ())]},
                       "other": {"understanding": [("b", ())], "application": [("c", ())]}},
                      expected={"word:e1": ("understanding", "application")})
    row = LinesModel.of(route_lines(route, readiness=table)).rows[1]
    assert "理解 2／应用 1" in row.readiness and "1 门缺应用题" in row.readiness
    assert len(row.lesson_gaps) == 1
    assert "当前题型缺应用题。按计划学后可先练理解 1 题" in row.lesson_gaps[0].text


def test_missing_lesson_details_show_the_reason_and_shrink_after_selecting_background(fake_ui):
    lessons = [{"id": str(i), "kind": "learning", "family": "grammar", "title": f"语法{i}", "state": "new"}
               for i in range(7)]
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "条件", "new_count": 7, "entries": lessons},
        {"id": "w", "title": "词汇", "new_count": 1, "entries": [
            {"id": "e", "content_id": "word:x", "kind": "learning", "family": "word",
             "title": "雨", "state": "new"}]},
    ]}]}]}
    table = {str(i): {"understanding": [("one", ())]} for i in range(7)}
    table["0"]["application"] = [("needs", ("word:x",))]
    table["1"] = {}
    table["6"]["application"] = [("ok", ())]
    table["word:x"] = {}
    ready = Readiness(table, expected={str(i): ("understanding", "application") for i in range(7)})
    model = LinesModel.of(route_lines(route, readiness=ready))
    page, ops = build(model)
    press(page.lines, "查看缺题的 6 门课")
    assert "「语法0」应用题还缺背景知识。按计划学后可先练理解 1 题。" in texts(page.lines)
    assert "「语法1」当前题型缺理解、应用题。可先看讲解。" in texts(page.lines)
    assert not any("语法5" in s for s in texts(page.lines))
    press(page.lines, "再看 1 门课")
    assert any("语法5" in s for s in texts(page.lines))
    assert not any("语法6" in s for s in texts(page.lines))
    press(page.lines, "收起缺题课程")
    newer = LinesModel.of(route_lines(route, readiness=ready, ticked=["e"]))
    page._draw_lines(newer)
    press(page.lines, "查看缺题的 5 门课")
    assert not any("语法0" in s for s in texts(page.lines))
    assert not ops.calls


def test_each_plan_draws_both_lines_with_the_selection_known(monkeypatch):
    paths = LinePaths(GRAMMAR_NEEDS_E3)
    service = service_of(paths, breadth=True, monkeypatch=monkeypatch)
    session, model = service.open()
    lines = model.plan.lines
    assert [(row.line, row.section_id) for row in lines.rows] == [(WORD, "s0"), (GRAMMAR, "s1")]
    word, grammar = lines.rows
    # s0 is preselected (as today): its words count as known; the grammar lesson misses e3 (s3).
    # Breadth, nothing unlearned: route order says s0 first (a word section), marked.
    assert word.text == "下一节词汇：认识假名" + display.SUGGESTED and word.suggested and word.readiness == ""
    assert grammar.text == "下一节语法：表达身份" and not grammar.suggested
    assert grammar.readiness == "按计划学后预计：理解 1／应用 0"
    assert grammar.missing == "还缺：また（稍后再见）" and grammar.missing_ids == ("e3",)
    assert lines.suggestion == "" and lines.reason == ""
    # 一并加入 ticks e3: the grammar section is ready, nothing is missing any more.
    delta = service.select_entries(session, grammar.missing_ids)
    assert "e3" in session.selection.selected_entry_ids
    ready = delta.plan.lines.rows[1]
    assert ready.readiness.splitlines() == [
        "按计划学后预计：理解 1／应用 1", "本次所选和必要前置学完后，本节预计多练应用 +1。"]
    assert ready.missing == ""


def test_the_suggestion_is_marked_and_a_grammar_section_waits_for_its_word_section(monkeypatch):
    paths = LinePaths(GRAMMAR_NEEDS_E3)
    paths.enroll("e0", "e0b")   # the word line has added but unlearned content: (a) suggests grammar
    service = service_of(paths, breadth=True, monkeypatch=monkeypatch)
    _, model = service.open()
    lines = model.plan.lines
    assert [row.section_id for row in lines.rows] == ["s3", "s1"]
    # (c) the grammar section misses e3: the suggestion is e3's word section, which is the word line's next one.
    assert lines.rows[0].text == "下一节词汇：稍后再见" + display.SUGGESTED and lines.rows[0].suggested
    assert lines.reason == "「表达身份」的题还要用到 1 项没加入的内容，先加「稍后再见」。"
    # 深度优先: the route's next section (s1) is the suggestion, as today, without a reason.
    _, thorough = service_of(paths, breadth=False, monkeypatch=monkeypatch).open()
    assert thorough.plan.lines.rows[1].suggested and thorough.plan.lines.reason == ""


def test_adding_by_line_ticks_the_next_sections_of_that_line(monkeypatch):
    paths = LinePaths()
    service = service_of(paths, monkeypatch=monkeypatch)
    session, _ = service.open()
    service.clear(session)
    service.select_next(session, "2", WORD)
    assert session.selection.selected_entry_ids == ["e0", "e0b", "e3"]
    service.clear(session)
    service.select_next(session, "1", GRAMMAR)
    assert session.selection.selected_entry_ids == ["e1"]
    service.select_next(session, "1")   # by route order: plan_next without a line, as today
    assert ("plan_next", 1, None) in paths.log and ("plan_next", 1, GRAMMAR) in paths.log
    assert session.selection.selected_entry_ids == ["e0", "e0b", "e1"]
    assert service.select_next(session, "x", WORD).rejection == display.COUNT_INVALID


@pytest.mark.parametrize("line,added", [(None, ("e0",)), (WORD, ("e0", "e0b")), (GRAMMAR, ("e1",))])
def test_changed_preview_never_ticks_a_different_section_or_partial_members(monkeypatch, line, added):
    paths = LinePaths()
    service = service_of(paths, monkeypatch=monkeypatch)
    session, _ = service.open()
    service.preview_sections(session, "1")
    paths.enroll(*added)
    refused = service.select_next(session, "1", line)
    assert refused.rejection and refused.refresh_preview
    assert not session.selection.selected_entry_ids
    service.refresh(session, expanded=(), preview_text="1")
    assert not service.select_next(session, "1", line).rejection
    assert session.selection.selected_entry_ids == {None: ["e0b"], WORD: ["e3"], GRAMMAR: []}[line]


def test_mixed_change_shows_full_additions_and_removals_separately():
    plan = dict(summary="原摘要", selected_entry_ids=["target"], prerequisite_entry_ids=["a", "b"],
                selected_count=1, prerequisite_count=2, total_count=3, section_count=2)
    removal = display.RemovalModel(direct_count=1, total_count=1)
    model = PlanModel.planned(plan, {}, "", routes_line=None, can_save_route=True, removal=removal)
    added, removed = model.summary.splitlines()
    assert added == "待加入 3 项（勾选 1 项、必要前置 2 项） · 涉及 2 小节"
    assert removed == display.removal_summary(removal)
    assert model.action_caption == display.SUBMIT_BOTH and plan["summary"] == "原摘要"


def test_the_preview_names_what_each_quick_choice_will_tick(monkeypatch):
    paths = LinePaths()
    service = service_of(paths, monkeypatch=monkeypatch)
    session, _ = service.open()
    preview = service.preview_sections(session, "2")
    # 加入勾选's block as before, then one line per quick choice by line.
    assert (preview.heading, preview.titles, preview.remainder) == ("将勾选 2 节", ("认识假名", "表达身份"), "")
    assert [line.text for line in preview.lines] == ["只勾选词汇：2 节 · 认识假名、稍后再见", "只勾选语法：1 节 · 表达身份"]
    assert preview.feedback["line_sections"] == {WORD: ["s0", "s3"], GRAMMAR: ["s1"]}
    assert preview.feedback["planned_count"] == 2 and preview.feedback["valid"] is True
    # What a line names is exactly what its button then ticks.
    entries = {section_id: [eid for eid, _, _ in rows] for _, _, section_id, _, rows in TREE}
    for line in preview.lines:
        service.clear(session)
        service.select_next(session, "2", line.line)
        assert session.selection.selected_entry_ids == [eid for sid in line.section_ids for eid in entries[sid]]
    # A line without any section left; an invalid count has the error alone.
    paths.enroll("e1")
    assert [line.text for line in service.preview_sections(session, "1").lines] == [
        "只勾选词汇：1 节 · 认识假名", "只勾选语法：没有可加的小节"]
    assert service.preview_sections(session, "1").feedback["line_sections"] == {WORD: ["s0"], GRAMMAR: []}
    invalid = service.preview_sections(session, "x")
    assert invalid.error == display.COUNT_INVALID and invalid.lines == () and "line_sections" not in invalid.feedback


def test_native_shortcut_rebases_after_an_external_enrollment_and_requires_another_tap(fake_ui, monkeypatch):
    from kanamemory.admission.service import AddOperations

    monkeypatch.setattr(component_ui.toga, "Switch", lambda text, **kw: View(text=text, **kw))
    paths = LinePaths()
    service = service_of(paths, monkeypatch=monkeypatch)
    session, model = service.open()
    messages = []
    page = add_page.AddPage(model, AddOperations(service, session), live=lambda: True,
                            on_submit=lambda shown: None, on_save_route=lambda title: None,
                            on_detail=lambda detail: None, on_switch_route=lambda rid: None, alert=messages.append)
    page.toggle_shortcut()
    assert "认识假名" in texts(page.section_preview)
    paths.enroll("e0", "e0b")
    press(page.shortcut, "加入勾选")
    assert messages and "没有勾选" in messages[-1] and not session.selection.selected_entry_ids
    assert "表达身份" in texts(page.section_preview)
    press(page.shortcut, "加入勾选")
    assert session.selection.selected_entry_ids == ["e1"]


def test_a_line_of_the_preview_names_three_titles_then_the_whole_count():
    sections = [f"s{index}" for index in range(5)]
    titles = ["一", "二", "三", "四", "五"]
    assert display.LinePreview.of(WORD, sections, titles).text == "只勾选词汇：5 节 · 一、二、三 等"
    assert display.LinePreview.of(GRAMMAR, sections[:3], titles[:3]).text == "只勾选语法：3 节 · 一、二、三"
    assert display.LinePreview.of(GRAMMAR, (), ()).text == "只勾选语法：没有可加的小节"


def test_the_add_page_draws_the_line_previews_below_the_block(fake_ui):
    page, ops = build(LINES)
    lines = (display.LinePreview.of(WORD, ["s3"], ["动物"]), display.LinePreview.of(GRAMMAR, (), ()))
    preview = display.ShortcutPreview.planned("1", 1, [{"id": "s3", "title": "动物"}], [{"id": "s3", "title": "动物"}],
                                              lines=lines)
    ops.preview_sections = lambda count_text: preview
    page.toggle_shortcut()
    assert texts(page.section_preview) == ["将勾选 1 节", "动物", "只勾选词汇：1 节 · 动物", "只勾选语法：没有可加的小节"]
    assert page.section_preview._feedback_fragment["line_sections"] == {WORD: ["s3"], GRAMMAR: []}
    ops.preview_sections = lambda count_text: display.ShortcutPreview.invalid(count_text)
    page.section_count.value = "x"
    page.preview_sections()
    assert texts(page.section_preview) == [display.COUNT_INVALID]


def test_without_a_readiness_table_the_lines_have_no_readiness_and_the_job_reads_it(monkeypatch):
    paths = LinePaths(None)
    service = service_of(paths, monkeypatch=monkeypatch)
    session, model = service.open()
    assert [row.readiness for row in model.plan.lines.rows] == ["", ""]
    assert [row.missing for row in model.plan.lines.rows] == ["", ""]
    job = service.readiness_job(session)
    assert job() is True and paths.jobs == [("word:e0", "word:e0b", "word:e1")]


# ------------------------------------------------------------------ the add page (fake UI)

def plan(lines=None, **changes):
    feedback = {"kind": "study_path_selection", "version": 1, "valid": True, "selected_entry_ids": ["e0"]}
    values = dict(workload_text="", workload={}, lines=lines)
    values.update(changes)
    return PlanModel("已选 1 项 · 涉及 1 小节", True, True, feedback, **values)


LINES = LinesModel((LineRow(WORD, "s3", "下一节词汇：动物" + display.SUGGESTED, True, "现在能出：理解 4"),
                    LineRow(GRAMMAR, "s1", "下一节语法：は", False, "现在能出：理解 6／应用 1",
                            "还缺：猫（动物）", ("e3",))),
                   reason="「は」的题还要用到 1 项没加入的内容，先加「动物」。")


class Ops:
    def __init__(self):
        self.calls = []
        self.delta = AddDelta((), plan(LINES))

    def rows(self, expanded):
        return ()

    def toggle(self, key):
        return self.delta

    def clear(self, *, replan=True):
        return self.delta

    def select_next(self, count_text, line=None):
        self.calls.append(("select_next", count_text, line))
        return self.delta

    def select_entries(self, entry_ids):
        self.calls.append(("select_entries", tuple(entry_ids)))
        return AddDelta((), plan(None))

    def select_optional_word(self, entry_id, *, selected=True):
        self.calls.append(("select_optional_word" if selected else "unselect_optional_word", entry_id))
        return AddDelta((), plan(None))

    def preview_sections(self, count_text):
        from kanamemory.admission.display import ShortcutPreview
        return ShortcutPreview({"kind": "study_path_add_preview"}, heading="将勾选 1 节")

    def prerequisites(self, *, open):
        return Prerequisites(0, False)

    def selection_feedback(self):
        return {"kind": "study_path_selection"}

    def refresh(self, **kw):
        return None


def build(lines, alive=True, on_detail=lambda detail: None):
    ops = Ops()
    model = AddPageModel((), frozenset(), plan(lines), False, prerequisites=Prerequisites(0, False))
    page = add_page.AddPage(model, ops, live=lambda: alive, on_submit=lambda shown: None,
                            on_save_route=lambda title: None, on_detail=on_detail,
                            on_switch_route=lambda rid: None, alert=lambda message: None)
    return page, ops


def test_the_add_page_draws_the_lines_under_the_main_button(fake_ui):
    page, ops = build(LINES)
    widgets = page.widgets()
    assert widgets.index(page.lines) == widgets.index(page.action) + 1
    assert texts(page.lines) == ["下一节词汇：动物 · 建议先加", "现在能出：理解 4", "下一节语法：は",
                                 "现在能出：理解 6／应用 1", "还缺：猫（动物）", "一并加入",
                                 "「は」的题还要用到 1 项没加入的内容，先加「动物」。"]
    marked = page.lines.children[0]
    assert marked.style["bold"] is True and marked.style["color"] == component_ui.GREEN
    assert page.lines.children[2].style["bold"] is False
    press(page.lines, "一并加入")
    assert ops.calls == [("select_entries", ("e3",))]
    # The answer's plan has no lines (a page without them): the block is empty.
    assert texts(page.lines) == []


def test_recommendation_marks_only_the_entries_currently_in_the_plan(fake_ui):
    from dataclasses import replace
    from kanamemory.study_lines import Recommendation, OptionalWord

    page, ops = build(LINES)
    page._recommendation = Recommendation("g", "语法", 3, (), (OptionalWord("w", "会議", 2),), 0)
    page._draw_plan(replace(plan(LINES), feedback={"selected_entry_ids": ["g"], "prerequisite_entry_ids": ["w"]}))
    labels = texts(page.recommendation_box)
    assert "这门语法已在计划中" in labels and "已在计划中 · 会議" in labels
    assert "取消勾选 会議" not in labels
    assert "勾选这门语法" not in labels and "可先练理解" in labels[0]
    page._draw_plan(plan(LINES))
    assert "勾选这门语法" in texts(page.recommendation_box)
    press(page.recommendation_box, "选补 会議（多 2 道理解题）")
    assert ops.calls == [("select_optional_word", "w")]


def test_optional_actions_show_only_for_unselected_words_and_never_reveal_stimuli(fake_ui):
    from dataclasses import replace
    from kanamemory.study_lines import OptionalWord, Recommendation

    page, ops = build(LINES)
    gains = {
        ("understanding", "a"): dict(input_mode="choice", kind="grammar_audio_meaning", answer="secret"),
        ("application", "b"): dict(input_mode="multi_cloze", kind="grammar_cloze"),
        ("application", "c"): dict(input_mode="reorder", kind="grammar_transform"),
    }
    word = OptionalWord.from_gains("w", "会議", gains)
    page._recommendation = Recommendation("g", "语法", 3, (), (word,))
    page._draw_plan(plan(LINES))
    hint = "学会后预计多练听句选义 1 题、选词填空 1 题、重排 1 题"
    assert hint in texts(page.recommendation_box)
    assert "secret" not in repr(word)
    page._draw_plan(replace(plan(LINES), feedback={"selected_entry_ids": ["w"]}))
    assert hint not in texts(page.recommendation_box)
    assert "已在计划中 · 会議" in texts(page.recommendation_box)
    assert not ops.calls
    undo = next(node for node in descendants(page.recommendation_box) if node.text == "取消勾选 会議")
    undo.on_press(undo)
    undo.on_press(undo)
    assert ops.calls == [("unselect_optional_word", "w")]
    assert hint in texts(page.recommendation_box)


def test_recommended_grammar_does_not_treat_all_introduced_words_as_familiar(fake_ui):
    from kanamemory.study_lines import BackgroundAnswers, Recommendation
    page, _ = build(LINES)
    stats = BackgroundAnswers.for_words({"a", "b", "c", "d"}, {
        "a": {"reading"}, "b": {"understanding"}, "c": {"reading", "understanding"}, "other": {"reading"}})
    assert stats == BackgroundAnswers(4, 2, 2, 1)
    page._recommendation = Recommendation("g", "语法", 3, (), (), background=stats)
    page._draw_plan(plan(LINES))
    assert "涉及 4 个背景词。按各项最近一次正式作答统计，独立答对词义 2 个、读音 2 个，两项都答对 1 个。" in texts(page.recommendation_box)
    assert BackgroundAnswers.for_words(set(), {}) is None


def test_word_guidance_is_optional_and_does_not_enroll_or_reveal_other_lessons(fake_ui):
    from kanamemory.study_lines import BackgroundReview, OptionalWord, Recommendation

    page, ops = build(LINES)
    word = OptionalWord("p", "出発", 2, actions=(("选义", 2),))
    page._recommendation = Recommendation("g", "语法", 3, (), (), pending_words=(word,),
                                          review_words=(BackgroundReview("切符", 2, ("读音",), (("读音", "きっぷ"),)),))
    page._draw_plan(plan(LINES))
    box = page.recommendation_box
    assert not any("切符" in text or "出発" in text for text in texts(box))
    toggle = next(node for node in descendants(box) if node.text == "查看背景词建议")
    toggle.on_press(toggle)
    assert "切符 · 可复习读音 · 涉及 2 题" in texts(box)
    assert "出発 · 学会后预计多练选义 2 题" in texts(box)
    assert not any(node.on_press and "出発" in node.text for node in descendants(box))
    assert "读音 · きっぷ" not in texts(box)
    reveal = next(node for node in descendants(box) if node.text == "核对读音（不计分）")
    reveal.on_press(reveal)
    assert "读音 · きっぷ" in texts(box)
    hide = next(node for node in descendants(box) if node.text == "再遮一次")
    hide.on_press(hide)
    assert "读音 · きっぷ" not in texts(box)
    toggle.on_press(toggle)
    toggle.on_press(toggle)
    reveal.on_press(reveal)
    assert "读音 · きっぷ" not in texts(box)
    toggle.on_press(toggle)
    assert "查看背景词建议" in texts(box)
    page._recommendation = None
    page._draw_plan(plan(LINES))
    toggle.on_press(toggle)
    assert not ops.calls and not any("出発" in text for text in texts(box))


def test_replaced_recommendation_cannot_reselect_a_word_or_grammar(fake_ui):
    from kanamemory.study_lines import Recommendation, OptionalWord

    page, ops = build(LINES)
    page._recommendation = Recommendation("g", "语法", 3, (), (OptionalWord("w", "計画", 0, 2),), 0)
    page._draw_plan(plan(LINES))
    old = [node for node in descendants(page.recommendation_box) if node.on_press]
    assert len(old) == 2
    page._draw_plan(plan(LINES))
    for control in old:
        control.on_press(control)
    assert not ops.calls
    press(page.recommendation_box, "选补 計画（多 2 道应用题）")
    assert ops.calls == [("select_optional_word", "w")]


def test_single_word_choice_ticks_only_that_word_and_is_independent_of_save(fake_ui):
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "语法", "new_count": 1, "entries": [
            {"id": "p", "kind": "learning", "family": "grammar", "state": "new"}]},
        {"id": "w", "title": "选补", "new_count": 2, "optional": True, "entries": [
            {"id": eid, "content_id": word, "title": word, "kind": "learning", "family": "word", "state": "new"}
            for eid, word in [("e1", "会議"), ("e2", "計画")]]}]}]}]}
    readiness = Readiness({"p": {"application": [("x", ["会議"]), ("y", ["計画"])]}})
    page, ops = build(LinesModel.of(route_lines(route, readiness=readiness, breadth=True)))
    assert "一并加入" not in texts(page.lines)
    press(page.lines, "选补 会議（学后预计应用 +1）")
    assert ops.calls == [("select_entries", ("e1",))]
    unknown = LinesModel.of(route_lines(route, readiness=Readiness({"p": {}}))).rows[0]
    assert "暂无可估算" in unknown.readiness
    assert not unknown.missing_ids and not unknown.word_choices


def test_selected_supplements_can_be_inspected_and_withdrawn_only_once(fake_ui):
    words = tuple((str(i), word) for i, word in enumerate(("会議", "予定", "変更", "参加", "来週")))
    page, ops = build(LinesModel(selected_words=words))
    calls = []

    def withdraw(key):
        calls.append(key)
        return AddDelta((), plan(LinesModel(selected_words=words[:-1])))

    ops.unselect_supplement = withdraw
    press(page.lines, "查看本次选补 · 5 个词")
    press(page.lines, "再看 1 个词")
    stale = next(v for v in descendants(page.lines) if v.text == "取消选补「来週」")
    press(page.lines, "收起本次选补")
    stale.on_press(stale)
    assert not calls
    press(page.lines, "查看本次选补 · 5 个词")
    press(page.lines, "再看 1 个词")
    current = next(v for v in descendants(page.lines) if v.text == "取消选补「来週」")
    current.on_press(current)
    current.on_press(current)
    assert calls == ["4"] and "查看本次选补 · 4 个词" in texts(page.lines)


def test_optional_word_shows_the_lessons_it_helps_in_a_mixed_grammar_section(fake_ui):
    entries = [{"id": eid, "kind": "learning", "family": "grammar", "title": title, "state": "new"}
               for eid, title in [("p", "たら"), ("q", "なら")]]
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "条件", "new_count": 2, "entries": entries},
        {"id": "w", "title": "选补", "new_count": 1, "optional": True, "entries": [
            {"id": "e", "content_id": "w1", "title": "会議", "kind": "learning", "family": "word", "state": "new"}
        ]}]}]}]}
    readiness = Readiness({"p": {"application": [("x", ["w1"]), ("x", ["w1"]), ("y", ["w1", "w2"])],
                                 "understanding": [("z", ["w1"]), ("z", [])]},
                           "q": {"application": [("x", ["w1"])], "understanding": [("a", ["w1"])]}})
    page, ops = build(LinesModel.of(route_lines(route, readiness=readiness, breadth=True)))
    assert "可多练「たら」1 题、「なら」2 题" in texts(page.lines)
    press(page.lines, "选补 会議（学后预计理解 +1、应用 +2）")
    assert ops.calls == [("select_entries", ("e",))]


def test_back_from_gap_detail_rebases_selection_and_restores_the_expanded_lesson(fake_ui, monkeypatch):
    from kanamemory.admission.service import AddOperations

    monkeypatch.setattr(component_ui.toga, "Switch", lambda text, **kw: View(text=text, **kw))
    paths = LinePaths(GRAMMAR_NEEDS_E3)
    service = service_of(paths, monkeypatch=monkeypatch)
    session, model = service.open(selection_key=("section", "s0"))
    opened = []
    page = add_page.AddPage(model, AddOperations(service, session), live=lambda: True,
                            on_submit=lambda shown: None, on_save_route=lambda title: None,
                            on_detail=opened.append, on_switch_route=lambda rid: None, alert=pytest.fail)
    press(page.lines, "查看缺题的 1 门课")
    press(page.lines, "看「名前」讲解")
    assert opened == [("learning", "word:e1")]
    assert session.selection.selected_entry_ids == ["e0", "e0b"]
    paths.enroll("e0")
    paths.readiness = None
    page.rebase()
    assert session.selection.selected_entry_ids == ["e0b"]
    assert "看「名前」讲解" not in texts(page.lines)
    paths.readiness = GRAMMAR_NEEDS_E3
    page.refresh_plan()
    assert "看「名前」讲解" in texts(page.lines)
    press(page.lines, "收起缺题课程")
    page.rebase()
    assert "看「名前」讲解" not in texts(page.lines)
    assert session.selection.selected_entry_ids == ["e0b"]


def test_gap_return_follows_identity_across_pages_and_only_offers_a_different_valid_course(fake_ui):
    from dataclasses import replace
    from kanamemory.study_lines import Recommendation
    entries = [{"id": f"e{i}", "kind": "learning", "family": "grammar", "content_id": f"grammar:{i}",
                "title": f"规则{i}", "state": "new"} for i in range(8)]
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "语法", "new_count": 8, "entries": entries}]}]}]}
    ids = [e["content_id"] for e in entries]
    ready = Readiness({cid: {} for cid in ids}, expected={cid: ("understanding",) for cid in ids})

    def lines():
        return LinesModel.of(route_lines(route, readiness=ready))

    page, ops = build(lines())
    offer = Recommendation("other", "条件", 4, (), ())
    caption = "也可勾选「条件」 · 可练理解 4 题"
    page._recommendation = offer
    page._draw_plan(plan(lines()))
    press(page.lines, "查看缺题的 8 门课")
    assert "看「规则7」讲解" not in texts(page.lines)
    press(page.lines, "看「规则0」讲解")
    entries.reverse()
    page._draw_plan(plan(lines()))
    assert "看「规则0」讲解" in texts(page.lines)
    stale = next(node for node in descendants(page.lines) if node.text == caption)
    for proposal in (None, replace(offer, entry_id="e2"), replace(offer, ready_questions=0)):
        page._recommendation = proposal
        page._draw_plan(plan(lines()))
        assert caption not in texts(page.lines)
    stale.on_press(stale)
    page._recommendation = offer
    for key in ("selected_entry_ids", "prerequisite_entry_ids"):
        page._draw_plan(replace(plan(lines()), feedback={key: ["other"]}))
        assert caption not in texts(page.lines)
    page.line_filter = WORD
    page._draw_plan(plan(lines()))
    assert caption not in texts(page.lines)
    page.line_filter = None
    page._draw_plan(plan(lines()))
    assert not ops.calls
    ops.select_recommendation = lambda eid: ops.calls.append(("recommend", eid)) or ops.delta
    button = next(node for node in descendants(page.lines) if node.text == caption)
    button.on_press(button)
    button.on_press(button)
    assert ops.calls == [("recommend", "other")]


def test_gap_detail_uses_the_lesson_identity_without_ticking_and_ignores_old_buttons(fake_ui):
    ids = ("grammar:first", "grammar:second")
    entries = [{"id": f"entry-{i}", "content_id": cid, "kind": "learning",
                "family": "grammar", "title": "条件", "state": "new"} for i, cid in enumerate(ids)]
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "语法", "new_count": 2, "entries": entries}]}]}]}
    readiness = Readiness({ids[0]: {}, ids[1]: {"understanding": [("q", ())]}},
                          expected={cid: ("understanding", "application") for cid in ids})
    model = LinesModel.of(route_lines(route, readiness=readiness))
    opened = []
    page, ops = build(model, on_detail=opened.append)

    def buttons():
        press(page.lines, "查看缺题的 2 门课")
        return [n for n in descendants(page.lines) if n.text == "看「条件」讲解"]

    first, second = buttons()
    second.on_press(second)
    first.on_press(first)
    press(page.lines, "收起缺题课程")
    first.on_press(first)
    first, second = buttons()
    page._draw_lines(model)
    second.on_press(second)
    assert opened == [("learning", ids[1]), ("learning", ids[0])]
    assert not ops.calls


def test_missing_direction_can_be_opened_from_its_lesson_without_adding_a_section(fake_ui):
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "语法", "new_count": 3, "entries": [
            {"id": key, "kind": "learning", "family": "grammar", "title": key, "state": "new"}
            for key in ("なら", "たら", "ば")]},
        {"id": "w", "title": "选补", "optional": True, "new_count": 3, "entries": [
            {"id": f"e{i}", "content_id": f"w{i}", "kind": "learning", "family": "word",
             "title": name, "state": "new"} for i, name in enumerate(("会議", "来週", "遅れる"))]},
    ]}]}]}
    readiness = Readiness({
        "なら": {"understanding": [("u", ["w0"])],
                  "application": [("a", ["w0"]), ("a", ["w0"]), ("b", ["w0"]), ("c", ["w1"]),
                                  ("d", ["w1", "w2"]), ("e", ["w1", "w2"]), ("f", ["w1", "w2"])]},
        "たら": {"understanding": [("u", [])], "application": [("a", ["w2", "w1"])]},
        "ば": {"application": [("a", ["w1", "other"])]},
    }, expected={"ば": ["understanding", "application"]})

    def plan(*chosen):
        return LinesModel.of(route_lines(route, readiness=readiness, ticked=chosen))

    model = plan()
    row = next(row for row in model.rows if row.lesson_gaps)
    one = "选补「会議」 · 学后预计可练理解 1 题、应用 2 题"
    two = "选补「来週」和「遅れる」 · 学后预计可练应用 1 题"
    assert tuple(g.actions for g in row.lesson_gaps) == (((("e0",), one),), ((("e1", "e2"), two),), ())
    page, ops = build(model)
    assert one not in texts(page.lines)
    press(page.lines, "查看缺题的 3 门课")
    stale = next(n for n in descendants(page.lines) if n.text == one)
    press(page.lines, "收起缺题课程")
    stale.on_press(stale)
    assert not ops.calls
    press(page.lines, "查看缺题的 3 门课")
    stale = next(n for n in descendants(page.lines) if n.text == two)
    press(page.lines, one)
    page._draw_lines(plan("e0"))
    stale.on_press(stale)
    assert ops.calls == [("select_entries", ("e0",))]
    press(page.lines, "查看缺题的 2 门课")
    press(page.lines, two)
    assert ops.calls[-1] == ("select_entries", ("e1", "e2"))
    page._draw_lines(plan("e0", "e1"))
    press(page.lines, "查看缺题的 2 门课")
    assert "选补「遅れる」 · 学后预计可练应用 1 题" in texts(page.lines)
    assert one not in texts(page.lines) and two not in texts(page.lines)


def test_paired_supplements_only_tick_the_named_entries_after_explicit_selection(fake_ui):
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "语法", "new_count": 1, "entries": [
            {"id": "p", "kind": "learning", "family": "grammar", "title": "なら", "state": "new"}]},
        {"id": "w", "title": "选补", "new_count": 3, "optional": True, "entries": [
            {"id": f"e{i}", "content_id": f"w{i}", "kind": "learning", "family": "word",
             "title": name, "state": "new"} for i, name in enumerate(("会議", "来週", "遅れる"))]},
    ]}]}]}
    ready = Readiness({"p": {"application": [("first", ["w2", "w0"])]}})
    model = LinesModel.of(route_lines(route, readiness=ready))
    page, ops = build(model)
    title = "勾选「会議」和「遅れる」"
    assert title not in texts(page.lines)
    press(page.lines, "看看两词一起学的收益")
    assert "「なら」预计多练应用 +1" in texts(page.lines)
    stale = next(n for n in descendants(page.lines) if getattr(n, "text", "") == title)
    press(page.lines, "收起两词选补")
    stale.on_press(stale)
    assert not ops.calls
    press(page.lines, "看看两词一起学的收益")
    press(page.lines, title)
    assert ops.calls == [("select_entries", ("e0", "e2"))]
    changed = LinesModel.of(route_lines(route, readiness=ready, ticked=["e0"]))
    page._draw_lines(changed)
    assert "看看两词一起学的收益" not in texts(page.lines)
    assert "选补 遅れる（学后预计应用 +1）" in texts(page.lines)


def test_more_optional_words_preview_all_lesson_gains_without_selecting_or_reusing_stale_buttons(fake_ui):
    lessons = [{"id": k, "kind": "learning", "family": "grammar", "title": name, "state": "new"}
               for k, name in zip("pqr", ("たら", "なら", "ば"))]
    names = ("会議", "予定", "変更", "参加", "来週", "病気")
    words = [{"id": f"e{i}", "content_id": f"w{i}", "kind": "learning", "family": "word",
              "title": name, "state": "new"} for i, name in enumerate(names)]
    route = {"stages": [{"id": "s", "units": [{"id": "u", "sections": [
        {"id": "g", "title": "条件", "new_count": len(lessons), "entries": lessons},
        {"id": "w", "title": "选补", "new_count": len(words), "optional": True, "entries": words},
    ]}]}]}
    readiness = Readiness({k: {"application": [(f"form{i}", [f"w{i}"]) for i in range(6)]} for k in "pqr"})
    lines = route_lines(route, readiness=readiness, breadth=True)
    verdict = lines.get(GRAMMAR).verdict
    assert not verdict.missing and len(verdict.optional_words) == 2
    assert len(verdict.additional_optional_words) == 4
    page, ops = build(LinesModel.of(lines))
    assert not any("病気" in title for title in texts(page.lines))
    press(page.lines, "查看另外 1 门课")
    assert "「ば」1 题" in texts(page.lines)
    press(page.lines, "收起其余课程")
    assert "「ば」1 题" not in texts(page.lines)
    press(page.lines, "查看更多选补词（还有 4 个）")
    assert not any("病気" in title for title in texts(page.lines))
    press(page.lines, "查看更多选补词（还有 1 个）")
    caption = "选补 病気（学后预计应用 +3）"
    stale = next(node for node in descendants(page.lines) if node.text == caption)
    press(page.lines, "收起更多选补词")
    stale.on_press(stale)
    assert not ops.calls and caption not in texts(page.lines)
    press(page.lines, "查看更多选补词（还有 4 个）")
    press(page.lines, "查看更多选补词（还有 1 个）")
    press(page.lines, caption)
    stale.on_press(stale)
    assert ops.calls == [("select_entries", ("e5",))]
    revised = route_lines(route, readiness=readiness, breadth=True, ticked=["e5"]).get(GRAMMAR).verdict
    assert revised.counts == (("application", 3),)
    assert revised.selection_gains == (("application", 3),)
    view = display.LinesModel.of(route_lines(route, readiness=readiness, breadth=True, ticked=["e5"]))
    assert any("本节预计多练应用 +3" in row.readiness for row in view.rows)
    assert all(w.entry_id != "e5" for w in (*revised.optional_words, *revised.additional_optional_words))


def test_the_shortcut_has_three_quick_choices_by_route_and_by_line(fake_ui):
    page, ops = build(LINES)
    page.toggle_shortcut()
    assert [text for text in texts(page.shortcut) if text in {display.ADD_PREVIEWED, *display.ADD_LINE.values()}] == [
        "加入勾选", "只勾选词汇", "只勾选语法"]
    page.section_count.value = "2"
    press(page.shortcut, "加入勾选")
    press(page.shortcut, "只勾选词汇")
    press(page.shortcut, "只勾选语法")
    assert ops.calls == [("select_next", "2", None), ("select_next", "2", WORD), ("select_next", "2", GRAMMAR)]


def test_replaced_line_choices_and_closed_shortcuts_cannot_change_the_selection(fake_ui):
    page, ops = build(LINES)
    page.toggle_shortcut()
    old = [node for box in (page.shortcut, page.lines) for node in descendants(box) if node.on_press]
    assert len(old) >= 4
    page.toggle_shortcut()
    page.toggle_shortcut()
    page._draw_plan(PlanModel.failed("过期", [], can_save_route=True))
    for node in old:
        node.on_press(node)
    assert ops.calls == []
    press(page.shortcut, "加入勾选")
    assert len(ops.calls) == 1


def test_a_dead_page_ignores_the_line_controls(fake_ui):
    page, ops = build(LINES, alive=False)
    page.toggle_shortcut()
    press(page.shortcut, "只勾选语法")
    press(page.lines, "一并加入")
    assert ops.calls == []


def test_a_page_without_lines_or_after_a_failed_plan_shows_none(fake_ui):
    page, _ = build(None)
    assert texts(page.lines) == []
    page, _ = build(LINES)
    page._draw_plan(PlanModel.failed("出错了", ["e0"], can_save_route=True))
    assert texts(page.lines) == []


def test_lines_model_of_route_lines_names_the_suggestion_apart_when_it_is_no_lines_next_section():
    route = {"stages": [{"id": "a", "units": [{"id": "u", "sections": [
        {"id": "g1", "title": "は", "new_count": 1, "entries": [
            {"id": "p", "content_id": "p", "kind": "learning", "family": "grammar", "state": "new"}]},
        {"id": "w1", "title": "动物", "new_count": 1, "entries": [
            {"id": "a", "content_id": "a", "kind": "learning", "family": "word", "state": "new"}]},
        {"id": "w2", "title": "更多", "new_count": 1, "entries": [
            {"id": "b", "content_id": "b", "kind": "learning", "family": "word", "state": "new", "title": "猫"}]}]}]}]}
    readiness = Readiness({"p": {"application": [("t1", ["b"])]}, "a": {}})
    model = LinesModel.of(route_lines(route, readiness=readiness, breadth=True))
    assert [row.text for row in model.rows] == ["下一节词汇：动物", "下一节语法：は"]
    assert model.suggestion == "建议先加：更多"
    assert model.reason == "「は」的题还要用到 1 项没加入的内容，先加「更多」。"


# ------------------------------------------------------------------ the home

def home(**changes):
    values = dict(rows=HomeRowsModel(), focus=None, route=RouteFacts(), no_new_content=False, route_id=CORE_ROUTE_ID,
                  route_title="主线", core=True, has_work=True, ready=0, waiting=0, instruction=0, blocked_content=0,
                  blocked_material=0, blocked_input=0, blocked_kana=0, next_section=("w1", "动物"), others=(),
                  orphans=0, libraries_page=False, word_count=0, completed=0, total=9, added=0, partial=0,
                  next_change_at=None, line_sections=(("词汇", "w1", "动物"), ("语法", "g1", "は")))
    values.update(changes)
    return compose(**values)


@pytest.mark.parametrize("busy", [True, False])
def test_home_grammar_button_carries_the_displayed_proposal(busy):
    from kanamemory.study_lines import Recommendation, OptionalWord
    proposal = Recommendation("g", "语法", 3, (), (OptionalWord("w", "会議", 2),), 0)
    model = home(recommendation=proposal, has_work=busy)
    action = model.add_next.action if busy else model.primary.action.then
    assert action.kind == HomeActionKind.PREVIEW_RECOMMENDATION
    assert action.recommendation_id == "g" and action.recommendation == proposal


def test_the_line_buttons_take_the_place_of_the_next_section_button():
    model = home()
    assert model.add_next is None
    assert [button.caption for button in model.line_next] == ["加入下一节词汇 · 动物", "加入下一节语法 · は"]
    assert [(b.action.kind, b.action.section_id, b.action.route_id) for b in model.line_next] == [
        (HomeActionKind.ADD_SECTIONS, "w1", CORE_ROUTE_ID), (HomeActionKind.ADD_SECTIONS, "g1", CORE_ROUTE_ID)]
    # A route next section on neither line keeps 加入下一小节 · …; nothing by line: as before.
    kana = home(next_section=("k", "あ行"), line_sections=())
    assert kana.add_next.caption == "加入下一小节 · あ行" and kana.line_next == ()


def test_a_line_never_repeats_the_section_the_card_offers():
    noted = home(rows=HomeRowsModel(note=SectionNote("g1", "は")))
    assert [button.caption for button in noted.line_next] == ["加入下一节词汇 · 动物"]
    idle = home(has_work=False)
    assert idle.primary.action.then.section_id == "w1"
    assert [button.caption for button in idle.line_next] == ["加入下一节语法 · は"]


def test_the_home_page_draws_the_line_buttons_after_the_next_section_button(fake_ui):
    model = home()
    card, column, stats, pressed = View(), View(), View(), []
    home_page.draw_home(model, action_slot=card, secondary_slot=column, stats_label=stats,
                        on_action=lambda action, widget: pressed.append(action))
    assert texts(column)[:2] == ["加入下一节词汇 · 动物", "加入下一节语法 · は"]
    press(column, "加入下一节语法 · は")
    assert pressed == [model.line_next[1].action]
    assert column.children[1].style.get("multiline") is True


def test_b10s_note_carries_the_mark_and_the_reason(fake_ui):
    note = SectionNote("w2", "动物", mark="建议先加 · 词汇", reason="「は」的题还要用到 1 项没加入的内容，先加「动物」。")
    added = []
    rows = section_note_rows(note, on_add_next=added.append)
    assert [row.text for row in rows] == ["已加入的内容都学过了", "建议先加 · 词汇",
                                          "「は」的题还要用到 1 项没加入的内容，先加「动物」。", "加入下一小节 · 动物"]
    rows[-1].on_press(rows[-1])
    assert added == ["w2"]
    assert [row.text for row in section_note_rows(SectionNote("w2", "动物"), on_add_next=added.append)] == [
        "已加入的内容都学过了", "加入下一小节 · 动物"]


def test_route_facts_carry_the_suggestion_for_the_note():
    from kanamemory.study_lines import Suggestion
    facts = RouteFacts.from_overview({"next_section": {"id": "g1", "title": "は"}},
                                     Suggestion(WORD, "w2", "动物", "因为"), "建议先加 · 词汇")
    assert (facts.next_section_id, facts.suggested_section_id, facts.suggested_mark, facts.suggested_reason) == (
        "g1", "w2", "建议先加 · 词汇", "因为")
    assert RouteFacts.from_overview({}).suggested_section_id is None


# ------------------------------------------------------------------ the second part: 建议先加 follows the share (design 12 LS8)

def test_the_add_page_suggestion_follows_the_line_behind_its_share(monkeypatch):
    paths = LinePaths()
    service = service_of(paths, breadth=True, monkeypatch=monkeypatch)
    asked = []
    service._behind = lambda: asked.append(1) or GRAMMAR
    session, model = service.open()
    # Nothing unlearned on either line: rule (b) names the line behind its share, not the route order.
    assert session.behind == GRAMMAR and asked == [1]
    assert [row.suggested for row in model.plan.lines.rows] == [False, True]
    service._behind = lambda: WORD
    refreshed = service.refresh(session, expanded=())
    assert session.behind == WORD and [row.suggested for row in refreshed.plan.lines.rows] == [True, False]
    # 深度优先: the share is not asked for and the route's next section stays the suggestion.
    thorough = service_of(paths, breadth=False, monkeypatch=monkeypatch)
    thorough._behind = lambda: asked.append(2) or GRAMMAR
    session, model = thorough.open()
    assert session.behind is None and 2 not in asked
    assert [row.suggested for row in model.plan.lines.rows] == [True, False]


def test_an_admission_without_an_arrangement_passes_no_line(monkeypatch):
    service = service_of(LinePaths(), breadth=True, monkeypatch=monkeypatch)
    session, model = service.open()
    assert session.behind is None and [row.suggested for row in model.plan.lines.rows] == [True, False]


def test_the_admission_asks_the_arrangement_s_dispatcher_with_breadth_known():
    from kanamemory.admission import assembly
    calls = []
    dispatcher = SimpleNamespace(line_behind=lambda now, breadth=None: calls.append((now.tzinfo is not None, breadth))
                                 or GRAMMAR)
    assert assembly._behind(lambda: SimpleNamespace(dispatcher=dispatcher)) == GRAMMAR
    assert calls == [(True, True)]


def test_add_page_renders_dual_line_progress_card_filter_bar_and_stage_breakdown(fake_ui, monkeypatch):
    from kanamemory.admission.service import AddOperations

    monkeypatch.setattr(component_ui.toga, "Switch", lambda text, **kw: View(text=text, **kw))
    mixed_overview = {
        "stages": [
            {
                "id": "st_kana",
                "title": "假名阶段",
                "units": [{
                    "id": "u_kana",
                    "title": "假名单元",
                    "sections": [{
                        "id": "s_kana",
                        "title": "清音",
                        "new_count": 0,
                        "entries": [
                            {"id": "k1", "content_id": "k1", "kind": "kana", "title": "あ", "state": "completed"},
                        ],
                    }],
                }],
            },
            {
                "id": "st_main",
                "title": "基础阶段",
                "units": [
                    {
                        "id": "u_g",
                        "title": "句型单元",
                        "sections": [{
                            "id": "s_g",
                            "title": "は",
                            "new_count": 1,
                            "entries": [
                                {"id": "grammar:topic:wa", "content_id": "grammar:topic:wa", "kind": "learning",
                                 "family": "grammar", "title": "は", "state": "completed"},
                                {"id": "grammar:particle_mo:additive", "content_id": "grammar:particle_mo:additive",
                                 "kind": "learning", "family": "grammar", "title": "も", "state": "new"},
                            ],
                        }],
                    },
                    {
                        "id": "u_w",
                        "title": "词汇与表达单元",
                        "sections": [{
                            "id": "s_w",
                            "title": "日常寒暄",
                            "new_count": 1,
                            "entries": [
                                {"id": "w1", "content_id": "w1", "kind": "learning", "family": "word",
                                 "title": "猫", "state": "started"},
                                {"id": "e1", "content_id": "e1", "kind": "learning", "family": "grammar",
                                 "domain": "expression", "title": "ありがとう", "state": "new"},
                            ],
                        }],
                    },
                ],
            },
        ]
    }

    class MixedPaths(LinePaths):
        def __init__(self, data):
            super().__init__()
            self._data = data

        def overview(self, route_id=None):
            return self._data

        def preview_entries(self, ids, route_id=None):
            selected = list(ids)
            return {"selected_entry_ids": selected, "prerequisite_entry_ids": [], "entry_ids": selected,
                    "selected_count": len(selected), "prerequisite_count": 0, "total_count": len(selected),
                    "section_count": 1, "summary": f"已选 {len(selected)} 项"}

    paths = MixedPaths(mixed_overview)
    service = service_of(paths, monkeypatch=monkeypatch)
    session, model = service.open()
    ops = AddOperations(service, session)
    page = add_page.AddPage(
        model,
        ops,
        live=lambda: True,
        on_submit=lambda shown: None,
        on_save_route=lambda title: None,
        on_detail=lambda detail: None,
        on_switch_route=lambda rid: None,
        alert=lambda message: None,
        on_node_detail=lambda key: None,
    )

    assert texts(page.progress_box) == [
        "分类进度",
        "语法：初学完成 1/2 项（50%） · 已加入 1/2 项",
        "词汇表达：初学完成 0/2 项（0%） · 学习中 1 项 · 已加入 1/2 项",
    ]
    assert texts(page.filter_bar) == ["全部", "语法", "词汇表达"]
    assert ("stage", "st_kana") in page.node_controls
    assert ("stage", "st_main") in page.node_controls
    # Compact single-box caption merges title and progress; NodeModel.description keeps full breakdown.
    assert page.node_controls[("stage", "st_main")][1].text == "▸ 基础阶段  完1·加2/4"
    assert "详情" in texts(page.node_controls[("stage", "st_main")][2])
    main_model = page.node_controls[("stage", "st_main")][3]
    assert "语法 初学完成 1/2（50%） · 已加 1" in main_model.description
    assert "词汇表达 初学完成 0/2（0%） · 学习中 1 · 已加 1" in main_model.description

    # Switch to 语法: displays the 3-level grammar taxonomy (category -> point-named section -> entry),
    # with no 详情 button on virtual taxonomy groups.
    press(page.filter_bar, "语法")
    assert page.line_filter == GRAMMAR
    cat_key = ("grammar_category", "case_particles_quantity")
    assert list(page.node_controls) == [cat_key]
    assert page.node_controls[cat_key][1].text == "▸ 格助词・并列与数量范围  完1/2"
    assert "详情" not in texts(page.node_controls[cat_key][2])

    page.expand(cat_key)
    sec_wa = ("grammar_section", "topic_and_subject")
    sec_mo = ("grammar_section", "additive_listing")
    assert list(page.node_controls) == [cat_key, sec_wa, sec_mo]
    assert "话题与主语：は" in page.node_controls[sec_wa][1].text
    assert "追加与并列列举：も" in page.node_controls[sec_mo][1].text
    assert "详情" not in texts(page.node_controls[sec_mo][2])

    page.expand(sec_mo)
    assert ("entry", "grammar:particle_mo:additive") in page.node_controls
    assert page.node_controls[("entry", "grammar:particle_mo:additive")][1].text == "も · 未加入"
    page.tick(sec_mo)
    assert session.selection.selected_entry_ids == ["grammar:particle_mo:additive"]
    assert "+选1" in page.node_controls[sec_mo][1].text

    # Switch to 词汇表达: returns to stage/unit tree while keeping grammar selection intact.
    press(page.filter_bar, "词汇表达")
    assert page.line_filter == WORD
    assert ("stage", "st_main") in page.node_controls and ("stage", "st_kana") not in page.node_controls
    page.expand(("stage", "st_main"))
    assert ("unit", "u_w") in page.node_controls and ("unit", "u_g") not in page.node_controls
    assert session.selection.selected_entry_ids == ["grammar:particle_mo:additive"]
    assert page.tree._feedback_fragment["line_filter"] == WORD

    # Rebase keeps active filter and updates progress card when overview changes.
    mixed_overview["stages"][1]["units"][1]["sections"][0]["entries"][0]["state"] = "completed"
    refreshed = page.rebase()
    assert refreshed is not None and refreshed.line_filter == WORD
    assert page.line_filter == WORD
    assert "词汇表达：初学完成 1/2 项（50%） · 已加入 1/2 项" in texts(page.progress_box)
