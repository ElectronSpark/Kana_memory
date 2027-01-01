"""State and action boundary for the Android renderer.

Only registered callbacks are reachable from Kotlin. Page sources may use the
same presentation models and handlers as the corresponding desktop screen.
"""
from asyncio import isfuture
from dataclasses import dataclass, field, replace
from inspect import isawaitable
import json
import weakref

from .answer_transition import AnswerTransition
from .diagnostic_events import record_error
from .swipe_runtime import sync_target as sync_swipe_target


from .interaction_policy import ROOT_TABS, root_tab


def node(kind, id=None, **props):
    result = {'kind': kind, **props}
    if id is not None:
        result['id'] = id
    return result


@dataclass
class Page:
    body: list
    actions: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    dock: list = field(default_factory=list)
    key: object = None
    guard_ms: int = 0
    layout: str = ''
    edits: dict = field(default_factory=dict)
    card: str = ''
    overlay: list = field(default_factory=list)
    overlay_close: str = ''
    images: dict = field(default_factory=dict)
    backdrop: object = None
    backdrop_close: str = ''
    restore_root_scroll: bool = True
    exclusive: bool = False
    verdict: str = ""
    verdict_id: str = ""
    review_allowed: bool = False
    reference: str = ""


@dataclass
class RetainedPage:
    source: object
    key: object
    frame: object
    review: object = None


