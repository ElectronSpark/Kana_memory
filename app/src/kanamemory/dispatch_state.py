"""Disposable scheduling projections, owned by the learner DB's write transactions.

Only source rows travel in backups. On import/upgrade derive the initial state
from those rows. Triggers invalidate on *any* writer, including cleanup, undo,
replacement and direct SQL. A missing unit or dirty sentence always reads
through to authoritative data. Readers (including worker connections) never
publish state. Bump VERSION when changing the projection or its inputs.
"""
from __future__ import annotations

import json
import sqlite3

VERSION = 4


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def install(db):
    if not db.in_transaction:
        raise RuntimeError("Dispatch state requires a write transaction")
    db.execute("CREATE TABLE IF NOT EXISTS dispatch_meta(version INTEGER PRIMARY KEY)")
    version = db.execute("SELECT version FROM dispatch_meta").fetchone()
    if version and version[0] == VERSION:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_unit(
        unit_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL, recent TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_sentence(
        question_id TEXT PRIMARY KEY, payload TEXT)""")
    db.execute("""CREATE INDEX IF NOT EXISTS dispatch_dirty ON dispatch_sentence(payload)
        WHERE payload IS NULL""")
    db.execute("""CREATE INDEX IF NOT EXISTS dispatch_practice_evidence ON learning_evidence(event_id)
        WHERE source='course' AND role='exposure' AND retracted=0
        AND outcome IN ('correct','incorrect','revealed','unresolved')""")
    # Duplicate exposures share an entry. Removing one occurrence must not
    # make the same sentence novel while another retained question owns it.
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_seen(
        payload TEXT PRIMARY KEY, copies INTEGER NOT NULL)""")
    from .bridge_exposure import install as install_bridge
    install_bridge(db)
    for event in ("UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS dispatch_unsee_{event}
            AFTER {event} ON dispatch_sentence WHEN OLD.payload>''
            BEGIN
                UPDATE dispatch_seen SET copies=copies-1 WHERE payload=OLD.payload;
                DELETE FROM dispatch_seen WHERE payload=OLD.payload AND copies=0;
            END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS dispatch_see AFTER UPDATE ON dispatch_sentence
        WHEN NEW.payload>''
        BEGIN
            INSERT INTO dispatch_seen VALUES(NEW.payload,1)
            ON CONFLICT(payload) DO UPDATE SET copies=copies+1;
        END""")

    # BEFORE also handles SQLite REPLACE with recursive_triggers disabled.
    for event in ("INSERT", "UPDATE", "DELETE"):
        def trigger(table, body, when=""):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS dispatch_{table}_{event}
                BEFORE {event} ON {table} {when} BEGIN {body} END""")

        old, new = event != "INSERT", event != "DELETE"
        identities = (["OLD"] if old else []) + (["NEW"] if new else [])
        invalidate = "DELETE FROM dispatch_unit WHERE unit_id IN "
        trigger("learning_event",
                (invalidate + "(OLD.unit_id);" if old else "") +
                (invalidate + """(NEW.unit_id);
                 DELETE FROM dispatch_unit WHERE unit_id IN (SELECT unit_id FROM learning_event
                    WHERE event_id=NEW.event_id OR question_id=NEW.question_id OR rowid=NEW.rowid);""" if new else ""))
        trigger("learning_evidence", "".join(
            invalidate + f"(SELECT unit_id FROM learning_event WHERE event_id=substr({x}.event_id,8)"
            f" AND {x}.event_id GLOB 'course:*');" for x in identities),
            "WHEN OLD.retracted IS NOT NEW.retracted OR OLD.event_id IS NOT NEW.event_id" if event == "UPDATE" else "")
        # Draft dispute flags and snapshot text affect the bounded practice tail.
        # A newly queued, unobserved question does not affect any projection.
        change = """WHEN OLD.snapshot_json IS NOT NEW.snapshot_json OR OLD.unit_id IS NOT NEW.unit_id
                OR OLD.question_id IS NOT NEW.question_id OR OLD.draft_json IS NOT NEW.draft_json
                OR OLD.result_json IS NOT NEW.result_json""" if event == "UPDATE" else ""
        trigger("learning_question", "".join(
            invalidate + f"(SELECT unit_id FROM learning_event WHERE question_id={x}.question_id);"
            for x in identities), change)
        if old:
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS dispatch_remove_{event}
                AFTER {event} ON learning_question {"WHEN OLD.question_id IS NOT NEW.question_id" if new else ""}
                BEGIN DELETE FROM dispatch_sentence WHERE question_id=OLD.question_id; END""")
        if new:
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS dispatch_visible_{event}
                AFTER {event} ON learning_question
                {change}
                BEGIN
                    DELETE FROM dispatch_sentence WHERE question_id=NEW.question_id;
                    INSERT INTO dispatch_sentence SELECT NEW.question_id,NULL
                        WHERE NEW.result_json IS NOT NULL OR NEW.draft_json<>'{{}}';
                END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS dispatch_owner BEFORE UPDATE OF content_id,unit_id ON learning_unit
        BEGIN UPDATE dispatch_sentence SET payload=NULL WHERE question_id IN (
            SELECT question_id FROM learning_question WHERE unit_id=OLD.unit_id); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS dispatch_unit_delete BEFORE DELETE ON learning_unit
        BEGIN DELETE FROM dispatch_unit WHERE unit_id=OLD.unit_id; END""")
    db.execute("DELETE FROM dispatch_unit")
    db.execute("DELETE FROM dispatch_sentence")
    db.execute("DELETE FROM dispatch_seen")
    db.execute("""INSERT INTO dispatch_sentence SELECT question_id,NULL FROM learning_question
        WHERE result_json IS NOT NULL OR draft_json<>'{}'""")
    from .adaptive_checkpoint import install as install_prefix
    install_prefix(db)
    db.execute("DELETE FROM dispatch_meta")
    db.execute("INSERT INTO dispatch_meta VALUES (?)", (VERSION,))
    refresh_missing(db)


