from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import toga
from toga.handlers import wrapped_handler

from kanamemory import app as app_module, content_pack, native_study_pages, native_ui
from kanamemory.arrangement.display import DayMinutes, HomeRowsModel, ProgressModel, SectionNote
from kanamemory.arrangement.model import RouteFacts
from kanamemory.content import ContentRepository
from kanamemory.domain import StudyStore
from kanamemory.home.display import OtherRoute, compose
from kanamemory.learning.model import ALL_LIBRARIES, LearningLibraryPageModel, LibraryEntryRowModel, SettingsHubPageModel
from kanamemory.material_share import MaterialShareStore
from kanamemory.native_service_settings import ServiceSettingsPage
from kanamemory.native_route_pages import RoutePage
from kanamemory.native_study_pages import LibraryPage, ProgressPage, StudyPage, home_page, practice_hub, settings_hub
from kanamemory.native_widget_controls import widget_part
from support.demo_runtime import demo_if_unbundled  # noqa: F401
from support.fake_ui import ScrollView, View


def walk(items):
    for item in items:
        yield item
        yield from walk(item.get("children", ()))
        yield from walk(item.get("header", ()))


class TestApp:
    __test__ = False

    def __init__(self):
        self.calls = []

    def __getattr__(self, method):
        if method.startswith("_") and method not in {"_add_study_sections", "_activate_practice_lane"}:
            raise AttributeError(method)
        def record(*args, **kwargs):
            self.calls.append((method, args, kwargs))
        return record


def home_model(**overrides):
    args = dict(rows=HomeRowsModel(), focus=None, route=RouteFacts(), no_new_content=True,
                route_id="core", route_title="主线", core=True, has_work=True, ready=0, waiting=3,
                instruction=0, blocked_content=0, blocked_material=0, blocked_input=0, blocked_kana=0,
                next_section=None, others=(), orphans=0, libraries_page=True, word_count=0,
                completed=0, total=0, added=0, partial=0, next_change_at=datetime(2031, 1, 1, tzinfo=timezone.utc),
                extra_entry=True)
    args.update(overrides)
    return compose(**args)


def build_home(app, home):
    showing = SimpleNamespace(native_model=home, native_checks=(), shared_count=0, show_all_pending=False)
    return home_page(app, showing)


@pytest.mark.parametrize("existing_profile", [False, True], ids=["fresh", "saved"])
def test_android_startup_mounts_first_today_with_no_current_page(tmp_path, monkeypatch, demo_if_unbundled,
                                                            existing_profile):
    class HeadlessApp(app_module.KanaMemory):
        loop = None
        main_window = None
        paths = None

    def control(*children, text="", **kwargs):
        view = View(*children, text=text, style=SimpleNamespace(), **kwargs)
        view._impl = SimpleNamespace(native=SimpleNamespace(setContentDescription=Mock()))
        return view

    profile = tmp_path / "profile"
    monkeypatch.setenv("KANAMEMORY_LIBRARY_ROOT", str(tmp_path / "libraries"))
    if existing_profile:
        with ContentRepository(content_pack.lexicon_path()) as repo:
            kana_id = repo.kana_list()[0]["id"]
        store = StudyStore(profile, time_zone="UTC")
        try:
            store.record_review(kana_id, "kana_choice", "hiragana", 3)
            MaterialShareStore(store).ingest([
                {"id": "a" * 32, "text": "合成テスト。", "received_ms": 1770000000000},
            ])
        finally:
            store.close()

    platform = SimpleNamespace(tts_ready=False, stop=Mock(), fit_content_above_keyboard=Mock(),
                               register_back_handler=Mock(), set_back_enabled=Mock())
    host = SimpleNamespace(render=Mock(), compat=Mock(), flushEditor=Mock(), capture=Mock())
    app = object.__new__(HeadlessApp)
    app.paths = SimpleNamespace(data=profile)
    app.loop = SimpleNamespace(call_soon=Mock())
    window = SimpleNamespace(show=Mock(), dialog=Mock())

    def install(candidate):
        assert not hasattr(candidate, "page")
        candidate._native_ui = native_ui.NativeUI(candidate, host)

    monkeypatch.setattr(app_module, "current_platform", "android")
    monkeypatch.setattr(native_study_pages, "current_platform", "android")
    monkeypatch.setattr(app_module, "create_platform", lambda: platform)
    monkeypatch.setattr(app_module.ui, "font_scale", lambda: 1)
    monkeypatch.setattr(app_module.ui, "label", lambda text, **options: control(text=text, **options))
    monkeypatch.setattr(app_module.ui, "button", lambda text, handler, **options:
                        control(text=text, on_press=handler, **options))
    monkeypatch.setattr(app_module.ui, "col", control)
    monkeypatch.setattr(app_module.ui, "row", control)
    monkeypatch.setattr(toga, "MainWindow", lambda **options: window)
    monkeypatch.setattr(toga, "ScrollContainer", ScrollView)
    monkeypatch.setattr(native_ui, "install", install)

    try:
        app.startup()
        assert app.page == "home"
        window.show.assert_called_once()
        host.compat.assert_not_called()
        host.render.assert_called_once()
        frame = json.loads(host.render.call_args.args[0])
        assert frame["route"] == "home" and frame["layout"] == "study"
        assert ("home.pending.share" in frame["actions"]) == existing_profile
        assert app._study_home.native_model is not None
        assert app._study_home.shared_count == int(existing_profile)
        app.refresh_shared_material_notice()
        app.loop.call_soon.call_args.args[0]()
        assert host.render.call_count == 2
        from kanamemory.home.service import HomeOverviewService
        original = app._study_home.native_model
        with monkeypatch.context() as checks:
            checks.setattr(HomeOverviewService, "overview", Mock(side_effect=AssertionError("recomputed")))
            for _ in range(3):
                app._page_scroll.position = (0, 0)
                app.show_home()
                assert app._study_home.native_model is original
    finally:
        if hasattr(app, "repo"):
            app.repo.close()
        if hasattr(app, "store"):
            app.store.close()


