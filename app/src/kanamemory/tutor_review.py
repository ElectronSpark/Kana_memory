"""On-demand review of one answered item. Only a local confirmation affects ordering."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import app_clock

SETTING = "tutor_review_focus_v1"
ASK = "最近我在这道题上卡在哪里？"
WINDOW = timedelta(days=14)
DURATION = timedelta(days=3)


@dataclass(frozen=True)
class Review:
    target: str
    ability: str
    revision: str
    outcomes: tuple[str, ...]  # newest first

    @property
    def status(self):
        if self.outcomes[:2] == ("correct", "correct"):
            return "improving"
        return "repeat" if self.outcomes.count("incorrect") >= 2 else "uncertain"

    @property
    def key(self):
        return self.target, self.ability, self.revision


def summarize(rows):
    groups = {}
    for row in rows:
        key = row["target_id"], row["ability"], row["content_revision"]
        outcomes = groups.setdefault(key, [])
        if len(outcomes) < 5:
            outcomes.append(row["outcome"])
    return {key: Review(*key, tuple(values)) for key, values in groups.items()}


def current_review(store, question, *, now=None):
    from .learning_questions import KIND_ABILITIES
    now = now or app_clock.utc_now()
    target = question.get("target_id")
    ability = question.get("ability") or KIND_ABILITIES.get(question.get("kind"))
    if not target or not ability:
        return None
    rows = store.queries.review_observations(now - WINDOW, now, target=target, ability=ability)
    revision = str(question.get("revision") or (rows[0]["content_revision"] if rows else ""))
    key = target, ability, revision
    return summarize(rows).get(key, Review(*key, ()))


def active_focus(store, now):
    value = store.get_setting(SETTING, None)
    if not isinstance(value, dict):
        return None
    key = tuple(value.get(field) for field in ("target", "ability", "revision"))
    if not all(isinstance(v, str) and v for v in key):
        return None
    try:
        start = datetime.fromisoformat(value["start"])
        if start <= now < start + DURATION:
            return key
    except (ValueError, KeyError, TypeError, OverflowError):
        return None
    return None


def change_focus(store, review, *, cancel=False, now=None):
    """Recheck evidence on click. Never trust a model response or a stale screen."""
    now = now or app_clock.utc_now()
    if cancel:
        if active_focus(store, now) != review.key:
            return False
        store.set_setting(SETTING, None)
        return True
    fresh = current_review(store, dict(target_id=review.target, ability=review.ability,
                                       revision=review.revision), now=now)
    if fresh != review or fresh.status != "repeat":
        return False
    store.set_setting(SETTING, dict(target=review.target, ability=review.ability,
                                    revision=review.revision, start=now.isoformat()))
    return True


def review_offsets(store, now):
    """Bounded tie preference in seconds, only within an ordinary due-review group.

    Never move a draft, an urgent step, a new item, or a frozen round. Old
    overdue work wins over a weak item due many hours later. Updated evidence
    can retire the preference before its 72-hour expiry.
    """
    key = active_focus(store, now)
    if not key:
        return {}
    primary = current_review(store, dict(target_id=key[0], ability=key[1], revision=key[2]), now=now)
    if primary.status != "repeat":
        return {}
    recent = summarize(store.queries.review_observations(now - WINDOW, now))
    offsets = {(v.target, v.ability): 1800 for v in recent.values() if v.status == "repeat"}
    offsets[key[:2]] = 3600
    return offsets


def restrict_context(context, target_id):
    """A current-question consultation needs no unrelated practice queue."""
    context["review_only"] = True
    context["recent"] = [r for r in context.get("recent", []) if r.get("target_id") == target_id]
    context["scope"] = {**context["scope"], "targets": [], "background": []}
    context["candidates"] = []
    context["enabled_kinds"] = [context["question"]["kind"]]
    context["harness"] = {"target_id": target_id, "mode": "review"}
