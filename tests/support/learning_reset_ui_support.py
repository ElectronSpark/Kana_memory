"""Shared learning reset ui fixtures and assertions; no collected scenarios."""
from support.paths import ROOT as _TEST_ROOT
from unittest.mock import AsyncMock
from kanamemory.content import ContentRepository
from kanamemory.app import KanaMemory
from types import MethodType
from unittest.mock import Mock
from kanamemory.navigation import PageState
from pathlib import Path
from types import SimpleNamespace
from kanamemory.domain import StudyStore
from support.fake_ui import View
from record_test_support import decode_current
from support.learning_reset_support import populate
import pytest
from support import ink_support as _ink
from support import kana_support as _ks
from support import practice_setup_support as _ps


CONTENT = _TEST_ROOT / "app/src/kanamemory/resources/content.sqlite3"


@pytest.fixture
def reset_app(setup_app, tmp_path):
    app = setup_app
    with ContentRepository(CONTENT) as repo, StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        app.repo, app.store = repo, store
        _s62_0, _s62_1 = populate(store)
        _ks.set_session_id(app, _s62_0)
        _ks.set_questions(app, _s62_1)
        _ks.set_question(app, _ks.questions(app)[2])
        _ks.set_question_index(app, 2)
        _ks.set_session_right(app, 2)
        app.page, app._page_token = "settings", app._page_token + 1
        _ink.set_ink_revision(app, 2)
        app._audio_serial = 3
        _ks.set_assisted_attempts(app, {(_ks.session_id(app), 2)})
        _ks.set_answered_attempts(app, {(_ks.session_id(app), 0), (_ks.session_id(app), 1)})
        _ink.set_strokes(app, [[[1, 2, 3]]])
        _ink.set_active_stroke(app, [(1, 2, 3)])
        app._preview_pending, app._practice_context = object(), True
        _ps.set_practice_start_token(app, object())
        _ps.set_practice_start_task(app, None)
        app._navigating, app._view_key = False, ("show_settings", None)
        app._sync_back_handler = Mock()
        app._capture_page = Mock(return_value=PageState(("show_settings", None), "settings", "设置", View()))
        app.back_stack.pages = [PageState(("show_question", None), "question", "练习", View(),
                                         {"session_id": _ks.session_id(app), "question": _ks.question(app)})]
        app.main_window = SimpleNamespace(dialog=AsyncMock(return_value=True))
        app.service_message = "日语声音已就绪"
        app.model_state, app.platform.tts_ready = "ready", True
        app.platform.chinese_voice_status = Mock(return_value={"detail": "可用"})
        app.mixed_label = lambda *items, **kwargs: View(text="".join(map(str, items)))
        for name in ("install_tts_data", "refresh_services", "open_tts_settings", "show_free_ink",
                     "speak_chinese", "speak_text", "export_learning_backup", "import_learning_backup",
                     "export_previous_backup", "convert_legacy_learning_records", "show_notices"):
            setattr(app, name, Mock())
        app.delete_learning_data = MethodType(KanaMemory.delete_learning_data, app)
        app.show_settings = MethodType(KanaMemory.show_settings, app)
        app._practice_preferences = KanaMemory._clean_preferences({"count": "自定义", "custom_count": "27"})
        store.set_setting("practice_preferences", app._practice_preferences)
        app.alert.reset_mock()
        yield app


def saved_tables(app):
    return decode_current(app.store.export_backup())["tables"]


def retained_state(app):
    return (_ks.session_id(app), _ks.questions(app), _ks.question(app), _ks.question_index(app), _ks.session_right(app),
            set(_ks.assisted_attempts(app)), set(_ks.answered_attempts(app)), list(app.back_stack.pages),
            _ink.strokes(app), _ink.active_stroke(app), app._preview_pending, app._practice_context,
            _ink.ink_revision(app), app._audio_serial, _ps.practice_start_token(app))
