"""Atomic removal of selected study-path items and their learner records.

Removes chosen learning lessons, kana script entries, or reading references
from the study plan and clears their stored progress/review history in one
transaction while preserving every other item and every backup/restore
invariant.
"""
from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
import json
from typing import Any

from .domain import CONTENT_CONTROLS_SETTING, WORD_SKILLS
from .kana_learning_intro import KANA_INTRO_SETTING
from .study_routes import CORE_ROUTE_ID, ROUTES_SETTING


def _chunks(values: Collection[str], size: int = 400):
    items = list(values)
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _table_exists(db, name: str) -> bool:
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _get_setting(db, key: str):
    row = db.execute("SELECT value_json FROM app_setting WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row is not None else None


def _put_setting(db, key: str, value: Any) -> None:
    db.execute(
        "INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
        (key, json.dumps(value, ensure_ascii=False, allow_nan=False)),
    )


def _prune_explicit_start(db, removed_eids: set[str], learning_cids: set[str], kana_pairs: set[tuple[str, str]]) -> None:
    from . import explicit_learning_start as els

    raw = _get_setting(db, els.SETTING)
    if raw is None:
        return
    try:
        value = els.validate(raw)
    except ValueError:
        db.execute("DELETE FROM app_setting WHERE key=?", (els.SETTING,))
        return

    def keep_entry(entry: dict) -> bool:
        if entry["entry_id"] in removed_eids:
            return False
        if entry["kind"] == "learning" and entry["content_id"] in learning_cids:
            return False
        if entry["kind"] == "kana" and (entry["content_id"], entry["script"]) in kana_pairs:
            return False
        return True

    def clean_request(req: dict) -> dict | None:
        entries = [entry for entry in req["entries"] if keep_entry(entry)]
        if not entries:
            return None
        kept_ids = {entry["entry_id"] for entry in entries}
        selected = req["selected_entry_id"]
        if selected is not None and selected not in kept_ids:
            return None
        return {
            "version": 1,
            "action_id": req["action_id"],
            "created_at_utc": req["created_at_utc"],
            "entries": entries,
            "selected_entry_id": selected,
        }

    primary = clean_request(value)
    pending = clean_request(value["pending_start"]) if value.get("version") == 2 else None
    if primary is None and pending is None:
        db.execute("DELETE FROM app_setting WHERE key=?", (els.SETTING,))
        return
    if primary is None:
        updated = pending
    elif pending is None:
        updated = primary
    elif primary["selected_entry_id"] is not None and len(primary["entries"]) == 1:
        updated = {**primary, "version": 2, "pending_start": pending}
    else:
        updated = primary
    try:
        _put_setting(db, els.SETTING, els.validate(updated))
    except ValueError:
        db.execute("DELETE FROM app_setting WHERE key=?", (els.SETTING,))


def _prune_review_filter(db, removed_members: set[str]) -> None:
    if not removed_members:
        return
    from .arrangement.settings import REVIEW_FILTER_KEY

    raw = _get_setting(db, REVIEW_FILTER_KEY)
    if not isinstance(raw, dict) or not raw.get("excluded_members"):
        return
    kept = [m for m in raw["excluded_members"] if m not in removed_members]
    if len(kept) == len(raw["excluded_members"]):
        return
    updated = dict(raw)
    if kept:
        updated["excluded_members"] = kept
    else:
        updated.pop("excluded_members", None)
    _put_setting(db, REVIEW_FILTER_KEY, updated)


def _prune_retention_for_course(db, learning_cids: set[str], unit_ids: set[str],
                                question_ids: set[str], event_ids: set[str]) -> None:
    if not learning_cids and not unit_ids and not question_ids and not event_ids:
        return
    dead_episodes: set[str] = set()
    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB 'retention_check_v[12]:*'"
    ).fetchall():
        data = json.loads(raw)
        entries = data.get("entries") or ()
        touched = any(
            (e.get("course_question_id") in question_ids)
            or ((e.get("question") or {}).get("target_id") in learning_cids)
            or (e.get("anchor_event_id") in event_ids)
            for e in entries if isinstance(e, dict)
        )
        if touched:
            ep_id = data.get("id")
            if isinstance(ep_id, str) and ep_id:
                dead_episodes.add(ep_id)
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    if dead_episodes:
        active = _get_setting(db, "retention_active_v2")
        if active in dead_episodes:
            db.execute("DELETE FROM app_setting WHERE key='retention_active_v2'")
        for key, raw in db.execute(
            "SELECT key, value_json FROM app_setting WHERE key GLOB 'material_study_v1:*'"
        ).fetchall():
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("diagnostic_id") in dead_episodes:
                data["diagnostic_id"] = None
                _put_setting(db, key, data)
        for prefix in (
            "retention_dialogue_v1:",
            "retention_dialogue_form_v1:",
            "retention_ai_v1:",
            "retention_source_guard_v1:",
            "diagnostic_replacement_v1:",
        ):
            for key, raw in db.execute(
                "SELECT key, value_json FROM app_setting WHERE key GLOB ?", (prefix + "*",)
            ).fetchall():
                data = json.loads(raw)
                if isinstance(data, dict) and (
                    data.get("episode_id") in dead_episodes or data.get("diagnostic_id") in dead_episodes
                ):
                    db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB 'retention_handoff_v1:*'"
    ).fetchall():
        data = json.loads(raw)
        if isinstance(data, dict) and (
            data.get("episode_id") in dead_episodes or data.get("question_id") in question_ids
        ):
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB 'retention_confirmation_v1:*'"
    ).fetchall():
        data = json.loads(raw)
        if isinstance(data, dict) and (
            data.get("episode_id") in dead_episodes
            or data.get("unit_id") in unit_ids
            or data.get("anchor_event_id") in event_ids
            or data.get("consumed_by") in event_ids
            or data.get("target_id") in learning_cids
        ):
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB 'retention_reservation_v1:*'"
    ).fetchall():
        data = json.loads(raw)
        if isinstance(data, dict) and (
            data.get("unit_id") in unit_ids or data.get("episode_id") in dead_episodes
        ):
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB 'retention_exposure_v1:*'"
    ).fetchall():
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("target_id") in learning_cids:
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))