def test_initial_home_offers_continue_and_records_while_forecast_loads():
    from kanamemory.native_study_pages import home_page

    app = SimpleNamespace(continue_initial_home=Mock(), show_progress=Mock())
    showing = SimpleNamespace(native_model=None, loading_course_overview=True)
    page = home_page(app, showing)
    assert "正在读取学习概况" not in str(page.body)
    page.actions["home.primary"]()
    page.actions["home.records"]()
    app.continue_initial_home.assert_called_once_with()
    app.show_progress.assert_called_once_with()


def test_home_read_failure_keeps_continue_and_offers_retry():
    app = SimpleNamespace(continue_initial_home=Mock(), show_progress=Mock(), refresh_home_actions=Mock())
    page = home_page(app, SimpleNamespace(native_model=None, overview_failed=True))
    page.actions["home.retry"]()
    page.actions["home.primary"]()
    app.refresh_home_actions.assert_called_once_with()
    app.continue_initial_home.assert_called_once_with()


def test_progress_loads_hidden_tab_rows_only_on_first_selection(monkeypatch):
    from kanamemory import native_study_pages

    monkeypatch.setattr(native_study_pages, "refresh", Mock())
    load = Mock()
    page = native_study_pages.ProgressPage(SimpleNamespace(), None, {}, load_groups=load)
    page.select("overview")
    load.assert_not_called()
    page.select("course")
    page.select("kana")
    load.assert_called_once_with()


def test_no_ready_questions_keeps_extra_and_check_with_next_review_and_empty_route():
    model = home_model()
    assert model.next_review_line
    page = build_home(TestApp(), model)
    assert len(page.dock) == 1
    assert {"home.selection", "home.new_check", "home.extra"}.issubset(page.actions)
    assert any(item.get("text") == model.next_review_line for item in walk(page.body))


@pytest.mark.parametrize("word_in_note", [False, True])
def test_home_line_preview_and_join_use_same_identity_but_distinct_write_paths(word_in_note):
    app = TestApp()
    route = "route:local:synthetic"
    rows = HomeRowsModel(note=SectionNote("words", "第一个小节", route_id=route,
                                         mark="建议先加 · 词汇") if word_in_note else None)
    model = home_model(ready=1, route_id=route, rows=rows, next_section=("opening", "开场"),
                       line_sections=(("词汇", "words", "第一个小节"), ("语法", "patterns", "第二个小节")),
                       suggested_section=("words", "建议先加 · 词汇"))
    page = build_home(app, model)
    controls = {item["id"]: item for item in walk(page.body) if "id" in item}
    word = "home.next.note" if word_in_note else "home.next.词汇"
    for key, line, title in ((word, "词汇", "第一个小节"), ("home.next.语法", "语法", "第二个小节")):
        assert controls[key + ".preview"]["text"] == f"{line} · {title}"
        assert controls[key + ".add"]["description"] == f"加入{line}小节 · {title}"
        page.actions[key + ".preview"]()
        page.actions[key + ".add"]()
    assert [item["text"] for item in walk(page.body) if item.get("text", "").startswith("建议先加")] == [
        "建议先加 · 词汇",
    ]
    assert app.calls == [
        ("show_study_section", ("words", route), {}),
        ("_add_study_sections", (("words",),), {"route_id": route, "start_learning": False}),
        ("show_study_section", ("patterns", route), {}),
        ("_add_study_sections", (("patterns",),), {"route_id": route, "start_learning": False}),
    ]


