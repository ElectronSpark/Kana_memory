"""DispatchCandidates: the heads one "继续学习" dispatch could serve.

Implements ports.CandidateSource for ONE dispatch. It is built from what
study_path_runtime._continue_dispatch has already computed: each lane's
head and its frozen round priority. A review candidate is a lane head whose
frozen priority tier is exactly 3 (an ordinary due review). The new-content
candidate is found only when asked: first_teaching_dispatch.share_candidate
(the "a block is due" branch of the first-teaching service, with the
two-unscored-checks stop), and none while a block this round promoted is
unfinished and can go on within the bridge wait, or waits for the
probe-first spacing ("one block at a time").

Recent course states: the due reviews of
recent states and ready consolidation decks are served BEFORE the share rule
(study_path_runtime._share_dispatch; recent_head tells such a head) and are
nobody's candidate; the clock charges them to new content (rules/clock,
new content). So the course head that reaches this source is not recent.
found_nothing_in_round tells the caller that the probe found nothing the
frozen round may show, so it can re-arrange the round once.
The line share: with ``lines`` (the dispatcher's
LineTurn of this dispatch) the probe shares new content between the word and
the grammar line, and line_review gives the course-review head of the line
that is behind.
Reads only, apart from clearing the promotion marker of a block that no
longer holds the slot. No SQL: the store's query owners, the first-teaching
probes and practice_round answer.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime

from ..model import Candidate, Unit
from ..rules.focus import kana_member

REVIEW_TIER = 3

_LANE_UNIT = {"course": Unit.COURSE, "kana": Unit.KANA}


def review_head(lane: str, head: dict | None, priority: tuple | None) -> bool:
    """Whether a lane head is review of its lane for the share rule.

    An ordinary due review (frozen tier 3), and the first check of something
    already learned (tier 4): a course question of a lesson whose teaching is
    done (an additional ability's first check, 「新能力」), or a kana question
    that is not an introduction (a kana direction opened later). New lessons
    and new kana come as the new-content candidate instead.
    """
    if head is None or priority is None:
        return False
    if lane == "course" and head.get("recent_unit"):
        return False   # a recent state's work is never a course-review candidate
    if priority[0] == REVIEW_TIER:
        return True
    if priority[0] != 4 or head.get("type") != "question":
        return False
    if lane == "course":
        return (head.get("content") or {}).get("stage") == "done"
    return True


def _everything(unit: Unit, ref) -> bool:
    return True


def head_member(lane: str, head: dict) -> str | None:
    """The focus-scope identity of a lane head: a course head's content id, a kana head's kana_member."""
    if lane == "course":
        return (head.get("content") or {}).get("id")
    question = head.get("question")
    if question is None:
        return None
    get = question.get if isinstance(question, dict) else (lambda field: getattr(question, field, None))
    content_id, script = get("content_id"), get("script")
    return kana_member(content_id, script) if content_id and script else None


def head_in_scope(lane: str, head: dict | None, scope_contents: Collection[str] | None) -> bool:
    """Whether a lane head lies inside the focus scope (always without a scope)."""
    if scope_contents is None:
        return True
    return head is not None and head_member(lane, head) in scope_contents


class ScopeMembership:
    """DispatchCandidates' ``in_scope(unit, ref)`` for a scope content set; ref is (lane, head)."""

    def __init__(self, scope_contents: Collection[str]):
        self._scope = scope_contents

    def __call__(self, unit: Unit, ref) -> bool:
        lane, head = ref
        return head_in_scope(lane, head, self._scope)


@dataclass(frozen=True)
class LaneHead:
    """One lane's head as dispatch computed it, with its frozen round priority (None: not served)."""

    head: dict
    priority: tuple | None


def recent_head(lane: str, head: dict | None, priority: tuple | None) -> bool:
    """Whether a lane head is an ordinary due review of a recent course state (served before
    the share rule).

    current() marks a rated recent unit (``recent_unit``) and its tier-3 due
    review (``recent_review``). The frozen round priority may still be the
    tier the row had when the round was collected (4: not due then, before
    its step or its recent-review day); a head that is due now by its live priority
    (tiers 2-3) is served here all the same. A head frozen below tier 3
    (feedback, a draft, a step, a promoted block) goes first by tiers 0-2.
    """
    if lane != "course" or head is None or priority is None or priority[0] < REVIEW_TIER or not head.get("recent_unit"):
        return False
    live = head.get("dispatch_priority")
    return bool(head.get("recent_review")) or (live is not None and live[0] <= REVIEW_TIER)


class DispatchCandidates:
    """ports.CandidateSource over one dispatch of the unified study path.

    ``scope_contents`` is the learner's focus scope (FocusService.
    scope_contents: lesson content ids and kana_member ids), None for none:
    it decides ``in_scope`` of each candidate (ScopeMembership) unless an
    explicit ``in_scope(unit, ref)`` is given, and the new-content probe
    offers fresh candidates inside it first. Without either everything is
    in scope. ``skipped`` holds the course contents whose teaching the
    learner passed over in this run. ``ref`` of every candidate is (lane, head).
    """

    def __init__(self, store, learning, *, pending, kana: LaneHead | None, course: LaneHead | None,
                 enabled_kinds, kana_kinds, now: datetime, projection=None, skipped=frozenset(),
                 in_scope: Callable[[Unit, object], bool] | None = None, memo=None,
                 scope_contents: Collection[str] | None = None, lines=None, hold_course_new=None):
        self._store = store
        self._learning = learning
        self._session = pending
        self._heads = {"course": course, "kana": kana}
        self._enabled_kinds = enabled_kinds
        self._kana_kinds = kana_kinds
        self._now = now
        self._projection = projection
        self._skipped = frozenset(skipped)
        self._scope = None if scope_contents is None else frozenset(scope_contents)
        self._in_scope = in_scope or (_everything if self._scope is None else ScopeMembership(self._scope))
        self._memo = memo     # services.probe_memo.ProbeMemo of the store, or None (always probe)
        self._new: list = []  # [candidate or None] once probed
        self._empty = False   # the probe ran and the round holds no new content it may show now
        self._lines = lines   # services.dispatch.LineTurn of this dispatch, or None
        self._hold_course_new = hold_course_new
        self.line_reads = 0       # course reads line_review made (tests, diagnostics)
        self.line_refused = 0     # heads of the other line it read that were not review candidates

    def _candidate(self, lane: str, head: dict, unit: Unit | None = None) -> Candidate:
        unit = unit or _LANE_UNIT[lane]
        ref = (lane, head)
        return Candidate(unit, self._in_scope(unit, ref), ref)

    def round_revisit(self, pending):
        from ...scheduler_profile import urgent_slots
        # Escalate the oldest overdue group, then use the ordinary eligible
        # group if that group is blocked. Never change the minimum delay.
        late = urgent_slots(self._store, pending, self._now)
        if late and late != pending:
            selected = self._select_revisit(late)
            if selected is not None:
                return dict(selected, scheduler_reason='urgent')
        return self._select_revisit(pending)

    def _select_revisit(self, pending):
        from ...study_goal import slot

        # The UI skip applies to teaching only. current() still excludes
        # skipped introductions, suspended units, unavailable and early work.
        ids = frozenset(cid for cid, _ in pending if self._scope is None or cid in self._scope)
        if not ids or self.block_open():
            return None
        head = self._learning.current(
            self._enabled_kinds, now=self._now, fair_new=True, projection=self._projection,
            skip_teaching_ids=self._skipped, scope_content_ids=self._scope, only_contents=ids,
            revisit_slots=pending)
        if (not head or head.get("type") != "question" or head.get("draft")
                or head.get("result") or head.get("input_recovery") or head.get("word_focus")
                or (head.get("dependency_status") or {}).get("blocked") or head["question"].get("guided")
                or slot(head["question"]) not in pending or not self._candidate("course", head).in_scope):
            return None
        return head

    def course_head(self) -> dict | None:
        entry = self._heads["course"]
        return None if entry is None else entry.head

    def first_recent_review(self) -> dict | None:
        """The first due review of a recent course state in the course order, or None.

        The course head when it is one (recent_head); else LearningStore.current(only_recent=True) with this
        dispatch's read context, skipped lessons and scope (a scope, or the round's frozen order, can put
        other rows before it). Served before the share rule; never a candidate.
        """
        entry = self._heads["course"]
        if entry is not None and recent_head("course", entry.head, entry.priority):
            return entry.head
        scoped = {} if self._scope is None else {"scope_content_ids": self._scope}
        head = self._learning.current(self._enabled_kinds, now=self._now, fair_new=True, projection=self._projection,
                                      only_recent=True, **({"skip_teaching_ids": self._skipped}
                                                           if self._skipped else {}), **scoped)
        if head and head.get("type") == "question" and head.get("recent_review"):
            return head
        return None

    def line_review(self) -> dict | None:
        """the course-review head of the other line when that line is behind, else None.

        Asked once the share rule chose course review and its candidate is the course head, of line A. In
        this order: the other line B strictly behind A inside course review with enrolled lessons
        (LineTurn.review_turn; else no read); the first row of the course order among B's lessons
        (LearningStore.current(only_contents=...) with this dispatch's read context, skipped lessons and
        scope, as first_recent_review reads) that review_head accepts with its frozen round priority, none
        (also a teaching head, a waiting or blocked state, or a row the sealed round never registered) ->
        None, remembered in the probe memo for the round and RETRY_AFTER (no read for that line meanwhile);
        with a focus scope, the head inside and B's head outside -> None. Nothing is promoted and no
        frozen priority or entry of the round changes: the caller shows the head as a protected
        ("course", head), as a recent state's due review behind the course head is shown.
        """
        entry = self._heads["course"]
        if self._lines is None or entry is None:
            return None
        head = entry.head
        other = self._lines.review_turn(self._lines.line_of(head_member("course", head)))
        if other is None:
            return None
        scoped = {} if self._scope is None else {"scope_content_ids": self._scope}
        self.line_reads += 1
        found = self._learning.current(self._enabled_kinds, now=self._now, fair_new=True, projection=self._projection,
                                       only_contents=self._lines.lessons(other),
                                       **({"skip_teaching_ids": self._skipped} if self._skipped else {}), **scoped)
        if not found or found.get("type") not in {"question", "instruction"}:
            self.line_refused += bool(found)
            self._lines.found_nothing("course", other)
            return None
        from ...practice_round import frozen_priority
        priority = frozen_priority(self._store, "cross-course", found["question"]["id"], found.get(
            "dispatch_priority", (4 if found["type"] == "question" else 5, 0)))
        if not review_head("course", found, priority):
            self.line_refused += 1
            self._lines.found_nothing("course", other)
            return None
        if head_in_scope("course", head, self._scope) and not head_in_scope("course", found, self._scope):
            return None
        return found

    def fresh_line_head(self, priority: tuple | None) -> dict | None:
        """Selection where no review is due: the line share chooses the fresh lesson the course
        lane is about to start, or None for today's head.

        Asked when the existing lane choice would serve the course head and no lane head is review. Only for
        a fresh teaching head (an instruction of tier 4 or more that is not started, not read only, not
        skipped): a started or promoted block that can be served is the head itself and goes on as today.
        The same rule and guard as the share probe (first_teaching_dispatch._line_course, the same course
        read with one more pass-over filter). A replacement is promoted as the share rule promotes a
        new-content candidate (practice_round.promote: first in the frozen order, cross-lane (1, 0)) and
        returned marked as a protected block; refused -> today's head, remembered in the probe memo for the
        round and RETRY_AFTER (no re-arrangement). While a promoted block waits for its spacing (other
        fresh lessons may start meanwhile, as before) a replacement is served without a promotion, so that
        the waiting block's own next question stays first once its spacing is over.
        """
        entry, lines = self._heads["course"], self._lines
        if lines is None or entry is None or priority is None:
            return None
        current = entry.head
        if (current.get("type") != "instruction" or priority[0] < 4 or current.get("new_dispatch_continue")
                or current.get("read_only") or head_member("course", current) in self._skipped):
            return None
        from ...first_teaching_dispatch import _line_course
        from ...practice_round import promote
        scoped = {} if self._scope is None else {"scope_content_ids": self._scope}
        head = _line_course(current, lines, self._scope, lambda only: self._learning.current(
            self._enabled_kinds, now=self._now, fair_new=True, teaching_only=True, only_contents=only,
            projection=self._projection, **({"skip_teaching_ids": self._skipped} if self._skipped else {}),
            **scoped))
        if head_member("course", head) == head_member("course", current):
            return None
        if self._hold_course_new is not None and self._hold_course_new(head):
            return None
        if not self.block_open() and not promote(self._store, course_id=head["question"]["id"]):
            lines.found_nothing("new", lines.line_of(head_member("course", head)))
            return None
        return {**head, "dispatch_priority": (2.5, 0), "first_teaching_protected": True, "new_dispatch_continue": True}

    def has_due_review(self) -> bool:
        """Only ordinary reviews can buffer a due step, never an unseen direction."""
        return any(entry is not None and entry.priority and entry.priority[0] == REVIEW_TIER
                   and review_head(lane, entry.head, entry.priority)
                   and self._candidate(lane, entry.head).in_scope
                   for lane, entry in self._heads.items())

    def review_candidates(self) -> tuple[Candidate, ...]:
        return tuple(self._candidate(lane, entry.head) for lane, entry in self._heads.items()
                     if entry is not None and review_head(lane, entry.head, entry.priority))

    def new_candidate(self) -> Candidate | None:
        if not self._new:
            self._new.append(None if self.block_open() else self._probe())
        return self._new[0]

    def without_new(self) -> ReviewsOnly:
        """The same dispatch with new content withheld (its head could not be promoted)."""
        return ReviewsOnly(self)

    def promotion_refused(self) -> None:
        """The new head could not be promoted (also after a re-arrangement): no probe for RETRY_AFTER."""
        if self._memo is not None:
            self._memo.refused(self._round(), self._now)

    def found_nothing_in_round(self) -> bool:
        """Whether this dispatch's probe ran and found no new content in the round.

        Not when no probe ran (a block holds the slot, the memo's minute, new
        content was not asked for), a started block is inside its bridge wait,
        or today's two unscored initial checks stopped new content: a
        re-arranged round would not show anything then either.
        """
        return self._empty

    def round_key(self):
        """The active round's identity (practice_round.round_id), None without one; keys the probe memo."""
        return self._round()

    def _round(self):
        from ...practice_round import round_id
        return round_id(self._store)

    def _probe(self) -> Candidate | None:
        from ...first_teaching_dispatch import share_probe
        if self._memo is not None and self._memo.futile(self._round(), self._now):
            return None
        probe = share_probe(self._store, self._learning, enabled_kinds=self._enabled_kinds,
                            kana_kinds=self._kana_kinds, now=self._now, projection=self._projection,
                            skip_teaching_ids=self._skipped, **({} if self._scope is None else {"scope": self._scope}),
                            **({} if self._lines is None else {"lines": self._lines}))
        found = probe.found
        if found is None:
            self._empty = not probe.waiting and not getattr(probe, "stopped", False)
            if self._memo is not None and not probe.waiting:
                # A block inside its bridge wait is the candidate within a minute: probe again.
                self._memo.found_nothing(self._round(), self._now)
            return None
        lane, head = found
        if (lane == "course" and head.get("type") == "instruction"
                and head.get("content", {}).get("id") in self._skipped):
            return None
        if lane == "course" and self._hold_course_new is not None and self._hold_course_new(head):
            return None
        return self._candidate(lane, head, Unit.NEW)

    def block_open(self) -> bool:
        """Whether the block this round promoted still holds the slot; otherwise its marker is cleared."""
        from ...practice_round import clear_promoted, promoted
        marker = promoted(self._store)
        if marker is None:
            return False
        if self._goes_on(marker):
            return True
        clear_promoted(self._store)
        return False

    def _goes_on(self, marker: tuple) -> bool:
        """Unfinished AND servable now or within the bridge wait, or inside the probe-first spacing.

        A result (also an unresolved one), a skip, a question that is gone, or a
        wait longer than the bridge (its kind switched off, a prerequisite, a
        deferral or retry wait) ends the hold. A lesson of the probe-first
        flow whose explanation was shown and whose first formal question waits
        for "three answers to other items or ten minutes" keeps the slot:
        the reviews fill the wait. The share rule is asked only while some
        review can be served; when nothing else can, the existing order lets
        the next lesson start.
        """
        from ...first_teaching_dispatch import course_block_continues, course_block_spacing, kana_block_continues
        if marker[0] == "course":
            content_id = self._store.teaching_queries.unanswered_course_question(marker[1])
            return (content_id is not None and content_id not in self._skipped
                    and (course_block_continues(self._learning, marker[1], enabled_kinds=self._enabled_kinds,
                                                now=self._now, projection=self._projection)
                         or course_block_spacing(self._learning, marker[1], now=self._now)))
        from ...practice_round import promoted_native_index
        from ...review_dispatch import kana_resume_priority
        _, session_id, key = marker
        pending = self._session
        if not isinstance(pending, dict) or pending.get("completed") or pending.get("session_id") != session_id:
            return False
        index = promoted_native_index(self._store, session_id, key)
        # An answered occurrence lies before the session's current index.
        if index is None or index < pending["question_index"]:
            return False
        if kana_resume_priority(pending.get("state")) is not None:
            return True   # a kana item is open on screen; decide once it is answered
        return kana_block_continues(self._store, self._kana_kinds, key, self._now)


class ReviewsOnly:
    """ports.CandidateSource: the review candidates of one dispatch, with new content withheld."""

    def __init__(self, source: DispatchCandidates):
        self._source = source

    def review_candidates(self) -> tuple[Candidate, ...]:
        return self._source.review_candidates()

    def new_candidate(self) -> None:
        return None
