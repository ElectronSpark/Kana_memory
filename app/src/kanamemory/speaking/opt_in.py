"""Volatile Android trial switch. No settings writes or permission requests."""
from __future__ import annotations

import weakref

from .detail import Experiment
from .entry import retire
from .microphone import Microphone, preflight
from .panel import close_active


class _PinnedAvailability:
    """Conservative per-word check when settings have no action-wide view.

    The two trial words have no catalogue dependencies. Changed dependencies,
    aliases or retirement require an ordinary host view and a new review.
    """
    def __init__(self, store):
        self.store = store

    def available(self, cid):
        from .. import content_pack
        from ..content_availability import AVAILABLE, Catalogue, content_availability
        from ..content_library_service import registry_for_availability
        from ..learning_content import get_learning_item
        from .catalogue import SELECTIONS

        try:
            if cid not in {pin.course_id for pin in SELECTIONS}:
                return False
            item = get_learning_item(cid)
            if not item or item["id"] != cid or item.get("depends_on"):
                return False
            registry = registry_for_availability(self.store)
            if registry is None:
                return True
            catalogue = Catalogue(ids=frozenset({cid}), effective=content_pack.effective_catalogue())
            if catalogue.replaced_by(cid)[0]:
                return False
            return content_availability(catalogue, registry, {"content_id": cid}) == AVAILABLE
        except Exception:
            return False


class _Access:
    """Watch only our package. Callbacks may arrive off the UI thread."""
    def __init__(self, app):
        self.app = app
        platform = app.platform
        java = platform._jclass
        self.context = java("org.beeware.android.MainActivity").singletonThis.getApplicationContext()
        self.package = self.context.getPackageName()
        self.uid = self.context.getApplicationInfo().uid
        self.ops = self.context.getSystemService("appops")
        self.op = java("android.app.AppOpsManager").OPSTR_RECORD_AUDIO
        self.listener = None
        self.revoked = False

    def watch(self):
        platform = self.app.platform
        interface = platform._jclass("android.app.AppOpsManager$OnOpChangedListener")
        owner = self

        class Listener(platform._dynamic_proxy(interface)):
            def onOpChanged(self, op, package):
                if op == owner.op and package in (None, owner.package):
                    owner.invalidate()

        self.listener = Listener()
        self.ops.startWatchingMode(self.op, self.package, self.listener)

    def invalidate(self):
        if not self.revoked:
            self.revoked = True
            try:
                self.app.loop.call_soon_threadsafe(self._retire)
            except RuntimeError:
                # A final binder notification may race with event loop shutdown.
                self.close()

    def _retire(self):
        if getattr(self.app, "_speaking_access", None) is self:
            disable(self.app, reason=Microphone.UNAVAILABLE)

    def valid(self):
        if self.revoked:
            return False
        try:
            grant = self.context.checkSelfPermission("android.permission.RECORD_AUDIO")
            mode = self.ops.checkOpNoThrow(self.op, self.uid, self.package)
            # PERMISSION_GRANTED and MODE_ALLOWED are both zero. Reject bools.
            if type(grant) is int and grant == 0 and type(mode) is int and mode == 0:
                return True
        except Exception:
            pass
        self.invalidate()
        return False

    def close(self):
        self.revoked = True
        listener, self.listener = self.listener, None
        if listener is not None:
            try:
                self.ops.stopWatchingMode(listener)
            except Exception:
                pass


def _refresh(app, state):
    control = getattr(app, "_speaking_controls", None)
    box = control() if control is not None else None
    if box is not None:
        box._show_speaking_state(state)


def disable(app, *, reason=Microphone.OFF):
    """UI thread, also before replacing a learner or its library."""
    access = getattr(app, "_speaking_access", None)
    app._speaking_experiment = app._speaking_access = None
    try:
        retire(app)
    finally:
        try:
            close_active(app)
        finally:
            if access is not None:
                access.close()
    _refresh(app, reason)
    return reason


def set_enabled(app, enabled, *, availability=None, withheld=(), enabled_kinds=None):
    """Explicit UI action only. Missing grants never enter the request flow."""
    if enabled is not True:
        return disable(app)
    if getattr(app, "_speaking_experiment", None) is not None:
        disable(app)
    state = preflight(app, enabled=True)
    if state is not Microphone.GRANTED:
        return disable(app, reason=state)
    try:
        learning = app.learning_store
        if availability is None:
            availability = _PinnedAvailability(learning.store)
        access = app._speaking_access = _Access(app)
        access.watch()
        if not access.valid():
            return disable(app, reason=Microphone.UNAVAILABLE)
        app._speaking_experiment = Experiment(
            learning=learning, availability=availability, enabled=True, recording_available=True,
            withheld=tuple(withheld), enabled_kinds=None if enabled_kinds is None else tuple(enabled_kinds),
            access=access)
    except Exception:
        return disable(app, reason=Microphone.UNKNOWN)
    _refresh(app, Microphone.GRANTED)
    return Microphone.GRANTED


_MESSAGES = {
    Microphone.OFF: "默认关闭。仅本次运行有效，不计分。开启试用不会开始录音。",
    Microphone.UNDECLARED: "此版本未声明录音权限，试用不可用。",
    Microphone.ABSENT: "本机没有可用的麦克风功能。",
    Microphone.UNAVAILABLE: "麦克风访问已变化或不可用。试用已关闭。",
    Microphone.UNKNOWN: "无法确认麦克风访问状态，试用已关闭。",
    Microphone.REQUEST: "麦克风未授权，试用不可用。此开关不会申请权限。",
    Microphone.GRANTED: "已开启。重新打开已学的「切手」或「水」词课，点录音才会采集。"
                        "仅本机回听自评，关闭即清除。",
}


