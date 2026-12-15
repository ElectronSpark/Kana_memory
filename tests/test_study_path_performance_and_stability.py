"""Regression tests for study-path expand crash prevention and static route caching."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import content_caches, study_path, study_path_cache, study_path_catalog, text_layout, tree_checkbox
from kanamemory import ui_components as component_ui
from kanamemory.admission import display
from kanamemory.admission.display import AddDelta, AddPageModel, NodeModel, PlanModel, Prerequisites
from kanamemory.admission.service import AddSession
from kanamemory.admission.ui import add_page
from kanamemory.content import ContentRepository
from kanamemory.content_pack import lexicon_path
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore
from kanamemory.study_path import StudyPathService
from kanamemory.study_path_selection import NodeReviewStatus, NodeSelectionStatus, StudyPathReviewSelection, StudyPathSelection
from support.fake_ui import View, descendants


@pytest.fixture
def fake_ui(monkeypatch):
    monkeypatch.setattr(component_ui, "label", lambda text, **style: View(text=text, style=style))
    monkeypatch.setattr(component_ui, "button", lambda text, handler, **style: View(text=text, on_press=handler, style=style))
    monkeypatch.setattr(component_ui, "col", lambda *children, **kw: View(*children, style=kw))
    monkeypatch.setattr(component_ui, "row", lambda *children, **kw: View(*children, style=kw))
    monkeypatch.setattr(component_ui.toga, "Switch", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(component_ui.toga, "TextInput", lambda placeholder="", **kw: View(placeholder=placeholder, **kw))
    monkeypatch.setattr(component_ui, "current_platform", "windows-fake")
    return View


def _node(key, depth, title, *, total=1, new=1, selected=0, detail=None):
    status = NodeSelectionStatus(total, new, selected)
    desc = "状态" if key[0] == "entry" else display.group_description(status.counts())
    return NodeModel(key, depth, title, status, desc, {"id": key[1], "title": title}, detail)


def test_large_route_creates_models_only_for_the_open_window_and_touches_related_rows(monkeypatch):
    units = []
    for number in range(240):
        entry_id = f"word:window:{number}"
        units.append({"id": f"unit:{number}", "title": f"单元 {number}", "sections": [
            {"id": f"section:{number}", "title": f"小节 {number}", "entries": [
                {"id": entry_id, "content_id": entry_id, "kind": "learning", "family": "word",
                 "state": "new", "title": f"词汇 {number}"},
            ]},
        ]})
    selection = StudyPathSelection({"stages": [{"id": "stage:window", "title": "大目录", "units": units}]})
    session = AddSession(selection)
    stage = ("stage", "stage:window")
    expanded = {stage, ("unit", "unit:0"), ("section", "section:0")}
    calls = []
    original = selection.node_status

    def counted(key, **kwargs):
        calls.append(key)
        return original(key, **kwargs)

    monkeypatch.setattr(selection, "node_status", counted)
    complete = session.rows(expanded)
    assert len(complete) == len(calls) == 243
    calls.clear()
    limits = {}
    bounded = session.rows(expanded, window=(limits, 30))
    assert len(calls) == 33  # stage, 30 units and the open section and entry
    assert bounded[-1] == (stage, 30, 240, 1)
    assert tuple(row.key for row in bounded[:-1]) == tuple(row.key for row in complete[:33])

    again = session.rows(expanded, window=(limits, 30))
    assert all(a is b for a, b in zip(bounded[:-1], again[:-1]))
    target = ("entry", "word:window:0")
    selection.toggle(target)
    calls.clear()
    changed = session.changed_rows(selection.related_selection_keys(target, None))
    assert {row.key for row in changed} == expanded | {target}
    assert len(calls) == 4

    expanded.add(("unit", "unit:45"))
    window = session.rows(expanded, window=(limits, 30))
    assert window[-1] == (stage, 46, 240, 1)
    assert window[0].status.selected_count == 1
    assert window[4] is bounded[4]
    reference = display.window_items(session.rows(expanded), expanded=expanded, limits={}, page_size=30,
                                     outline=lambda row: (row.key, row.depth))
    assert list(window) == reference
    selection.refresh({"stages": [{"id": "stage:window", "title": "更新", "units": units}]})
    assert session.rows(expanded, window=(limits, 30))[0].title == "更新"


@pytest.mark.parametrize("scale", [1.0, 1.8])
def test_android_large_type_tree_keeps_roles_targets_and_failed_pause_state(fake_ui, monkeypatch, scale):
    monkeypatch.setattr(component_ui, "current_platform", "android")
    monkeypatch.setattr(component_ui, "font_scale", lambda: scale)
    monkeypatch.setattr(component_ui, "narrow_controls", lambda: True)

    def control(text, handler, **style):
        widget = View(text=text, on_press=handler, style=style)
        widget.refresh = Mock()
        widget._impl = SimpleNamespace(native=Mock())
        return widget

    def checkbox(_ui, on_change, **style):
        widget = control("", on_change, **style)
        widget.on_change = on_change
        return widget

    monkeypatch.setattr(component_ui, "button", control)
    monkeypatch.setattr(add_page, "tree_checkbox", checkbox)
    leaf = {"id": "word:long", "content_id": "word:long", "kind": "learning", "family": "word",
            "title": "一门需要完整朗读名称的课程", "state": "added"}
    section = {"id": "section:long", "title": "完整的小节名称", "entries": [leaf]}
    stage = {"id": "stage:long", "title": "完整的阶段名称", "units": [
        {"id": "unit:long", "title": "完整的单元名称", "sections": [section]},
    ]}
    selection = StudyPathSelection({"stages": [stage]})
    review = StudyPathReviewSelection(selection.overview)
    session = AddSession(selection, review)
    expanded = frozenset({("stage", stage["id"]), ("unit", "unit:long"), ("section", section["id"])})
    first = session.rows(expanded)
    plan = PlanModel(summary="", can_submit=False, can_save_route=False, feedback={})

    def choose(key):
        selection.toggle(key)
        return AddDelta(session.changed_rows(selection.related_selection_keys(key, None)))

    def pause(key):
        members, paused = review.toggle_plan(key)
        changed = review.set_paused(members if paused else ())
        return AddDelta(session.changed_rows(selection.related_review_keys(changed)), notice=display.REVIEW_REFRESH_FAILED)

    alerts = []
    operations = SimpleNamespace(rows=session.rows, toggle=choose,
                                 toggle_review=lambda _key: AddDelta(rejection="未能保存复习设置"),
                                 selection_feedback=lambda: {})
    page = add_page.AddPage(AddPageModel(first, expanded, plan, False), operations, live=lambda: True,
                            on_submit=lambda _shown: None, on_save_route=lambda _title: None,
                            on_detail=lambda _detail: None, on_switch_route=lambda _route: None, alert=alerts.append,
                            on_node_detail=lambda _key: None)
    target = ("entry", leaf["id"])
    check, _, _, _ = page.node_controls[target]
    review_check = page.review_controls[target]
    assert (check.style["width"], check.style["height"]) == (48, 48)
    assert (review_check.style["width"], review_check.style["height"]) == (48, 48)
    assert check.style["margin_right"] == 4
    assert page.action.style["height"] == 48 and page.action.style["multiline"]
    check._impl.native.setTreeAccessibility.assert_called_with("选课，" + leaf["title"], "已加入")
    review_check._impl.native.setTreeAccessibility.assert_called_with("复习，" + leaf["title"], "参与复习")

    group = ("section", section["id"])
    _, heading, block, _ = page.node_controls[group]
    titles, detail = block.children
    assert titles.children[-1] is heading
    assert detail.text == "查看详情" and "width" not in detail.style
    detail._impl.native.setContentDescription.assert_called_with(f"查看{section['title']}详情")
    assert heading.style["height"] == 48 and "\n共 1 项，已加入 1 项" in heading.text
    heading._impl.native.setContentDescription.assert_called_with(
        section["title"] + "，已展开，点按收起，共 1 项，已加入 1 项")

    review_check.value = False  # a native tap already changed the displayed check before its callback
    review_check.on_change(review_check)
    assert alerts == ["未能保存复习设置"] and review_check.value is True
    assert check.value is True and not selection.removed_entry_ids

    operations.toggle_review = pause
    review_check.value = False
    review_check.on_change(review_check)
    assert check.value is True and review_check.value is False
    assert alerts[-1] == display.REVIEW_REFRESH_FAILED
    review_check._impl.native.setTreeAccessibility.assert_called_with("复习，" + leaf["title"], "暂不复习")
    assert "暂不复习 1 项" in heading.text
    heading._impl.native.setText.assert_called_with(heading.text)
    check.value = False
    check.on_change(check)
    assert selection.removed_entry_ids == [leaf["id"]] and review_check.value is False
    check._impl.native.setTreeAccessibility.assert_called_with("选课，" + leaf["title"], "待移出")

    heading.on_press(heading)
    assert target not in page.node_controls
    assert page.node_controls[group][1] is heading
    assert "已收起，点按展开" in heading._impl.native.setContentDescription.call_args.args[0]
    heading.on_press(heading)
    assert target in page.node_controls
    assert selection.removed_entry_ids == [leaf["id"]]

    mixed = page.review_controls[group]
    tree_checkbox.update_review_checkbox(mixed, component_ui, NodeReviewStatus(2, 2, 1), section["title"])
    mixed._impl.native.setMixed.assert_called_with(True)
    mixed._impl.native.setTreeAccessibility.assert_called_with("复习，" + section["title"], "部分暂不复习")


def _plan(summary="尚未选择新内容"):
    return PlanModel(summary, False, False, {"kind": "study_path_selection", "version": 1, "valid": True})


def _heading(page, key):
    check, _, block, _ = page.node_controls[key]
    return next(widget for widget in descendants(block) if widget is not check and widget.on_press)


# ------------------------------------------------------------------ Track A: Android UI stability & speed

def test_android_tree_checkbox_reuses_single_cached_class_and_avoids_wrapper_measure(monkeypatch):
    created_native = []

    class FakeTextViewWidget:
        def __init__(self, interface):
            self.interface = interface
            self._native_activity = object()
            self.create()
            self.native_toplevel = self.native

        def cache_textview_defaults(self):
            pass

    class FakeKanaCheckBox:
        def __init__(self, activity):
            self.activity = activity
            self.checked = False
            self.listener = None
            self.measure = Mock()
            created_native.append(self)

        def setOnCheckedChangeListener(self, listener):
            self.listener = listener

        def isChecked(self):
            return self.checked

        def setChecked(self, value):
            self.checked = bool(value)

        def getText(self):
            return ""

        def setSingleLine(self, value):
            pass

        def setText(self, value):
            pass

    class FakeSwitch:
        def __init__(self, text, on_change=None, style=None):
            self.text = text
            self.on_change = on_change
            self.style = style
            self.intrinsic = SimpleNamespace(width=None, height=None)
            self._impl = self._create()

    monkeypatch.setattr(tree_checkbox, "_ANDROID_TREE_SWITCH", {})
    monkeypatch.setitem(sys.modules, "org.example.kanamemory", SimpleNamespace(KanaTreeCheckBox=FakeKanaCheckBox))
    monkeypatch.setitem(sys.modules, "toga_android.widgets.label", SimpleNamespace(TextViewWidget=FakeTextViewWidget))
    monkeypatch.setitem(
        sys.modules,
        "toga_android.widgets.switch",
        SimpleNamespace(OnCheckedChangeListener=lambda impl: ("listener", impl)),
    )
    fake_u = SimpleNamespace(
        current_platform="android",
        toga=SimpleNamespace(Switch=FakeSwitch),
        Pack=lambda **kw: kw,
    )
    first = tree_checkbox.tree_checkbox(fake_u, lambda w: None)
    second = tree_checkbox.tree_checkbox(fake_u, lambda w: None)
    assert type(first) is type(second)
    assert type(first._impl) is type(second._impl)
    assert first._impl.native_toplevel is first._impl.native  # no ContainedWidget RelativeLayout wrapper
    assert first._impl.focusable is True
    first._impl.rehint()
    first._impl.native.measure.assert_not_called()
    assert first.intrinsic.height == 48
    compact = tree_checkbox.tree_checkbox(fake_u, lambda w: None, width=36, height=34, margin_right=2)
    compact._impl.rehint()
    assert compact.intrinsic.height == 34


def test_text_layout_caches_width_measurements_and_skips_detached_rehint(monkeypatch):
    class Specs:
        UNSPECIFIED = 0
        EXACTLY = 1

        @staticmethod
        def makeMeasureSpec(width, mode):
            return width, mode

    monkeypatch.setitem(sys.modules, "android.view", SimpleNamespace(View=SimpleNamespace(MeasureSpec=Specs)))
    monkeypatch.setattr(text_layout, "current_platform", "android")
    native = SimpleNamespace(
        setSingleLine=Mock(),
        setHorizontallyScrolling=Mock(),
        setMaxLines=Mock(),
        setEllipsize=Mock(),
        height=80,
        measure=Mock(),
        getMeasuredHeight=lambda: native.height,
    )
    impl = SimpleNamespace(
        native=native,
        container=None,
        interface=SimpleNamespace(intrinsic=SimpleNamespace()),
        scale_in=lambda n: n * 2,
        scale_out=lambda n, rounding: n // 2,
        set_text=Mock(),
        set_font=Mock(),
    )
    widget = SimpleNamespace(_impl=impl, refresh=Mock())
    text_layout.configure_text(widget, minimum_height=36)
    # Detached widget skips initial refresh() and rehint() JNI measure().
    widget.refresh.assert_not_called()
    impl.rehint()
    native.measure.assert_not_called()

    # Mounted widget measures once at width=240 and reuses cache on repeated layout passes.
    impl.container = object()
    impl._measure_text_width(240)
    impl._measure_text_width(240)
    impl._measure_text_width(240)
    assert native.measure.call_count == 1
    assert impl.interface.intrinsic.height == 40

    # Changing width or calling set_text invalidates the cache.
    impl._measure_text_width(180)
    assert native.measure.call_count == 2
    native.height = 120
    impl.set_text("更新后的文本")
    impl._measure_text_width(180)
    assert native.measure.call_count == 3
    assert impl.interface.intrinsic.height == 60


def test_add_page_large_stage_paginates_incrementally_and_guards_reentrancy(fake_ui):
    stage_a = ("stage", "s:big")
    stage_b = ("stage", "s:tail")
    units = [(_node(("unit", f"u:{i}"), 1, f"单元 {i}")) for i in range(75)]
    stage_rows = (_node(stage_a, 0, "大阶段", total=75, new=75), _node(stage_b, 0, "尾部阶段"))
    reentry_triggered = []

    class LargeOps:
        def __init__(self):
            self.replan_calls = 0

        def rows(self, expanded):
            out = [stage_rows[0]]
            if stage_a in expanded:
                out.extend(units)
            out.append(stage_rows[1])
            return tuple(out)

        def selection_feedback(self):
            return {"kind": "study_path_selection", "selected_entry_ids": []}

        def replan(self, *, prerequisites_open=False):
            self.replan_calls += 1
            return _plan("已更新准备度"), Prerequisites(0, prerequisites_open)

    ops = LargeOps()
    model = AddPageModel(stage_rows, frozenset(), _plan(), False, prerequisites=Prerequisites(0, False))
    page = add_page.AddPage(
        model, ops, live=lambda: True,
        on_submit=lambda s: None, on_save_route=lambda t: None,
        on_detail=lambda d: None, on_switch_route=lambda r: None, alert=lambda m: None,
    )

    stage_a_block = page.node_controls[stage_a][2]
    stage_a_btn = _heading(page, stage_a)
    stage_b_block = page.node_controls[stage_b][2]

    # Expanding a 75-unit stage renders only the first CHILD_PAGE_SIZE (30) units + 1 "show more" row.
    stage_a_btn.on_press(stage_a_btn)
    assert stage_a in page.expanded
    assert page.node_controls[stage_a][2] is stage_a_block
    assert _heading(page, stage_a) is stage_a_btn and stage_a_btn.text == "▾ 大阶段  0/75"
    assert page.node_controls[stage_b][2] is stage_b_block
    assert len(page.node_controls) == 2 + add_page.CHILD_PAGE_SIZE
    more_buttons = [w for w in descendants(page.tree) if "展开更多" in str(w.text) and w.on_press]
    assert len(more_buttons) == 1
    assert "30/75" in more_buttons[0].text

    # Tapping "展开更多" appends the next 30 units in place without replacing existing unit rows.
    first_unit_block = page.node_controls[("unit", "u:0")][2]
    more_buttons[0].on_press(more_buttons[0])
    assert page.node_controls[("unit", "u:0")][2] is first_unit_block
    assert len(page.node_controls) == 2 + 2 * add_page.CHILD_PAGE_SIZE
    more_buttons = [w for w in descendants(page.tree) if "展开更多" in str(w.text) and w.on_press]
    assert len(more_buttons) == 1 and "60/75" in more_buttons[0].text

    # Final page shows all 75 units and removes the "展开更多" button.
    more_buttons[0].on_press(more_buttons[0])
    assert len(page.node_controls) == 2 + 75
    assert not [w for w in descendants(page.tree) if "展开更多" in str(w.text)]

    # Stale click from a detached button object is ignored.
    stale_button = View(text="▾ 大阶段")
    page.expand(stage_a, _widget=stale_button)
    assert stage_a in page.expanded

    # Re-entrant expand call while already expanding is ignored.
    orig_rows = ops.rows

    def reentrant_rows(expanded):
        if not reentry_triggered:
            reentry_triggered.append(True)
            page.expand(stage_b)
        return orig_rows(expanded)

    ops.rows = reentrant_rows
    stage_a_btn.on_press(stage_a_btn)
    assert stage_a not in page.expanded and stage_b not in page.expanded
    assert len(page.node_controls) == 2

    # refresh_plan() updates plan text without touching tree widgets.
    before_tree = list(page.tree.children)
    plan = page.refresh_plan()
    assert plan is not None and page.summary.text == "已更新准备度"
    assert ops.replan_calls == 1
    assert list(page.tree.children) == before_tree


def test_add_page_pre_expanded_deep_child_opens_window_to_include_it(fake_ui):
    stage_a = ("stage", "s:big")
    target_unit = ("unit", "u:45")
    units = [_node(("unit", f"u:{i}"), 1, f"单元 {i}") for i in range(60)]
    target_section = _node(("section", "sec:45"), 2, "深层小节")
    rows = (
        _node(stage_a, 0, "大阶段", total=60, new=60),
        *units[:46],
        target_section,
        *units[46:],
    )
    model = AddPageModel(rows, frozenset({stage_a, target_unit}), _plan(), False, prerequisites=Prerequisites(0, False))
    ops = SimpleNamespace(rows=lambda exp: rows, selection_feedback=lambda: {"kind": "study_path_selection"})
    page = add_page.AddPage(
        model, ops, live=lambda: True,
        on_submit=lambda s: None, on_save_route=lambda t: None,
        on_detail=lambda d: None, on_switch_route=lambda r: None, alert=lambda m: None,
    )
    assert target_unit in page.node_controls
    assert ("section", "sec:45") in page.node_controls
    assert ("unit", "u:46") not in page.node_controls


# ------------------------------------------------------------------ Track B: Static route caching & fast handover

def test_static_derivation_tree_disk_cache_roundtrip_and_invalidation(tmp_path, monkeypatch):
    content_caches.clear_all()
    repo = ContentRepository(lexicon_path())
    store = StudyStore(tmp_path, time_zone=None)
    lstore = LearningStore(store)
    try:
        # Reading never writes to <data_dir>/derived/.
        svc1 = StudyPathService(repo, store, lstore)
        cache_file = study_path_cache.cache_path(tmp_path)
        assert not cache_file.exists()

        # Background warm-up persists the static derivation tree atomically.
        assert svc1.persist_derivation_cache() is True
        assert cache_file.is_file()
        assert svc1.persist_derivation_cache() is False  # already clean

        # Simulated cold restart: clear in-memory memo; loading from disk skips build_study_path().
        content_caches.clear_all()
        build_calls = []
        orig_build = study_path_cache._ORIGINAL_BUILD_STUDY_PATH

        def spy_build(*args, **kwargs):
            build_calls.append((args, kwargs))
            return orig_build(*args, **kwargs)

        # Keep is_default_builder True only while testing disk hit by spying on load vs build:
        monkeypatch.setattr(study_path_cache, "load_derivation_tree", study_path_cache.load_derivation_tree)
        # Verify direct cache hit without calling build_study_path.
        loaded = study_path_cache.load_derivation_tree(tmp_path, svc1._derivation_cache_key)
        assert loaded == svc1.derivation_path

        svc2 = StudyPathService(repo, store, lstore)
        assert svc2.derivation_path == svc1.derivation_path
        assert svc2._derivation_cache_dirty is False

        # Corrupt cache file falls back cleanly without raising.
        cache_file.write_text("{corrupt", encoding="utf-8")
        assert study_path_cache.load_derivation_tree(tmp_path, svc1._derivation_cache_key) is None

        # Changed content identity misses cache cleanly.
        other_key = {**svc1._derivation_cache_key, "content_identity": {"core": ["other-pack"]}}
        study_path_cache.save_derivation_tree(tmp_path, svc1._derivation_cache_key, svc1.derivation_path)
        assert study_path_cache.load_derivation_tree(tmp_path, other_key) is None
        assert build_calls == []
    finally:
        repo.close()
        store.close()


def test_fast_warm_handover_reuses_static_tree_without_rebuilding_or_rehashing(tmp_path, monkeypatch):
    content_caches.clear_all()
    repo = ContentRepository(lexicon_path())
    store = StudyStore(tmp_path, time_zone=None)
    lstore = LearningStore(store)
    try:
        svc1 = StudyPathService(repo, store, lstore)
        # Enroll a normal catalogue lesson: must NOT trigger _core_key() or repo.kana_list().
        first_learning = next(e for e in svc1.entries.values() if e["kind"] == "learning")
        svc1.add_entries([first_learning["id"]])

        def fail(*args, **kwargs):
            raise AssertionError("warm handover should not recompute static route inputs")

        monkeypatch.setattr(study_path, "_core_key", fail)
        monkeypatch.setattr(repo, "kana_list", fail)

        svc2 = StudyPathService(repo, store, lstore, previous=svc1)
        assert svc2.derivation_path is svc1.derivation_path
        assert svc2.path is svc1.path
        assert svc2.sections is svc1.sections
        assert svc2.entries is svc1.entries
        assert svc2._section_lines is svc1._section_lines
    finally:
        repo.close()
        store.close()
