"""Practice controller fixtures; consumers explicitly import required fixtures.

No autouse registration. Controls remain synthetic; Android is verified separately.
"""
from kanamemory import ui_components as component_ui, lesson_diagram_ui
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import app as app_module
from kanamemory.app import KanaMemory
from kanamemory.navigation import BackStack
from support.fake_ui import View, ScrollView
from support import kana_support as _ks
from support import practice_setup_support as _ps

CHOICE = "看假名选读音"

HANDWRITING = "听音手写假名"

WORD = "听词选假名"

PARTIAL = "部分假名（较容易）"

FULL = "完整假名表（较难）"

DEFAULT_SCOPES = ("清音与拨音", "浊音", "半浊音", "拗音")

DEFAULT_CATEGORIES = ("basic", "dakuten", "handakuten", "yoon")


def activity_indicator(**kw):
    """A fake toga.ActivityIndicator: a View marked as a running indicator."""
    node = View(**kw)
    node._activity_indicator = True
    return node

@pytest.fixture
def setup_app(monkeypatch):
    def fake_diagram(diagram):
        node = View(text=diagram['label'])
        node._lesson_vector = True
        node._diagram_spec = diagram
        return node
    monkeypatch.setattr(lesson_diagram_ui, "lesson_canvas", fake_diagram)
    # Real labels and buttons expose a mutable style (e.g. text roles, multi-cloze slot tabs).
    monkeypatch.setattr(component_ui, "label", lambda text, **kw:
        View(text=text, **{"style": SimpleNamespace(), **kw}))
    monkeypatch.setattr(component_ui, "button", lambda text, handler, **kw:
        View(text=text, on_press=handler, **{"style": SimpleNamespace(), **kw}))
    monkeypatch.setattr(component_ui, "col", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(component_ui, "row", lambda *children, **kw: View(*children, **kw))
    monkeypatch.setattr(app_module.toga, "Selection", lambda **kw: View(**kw))
    monkeypatch.setattr(app_module.toga, "TextInput", lambda **kw: View(**kw))
    monkeypatch.setattr(app_module.toga, "Switch", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(app_module.toga, "ScrollContainer", ScrollView)
    monkeypatch.setattr(app_module.toga, "ActivityIndicator", activity_indicator)
    monkeypatch.setattr(app_module, "kana_scope_inventory", lambda *args, scopes, **kw:
        {title: {"total": 0, "learned": 0, "queued": 0, "not_included": 0} for title in scopes})
    app = _ks.init_evidence(_ks.init_session(SimpleNamespace(page="home", _page_token=8, _starting_practice=False, loop=Mock(), _practice_preferences={"kind": CHOICE, "script": "平假名", "word_table": PARTIAL,
                               "research": False, "schedule": "多轮强化"}, model_state="not_downloaded", model_message="", _model_request=0, _model_checking=False, _model_downloading=False, platform=SimpleNamespace(tts_ready=False, model_status=AsyncMock(return_value="ready"), stop=Mock()), heading=lambda text: View(text=text), note=lambda text: View(text=text), entry_card=lambda *children, **kw: View(*children, **kw), go_back=Mock(), show_settings=Mock(), show_tutor_center=Mock(), show_retention_check_center=Mock(), alert=Mock(), repo=Mock(), store=Mock(), back_stack=BackStack(), show_question=Mock(), _checkpoint=Mock(), refresh_home_actions=Mock(), refresh_shared_material_notice=Mock(), practice_plan_summary=Mock(return_value={"total": 10, "due": 0, "new": 10}), study_path_service=lambda: SimpleNamespace(overview=lambda: {}), _path_next_controls=Mock(return_value=[])), research_enabled=False, script="hiragana", use_full_keyboard=False), assisted_attempts=set(), answered_attempts=set())
    app.store.daily_new_limit = 10
    # App-run plans are an explicit startup opt-in (practice_round.enable);
    # a bare Mock would answer that flag with a truthy Mock.
    app.store._practice_run_enabled = False
    app.store.start_session.return_value = "new-session"
    app.repo.approved_word_count.return_value = 0
    app.repo.lexical_review = None
    for name in ("refresh_practice_setup", "_practice_config", "_practice_kinds", "_practice_rounds", "_practice_schedule_mode", "_practice_word_collection", "_practice_new_only", "start_practice", "_start_practice", "model_label",
                 "model_controls", "refresh_model_ui", "check_model", "download_model"):
        setattr(app, name, MethodType(getattr(KanaMemory, name), app))

    def screen(name, title, *children, **kwargs):
        app.page, app.title = name, title
        app._page_token += 1
        app.body = View(*children)
        return app.body

    app.screen = screen
    KanaMemory.show_practice_setup.__wrapped__(app)
    return app

def set_mode(app, kind, *, script=None, research=None, table=None, scopes=None, count=None, batch=None):
    _ps.kind_picker(app).value = kind
    if script is not None:
        _ps.script_picker(app).value = script
    if research is not None:
        _ps.research_switch(app).value = research
    if table is not None:
        _ps.word_table_picker(app).value = table
    if scopes is not None:
        for title, control in _ps.scope_switches(app).items():
            control.value = title in scopes
    if count is not None:
        _ps.count_picker(app).value = f"{count} 项"
    if batch is not None:
        _ps.batch_picker(app).value = batch
    app.refresh_practice_setup()

@pytest.fixture
def question_app(setup_app, monkeypatch):
    app = setup_app
    monkeypatch.setattr(app_module.toga, "ScrollContainer", ScrollView)
    app.main_window = SimpleNamespace(size=SimpleNamespace(width=440))
    _ks.set_session_id(app, "session")
    _ks.set_question_index(app, 0)
    _ks.set_session_right(app, 0)
    # Some focused feedback tests begin at an already displayed question.
    _ks.set_question_started(app, app_module.time.monotonic())
    _ks.set_answer_submitted_at(app, None)
    _ks.set_answer_duration_ms(app, None)
    app.content_label = lambda text, **kw: View(text=text, **kw)
    app.mixed_label = lambda *parts, **kw: View(text="".join(str(getattr(part, "text", part)) for part in parts), **kw)
    app.show_ink_page = Mock()
    app._preview_pending = None
    app.preview_practice_answer = Mock()
    for name in ("_attempt_key", "show_word_question", "change_romaji_answer", "append_word_key", "delete_word_key", "reveal_answer", "choose_practice_answer"):
        setattr(app, name, MethodType(getattr(KanaMemory, name), app))
    app.check_answer = MethodType(KanaMemory.check_answer.__wrapped__, app)
    app.show_question = MethodType(KanaMemory.show_question.__wrapped__, app)
    app.save_rating = Mock()
    app.play_question_audio = Mock()
    return app


def pause_typing(app, control):
    """Edit a debounced text field, then let the typing pause elapse."""
    app.loop.call_later.reset_mock()
    control.on_change(control)
    delay, callback = app.loop.call_later.call_args.args[:2]
    assert delay == KanaMemory.TEXT_INPUT_DELAY
    callback()


def elapse_draft_delay(app):
    """Let the keystroke-draft pause elapse: fire the last armed draft timer.

    Keystrokes persist their checkpoint at most DEFAULT_DELAY later (WP1); a
    scenario reading the stored draft right after typing waits for that first.
    """
    from kanamemory.draft_debounce import DEFAULT_DELAY
    armed = [call for call in app.loop.call_later.call_args_list
             if call.args and call.args[0] == DEFAULT_DELAY]
    assert armed, "no keystroke draft timer was armed"
    armed[-1].args[1]()


def kana_route_handoff(app):
    """Main-lane kana practice hands off to the study-path route, which resumes
    the saved kana queue. Stub only that handoff for kana-queue fakes; course
    controllers without a route keep their standalone behaviour."""
    app.continue_study_path = Mock(side_effect=lambda *args, **kwargs: app.show_question())
    return app.continue_study_path

def render_question(app, kind):
    from kanamemory.domain import Question
    _ks.set_questions(app, [Question("kana-test" if not kind.startswith("word_") else "word-test", kind,
        "hiragana", "", "shi" if kind == "kana_romaji" else "し",
        options=["し", "き", "い"], metadata={"kana_symbol":"し", "romaji":"shi", "meaning_hint":"poem", "content_version":"test"})])
    app.show_question()