def test_home_other_route_entry_sits_in_route_card_and_only_opens_it():
    app = TestApp()
    route = "route:local:synthetic"
    model = home_model(others=(OtherRoute(route, "合成路线", 2, "第二节"),))
    page = build_home(app, model)
    control, = [item for item in walk(page.body[1]["children"]) if item.get("id") == f"home.other.{route}"]
    assert control["style"] == "quiet"
    assert "进行中 2 节" in control["text"] and "下一小节 第二节" in control["text"]
    page.actions[control["id"]]()
    assert app.calls == [("show_study_path", (), {"route_id": route})]


@pytest.mark.parametrize("is_current", [True, False])
def test_route_browser_does_not_send_other_route_to_current_learning(is_current):
    app = TestApp()
    shown = "route:local:synthetic"
    service = SimpleNamespace(active_route_id=lambda: shown if is_current else "core",
                              route_set=lambda: SimpleNamespace(route=lambda _: {"title": "合成路线"}))
    app.study_path_service = lambda: service
    overview = {"next_section": {"id": "second", "title": "第二节"}}
    session = SimpleNamespace(selection=SimpleNamespace(overview=overview))
    add = SimpleNamespace(last_plan=SimpleNamespace(action_caption="", removal=None), _recommendation=None,
                          _route_progress=None, header_slot=SimpleNamespace(children=[]), native_tree=[])
    page = RoutePage(app, add, session, shown=shown).page()
    assert page.body[0]["title"] == ("当前路线" if is_current else "浏览路线")
    assert ("route.current.continue" in page.actions) == is_current
    assert ("route.current.learn" in page.actions) == is_current
    page.actions["route.current.details"]()
    assert app.calls == [("show_study_section", ("second",), {"route_id": shown})]


def test_fresh_home_shows_section_name_in_hero_and_keeps_start_in_dock():
    route = RouteFacts(total=917)
    model = home_model(has_work=False, waiting=0, next_section=("opening", "打招呼"),
                       route=route, total=917, rows=HomeRowsModel(recent_lessons=0))
    page = build_home(TestApp(), model)
    assert page.body[0]["title"] == "打招呼"
    assert [node["id"] for node in page.dock] == ["home.primary"]
    assert page.dock[0]["text"] == "开始下一小节"
    assert [node.get("id") or node.get("text") for node in page.body[1]["header"]] == [
        "主线", "第 1 / 917 节", "home.route",
    ]
    metrics = next(n for n in page.body[1]["children"] if n["kind"] == "study_metrics")
    assert [n["text"] for n in metrics["children"]] == [
        "初学\u00a00\u00a0节 · 已加入\u00a00\u00a0节", "近\u00a07\u00a0天新学\u00a00\u00a0课",
    ]


def test_ready_home_keeps_continue_on_right_and_can_refresh_without_adding_lessons():
    app = TestApp()
    page = build_home(app, home_model(ready=83))
    buttons = page.dock[0]["children"]
    assert [(b["id"], b["text"]) for b in buttons] == [
        ("home.refresh", "刷新并开始"), ("home.primary", "继续学习")]
    assert buttons[1]["weight"] > buttons[0]["weight"]
    page.actions["home.refresh"]()
    assert app.calls == [("continue_study_path", (), {"_refresh_queue": True})]
    assert "home.refresh" not in build_home(app, home_model(ready=0)).actions
    assert "home.refresh" not in build_home(app, replace(home_model(ready=1), resume_label="完成上次评价")).actions


