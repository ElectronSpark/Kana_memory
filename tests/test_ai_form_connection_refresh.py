"""Returning from local key configuration refreshes only the connection notice."""
from copy import deepcopy
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

import pytest

from support.ai_ui_support import ai_app
from support.example_ui_support import examples_app
from support.learning_fixtures import learning_app
from support.app_fixtures import question_app
from support.app_fixtures import setup_app
from support.learning_fixtures import click
from support.ai_ui_support import protected
from support.ai_ui_followups_support import ai_navigation_app
from support import ai_settings_support as _as
from support.fake_ui import text_of
from kanamemory.app import KanaMemory, PAGE_BINDINGS
from kanamemory.ai_service_ui import AIServiceUIMixin
from kanamemory.ai_ui import AI_FORM_SETTING
from support import ai_assistant_support as _ai


@pytest.fixture
def connection_app(ai_navigation_app):
    app = ai_navigation_app
    # Inert fake key, solely an in-memory store. No platform storage or network.
    value = {"key": ""}
    secrets = SimpleNamespace(get=lambda: value["key"],
        put=lambda key: value.update(key=key), remove=lambda: value.update(key=""))
    app._ai_secrets = Mock(return_value=secrets)
    app.ai_connection_status = MethodType(AIServiceUIMixin.ai_connection_status, app)
    app.show_ai_service_settings = MethodType(KanaMemory.show_ai_service_settings, app)
    return app, value


def test_return_to_ai_center_refreshes_saved_draft_and_counts(connection_app):
    from kanamemory.navigation import PageState
    from support.fake_ui import View

    app, _ = connection_app
    app.show_ai_center = MethodType(KanaMemory.show_ai_center, app)
    app._ai_scope = Mock(return_value={})
    remaining, proposals = {"remaining": 0}, []
    app.ai_practice_store = lambda: SimpleNamespace(counts=lambda *args: remaining)
    app.ai_material_store = lambda **kwargs: SimpleNamespace(list_proposals=lambda **kwargs: proposals)
    app.shared_material_rows = lambda: []
    library = PageState(("show_learning_library", None), "learning_library", "学习库", View())
    app.back_stack.pages.append(library)
    app.show_ai_center()
    center_key = app._view_key
    app._page_scroll.position = (0, 75)
    assert "继续上次输入" not in text_of(app.body)
    assert "待确认内容（0 批）" in text_of(app.body)

    click(app, "解析日文")
    raw = "学校へ行きます。駅で会いましょう。"
    _ai.form_fields(app)["source_text"].value = raw
    app.save_ai_form()
    assert app.store.get_setting(AI_FORM_SETTING)["drafts"]["analyze:"]["source_text"] == raw
    remaining["remaining"] = 2
    proposals.append({})
    assert app.go_back()
    assert app.page == "ai_center" and app._view_key == center_key
    assert app.back_stack.pages == [library]
    assert app._page_scroll.position == (0, 75)
    assert "继续 AI 练习（剩 2 题）" in text_of(app.body)
    assert "待确认内容（1 批）" in text_of(app.body)
    click(app, "继续上次输入")
    assert app.page == "ai_form"
    assert _ai.form_fields(app)["source_text"].value == raw
    assert [page.name for page in app.back_stack.pages] == ["learning_library", "ai_center"]
    app.ai_client.assert_not_called()


def test_local_selection_to_word_recall_without_ime_tts_or_ai(connection_app):
    from support.fake_ui import descendants
    from kanamemory.materials.clips import SETTING

    app, _ = connection_app
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.show_local_reading = MethodType(KanaMemory.show_local_reading, app)
    app.platform.tts_ready = False
    app.repo = Mock()
    app.repo.word_list_page.return_value = {"words": [
        dict(form="食べる", reading="たべる", chinese_gloss="吃东西")]}
    app.show_local_reading()
    field = next(n for n in descendants(app.body) if "4000" in (getattr(n, "placeholder", "") or ""))
    field.value = "これを食べる？"
    for action in ("保存并逐句读", "本地词典", "从原句选词", "食", "る", "摘录这个词", "摘录复习"):
        if action == "食":
            assert sum(1 for x in descendants(app.body) if x.text == action and x.on_press) == 1
        assert any(x.text == action and x.on_press for x in descendants(app.body)), (action, text_of(app.body))
        click(app, action)
    app.repo.word_list_page.assert_called_once_with("食べる", limit=4)
    before = deepcopy(app.store.get_setting(SETTING))
    assert "食べる" in text_of(app.body) and "たべる" not in text_of(app.body)
    click(app, "核对读音和词义")
    assert "たべる" in text_of(app.body) and "吃东西" in text_of(app.body)
    click(app, "回到原句")
    assert field.value in text_of(app.body) and app.store.get_setting(SETTING) == before
    app.ai_client.assert_not_called()


