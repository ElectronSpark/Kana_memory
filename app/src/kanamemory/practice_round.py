"""App-instance practice order; never a persisted schedule or eligibility grant.

Startup explicitly enables the root StudyStore. Opening another connection does
not create a round. Callers still check due dates, prerequisites and material
safety when displaying or submitting a frozen entry.
"""
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from .adaptive_word_intake import IntakeHistory
    from .course_operation_group import CourseOperationGroup, OperationSample


@dataclass
class AppRunPlan:
    run_id: str = field(default_factory=lambda: uuid4().hex)
    is_sealed: bool = False
    finished: bool = False
    priorities: dict = field(default_factory=dict)
    course_order: tuple | None = None
    native_orders: dict = field(default_factory=dict)
    native_positions: dict = field(default_factory=dict)
    question_ids: dict = field(default_factory=dict)
    refresh_history: dict | None = None
    # The entry promote() moved to the front last: ('course', question_id) or
    # ('kana', session_id, native_key); "one block at a time".
    promoted: tuple | None = None
    # The moment of this round's last 继续学习 dispatch (memory only): a dispatch after a sitting
    # break re-arranges the round first.
    last_dispatch_at: object = None
    recent_presentation: tuple | None = None
    course_operations: "CourseOperationGroup | None" = None
    word_intake: "IntakeHistory | None" = None
    short_intake: bool = False
    operation_sample: "OperationSample | None" = None
    # Last confirmed departure only. A new token invalidates retained settings controls.
    exit_token: object | None = None
    exit_reason: str | None = None
    exit_grouped: bool | None = None
    candidates: object | None = None
    # True while a restored answer occupies the first slot. False once
    # the ordinary opening choice has been made, even after queue refresh.
    opening_pending: bool | None = None


def enable(store):
    """Opt in once at app startup, without beginning or replacing a round."""
    store._practice_run_enabled = True


def reset(store):
    """Forget runtime plans only after an explicit learner-data reset commits."""
    from .study_goal import reset_goal
    reset_goal(store)
    store._practice_run_plans = {}
    store._practice_run_plan = None
    store._practice_round_question_ids = {}


def restore_connection(previous, reopened, *, imported=False):
    """A backup worker's connection swap is not an app restart."""
    if not getattr(previous, '_practice_run_enabled', False):
        return
    if imported:
        from .practice_archive import archive_previous_rounds
        archive_previous_rounds(reopened, keep_course_progress=True)
        reopened._practice_run_plans = {}
    elif hasattr(previous, '_practice_run_plans'):
        reopened._practice_run_plans = previous._practice_run_plans
    elif hasattr(previous, '_practice_run_plan'):
        reopened._practice_run_plans = {
            getattr(previous, '_practice_run_plan_lane', 'main'): previous._practice_run_plan}
    enable(reopened)
    _plan(reopened)


def _lane(store):
    return getattr(store, 'practice_lane', 'main')


def _plan(store, lane=None):
    """Select an existing plan without creating one on a worker connection."""
    current = _lane(store)
    selected = current if lane is None else lane
    plans = getattr(store, '_practice_run_plans', None)
    if plans is not None:
        plan = plans.get(selected)
    else:
        plan = (getattr(store, '_practice_run_plan', None)
                if selected == getattr(store, '_practice_run_plan_lane', 'main') else None)
    if (getattr(store, '_practice_run_enabled', False) and selected == current
            and (plans is not None or hasattr(store, '_practice_run_plan'))):
        store._practice_run_plan = plan
        store._practice_run_plan_lane = current
    return plan


def _begin_lane(store, lane, restart_finished):
    if not getattr(store, '_practice_run_enabled', False):
        return None
    if not hasattr(store, '_practice_run_plans'):
        prior = getattr(store, '_practice_run_plan', None)
        store._practice_run_plans = ({getattr(store, '_practice_run_plan_lane', 'main'): prior}
                                     if isinstance(prior, AppRunPlan) else {})
    plan = _plan(store, lane)
    if plan is None or plan.finished and restart_finished:
        plan = AppRunPlan()
        store._practice_run_plans[lane] = plan
    _plan(store)
    return plan


