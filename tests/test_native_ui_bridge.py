import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from kanamemory.feedback.display import feedback_preview
from kanamemory.feedback_context import capture_feedback_context, context_sha256
from kanamemory.native_ui import NativeUI, Page, install, node
from kanamemory.navigation import PageState
from kanamemory.page_restore import schedule_scroll_restore


class Label:
    def __init__(self, text):
        self.text = text
        self.children = []


class Host:
    def __init__(self):
        self.page = None
        self.frame = object()
        self.restored = None
        self.backdrop = None

    def readInteraction(self, key):
        return False

    def render(self, payload):
        self.page = json.loads(payload)

    def capture(self):
        return self.frame

    def restore(self, payload, frame):
        self.render(payload)
        self.restored = frame

    def renderWithBackdrop(self, payload, retained, backdrop, close):
        self.render(payload)
        self.backdrop = (retained, backdrop, close)

    def compat(self):
        self.page = None


class App:
    def __init__(self, loop):
        self.loop = loop
        self.page = 'home'
        self._page_token = 1
        self.title_label = Label('今日学习')
        self.subtitle_label = Label('下一轮')
        self.root = Label('')
        self.navigation = object()
        self.root.children.append(self.navigation)
        self.header_title_box = Label('')
        self.header_back_button = object()
        self.header_back_slot = Label('')
        self.events = []
        self.host = Host()
        self._native_ui = NativeUI(self, self.host)

    def go_back(self): self.events.append('back')

    def begin_page_feedback(self): self.events.append('feedback')

    def show_home(self): self.events.append('home')

    def show_practice_hub(self): self.events.append('practice')

    def show_learning_library(self): self.events.append('library')

    def show_settings_hub(self): self.events.append('settings')


@pytest.fixture
def app():
    loop = asyncio.new_event_loop()
    try:
        yield App(loop)
    finally:
        loop.close()


def test_registered_control_ids_and_tabs_only(app):
    bridge = app._native_ui
    bridge.show(Page(body=[node('button', 'lesson.open', text='详细')],
                     actions={'lesson.open': lambda: app.events.append('lesson')}))
    shown = app.host.page
    token = shown['token']
    assert [tab['text'] for tab in shown['tabs']] == ['今日', '练习', '学习库', '设置']
    assert bridge.dispatch(token, 'lesson.open', 'click', '')
    assert bridge.dispatch(token, '@feedback', 'click', '')
    assert bridge.dispatch(token, '@tab.practice_hub', 'click', '')
    for control in ('详细', 'app.show_settings_hub', 'unlisted'):
        assert not bridge.dispatch(token, control, 'click', '')
    assert app.events == ['lesson', 'feedback', 'practice']


def test_edit_callbacks_preserve_structured_utf16_positions(app):
    bridge = app._native_ui
    bridge.show(Page(body=[node('field', 'answer'), node('field', 'search')],
                     inputs={'search': app.events.append}, edits={'answer': app.events.append}))
    token = app.host.page['token']
    answer = {'text': '𠮷か', 'start': 3, 'end': 3, 'composing_start': 2, 'composing_end': 3}
    assert bridge.dispatch(token, 'answer', 'edit', json.dumps(answer))
    assert bridge.dispatch(token, 'search', 'edit', json.dumps(answer))
    assert not bridge.dispatch(token, 'search', 'click', '')
    assert app.events == [answer, '𠮷か']