def _prune_content_history(db, deleted_locators: set[str], learning_cids: set[str],
                           deleted_evidence_ids: set[str]) -> None:
    from .content_history import INDEX, PREFIX, index_key

    rows = db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB ?", (PREFIX + "*",)
    ).fetchall()
    if not rows:
        return
    removed_any = False
    kept_decisions = []
    for key, raw in rows:
        data = json.loads(raw)
        cand = data.get("candidate") or {}
        locator = str(cand.get("locator") or "")
        ev_id = locator[18:] if locator.startswith("learning_evidence:") else ""
        if (
            locator in deleted_locators
            or (ev_id and ev_id in deleted_evidence_ids)
            or cand.get("target_id") in learning_cids
        ):
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))
            removed_any = True
        else:
            kept_decisions.append(data)
    if not removed_any:
        return
    db.execute("DELETE FROM app_setting WHERE key GLOB ?", (INDEX + "*",))
    expected: dict[str, str] = {}
    for decision in kept_decisions:
        if decision.get("verdict") == "valid":
            continue
        cand = decision["candidate"]
        for alias in cand.get("aliases", ()):
            for idx_key in {
                index_key(alias, cand["target_id"], cand["ability"]),
                index_key(alias, cand["target_id"]),
            }:
                expected.setdefault(idx_key, decision["id"])
    for idx_key, decision_id in expected.items():
        _put_setting(db, idx_key, decision_id)


