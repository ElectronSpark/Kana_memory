"""Mechanical restoration only; callers own navigation and learning policy.

Never score, checkpoint, change lanes, compensate timers or reveal answers here.
Content/diagnostic refresh must be decided before mounting retained widgets.
"""
from .navigation import PageState
from .personal_content_notes_ui import reset_cached_notes


def restore_bindings(app, bindings: dict) -> None:
    """Rebind retained widgets without recreating their input or stroke state."""
    for name, value in bindings.items():
        setattr(app, name, value)


def restore_header(app, previous: PageState) -> None:
    """Restore retained header subtitle state before updating chrome."""
    label = getattr(app, "subtitle_label", None)
    if label is not None and previous.subtitle is not None:
        label.text = previous.subtitle
        label._explicit = bool(previous.explicit_subtitle)


def mount_retained_content(app, previous: PageState) -> None:
    app.content_slot.clear()
    reset_cached_notes(previous.content)
    app.content_slot.add(previous.content)


def rebuild_return(app, previous: PageState, render) -> None:
    """Refresh a returned page in place, keeping its history key and scroll."""
    navigating = app._navigating
    app._navigating = True
    try:
        render()
    finally:
        app._navigating = navigating
    app._view_key = previous.key
    app._sync_back_handler()
    scroll, token = getattr(app, "_page_scroll", None), app._page_token
    if scroll:
        def restore_position():
            if app._page_token == token:
                scroll.position = previous.position
        app.loop.call_soon(restore_position)


def schedule_scroll_restore(app, previous: PageState, *, only_if_changed: bool) -> None:
    """Wait for layout; a newer page invalidates this callback."""
    bridge = getattr(app, '_native_ui', None)
    if bridge is not None and bridge.page_token != app._page_token:
        retained = previous.native_state
        bridge.show(retained.source if retained is not None else None, retained=retained)
    if previous.scroll:
        token = app._page_token
        def restore_position():
            if token == app._page_token and (not only_if_changed
                    or tuple(previous.scroll.position) != previous.position):
                previous.scroll.position = previous.position
        app.loop.call_soon(restore_position)