@pytest.mark.parametrize("busy", [False, True])
def test_native_toga_backup_distinguishes_its_handler_from_other_work(app, monkeypatch, tmp_path, busy):
    from toga.handlers import wrapped_handler
    from kanamemory import backup_runtime, backup_ui
    from kanamemory.backup.display import BUSY_BLOCK_MESSAGE
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    exported, alerts, scheduled = [], [], []
    app.store = StudyStore(tmp_path / "live", time_zone="UTC")
    app.learning_store = LearningStore(app.store)
    app.main_window = SimpleNamespace(content=app.root)
    app._checkpoint = lambda: True
    app.alert = alerts.append
    app.page = "learning_data"

    async def export_archive(data, filename):
        exported.append(data)
        return True

    app.platform = SimpleNamespace(export_backup=export_archive)
    monkeypatch.setattr(backup_ui._pages, "build_busy_view",
                        lambda *args, **kwargs: SimpleNamespace(root=object()))
    handler = wrapped_handler(app, backup_ui.export)

    def press():
        task = handler()
        scheduled.append(task)
        return task

    bridge = app._native_ui
    bridge.show(Page(body=[], actions={"backup.export": press}))

    async def run():
        blocker = None
        if busy:
            waiting, release = asyncio.Event(), asyncio.Event()

            async def pick_file():
                waiting.set()
                await release.wait()

            other = SimpleNamespace(platform=SimpleNamespace(import_backup=pick_file))
            blocker = asyncio.create_task(backup_ui.convert_legacy(other))
            await waiting.wait()
        try:
            assert bridge.dispatch(bridge.display_token, "backup.export", "click", "")
            await scheduled[0]
            assert not backup_runtime.has_active_request(app)
            if busy:
                assert not exported
                assert len(alerts) == 1 and BUSY_BLOCK_MESSAGE in alerts[0]
            else:
                assert len(exported) == 1 and exported[0].startswith(b"PK"), alerts
                assert alerts == ["学习备份已导出。"]
        finally:
            if blocker is not None:
                release.set()
                await blocker

    try:
        app.loop.run_until_complete(run())
    finally:
        app.store.close()


@pytest.mark.parametrize("outcome", ["success", "exception", "cancel"])
@pytest.mark.parametrize("current", [True, False])
def test_native_scheduled_future_completion(app, monkeypatch, outcome, current):
    future = app.loop.create_future()
    bridge = app._native_ui
    refreshes, errors = [], []
    monkeypatch.setattr(bridge, "request_refresh", lambda: refreshes.append(True))
    monkeypatch.setattr("kanamemory.native_ui.record_error", lambda *error: errors.append(error))
    bridge.show(Page(body=[], actions={"test.future": lambda: future}))
    assert bridge.dispatch(bridge.display_token, "test.future", "click", "")
    refreshes.clear()
    if not current:
        app._page_token += 1
        bridge.show(Page(body=[]))
    error = ValueError("synthetic handler failure")
    if outcome == "exception":
        future.set_exception(error)
    elif outcome == "cancel":
        future.cancel()
    else:
        future.set_result(None)
    app.loop.run_until_complete(asyncio.sleep(0))
    assert len(refreshes) == int(current and outcome != "cancel")
    assert errors == ([("platform_native_ui", "callback", error)] if outcome == "exception" else [])


def test_native_bare_coroutine_runs_only_for_its_current_page(app, monkeypatch):
    bridge = app._native_ui
    refreshes = []
    monkeypatch.setattr(bridge, "request_refresh", lambda: refreshes.append(True))

    async def handle():
        app.events.append("ran")

    page = Page(body=[], actions={"test.coroutine": handle})
    bridge.show(page)
    assert bridge.dispatch(bridge.display_token, "test.coroutine", "click", "")
    app.loop.run_until_complete(asyncio.sleep(0))
    assert app.events == ["ran"] and len(refreshes) == 2

    assert bridge.dispatch(bridge.display_token, "test.coroutine", "click", "")
    app._page_token += 1
    bridge.show(Page(body=[]))
    app.loop.run_until_complete(asyncio.sleep(0))
    assert app.events == ["ran"] and len(refreshes) == 3


def test_refresh_keeps_identity_and_updates_callbacks_until_card_changes(app):
    key = ['one']
    new_callback = [False]

    def source():
        showing = ('new' if new_callback[0] else 'old', key[0])
        return Page(body=[], key=key[0], card=key[0], guard_ms=100,
                    actions={'action': lambda: app.events.append(showing)})

    bridge = app._native_ui
    bridge.show(source)
    before = app.host.page['token']
    new_callback[0] = True
    bridge.request_refresh()
    app.loop.run_until_complete(asyncio.sleep(0))
    assert app.host.page['token'] == before
    assert bridge.dispatch(before, 'action', 'click', '')
    key[0] = 'two'
    bridge.refresh()
    assert app.host.page['token'] != before
    assert not bridge.dispatch(before, 'action', 'click', '')
    assert app.events == [('new', 'one')]


