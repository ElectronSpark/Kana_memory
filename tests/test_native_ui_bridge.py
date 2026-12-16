import asyncio
import json

import pytest

from kanamemory.native_ui import NativeUI, Page, node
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
    bridge.show(Page(body=[], actions={'report.cancel': lambda: app.events.append('cancel')},
                     backdrop=retained, backdrop_close='report.cancel'))
    report_token = app.host.page['token']
    assert app.host.backdrop == (None, retained.frame, 'report.cancel')
    assert not bridge.dispatch(token, 'answer', 'click', '')
    assert not bridge.dispatch(report_token, 'answer', 'click', '')
    assert bridge.dispatch(report_token, 'report.cancel', 'click', '')
    app._page_token += 1
    bridge.show(retained.source, retained=retained)
    assert app.host.restored is retained.frame
    assert bridge.dispatch(app.host.page['token'], 'answer', 'click', '')
    assert app.events == ['cancel', 'answer']