def test_local_clip_from_lookup_to_next_day_recall_and_another_sentence(connection_app, monkeypatch):
    from datetime import date
    from support.fake_ui import descendants
    from kanamemory.materials.clips import ClipDeck, SETTING

    app, _ = connection_app
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.show_local_reading = MethodType(KanaMemory.show_local_reading, app)
    app.platform.tts_ready = False
    app.repo = Mock()
    app.repo.word_list_page.return_value = {"words": [
        dict(form="食べる", reading="たべる", chinese_gloss="吃东西")]}
    today = date(2026, 12, 31)
    monkeypatch.setattr(ClipDeck, "today", lambda self: today)
    app.show_local_reading()
    field = next(n for n in descendants(app.body) if "4000" in (getattr(n, "placeholder", "") or ""))
    field.value = "これを食べる？パンを食べる。"
    for action in ("保存并逐句读", "本地词典", "从原句选词", "食", "る", "摘录这个词", "摘录复习",
                   "核对读音和词义", "回到原句", "下一句", "回到这条摘录"):
        click(app, action)
    assert "吃东西" in text_of(app.body)
    for action, date_text in (("一周后再练", "2027-01-07"), ("3 天后再练", "2027-01-03")):
        click(app, action)
        assert f"下次到期 {date_text} · 1 条" in text_of(app.body)
        assert app.store.get_setting(SETTING)["items"][0]["due"] == date_text
        click(app, "撤销")
        assert "到期 1 条" in text_of(app.body) and "たべる" not in text_of(app.body)
        click(app, "核对读音和词义")
    click(app, "明天再练")
    assert "到期 0 条" in text_of(app.body)
    saved = deepcopy(app.store.get_setting(SETTING))
    assert saved["items"][0]["due"] == "2027-01-01"
    today = date(2027, 1, 1)
    app.show_local_reading()
    click(app, "摘录复习")
    assert "到期 1 条" in text_of(app.body) and "たべる" not in text_of(app.body)
    click(app, "核对读音和词义")
    click(app, "换句自查")
    assert "パンを＿＿。" in text_of(app.body) and "食べる" not in text_of(app.body)
    click(app, "核对原句")
    click(app, "读这句上下文")
    assert "第 2 / 2 句" in text_of(app.body)
    click(app, "回到这条摘录")
    assert "たべる" in text_of(app.body)
    click(app, "跳过这条")
    assert app.store.get_setting(SETTING) == saved
    app.ai_client.assert_not_called()


def test_local_library_reader_separate_source_clear_undo_navigation_and_backup(connection_app):
    from support.fake_ui import descendants
    from kanamemory.material_input import LOCAL_READER
    from kanamemory.materials.clips import SETTING
    from kanamemory.progress_backup import export_backup, inspect_backup, import_backup

    app, _ = connection_app
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.show_local_reading = MethodType(KanaMemory.show_local_reading, app)
    app.platform.tts_ready = False
    app.show_ai_form("analyze")
    _ai.form_fields(app)["source_text"].value = "別の原稿。"
    app.save_ai_form()
    draft = app.store.get_setting(AI_FORM_SETTING)
    app.ai_connection_status = Mock(side_effect=AssertionError("local page must not check AI"))
    app.show_local_reading()
    original = app.body
    assert "配置 AI 服务" not in text_of(original)
    field = next(n for n in descendants(original) if "4000" in (getattr(n, "placeholder", "") or ""))
    assert not field.value
    click(app, "保存并逐句读")
    assert app.page == "material_local"
    field.value = "長" * 4001
    click(app, "保存并逐句读")
    assert app.page == "material_local" and app.store.get_setting(LOCAL_READER) is None
    text = "猫です。学校です。"
    field.value = text
    click(app, "保存并逐句读")
    assert app.store.get_setting(LOCAL_READER) == text
    click(app, "下一句")
    click(app, "记住位置")
    click(app, "摘录原句")
    click(app, "返回原稿")
    assert app.page == "material_local"
    app.body = original
    click(app, "清除本地原稿")
    assert app.store.get_setting(LOCAL_READER) == "" and app.store.get_setting(SETTING)["items"]
    click(app, "撤销清除")
    assert field.value == text
    click(app, "摘录复习")
    click(app, "回到原句")
    assert "第 2 / 2 句" in text_of(app.body)
    assert app.store.get_setting(AI_FORM_SETTING) == draft
    data = export_backup(app.store)
    inspect_backup(app.store, data)
    app.store.set_setting(LOCAL_READER, "")
    import_backup(app.store, data)
    assert app.store.get_setting(LOCAL_READER) == text
    app.ai_client.assert_not_called()