def begin(store, *, restart_finished=False):
    """Resume this run; only an explicit start after completion resets it."""
    return _begin_lane(store, _lane(store), restart_finished)


def active(store):
    plan = _plan(store)
    return bool(getattr(store, '_practice_run_enabled', False)
                and isinstance(plan, AppRunPlan) and not plan.finished)


def note_course_head(store, current):
    """One live presentation, scoped to the active run. Never stored in a draft or backup."""
    if not active(store):
        return
    from .app_clock import utc_now
    question = (current or {}).get("question") or {}
    store._practice_run_plan.recent_presentation = (
        (question["id"], utc_now()) if question and current.get("recent_unit")
        and current.get("type") == "question" and not current.get("result") else None)


def recent_opened_at(store, question_id, now):
    from .arrangement.rules.clock import SITTING_BREAK
    seen = store._practice_run_plan.recent_presentation if active(store) else None
    if seen and seen[0] == question_id and 0 <= (now - seen[1]).total_seconds() <= SITTING_BREAK:
        return seen[1]
    return None


def round_id(store):
    """The active round's identity (its run_id), or None; in-memory notes about one round key on it."""
    return store._practice_run_plan.run_id if active(store) else None


def operation_group(store, *, create=False):
    """The native trial's live state, kept separate from the frozen queue and worker snapshots."""
    if _lane(store) != "main" or not active(store):
        return None
    plan = store._practice_run_plan
    if plan.course_operations is None and create:
        from .course_operation_group import CourseOperationGroup
        plan.course_operations = CourseOperationGroup()
    return plan.course_operations


def operation_sample(store, *, create=False):
    """Temporary comparison, independent of the actual scheduler and worker order."""
    if _lane(store) != "main" or not getattr(store, "_practice_run_enabled", False):
        return None
    plan = _plan(store)
    if plan is None or (create and plan.finished):
        return None
    if create and plan.operation_sample is None:
        from .course_operation_group import OperationSample
        plan.operation_sample = OperationSample()
    return plan.operation_sample


def confirmed_exit(store, expected_round):
    if expected_round and _lane(store) == "main" and round_id(store) == expected_round:
        from .course_operation_group import enabled
        plan = _plan(store)
        plan.exit_token = object()
        plan.exit_reason = None
        plan.exit_grouped = enabled(store)


def last_exit(store):
    if _lane(store) != "main" or not getattr(store, "_practice_run_enabled", False):
        return None
    plan = _plan(store)
    if isinstance(plan, AppRunPlan) and plan.exit_token is not None:
        return plan.exit_token, plan.exit_reason
    return None


def operation_exit(store, grouped):
    current = last_exit(store)
    if current is not None and _plan(store).exit_grouped is grouped:
        return current
    return None


EXIT_REASONS = ("有事先停", "想休息一下", "看不懂怎么答", "内容太难", "输入不方便")


def set_exit_reason(store, token, reason):
    current = last_exit(store)
    if current is None or current[0] is not token or (reason is not None and reason not in EXIT_REASONS):
        return False
    _plan(store).exit_reason = reason
    return True


def interrupt_operations(store, *, keep_pending=False):
    sample = operation_sample(store)
    if sample is not None:
        sample.interrupt()
    group = operation_group(store)
    if group is not None:
        group.interrupt(keep_pending=keep_pending)
    intake = word_intake_history(store)
    if intake is not None:
        intake.interrupt()


def current_intake_override(store):
    """A page-bound preference for an existing main round. Never start a round to edit it."""
    if _lane(store) != "main" or not active(store):
        return None
    plan = _plan(store)
    return plan.run_id, plan.short_intake


