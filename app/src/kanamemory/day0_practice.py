"""Same-day interactive reinforcement practice for newly learned course abilities (2026-11-30).

Strengthens Day-0 retention depth using real interactive course questions on
the normal ``learning_question`` page — without altering FSRS parameters,
auxiliary evidence weights, stored ``due_at_utc``, database schema, or
re-introducing the retired ``practice_deck`` self-check page.

Rules:
- Eligible abilities: taught within the last 24 hours (probe-first flow, via
  ``guided_at_utc`` or probe-Again ``instruction_exposed_at_utc``), graduated
  out of FSRS initial learning steps (``state == State.Review``, ``due > now``,
  ``last_review`` within 24 hours), not suspended, not retired, and available.
- Target depth: ``DAY0_TARGET_PASSES`` (2) unassisted correct interactive
  reinforcement answers after FSRS graduation (4+ real Day-0 answers total),
  capped at ``DAY0_MAX_ATTEMPTS`` (6).
- Spacing: ``+15 min`` for pass #1, ``+30 min`` for pass #2, and ``+3 min``
  after a wrong / revealed / assisted attempt (always respecting the 60 s
  lesson exposure cooldown).
- Persistence: each answer calls ``LearningStore.record_practice_exposure``
  with ``event_id = "practice:day0:<uuid>"`` (``role="exposure", eligible=0``),
  surviving restarts and backup validation with zero FSRS/schema changes.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
import json
from uuid import uuid4

from fsrs import Card, State

EVENT_PREFIX = "practice:day0:"
TAUGHT_WINDOW = timedelta(hours=24)
DAY0_TARGET_PASSES = 2
DAY0_MAX_ATTEMPTS = 6
DAY0_PASS_GAPS = (timedelta(minutes=15), timedelta(minutes=30))
DAY0_RETRY_GAP = timedelta(minutes=3)
LESSON_COOLDOWN = timedelta(seconds=60)
HEADER_TEMPLATE = "当日加强 · {title}"


def is_day0_question(question) -> bool:
    """Whether ``question`` (dict or question_id string) is an in-memory Day-0 reinforcement question."""
    if isinstance(question, dict):
        return bool(question.get("day0_practice")) or str(question.get("id", "")).startswith(EVENT_PREFIX)
    return isinstance(question, str) and question.startswith(EVENT_PREFIX)


def _instant(value) -> datetime | None:
    if not value:
        return None
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def day0_ready_at(
    taught_at: datetime | None,
    last_rated: datetime | None,
    due: datetime | None,
    *,
    in_step: bool,
    passes: int,
    attempts: int,
    last_attempt_at: datetime | None,
    last_attempt_passed: bool,
    lesson_exposed_at: datetime | None,
    now: datetime,
) -> datetime | None:
    """Pure schedule rule: when a newly taught ability's next Day-0 reinforcement is ready, or None."""
    if taught_at is None or not (timedelta(0) <= now - taught_at < TAUGHT_WINDOW):
        return None
    if last_rated is None or not (timedelta(0) <= now - last_rated < TAUGHT_WINDOW):
        return None
    if in_step or (due is not None and due <= now):
        return None
    if passes >= DAY0_TARGET_PASSES or attempts >= DAY0_MAX_ATTEMPTS:
        return None
    anchor = max(t for t in (last_rated, last_attempt_at) if t is not None)
    if attempts > 0 and not last_attempt_passed:
        gap = DAY0_RETRY_GAP
    else:
        gap = DAY0_PASS_GAPS[min(passes, len(DAY0_PASS_GAPS) - 1)]
    ready = anchor + gap
    if lesson_exposed_at is not None:
        ready = max(ready, lesson_exposed_at + LESSON_COOLDOWN)
    return ready


