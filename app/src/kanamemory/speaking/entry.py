"""Opt-in word-detail slot. Install after navigation commits the page key.

Retire before navigation, replacing content/settings, or starting other audio.
Returning to a cached detail page requires a fresh attachment and user action.
"""
from __future__ import annotations

from ..learning_runtime import detail_item
from .catalogue import SELECTIONS
from .projection import VisibleExample, project
from .trial import Trial


def _visible_text(app, root, label):
    """Accept only an unclipped plain sentence under this exact Android page."""
    view = label._impl.native
    ancestor = root._impl.native
    node = view
    for _ in range(64):
        if node is None or node.getAlpha() != 1:
            return None
        if node == ancestor:
            break
        node = node.getParent()
    else:
        return None
    bounds = app.platform._jclass("android.graphics.Rect")()
    if (view.isAttachedToWindow() is not True or view.isShown() is not True
            or view.hasWindowFocus() is not True or view.getGlobalVisibleRect(bounds) is not True
            or bounds.width() <= 0 or bounds.height() <= 0
            or (bounds.width(), bounds.height()) != (view.getWidth(), view.getHeight())):
        return None
    layout = view.getLayout()
    text = str(view.getText())
    if (layout is None or str(layout.getText()) != text or layout.getLineCount() <= 0
            or view.getScrollX() != 0 or view.getScrollY() != 0
            or layout.getHeight() + view.getTotalPaddingTop() + view.getTotalPaddingBottom()
            > view.getHeight()):
        return None
    width = view.getWidth() - view.getTotalPaddingLeft() - view.getTotalPaddingRight()
    for i in range(layout.getLineCount()):
        if (layout.getEllipsisCount(i) or layout.getLineLeft(i) < 0
                or layout.getLineRight(i) > width):
            return None
    return text


def retire(app):
    """Synchronous hook, including hardware Back, swipes and disabling practice."""
    entry = getattr(app, "_speaking_entry", None)
    if entry is not None:
        entry.close()


def attach(app, ui, slot, item, *, enabled=False, recording_available=False,
           availability=None, withheld=(), enabled_kinds=None,
           example_label=None, example_allowed=None, reference_for=None, decoder=None, host=None):
    """Bind an exclusive empty slot on a committed, non-answer learning_detail.

    Use the action's AvailabilityView and the actual displayed Japanese label.
    example_allowed(course_id, example_id) is an independent host policy check.
    Missing example inputs allow only word modes. No reading of page history.
    """
    if enabled is not True:
        retire(app)
        return None
    if (getattr(app, "page", None) != "learning_detail" or not isinstance(item, dict)
            or detail_item(app) is not item or getattr(app, "_page_token", None) is None
            or getattr(app, "_view_key", None) != ("show_learning_detail", item.get("id"))
            or not getattr(getattr(app, "content_slot", None), "children", None)):
        return None
    retire(app)
    pin = next((p for p in SELECTIONS if p.course_id == item.get("id")), None)
    if pin is None or item.get("personal_revision") or item.get("ai_generated"):
        return None
    from ..material_review import item_fingerprint
    course = f"word:{item.get('reading_source_id')}:{item.get('reading')}:{item.get('sense_id')}"
    if course != pin.course_id or item_fingerprint(item) != pin.fingerprint:
        return None
    entry = _Entry(app, ui, slot, item, pin, example_label, example_allowed,
                   dict(availability=availability, withheld=withheld, enabled_kinds=enabled_kinds),
                   dict(recording_available=recording_available, reference_for=reference_for,
                        decoder=decoder), host)
    app._speaking_entry = entry
    entry.offer()
    return entry


class _Entry:
    def __init__(self, app, ui, slot, item, pin, label, allowed, evidence, audio, host):
        self.host = host
        self.app, self.ui, self.slot = app, ui, slot
        self.item, self.pin = item, pin
        self.identity = self._identity()
        self.learning = app.learning_store
        self.token, self.root = app._page_token, app.content_slot.children[0]
        self.label, self.allowed = label, allowed
        self.evidence, self.audio = evidence, audio
        self.trial = None
        self.generation = 0
        self.closed = False

    def _identity(self):
        return tuple(self.item.get(key) for key in (
            "id", "revision", "sense_id", "introduction_id", "reading_source_id",
            "reading", "personal_revision", "ai_generated"))

    def current(self):
        app = self.app
        return (not self.closed and app._speaking_entry is self
                and app.page == "learning_detail" and app._page_token == self.token
                and app._view_key == ("show_learning_detail", self.pin.course_id)
                and detail_item(app) is self.item and self._identity() == self.identity
                and app.learning_store is self.learning and len(app.content_slot.children) == 1
                and app.content_slot.children[0] is self.root
                and (self.host is None or self.host.current()))

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.app._speaking_entry is self:
            self.app._speaking_entry = None
        if self.trial is not None:
            self.trial.close()
            self.trial = None
        self.slot.clear()
        if self.host is not None:
            self.host.restore(closing=True)
            self.host = None
        self.label = self.allowed = self.audio = self.evidence = None

    def _visible(self):
        if self.label is None or self.allowed is None:
            return None
        try:
            if self.allowed(self.pin.course_id, self.pin.example_id) is not True:
                return None
            text = _visible_text(self.app, self.root, self.label)
            if text and self.current():
                return VisibleExample(self.root, self.item, text, visible=True)
        except Exception:
            # A deferred, detached or unsupported renderer cannot establish visibility.
            return None
        return None

    def offer(self, hint=None):
        if not self.current():
            self.close()
            return
        self.trial = None
        if self.host is not None:
            self.host.restore(closing=False)
        self.generation += 1
        generation = self.generation

        def start(widget):
            if generation != self.generation or self.closed:
                return
            if not self.current():
                self.close()
                return
            self.generation += 1
            visible = self._visible()
            if not self.current():
                return
            args = project(self.learning, owner=self.root, visible=visible, **self.evidence)
            if self.host is not None and not self.host.begin(self):
                self.offer("请等其他声音结束，回到当前页面后再试。")
                return
            self.trial = Trial(self.app, self.ui, course_id=self.pin.course_id,
                               current=self.current, leave=self.offer, **args, **self.audio)
            self.slot.clear()
            self.slot.add(self.trial.widget)
            self.trial.start()

        self.slot.clear()
        self.slot.add(self.ui.label(hint or "开口练习 · 自愿参加，不计分。点录音才使用麦克风。", size=15),
                      self.ui.button("开启练习", start))