def _rebuild_evidence_patterns(db) -> None:
    from .learning_evidence import _bump, _pattern_id

    db.execute("DELETE FROM learning_evidence_pattern")
    aggregates: dict[str, list] = {}
    for row in db.execute(
        "SELECT * FROM learning_evidence WHERE eligible=1 AND retracted=0 ORDER BY occurred_at_utc, event_id"
    ).fetchall():
        pid = _pattern_id(row["target_id"], row["ability"], row["kind"], row["condition_key"])
        agg = aggregates.get(pid)
        if agg is None:
            agg = aggregates[pid] = [
                pid,
                row["target_id"],
                row["ability"],
                row["kind"],
                row["condition_key"],
                row["conditions_json"],
                0,
                0,
                0,
                0.0,
                row["occurred_at_utc"],
            ]
        correct = row["outcome"] == "correct"
        agg[6] += 1
        if correct:
            agg[7] += 1
            agg[9] = agg[9] * 0.6
        else:
            agg[8] += 1
            agg[9] = agg[9] + 0.25 * (1.0 - agg[9])
        agg[10] = row["occurred_at_utc"]
    for agg in aggregates.values():
        db.execute(
            """INSERT INTO learning_evidence_pattern
               (pattern_id, target_id, ability, kind, condition_key, conditions_json,
                opportunities, successes, errors, concern, last_at_utc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            tuple(agg),
        )
    _bump(db)


def _prune_breadth_sitting(db, removed, questions):
    """Prune only the removed lessons, inside the path-removal transaction."""
    from hashlib import sha256
    from .practice_round import _NEW_LEDGER

    def discard():
        db.execute("DELETE FROM app_setting WHERE key=?", (_NEW_LEDGER,))

    try:
        saved = _get_setting(db, _NEW_LEDGER)
        if saved is None:
            return
        if "opening" in saved:
            kept = [[qid, key] for qid, key in saved["opening"]
                    if qid not in questions and key[0] not in removed]
            if not kept:
                discard()
            elif kept != saved["opening"]:
                record = {"opening": kept}
                if "fresh" in saved:
                    record["fresh"] = [key for key in saved["fresh"] if key[0] not in removed]
                _put_setting(db, _NEW_LEDGER, record)
            return

        def keep(keys):
            return [key for key in keys if key[0] not in removed]

        old_cards = [saved["members"], saved["later"]]
        cards = [keep(part) for part in old_cards]
        record = dict(members=cards[0], later=cards[1])
        if "sitting" not in saved:  # Earlier releases stored only new-card membership.
            if cards != old_cards:
                if cards[0]:
                    _put_setting(db, _NEW_LEDGER, record)
                else:
                    discard()
            return

        checkpoint = saved["sitting"]
        data = checkpoint["data"]
        if not isinstance(data, str) or sha256(data.encode()).hexdigest() != checkpoint["digest"]:
            return discard()
        body = json.loads(data)
        if body["version"] != 1 or body["cards"] != old_cards:
            return discard()
        if (cards == old_cards and keep(body["targets"]) == body["targets"]
                and questions.isdisjoint(body["order"]) and questions.isdisjoint(body["modes"])):
            return
        for field in ("targets", "complete", "revisits"):
            body[field] = keep(body[field])
        if not body["targets"] or body["targets"] == body["complete"]:
            return discard()
        body["cards"] = cards
        body["first"] = [[key, uid] for key, uid in body["first"] if key[0] not in removed]
        body["modes"] = {qid: mode for qid, mode in body["modes"].items() if qid not in questions}
        body["recent"] = [cid for cid in body["recent"] if cid not in removed]
        if not questions.isdisjoint(body["order"]):
            body["order"] = [qid for qid in body["order"] if qid not in questions]
            # A deleted answer cannot contribute to presentation streaks.
            body["last"], body["streak"] = "", 0
            for qid in reversed(body["order"]):
                mode = body["modes"].get(qid)
                if not mode or body["last"] and mode != body["last"]:
                    break
                body["last"] = mode
                body["streak"] += 1
        data = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        record["sitting"] = dict(data=data, digest=sha256(data.encode()).hexdigest())
        _put_setting(db, _NEW_LEDGER, record)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, RecursionError):
        # Never repair an invalid checkpoint by signing a subset of its fields.
        discard()


def _purge_learning_items(db, learning_cids: set[str], deleted_locators: set[str],
                          deleted_evidence_ids: set[str]) -> dict[str, int]:
    counts = {"learning_content": 0, "learning_unit": 0, "learning_question": 0, "learning_event": 0}
    if not learning_cids or not _table_exists(db, "learning_content"):
        return counts

    unit_ids: set[str] = set()
    question_ids: set[str] = set()
    event_ids: set[str] = set()
    for chunk in _chunks(learning_cids):
        marks = ",".join("?" * len(chunk))
        unit_ids.update(
            r[0] for r in db.execute(f"SELECT unit_id FROM learning_unit WHERE content_id IN ({marks})", chunk)
        )
    for chunk in _chunks(unit_ids):
        marks = ",".join("?" * len(chunk))
        question_ids.update(
            r[0] for r in db.execute(f"SELECT question_id FROM learning_question WHERE unit_id IN ({marks})", chunk)
        )
        event_ids.update(
            r[0] for r in db.execute(f"SELECT event_id FROM learning_event WHERE unit_id IN ({marks})", chunk)
        )

    for qid in question_ids:
        deleted_locators.add("learning_question:" + qid)
    for eid in event_ids:
        deleted_locators.add("learning_event:" + eid)

    _prune_breadth_sitting(db, learning_cids, question_ids)

    # Clear active intro batch if it references any removed item.
    from . import intro_batch as ib

    batch_raw = _get_setting(db, ib.STATE_SETTING)
    if isinstance(batch_raw, dict):
        if any(
            isinstance(entry, dict) and entry.get("content_id") in learning_cids
            for entry in batch_raw.get("entries") or ()
        ):
            db.execute("DELETE FROM app_setting WHERE key=?", (ib.STATE_SETTING,))

    # Clear ability_teaching sidecars.
    from . import ability_teaching as _teaching

    for cid in learning_cids:
        db.execute("DELETE FROM app_setting WHERE key=?", (_teaching.key(cid),))

    # Clear archived course question receipts.
    from . import practice_archive as pa

    for qid in question_ids:
        db.execute("DELETE FROM app_setting WHERE key=?", (pa._course_key(qid),))

    # Clear learning_replacement receipts referencing removed items.
    from .learning_replacement import PREFIX as REPL_PREFIX

    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB ?", (REPL_PREFIX + "*",)
    ).fetchall():
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("content_id") in learning_cids:
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    # Clear material_admission receipts referencing removed items.
    for key, raw in db.execute(
        "SELECT key, value_json FROM app_setting WHERE key GLOB 'material_admission_v1:*'"
    ).fetchall():
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue
        ordered = set(data.get("ordered_ids") or ())
        added_ab = set((data.get("added_abilities") or {}).keys())
        mapped = {m.get("canonical_id") for m in (data.get("mappings") or ()) if isinstance(m, dict)}
        if (ordered | added_ab | mapped) & learning_cids:
            db.execute("DELETE FROM app_setting WHERE key=?", (key,))

    # Clear history compaction counts for removed units.
    if unit_ids:
        from .record_management import prune_compacted_units

        prune_compacted_units(db, unit_ids)

    # Clear retention episodes/confirmations/handoffs referencing deleted course questions or events.
    _prune_retention_for_course(db, learning_cids, unit_ids, question_ids, event_ids)

    # Clear evidence & aux adjustments for removed course items.
    if _table_exists(db, "learning_evidence"):
        for chunk in _chunks(unit_ids):
            marks = ",".join("?" * len(chunk))
            db.execute(
                f"DELETE FROM learning_aux_adjustment WHERE card_kind='course' AND card_id IN ({marks})", chunk
            )
        for chunk in _chunks(learning_cids):
            marks = ",".join("?" * len(chunk))
            db.execute(f"DELETE FROM learning_aux_adjustment WHERE target_id IN ({marks})", chunk)
            deleted_evidence_ids.update(
                r[0] for r in db.execute(f"SELECT event_id FROM learning_evidence WHERE target_id IN ({marks})", chunk)
            )
            db.execute(f"DELETE FROM learning_evidence WHERE target_id IN ({marks})", chunk)

    # Delete core course rows in FK order (child before parent).
    for chunk in _chunks(unit_ids):
        marks = ",".join("?" * len(chunk))
        counts["learning_event"] += db.execute(
            f"DELETE FROM learning_event WHERE unit_id IN ({marks})", chunk
        ).rowcount
        counts["learning_question"] += db.execute(
            f"DELETE FROM learning_question WHERE unit_id IN ({marks})", chunk
        ).rowcount
    for chunk in _chunks(learning_cids):
        marks = ",".join("?" * len(chunk))
        counts["learning_unit"] += db.execute(
            f"DELETE FROM learning_unit WHERE content_id IN ({marks})", chunk
        ).rowcount
        counts["learning_content"] += db.execute(
            f"DELETE FROM learning_content WHERE content_id IN ({marks})", chunk
        ).rowcount

    # Rebuild disposable semantic-error indexes for removed targets.
    if _table_exists(db, "semantic_error_seen"):
        from . import semantic_errors

        for cid in learning_cids:
            semantic_errors.rebuild(db, target_id=cid)

    return counts


def _purge_kana_items(db, kana_pairs: set[tuple[str, str]], deleted_locators: set[str],
                      deleted_evidence_ids: set[str]) -> dict[str, int]:
    counts = {"study_card": 0, "review_event": 0, "session_question": 0}
    if not kana_pairs:
        return counts

    word_skills = set(WORD_SKILLS)

    # 1. Identify affected study_card and review_event rows (excluding word_skills).
    removed_card_ids: set[str] = set()
    removed_event_ids: set[str] = set()
    touched_sessions: set[str] = set()
    for cid, script in kana_pairs:
        for row in db.execute(
            "SELECT card_id, skill FROM study_card WHERE content_id=? AND script=?", (cid, script)
        ).fetchall():
            if row["skill"] not in word_skills:
                removed_card_ids.add(row["card_id"])
    for chunk in _chunks(removed_card_ids):
        marks = ",".join("?" * len(chunk))
        for row in db.execute(
            f"SELECT event_id, session_id FROM review_event WHERE card_id IN ({marks})", chunk
        ).fetchall():
            removed_event_ids.add(row["event_id"])
            touched_sessions.add(row["session_id"])
            deleted_locators.add("review_event:" + row["event_id"])

    # Also find sessions that have queued/past session_questions for these (cid, script).
    session_removed_indices: dict[str, set[int]] = {}
    for row in db.execute("SELECT session_id, question_index, snapshot_json FROM session_question").fetchall():
        q = json.loads(row["snapshot_json"])
        if (
            isinstance(q, dict)
            and q.get("kind") not in word_skills
            and (q.get("content_id"), q.get("script")) in kana_pairs
        ):
            sid = row["session_id"]
            touched_sessions.add(sid)
            session_removed_indices.setdefault(sid, set()).add(row["question_index"])

    # 2. Clean learning_aux_adjustment, word_spelling_attempt references, and learning_evidence.
    if _table_exists(db, "learning_evidence"):
        for chunk in _chunks(removed_card_ids):
            marks = ",".join("?" * len(chunk))
            db.execute(
                f"DELETE FROM learning_aux_adjustment WHERE card_kind!='course' AND card_id IN ({marks})", chunk
            )
        for cid, script in kana_pairs:
            for row in db.execute(
                "SELECT event_id, ability FROM learning_evidence WHERE source='kana' AND target_id=?", (cid,)
            ).fetchall():
                if row["ability"] == script or str(row["ability"]).startswith(script + ":"):
                    deleted_evidence_ids.add(row["event_id"])
                    db.execute("DELETE FROM learning_evidence WHERE event_id=?", (row["event_id"],))

    if removed_card_ids:
        for row in db.execute("SELECT attempt_id, evidence_json FROM word_spelling_attempt").fetchall():
            ev = json.loads(row["evidence_json"])
            adjs = ev.get("schedule_adjustments") if isinstance(ev, dict) else None
            if not adjs:
                continue
            kept = [a for a in adjs if a.get("card_id") not in removed_card_ids]
            if len(kept) != len(adjs):
                ev["schedule_adjustments"] = kept
                db.execute(
                    "UPDATE word_spelling_attempt SET evidence_json=? WHERE attempt_id=?",
                    (json.dumps(ev, ensure_ascii=False, allow_nan=False), row["attempt_id"]),
                )

    # 3. Clean kana_ability_bridges_v1 entries for removed (cid, script).
    from .kana_ability_bridge import BRIDGE_SETTING

    bridge = _get_setting(db, BRIDGE_SETTING)
    if isinstance(bridge, dict) and isinstance(bridge.get("units"), dict):
        units = bridge["units"]
        removed_units = [
            uid for uid, u in units.items()
            if isinstance(u, dict) and (u.get("content_id"), u.get("script")) in kana_pairs
        ]
        if removed_units:
            for uid in removed_units:
                units.pop(uid, None)
            _put_setting(db, BRIDGE_SETTING, bridge)

    # 4. Delete session_answer, review_event, study_card, practice_attempt for removed kana.
    for chunk in _chunks(removed_event_ids):
        marks = ",".join("?" * len(chunk))
        for row in db.execute(
            f"SELECT session_id, question_index FROM session_answer WHERE event_id IN ({marks})", chunk
        ).fetchall():
            deleted_locators.add(f"session_answer:{row['session_id']}:{row['question_index']}")
        db.execute(f"DELETE FROM session_answer WHERE event_id IN ({marks})", chunk)
        counts["review_event"] += db.execute(
            f"DELETE FROM review_event WHERE event_id IN ({marks})", chunk
        ).rowcount
    for chunk in _chunks(removed_card_ids):
        marks = ",".join("?" * len(chunk))
        counts["study_card"] += db.execute(
            f"DELETE FROM study_card WHERE card_id IN ({marks})", chunk
        ).rowcount
    for cid, script in kana_pairs:
        db.execute(
            "DELETE FROM practice_attempt WHERE content_id=? AND script=? AND skill NOT IN ('word_kana','word_meaning_kana','word_romaji')",
            (cid, script),
        )

    # 5. Compact touched sessions so question_index remains strictly contiguous 0..k-1
    #    and no stale session_checkpoint or practice_archive receipt survives.
    from .practice_archive import NATIVE_PREFIX, SESSION_PREFIX

    for sid in touched_sessions:
        db.execute("DELETE FROM app_setting WHERE key=?", (NATIVE_PREFIX + sid,))
        db.execute("DELETE FROM app_setting WHERE key=?", (SESSION_PREFIX + sid,))
        db.execute("DELETE FROM session_checkpoint WHERE session_id=?", (sid,))

        remove_idxs = session_removed_indices.get(sid, set())
        if not remove_idxs:
            continue
        q_rows = db.execute(
            "SELECT question_index, snapshot_json FROM session_question WHERE session_id=? ORDER BY question_index",
            (sid,),
        ).fetchall()
        kept_rows = [row for row in q_rows if row["question_index"] not in remove_idxs]
        counts["session_question"] += len(q_rows) - len(kept_rows)

        if not kept_rows:
            db.execute("DELETE FROM session_answer WHERE session_id=?", (sid,))
            db.execute("DELETE FROM word_spelling_attempt WHERE session_id=?", (sid,))
            db.execute("DELETE FROM session_question WHERE session_id=?", (sid,))
            # Delete session only if no remaining review_events reference it.
            if not db.execute("SELECT 1 FROM review_event WHERE session_id=? LIMIT 1", (sid,)).fetchone():
                db.execute("DELETE FROM study_session WHERE session_id=?", (sid,))
            continue

        index_map = {row["question_index"]: new_idx for new_idx, row in enumerate(kept_rows)}
        ans_rows = db.execute(
            "SELECT question_index, event_id, correct FROM session_answer WHERE session_id=? ORDER BY question_index",
            (sid,),
        ).fetchall()
        wsa_rows = db.execute(
            "SELECT * FROM word_spelling_attempt WHERE session_id=? ORDER BY question_index, attempt_id",
            (sid,),
        ).fetchall()

        db.execute("DELETE FROM session_answer WHERE session_id=?", (sid,))
        db.execute("DELETE FROM word_spelling_attempt WHERE session_id=?", (sid,))
        db.execute("DELETE FROM session_question WHERE session_id=?", (sid,))

        for new_idx, row in enumerate(kept_rows):
            db.execute(
                "INSERT INTO session_question (session_id, question_index, snapshot_json) VALUES (?,?,?)",
                (sid, new_idx, row["snapshot_json"]),
            )
        for row in ans_rows:
            mapped = index_map.get(row["question_index"])
            if mapped is not None:
                db.execute(
                    "INSERT INTO session_answer (session_id, question_index, event_id, correct) VALUES (?,?,?,?)",
                    (sid, mapped, row["event_id"], row["correct"]),
                )
        for row in wsa_rows:
            mapped = index_map.get(row["question_index"])
            if mapped is None:
                continue
            ev = json.loads(row["evidence_json"])
            if isinstance(ev, dict) and "source_question_index" in ev:
                ev["source_question_index"] = mapped
            db.execute(
                """INSERT INTO word_spelling_attempt
                   (attempt_id, session_id, question_index, content_id, skill, script,
                    occurred_at_utc, answered_text, assisted, correct, duration_ms, evidence_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    row["attempt_id"],
                    row["session_id"],
                    mapped,
                    row["content_id"],
                    row["skill"],
                    row["script"],
                    row["occurred_at_utc"],
                    row["answered_text"],
                    row["assisted"],
                    row["correct"],
                    row["duration_ms"],
                    json.dumps(ev, ensure_ascii=False, allow_nan=False),
                ),
            )

    # 6. Clean kana_introductions_v1 and content controls (only when no other script remains).
    intro_setting = _get_setting(db, KANA_INTRO_SETTING)
    if isinstance(intro_setting, dict) and isinstance(intro_setting.get("introduced"), dict):
        introduced = intro_setting["introduced"]
        changed = False
        for cid, script in kana_pairs:
            if introduced.pop(f"{cid}|{script}", None) is not None:
                changed = True
        if changed:
            _put_setting(db, KANA_INTRO_SETTING, intro_setting)

    controls = _get_setting(db, CONTENT_CONTROLS_SETTING)
    if isinstance(controls, dict):
        changed = False
        for cid in {cid for cid, _ in kana_pairs}:
            if cid in controls and not db.execute(
                "SELECT 1 FROM study_card WHERE content_id=? AND skill NOT IN ('word_kana','word_meaning_kana','word_romaji') LIMIT 1",
                (cid,),
            ).fetchone():
                controls.pop(cid, None)
                changed = True
        if changed:
            _put_setting(db, CONTENT_CONTROLS_SETTING, controls)

    return counts


