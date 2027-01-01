"""Durable append prefix of the two kana evidence streams.

The existing per-connection cache handles reads during a session. At archival
and restore, checkpoint the chronological prefix inside the existing writer.
No read acquires a write lock. Corrections, replacement, rowid reuse, a card
changing owners, and schema changes (including VACUUM) invalidate the prefix.
"""
from __future__ import annotations

from datetime import datetime
import json

from . import adaptive_evidence


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_kana(
        script TEXT PRIMARY KEY, policy TEXT NOT NULL, schema_cookie INTEGER NOT NULL,
        reviews INTEGER NOT NULL, spellings INTEGER NOT NULL, payload TEXT NOT NULL)""")
    for table, cursor, conflicts in (
        ("review_event", "reviews", "event_id=NEW.event_id"),
        ("word_spelling_attempt", "spellings",
         "attempt_id=NEW.attempt_id OR (session_id=NEW.session_id AND question_index=NEW.question_index)"),
    ):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS prefix_replace_{table} BEFORE INSERT ON {table}
            WHEN EXISTS(SELECT 1 FROM dispatch_kana)
              AND EXISTS(SELECT 1 FROM {table} WHERE {conflicts} OR rowid=NEW.rowid)
            BEGIN DELETE FROM dispatch_kana; END""")
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS prefix_insert_{table} AFTER INSERT ON {table}
            BEGIN DELETE FROM dispatch_kana WHERE {cursor}>=NEW.rowid; END""")
        for event in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS prefix_{event}_{table} AFTER {event} ON {table}
                BEGIN DELETE FROM dispatch_kana; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS prefix_card_update AFTER UPDATE ON study_card
        WHEN OLD.card_id IS NOT NEW.card_id OR OLD.content_id IS NOT NEW.content_id
            OR OLD.skill IS NOT NEW.skill OR OLD.script IS NOT NEW.script
        BEGIN DELETE FROM dispatch_kana; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS prefix_card_delete AFTER DELETE ON study_card
        BEGIN DELETE FROM dispatch_kana; END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS prefix_card_insert BEFORE INSERT ON study_card
        WHEN EXISTS(SELECT 1 FROM dispatch_kana) AND (
            EXISTS(SELECT 1 FROM study_card WHERE
                (card_id=NEW.card_id AND (content_id IS NOT NEW.content_id OR skill IS NOT NEW.skill OR script IS NOT NEW.script))
                OR (content_id=NEW.content_id AND skill=NEW.skill AND script=NEW.script AND card_id IS NOT NEW.card_id))
            OR (NOT EXISTS(SELECT 1 FROM study_card WHERE card_id=NEW.card_id)
                AND EXISTS(SELECT 1 FROM review_event WHERE card_id=NEW.card_id)))
        BEGIN DELETE FROM dispatch_kana; END""")


def _policy():
    from .domain import WORD_ROMAJI_POLICY, WORD_ROMAJI_WEIGHT
    return json.dumps([adaptive_evidence.POLICY_VERSION, WORD_ROMAJI_POLICY, WORD_ROMAJI_WEIGHT])


def load(db, script, schema_cookie, cutoff=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='dispatch_kana'").fetchone():
        return None
    row = db.execute("""SELECT reviews, spellings, payload FROM dispatch_kana
        WHERE script=? AND schema_cookie=? AND policy=?""", (script, schema_cookie, _policy())).fetchone()
    if row is None:
        return None
    try:
        last, entries = json.loads(row[2])
        if last and cutoff is not None and last[0] > cutoff:
            return None
        evidence = {cid: (n, datetime.fromisoformat(first) if first else None,
                          datetime.fromisoformat(end) if end else None)
                    for cid, n, first, end in entries}
        return evidence, tuple(last) if last else None, tuple(row[:2])
    except (TypeError, ValueError, IndexError):
        return None


def checkpoint(db):
    from .domain import _adaptive_event_key, _adaptive_event_rows, _advance_adaptive_evidence
    if not db.in_transaction:
        raise RuntimeError("Checkpoint requires a write transaction")
    cookie = db.execute("PRAGMA main.schema_version").fetchone()[0]
    cursors = tuple(db.execute("""SELECT COALESCE((SELECT MAX(rowid) FROM review_event),0),
        COALESCE((SELECT MAX(rowid) FROM word_spelling_attempt),0)""").fetchone())
    for script in ("hiragana", "katakana"):
        evidence, last, old = load(db, script, cookie) or ({}, None, None)
        if old == cursors:
            continue
        rows = _adaptive_event_rows(db, script, old)
        if rows and last and _adaptive_event_key(rows[0]) < last:
            evidence, rows = {}, _adaptive_event_rows(db, script)
        for event in rows:
            _advance_adaptive_evidence(evidence, event)
            last = _adaptive_event_key(event)
        values = [(cid, n, first.isoformat() if first else None, end.isoformat() if end else None)
                  for cid, (n, first, end) in evidence.items()]
        db.execute("INSERT OR REPLACE INTO dispatch_kana VALUES(?,?,?,?,?,?)",
                   (script, _policy(), cookie, *cursors, json.dumps([last, values], separators=(",", ":"))))