def _teaching_marks(store, now: datetime, scope) -> tuple[dict, dict]:
    """Read teaching marks and latest exposure instants within TAUGHT_WINDOW."""
    queries = store.teaching_queries
    marks: dict[tuple[str, str | None], tuple[datetime, bool]] = {}
    exposed: dict[str, datetime] = {}
    for row in queries.instruction_rows(queries.ability_states()):
        cid = row["content_id"]
        if scope is not None and cid not in scope:
            continue
        raw_cp = row["checkpoint_json"] or "{}"
        cp = json.loads(raw_cp)
        for key in ("feedback_exposed_at_utc", "instruction_exposed_at_utc"):
            at = _instant(cp.get(key))
            if at is not None and (cid not in exposed or at > exposed[cid]):
                exposed[cid] = at
        guided = _instant(row["guided_at_utc"])
        taught = None
        via_guided = False
        if guided is not None and now - TAUGHT_WINDOW < guided <= now:
            taught, via_guided = guided, True
        else:
            inst = _instant(cp.get("instruction_exposed_at_utc"))
            if inst is not None and now - TAUGHT_WINDOW < inst <= now:
                taught, via_guided = inst, False
        if taught is None:
            continue
        key = (cid, dict(row).get("instruction_scope"))
        prev = marks.get(key)
        if prev is None or taught > prev[0]:
            marks[key] = (taught, via_guided)
    return marks, exposed


def _day0_exposures(store, since: datetime) -> dict[tuple[str, str], list[dict]]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in store.teaching_queries.day0_exposures(since):
        at = _instant(row["at"])
        if at is None:
            continue
        grouped.setdefault((row["target_id"], row["ability"]), []).append({
            "at": at,
            "kind": row["kind"] or "",
            "variant": row["variant"],
            "outcome": row["outcome"] or "",
            "assisted": bool(row["assisted"]),
        })
    return grouped


def _first_formal_rating(store, unit_id: str) -> int | None:
    return store.teaching_queries.first_primary_rating(unit_id)


def _build_reinforcement_question(
    store,
    learning_store,
    item: dict,
    unit: dict,
    *,
    enabled_kinds: tuple[str, ...],
    system_japanese: bool,
    pass_facts,
    recent_pairs: list[tuple[str, int | None]],
):
    from .answer_input import available
    from .assessment_policy import assessment_decision
    from .course_planning import selectable_kinds
    from .learning_questions import build_learning_question, practice_templates, retired_practice_variants

    kinds = selectable_kinds(
        item,
        unit["ability"],
        enabled_kinds=enabled_kinds,
        queries=store.queries,
        learning_store=learning_store,
        system_japanese_input=system_japanese,
        unit_state=unit,
        facts=pass_facts,
    )
    if not kinds:
        return None
    templates = practice_templates(item)
    from .question_delta import for_pass, for_practice
    overrides = for_pass(store, pass_facts)
    retired = retired_practice_variants(item, templates)
    seen_kinds = [k for k, _ in recent_pairs]
    seen_pairs = set(recent_pairs)
    last_kind = seen_kinds[-1] if seen_kinds else None
    ordered_kinds = sorted(kinds, key=lambda k: (k == last_kind, seen_kinds.count(k), k))
    fallback = None
    for kind in ordered_kinds:
        variants_list = templates.get(kind) if isinstance(templates, dict) else None
        count = len(variants_list) if isinstance(variants_list, list) and variants_list else 1
        variants = sorted(range(count), key=lambda v: ((kind, v) in seen_pairs, v))
        for variant in variants:
            if (kind, variant) in retired:
                continue
            try:
                q = build_learning_question(item, kind, variant=variant, templates=templates)
            except (ValueError, KeyError, TypeError):
                continue
            q = for_practice(q, overrides)
            if (not q or not assessment_decision(item, q, store=store)["assessment_eligible"]
                    or not available(q, system_japanese=system_japanese)):
                continue
            if (kind, variant) not in seen_pairs:
                return q
            if fallback is None:
                fallback = q
    return fallback


def _recent_hard_marks(store, now: datetime, scope) -> dict[str, tuple[str, datetime]]:
    """Read units formally rated Hard (2) within TAUGHT_WINDOW: unit_id -> (content_id, hard_at)."""
    reader = getattr(store.teaching_queries, "recent_hard_units", None)
    if not callable(reader):
        return {}
    marks: dict[str, tuple[str, datetime]] = {}
    for row in reader(now - TAUGHT_WINDOW):
        cid = row["content_id"]
        if scope is not None and cid not in scope:
            continue
        at = _instant(row["at"])
        if at is None or not (timedelta(0) <= now - at < TAUGHT_WINDOW):
            continue
        marks[row["unit_id"]] = (cid, at)
    return marks