def removal_targets(entries):
    """IDs of the course units and kana cards whose progress a removal clears."""
    courses, kana = set(), set()
    for entry in entries:
        kind, cid = entry["kind"], entry["content_id"]
        if kind == "learning":
            courses.add(cid)
        elif (kind == "kana" or (kind == "reference" and entry.get("practice_retired"))) and entry.get("script"):
            kana.add((cid, entry["script"]))
    return courses, kana


def count_removal_records(queries, entries):
    courses, kana = removal_targets(entries)
    return queries.removal_record_count(courses, kana, WORD_SKILLS)


def remove_path_entries(
    db,
    path_service,
    entries: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Remove ``entries`` and their stored progress inside the caller's transaction.

    ``db`` is the StudyStore's SQLite connection with a study-path write in progress;
    ``entries`` are entry dicts from StudyPathService (kind, id, content_id, optional script).
    Returns a summary dict of removed entry IDs and deleted row counts.
    """
    from .study_path import PATH_SETTING, validate_path_state

    entry_list = list(entries)
    if not entry_list:
        return {"removed_entry_ids": [], "removed_learning": [], "removed_kana": [], "removed_references": []}

    if not db.in_transaction:
        raise RuntimeError("Study-path removal requires an active transaction")

    removed_eids: set[str] = set()
    learning_cids, kana_pairs = removal_targets(entry_list)
    ref_eids: set[str] = set()
    review_members: set[str] = set()

    for entry in entry_list:
        eid = entry["id"]
        kind = entry["kind"]
        cid = entry["content_id"]
        removed_eids.add(eid)
        if kind == "learning":
            review_members.add(cid)
        elif kind == "kana":
            review_members.add(eid)
        elif kind == "reference":
            ref_eids.add(eid)

    # Collect section IDs across every available route that contain any removed entry.
    core_touched_sections = {
        path_service.entry_sections[eid]
        for eid in removed_eids
        if eid in path_service.entry_sections
    }
    route_touched_sections: dict[str, set[str]] = {}
    route_set = path_service.route_set()
    for rid in route_set.route_ids():
        if rid == CORE_ROUTE_ID:
            continue
        r_sections = route_set.entry_sections(rid)
        touched = {r_sections[eid] for eid in removed_eids if eid in r_sections}
        if touched:
            route_touched_sections[rid] = touched

    deleted_locators: set[str] = set()
    deleted_evidence_ids: set[str] = set()

    # 1. Update study_path_v1 (reserved_entries, reference_read, added_sections).
    raw_path = _get_setting(db, PATH_SETTING)
    if raw_path is not None:
        path_state = validate_path_state(raw_path)
        path_state["reserved_entries"] = [
            eid for eid in path_state["reserved_entries"] if eid not in removed_eids
        ]
        path_state["reference_read"] = [
            eid for eid in path_state["reference_read"] if eid not in ref_eids
        ]
        if core_touched_sections:
            path_state["added_sections"] = [
                sid for sid in path_state["added_sections"] if sid not in core_touched_sections
            ]
        _put_setting(db, PATH_SETTING, validate_path_state(path_state))

    # 2. Prune added_sections on non-core routes in study_routes_v1 (keep specs & enabled).
    raw_routes = _get_setting(db, ROUTES_SETTING)
    if isinstance(raw_routes, dict) and isinstance(raw_routes.get("routes"), dict) and route_touched_sections:
        routes_changed = False
        for rid, touched in route_touched_sections.items():
            row = raw_routes["routes"].get(rid)
            if isinstance(row, dict) and isinstance(row.get("added_sections"), list):
                filtered = [sid for sid in row["added_sections"] if sid not in touched]
                if len(filtered) != len(row["added_sections"]):
                    row["added_sections"] = filtered
                    routes_changed = True
        if routes_changed:
            from .study_routes import validate_routes_state

            _put_setting(db, ROUTES_SETTING, validate_routes_state(raw_routes))

    # 3. Prune explicit_learning_start_v1 and study_review_filter_v1.
    _prune_explicit_start(db, removed_eids, learning_cids, kana_pairs)
    _prune_review_filter(db, review_members)

    # 4. Purge course and kana records.
    learning_counts = _purge_learning_items(db, learning_cids, deleted_locators, deleted_evidence_ids)
    kana_counts = _purge_kana_items(db, kana_pairs, deleted_locators, deleted_evidence_ids)

    # 5. Rebuild evidence pattern aggregates if any evidence was deleted.
    if deleted_evidence_ids and _table_exists(db, "learning_evidence"):
        _rebuild_evidence_patterns(db)

    # 6. Prune any content_history decisions pointing to deleted rows.
    if deleted_locators or deleted_evidence_ids or learning_cids:
        _prune_content_history(db, deleted_locators, learning_cids, deleted_evidence_ids)

    data_version = db.execute("PRAGMA data_version").fetchone()[0]

    return {
        "removed_entry_ids": [entry["id"] for entry in entry_list],
        "removed_learning": sorted(learning_cids),
        "removed_kana": sorted(f"{cid}|{script}" for cid, script in kana_pairs),
        "removed_references": sorted(ref_eids),
        "deleted_rows": {**learning_counts, **kana_counts},
        "_data_version": data_version,
    }
