"""Pure debounced horizontal swipe navigation rules for read-only and detail browsing.

Pure rules: no Toga, platform, database, network, or app imports.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
import time

SWIPE_PREVIOUS = -1
SWIPE_NEXT = 1
SWIPE_COOLDOWN_SECONDS = 0.35


def adjacent_ids(sequence: Sequence[str], current_id: str) -> tuple[int, int, str | None, str | None]:
    """Return (0-based index, total, previous_id, next_id) for ``current_id`` in ``sequence``.

    Returns (-1, 0, None, None) when ``current_id`` is absent or the sequence has fewer than two items.
    """
    items = tuple(sequence)
    if len(items) < 2:
        return -1, len(items), None, None
    try:
        idx = items.index(current_id)
    except ValueError:
        return -1, len(items), None, None
    prev_id = items[idx - 1] if idx > 0 else None
    next_id = items[idx + 1] if idx + 1 < len(items) else None
    return idx, len(items), prev_id, next_id


class SwipeNavigator:
    """Cooldown + re-entrancy + page-token guard for horizontal prev/next swipes."""

    def __init__(
        self,
        *,
        cooldown_seconds: float = SWIPE_COOLDOWN_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be non-negative")
        self.cooldown_seconds = float(cooldown_seconds)
        self._clock = clock or time.monotonic
        self._last_trigger_at: float | None = None
        self._busy = False

    def reset(self) -> None:
        self._last_trigger_at = None
        self._busy = False

    def trigger(
        self,
        direction: int,
        *,
        token: int,
        current_token: Callable[[], int],
        on_step: Callable[[int], bool],
    ) -> bool:
        """Attempt one debounced swipe step (-1 previous, +1 next).

        Returns True iff navigation actually occurred. Boundary no-ops (on_step returning False)
        do not arm the cooldown so an immediate swipe in the opposite direction remains responsive.
        """
        if direction not in (SWIPE_PREVIOUS, SWIPE_NEXT):
            return False
        if self._busy:
            return False
        if current_token() != token:
            return False
        now = self._clock()
        if self._last_trigger_at is not None and (now - self._last_trigger_at) < self.cooldown_seconds:
            return False
        self._busy = True
        try:
            moved = bool(on_step(direction))
        finally:
            self._busy = False
        if moved:
            self._last_trigger_at = self._clock()
        return moved