def retire_context(app):
    """Invalidate even retained, currently off switches before replacing study inputs."""
    if (getattr(app, "_speaking_controls", None) is None
            and getattr(app, "_speaking_access", None) is None):
        return
    app._speaking_context = object()
    disable(app)


def _live_state(app):
    """Recheck an existing grant only. Never grant from a saved widget."""
    access = getattr(app, "_speaking_access", None)
    if access is None:
        return Microphone.OFF
    config = getattr(app, "_speaking_experiment", None)
    if (config is None or config.access is not access or config.learning is not getattr(app, "learning_store", None)
            or not access.valid()):
        return disable(app, reason=Microphone.UNAVAILABLE)
    return Microphone.GRANTED


def restore_settings_controls(app):
    if app.page == "settings" and getattr(app, "_speaking_controls", None) is not None:
        state = _live_state(app)
        if state is not Microphone.UNAVAILABLE:
            _refresh(app, state)


def trial_controls(app, ui):
    """The host must opt in explicitly. Normal builds do not ship the trial."""
    if getattr(app, "_speaking_trial_enabled", None) is not True:
        return ()
    return settings_controls(app, ui)


def settings_controls(app, ui):
    """Optional settings fragment. Only an active trial needs an Android recheck."""
    if app.platform.name != "android":
        return ()
    status = ui.label("", size=14)
    binding = getattr(app, "_settings_page", None)
    context = getattr(app, "_speaking_context", None)
    updating = False
    retry = None
    painting = False

    def expired():
        return context is not getattr(app, "_speaking_context", None)

    def changed(widget, **kwargs):
        owner = getattr(app, "_speaking_controls", None)
        if (updating or app.page != "settings" or owner is None or owner() is not box
                or getattr(app, "_settings_page", None) is not binding or widget is not control):
            return
        if expired():
            restore_settings_controls(app)
            return
        access = getattr(app, "_speaking_access", None)
        if widget.value is True and access is not None:
            restore_settings_controls(app)
            return
        set_enabled(app, widget.value is True)

    def defer_closed_frame(native):
        """One UI-loop retry for a failed enqueue. Never replay a switch action."""
        nonlocal retry
        page = app._page_token
        display, source = native.display_token, native.source
        # retire_context may have just invalidated this box. Its disabled state
        # still needs publishing, but not into a subsequent account or library.
        epoch = getattr(app, "_speaking_context", None)
        learning, store, loop = app.learning_store, app.store, app.loop

        def current():
            owner = getattr(app, "_speaking_controls", None)
            return (app.page == "settings" and app._page_token == page
                    and app._native_ui is native and app.loop is loop
                    and source is not None and native.source is source and native.is_current(display)
                    and native.pending_refresh is None
                    and binding is not None and app._settings_page is binding
                    and owner is not None and owner() is box and not control.value
                    and getattr(app, "_speaking_context", None) is epoch
                    and app.learning_store is learning and app.store is store
                    and getattr(app, "_speaking_access", None) is None
                    and getattr(app, "_speaking_experiment", None) is None)

        def finish_closed_frame(error):
            """Both enqueue paths are exhausted. Project live UI state at most once."""
            nonlocal painting
            from ..diagnostic_events import record_error
            record_error("platform_native_ui", "refresh", error)
            try:
                if retry is not None or painting or native.dispatching or not current():
                    return
                painting = True
                try:
                    native.refresh()
                finally:
                    painting = False
            except Exception as failure:
                record_error("platform_native_ui", "refresh", failure)

        def once():
            nonlocal retry
            if retry is not handle:
                return
            retry = None
            try:
                if current():
                    native.request_refresh()
            except Exception as error:
                finish_closed_frame(error)

        if current():
            try:
                handle = loop.call_later(0.15, once)
            except Exception as error:
                finish_closed_frame(error)
            else:
                retry = handle

    def show(state):
        nonlocal updating, retry
        previous, retry = retry, None
        if previous is not None:
            try:
                previous.cancel()
            except Exception as error:
                from ..diagnostic_events import record_error
                record_error("platform_native_ui", "refresh", error)
        updating = True
        try:
            active = state is Microphone.GRANTED
            if control.value is not active:
                control.value = active
            if expired():
                control.enabled = False
                status.text = "此页的开口练习开关已停用。请重新打开设置。"
            else:
                status.text = _MESSAGES[state]
        finally:
            updating = False
        native = getattr(app, "_native_ui", None)
        if app.page == "settings" and native is not None and not painting:
            try:
                native.request_refresh()
            except Exception as error:
                # A missing display must not interrupt registry publication or cleanup.
                from ..diagnostic_events import record_error
                record_error("platform_native_ui", "refresh", error)
                if not active:
                    try:
                        defer_closed_frame(native)
                    except Exception as failure:
                        record_error("platform_native_ui", "refresh", failure)

    state = _live_state(app)
    active = state is Microphone.GRANTED
    control = ui.switch("开口练习（本次试用）", value=active)
    box = ui.col(control, status)
    box._show_speaking_state = show
    app._speaking_controls = weakref.ref(box)
    status.text = _MESSAGES[state]
    control.on_change = changed
    return (box,)