def checkpoint(db):
    """Finish a bulk write with both course and kana projections in sync."""
    from .adaptive_checkpoint import checkpoint as checkpoint_kana
    refresh_missing(db)
    checkpoint_kana(db)


def refresh_missing(db):
    """Batch repair after import or archival. Never replay unaffected units."""
    if not db.in_transaction:
        raise RuntimeError("Dispatch repair requires a write transaction")
    for row in db.execute("""SELECT u.unit_id FROM learning_unit u
            WHERE NOT EXISTS(SELECT 1 FROM dispatch_unit d WHERE d.unit_id=u.unit_id)""").fetchall():
        count = db.execute("SELECT count(*) FROM learning_event WHERE unit_id=?", (row[0],)).fetchone()[0]
        refresh_unit(db, row[0], count)
    for row in db.execute("SELECT question_id FROM dispatch_sentence WHERE payload IS NULL").fetchall():
        refresh_sentence(db, row[0])


def refresh_sentence(db, qid):
    from .course_line.sentence_history import course_exposures
    row = db.execute("""SELECT 'question' AS source,u.content_id,q.snapshot_json,q.draft_json,q.result_json
        FROM dispatch_sentence d JOIN learning_question q USING(question_id)
        JOIN learning_unit u USING(unit_id) WHERE d.question_id=? AND d.payload IS NULL""", (qid,)).fetchone()
    if row is None:
        return
    parts = set()
    keys, seen = course_exposures([row], segments=parts)
    payload = _encode([sorted(keys), sorted(seen), sorted(parts)]) if keys or seen or parts else ""
    db.execute("UPDATE dispatch_sentence SET payload=? WHERE question_id=?", (payload, qid))
    from .bridge_exposure import tokens
    db.executemany("INSERT INTO dispatch_bridge VALUES (?,?)", ((qid, t) for t in set(tokens([row]))))


def refresh_unit(db, uid, count):
    from .learning_practice_policy import HISTORY_LIMIT
    rows = recent_rows(db, uid, HISTORY_LIMIT) if count else []
    db.execute("INSERT OR REPLACE INTO dispatch_unit VALUES (?,?,?)", (uid, count, _encode(rows)))


def recent(db, uid, limit):
    from .learning_practice_policy import HISTORY_LIMIT
    if limit == 1:
        # One latest event is cheaper than decoding the entire window.
        return recent_rows(db, uid, limit)
    cached = db.execute("SELECT recent FROM dispatch_unit WHERE unit_id=?", (uid,)).fetchone()
    if cached is not None and limit <= HISTORY_LIMIT:
        try:
            return json.loads(cached[0])[-limit:]
        except (ValueError, TypeError):
            pass
    return recent_rows(db, uid, limit)