def test_retained_page_reuses_frame_and_rejects_both_expired_tokens(app):
    bridge = app._native_ui
    bridge.show(Page(body=[], actions={'answer': lambda: app.events.append('answer')}))
    question_token = app.host.page['token']
    previous = PageState(('question', 1), 'question', '题目', object(), native_state=bridge.capture())
    app._page_token += 1
    assert not bridge.dispatch(question_token, 'answer', 'click', '')
    bridge.show(Page(body=[], actions={'cancel': lambda: app.events.append('cancel')}))
    editor_token = app.host.page['token']
    app._page_token += 1
    schedule_scroll_restore(app, previous, only_if_changed=False)
    assert app.host.frame is app.host.restored
    assert not bridge.dispatch(question_token, 'answer', 'click', '')
    assert not bridge.dispatch(editor_token, 'cancel', 'click', '')
    assert bridge.dispatch(app.host.page['token'], 'answer', 'click', '')
    assert app.events == ['answer']


@pytest.mark.parametrize("outcome", ["success", "cancel", "failure"])
@pytest.mark.parametrize("native", [True, False])
def test_backup_worker_suspends_native_page_and_first_back_returns_to_settings(app, monkeypatch, tmp_path, outcome, native):
    from kanamemory import backup_runtime, backup_ui
    from kanamemory.backup_worker import BackupCancelled, BackupJob
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from kanamemory.swipe_runtime import handle_swipe
    from support.fake_ui import View

    app.store = StudyStore(tmp_path / "live", time_zone="UTC")
    app.learning_store = LearningStore(app.store)
    app.main_window = SimpleNamespace(content=app.root)
    app.content_slot = View(View())
    app.content_slot.children[0]._swipe_step = lambda direction: app.events.append("old-swipe")
    app._checkpoint = lambda: True
    monkeypatch.setattr(backup_runtime, "check_ready", lambda _: None)
    monkeypatch.setattr(backup_ui._pages, "build_busy_view",
                        lambda *args, **kwargs: SimpleNamespace(root=object()))
    bridge = app._native_ui
    app.page = "settings_hub"
    bridge.show(Page(body=[], key="settings"))
    settings = bridge.capture()

    def go_back():
        app.events.append("back")
        app.page = "settings_hub"
        app._page_token += 1
        bridge.show(settings.source, retained=settings)

    app.go_back = go_back
    app.page = "learning_data"
    app.title_label.text = "学习数据"
    app.header_back_slot.children.append(app.header_back_button)
    app._page_token += 1
    bridge.show(Page(body=[], key="learning_data"))
    old_token = bridge.display_token
    if not native:
        monkeypatch.setattr(backup_ui, "_native_export", lambda *args: None)
    original_run = BackupJob.run

    async def run(job):
        assert backup_runtime.is_busy(app)
        if native:
            assert app.main_window.content is app.root
            assert set(app.host.page["actions"]) == {"backup.cancel", "@back"}
            assert not app.host.page["tabs"] and not app.host.page["back"]
            assert not bridge.dispatch(bridge.display_token, "@feedback", "click", "")
        else:
            assert app.main_window.content is not app.root and app.host.page is None
        assert not bridge.dispatch(old_token, "@back", "click", "")
        assert not handle_swipe(app, 1)
        if outcome == "cancel":
            raise BackupCancelled()
        if outcome == "failure":
            raise OSError("synthetic worker failure")
        return await original_run(job)

    monkeypatch.setattr(BackupJob, "run", run)
    try:
        operation = backup_ui._stage(app, "export", "准备备份")
        if outcome == "success":
            assert app.loop.run_until_complete(operation).value.startswith(b"PK")
        else:
            with pytest.raises(BackupCancelled if outcome == "cancel" else OSError):
                app.loop.run_until_complete(operation)
        assert not backup_runtime.is_busy(app)
        assert app.main_window.content is app.root
        assert app.host.restored is app.host.frame
        assert app.host.page["route"] == "learning_data"
        assert bridge.page_token == app._page_token
        assert not bridge.dispatch(old_token, "@back", "click", "")
        assert bridge.dispatch(bridge.display_token, "@back", "click", "")
        assert app.host.page["route"] == "settings_hub" and app.events == ["back"]
    finally:
        app.store.close()