def set_short_intake(store, expected, enabled):
    current = current_intake_override(store)
    if current is None or current != expected or type(enabled) is not bool:
        return False
    plan = _plan(store)
    plan.short_intake = enabled
    if plan.word_intake is not None:
        plan.word_intake.interrupt()
    return True


def word_intake_history(store, *, create=False):
    """Native intake hint for the active sitting. Durable progress lives in the learner store."""
    if _lane(store) != "main" or not active(store):
        return None
    plan = store._practice_run_plan
    if plan.word_intake is None and create:
        from .adaptive_word_intake import IntakeHistory
        plan.word_intake = IntakeHistory()
    return plan.word_intake


def frozen_course_ids(store):
    """The course question ids the active round froze when it was collected (() without one)."""
    return tuple(store._practice_run_plan.course_order or ()) if active(store) else ()


def collecting(store):
    return active(store) and not store._practice_run_plan.is_sealed


def planned_round_running(store, *, lane='main'):
    """Home counts must not include work that this active round cannot admit."""
    plan = _plan(store, lane)
    return bool(getattr(store, '_practice_run_enabled', False)
                and isinstance(plan, AppRunPlan) and plan.is_sealed and not plan.finished)


def sealed(store):
    plan = _plan(store)
    return bool(getattr(store, '_practice_run_enabled', False)
                and isinstance(plan, AppRunPlan) and plan.is_sealed)


def seal(store):
    if active(store):
        store._practice_run_plan.is_sealed = True


def mark_finished(store):
    if active(store):
        store._practice_run_plan.finished = True


def finished(store):
    plan = _plan(store)
    return bool(getattr(store, '_practice_run_enabled', False)
                and isinstance(plan, AppRunPlan) and plan.finished)


def opening_due(store):
    if not active(store):
        return False
    plan = store._practice_run_plan
    return not plan.is_sealed if plan.opening_pending is None else plan.opening_pending


def record_opening(store, *, free):
    """Restoring a required step defers the opening without reopening the plan."""
    if active(store):
        store._practice_run_plan.opening_pending = not free


def restart(store, *, lane=None, same_round=False):
    """An explicit new/extended batch requests one new scheduling pass."""
    selected = _lane(store) if lane is None else lane
    plan = _plan(store, selected)
    pending = None
    if isinstance(plan, AppRunPlan):
        if same_round and not plan.finished:
            pending = not plan.is_sealed if plan.opening_pending is None else plan.opening_pending
        plan.finished = True
    fresh = _begin_lane(store, selected, True)
    if fresh is not None:
        fresh.opening_pending = pending
    return fresh


def _compare_priority(left, right):
    """Compare two cross-lane priority tuples safely (tier first, then tie-breaker)."""
    try:
        if left < right:
            return -1
        if left > right:
            return 1
        return 0
    except TypeError:
        lt, rt = (left[0] if isinstance(left, tuple) and left else 0), (right[0] if isinstance(right, tuple) and right else 0)
        return -1 if lt < rt else 1 if lt > rt else 0


def admit_course_question(store, question_id, priority):
    """Admit one urgent follow-up course question into an active sealed round in priority order.

    Used only for intraday short learning/relearning steps and newly failed-probe
    teaching heads created during the current round so they re-enter promptly
    instead of waiting until the entire sealed round empties. Unrelated late
    additions never call this and remain excluded until the next round.
    """
    if not sealed(store) or finished(store):
        return False
    plan = _plan(store)
    if plan is None or plan.course_order is None or question_id in plan.course_order:
        return False
    frozen = deepcopy(priority)
    plan.priorities[('cross-course', question_id)] = frozen
    plan.priorities[('course', question_id)] = (0, deepcopy(frozen))
    order = list(plan.course_order)
    insert_at = len(order)
    for index, existing in enumerate(order):
        existing_priority = plan.priorities.get(('cross-course', existing))
        if existing_priority is not None and _compare_priority(frozen, existing_priority) < 0:
            insert_at = index
            break
    order.insert(insert_at, question_id)
    plan.course_order = tuple(order)
    return True