def test_local_reader_returns_to_unsent_original_without_a_key_or_ai_request(connection_app):
    from kanamemory.material_input import SELECTION_SETTING

    app, _ = connection_app
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.platform.tts_ready = False
    before = protected(app)
    app.show_ai_form("analyze")
    fields = _ai.form_fields(app)
    fields["source_text"].value = "学校へ行きます。駅で会いましょう。"
    click(app, "本地逐句读")
    assert app.page == "material_reader" and "听这一句" not in text_of(app.body)
    click(app, "下一句")
    click(app, "记住位置")
    click(app, "返回原稿")
    assert app.page == "ai_form" and _ai.form_fields(app) is fields
    assert fields["source_text"].value == "学校へ行きます。駅で会いましょう。"
    assert app.store.get_setting(SELECTION_SETTING, None) is None
    app.show_material_reader(_ai.form_context(app))
    assert "第 2 / 2 句" in text_of(app.body)
    assert protected(app) == before
    app.ai_client.assert_not_called()


def test_clip_context_drill_can_open_another_line_without_writing_any_answer(connection_app, monkeypatch):
    from datetime import date
    from kanamemory.materials.clips import ClipDeck, SETTING

    app, _ = connection_app
    day = date(2026, 1, 1)
    monkeypatch.setattr(ClipDeck, "today", lambda self: day)
    untouched = protected(app)
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.platform.tts_ready = False
    app.show_ai_form("analyze")
    _ai.form_fields(app)["source_text"].value = "駅です。駅です！駅にいます。駅はどこ？"
    click(app, "本地逐句读")
    click(app, "摘录原句")
    saved = app.store.get_setting(SETTING)
    click(app, "摘录复习")
    click(app, "换句自查")
    assert "＿＿にいます。" in text_of(app.body) and "駅にいます。" not in text_of(app.body)
    click(app, "换一句")
    click(app, "核对原句")
    assert "駅はどこ？" in text_of(app.body)
    click(app, "回到摘录")
    click(app, "换句自查")
    click(app, "核对原句")
    click(app, "读这句上下文")
    assert "第 3 / 4 句" in text_of(app.body)
    assert app.store.get_setting(SETTING) == saved
    click(app, "回到这条摘录")
    click(app, "回到原句")
    assert "第 1 / 4 句" in text_of(app.body)
    click(app, "回到这条摘录")
    click(app, "明天再练")
    assert "到期 0 条" in text_of(app.body)
    tomorrow = deepcopy(app.store.get_setting(SETTING))
    assert tomorrow["items"][0]["due"] == "2026-01-02"
    day = date(2026, 1, 2)
    click(app, "返回原稿")
    assert _ai.form_fields(app)["source_text"].value == "駅です。駅です！駅にいます。駅はどこ？"
    app.show_material_reader(_ai.form_context(app), review=True)
    assert "到期 1 条" in text_of(app.body)
    click(app, "换句自查")
    assert "＿＿にいます。" in text_of(app.body)
    click(app, "核对原句")
    click(app, "读这句上下文")
    click(app, "回到这条摘录")
    click(app, "跳过这条")
    assert app.store.get_setting(SETTING) == tomorrow
    assert protected(app) == untouched
    app.ai_client.assert_not_called()