@pytest.mark.parametrize("reopen_failed", [False, True])
def test_committed_restore_never_reattaches_old_native_page(app, monkeypatch, tmp_path, reopen_failed):
    from kanamemory import backup_runtime, backup_ui
    from kanamemory.backup_worker import BackupJob, BackupResult
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from kanamemory.navigation import BackStack
    from support.fake_ui import View

    app.store = StudyStore(tmp_path / "live", time_zone="UTC")
    app.learning_store = LearningStore(app.store)
    app.main_window = SimpleNamespace(content=app.root)
    app.back_stack = BackStack()
    app._checkpoint = lambda: True
    app._clean_preferences = lambda value: value
    monkeypatch.setattr(backup_runtime, "check_ready", lambda _: None)
    monkeypatch.setattr(backup_ui._pages, "build_busy_view",
                        lambda *args, **kwargs: SimpleNamespace(root=object()))
    failed_view = View(text="重新打开")
    monkeypatch.setattr(backup_ui._pages, "build_reopen_failed_view", lambda *args, **kwargs: failed_view)
    bridge = app._native_ui
    app.page = "learning_data"
    bridge.show(Page(body=[], key="learning_data"))
    old_token = bridge.display_token

    def show_home():
        assert app.host.page is None and app.main_window.content is not app.root
        app.page = "home"
        app._page_token += 1
        bridge.show(Page(body=[], key="home"))

    app.show_home = show_home

    async def commit(job):
        job.committed = True
        return BackupResult(None, committed=True)

    monkeypatch.setattr(BackupJob, "run", commit)
    if reopen_failed:
        def fail(*args, **kwargs):
            raise OSError("synthetic UI reopen failure")

        monkeypatch.setattr(backup_ui, "StudyStore", fail)
    try:
        operation = backup_ui._stage(app, "restore", "恢复备份", b"synthetic worker input")
        if reopen_failed:
            with pytest.raises(OSError):
                app.loop.run_until_complete(operation)
            assert app.host.page is None and app.main_window.content is failed_view
            assert backup_runtime.is_busy(app) and backup_runtime.reopen_failed(app)
        else:
            app.loop.run_until_complete(operation)
            assert app.host.page is None and app.main_window.content is not app.root
            backup_runtime.refresh_restored_app(app, app.root)
            assert app.host.page["route"] == "home" and app.main_window.content is app.root
            assert not backup_runtime.is_busy(app)
        assert backup_runtime.restore_committed(app)
        assert app.host.restored is None
        assert not bridge.dispatch(old_token, "@back", "click", "")
    finally:
        app.store.close()


def test_compatibility_and_malformed_specs_clear_old_callbacks(app):
    bridge = app._native_ui
    bridge.show(Page(body=[], actions={'approve': lambda: app.events.append('approve')}))
    token = app.host.page['token']
    app._page_token += 1
    bridge.show(Page(body=[node('text', text=float('nan'))]))
    assert app.host.page is None
    assert not bridge.dispatch(token, 'approve', 'click', '')
    assert app.events == []


def test_overlay_back_closes_current_sheet_without_replacing_tab(app):
    shown = [True]

    def close():
        shown[0] = False

    def source():
        overlay = [node('button', 'overlay.close', text='关闭')] if shown[0] else []
        return Page(body=[], overlay=overlay, overlay_close='overlay.close', actions={'overlay.close': close})

    bridge = app._native_ui
    bridge.show(source)
    token = app.host.page['token']
    assert app.host.page['overlay'][0]['id'] == 'overlay.close'
    assert bridge.dismiss_overlay()
    app.loop.run_until_complete(asyncio.sleep(0))
    assert app.host.page['token'] == token
    assert app.host.page['overlay'] == []
    assert not bridge.dismiss_overlay()


def test_none_card_is_serialized_as_empty_string(app):
    app._native_ui.show(Page(body=[], card=None))
    assert app.host.page['card'] == ''


def test_explicitly_replacing_root_filters_suppresses_scroll_restore(app):
    app._native_ui.show(Page(body=[]))
    assert app.host.page['restore_root_scroll'] is True
    app._native_ui.show(Page(body=[], restore_root_scroll=False))
    assert app.host.page['restore_root_scroll'] is False


def test_draft_failure_banner_is_rendered_once_and_removed_after_retry(app):
    app._draft_notice_label = Label('输入暂未保存')
    bridge = app._native_ui
    bridge.show(Page(body=[node('text', text='今日学习')]))
    token = app.host.page['token']
    assert [item['text'] for item in app.host.page['body']] == ['输入暂未保存', '今日学习']
    assert app.host.page['body'][0]['live'] == 'polite'
    app._draft_notice_label.text = ''
    bridge.request_refresh()
    app.loop.run_until_complete(asyncio.sleep(0))
    assert app.host.page['token'] == token
    assert [item['text'] for item in app.host.page['body']] == ['今日学习']


