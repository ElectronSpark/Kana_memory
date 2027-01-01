"""Rank fresh course units before constructing questions, keeping one WAL read view.

The worker owns its reader and fills one future per lesson. A future contains
only ordinary validated insert tuples. No proposed row enters a backup, and
UI reads never wait on work scheduled back to the UI loop.
"""
from __future__ import annotations

import asyncio
import json
from concurrent.futures import Future
from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from time import monotonic

from .answer_input import needs_text
from .read_only_lessons import retired_ability

PREFETCH_LESSONS = 24


class LessonPending(Exception):
    """An opening read may yield to Android instead of waiting on the UI thread."""


@dataclass
class Candidates:
    rows: dict = field(default_factory=dict)
    lessons: dict = field(default_factory=dict)
    requests: SimpleQueue = field(default_factory=SimpleQueue)
    built: dict = field(default_factory=dict)
    task: object = None
    quiet_until: list = field(default_factory=lambda: [0.0])
    defer_read: bool = False
    teaching_hint: str | None = None
    invalidated: set = field(default_factory=set)

    def invalidate_question(self, original):
        """Only the lesson reader knows which variant won. Check even late results."""
        from .question_delta import slot
        self.invalidated.add(slot(original))
        for qid, row in tuple(self.built.items()):
            if self._outdated(row):
                self.built.pop(qid)

    def _outdated(self, row):
        if not self.invalidated:
            return False
        from .question_delta import eligible, slot
        question = json.loads(row[3])
        return eligible(question) and slot(question) in self.invalidated

    def add(self, qid, unit, proposal):
        cid = unit["content_id"]
        self.rows[qid] = (cid, unit["unit_id"])
        self.lessons.setdefault(cid, Future())

    def subset(self, ids):
        return Candidates({qid: self.rows[qid] for qid in ids}, self.lessons, self.requests,
                          quiet_until=self.quiet_until, invalidated=self.invalidated)

    def yield_to_input(self):
        # Only unsolicited work pauses. A requested lesson always wakes the reader.
        self.quiet_until[0] = monotonic() + 1.65

    def result(self, qid):
        cid, _ = self.rows[qid]
        future = self.lessons[cid]
        if not future.done():
            self.requests.put(cid)
            if self.defer_read:
                # The policy may probe a second, teaching-only head. Ask
                # *after* the actual demand. This never consumes a candidate.
                hint, self.teaching_hint = self.teaching_hint, None
                if hint and hint != cid and not self.lessons[hint].done():
                    self.requests.put(hint)
                raise LessonPending(future)
        row = future.result().get(qid)
        return None if row and self._outdated(row) else row

    def contains(self, row):
        key = row["question_id"]
        if key not in self.rows:
            return True
        result = self.result(key)
        return (result is not None and (row["enabled"] is None or result[2] in row["enabled"])
                and not (row["no_text"] and needs_text(json.loads(result[3]))))

    def hint_teaching(self, ordered, intent):
        if intent:
            selected = intent["selected_entry_id"]
            for entry in intent["entries"]:
                if (entry["kind"] == "learning" and entry["content_id"] in self.lessons
                        and (selected is None or selected == entry["entry_id"])):
                    self.teaching_hint = entry["content_id"]
                    return
        for row in ordered:
            key = row["question_id"]
            if key in self.rows and not row["instruction_ready"]:
                self.teaching_hint = self.rows[key][0]
                break

    def prefetch_explicit(self, intent):
        """Request one lesson without accepting a question or changing order."""
        self.hint_teaching((), intent)
        if self.teaching_hint is not None:
            self.requests.put(self.teaching_hint)

    def question(self, learning, qid):
        if qid not in self.rows:
            return None
        row = self.result(qid)
        if row is None:
            return None
        self.built[qid] = row
        return _snapshot(row)

    def dispatch_rows(self, learning, kinds, unavailable, non_typing, ids):
        keys = self.rows if ids is None else {key: self.rows[key] for key in ids if key in self.rows}
        units = self.ordering_units(learning, keys)
        enabled = None if kinds is None else frozenset(kinds)
        for qid, (cid, uid) in keys.items():
            unit = units.get(uid)
            if (not unit or unit["suspended"] or unit["queue_reservation"] or cid in unavailable
                    or retired_ability(cid, unit["ability"])):
                continue
            yield dict(unit, question_id=qid, status="pending", draft_json="{}", result_json=None,
                       not_before_utc=None, snapshot_json="{}", kind=None, enabled=enabled, no_text=non_typing)

    def ordering_units(self, learning, keys):
        return {u["unit_id"]: u for u in learning.queries.dispatch_units(uid for _, uid in keys.values())}

    def units(self, learning, keys=None):
        cids = self.lessons if keys is None else (cid for cid, _ in keys.values())
        return {u["unit_id"]: dict(u) for u in learning.queries.queue_units(cids)
                if u["queue_pending"] is None}

    def inventory(self, learning):
        units = self.units(learning)
        result = {}
        for qid, (cid, uid) in self.rows.items():
            if uid in units and (row := self.result(qid)) is not None:
                result.setdefault(cid, []).append({**units[uid], **_snapshot(row)})
        return result

    def include_counts(self, learning, inventory, visible, counts, enabled, unavailable):
        no_text = learning.non_typing_only()
        for cid, rows in inventory.items():
            for row in rows:
                if retired_ability(cid, row["ability"]):
                    continue
                counts["pending"] += 1
                if row["queue_reservation"] or cid in unavailable or row["suspended"]:
                    continue
                if enabled is not None and row["kind"] not in enabled:
                    continue
                if no_text and needs_text(json.loads(row["snapshot_json"])):
                    counts["paused_text"] = counts.get("paused_text", 0) + 1
                    continue
                visible[row["question_id"]] = row


