"""Bounded, read-only evidence for private material selection; never enrollment."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from ..content_availability import Catalogue, AVAILABLE, content_availability
from ..content_library_service import registry_for_availability
from ..learning_dependencies import dependencies_of
from ..material_review import presentation_fingerprint, reviewed_item
from ..personal_content_versions import GENERATION, head_key
from ..personal_content_compensation import hold_key
from .coverage import dependency_report
from .production import MAX_TARGETS, text

MAX_NODES = 128
MAX_EDGES = 48
REQUIRED = {"word": ("understanding", "reading"), "grammar": ("understanding",)}


def _personal(store, cid, kind="lesson"):
    # Exact head/hold lookups only; no all-head or all-question scan.
    key = head_key(cid, kind)
    return bool(store.get_setting(key, None) or store.get_setting(hold_key(key), None))


def _progress(learning, item):
    cid = item["id"]
    result = {"enrolled": False, "shown_abilities": [], "practice_ready_abilities": [],
              "independent_abilities": [], "available": False, "mastery": "not_estimated", "reasons": []}
    if learning is None:
        result["reasons"].append("learning_evidence_missing")
        return result
    store, query = learning.store, learning.queries
    row = query.course_row(cid)
    if row is None:
        result["reasons"].append("not_enrolled")
        return result
    result["enrolled"] = True
    if _personal(store, cid):
        result["reasons"].append("personal_revision_or_hold")
        return result
    saved = json.loads(row["content_json"])
    if any(saved.get(k) for k in ("personal_revision", "personal_question_versions", "personal_prerequisites", "personal_content_unavailable")):
        result["reasons"].append("personal_revision_or_hold")
        return result
    if (row["revision"] != item.get("revision")
            or presentation_fingerprint(reviewed_item(saved)) != presentation_fingerprint(item)):
        result["reasons"].append("teaching_revision_mismatch")
        return result
    required = REQUIRED.get(item.get("family"), ())
    if not required:
        result["reasons"].append("unsupported_evidence_family")
        return result
    answers = (query.word_background_answers([cid]) if item["family"] == "word"
               else query.grammar_background_answers([cid])).get(cid, ())
    generation = store.get_setting(GENERATION, 0)
    scope_verified = type(generation) is int and generation == 0
    for ability in required:
        from ..read_only_lessons import retired_ability
        if retired_ability(cid, ability):
            result["reasons"].append("retired_ability:" + ability)
            continue
        unit = query.enrolled_unit(cid, ability)
        if unit is None:
            continue
        instruction = learning.ability_instruction_row(cid, ability)
        if instruction and (instruction["revision"] != item["revision"] or
                presentation_fingerprint(reviewed_item(json.loads(instruction["content_json"]))) != presentation_fingerprint(item)):
            result["reasons"].append("scope_revision_mismatch:" + ability)
            continue
        if instruction and json.loads(instruction["checkpoint_json"]).get("instruction_exposed_at_utc"):
            result["shown_abilities"].append(ability)
        if unit["suspended"]:
            result["reasons"].append("suspended:" + ability)
            continue
        if unit["instruction_ready"]:
            result["practice_ready_abilities"].append(ability)
        if ability not in answers:
            continue
        if not scope_verified:
            # Existing personal heads are keyed by owner ID, not question scope.
            # Do not scan all heads or infer that another attempt is unchanged.
            result["reasons"].append("personal_question_scope_unknown:" + ability)
            continue
        # Background queries use insertion order. Also veto a newer-in-time
        # miss/hint, or a personal revision of the actual evidence question.
        latest = query.latest_primary_event(unit["unit_id"])
        if latest is None or latest["outcome"] != "correct" or latest["assisted"] or (latest["rating"] or 0) <= 1:
            continue
        # The existing success projection selects by insertion order. This one
        # indexed point query prevents a restored out-of-order event from
        # borrowing another event's qualification. Never read the full history.
        inserted = query.last_inserted_primary_event_id(unit["unit_id"])
        if inserted is None or inserted != latest["event_id"]:
            result["reasons"].append("chronology_ambiguous:" + ability)
            continue
        if not query.contribution_valid("course:" + latest["event_id"], cid, ability):
            continue
        question = learning.get_question(latest["question_id"], _assessed=False)
        if (not question or question.get("target_id") != cid or question.get("revision") != item["revision"]
                or question.get("personal_rubric") or _personal(store, latest["question_id"], "question")):
            result["reasons"].append("question_evidence_unavailable:" + ability)
            continue
        result["independent_abilities"].append(ability)
    result["available"] = set(required).issubset(result["independent_abilities"])
    if not result["available"]:
        result["reasons"].append("independent_background_incomplete")
    return result


def _selection_snapshot(target_ids, learning=None, *, lookup=None, catalogue=None, max_nodes=MAX_NODES):
    """A fresh operation-local snapshot, restricted to the target closure.

    Words require understanding plus reading, rules require comprehension,
    matching course_planning.listening_background. This is selection evidence,
    not an FSRS/mastery estimate or a replacement for the formal admission gate.
    """
    if (not isinstance(target_ids, (list, tuple)) or not 1 <= len(target_ids) <= MAX_TARGETS
            or any(not isinstance(cid, str) for cid in target_ids) or len(set(target_ids)) != len(target_ids)
            or type(max_nodes) is not int or not 1 <= max_nodes <= MAX_NODES):
        raise ValueError("选材目标或先修读取范围无效。")
    for cid in target_ids:
        text(cid, 256)
    if lookup is None:
        from ..learning_content import learning_item_view
        lookup = learning_item_view
    items, graph, blocked, seen = {}, {}, {}, set()
    todo = list(reversed(target_ids))
    while todo and len(seen) < max_nodes:
        cid = todo.pop()
        if cid in seen:
            continue
        seen.add(cid)
        item = lookup(cid)
        if not item or item.get("id") != cid:
            blocked[cid] = ["catalog_missing_or_redirected"]
            continue
        items[cid] = item
        try:
            raw = item.get("depends_on", [])
            if not isinstance(raw, (list, tuple)) or len(raw) > MAX_EDGES:
                raise ValueError("invalid_or_too_many_dependencies")
            deps = dependencies_of(item)
            for dep in deps:
                text(dep, 256)
        except ValueError:
            blocked[cid] = ["invalid_prerequisites"]
            continue
        graph[cid] = deps
        todo.extend(reversed([dep for dep in deps if dep not in seen]))
    truncated = sorted(set(todo) - seen)
    registry = registry_for_availability(learning.store) if learning is not None else None
    if catalogue is None:
        from ..content_pack import effective_catalogue
        catalogue = Catalogue(ids=frozenset(items), dependencies=graph, effective=effective_catalogue())
    states, available = {}, set()
    for cid in sorted(seen):
        item = items.get(cid)
        reasons = list(blocked.get(cid, ()))
        if item:
            # A replacement is not necessarily a prerequisite in this closure.
            # Any declared retirement is not an active target; do not need a
            # global ID set or borrow a replacement's progress.
            if catalogue.replaced_by(cid)[0]:
                reasons.append("catalog_retired")
            if registry is None:
                reasons.append("library_registry_missing")
            elif content_availability(catalogue, registry, {"content_id": cid, "depends_on": graph.get(cid, [])}) != AVAILABLE:
                reasons.append("catalog_unavailable")
            if item.get("unavailable") or item.get("personal_content_unavailable") or item.get("personal_withdrawal_id"):
                reasons.append("content_unavailable")
        if reasons or item is None:
            graph.pop(cid, None)  # Not a vacuously ready leaf.
            states[cid] = {"available": False, "reasons": reasons, "mastery": "not_estimated"}
            continue
        state = _progress(learning, item)
        # A personal/saved revision cannot borrow the public dependency graph.
        if (any(r in state["reasons"] for r in ("personal_revision_or_hold", "teaching_revision_mismatch"))
                or any(r.startswith(("suspended:", "scope_revision_mismatch:")) for r in state["reasons"])):
            graph.pop(cid, None)
        states[cid] = state
        if state["available"]:
            available.add(cid)
    return {"version": 1, "policy": "independent-background-v1", "target_ids": list(target_ids),
            "prerequisites": graph, "available_ids": sorted(available), "states": states,
            "familiarity": {cid: float(cid in available) for cid in target_ids},
            "checks": dependency_report(target_ids, graph, available), "truncated_ids": truncated,
            "visited_count": len(seen), "persistent_changes": False}


class _FreshStore:
    """Minimal projection facade, with no schema setup or write methods."""
    def __init__(self, db):
        from ..study_queries import StudyQueries
        self._reader = db
        self.queries = StudyQueries(db)

    @property
    def _db(self):
        """LearningStore.reader expects the worker's connection for schema checks.

        Only expose the query-only handle owned by this snapshot. It has a
        read allowlist and is closed when the selection pass ends.
        """
        return self._reader

    def get_setting(self, key, default=None):
        row = self._reader.execute("SELECT value_json FROM app_setting WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def read_revision(self):
        return self._reader.total_changes, self._reader.execute("PRAGMA data_version").fetchone()[0]


@contextmanager
def _fresh_learning(learning):
    """Do not inherit an external unexhausted cursor's pinned WAL snapshot."""
    from ..learning_store import LearningStore
    if learning.store.in_transaction:
        raise ValueError("学习记录正在写入，请稍后重新选材。")
    filename = learning.store.queries.main_database_filename()
    if not filename:
        raise ValueError("暂无法取得独立只读学习记录，请稍后重新选材。")
    db = sqlite3.connect(Path(filename).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.2,
                         isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
        db.set_authorizer(lambda action, name, *_: sqlite3.SQLITE_OK if action in allowed or
                          action == sqlite3.SQLITE_PRAGMA and name == "data_version" else sqlite3.SQLITE_DENY)
        yield LearningStore.reader(_FreshStore(db))
    finally:
        db.close()


def selection_snapshot(target_ids, learning=None, *, lookup=None, catalogue=None, max_nodes=MAX_NODES):
    """Fresh read-only evidence; no inherited cursor, writer lock or profile scan."""
    if learning is None:
        return _selection_snapshot(target_ids, None, lookup=lookup, catalogue=catalogue, max_nodes=max_nodes)
    try:
        with _fresh_learning(learning) as fresh:
            for _ in range(2):
                original_revision, revision = learning.store.read_revision(), fresh.store.read_revision()
                result = _selection_snapshot(target_ids, fresh, lookup=lookup, catalogue=catalogue, max_nodes=max_nodes)
                if (not learning.store.in_transaction and learning.store.read_revision() == original_revision
                        and fresh.store.read_revision() == revision):
                    result["evidence_source"] = "fresh_readonly_connection"
                    return result
    except (sqlite3.Error, RuntimeError) as exc:
        raise ValueError("只读学习证据暂不可用，请稍后重新选材。") from exc
    raise ValueError("学习记录正在变化，请稍后重新选材。")
