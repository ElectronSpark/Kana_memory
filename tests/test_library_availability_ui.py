"""Design 08 sections 5.1/8.2 at the page level: home, route, continue, library and records pages.

Synthetic courses only; orphans come from disabling the synthetic extension
library through the registry (support/library_availability_support.py).
"""
from copy import deepcopy
from datetime import timedelta

import pytest

from support import learning_view_support as _lvs

from kanamemory import learning_ui
from kanamemory.learning_ui import LEARNING_PREFS
from support.fake_ui import descendants, text_of
from support.library_availability_support import CORE_ID, EXT_ID, Learner, course
from support.study_path_runtime_support import home, path_app  # noqa: F401
from support.study_home_support import home_page
from support.learning_fixtures import learning_app  # noqa: F401
from support.app_fixtures import question_app, setup_app  # noqa: F401


def learner_for(app, tmp_path):
    app.store.set_setting(LEARNING_PREFS, {"enabled": ["grammar_meaning"]})
    return Learner(app.store, tmp_path / "libraries", learning=app.learning_store)


def due(learner, app, cid):
    start = app._test_clock[0] - timedelta(minutes=5)
    learning = app.learning_store
    learning.enroll(course(cid), now=start)
    learning.advance_instruction(cid, "intro_done", now=start)
    learning.advance_instruction(cid, "guide_correct", now=start)
    from support.library_availability_support import question
    learning.append_questions(question(cid, "q:" + cid), now=start)


def test_home_counts_and_orphan_line_read_the_same_projection(path_app, tmp_path):
    app = path_app
    learner = learner_for(app, tmp_path)
    due(learner, app, EXT_ID)
    home(app)
    assert "现在可答 1 题" in text_of(home_page(app).action_slot)
    assert "所属内容库已停用" not in text_of(home_page(app).secondary_slot)
    before = list(app.store._db.iterdump())
    learner.disable()
    home(app)
    assert "现在可答" not in text_of(home_page(app).action_slot)
    assert "1 项所属内容库已停用" in text_of(home_page(app).secondary_slot)
    learner.enable()
    home(app)
    assert "现在可答 1 题" in text_of(home_page(app).action_slot)
    after = [line for line in app.store._db.iterdump()]
    # Only the registry entry (enabled flag/state) differs.
    changed = set(after) ^ set(before)
    assert all("content_libraries_v1" in line for line in changed)


def test_unqueued_course_preview_never_plans_orphans(path_app, tmp_path, monkeypatch):
    from kanamemory import course_planning  # the preview plans through course_planning.preview_question_plans
    app = path_app
    learner = learner_for(app, tmp_path)
    start = app._test_clock[0] - timedelta(minutes=5)
    for cid in (EXT_ID, CORE_ID):
        app.learning_store.enroll(course(cid), now=start)
    planned = []
    original = course_planning.iter_question_plans

    def recording(item, **kwargs):
        planned.append(item["id"])
        return original(item, **kwargs)
    monkeypatch.setattr(course_planning, "iter_question_plans", recording)
    learner.disable()
    with app.learning_store.read_operation() as read:
        home_page(app).unqueued_courses(projection=read)
    assert planned == [CORE_ID]


def test_route_hides_orphans_and_counts_them_as_unavailable(path_app, tmp_path):
    app = path_app
    learner = learner_for(app, tmp_path)
    app.learning_store.enroll(course(EXT_ID), now=app._test_clock[0])
    service = app.study_path_service()
    assert EXT_ID in service.learning_entries and service.overview()["unavailable_added"] == 0
    learner.disable()
    service = app.study_path_service()  # registry change rebuilds the cached route
    assert EXT_ID not in service.learning_entries
    assert service.overview()["unavailable_added"] == 1
    assert EXT_ID in service.items  # the saved snapshot is still known (records stay readable)


def test_continue_with_only_orphans_shows_the_library_wait_page(path_app, tmp_path):
    app = path_app
    learner = learner_for(app, tmp_path)
    due(learner, app, EXT_ID)
    learner.disable()
    app.continue_learning()
    assert app.page == "learning_wait" and app.title == "所属内容库已停用"
    assert "学习记录、草稿和复习时间均已保留" in text_of(app.body)


