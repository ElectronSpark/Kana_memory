"""Optional learner descriptions of the preceding answer, separate from its grade."""

REPORTS = {
    "forgot": "完全忘了",
    "confused": "记混了",
    "typo": "只是打错了",
    "guessed": "猜对了",
    "unsure": "选对了但不确定",
}


def valid_report(value):
    return isinstance(value, str) and value in REPORTS


def check_report(value, *, source, role, event_id, ability, kind, selection_reason):
    if (not valid_report(value) or source != "course" or role != "exposure"
            or not event_id.startswith("reading-recheck:") or ability != "reading"
            or kind not in ("vocab_reading", "vocab_reading_choice")
            or selection_reason != "post_answer_reading_recheck"):
        raise ValueError("Invalid reading self-report")