def _snapshot(row):
    return dict(zip(("question_id", "unit_id", "kind", "snapshot_json", "status", "draft_json", "result_json",
                     "created_at_utc", "not_before_utc", "exposure_group"), row, strict=True))


def pending(store):
    from .practice_round import _plan
    plan = _plan(store)
    return None if getattr(plan, "finished", False) else getattr(plan, "candidates", None)


def abandon(store, plan, batch):
    """Release a failed worker without replacing any later round or its draft."""
    if batch is None:
        return
    batch.requests.put(None)
    if batch.task is not None:
        if batch.task.done():
            if not batch.task.cancelled():
                batch.task.exception()
        else:
            batch.task.cancel()
    if plan.candidates is batch:
        plan.candidates = None
        from .practice_round import _plan, restart
        if _plan(store) is plan and not plan.finished:
            restart(store)


def commit_heads(learning):
    batch = pending(learning.store) if hasattr(learning, "store") else None
    if batch and batch.built:
        ids = learning.append_prepared_rows([batch.built[qid] for qid in batch.rows if qid in batch.built])
        for qid in ids:
            batch.rows.pop(qid)
            batch.built.pop(qid)


def _rank_inputs(learning, enabled, tables, batch):
    from .course_planning import review_id
    from .learning_questions import KIND_ABILITIES
    kinds = {KIND_ABILITIES[k]: k for k in enabled if k in KIND_ABILITIES}
    unavailable = learning.availability().unavailable_ids
    proposals = []
    for row in learning.queries.missing_course_units():
        cid, ability = row["content_id"], row["ability"]
        if ability not in kinds or cid in unavailable or retired_ability(cid, ability):
            continue
        proposals.append(dict(target_id=cid, ability=ability, kind=kinds[ability],
                              id=review_id(cid, ability, row["attempt_count"])))
    return learning.course_row_builder(proposals, batch, tables)