def _library_items(monkeypatch):
    items = [dict(course(CORE_ID), category="基础"), dict(course(EXT_ID), category="基础"),
             dict(course("grammar:core:new"), category="基础")]
    monkeypatch.setattr(learning_ui, "learning_items", lambda family=None: [x for x in deepcopy(items)
                                                                    if family in (None, x["family"])])
    monkeypatch.setattr(learning_ui, "learning_item_views", learning_ui.learning_items)  # the library list reads views
    return items


@pytest.mark.parametrize("narrow", [False, True])
def test_library_panels_preserve_query_and_show_only_one_set_of_controls(learning_app, tmp_path, monkeypatch, narrow):
    from kanamemory import ui_components as u
    from support.learning_fixtures import click

    app = learning_app
    monkeypatch.setattr(u, "narrow_controls", lambda: narrow)
    _library_items(monkeypatch)
    learner_for(app, tmp_path).ids.add("grammar:core:new")
    app.show_learning_library()
    query = _lvs.library_query(app)
    category = _lvs.library_category(app)
    owner = _lvs.library_owner(app)
    assert category not in list(descendants(app.body))
    assert "例句库" not in text_of(app.body) and "desu" in text_of(app.body)
    before = app.store.read_revision()
    query.value = "masu"
    click(app, "筛选")
    assert owner in list(descendants(app.body)) and category in list(descendants(app.body))
    category.on_change(category)
    assert _lvs.library_query(app) is query
    click(app, "工具")
    assert category not in list(descendants(app.body)) and "例句库" in text_of(app.body)
    click(app, "收起")
    assert "例句库" not in text_of(app.body) and _lvs.library_query(app) is query
    assert app.store.read_revision() == before
    click(app, "筛选")
    owner.value = "测试扩展库"
    owner.on_change(owner)
    assert _lvs.library_query(app).value == "masu"
    assert "共 1 项" in text_of(app.body) and "desu" not in text_of(app.body)
    click(app, "重置")
    assert _lvs.library_query(app).value == "" and _lvs.library_owner(app).value == "全部库"
    assert "共 3 项" in text_of(app.body)
    _lvs.library_query(app).value = "没有这一项"
    click(app, "单词")
    assert _lvs.library_family(app) == "word" and _lvs.library_query(app).value == "没有这一项"
    assert "没有匹配" in text_of(app.body) and "学习下一项" not in text_of(app.body)
    click(app, "工具")
    click(app, "查找全部词库")
    app.show_words.assert_called_once()


def test_library_paging_filters_and_detail_targets(learning_app, tmp_path, monkeypatch):
    from support.learning_fixtures import click

    app = learning_app
    items = [dict(course(f"grammar:core:lesson-{i}"), category="基础") for i in range(25)]
    learner_for(app, tmp_path).ids.update(item["id"] for item in items)
    monkeypatch.setattr(learning_ui, "learning_item_views", lambda family=None: deepcopy(items))
    app.show_learning_library()
    query = _lvs.library_query(app)
    query.value = "lesson"
    query.on_confirm(query)
    assert "1–12 / 25" in text_of(app.body)
    click(app, "下一页")
    assert "13–24 / 25" in text_of(app.body) and _lvs.library_query(app).value == "lesson"
    click(app, "下一页")
    assert "25 / 25" in text_of(app.body) and "下一页" not in text_of(app.body)
    click(app, "上一页")
    entries = [w for w in descendants(app.body)
               if getattr(w, "_feedback_fragment", {}).get("kind") == "learning_library_entry"]
    assert [w._feedback_fragment["target_id"] for w in entries] == [item["id"] for item in items[12:24]]
    assert entries[0].text.startswith("lesson-12") and entries[0].on_press