def _first_formal_ratings(store, unit_ids: Iterable[str]) -> dict[str, int | None]:
    ids = sorted({uid for uid in unit_ids if uid})
    if not ids:
        return {}
    result: dict[str, int | None] = {uid: None for uid in ids}
    db = getattr(store, "_db", None)
    if db is not None:
        # One indexed query over candidate units instead of N per-unit queries.
        for start in range(0, len(ids), 400):
            chunk = ids[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"SELECT unit_id, rating FROM learning_event "
                f"WHERE unit_id IN ({marks}) AND role='primary' "
                f"ORDER BY unit_id, occurred_at_utc, rowid",
                chunk,
            ).fetchall()
            for row in rows:
                uid = row["unit_id"]
                if result.get(uid) is None:
                    result[uid] = row["rating"]
        return result
    for uid in ids:
        result[uid] = _first_formal_rating(store, uid)
    return result


def _candidate_units_by_content(store, learning_store, cids: list[str]) -> dict[str, list[dict]]:
    """Batch-load unsuspended reviewed units for candidate content IDs in one SQL round-trip."""
    db = getattr(store, "_db", None)
    if db is None:
        grouped: dict[str, list[dict]] = {}
        for cid in cids:
            item = learning_store.get_item(cid)
            if item:
                grouped[cid] = [u for u in (item.get("units") or ()) if u and not u["suspended"] and u["review_count"]]
        return grouped
    grouped = {}
    for start in range(0, len(cids), 400):
        chunk = cids[start:start + 400]
        marks = ",".join("?" for _ in chunk)
        rows = db.execute(
            f"SELECT * FROM learning_unit WHERE content_id IN ({marks}) "
            f"AND suspended=0 AND review_count>0 ORDER BY content_id, unit_id",
            chunk,
        ).fetchall()
        for row in rows:
            unit = dict(row)
            grouped.setdefault(unit["content_id"], []).append(unit)
    return grouped