def _produce(content, progress, *, allocated, enabled, publish, refresh_history=None):
    from .course_line.queue import CourseQueueService, QueuePass
    from .learning_store import LearningStore
    from .material_qualification import bind_resources
    from .practice_worker import prepare_course_queue
    if not progress.begin_course_snapshot():
        return prepare_course_queue(content, progress, allocated=allocated, enabled=enabled,
                                    refresh_history=refresh_history)
    bind_resources(progress, repo=content)
    progress._practice_round_question_ids = allocated
    learning = LearningStore.reader(progress)
    service = CourseQueueService(progress, learning)
    batch = Candidates()
    try:
        from contextlib import nullcontext
        from .content_pack import course_shard_reads, foreground_course_reads
        with course_shard_reads(), learning.read_operation():
            tables = learning.exposure_tables()
            render = _rank_inputs(learning, enabled, tables, batch)
            publish((batch.subset(batch.rows), allocated.copy()))
            if batch.lessons:
                from .explicit_learning_start import active
                batch.prefetch_explicit(active(progress))
                # Verify the retirement index while the UI collects the two heads.
                from .learning_questions import practice_retirements
                with foreground_course_reads():
                    practice_retirements()
            if any(cid.startswith("word:") for cid in batch.lessons):
                # Independent of progress and the actual winner. Prepare the
                # immutable sound-choice index while the UI ranks both lanes.
                from .learning_questions import _word_pool
                _word_pool()
            facts = QueuePass(learning.queries)
            def plans(item, view):
                return service.question_plans(item, enabled_kinds=enabled, facts=view, refresh_history=refresh_history)
            remaining = dict.fromkeys(batch.lessons)
            filling = False
            background = iter(())
            finish_by = monotonic() + 45
            lookahead = 0
            def deadline():
                quiet = batch.quiet_until[0]
                return min(finish_by, quiet - 1.1 if lookahead else quiet)
            while remaining:
                progress._build_cancel_check()
                try:
                    # Warm the nearest few lessons in the reading pause. Avoid
                    # competing with the next tap for the whole catalogue.
                    delay = max(0, deadline() - monotonic())
                    cid = batch.requests.get(timeout=delay if filling else 5)
                    if isinstance(cid, tuple):
                        background = iter(cid)
                        lookahead = min(PREFETCH_LESSONS, len(cid))
                        filling = True
                        continue
                    if cid is None:
                        filling = True
                        continue
                except Empty:
                    filling = True
                    if monotonic() < deadline():
                        continue
                    cid = next(background, None) or next(iter(remaining))
                    lookahead = max(0, lookahead - 1)
                if cid not in remaining:
                    continue
                del remaining[cid]
                # At most two explicit opening requests populate the same
                # mapping used by the lesson and its subsequent grading.
                opening = not filling and len(batch.lessons) - len(remaining) <= 2
                with foreground_course_reads() if opening else nullcontext():
                    item = learning.get_item(cid)
                    facts.questions.clear()
                    service.queue_questions(item, plans_fn=plans, facts=facts)
                    prepared = render(facts.questions)
                    batch.lessons[cid].set_result({row[0]: row for row in prepared})
                if filling and batch.requests.empty():
                    # A short visit can end before the tail is complete.
                    # Save only a catalogue already used by a lesson.
                    from .learning_conditions import warm_reviewed_index
                    warm_reviewed_index(cached_only=True)
    except BaseException as error:
        for future in batch.lessons.values():
            if not future.done():
                future.set_exception(error)
        raise


async def start(repo, store, options, *, runner=None):
    if runner is None:
        from .practice_worker import run_in_background as runner
    loop = asyncio.get_running_loop()
    ready = loop.create_future()

    def publish(result):
        def accept():
            if not ready.done():
                ready.set_result(result)
        loop.call_soon_threadsafe(accept)

    task = asyncio.create_task(runner(repo, store, _produce, dict(options, publish=publish)))
    try:
        await asyncio.wait((ready, task), return_when=asyncio.FIRST_COMPLETED)
        if not ready.done():
            return task.result()
        batch, ids = ready.result()
        batch.task = task
        return batch, ids
    except BaseException:
        task.cancel()
        raise


async def fill_tail(app, plan):
    batch = plan.candidates
    store, repo = app.store, app.repo
    first = dict.fromkeys(batch.rows[key][0] for key in (plan.course_order or ()) if key in batch.rows)
    batch.yield_to_input()
    batch.requests.put(tuple(first))
    def current():
        return (app.store is store and app.repo is repo and pending(store) is batch
                and not store.in_transaction)

    # A ready prefix should already be durable before the next rating, so
    # selecting it doesn't invalidate the read projection midway through it.
    if not batch.task.done() and len(first) > PREFETCH_LESSONS:
        prefix = tuple(first)[:PREFETCH_LESSONS]
        for start in range(0, len(prefix), 8):
            group = prefix[start:start + 8]
            await asyncio.gather(*(asyncio.shield(asyncio.wrap_future(batch.lessons[cid])) for cid in group))
            if current() and not batch.task.done():
                _publish(app.learning_store, plan, batch, set(group))
    await asyncio.shield(batch.task)
    if current() and _publish(app.learning_store, plan, batch):
        plan.candidates = None


def _publish(learning, plan, batch, prefix=None):
    store = learning.store
    revision = store.read_revision()
    keys = batch.rows if prefix is None else {k: v for k, v in batch.rows.items() if v[0] in prefix}
    units = batch.ordering_units(learning, keys)
    rows = []
    absent = set()
    for key, (cid, uid) in keys.items():
        candidate = batch.result(key)
        unit = units.get(uid)
        snapshot = json.loads(candidate[3]) if candidate is not None else {}
        if (candidate is None or unit is None or unit["queue_reservation"]
                or str(snapshot.get("enrolled_revision", snapshot.get("revision"))) != unit["queue_revision"]):
            absent.add(key)
            continue
        rows.append(candidate)
    if learning.append_prepared_rows(rows, expected_revision=revision) is None:
        return False
    if plan.course_order is not None and absent:
        plan.course_order = tuple(key for key in plan.course_order if key not in absent)
    for key in tuple(keys):
        batch.rows.pop(key)
        batch.built.pop(key, None)
    return True