def test_learning_library_tags_filters_and_separates_unavailable_items(learning_app, tmp_path, monkeypatch):
    app = learning_app
    _library_items(monkeypatch)
    learner = learner_for(app, tmp_path)
    learner.ids.add("grammar:core:new")
    app.learning_store.enroll(course(EXT_ID))
    app.show_learning_library(family="grammar")
    text = text_of(app.body)
    assert "所属库：核心库" in text and "所属库：测试扩展库" in text
    assert _lvs.library_owner(app).items == ["全部库", "核心库", "测试扩展库"]
    app.show_learning_library(family="grammar", library="测试扩展库")
    assert "共 1 项" in text_of(app.body) and "grammar:core:new" not in text_of(app.body)
    learner.disable()
    app.show_learning_library(family="grammar")
    text = text_of(app.body)
    assert "共 2 项 · 已加入 0 项 · 不可用 1 项" in text
    assert "masu · 所属内容库已停用" in text
    buttons = [node for node in descendants(app.body) if getattr(node, "on_press", None) and "masu" in str(node.text)]
    assert buttons == []  # not joinable, not mixed into the list
    assert "学习下一项" in text  # the next joinable item is an available one
    app.enroll_learning(course(EXT_ID))
    app.alert.assert_called()
    assert "内容库" in app.alert.call_args[0][0]


def test_optional_short_readings_do_not_replace_personal_source_or_position(learning_app, monkeypatch):
    from types import MethodType
    from unittest.mock import Mock
    from kanamemory.app import KanaMemory
    from kanamemory.material_input import LOCAL_READER, READER_SETTING
    from kanamemory.material_runtime import service
    from kanamemory.materials import guides
    from kanamemory import ui_components as ui
    from support.fake_ui import View
    from support.learning_fixtures import click, use_real_detail_back

    app = use_real_detail_back(learning_app)
    monkeypatch.setattr(ui.toga, "MultilineTextInput", View)
    app.show_local_reading = MethodType(KanaMemory.show_local_reading, app)
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.platform.tts_ready = False
    app.save_ai_form = Mock()
    source = "海です。山です。"
    service(app).save_local_source("", source)
    service(app).bookmark_line(LOCAL_READER, source, source.index("山"))
    bookmark = app.store.get_setting(READER_SETTING)
    raw = dict(schema_version=1, lesson_id="lesson", text="雨です。", reading="あめです。",
               translation="下雨了。", main_clause="雨です", modifiers=[], omitted_elements=[],
               obstacle_content_ids=[], transfer_retest_sentence="雪です。", source_attribution="作者", license="CC0")
    guide = guides.guide_for(dict(id="lesson", title="天气", reading_guide=raw), {}.get)
    available = [guide]
    monkeypatch.setattr(guides, "available_guides", lambda: tuple(available))
    _library_items(monkeypatch)
    app._view_key = None
    app.show_learning_library()
    click(app, "工具")
    click(app, "本地阅读与摘录")
    editor, = [node for node in descendants(app.body) if getattr(node, "value", None) == source]
    editor.value = "编辑到一半"
    available.clear()
    click(app, "开始精读")
    assert app.page == "material_local" and "已变化" in app.alert.call_args.args[0]
    available.append(guide)
    click(app, "开始精读")
    assert app.page == "material_reader" and "雨です。" in text_of(app.body)
    click(app, "换一句试试")
    assert "雪です。" in text_of(app.body)
    click(app, "返回选读")
    assert app.page == "material_local"
    assert editor in descendants(app.body) and editor.value == "编辑到一半"
    assert "先听再读" not in text_of(app.body)
    app.platform.tts_ready = True
    app.platform.stop = Mock()
    app.show_local_reading()
    click(app, "先听再读")
    assert "雨です。" not in text_of(app.body) and "下雨了。" not in text_of(app.body)
    click(app, "听这一句")
    assert "雨です" in app.speak_text.call_args.args[0]
    click(app, "返回短篇")
    assert "雨です。" in text_of(app.body)
    click(app, "返回选读")
    assert app.store.get_setting(LOCAL_READER) == source and app.store.get_setting(READER_SETTING) == bookmark
    app.save_ai_form.assert_not_called()