def test_clips_without_speech_skip_restore_and_review_without_the_source(connection_app):
    from kanamemory.materials.clips import SETTING
    from kanamemory.progress_backup import export_backup, import_backup, inspect_backup

    app, _ = connection_app
    app.show_material_reader = MethodType(KanaMemory.show_material_reader, app)
    app.platform.tts_ready = False
    app.show_ai_form("analyze")
    fields = _ai.form_fields(app)
    fields["source_text"].value = "本です。駅です。"
    click(app, "本地逐句读")
    click(app, "下一句")
    click(app, "摘录原句")
    click(app, "撤销加入")
    click(app, "摘录原句")
    click(app, "摘录原句")
    assert "已在摘录" in text_of(app.body)
    click(app, "摘录复习")
    click(app, "回到原句")
    assert "第 2 / 2 句" in text_of(app.body)
    click(app, "摘录复习")
    saved = app.store.get_setting(SETTING)
    click(app, "跳过这条")
    assert app.store.get_setting(SETTING) == saved
    click(app, "查看全部摘录")
    click(app, "移出摘录")
    click(app, "撤销")
    assert app.store.get_setting(SETTING) == saved
    click(app, "明天再练")
    assert "到期 0 条" in text_of(app.body)
    click(app, "返回原稿")
    fields["source_text"].value = ""
    app.show_material_reader(_ai.form_context(app), review=True)
    click(app, "查看全部摘录")
    assert "駅です。" in text_of(app.body) and "回到原句" not in text_of(app.body)
    backup = export_backup(app.store)
    inspect_backup(app.store, backup)
    click(app, "移出摘录")
    assert not app.store.get_setting(SETTING)["items"]
    import_backup(app.store, backup)
    assert app.store.get_setting(SETTING)["items"][0]["text"] == "駅です。"
    app.ai_client.assert_not_called()


def test_save_configuration_then_back_clears_missing_notice_without_rebuilding_form(connection_app):
    app, secrets = connection_app
    before = protected(app)
    app.show_ai_form("analyze")
    fields, context, slot, status = _ai.form_fields(app), _ai.form_context(app), _ai.connection_slot(app), _ai.form_status(app)
    fields["source_text"].value = "今日は雨です。"
    fields["topic"].value = "保留这个主题"
    fields["count"].value = "2"
    app.start_ai_generation()  # Local credentials gate only; saves a stable request ID.
    assert "请先配置" in status.text
    saved = deepcopy(app.store.get_setting(AI_FORM_SETTING))
    click(app, "配置 AI 服务")
    _as.key_input(app).value = "sk-" + "inertFakeCredentialForLocalTestOnly" * 2
    click(app, "保存本机配置")
    assert secrets["key"] and _as.key_input(app).value == ""
    assert app.go_back()
    assert app.page == "ai_form"
    assert _ai.form_fields(app) is fields and _ai.form_context(app) is context
    assert _ai.connection_slot(app) is slot and _ai.form_status(app) is status
    assert not slot.children and status.text == ""
    assert fields["source_text"].value == "今日は雨です。"
    assert fields["topic"].value == "保留这个主题" and fields["count"].value == "2"
    assert app.store.get_setting(AI_FORM_SETTING) == saved
    assert _ai.generate_button(app).enabled and not _ai.cancel_button(app).enabled
    assert "ai_key_input" not in PAGE_BINDINGS["ai_form"]
    assert "ai_key_input" not in PAGE_BINDINGS["ai_service"]
    assert protected(app) == before
    app.ai_client.assert_not_called()


def test_remove_configuration_then_back_preserves_request_status_and_draft(connection_app):
    app, secrets = connection_app
    secrets["key"] = "sk-" + "inertFakeCredentialForLocalTestOnly" * 2
    app.show_ai_form("analyze")
    fields, slot = _ai.form_fields(app), _ai.connection_slot(app)
    fields["source_text"].value = "明日は晴れです。"
    request = app._ai_request()
    status = _ai.form_status(app)
    status.text = "已取消，输入已保留。"
    status._feedback_fragment = {"kind": "ai_request", "request": deepcopy(request)}
    saved = deepcopy(app.store.get_setting(AI_FORM_SETTING))
    before = protected(app)
    assert not slot.children
    app.show_ai_service_settings()
    click(app, "移除此地址的密钥")
    assert app.go_back()
    assert app.page == "ai_form" and _ai.form_fields(app) is fields and _ai.connection_slot(app) is slot
    assert app.ai_connection_status()['message'] in text_of(slot) and "配置 AI 服务" in text_of(slot)
    assert _ai.form_status(app) is status and status.text == "已取消，输入已保留。"
    assert status._feedback_fragment["request"] == request
    assert app.store.get_setting(AI_FORM_SETTING) == saved
    assert _ai.generate_button(app).enabled and not _ai.cancel_button(app).enabled
    assert protected(app) == before
    app.ai_client.assert_not_called()