def next_day0_practice_head(
    store,
    learning_store,
    enabled_kinds: Iterable[str],
    now: datetime,
    *,
    scope: frozenset[str] | set[str] | None = None,
) -> dict | None:
    """Return the highest-priority ready Day-0 / post-Hard interactive reinforcement head, or None."""
    enabled = tuple(enabled_kinds or ())
    if not enabled or not store.queries.has_course_table():
        return None
    marks, exposed = _teaching_marks(store, now, scope)
    hard_marks = _recent_hard_marks(store, now, scope)
    if not marks and not hard_marks:
        return None
    from .answer_input import system_japanese_enabled
    from .arrangement.sources.recent import RecentFirsts, last_rated
    from .course_planning import PassFacts, known_ids
    from .learning_probe import LessonView, next_probe_available
    from .read_only_lessons import retired_ability

    unavailable = learning_store.availability().unavailable_ids
    candidate_cids = sorted(
        ({content_id for content_id, _ in marks} | {cid for cid, _ in hard_marks.values()}) - unavailable
    )
    if not candidate_cids:
        return None
    since = min([*(at for at, _ in marks.values()), *(at for _, at in hard_marks.values())])
    units_by_cid = _candidate_units_by_content(store, learning_store, candidate_cids)
    all_units = [u for units in units_by_cid.values() for u in units]
    if not all_units:
        return None

    day0_map = _day0_exposures(store, since)
    firsts = RecentFirsts(store)
    # Prime all candidate unit first-rating timestamps in one batched query instead of per-unit seeks.
    firsts.prime(u["unit_id"] for u in all_units)
    need_first_rating = [
        u["unit_id"]
        for u in all_units
        if (m := (marks.get((u["content_id"], u["ability"])) or marks.get((u["content_id"], None)))) is not None
        and not m[1]
    ]
    first_ratings = _first_formal_ratings(store, need_first_rating)
    formal_kinds: dict[tuple[str, str], list[tuple[str, int | None]]] = {}
    for row in store.teaching_queries.formal_course_answers_since(since):
        formal_kinds.setdefault((row["content_id"], row["ability"]), []).append((row["kind"] or "", None))

    candidates = []
    for cid in candidate_cids:
        for unit in units_by_cid.get(cid, ()):
            ability = unit["ability"]
            if retired_ability(cid, ability):
                continue
            taught_at = None
            mark = marks.get((cid, ability)) or marks.get((cid, None))
            if mark is not None:
                mark_at, via_guided = mark
                first = firsts.first(unit["unit_id"])
                if first is not None and (
                    (via_guided and first >= mark_at)
                    or (not via_guided and first_ratings.get(unit["unit_id"]) == 1)
                ):
                    taught_at = mark_at
            hard_entry = hard_marks.get(unit["unit_id"])
            hard_at = hard_entry[1] if hard_entry is not None else None
            if taught_at is None and hard_at is None:
                continue
            anchor_at = max(t for t in (taught_at, hard_at) if t is not None)
            raw_state = unit.get("scheduler_state") or (
                json.loads(unit["scheduler_state_json"]) if unit.get("scheduler_state_json") else None
            )
            if not isinstance(raw_state, dict):
                continue
            card = Card.from_dict(raw_state)
            in_step = card.last_review is not None and card.state in (State.Learning, State.Relearning)
            last_at = last_rated(unit)
            entries = [e for e in day0_map.get((cid, ability), ()) if e["at"] >= anchor_at]
            passes = sum(1 for e in entries if e["outcome"] == "correct" and not e["assisted"])
            attempts = len(entries)
            last_entry = entries[-1] if entries else None
            # Cheap pure-Python pre-check before touching scheduled_question_due / LessonView / get_item.
            ready = day0_ready_at(
                anchor_at,
                last_at,
                None,
                in_step=in_step,
                passes=passes,
                attempts=attempts,
                last_attempt_at=last_entry["at"] if last_entry else None,
                last_attempt_passed=bool(last_entry and last_entry["outcome"] == "correct" and not last_entry["assisted"]),
                lesson_exposed_at=exposed.get(cid),
                now=now,
            )
            if ready is None or ready > now:
                continue
            due_iso = learning_store.scheduled_question_due(unit, {}, now)
            due_at = _instant(due_iso)
            if due_at is not None and due_at <= now:
                continue
            recent_pairs = [
                *formal_kinds.get((cid, ability), ()),
                *((e["kind"], e["variant"]) for e in entries),
            ]
            candidates.append((passes, ready, cid, ability, unit, recent_pairs))

    if not candidates:
        return None
    candidates.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))
    system_japanese = bool(system_japanese_enabled(store))
    views: dict[str, LessonView] = {}
    items: dict[str, dict | None] = {}
    known = None
    pass_facts = PassFacts(store.queries)
    for _, _, cid, ability, unit, recent_pairs in candidates:
        if cid not in views:
            views[cid] = LessonView(learning_store, cid)
        view = views[cid]
        if view.probing and view.track == "word":
            if known is None:
                known = known_ids(store.queries)
            if next_probe_available(
                learning_store, view, ability,
                enabled_kinds=list(enabled), known=known, system_japanese=system_japanese,
            ):
                continue
        if cid not in items:
            items[cid] = learning_store.get_item(cid)
        item = items[cid]
        if not item:
            continue
        q = _build_reinforcement_question(
            store,
            learning_store,
            item,
            unit,
            enabled_kinds=enabled,
            system_japanese=system_japanese,
            pass_facts=pass_facts,
            recent_pairs=recent_pairs,
        )
        if q is None:
            continue
        q = dict(q)
        q["id"] = f"{EVENT_PREFIX}{uuid4().hex}"
        q["day0_practice"] = True
        return {
            "content": item,
            "question": q,
            "draft": {},
            "result": None,
            "type": "question",
            "stage": "check",
            "day0_practice": True,
        }
    return None
