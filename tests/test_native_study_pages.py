from dataclasses import replace
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import toga
from toga.handlers import wrapped_handler

from kanamemory.arrangement.display import DayMinutes, HomeRowsModel, ProgressModel
from kanamemory.arrangement.model import RouteFacts
from kanamemory.home.display import compose
from kanamemory.learning.model import ALL_LIBRARIES, LearningLibraryPageModel, LibraryEntryRowModel, SettingsHubPageModel
from kanamemory.native_service_settings import ServiceSettingsPage
from kanamemory.native_study_pages import LibraryPage, ProgressPage, StudyPage, home_page, practice_hub, settings_hub
from kanamemory.native_widget_controls import widget_part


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


def test_no_ready_questions_keeps_extra_and_check_with_next_review_and_empty_route():
    model = home_model()
    assert model.next_review_line
    page = build_home(TestApp(), model)
    assert len(page.dock) == 1
    assert {"home.selection", "home.new_check", "home.extra"}.issubset(page.actions)
    assert any(item.get("text") == model.next_review_line for item in walk(page.body))


def test_home_line_preview_and_join_use_same_identity_but_distinct_write_paths():
    app = TestApp()
    model = home_model(ready=1, next_section=("opening", "开场"), line_sections=(("词汇", "words", "词汇课"),))
    page = build_home(app, model)
    page.actions["home.next.词汇.preview"]()
    page.actions["home.next.词汇.add"]()
    assert app.calls == [
        ("show_study_section", ("words", "core"), {}),
        ("_add_study_sections", (("words",),), {"route_id": "core", "start_learning": False}),
    ]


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
    card = next(n for n in walk(first.body) if n["kind"] == "study_library_item")
    assert (card["reading"], card["meaning"], card["status"]) == ("ともだち", "朋友", "尚未加入")
    first.actions["library.item.sample.audio"]()
    assert app.calls == [("speak_text", ("ともだち",), {})]
    first.inputs["library.query"]("友達")
    first.actions["library.tools"]()
    opened = source.page()
    assert opened.overlay and opened.overlay_close == "library.tools.close"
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
