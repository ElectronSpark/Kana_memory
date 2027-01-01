"""Shell runtime coordinator for debounced horizontal swipe navigation across browse pages.

No Toga or ui_components imports: keeps swipe state outside UI pages and app.py state ceilings.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .swipe_navigation import SWIPE_COOLDOWN_SECONDS, SwipeNavigator


def _navigator(app: Any) -> SwipeNavigator:
    nav = getattr(app, "_swipe_navigator", None)
    if nav is None:
        nav = SwipeNavigator(cooldown_seconds=SWIPE_COOLDOWN_SECONDS)
        app._swipe_navigator = nav
    return nav


def _active_container(app: Any) -> Any:
    slot = getattr(app, "content_slot", None)
    children = getattr(slot, "children", None)
    if not isinstance(children, (list, tuple)) or not children:
        return None
    return children[0]


def _active_step(app: Any) -> Callable[[int], bool] | None:
    from .backup_activity import is_busy

    if is_busy(app):
        return None
    container = _active_container(app)
    if container is None:
        return None
    step = getattr(container, "_swipe_step", None)
    return step if callable(step) else None


def register(app: Any) -> None:
    """Register the app-level swipe listener once during startup when the platform supports it."""
    platform = getattr(app, "platform", None)
    reg = getattr(platform, "register_swipe_handler", None)
    if not callable(reg):
        return
    target = getattr(app, "content_slot", None)
    reg(lambda direction: handle_swipe(app, direction), target=target)
    sync(app)


def sync(app: Any, *, answer_card=None) -> None:
    """Sync the mounted card and opt in to swipes only on pages with a browse step."""
    platform = getattr(app, "platform", None)
    card = getattr(platform, "set_answer_card", None)
    if callable(card):
        card(answer_card)
    sync_target(app)


def sync_target(app: Any) -> None:
    """Point the same window gesture detector at the currently visible body."""
    platform = getattr(app, "platform", None)
    enabled = _active_step(app) is not None
    set_target = getattr(platform, "set_swipe_target", None)
    if callable(set_target):
        bridge = getattr(app, "_native_ui", None)
        if bridge is not None and bridge.is_current(bridge.display_token):
            target = bridge.host.swipeTarget()
            enabled = enabled and target is not None
        else:
            target = getattr(app, "content_slot", None)
        set_target(target)
    setter = getattr(platform, "set_swipe_enabled", None)
    if callable(setter):
        setter(enabled)


def bind(app: Any, on_step: Callable[[int], bool] | None) -> None:
    """Attach (or clear) the horizontal swipe step handler on the currently mounted page container."""
    container = _active_container(app)
    if container is not None:
        container._swipe_step = on_step if callable(on_step) else None
    sync(app)


def sync_inplace_view_key(app: Any, method_name: str, identity: Any) -> None:
    """Keep app._view_key aligned after an in-place swipe/prev/next render without pushing back_stack."""
    if not getattr(app, "_navigating", False) and hasattr(app, "_view_key"):
        app._view_key = (method_name, identity)


def handle_swipe(app: Any, direction: int) -> bool:
    """Dispatch a horizontal swipe (-1 previous, +1 next) through the page-token & cooldown guard."""
    step = _active_step(app)
    if step is None:
        return False
    token = getattr(app, "_page_token", 0)
    return _navigator(app).trigger(
        int(direction),
        token=token,
        current_token=lambda: getattr(app, "_page_token", 0),
        on_step=step,
    )