def test_feedback_backdrop_references_previous_frame_without_reopening_its_controls(app):
    bridge = app._native_ui
    bridge.show(Page(body=[node('text', text='题干')], actions={'answer': lambda: app.events.append('answer')}))
    token = app.host.page['token']
    retained = bridge.capture()
    app._page_token += 1
    app.page = 'report_editor'
    app.header_back_slot.children = [app.header_back_button]
    bridge.show(Page(body=[], actions={'feedback.cancel': lambda: app.events.append('cancel')},
                     backdrop=retained, backdrop_close='feedback.cancel'))
    report_token = app.host.page['token']
    assert app.host.backdrop == (None, retained.frame, 'feedback.cancel')
    assert app.host.page['title'] == '页面反馈'
    assert app.host.page['header_cancel'] == 'feedback.cancel'
    assert not app.host.page['back']
    assert not app.host.page['tabs']
    assert not bridge.dispatch(report_token, '@feedback', 'click', '')
    assert not bridge.dispatch(token, 'answer', 'click', '')
    assert not bridge.dispatch(report_token, 'answer', 'click', '')
    assert bridge.dispatch(report_token, 'feedback.cancel', 'click', '')
    app._page_token += 1
    app.page = 'home'
    bridge.show(retained.source, retained=retained)
    assert app.host.restored is retained.frame
    assert bridge.dispatch(app.host.page['token'], 'answer', 'click', '')
    assert app.events == ['cancel', 'answer']


def test_install_passes_toga_window_content_wrapper(app, monkeypatch):
    activity = object()
    wrapper = object()
    mounted = []
    app.root._impl = SimpleNamespace(native=object())
    app.main_window = SimpleNamespace(_impl=SimpleNamespace(container=SimpleNamespace(native_content=wrapper)))
    classes = {
        'org.beeware.android.MainActivity': SimpleNamespace(singletonThis=activity),
        'org.example.kanamemory.KanaNativeHost': lambda *args: mounted.append(args) or app.host,
        'org.example.kanamemory.KanaNativeHost$Events': object,
    }
    monkeypatch.setitem(sys.modules, 'java', SimpleNamespace(dynamic_proxy=lambda cls: cls, jclass=classes.__getitem__))
    install(app)
    assert mounted[0][:2] == (activity, wrapper)
    assert app._native_ui.host is app.host


def test_report_reads_last_render_without_rebuilding_or_exposing_hidden_answers(app):
    app.root.text = '旧页面的隐藏内容'
    app.root._feedback_fragment = {'kind': 'lesson', 'answer': '隐藏答案'}
    calls = []
    label = node('text', text='図書館', reading='としょかん')

    def source():
        calls.append(True)
        return Page(body=[
            node('study_section', title='今日', header=[label], children=[
                node('study_navigation', action=node('button', 'secret.identifier', text='学习安排')),
                node('study_choices', title='当前选择', children=[node('button', text='未打开选项')]),
                node('field', text='不可显示', password=True),
                node('checkbox', checked=False, mixed=True, text='复习范围'),
            ]),
        ], dock=[node('button', text='继续', enabled=False)])

    bridge = app._native_ui
    bridge.show(source)
    label['text'] = '未绘制内容'
    report = capture_feedback_context(app)
    assert report['sha256'] == context_sha256(report)
    assert report['fragments'][0]['data']['answer'] == '隐藏答案'
    tree = feedback_preview(report)['widget_tree']
    assert tree['type'] == 'AndroidPage'
    assert [section['type'] for section in tree['children']] == ['header', 'body', 'dock', 'tabs']
    assert tree['children'][2]['children'][0]['enabled'] is False
    visible = json.dumps(tree, ensure_ascii=False)
    for text in ('今日', '図書館', 'としょかん', '学习安排', '当前选择', '复习范围', '继续', '学习库'):
        assert text in visible
    for text in ('旧页面', '隐藏答案', '未绘制内容', '未打开选项', '不可显示', 'secret.identifier'):
        assert text not in visible
    assert len(calls) == 1
    bridge.refresh()
    assert '未绘制内容' in str(feedback_preview(capture_feedback_context(app))['widget_tree'])