def _copy_priority(value):
    # Numerical ranks and timestamps are immutable. Rich/custom priorities
    # still need the same protection against mutation on both boundaries.
    if type(value) is tuple and all(type(x) in (int, float, str, bool, type(None)) for x in value):
        return value
    return deepcopy(value)


def frozen_priority(store, lane, stable_id, initial_priority):
    """Remember a semantic entry, not its mutable position in a queue.

    Unknown entries after seal return None, so callers must filter them. In
    legacy/non-round paths the original priority passes through unchanged.
    """
    plan = _plan(store)
    if not getattr(store, '_practice_run_enabled', False) or not isinstance(plan, AppRunPlan):
        return initial_priority
    if plan.finished:
        return None
    key = (lane, stable_id)
    if key not in plan.priorities:
        if plan.is_sealed:
            return None
        plan.priorities[key] = _copy_priority(initial_priority)
    return _copy_priority(plan.priorities[key])


def course_order_token(store):
    """Plan state that freeze_course_rows reads; keys one action's memoized reads.

    Once a course order is frozen, sealing no longer changes what it returns.
    """
    plan = _plan(store)
    if not isinstance(plan, AppRunPlan):
        return (bool(getattr(store, '_practice_run_enabled', False)), None)
    return (active(store), finished(store), plan.run_id, plan.course_order,
            collecting(store) if plan.course_order is None else None)


@dataclass(frozen=True)
class RoundSnapshot:
    """Read-only copy of a sealed round's frozen order, passable to a worker thread.

    Pure data (no connection, no store): the plan identity (run_id), its
    frozen course order, priorities and native session orders, plus the UI
    connection revision and course_order_token at capture. A worker installs
    it on its own connection so frozen_priority/freeze_course_rows/
    freeze_native_order return exactly what they return on the UI connection;
    a sealed plan is never extended there. The UI thread uses a worker result
    only while ``current`` still holds; otherwise it recomputes inline.
    """
    lane: str
    run_id: str
    course_order: tuple | None
    priorities: dict
    native_orders: dict
    native_positions: dict
    revision: tuple
    token: tuple
    promoted: tuple | None = None
    candidates: object | None = None
    goal: object | None = None

    @classmethod
    def capture(cls, store):
        """Snapshot of the active sealed plan of this lane, else None (nothing to pass)."""
        if not sealed(store) or finished(store):
            return None
        plan = store._practice_run_plan
        return cls(_lane(store), plan.run_id, plan.course_order, deepcopy(plan.priorities),
                   deepcopy(plan.native_orders), deepcopy(plan.native_positions),
                   tuple(store.read_revision()), course_order_token(store), plan.promoted,
                   plan.candidates.subset(plan.candidates.rows) if plan.candidates else None,
                   deepcopy(getattr(store, '_study_goal', None)))

    def _state(self):
        return (self.lane, self.run_id, self.course_order, self.priorities, self.native_orders,
                self.native_positions, self.token, self.promoted, self.goal)

    def current(self, store) -> bool:
        """The UI plan is still this sealed plan, unchanged (order, priorities, lane)."""
        now = RoundSnapshot.capture(store)
        return now is not None and now._state() == self._state()

    def install(self, store):
        """Give a worker connection a private sealed copy; never call on the UI store."""
        plan = AppRunPlan(run_id=self.run_id, is_sealed=True, finished=False,
                          priorities=deepcopy(self.priorities), course_order=self.course_order,
                          native_orders=deepcopy(self.native_orders),
                          native_positions=deepcopy(self.native_positions), promoted=self.promoted,
                          candidates=self.candidates)
        store._study_goal = self.goal
        store.practice_lane = self.lane
        store._practice_run_plans = {self.lane: plan}
        enable(store)
        _plan(store)
        return plan


