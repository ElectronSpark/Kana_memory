"""Volatile draft notices only. Never keep answer text, widgets of other pages or storage handles here."""
from dataclasses import dataclass, field


@dataclass
class DraftNotices:
    labels: dict[str, str] = field(default_factory=dict)
    other_failed: bool = False
    retry_courses_on_resume: bool = False


def notices(app) -> DraftNotices:
    state = getattr(app, "_draft_notices", None)
    if state is None:
        state = app._draft_notices = DraftNotices()
    return state


def bind_banner(app, label):
    """The banner belongs to the retained page, unlike the live pending targets."""
    app._draft_notice_label = label