def test_home_resuming_unrated_result_does_not_open_fresh_round_prompt():
    app = TestApp()
    page = build_home(app, replace(home_model(), resume_label="完成上次评价"))
    page.actions["home.primary"]()
    assert page.dock[0]["text"] == "完成上次评价"
    assert app.calls == [("continue_study_path", (), {})]


class BoundButton(toga.Button):
    id = "button"
    text = "保存"
    enabled = True

    def __init__(self, callback):
        self.on_press = wrapped_handler(self, callback)

    @property
    def on_press(self):
        return self.callback

    @on_press.setter
    def on_press(self, callback):
        self.callback = callback


def test_form_button_invokes_real_toga_wrapper_once_and_respects_late_disable():
    calls = []
    button = BoundButton(lambda widget: calls.append(widget))
    page = StudyPage()
    option = widget_part(page, button, "form")
    page.actions[option["id"]]()
    button.enabled = False
    page.actions[option["id"]]()
    assert calls == [button]
    page = StudyPage()
    assert not widget_part(page, button, "form")["enabled"]
    assert not page.actions


class BoundInput(toga.TextInput):
    enabled = True
    readonly = False

    def __init__(self, identity, value):
        self._identity = identity
        self._value = value

    @property
    def id(self):
        return self._identity

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self._value = value


def test_service_endpoint_and_key_are_write_only_and_clear_by_revision():
    address = BoundInput("address", "https://private.invalid/sensitive")
    key = BoundInput("key", "")
    built = SimpleNamespace(children=(address, key), url_input=address, key_input=key)
    source = ServiceSettingsPage(built)
    first = source.page()
    assert first.layout == "secure"
    assert "private.invalid" not in json.dumps(first.body)
    first.inputs["ai.connection.key"]("sample-private-value")
    assert key.value == "sample-private-value"
    assert "sample-private-value" not in json.dumps(source.page().body)
    key.value = ""
    controls = {item.get("id"): item for item in walk(source.page().body)}
    assert controls["ai.connection.key"]["revision"] == 1
    assert controls["ai.connection.key"]["sensitive"] is True


def test_practice_and_settings_roots_mount_model_and_dispatch_owned_targets():
    app = TestApp()
    practice = practice_hub(app)
    practice.actions["practice.course"]()
    practice.actions["practice.check"]()
    assert app.calls == [("continue_learning", (), {}), ("show_retention_check_center", (), {})]
    assert any(n["kind"] == "study_navigation" and n["id"] == "practice.tutor" for n in walk(practice.body))
    assert practice.body[0]["header"][0]["id"] == "practice.orientation"
    rows = [n for n in walk(practice.body) if n["kind"] == "study_navigation"]
    assert all(not n["tile"] and n["icon"] for n in rows)
    assert {"practice.kana", "practice.spelling", "practice.course", "practice.ai"} <= {n["id"] for n in rows}
    settings = settings_hub(app, SettingsHubPageModel("1.0", 100))
    settings.actions["settings.voice"]()
    settings.actions["settings.ai"]()
    assert [method for method, _, _ in app.calls[-2:]] == ["show_settings", "show_ai_service_settings"]
    about = next(n for n in walk(settings.body) if n.get("id") == "settings.sources")
    assert about["subtitle"] == "1.0 · 100"