def _question_id(row):
    # sqlite3.Row and dict both support this protocol.
    keys = row.keys()
    identity = row['question_id'] if 'question_id' in keys else row['id']
    if not isinstance(identity, str) or not identity:
        raise ValueError('Practice order needs a stable question ID')
    return identity


def freeze_course_rows(store, rows, priority):
    """Capture all course IDs once, then filter without adding or reordering.

    Missing/temporarily blocked rows do not erase their frozen place. This
    function does not decide whether a returned row is currently answerable.
    """
    rows = list(rows)
    if finished(store):
        return []
    if not active(store):
        return sorted(rows, key=priority)
    plan = store._practice_run_plan
    by_id = {}
    for row in rows:
        identity = _question_id(row)
        if identity in by_id:
            raise ValueError('Duplicate question in course order')
        by_id[identity] = row
    if plan.course_order is None:
        if not collecting(store):
            return []
        ranked = []
        for row in rows:
            identity = _question_id(row)
            value = frozen_priority(store, 'course', identity, priority(row))
            if value is not None:
                ranked.append((value, identity))
        # Stable sort retains original insertion order for equal priorities.
        ranked.sort(key=lambda value: value[0])
        plan.course_order = tuple(identity for _, identity in ranked)
    return [by_id[identity] for identity in plan.course_order if identity in by_id]


capture_course_order = freeze_course_rows


def native_key(question):
    """Exact frozen question fields; queue indices and runtime marks are absent."""
    def value(field, default=''):
        return (question.get(field, default) if isinstance(question, dict)
                else getattr(question, field, default))
    return (value('content_id'), value('kind'), value('script'), value('prompt'),
            value('answer'), tuple(value('options', ())), value('audio_text'),
            tuple(value('accepted_answers', ())))


def native_priority(store, sid, question, initial_priority):
    return frozen_priority(store, ('native', sid), native_key(question), initial_priority)


def freeze_native_order(store, sid, ordered_rows):
    """Freeze an already ordered full session without rewriting its indices.

    Capture ready, future, blocked and parked entries together. Subsequent
    Each original occurrence keeps its rank, even when identical questions
    have already been consumed. Call remap_native_order only after committing
    a session reordering; a dry-run projection cannot change this identity map.
    """
    rows = list(ordered_rows)
    if finished(store):
        return []
    if not active(store):
        return rows
    plan = store._practice_run_plan
    if sid not in plan.native_orders:
        if not collecting(store):
            return []
        positions = {}
        for rank, (index, question) in enumerate(rows):
            if type(index) is not int or index < 0 or index in positions:
                raise ValueError('Native order needs distinct nonnegative indices')
            positions[index] = (native_key(question), rank)
        plan.native_orders[sid] = tuple(native_key(question) for _, question in rows)
        plan.native_positions[sid] = positions
        return rows
    positions = plan.native_positions.get(sid, {})
    used, admitted = set(), []
    for row in rows:
        index, question = row
        saved = positions.get(index)
        if index not in used and saved and saved[0] == native_key(question):
            admitted.append((saved[1], row))
            used.add(index)
    admitted.sort(key=lambda entry: entry[0])
    return [row for _, row in admitted]


def remap_native_order(store, sid, remap):
    """Follow a committed old-index -> new-index permutation, without new IDs.

    Unmapped prefix entries stay put. Validate the whole replacement before
    mutating memory, so a failed or conflicting mapping leaves the plan intact.
    This performs no database writes and must not run on prepare dry-runs.
    """
    if not active(store):
        return
    positions = store._practice_run_plan.native_positions.get(sid)
    if positions is None:
        return
    if (not isinstance(remap, dict)
            or any(type(old) is not int or old < 0 or type(new) is not int or new < 0
                   for old, new in remap.items())):
        raise ValueError('Invalid native order remapping')
    updated = {}
    for index, identity in positions.items():
        destination = remap.get(index, index)
        if destination in updated:
            raise ValueError('Native order remapping overlaps another occurrence')
        updated[destination] = identity
    store._practice_run_plan.native_positions[sid] = updated


