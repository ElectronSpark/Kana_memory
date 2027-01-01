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


def record_other_failure(app, failed: bool):
    """A successful flush with no prior notice must leave the page state alone."""
    if failed or getattr(app, "_draft_notices", None) is not None:
        notices(app).other_failed = failed


def bind_banner(app, label):
    """The banner belongs to the retained page, unlike the live pending targets."""
    app._draft_notice_label = label