def test_library_can_listen_from_a_bookmark_without_exposing_the_saved_text(learning_app, monkeypatch):
    from types import MethodType
    from unittest.mock import Mock
    from kanamemory.app import KanaMemory
    from kanamemory.material_input import LOCAL_READER, READER_SETTING
    from kanamemory.material_runtime import service
    from support.learning_fixtures import click, use_real_detail_back

    app = use_real_detail_back(learning_app)
    _library_items(monkeypatch)
    app.show_local_reading = MethodType(KanaMemory.show_local_reading, app)
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.platform.tts_ready = True
    app.platform.stop = Mock()
    app.save_ai_form = Mock()
    app.show_learning_library()
    click(app, "工具")
    assert "先听上次原稿" not in text_of(app.body)
    source = "これは猫。花が咲く。海です。"
    service(app).save_local_source("", source)
    service(app).bookmark_line(LOCAL_READER, source, source.index("花"))
    saved = app.store.get_setting(READER_SETTING)
    app.platform.tts_ready = False
    app.show_learning_library()
    click(app, "工具")
    assert "先听上次原稿" not in text_of(app.body)
    app.platform.tts_ready = True
    app.show_learning_library()
    click(app, "工具")
    old = next(n for n in descendants(app.body) if getattr(n, "text", "") == "先听上次原稿")
    app.show_learning_library()
    click(app, "工具")
    old.on_press(old)
    assert app.page == "learning_library" and "花が咲く" not in text_of(app.body)
    service(app).save_local_source(source, "違う原稿。")
    click(app, "先听上次原稿")
    assert app.page == "learning_library" and "原稿已变化" in app.alert.call_args.args[0]
    service(app).save_local_source("違う原稿。", source)
    app.show_learning_library()
    click(app, "工具")
    click(app, "先听上次原稿")
    assert app.page == "material_reader" and "第 2 / 3 句" in text_of(app.body)
    assert "花が咲く" not in text_of(app.body) and "返回学习库" in text_of(app.body)
    app.speak_text.assert_not_called()
    for action, part in (("听前一句", "これは猫"), ("听后一句", "海です")):
        click(app, action)
        assert part in app.speak_text.call_args.args[0]
        assert "第 2 / 3 句" in text_of(app.body)
        assert not any(s in text_of(app.body) for s in ("これは猫", "花が咲く", "海です"))
        assert app.store.get_setting(READER_SETTING) == saved
    click(app, "听这一句")
    assert "花が咲く" in app.speak_text.call_args.args[0]
    click(app, "看原文")
    assert "花が咲く" in text_of(app.body)
    click(app, "下一句")
    assert "海です" not in text_of(app.body) and "本地词典" not in text_of(app.body)
    assert "听后一句" not in text_of(app.body) and "听前一句" in text_of(app.body)
    app.platform.tts_ready = False
    click(app, "听这一句")
    assert "暂时无法朗读" in text_of(app.body) and "海です" not in text_of(app.body)
    click(app, "看原文")
    assert "海です" in text_of(app.body)
    assert app.store.get_setting(LOCAL_READER) == source and app.store.get_setting(READER_SETTING) == saved
    click(app, "返回学习库")
    assert app.page == "learning_library" and "海です" not in text_of(app.body)
    app.save_ai_form.assert_not_called()


def test_learning_library_without_other_libraries_is_unchanged(learning_app, tmp_path, monkeypatch):
    app = learning_app
    _library_items(monkeypatch)
    app.show_learning_library(family="grammar")
    assert "所属库" not in text_of(app.body) and _lvs.library_owner(app) is None


def test_records_page_shows_orphan_state_and_keeps_history(path_app, tmp_path):
    app = path_app
    learner = learner_for(app, tmp_path)
    due(learner, app, EXT_ID)
    learner.disable()
    app.show_learning_records()
    text = text_of(app.body)
    assert "现在可练 0 项" in text and "所属内容库已停用" in text
    assert "学习记录、草稿和复习时间均保留" in text