def test_feedback_snapshot_tracks_modal_and_drops_stale_or_fallback_frames(app):
    bridge = app._native_ui
    bridge.show(Page(body=[node('text', text='背景内容')], overlay=[node('text', text='弹层内容')],
                     overlay_close='close', actions={'close': lambda: None}))
    visible = str(feedback_preview(capture_feedback_context(app))['widget_tree'])
    assert '弹层内容' in visible and '背景内容' not in visible
    app._page_token += 1
    assert bridge.feedback_frame() is None
    bridge.show(Page(body=[node('text', text='已离开')]))
    bridge.show(None)
    assert bridge.feedback_frame() is None
    assert capture_feedback_context(app)['widget_tree']['type'] == 'Label'
    bridge.show(Page(body=[]))
    bridge.invalidate()
    assert bridge.feedback_frame() is None


def test_feedback_captures_edit_flushed_just_before_navigation_without_changing_the_ui(app):
    bridge = app._native_ui
    bridge.show(Page(body=[node('row', children=[node('field', 'query', text='旧')])],
                     inputs={'query': app.events.append}))
    assert bridge.dispatch(bridge.display_token, 'query', 'edit', json.dumps({'text': '最新输入'}))
    report = feedback_preview(capture_feedback_context(app))
    assert '最新输入' in str(report['widget_tree'])
    assert app.host.page['body'][0]['children'][0]['text'] == '旧'
    app._page_token += 1
    bridge.show(Page(body=[node('field', 'query', text='下一页')]))
    assert '最新输入' not in str(feedback_preview(capture_feedback_context(app))['widget_tree'])
    assert app.events == ['最新输入']


@pytest.mark.parametrize('route', ['ai_service', 'material_reader', 'material_local'])
def test_private_feedback_never_keeps_or_previews_native_frame(app, route):
    app.page = route
    app._native_ui.show(Page(body=[node('text', text='私人页面内容')]))
    assert app._native_ui.feedback_frame() is None
    report = capture_feedback_context(app)
    assert report['widget_tree']['capture_omitted'] in {'sensitive_settings', 'personal_material'}
    assert '私人页面内容' not in str(report)


@pytest.mark.parametrize("state,enabled,expected", [
    ("correct", True, [True]), ("incorrect", True, [False]), ("incorrect", False, []),
    ("ungraded", True, []), ("assisted", True, []),
])
def test_one_verdict_per_attempt_and_no_interactive_replay(app, state, enabled, expected):
    bridge = app._native_ui
    bridge.verdict_touch = enabled
    app.host.verdictTouch = app.events.append
    app.page = "learning_question"

    def finish():
        app.page = "learning_feedback"
        app._page_token += 1
        bridge.show(lambda: Page(body=[], verdict=state, review_allowed=True, reference="なな"))

    group = node("grid", choiceBank=True, columns=1, children=[
        node("button", "a", text="しち", enabled=True), node("button", "b", text="なな", enabled=True)])
    bridge.show(Page(body=[], dock=[group], actions={"a": finish, "b": finish}))
    token = bridge.display_token
    assert not app.events
    assert bridge.dispatch(token, "a", "click", "")
    bridge.refresh()
    assert not bridge.dispatch(token, "b", "click", "")
    before = app.host.page["dock"]
    if state in {"correct", "incorrect"}:
        chosen, other = before[0]["children"]
        assert chosen["style"] == "review_" + state
        assert other["style"] == ("review_correct" if state == "incorrect" else "review")
        assert all(not item["enabled"] and "id" not in item for item in (chosen, other))
    else:
        assert not before
    retained = bridge.capture()
    bridge.show(retained.source, retained)
    assert app.host.page["dock"] == before
    assert app.events == expected


def test_auxiliary_navigation_and_keyboard_precedence(app):
    app.page = "word_detail"
    bridge = app._native_ui
    bridge.show(Page(body=[]))
    assert [t["text"] for t in app.host.page["tabs"] if t["selected"]] == ["学习库"]
    app.host.dismissEditor = lambda: True
    assert bridge.dispatch(bridge.display_token, "@back", "click", "")
    assert not app.events
    app.host.dismissEditor = lambda: False
    assert bridge.dispatch(bridge.display_token, "@back", "click", "")
    assert app.events == ["back"]


