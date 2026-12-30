"""On-demand review of one answered item. Only a local confirmation affects ordering."""
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import app_clock

SETTING = "tutor_review_focus_v1"
ASK = "最近我在这道题上卡在哪里？"
WINDOW = timedelta(days=14)
DURATION = timedelta(days=3)
HISTORY = timedelta(days=180)
DELAY = timedelta(days=2)


@dataclass(frozen=True)
class RecallHistory:
    """The first independent check after a gap, conditional on a prior success."""
    observations: int = 0
    delayed: int = 0
    forgotten: int = 0
    consecutive_retained: int = 0
    latest_gap_days: int = 0

    def summary(self):
        return dict(observations=self.observations, delayed=self.delayed, forgotten=self.forgotten,
                    consecutive_retained=self.consecutive_retained, latest_gap_days=self.latest_gap_days)


def recall_history(rows):
    delayed = forgotten = retained = latest_gap = 0
    previous = None
    for row in reversed(rows):
        if previous and previous["outcome"] == "correct":
            gap = datetime.fromisoformat(row["occurred_at_utc"]) - datetime.fromisoformat(previous["occurred_at_utc"])
            if gap >= DELAY:
                latest_gap = gap.days
                delayed += 1
                if row["outcome"] == "incorrect":
                    forgotten += 1
                    retained = 0
                else:
                    retained += 1
        previous = row
    return RecallHistory(len(rows), delayed, forgotten, retained, latest_gap)


@dataclass(frozen=True)
class Review:
    target: str
    ability: str
    revision: str
    outcomes: tuple[str, ...]  # newest first
    history: RecallHistory = RecallHistory()
    pending_id: str = ""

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


def _pending_attempt(question, now):
    """The first submitted course answer may be visible before its rating.

    It can explain a suggestion in the result view. It cannot enter the
    historical aggregate or the dispatcher, which only consume saved evidence.
    """
    result = question.get("result") or {}
    outcome = result.get("outcome")
    if (question.get("status") != "pending" or not question.get("id")
            or outcome not in ("correct", "incorrect") or result.get("correct") is not (outcome == "correct")
            or result.get("assisted") or result.get("revealed")
            or (result.get("presentation") or {}).get("translation_opened")
            or (result.get("assessment") or {}).get("settlement_channel") != "formal"):
        return None
    from .learning_evidence import reviewed_question
    if not reviewed_question(question):
        return None
    submitted = datetime.fromisoformat(result["submitted_at_utc"])
    return outcome if now - WINDOW <= submitted <= now else None


def current_review(store, question, *, now=None):
    from .learning_questions import KIND_ABILITIES
    now = now or app_clock.utc_now()
    target = question.get("target_id")
    ability = question.get("ability") or KIND_ABILITIES.get(question.get("kind"))
    if not target or not ability:
        return None
    rows = store.queries.review_observations(now - HISTORY, now, target=target, ability=ability)
    revision = str(question.get("revision") or question.get("content_revision") or (rows[0]["content_revision"] if rows else ""))
    rows = [r for r in rows if r["content_revision"] == revision]
    recent = tuple(r["outcome"] for r in rows if datetime.fromisoformat(r["occurred_at_utc"]) >= now - WINDOW)
    pending = None
    if question.get("status") == "pending" and question.get("result") and question.get("id"):
        from .learning_store import LearningStore
        live = LearningStore(store).get_question(question["id"])
        if (live and live.get("target_id") == target and live.get("ability") == ability
                and str(live.get("revision")) == revision):
            pending = _pending_attempt(live, now)
    if pending:
        recent = (pending, *recent)
    return Review(target, ability, revision, recent[:5], recall_history(rows), question["id"] if pending else "")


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
    question = dict(target_id=review.target, ability=review.ability, revision=review.revision)
    if review.pending_id:
        from .learning_store import LearningStore
        question = LearningStore(store).get_question(review.pending_id)
        if not question:
            return False
    fresh = current_review(store, question, now=now)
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
    # A recent miss after a genuine delay can justify extra review, but never
    # turn a lone lapse into confirmation. Current successes take precedence.
    offsets[key[:2]] = 3600 if primary.outcomes[0] == "incorrect" else 2100
    if primary.history.forgotten >= 2 and not primary.history.consecutive_retained:
        offsets[key[:2]] += 900
    return offsets


def interleave(targets, recent, offsets, abilities):
    """Only the targeted slot can spend a confirmed preference.

    Keep two other items between boosted repetitions when possible. A target
    remains usable in another direction if its preferred kinds are unavailable.
    """
    if not offsets:
        return targets, {}
    held = {r["target_id"] for r in recent[-2:]}
    weights = {}
    directions = {}
    for target in targets:
        identity = target["id"]
        if identity in held:
            continue
        choices = [(offsets.get((identity, abilities[k]), 0), abilities[k])
                   for k in target["allowed_kinds"] if k in abilities]
        weight, ability = max(choices, default=(0, ""))
        if weight:
            weights[identity] = weight
            directions[identity] = ability
    ranked = sorted(targets, key=lambda t: (t["id"] in held, -weights.get(t["id"], 0)))
    return ranked, directions


def restrict_context(context, target_id):
    """A current-question consultation needs no unrelated practice queue."""
    context["review_only"] = True
    context["recent"] = [r for r in context.get("recent", []) if r.get("target_id") == target_id]
    context["scope"] = {**context["scope"], "targets": [], "background": []}
    context["candidates"] = []
    context["enabled_kinds"] = [context["question"]["kind"]]
    context["harness"] = {"target_id": target_id, "mode": "review"}