def recent_rows(db: sqlite3.Connection, unit_id, limit):
    """Source replay for repair, read-through and parity checks."""
    rows = db.execute("""SELECT e.*,q.snapshot_json,v.retracted AS evidence_retracted,
        (v.eligible=1 AND v.retracted=0 AND v.content_revision=json_extract(q.snapshot_json,'$.revision')
         AND NOT COALESCE(json_extract(q.draft_json,'$.hint_used'),0)
         AND NOT COALESCE(json_extract(q.draft_json,'$.spelling_candidates_seen'),0)
         AND NOT COALESCE(json_extract(q.draft_json,'$.answer_revealed'),0)) AS clean,
        (COALESCE(json_extract(q.draft_json,'$.hint_used'),0)
         OR COALESCE(json_extract(q.draft_json,'$.answer_revealed'),0)
         OR COALESCE(json_extract(q.draft_json,'$.spelling_candidates_seen'),0)
         OR COALESCE(json_extract(q.draft_json,'$.options_before_audio'),0)) AS hinted,
        json_type(q.draft_json,'$.transfer_disputed')='true' AS disputed FROM (
        SELECT rowid AS sequence_number,* FROM learning_event
        WHERE unit_id=? ORDER BY rowid DESC LIMIT ?
        ) e JOIN learning_question q ON q.question_id=e.question_id
        LEFT JOIN learning_evidence v ON v.event_id='course:' || e.event_id
        ORDER BY e.sequence_number""", (unit_id, limit)).fetchall()
    from .practice_rotation import missed_ending
    result = []
    # Everything learning_practice_policy._fingerprint reads: a heard task is told apart
    # by its audio text, a generated sound task by its options.
    fields = ("bridge_key", "bridge_revision", "bridge_scaffold", "bridge_facet", "bridge_holdout", "target_id", "revision", "ability", "kind", "variant", "input_mode",
              "prompt", "task", "answer", "practice", "audio_text", "choices", "guided", "requires_audio",
              "prompt_visible", "audio_only", "has_hidden_transcript", "strict", "ai_generated", "day0_practice")
    for row in rows:
        snapshot, event = json.loads(row["snapshot_json"]), json.loads(row["result_json"])
        answer = event.get("answer") or {}
        presentation = answer.get("presentation")
        focus = missed_ending(snapshot, answer.get("answered_text")) if row["outcome"] == "incorrect" else None
        result.append({"event_id": row["event_id"], "question_id": row["question_id"],
            "occurred_at_utc": row["occurred_at_utc"], "role": row["role"],
            "outcome": row["outcome"], "correct": answer.get("correct"),
            "assisted": bool(row["assisted"]), "rating": row["rating"],
            "scheduled": bool(event.get("scheduled")),
            **({"bridge_clean": True} if row["clean"] and isinstance(presentation, dict)
               and not any(presentation.get(k) for k in ("prompt_furigana_visible", "audio_used", "translation_opened"))
               and snapshot.get("input_mode") in ("text", "typing", "free_text") else {}),
            **({"missed_ending": focus} if focus else {}),
            **({"retracted": True} if row["evidence_retracted"] else {}),
            **({"translation_opened": True} if isinstance(presentation, dict)
               and presentation.get("translation_opened") is True else {}),
            **({"audio_used": True} if isinstance(presentation, dict)
               and presentation.get("audio_used") is True else {}),
            **({"hinted": True} if row["hinted"] or (isinstance(presentation, dict) and
               any(presentation.get(k) for k in ("prompt_furigana_visible", "options_before_audio"))) else {}),
            **({"options_before_audio": presentation["options_before_audio"]} if isinstance(presentation, dict)
               and "options_before_audio" in presentation else {}),
            **({"bridge_plays": presentation["bridge_plays"]} if isinstance(presentation, dict)
               and "bridge_plays" in presentation else {}),
            **({"transfer_disputed": True} if row["disputed"]
               and snapshot.get("selection_reason") == "grammar_transfer" else {}),
            "question": {**{key: snapshot[key] for key in fields if key in snapshot},
                         **({"personal_rubric": True} if snapshot.get("personal_rubric") else {})}})
    return result