def test_guide_can_retry_and_auxiliary_click_does_not_replay_verdict(app):
    bridge = app._native_ui
    bridge.verdict_touch = True
    app.host.verdictTouch = app.events.append
    app.page = "learning_guide"
    attempt = []

    def page():
        bank = node("grid", choiceBank=True, columns=1, children=[node("button", "a", text="再试", enabled=True)])
        return Page(body=[], dock=[bank], actions={"a": lambda: attempt.append(1), "play": lambda: None},
                    verdict="incorrect" if attempt else "", verdict_id=str(len(attempt)), review_allowed=True)

    bridge.show(page)
    for control in ("a", "play", "a"):
        assert bridge.dispatch(bridge.display_token, control, "click", "")
        bridge.refresh()
        assert app.host.page["dock"][0]["children"][0]["enabled"]
    assert app.events == [False, False]


def test_interaction_preferences_are_device_local_and_start_off(app):
    bridge = app._native_ui
    assert not bridge.dual_choices and not bridge.verdict_touch
    writes = []
    app.host.writeInteraction = lambda key, value: writes.append((key, value))
    bridge.set_interaction("dual_choices", True)
    assert bridge.dual_choices and not bridge.verdict_touch
    bridge.set_interaction("verdict_touch", True)
    assert bridge.verdict_touch
    with pytest.raises(ValueError):
        bridge.set_interaction("anything_else", True)
    assert writes == [("dual_choices", True), ("verdict_touch", True)]


@pytest.mark.parametrize("allowed", [True, False])
def test_fixed_result_never_accumulates_reviews_or_expands_reduced_probes(app, allowed):
    bridge = app._native_ui
    app.page = "learning_question"
    result = Page(body=[], verdict="correct", review_allowed=allowed)

    def answer():
        app.page = "learning_feedback"
        app._page_token += 1
        bridge.show(result)

    group = node("grid", columns=1, choiceBank=True, children=[node("button", "a", text="答", enabled=True)])
    bridge.show(Page(body=[], dock=[group], actions={"a": answer}))
    assert bridge.dispatch(bridge.display_token, "a", "click", "")
    bridge.refresh()
    bridge.refresh()
    assert not result.dock
    assert len(app.host.page["dock"]) == int(allowed)


def test_restored_verdict_remains_readable_without_replaying_or_mutating_the_page(app):
    app.page = "learning_feedback"
    bridge = app._native_ui
    bridge.verdict_touch = True
    app.host.verdictTouch = app.events.append
    label = node("text", "status", style="result_correct", description="回答正确", live="polite")
    template = Page(body=[node("row", children=[label])], verdict="correct", verdict_id="status")
    bridge.show(template)
    assert app.host.page["body"][0]["children"][0]["live"] == "polite"
    app._draft_notice_label = Label("draft warning")
    bridge.refresh()
    retained = bridge.capture()
    bridge.show(retained.source, retained)
    notice, row = app.host.page["body"]
    assert notice["live"] == "polite"
    assert "live" not in row["children"][0]
    assert row["children"][0]["description"] == "回答正确"
    assert label["live"] == "polite"
    assert not app.events


def test_refreshing_a_spelling_guide_from_replay_does_not_count_as_a_new_attempt(app):
    app.page = "learning_guide"
    bridge = app._native_ui
    bridge.verdict_touch = True
    app.host.verdictTouch = app.events.append
    draws = []

    def page():
        draws.append(1)
        return Page(body=[node("button", "replay", repeatable=True)], verdict="incorrect",
                    verdict_id=str(len(draws)), actions={"replay": lambda: None, "submit": lambda: None})

    bridge.show(page)
    for control in ("replay", "submit", "replay"):
        assert bridge.dispatch(bridge.display_token, control, "click", "")
        bridge.refresh()
    assert app.events == [False]


@pytest.mark.parametrize("grade", ["correct", "incorrect"])
def test_navigation_during_mount_cannot_leak_the_previous_verdict(app, grade):
    bridge = app._native_ui
    bridge.verdict_touch = True
    app.host.verdictTouch = app.events.append
    app.page = "learning_question"
    render = app.host.render

    def mount(payload):
        render(payload)
        if app.page == "learning_feedback":
            app._page_token += 1
            app.page = "learning_question"
            bridge.show(Page(body=[node("text", text="next card")]))

    def submit():
        app._page_token += 1
        app.page = "learning_feedback"
        bridge.show(Page(body=[node("text", text="previous answer")], verdict=grade))

    app.host.render = mount
    bridge.show(Page(body=[], actions={"submit": submit}))
    assert bridge.dispatch(bridge.display_token, "submit", "click", "")
    assert app.events == []
    assert bridge.feedback_frame() == app.host.page
    assert bridge.feedback_frame()["body"][0]["text"] == "next card"