def promote_initial(store, *, course_id=None, session_id=None, question=None):
    """Protect the initial teaching head before sealing, never add a new head.

    course_id is its frozen question ID. Native teaching probes may return a
    reordered preview index, so match its earliest frozen semantic occurrence.
    Remaining instance ranks stay intact, including identical later questions.
    """
    if not collecting(store):
        return False
    return _to_front(store._practice_run_plan, course_id, session_id, question, lambda positions: -1) is not None


def promote(store, *, course_id=None, session_id=None, question=None):
    """Move an entry ALREADY registered in this active round to the front.

    The effect of promote_initial (front of its lane's frozen order, cross-lane
    frozen priority (1, 0)), also after sealing. Never adds an entry: False
    when it is not registered or no round is active. The plan remembers the
    promoted entry (promoted / clear_promoted); RoundSnapshot carries it.
    """
    if not active(store):
        return False
    plan = store._practice_run_plan
    marker = _to_front(plan, course_id, session_id, question,
                       lambda positions: min([0, *(rank for _, rank in positions.values())]) - 1)
    if marker is None:
        return False
    plan.promoted = marker
    return True


def _to_front(plan, course_id, session_id, question, front_rank):
    """Shared mechanics of promote_initial and promote; the marker of the last entry moved, or None.

    course_id is its frozen question ID. Native teaching probes may return a
    reordered preview index, so match its earliest frozen semantic occurrence;
    ``front_rank(positions)`` gives it the rank that puts it first.
    """
    marker = None
    if course_id is not None and course_id in (plan.course_order or ()):
        plan.course_order = (course_id, *(identity for identity in plan.course_order
                                        if identity != course_id))
        plan.priorities[('cross-course', course_id)] = (1, 0)
        marker = ('course', course_id)
    if session_id is not None and question is not None:
        key = native_key(question)
        positions = plan.native_positions.get(session_id, {})
        matching = [(rank, index) for index, (candidate, rank) in positions.items()
                    if candidate == key]
        if matching:
            _, index = min(matching)
            positions[index] = (key, front_rank(positions))
            plan.priorities[('cross-kana', (session_id, key))] = (1, 0)
            marker = ('kana', session_id, key)
    return marker


def mark_dispatch(store, at):
    """Remember ``at`` as the active round's last dispatch (memory only; nothing without an active round)."""
    if active(store):
        store._practice_run_plan.last_dispatch_at = at


def last_dispatch(store):
    """The active round's last dispatch moment, or None (no active round, or none dispatched yet)."""
    return store._practice_run_plan.last_dispatch_at if active(store) else None


def promoted(store):
    """The entry promote() moved last in this active round, or None."""
    return store._practice_run_plan.promoted if active(store) else None


def clear_promoted(store):
    """Forget the promoted entry once its block is finished (its priority and place stay)."""
    if active(store):
        store._practice_run_plan.promoted = None


def promoted_native_index(store, session_id, key):
    """Current queue index of the promoted occurrence of ``key`` (its lowest rank), or None."""
    if not active(store):
        return None
    positions = store._practice_run_plan.native_positions.get(session_id, {})
    matching = [(rank, index) for index, (candidate, rank) in positions.items() if candidate == key]
    return min(matching)[1] if matching else None


def _archived_question(store, question_id):
    from .practice_archive import archived_question
    return archived_question(store, question_id)