def test_library_opens_tools_sheet_without_losing_search_and_exposes_independent_audio():
    app = TestApp()
    app.platform = SimpleNamespace(tts_ready=True)
    item = LibraryEntryRowModel({"id": "sample", "title": "友達", "family": "word"}, "", 2, {},
                                reading="ともだち", meaning="朋友", displayed_status="尚未加入")
    model = LearningLibraryPageModel(
        family="word", query="友", categories=("全部主题", "日常生活"), category="日常生活",
        library=ALL_LIBRARIES, library_names=(ALL_LIBRARIES,), multiple_libraries=False,
        show_all_words_button=True, count_line="共 1 项", other_tab_counts=(), next_item=item.item,
        page_feedback_fragment={"offset": 0}, entries=(item,), has_previous=False, has_next=False,
        previous_offset=0, next_offset=0, unavailable_heading=None, unavailable_rows=(), exposed_summary_items=(),
        matched_ids=("sample",),
    )
    remembered = []
    source = LibraryPage(app, model, remember=remembered.append, restore_scroll=False)
    first = source.page()
    assert first.body[0]["kind"] == "study_tabs"
    assert [n["id"] for n in first.body[1]["children"]] == ["library.query", "library.search"]
    assert first.body[1]["kind"] == "study_search"
    assert first.body[1]["key"] == "library.query.row"
    assert [n.get("weight", 0) for n in first.body[1]["children"]] == [1, 0]
    assert {n.get("id") for n in first.body[2]["children"]} >= {"library.filters", "library.tools"}
    next_item = next(n for n in walk(first.body) if n.get("id") == "library.learn.next")
    assert next_item["subtitle"] == "按当前筛选顺序"
    card = next(n for n in walk(first.body) if n["kind"] == "study_library_item")
    assert (card["reading"], card["meaning"], card["status"]) == ("ともだち", "朋友", "尚未加入")
    first.actions["library.item.sample.audio"]()
    assert app.calls == [("speak_text", ("ともだち",), {})]
    first.inputs["library.query"]("友達")
    first.actions["library.tools"]()
    opened = source.page()
    assert opened.overlay and opened.overlay_close == "library.tools.close"
    assert opened.body[1]["key"] == first.body[1]["key"]
    assert next(n["text"] for n in walk(opened.body) if n.get("id") == "library.query") == "友達"
    assert "library.tools.shares" in opened.actions
    opened.actions[opened.overlay_close]()
    assert not source.page().overlay
    assert remembered[-1].query == "友" and remembered[-1].draft == "友達"
    restored = LibraryPage(app, model, draft=remembered[-1].draft, restore_scroll=True).page()
    assert restored.restore_root_scroll and not first.restore_root_scroll
    assert next(n["text"] for n in walk(restored.body) if n.get("id") == "library.query") == "友達"


def test_records_overview_uses_independent_total_minutes_and_preserves_tab_actions():
    app = TestApp()
    model = ProgressModel(days=(DayMinutes("2031-01-03", 1, 1, 1, total=2),), new_lessons=1, new_kana=0,
                          route_position=4, route_total=8, route_line="第 4 / 8 节",
                          learned_line="近 7 天新学 1 课", reviews=(), route_completed=3,
                          route_added=6, route_partial=1)
    row_calls = []
    course_row = BoundButton(lambda widget: row_calls.append(widget))
    source = ProgressPage(app, model, {"course": (course_row,), "kana": ()})
    overview = source.page()
    assert any(n.get("text") == "2 分钟" for n in walk(overview.body))
    progress = next(n for n in walk(overview.body) if n["kind"] == "progress")
    assert (progress["value"], progress["max"]) == (3, 8)
    overview.actions["records.tab.course"]()
    course = source.page()
    course.actions["records.course.button"]()
    assert row_calls == [course_row]
    course.actions["records.tab.overview"]()
    assert any(n.get("text") == "2 分钟" for n in walk(source.page().body))


class BoundStatus(toga.Label):
    id = "status"
    enabled = True
    style = SimpleNamespace(font_weight="normal")

    def __init__(self):
        self.value = ""
        self._impl = SimpleNamespace(native=SimpleNamespace(
            getText=lambda: self.value, getAccessibilityLiveRegion=lambda: 1, isAccessibilityHeading=lambda: True,
        ))


def test_native_form_keeps_empty_live_status_with_stable_accessibility_identity():
    label = BoundStatus()
    initial = widget_part(StudyPage(), label, "assessment")
    label.value = "核验已完成"
    completed = widget_part(StudyPage(), label, "assessment")
    assert initial["id"] == completed["id"] == "assessment.status"
    assert initial["text"] == "" and completed["text"] == "核验已完成"
    assert initial["live"] == completed["live"] == "polite"
    assert completed["heading"] is True


def test_settings_compatibility_widgets_built_once_on_fallback(monkeypatch):
    from kanamemory import learning_ui

    app = Mock()
    host = SimpleNamespace(children=[])
    host.add = lambda *items: host.children.extend(items)
    create = Mock(return_value=("prefs", "help"))
    monkeypatch.setattr(learning_ui.u, "col", lambda: host)
    monkeypatch.setattr(learning_ui._settings_pages, "build_settings_hub_page", create)
    learning_ui.LearningUIMixin.show_settings_hub.__wrapped__(app)
    source = app.screen.call_args.kwargs["native"]
    assert source().actions["settings.progress"] == app.show_learning_data
    create.assert_not_called()
    source.mount_compat()
    source.mount_compat()
    assert host.children == ["prefs", "help"] and source() is None
    create.assert_called_once()
