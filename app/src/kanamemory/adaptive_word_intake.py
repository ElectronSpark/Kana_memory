"""A reversible preference for opening fresh words on the native study route."""
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property


SETTING = "adaptive_word_intake_v1"
OFF, NORMAL, SHORT = "off", "normal", "short"
CAPACITIES = {NORMAL: 4, SHORT: 2}
ACTIVE_WINDOW = timedelta(hours=24)
SHORT_WAIT = timedelta(minutes=2)


def setting(store):
    value = store.get_setting(SETTING, NORMAL)
    return value if isinstance(value, str) and value in CAPACITIES else OFF


def pace_limit(counts):
    """One active word per six completed course questions, up to four.

    Ignore days away and today's partial session. One small day alone should
    not switch a returning learner to a different pace.
    """
    from statistics import median
    active = [n for n in counts if n > 0]
    if len(active) < 2:
        return None
    from math import ceil
    return min(4, ceil(median(active) / 6))


def recent_limit(store, now):
    from collections import Counter
    today = store.study_day(now)
    # Read a margin at both ends, then apply the store's calendar (including DST).
    days = Counter(store.study_day(datetime.fromisoformat(at))
                   for at in store.teaching_queries.course_rating_times(now - timedelta(days=9), now))
    return pace_limit(days[today - timedelta(days=i)] for i in range(1, 8))


def first_checks(store, now, *, scope=None, skipped=(), projection=None, focus=None):
    """Reserve first checks, including an aged backlog in very short sessions."""
    from .review_dispatch import reviews_today
    _, counts = reviews_today(store, now, course=True, projection=projection)
    position = sum(counts.values()) % 6
    if position not in (1, 2, 3, 4, 5):
        return ()

    # Protect the second slot and an aged backlog even in a difficult run.
    # Extra openings must not displace a pending targeted review.
    if focus and position in (3, 4, 5):
        return ()

    def eligible(rows):
        return [row for row in rows if row["content_id"] not in skipped
                and (scope is None or row["content_id"] in scope)]

    # A learner stopping after three answers never reaches the fourth slot.
    # Use that learner's last slot only for a genuine backlog.
    # After an opening review, an untouched direction of the same lesson
    # may not clear the exposure guard until the last slot. Only week-old
    # checks can borrow it, and never from a targeted review.
    age = {1: 1, 2: 4, 3: 2, 4: 1, 5: 7}[position]
    secondary_age = {1: 3, 2: 6, 3: 3, 4: 6, 5: 7}[position]
    checks = eligible(store.teaching_queries.waiting_word_checks(
        now - age * ACTIVE_WINDOW, extension_cutoff=now - secondary_age * ACTIVE_WINDOW))
    if position == 2:
        # Oldest first across directions here only. Elsewhere keep reading
        # and meaning first, even with many untouched use tasks.
        checks.sort(key=lambda row: row["guided_at_utc"])
    if position in (2, 5):
        # Short sessions can still reach a grammar application after the
        # overdue word checks. Dispatch rechecks every admission constraint.
        checks.extend(eligible(store.teaching_queries.waiting_grammar_checks(now - 7 * ACTIVE_WINDOW)))
    if position == 4:
        # Share the later opportunity with first reviews, but stop pushing an
        # untouched reading or meaning back after four days. Preserve oldest first.
        overdue = [row for row in checks
                   if now - datetime.fromisoformat(row["guided_at_utc"]) >= 4 * ACTIVE_WINDOW]
        reviews = eligible(store.teaching_queries.overdue_word_rechecks(now - 2 * ACTIVE_WINDOW))
        promoted = {row["unit_id"] for row in overdue}
        checks = overdue + reviews + [row for row in checks if row["unit_id"] not in promoted]
    return tuple(row["unit_id"] for row in checks)


def fresh_word(item):
    """An unopened first introduction of a word, including no saved placement."""
    if item.get("family") != "word" or item.get("stage") != "intro" or item.get("read_only"):
        return False
    if item.get("instruction_scope") is not None:
        return False
    checkpoint = item.get("checkpoint") or {}
    familiarity = checkpoint.get("initial_familiarity") or {}
    return (not checkpoint.get("instruction_exposed_at_utc")
            and familiarity.get("route") not in {"full", "compact"}
            and not any(unit and unit.get("review_count") for unit in item.get("units", ())))


def fresh_word_head(head):
    return bool(head and head.get("type") == "instruction" and not head.get("read_only")
                and not head.get("draft") and head.get("result") is None and fresh_word(head["content"]))


@dataclass
class IntakeHistory:
    last_word: str | None = None
    deferred: set[str] = field(default_factory=set)
    last_rated_word: str | None = None

    def taught(self, item):
        self.last_rated_word = None
        if fresh_word(item):
            self.last_word = item["id"]
        else:
            self.answered(item.get("id"))

    def answered(self, content_id):
        if self.last_word != content_id:
            self.last_word = None

    def interrupt(self):
        self.last_word = None
        self.last_rated_word = None