def next_question_id(store, proposed_id, *, retired=None):
    """Avoid reusing a retired ID without inventing a learning attempt.

    A repeated proposal stays idempotent within this app round. No question,
    archive receipt, attempt count or scheduler state is written here.
    ``retired``: the caller's further test of a retired id (the learning
    store's: exchanged away by a replacement), counted like an archived one.
    """
    def gone(question_id):
        return _archived_question(store, question_id) or (retired is not None and retired(question_id))

    if not gone(proposed_id):
        return proposed_id
    plan = _plan(store, 'main')
    if isinstance(plan, AppRunPlan):
        allocated = plan.question_ids
    else:
        allocated = getattr(store, '_practice_round_question_ids', None)
        if allocated is None:
            allocated = {}
            store._practice_round_question_ids = allocated
    previous = allocated.get(proposed_id)
    if previous is None or gone(previous):
        suffix = ':round:' + uuid4().hex
        base = proposed_id if len(proposed_id) + len(suffix) <= 1024 else (
            'practice:' + sha256(proposed_id.encode('utf-8')).hexdigest())
        previous = base + suffix
        allocated[proposed_id] = previous
    return previous


def after_question_edit(store, original, replaced):
    """Keep frozen order for unrelated work. Ignore stale results for the edited question."""
    plans = getattr(store, "_practice_run_plans", None)
    for plan in (plans.values() if plans else [_plan(store)]):
        if not plan:
            continue
        if replaced and plan.course_order:
            old, new = replaced
            plan.course_order = tuple(new if qid == old else qid for qid in plan.course_order if qid != old or new)
            if plan.promoted == ('course', old):
                plan.promoted = ('course', new) if new else None
            if plan.recent_presentation and plan.recent_presentation[0] == old:
                plan.recent_presentation = None
            for lane in ("course", "cross-course"):
                prior = plan.priorities.pop((lane, old), None)
                if prior is not None and new:
                    plan.priorities[lane, new] = prior
        if plan.candidates and 'variant' in original:
            plan.candidates.invalidate_question(original)


_NEW_LEDGER = 'breadth.new_cards.v1'


def new_card_record(store):
    """Ignore a malformed optional checkpoint. Keep database errors visible."""
    import json
    try:
        value = store.get_setting(_NEW_LEDGER, None)
    except (json.JSONDecodeError, UnicodeError, TypeError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def saved_sitting(store):
    if _lane(store) == 'main' and hasattr(store, 'get_setting'):
        saved = new_card_record(store)
        if isinstance(saved, dict) and isinstance(saved.get('sitting'), dict):
            return saved
    return None


def new_card_snapshot(store, eligible, *, restart=False, checkpoint=None, preview=False, defer_all=False, active_members=None):
    # Membership is descriptive. Never turn a stored key into a scheduled question.
    if _lane(store) != 'main':
        return None
    current = frozenset((cid, ability) for cid, ability in eligible
                        if isinstance(cid, str) and cid and isinstance(ability, str) and ability)
    saved = None if restart else new_card_record(store)
    def pairs(field):
        return frozenset((row[0], row[1]) for row in saved.get(field, ())
                         if isinstance(row, list) and len(row) == 2 and all(isinstance(x, str) and x for x in row))
    if isinstance(saved, dict) and isinstance(saved.get('members'), list):
        members = pairs('members')
        later = pairs('later') if isinstance(saved.get('later'), list) else frozenset()
    else:
        # A review sitting never promotes additions from the next new-card group.
        members, later = (frozenset() if defer_all else current), frozenset()
    # The opening can defer some of the current set by learner preference.
    # Retain this exact split on initial save and on the transition to review.
    if active_members is not None:
        members = frozenset(active_members) & current
    later = (later | current) - members
    if preview:
        return members, later
    record = dict(members=[list(k) for k in sorted(members)], later=[list(k) for k in sorted(later)])
    # Membership and progress are one value in one settings transaction.
    if checkpoint is not None:
        record['sitting'] = checkpoint((members, later))
    if record != saved:
        store.set_setting(_NEW_LEDGER, record)
    return members, later


def close_new_cards(store):
    if _lane(store) == 'main' and new_card_record(store) is not None:
        store.set_setting(_NEW_LEDGER, None)
