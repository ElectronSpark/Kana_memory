"""Optional Android word-detail experiment. No production configuration is installed."""
from __future__ import annotations

from dataclasses import dataclass

from .catalogue import SELECTIONS
from .entry import attach
from .projection import project
from .session import Stage


@dataclass(frozen=True, kw_only=True)
class Experiment:
    """Process-local, scoped to a validated action view. Retire before replacing."""
    learning: object
    availability: object
    enabled: bool = False
    recording_available: bool = False
    enabled_kinds: tuple[str, ...] | None = None
    withheld: tuple[str, ...] = ()
    reference_for: object = None
    # Native Supplier<JapaneseDecoder.PcmSession> from reviewed local code only.
    japanese_pcm_factory: object = None
    access: object = None


def _compat():
    # NativeUI.show renders a snapshot of a form. Only the compatibility tree
    # hosts live controls, window focus events and native recording ownership.
    return None


def _protect_button(app, scroll, button, press):
    # Android resolves interface.on_press() even for a click posted just
    # before detachment. Toga's existing handler already supplies the widget.
    previous = getattr(button, "_speaking_press", None)
    if previous is not None and press is previous[0]:
        press = previous[1]

    def dispatch(widget, *args, **kwargs):
        if (button.on_press is not installed or app.page != "learning_detail"
                or app._page_scroll is not scroll or len(app.content_slot.children) != 1
                or app.content_slot.children[0] is not scroll):
            return
        host = getattr(getattr(app, "_speaking_entry", None), "host", None)
        if getattr(host, "lesson", None) is not None:
            return
        view = button._impl.native
        if (view.isAttachedToWindow() is True and view.isShown() is True
                and view.hasWindowFocus() is True):
            return press(*args, **kwargs)

    button.on_press = dispatch
    installed = button.on_press
    button._speaking_press = installed, press


def show_if_supported(app, ui, item, title, children, config):
    """Return False to keep the existing renderer untouched."""
    if (not isinstance(config, Experiment) or config.enabled is not True
            or getattr(app, "_speaking_experiment", None) is not config
            or config.learning is not app.learning_store or config.availability is None
            or app.platform.name != "android" or ui.current_platform != "android"
            or item.get("personal_revision") or item.get("ai_generated")
            or item.get("id") in config.withheld):
        return False
    from ..material_review import item_fingerprint
    if not any(p.course_id == item.get("id") and p.fingerprint == item_fingerprint(item)
               for p in SELECTIONS):
        return False
    if config.access is not None and config.access.valid() is not True:
        return False
    # A deferred placeholder must stay mounted until the lesson fills it.
    for child in children:
        fragment = getattr(child, "_feedback_fragment", None)
        if isinstance(fragment, dict) and fragment.get("kind") == "example_pending":
            return False
    evidence = project(config.learning, availability=config.availability,
                       enabled_kinds=config.enabled_kinds, withheld=config.withheld)
    if evidence["taught"].get(item["id"]) != item["revision"]:
        return False
    token = app._page_token
    body = app.screen("learning_detail", title, *children, native=_compat)
    if body is not None and app._page_token != token:
        # page_view assigns the new key only after the decorated builder returns.
        page = _Page(app, ui, body, config)
        app.loop.call_soon(page.bind, item)
    return True


class _Page:
    def __init__(self, app, ui, body, config):
        self.app, self.ui, self.body, self.config = app, ui, body, config
        self.token, self.scroll = app._page_token, app._page_scroll
        self.serial = app._audio_serial
        self.slot = self.observer = self.listener = None
        self.lesson = None

    def current(self):
        app = self.app
        native = getattr(app, "_native_ui", None)
        return (getattr(app, "_speaking_experiment", None) is self.config
                and self.config.learning is app.learning_store
                and (self.config.access is None or self.config.access.valid() is True)
                and app.page == "learning_detail" and app._page_token == self.token
                and app._page_scroll is self.scroll and self.scroll is not None
                and self.scroll.content is self.body and len(app.content_slot.children) == 1
                and app.content_slot.children[0] is self.scroll
                and (native is None or (native.source is _compat and not native.display_token)))

    def bind(self, item):
        if not self.current():
            return
        cfg = self.config
        decoder = None
        if cfg.recording_available is True and cfg.japanese_pcm_factory is not None:
            try:
                java = self.app.platform._jclass
                activity = java("org.beeware.android.MainActivity").singletonThis
                decoder = java("org.example.kanamemory.AndroidJapanese").adapt(
                    activity, cfg.japanese_pcm_factory)
            except Exception:
                # A missing SDK bridge must not disable local replay.
                decoder = None
        self.slot = self.ui.col()
        handle = attach(self.app, self.ui, self.slot, item, host=self, enabled=True,
                        availability=cfg.availability, enabled_kinds=cfg.enabled_kinds,
                        withheld=cfg.withheld, recording_available=cfg.recording_available,
                        reference_for=cfg.reference_for, decoder=decoder)
        if handle is not None:
            self._protect(self.body.children)
            self.body.insert(0, self.slot)

    def _protect(self, children):
        # The same Android button builder serves both speaker icons and
        # ordinary lesson actions (including audio controls built on demand).
        pending = list(children)
        while pending:
            widget = pending.pop()
            press = getattr(widget, "on_press", None)
            if callable(press) and isinstance(getattr(widget, "_native_answer", None), dict):
                _protect_button(self.app, self.scroll, widget, press)
            pending.extend(getattr(widget, "children", ()))

    def begin(self, handle):
        app, platform = self.app, self.app.platform
        serial, self.serial = self.serial, app._audio_serial
        if (serial != self.serial or getattr(platform, "_current_utterance", None) is not None
                or getattr(platform, "_recording", None) is not None
                or getattr(platform, "last_audio_status", None) in ("queued", "playing")
                or not self.body.children or self.body.children[0] is not self.slot):
            return False
        view = self.slot._impl.native
        try:
            if (view.isAttachedToWindow() is not True or view.isShown() is not True
                    or view.hasWindowFocus() is not True):
                return False
            iface = platform._jclass("android.view.ViewTreeObserver$OnWindowFocusChangeListener")
            generation = handle.generation

            class Focus(platform._dynamic_proxy(iface)):
                def onWindowFocusChanged(self, focused):
                    if focused is True or generation != handle.generation or handle.closed:
                        return
                    panel = getattr(app, "_speaking_panel", None)
                    if panel is not None and panel.session.view.stage is Stage.PERMISSION:
                        # The OS permission prompt owns focus. Its result never starts capture.
                        return
                    handle.close()

            self.observer, self.listener = view.getViewTreeObserver(), Focus()
            self.observer.addOnWindowFocusChangeListener(self.listener)
        except Exception:
            return False
        # Invalidate pending lesson starts which have not yet reached the
        # platform. Never stop active output or queue it to resume afterwards.
        app._audio_serial += 1
        self.lesson = tuple(self.body.children[1:])
        self._protect(self.lesson)
        self.ui.sync_children(self.body, [self.slot])
        return True

    def restore(self, *, closing):
        observer, listener = self.observer, self.listener
        self.observer = self.listener = None
        if observer is not None:
            try:
                if observer.isAlive():
                    observer.removeOnWindowFocusChangeListener(listener)
            except Exception:
                pass
        if self.lesson is not None:
            lesson, self.lesson = self.lesson, None
            self._protect(lesson)
            self.ui.sync_children(self.body, lesson if closing else (self.slot, *lesson))
            self.serial = self.app._audio_serial
        elif closing and self.slot in self.body.children:
            self.body.remove(self.slot)