def short_word(head):
    """An untouched due learning step, outside first teaching and relearning."""
    if (not head or head.get("type") != "question" or head.get("input_recovery")
            or head.get("protected_unassessed_ability") or head.get("draft") or head.get("result") is not None
            or len(head.get("dispatch_priority") or ()) != 2 or head["dispatch_priority"][0] != 2):
        return None
    item, question = head["content"], head["question"]
    if (item.get("family") != "word" or item.get("stage") != "done"
            or question.get("target_id") != item.get("id") or question.get("guided")):
        return None
    for unit in item.get("units", ()):
        if (unit and unit.get("ability") == question.get("ability") and not unit.get("suspended")
                and (unit.get("scheduler_state") or {}).get("state") == 1):
            return item["id"]
    return None


@dataclass
class Intake:
    """One dispatch's bounded preference, with queries postponed until a fresh word is considered."""

    mode: str
    now: datetime
    scope: frozenset[str] | None
    active_words: Callable[[], Iterable[str]]
    manual_words: Callable[[], Iterable[str]]
    history: IntakeHistory
    reviews: tuple[tuple[str, tuple], ...]
    kana_ready: int
    deferred_here: set[str] = field(default_factory=set)
    difficult_words: Callable[[tuple[str, ...]], Iterable[str]] | None = None
    pace: Callable[[], int | None] | None = None
    _difficult: dict[frozenset[str], int] = field(default_factory=dict, init=False)
    difficult_count: int = field(default=0, init=False)
    active_count: int = field(default=0, init=False)
    due_first: bool = field(default=False, init=False)

    @cached_property
    def active(self):
        return frozenset(self.active_words())

    @cached_property
    def manual(self):
        return frozenset(self.manual_words())

    def same_scope(self, member, other):
        return self.scope is None or (member in self.scope) == (other in self.scope)

    def alternate_step(self, current, read_head):
        """Borrow one already due step. The original stays at the front of the frozen queue."""
        last = self.history.last_rated_word
        if not last or short_word(current) != last or last not in self.active or last in self.manual:
            return None
        peers = frozenset(cid for cid in self.active - self.manual - {last} if self.same_scope(last, cid))
        if not peers:
            return None
        other = read_head(peers)
        if (short_word(other) not in peers or bool(other.get("recent_unit")) != bool(current.get("recent_unit"))
                or abs(other["dispatch_priority"][1] - current["dispatch_priority"][1]) > SHORT_WAIT.total_seconds()):
            return None
        return other

    @cached_property
    def pace_cap(self):
        return self.pace() if self.pace is not None else None

    @property
    def wait_horizon(self):
        return timedelta(minutes=10) if self.pace_cap and self.pace_cap < CAPACITIES[self.mode] else SHORT_WAIT

    def _pressure(self, member):
        due = [priority[1] for review, priority in self.reviews
               if priority[0] == 3 and self.same_scope(member, review)]
        capacity = min(CAPACITIES[self.mode], self.pace_cap or CAPACITIES[self.mode])
        if due:
            if self.now.timestamp() - min(due) >= ACTIVE_WINDOW.total_seconds() or self.kana_ready >= 8:
                return 1, True
            return min(capacity, 2), True
        return capacity, False

    def prefers_existing(self, head, *, requires_due=False):
        self.difficult_count = 0
        self.active_count = 0
        self.due_first = False
        if not fresh_word_head(head):
            return False
        member = head["content"]["id"]
        if member in self.manual:
            return False
        capacity, due = self._pressure(member)
        if requires_due and not due:
            return False
        previous = self.history.last_word
        if due and previous is not None and self.same_scope(member, previous):
            self.due_first = True
            return True
        active = frozenset(word for word in self.active if self.same_scope(member, word))
        self.active_count = len(active)
        self.due_first = due and capacity < CAPACITIES[self.mode]
        if len(active) >= capacity:
            return True
        # Reserve one extra slot per difficult word, never per missed question.
        # Only read the last ratings when they can affect this decision (at most three words).
        if self.difficult_words is None or len(active) * 2 < capacity:
            return False
        if active not in self._difficult:
            self._difficult[active] = len(active.intersection(self.difficult_words(tuple(active))))
        if len(active) + self._difficult[active] < capacity:
            return False
        self.difficult_count = self._difficult[active]
        return True

    def hold_protected_word(self, head):
        """Allow one review before an earned introduction, without losing its service slot."""
        if not fresh_word_head(head):
            return False
        member = head["content"]["id"]
        if member in self.deferred_here:
            return True
        if member in self.history.deferred or not self.prefers_existing(head, requires_due=True):
            return False
        self.history.deferred.add(member)
        self.deferred_here.add(member)
        return True