class NativeUI:
    def __init__(self, app, host):
        self.app = weakref.proxy(app)
        self.host = host
        self.transition = AnswerTransition()
        self.dual_choices = False
        self.verdict_touch = False
        self.sequence = 0
        self.page_token = None
        self.display_token = ''
        self.source = None
        self.key = None
        self.actions = {}
        self.inputs = {}
        self.edits = {}
        self.images = {}
        self.pending_refresh = None
        self.dispatching = False
        self.overlay_close = ''
        self._feedback_display = None
        self._feedback_edits = {}

    def set_interaction(self, name, value):
        if name not in {"dual_choices", "verdict_touch"}:
            raise ValueError("Unknown interaction preference")
        self.host.writeInteraction(name, bool(value))
        setattr(self, name, bool(value))

    def is_current(self, token):
        return bool(token and token == self.display_token and self.app._page_token == self.page_token)

    def feedback_frame(self):
        """Read the mounted frame without rerunning a page builder or retaining its widgets."""
        if self._feedback_display and self.is_current(self.display_token):
            frame = json.loads(self._feedback_display)
            if frame['token'] == self.display_token and frame['route'] == self.app.page:
                # The click opening Feedback flushes the focused editor before
                # the queued render. Include those edits in this copy only.
                if self._feedback_edits:
                    pending = frame['body'] + frame['dock'] + frame['overlay']
                    while pending:
                        part = pending.pop()
                        if (part.get('kind') == 'field' and part.get('id') in self._feedback_edits
                                and not part.get('password') and not part.get('sensitive')):
                            part['text'] = self._feedback_edits[part['id']]
                        pending.extend(part.get('children', ()))
                        pending.extend(part.get('header', ()))
                return frame
        return None

    def _cancel_refresh(self):
        if self.pending_refresh is not None:
            self.pending_refresh.cancel()
            self.pending_refresh = None

    def show(self, source, retained=None):
        self._cancel_refresh()
        self._feedback_display = None
        self._feedback_edits.clear()
        self.source = source
        self.page_token = self.app._page_token
        self.display_token = ''
        self.key = None
        self._render(retained)

    def _render(self, retained=None):
        app = self.app
        try:
            page = self.source() if callable(self.source) else self.source
            if page is None:
                self._compat()
                return
            if not isinstance(page, Page):
                raise TypeError('Native page source must yield a Page')
            for callbacks in (page.actions, page.inputs, page.edits):
                if any(not isinstance(key, str) or not key or key.startswith('@') or not callable(callback)
                       for key, callback in callbacks.items()):
                    raise ValueError('Invalid native control id or callback')
            if not self.display_token or self.key != page.key:
                self.sequence += 1
                self.display_token = str(self.sequence)
                self.key = page.key
            if retained is not None and retained.key != page.key:
                retained = None
            self.actions = dict(page.actions)
            self.inputs = dict(page.inputs)
            self.edits = dict(page.edits)
            self.images = dict(page.images)
            if page.backdrop is not None and page.backdrop_close not in page.actions:
                raise ValueError('Native backdrop requires a registered close action')
            if page.overlay and page.overlay_close not in page.actions:
                raise ValueError('Native overlay requires a registered close action')
            self.overlay_close = page.overlay_close if page.overlay else ''
            self.actions['@back'] = self.actions[self.overlay_close] if self.overlay_close else app.go_back
            feedback_editor = app.page == 'report_editor'
            if not feedback_editor and not page.exclusive:
                self.actions['@feedback'] = app.begin_page_feedback
            nav_visible = not feedback_editor and not page.exclusive and app.navigation in app.root.children
            tabs = []
            if nav_visible:
                active_tab = root_tab(app.page)
                for route, text, callback in ROOT_TABS:
                    control = '@tab.' + route
                    self.actions[control] = getattr(app, callback)
                    tabs.append({'id': control, 'text': text, 'selected': active_tab == route})
            banner = getattr(app, '_draft_notice_label', None)
            warning = getattr(banner, 'text', '')
            if page.verdict:
                # A fixed Page may be rendered repeatedly. Keep the original dock untouched.
                page = replace(page)
            if retained is not None:
                self.transition.restore(self.display_token, retained.review)
            restored_verdict = retained is not None
            if not restored_verdict and page.verdict and app.page == "diagnostic_feedback":
                from .retention_runtime import restoring_diagnostic_result
                restored_verdict = restoring_diagnostic_result(app)
            signal = self.transition.project(app.page, self.display_token, page, restored=restored_verdict)
            body = [node('text', text=str(warning), key='draft_notice', style='muted', live='polite'),
                    *page.body] if warning else page.body
            display = json.dumps({
                'route': app.page, 'token': self.display_token,
                'title': '页面反馈' if feedback_editor else str(app.title_label.text),
                'subtitle': str(app.subtitle_label.text) if app.subtitle_label in app.header_title_box.children else '',
                'back': not feedback_editor and not page.exclusive and app.header_back_button in app.header_back_slot.children,
                'header_cancel': 'feedback.cancel' if feedback_editor else '',
                'tabs': tabs, 'body': body, 'dock': page.dock, 'layout': page.layout, 'card': page.card or '',
                'actions': list(self.actions), 'inputs': list(set(self.inputs) | set(self.edits)),
                'guard_ms': max(0, min(int(page.guard_ms), 250)),
                'overlay': page.overlay, 'overlay_close': self.overlay_close,
                'restore_root_scroll': page.restore_root_scroll,
            }, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
            mounted_token = self.display_token
            if page.backdrop is not None and page.backdrop.frame is not None:
                self.host.renderWithBackdrop(display, retained.frame if retained is not None else None,
                                             page.backdrop.frame, page.backdrop_close)
            elif retained is None:
                self.host.render(display)
            else:
                self.host.restore(display, retained.frame)
            # A host callback can navigate while mounting. Never vibrate on
            # the next card or overwrite its feedback snapshot.
            if not self.is_current(mounted_token):
                return
            if signal and self.verdict_touch:
                try:
                    self.host.verdictTouch(signal == "correct")
                except Exception as error:
                    # An unavailable device effect must never replace the submitted page.
                    record_error('platform_native_ui', 'callback', error)
            from .feedback_context import PRIVATE_READER_PAGES
            private = page.layout == 'secure' or app.page == 'ai_service' or app.page in PRIVATE_READER_PAGES
            self._feedback_display = None if private else display
            self._feedback_edits.clear()
            sync_swipe_target(app)
        except Exception as error:
            record_error('platform_native_ui', 'refresh', error)
            self._compat()

    def _compat(self):
        self.transition.reset()
        mount = getattr(self.source, "mount_compat", None)
        if callable(mount):
            mount()
        self._feedback_display = None
        self._feedback_edits.clear()
        self.display_token = ''
        self.overlay_close = ''
        self.actions.clear()
        self.inputs.clear()
        self.edits.clear()
        self.images.clear()
        self.host.compat()
        sync_swipe_target(self.app)

    def refresh(self):
        if self.page_token == self.app._page_token and self.source is not None:
            self._render()

    def request_refresh(self):
        if self.pending_refresh is not None or self.source is None or self.page_token != self.app._page_token:
            return
        generation = self.page_token

        def apply():
            self.pending_refresh = None
            if generation == self.app._page_token:
                self.refresh()

        self.pending_refresh = self.app.loop.call_soon(apply)

    def capture(self):
        if self.is_current(self.display_token):
            return RetainedPage(self.source, self.key, self.host.capture(), self.transition.snapshot())
        return None

    def dismiss_overlay(self):
        return bool(self.overlay_close and self.dispatch(self.display_token, self.overlay_close, 'click', ''))

    def dispatch(self, token, control, event, payload):
        if not self.is_current(token) or self.dispatching:
            return False
        state = getattr(self.app, "_continue_state", None)
        if (getattr(state, "committed_page", None) == self.page_token and self.page_token is not None
                and control != "@back"):
            return False
        if event == 'click':
            if control == '@back' and getattr(self.host, 'dismissEditor', lambda: False)():
                return True
            callback = self.actions.get(control)
            args = ()
        elif event == 'edit':
            callback = self.edits.get(control) or self.inputs.get(control)
            if callback is None:
                return False
            edit = json.loads(payload)
            args = (edit if control in self.edits else edit['text'],)
        else:
            return False
        if callback is None:
            return False
        from .course_candidates import pending
        batch = pending(getattr(self.app, "store", None))
        if batch is not None:
            batch.yield_to_input()
        self.dispatching = True
        try:
            if event == 'click':
                self.transition.press(self.app.page, token, control)
            result = callback(*args)
            if isfuture(result):
                # Toga has already scheduled this handler. A second app task
                # waiting on it would block the handler's own backup check.
                result.add_done_callback(lambda done: self._future_done(done, token))
            elif isawaitable(result):
                self.app.loop.create_task(self._run(result, token))
        finally:
            self.dispatching = False
        if self.is_current(token):
            # The answer transition owns the next frame.
            if getattr(getattr(self.app, "_continue_state", None), "committed_page", None) == self.page_token:
                return True
            if event == 'edit' and self._feedback_display and isinstance(edit.get('text'), str):
                self._feedback_edits[control] = edit['text']
            # These settings are plain drafts. Android already shows the latest buffer,
            # which may be ahead of the last edit snapshot delivered to Python.
            # Rebinding it on every keystroke can replace the next burst with an old
            # prefix. Buttons flush edits first and still refresh the complete form.
            if (event == 'edit' and self.app.page == 'scheduler_settings'
                    and control.startswith('scheduler_settings.') and control not in self.edits):
                return True
            self.request_refresh()
        return True

    def _future_done(self, result, token):
        if result.cancelled():
            return
        try:
            result.result()
        except Exception as error:
            record_error('platform_native_ui', 'callback', error)
        if self.is_current(token):
            self.request_refresh()

    async def _run(self, result, token):
        if not self.is_current(token):
            if hasattr(result, 'close'):
                result.close()
            return
        try:
            await result
        except Exception as error:
            record_error('platform_native_ui', 'callback', error)
        if self.is_current(token):
            self.request_refresh()

    def close(self):
        self.host.close()
        self.invalidate()

    def invalidate(self):
        self.transition.reset()
        self._cancel_refresh()
        self._feedback_display = None
        self._feedback_edits.clear()
        self.source = None
        self.display_token = ''
        self.overlay_close = ''
        self.actions.clear()
        self.inputs.clear()
        self.edits.clear()
        self.images.clear()


def install(app):
    """Mount on BeeWare's running activity so platform services keep owning their lifecycle."""
    from java import dynamic_proxy, jclass

    try:
        app_ref = weakref.ref(app)
        host_class = jclass('org.example.kanamemory.KanaNativeHost')

        # Display tokens restart for every host. Keep the Python owner weak so
        # the native listener cannot keep a retired bridge and its host alive.
        bridge_ref = None
        closed = False

        def active_bridge(current):
            if closed or current is None or bridge_ref is None:
                return None
            owner = bridge_ref()
            return owner if getattr(current, '_native_ui', None) is owner else None

        class Events(dynamic_proxy(jclass('org.example.kanamemory.KanaNativeHost$Events'))):
            def onEvent(self, token, control, event, payload):
                current = app_ref()
                try:
                    bridge = active_bridge(current)
                    if bridge is None:
                        return False
                    return bridge.dispatch(str(token), str(control), str(event), str(payload))
                except Exception as error:
                    record_error('platform_native_ui', 'callback', error)
                    return False

            def onClosed(self):
                nonlocal closed
                if closed:
                    return
                closed = True
                bridge = bridge_ref() if bridge_ref is not None else None
                if bridge is not None:
                    bridge.invalidate()

            def onImage(self, token, control):
                current = app_ref()
                bridge = active_bridge(current)
                if bridge is not None and bridge.is_current(str(token)):
                    return bridge.images.get(str(control))
                return None

        activity = jclass('org.beeware.android.MainActivity').singletonThis
        # Toga reapplies each widget's visibility during layout. The window
        # wrapper owns all legacy widgets and stays stable on content changes.
        legacy_content = app.main_window._impl.container.native_content
        host = host_class(activity, legacy_content, Events())
        if closed:
            return
        bridge = NativeUI(app, host)
        bridge.dual_choices = bool(host.readInteraction("dual_choices"))
        if closed:
            return
        bridge.verdict_touch = bool(host.readInteraction("verdict_touch"))
        if closed:
            return
        bridge_ref = weakref.ref(bridge)
        app._native_ui = bridge
    except Exception as error:
        record_error('platform_native_ui', 'refresh', error)


def refresh(app):
    bridge = getattr(app, '_native_ui', None)
    if bridge is not None:
        bridge.refresh()


def flush_editor(app):
    bridge = getattr(app, '_native_ui', None)
    if bridge is not None:
        bridge.host.flushEditor()


def request_refresh(app):
    bridge = getattr(app, '_native_ui', None)
    if bridge is not None:
        bridge.request_refresh()


def is_current(app, token):
    bridge = getattr(app, '_native_ui', None)
    return bridge is not None and bridge.is_current(token)
