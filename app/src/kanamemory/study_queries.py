"""Named read projections owned by StudyStore's existing SQLite connection.

This reader never opens/closes a connection, starts a transaction or writes.
Call it on the owning thread. Each method documents its filters;
pending headers deliberately differ from eligible pending learning questions.

Library availability is never embedded in SQL: the
candidate readers take an optional ``exclude`` set of content ids (the
caller's AvailabilityView.unavailable_ids) and drop those rows in Python
after the unchanged query; the default excludes nothing.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import datetime
import sqlite3


def _without(rows, exclude):
    """Rows whose content_id is not in exclude (the same list when nothing is excluded)."""
    exclude = frozenset(exclude)
    return rows if not exclude else [row for row in rows if row["content_id"] not in exclude]


def _listed(rows):
    """Unit rows of abilities their lesson still lists (a retired ability is never due, counted or served)."""
    from .read_only_lessons import retired_ability
    return [row for row in rows if not retired_ability(row["content_id"], row["ability"])]


class StudyQueries:
    def __init__(self, connection: sqlite3.Connection, *, revision=None, pinned=False):
        self._connection = connection
        self._revision = revision
        self._pinned = pinned
        self._sentence_index = None

    def dispatch_card_revision(self):
        """Only this connection's card changes and external commits affect these rows."""
        db = self._connection
        if db.in_transaction:
            return None
        return (db.execute("PRAGMA data_version").fetchone()[0],
                db.execute("PRAGMA schema_version").fetchone()[0],
                db.execute("SELECT revision FROM temp.dispatch_card_revision").fetchone()[0])

    def course_sentence_index(self, project, *, combine=None):
        """Cache the course caller's immutable exposure projection of committed rows."""
        token = (self._revision() if self._revision is not None
                 and not self._connection.in_transaction else None)
        if (token is not None and self._sentence_index is not None
                and self._sentence_index[0] == token and self._sentence_index[1] is project):
            return self._sentence_index[2]
        segments = set()
        # A dedicated query-only WAL snapshot also sees a consistent pair
        # of summary + deltas. Never cache its result for a later transaction.
        if combine is not None and (token is not None or self._pinned) and self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='dispatch_sentence'").fetchone():
            try:
                matches = combine(self._sentence_deltas(), self._sentence_payloads(), segments=segments)
            except (ValueError, TypeError):
                segments.clear()
                matches = project(self.course_sentence_sources(), segments=segments)
            if token is not None and self._revision() != token:
                # A commit between reading the delta and the summary can move
                # an exposure from one to the other. Do not publish a mixed view.
                segments.clear()
                matches = project(self.course_sentence_sources(), segments=segments)
        else:
            matches = project(self.course_sentence_sources(), segments=segments)
        result = matches, frozenset(segments)
        if token is not None and token == self._revision():
            self._sentence_index = token, project, result
        return result

    def learning_schema_present(self) -> bool:
        """Use the same schema check as the learning store, without initializing it."""
        return self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_meta'"
        ).fetchone() is not None

    def main_database_filename(self) -> str:
        """Identify the open database, even if a caller has since changed its path."""
        rows = self._connection.execute("PRAGMA database_list").fetchall()
        return next((row[2] for row in rows if row[1] == "main"), "")

    def last_inserted_primary_event_id(self, unit_id: str) -> str | None:
        """Use insertion order, independent of event timestamps after a restore."""
        row = self._connection.execute(
            "SELECT event_id FROM learning_event WHERE unit_id=? AND role='primary' ORDER BY rowid DESC LIMIT 1",
            (unit_id,),
        ).fetchone()
        return row[0] if row is not None else None

    def has_course_table(self) -> bool:
        return bool(self._connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='learning_content'").fetchone())

    def next_adaptive_event(self, now):
        """Earliest event a future adaptive replay would newly admit (including clock corrections)."""
        stamp = now.isoformat()
        values = (self._connection.execute(
            f"SELECT MIN(occurred_at_utc) FROM {table} WHERE occurred_at_utc>?", (stamp,)
        ).fetchone()[0] for table in ("review_event", "word_spelling_attempt"))
        return min((datetime.fromisoformat(value) for value in values if value), default=None)

    def has_course_history(self) -> bool:
        tables = {row[0] for row in self._connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('learning_content','learning_unit','learning_event')")}
        return len(tables) == 3

    def learning_integrity_counts(self):
        """Check recorded identities and live checkpoints without opening or writing a practice round."""
        native_dupes, checkpoints = self._connection.execute("""
            SELECT (SELECT COUNT(*) FROM session_answer a JOIN word_spelling_attempt w
                    USING(session_id,question_index)),
                   (SELECT COUNT(*) FROM session_checkpoint p
                    WHERE p.question_index<0 OR p.session_right<0 OR p.session_right>p.question_index
                       OR NOT EXISTS (SELECT 1 FROM session_question q
                                      WHERE q.session_id=p.session_id AND q.question_index=p.question_index)
                       OR EXISTS (SELECT 1 FROM session_answer a
                                  WHERE a.session_id=p.session_id AND a.question_index>=p.question_index)
                       OR EXISTS (SELECT 1 FROM word_spelling_attempt w
                                  WHERE w.session_id=p.session_id AND w.question_index>=p.question_index))
        """).fetchone()
        course_dupes = course_progress = 0
        if self.has_course_history():
            course_dupes, course_progress = self._connection.execute("""
                SELECT (SELECT COUNT(*) FROM (
                           SELECT question_id FROM learning_event WHERE rating IS NOT NULL
                           GROUP BY question_id HAVING COUNT(*)>1)),
                       (SELECT COUNT(*) FROM learning_event e LEFT JOIN learning_question q
                        ON q.question_id=e.question_id
                        WHERE q.question_id IS NULL OR q.unit_id<>e.unit_id OR q.status<>'completed')
            """).fetchone()
        return native_dupes + course_dupes, checkpoints, course_progress

    def removal_record_count(self, course_ids, kana_pairs, word_skills) -> int:
        """Count the course events and script-specific kana review events in a removal preview."""
        total = 0
        if course_ids and self.has_course_history():
            ids = sorted(course_ids)
            for start in range(0, len(ids), 200):
                chunk = ids[start:start + 200]
                marks = ",".join("?" * len(chunk))
                total += self._connection.execute(
                    f"""SELECT COUNT(*) FROM learning_unit u JOIN learning_event e ON e.unit_id=u.unit_id
                        WHERE u.content_id IN ({marks})""", chunk,
                ).fetchone()[0]
        pairs, excluded = sorted(kana_pairs), sorted(word_skills)
        skills = ",".join("?" * len(excluded))
        for start in range(0, len(pairs), 200):
            chunk = pairs[start:start + 200]
            marks = ",".join(["(?, ?)"] * len(chunk))
            total += self._connection.execute(
                f"""WITH pairs(content_id, script) AS (VALUES {marks})
                    SELECT COUNT(*) FROM pairs p
                    JOIN study_card c ON c.content_id=p.content_id AND c.script=p.script
                    JOIN review_event e ON e.card_id=c.card_id WHERE c.skill NOT IN ({skills})""",
                (*[value for pair in chunk for value in pair], *excluded),
            ).fetchone()[0]
        return total

    def taught_course_ids(self, content_ids: Iterable[str]) -> set[str]:
        from .ability_teaching import read
        complete = {"bridge", "check", "done"}
        selected = tuple(dict.fromkeys(content_ids))
        if len(selected) > 32:
            wanted = set(selected)
            rows = [r for r in self.course_progress_rows() if r['content_id'] in wanted]
            return {r['content_id'] for r in rows} - {r['content_id'] for r in rows if r['stage'] not in complete}
        if not selected:
            return set()
        # Kana prerequisites normally refer to four lessons. Check all their
        # added scopes without decoding every other lesson's teaching state.
        marks = ",".join("?" for _ in selected)
        rows = self._connection.execute(
            f"SELECT content_id,stage FROM learning_content WHERE content_id IN ({marks})", selected)
        return {cid for cid, stage in rows if stage in complete and all(
            scope["stage"] in complete for scope in (read(self._connection, cid) or {}).get("additions", {}).values())}

    def contribution_valid(self, identity: str, content_id: str, ability: str) -> bool:
        from .content_history import contribution_valid
        return contribution_valid(self._connection, identity, content_id, ability)

    def course_progress_rows(self) -> list:
        """Every admitted introduction scope; consumers aggregate per content."""
        from .ability_teaching import rows
        return list(rows(self._connection, teaching_only=True))

    def course_graduation_states(self, content_ids: Iterable[str] | None = None) -> dict[str, bool]:
        """Whether each requested learning lesson has graduated out of initial FSRS learning (state != 1).

        A non-read-only lesson counts as having finished initial learning only once
        every active (non-retired, unsuspended; or every non-retired if all suspended)
        unit has at least one formal review and has graduated from State.Learning (1)
        into Review (2) or Relearning (3). One read-only SQL query; empty input runs none.
        """
        selected = None if content_ids is None else set(content_ids)
        if selected is not None and not selected:
            return {}
        from .read_only_lessons import retired_ability
        rows = self._connection.execute(
            """SELECT content_id, ability, suspended, review_count,
                      json_extract(scheduler_state_json, '$.state') AS fsrs_state
               FROM learning_unit"""
        ).fetchall()
        grouped: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            cid = row["content_id"]
            if selected is not None and cid not in selected:
                continue
            if retired_ability(cid, row["ability"]):
                continue
            grouped.setdefault(cid, []).append(row)
        result: dict[str, bool] = {}
        target_ids = selected if selected is not None else set(grouped)
        for cid in target_ids:
            units = grouped.get(cid, ())
            active = [u for u in units if not u["suspended"]] or list(units)
            result[cid] = bool(active) and all(
                int(u["review_count"] or 0) >= 1 and u["fsrs_state"] in (2, 3)
                for u in active
            )
        return result

    def reviewed_kana_rows(self) -> list[sqlite3.Row]:
        """All scored legacy facts, including word skills and suspended cards."""
        return self._connection.execute(
            "SELECT content_id,script,skill FROM study_card WHERE review_count>0").fetchall()

    def course_ids(self) -> tuple[str, ...]:
        """Stable content identities only; no lesson decoding or event counting."""
        return tuple(row[0] for row in self._connection.execute(
            "SELECT content_id FROM learning_content ORDER BY content_id"))

    def unfinished_course_ids(self, rows: Iterable | None = None) -> tuple[str, ...]:
        """Pass ``rows`` to reuse a progress read from the same operation."""
        rows = self.course_progress_rows() if rows is None else rows
        return tuple(dict.fromkeys(row['content_id'] for row in rows if row['stage'] != 'done'))

    def untaught_course_ids(self, rows: Iterable | None = None) -> tuple[str, ...]:
        """Unfinished lessons whose first teaching has not been shown in any scope (the add page's 待初学).

        An ability that opens later on a taught lesson (a later scope still in
        teaching) leaves the lesson out; probe_rules.explanation_shown
        decides "shown" (ability_teaching.untaught_ids). ``rows``: as unfinished_course_ids.
        """
        from .ability_teaching import untaught_ids
        return untaught_ids(self.course_progress_rows() if rows is None else rows)

    def active_review_units(self, *, exclude: Iterable[str] = ()) -> list[sqlite3.Row]:
        """Scored, unsuspended abilities, regardless of pending/reservation state; none of an ability the lesson no
        longer lists."""
        return _without(_listed(self._connection.execute(
            "SELECT * FROM learning_unit WHERE suspended=0 AND review_count>0").fetchall()), exclude)

    def review_unit_queue_rows(self, *, exclude: Iterable[str] = ()) -> list[sqlite3.Row]:
        """active_review_units (unit_id, content_id, ability, due_at_utc, scheduler_state_json) with ``queued``.

        ``queued``: whether a pending question of any kind holds the ability's
        queue place (also a paused, reserved or disabled one, as
        unqueued_course_ids decides "unqueued").
        """
        return _without(_listed(self._connection.execute("""SELECT u.unit_id,u.content_id,u.ability,u.due_at_utc,
            u.scheduler_state_json,EXISTS (SELECT 1 FROM learning_question q WHERE q.unit_id=u.unit_id AND q.status='pending') AS queued
            FROM learning_unit u WHERE u.suspended=0 AND u.review_count>0""").fetchall()), exclude)

    def pending_course_headers(self, enabled: Iterable[str]) -> list[sqlite3.Row]:
        """Visible course queue headers; includes retained diagnostic reservations, excludes retired abilities."""
        kinds = tuple(enabled)
        if not kinds:
            return []
        placeholders = ",".join("?" for _ in kinds)
        return _listed(self._connection.execute(f"""SELECT DISTINCT u.content_id,u.ability,c.stage
            FROM learning_question q JOIN learning_unit u ON u.unit_id=q.unit_id
            JOIN learning_content c ON c.content_id=u.content_id
            WHERE q.status='pending' AND u.suspended=0
            AND q.kind IN ({placeholders})""", kinds).fetchall())

    def unqueued_course_ids(self, abilities: Iterable[str]) -> list[sqlite3.Row]:
        """Unsuspended abilities with no pending question of any kind.

        A disabled or reserved pending question still owns that ability's queue
        position. This is intentionally not the public eligible-pending reader.
        """
        abilities = tuple(abilities)
        if not abilities:
            return []
        placeholders = ",".join("?" for _ in abilities)
        return self._connection.execute(f"""SELECT DISTINCT u.content_id
            FROM learning_unit u WHERE u.suspended=0 AND u.ability IN ({placeholders})
            AND NOT EXISTS (SELECT 1 FROM learning_question q
                WHERE q.unit_id=u.unit_id AND q.status='pending')""", abilities).fetchall()

    def pending_abilities(self, content_id: str) -> set[str]:
        """Queue ownership includes paused, reserved and disabled questions."""
        return {row[0] for row in self._connection.execute("""SELECT u.ability
            FROM learning_question q JOIN learning_unit u ON u.unit_id=q.unit_id
            WHERE u.content_id=? AND q.status='pending'""", (content_id,))}

    def pending_question_snapshots(self, content_id: str) -> list[tuple[str, str]]:
        """(ability, snapshot_json) of the lesson's pending questions: the rows pending_abilities counts."""
        return [(row[0], row[1]) for row in self._connection.execute("""SELECT u.ability,q.snapshot_json
            FROM learning_question q JOIN learning_unit u ON u.unit_id=q.unit_id
            WHERE u.content_id=? AND q.status='pending' ORDER BY q.rowid""", (content_id,))]

    def read_only_lessons(self, *, lesson_ids=None) -> dict:
        """read_only_lessons.read_only_lessons on this connection: {content_id: {position, stage, read}}.
        lesson_ids: every enrolled lesson's id, when the caller read them in the same pass."""
        from .read_only_lessons import read_only_lessons
        return read_only_lessons(self._connection, lesson_ids=lesson_ids)

    def instruction_ready_ids(self) -> set[str]:
        """Lessons with an instruction-ready unit, and lessons that are only read and were read."""
        from .read_only_lessons import read_lesson_ids
        return {row[0] for row in self._connection.execute(
            "SELECT DISTINCT content_id FROM learning_unit WHERE instruction_ready=1")} | read_lesson_ids(self._connection)

    def introduced_kana_ids(self) -> set[str]:
        """Kana the learner has met, as "kana:<kana id>:<script>".

        A kana card row exists once a kana has been studied in that script
        (suspended rows included: pausing does not unlearn a glyph); word
        skills are not kana. The id form is the study path's kana entry id,
        which question_dependencies "kana" lists use. One read, no write.
        """
        return {f"kana:{row[0]}:{row[1]}" for row in self._connection.execute(
            """SELECT DISTINCT content_id,script FROM study_card
            WHERE script IN ('hiragana','katakana')
            AND skill NOT IN ('word_kana','word_meaning_kana','word_romaji')""")}

    def course_count(self) -> int:
        return self._connection.execute("SELECT COUNT(*) FROM learning_content").fetchone()[0]

    def reviewed_course_count(self) -> int:
        from .read_only_lessons import retired_ability
        return len({row[0] for row in self._connection.execute(
            "SELECT DISTINCT content_id,ability FROM learning_unit WHERE review_count>0")
            if not retired_ability(row[0], row[1])})

    def course_ids_page(self, limit: int, offset: int) -> tuple[str, ...]:
        """Insertion order, independently of content-id sorting or due dates."""
        return tuple(row[0] for row in self._connection.execute(
            "SELECT content_id FROM learning_content ORDER BY rowid LIMIT ? OFFSET ?", (limit, offset)))

    def course_row(self, content_id: str) -> sqlite3.Row | None:
        """Raw content-level teaching state; no per-ability introduction projection."""
        return self._connection.execute(
            "SELECT * FROM learning_content WHERE content_id=?", (content_id,)).fetchone()

    def course_introduction_header(self, content_id: str) -> sqlite3.Row | None:
        """Small enrollment-transaction view, without loading the lesson payload."""
        return self._connection.execute(
            'SELECT stage,checkpoint_json,introduction_id FROM learning_content WHERE content_id=?',
            (content_id,)).fetchone()

    def latest_primary_event(self, unit_id: str) -> sqlite3.Row | None:
        """The unit's latest primary event by time; insertion order breaks ties.

        The single definition behind the tutor anchor, the auxiliary-evidence
        course anchor and the retention-check anchor. Restored or
        corrected rows may be stored out of time order, so rowid alone is not
        "latest".
        """
        return self._connection.execute("""SELECT * FROM learning_event
            WHERE unit_id=? AND role='primary' ORDER BY occurred_at_utc DESC,rowid DESC LIMIT 1""",
            (unit_id,)).fetchone()

    def course_answer_history(self, content_id: str) -> Iterator[sqlite3.Row]:
        """All finalized formal answers for one lesson, excluding withdrawn evidence.

        Older formal reviews need not have a matching evidence row. The unit
        index keeps this independent of other courses and the recent feed.
        """
        return iter(self._connection.execute("""
            SELECT u.unit_id,e.question_id,e.occurred_at_utc,e.outcome,e.assisted,e.rating,q.snapshot_json,q.result_json,
                   json_type(q.draft_json,'$.transfer_disputed') IS 'true' AS transfer_disputed
            FROM learning_unit u JOIN learning_event e USING(unit_id)
            LEFT JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=u.unit_id
            LEFT JOIN learning_evidence v ON v.event_id='course:' || e.event_id
            WHERE u.content_id=? AND e.role='primary' AND COALESCE(v.retracted,0)=0
              AND e.outcome IN ('correct','incorrect','revealed')
            ORDER BY e.occurred_at_utc,e.rowid""", (content_id,)))

    def course_sentence_sources(self, exclude_id: str = "") -> Iterator[sqlite3.Row]:
        """Stream retained course sources, including archived and ungraded exposures.

        The caller decides visibility and audio success. No recency window, active
        lesson filter or score filter: suspension and undo do not undo seeing text.
        """
        yield from self._connection.execute("""
            SELECT 'question' AS source,u.content_id,q.snapshot_json,q.draft_json,q.result_json
            FROM learning_question q JOIN learning_unit u USING(unit_id)
            WHERE q.question_id<>? AND (q.result_json IS NOT NULL OR q.draft_json<>'{}')""", (exclude_id,))
        yield from self._other_sentence_sources()

    def _sentence_payloads(self):
        yield from self._connection.execute("SELECT payload FROM dispatch_seen")

    def bridge_reader(self):
        from .bridge_exposure import reader
        return reader(self._connection, self._sentence_deltas())

    def _sentence_deltas(self):
        yield from self._connection.execute("""
            SELECT 'question' AS source,u.content_id,q.snapshot_json,q.draft_json,q.result_json
            FROM dispatch_sentence d JOIN learning_question q USING(question_id)
            JOIN learning_unit u USING(unit_id) WHERE d.payload IS NULL AND q.question_id<>''""")
        yield from self._other_sentence_sources()

    def _other_sentence_sources(self):
        yield from self._connection.execute("""
            SELECT 'lesson' AS source,content_id,content_json AS snapshot_json,
                   checkpoint_json AS draft_json,NULL AS result_json
            FROM learning_content WHERE checkpoint_json LIKE '%instruction_exposed_at_utc%'
            UNION ALL
            SELECT 'lesson', c.content_id, c.content_json, json_extract(a.value,'$.checkpoint_json'), NULL
            FROM app_setting s JOIN learning_content c
              ON c.content_id=json_extract(s.value_json,'$.content_id')
            JOIN json_each(s.value_json,'$.additions') a
            WHERE s.key GLOB 'ability_teaching_v1:*'
              AND json_extract(a.value,'$.checkpoint_json') LIKE '%instruction_exposed_at_utc%'""")
        yield from self._connection.execute("""
            SELECT 'practice' AS source,target_id AS content_id,snapshot_json,
                   NULL AS draft_json,NULL AS result_json
            FROM learning_evidence
            WHERE source='course' AND role='exposure' AND retracted=0
              AND outcome IN ('correct','incorrect','revealed','unresolved')
              AND NOT EXISTS (
                  SELECT 1 FROM learning_question q WHERE q.question_id=
                  CASE WHEN json_valid(learning_evidence.snapshot_json)
                       THEN json_extract(learning_evidence.snapshot_json,'$.question_id') END)""")

    def course_reading_rechecks(self, content_id: str) -> Iterator[sqlite3.Row]:
        """Voluntary rechecks have their own receipts, never a formal review."""
        return iter(self._connection.execute("""
            SELECT event_id,occurred_at_utc,outcome,snapshot_json FROM learning_evidence
            WHERE target_id=? AND source='course' AND role='exposure' AND eligible=0 AND retracted=0
              AND event_id GLOB 'reading-recheck:*' AND outcome IN ('correct','incorrect','unresolved')
            ORDER BY occurred_at_utc,event_id""", (content_id,)))

    def latest_primary_rating(self, unit_id: str) -> sqlite3.Row | None:
        return self._connection.execute("""SELECT rating,occurred_at_utc FROM learning_event
            WHERE unit_id=? AND role='primary' ORDER BY rowid DESC LIMIT 1""", (unit_id,)).fetchone()

    def learned_members(self) -> frozenset[str]:
        """The review filter's members with a formally rated state: lesson content ids with a rated listed unit
        and kana entry ids ("kana:<id>:<script>") with a reviewed card (what 加练 may serve)."""
        from .read_only_lessons import retired_ability
        found = set()
        try:
            found.update(row[0] for row in self._connection.execute(
                "SELECT DISTINCT content_id,ability FROM learning_unit WHERE review_count>0")
                if not retired_ability(row[0], row[1]))
        except sqlite3.OperationalError:
            pass
        try:
            found.update(f"kana:{row[0]}:{row[1]}" for row in self._connection.execute(
                "SELECT DISTINCT content_id,script FROM study_card WHERE review_count>0"))
        except sqlite3.OperationalError:
            pass
        return frozenset(found)

    def rated_unit_rows(self) -> Iterator[sqlite3.Row]:
        """Formally rated, unsuspended course units without a retention reservation, in unit order, each with its
        pending question when it has one (question_id, q_kind, q_snapshot_json, q_not_before_utc; NULL without);
        LearningStore.iter_rated_units filters them. The cursor belongs to this connection."""
        return self._connection.execute("""SELECT u.unit_id,u.content_id,u.ability,u.suspended,u.instruction_ready,
                u.due_at_utc,u.probe_due_at_utc,u.review_count,u.scheduler_state_json,
                q.question_id,q.kind AS q_kind,q.snapshot_json AS q_snapshot_json,q.not_before_utc AS q_not_before_utc
                FROM learning_unit u LEFT JOIN learning_question q ON q.unit_id=u.unit_id AND q.status='pending'
                WHERE u.review_count>0 AND u.scheduler_state_json IS NOT NULL AND NOT u.suspended
                AND NOT EXISTS (SELECT 1 FROM app_setting a WHERE a.key='retention_reservation_v1:' || u.unit_id)
                ORDER BY u.rowid""")

    def missing_course_units(self):
        """Same stable order as items_needing_questions and its nested units."""
        return self._connection.execute("""
            SELECT u.content_id,u.ability,u.unit_id,c.exposure_group,
                COALESCE(d.attempts,(SELECT COUNT(*) FROM learning_event e WHERE e.unit_id=u.unit_id))
                    AS attempt_count
            FROM learning_content c JOIN learning_unit u USING(content_id)
            LEFT JOIN dispatch_unit d USING(unit_id)
            WHERE NOT u.suspended AND NOT EXISTS (SELECT 1 FROM learning_question q
                WHERE q.unit_id=u.unit_id AND q.status='pending')
            ORDER BY c.rowid,u.rowid""")

    def large_queue_gap(self, *, minimum=16) -> bool:
        """Keep single additions inline, send bulk round planning to the reader."""
        return self._connection.execute("""SELECT 1 FROM learning_unit u WHERE NOT EXISTS (
            SELECT 1 FROM learning_question q WHERE q.unit_id=u.unit_id AND q.status='pending')
              LIMIT 1 OFFSET ?""", (minimum - 1,)).fetchone() is not None

    def unit_started(self, unit_id):
        return self._connection.execute("SELECT 1 FROM learning_event WHERE unit_id=? LIMIT 1",
                                        (unit_id,)).fetchone() is not None

    def enrolled_ability_names(self):
        """Lesson membership in the same order as list_items, without FSRS payloads."""
        return self._connection.execute("SELECT content_id,ability FROM learning_unit ORDER BY rowid")

    def enrolled_unit(self, content_id, ability):
        return self._connection.execute("SELECT * FROM learning_unit WHERE content_id=? AND ability=?",
                                        (content_id, ability)).fetchone()

    def unit_by_id(self, unit_id):
        return self._connection.execute("SELECT * FROM learning_unit WHERE unit_id=?", (unit_id,)).fetchone()

    def course_question_exists(self, qid):
        return self._connection.execute("SELECT 1 FROM learning_question WHERE question_id=?",
                                        (qid,)).fetchone() is not None

    def queue_lesson(self, cid):
        return self._connection.execute(
            "SELECT revision,content_json,exposure_group FROM learning_content WHERE content_id=?", (cid,)
        ).fetchone()

    def dispatch_units(self, ids):
        """Only the live eligibility and ranking fields of still-unpublished candidates."""
        keys = tuple(ids)
        for start in range(0, len(keys), 400):
            chunk = keys[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            yield from self._connection.execute(f"""
                SELECT u.unit_id,u.content_id,u.ability,u.suspended,u.instruction_ready,
                       u.due_at_utc,u.probe_due_at_utc,u.review_count,u.scheduler_state_json,
                       r.value_json AS queue_reservation,c.revision AS queue_revision
                FROM learning_unit u JOIN learning_content c USING(content_id)
                LEFT JOIN app_setting r ON r.key='retention_reservation_v1:' || u.unit_id
                WHERE u.unit_id IN ({marks})
                  AND NOT EXISTS (SELECT 1 FROM learning_question q
                                  WHERE q.unit_id=u.unit_id AND q.status='pending')""", chunk)

    def queue_units(self, keys, *, by_unit_id=False):
        """Unit, pending, reservation and cooldown facts for a proposed queue batch."""
        column = "u.unit_id" if by_unit_id else "u.content_id"
        keys = tuple(dict.fromkeys(keys))
        for start in range(0, len(keys), 400):
            chunk = keys[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            yield from self._connection.execute(f"""
                SELECT u.*, q.question_id AS queue_pending, r.value_json AS queue_reservation,
                       c.checkpoint_json AS queue_checkpoint,
                       (SELECT result_json FROM learning_event e WHERE e.unit_id=u.unit_id
                        ORDER BY e.rowid DESC LIMIT 1) AS queue_latest_result
                FROM learning_unit u JOIN learning_content c USING(content_id)
                LEFT JOIN learning_question q ON q.unit_id=u.unit_id AND q.status='pending'
                LEFT JOIN app_setting r ON r.key='retention_reservation_v1:' || u.unit_id
                WHERE {column} IN ({marks})""", chunk)

    def queue_lessons(self, ids):
        ids = tuple(dict.fromkeys(ids))
        for start in range(0, len(ids), 400):
            chunk = ids[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            yield from self._connection.execute(
                f"SELECT content_id,revision,content_json,exposure_group FROM learning_content "
                f"WHERE content_id IN ({marks})", chunk)

    def queue_existing_question_ids(self, ids):
        ids = tuple(dict.fromkeys(ids))
        for start in range(0, len(ids), 400):
            chunk = ids[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            yield from (row[0] for row in self._connection.execute(
                f"SELECT question_id FROM learning_question WHERE question_id IN ({marks})", chunk))

    def question_deltas(self, prefix):
        """Fetch the local question namespace by indexed prefix, without scanning attempts."""
        return self._connection.execute("SELECT key,value_json FROM app_setting WHERE key GLOB ?", (prefix + "*",))

    def existing_setting_keys(self, keys):
        keys = tuple(dict.fromkeys(keys))
        for start in range(0, len(keys), 400):
            chunk = keys[start:start + 400]
            marks = ",".join("?" for _ in chunk)
            yield from (row[0] for row in self._connection.execute(
                f"SELECT key FROM app_setting WHERE key IN ({marks})", chunk))

    def first_pending_question_id(self, unit_id: str) -> str | None:
        """Any retained pending snapshot, without eligibility/reservation filters."""
        row = self._connection.execute(
            "SELECT question_id FROM learning_question WHERE unit_id=? AND status='pending'", (unit_id,)).fetchone()
        return row[0] if row else None

    def pending_course_entry(self, unit_id: str) -> tuple[str | None, bool]:
        """The retained question and whether a retention session owns its direction."""
        row = self._connection.execute("""
            SELECT q.question_id, EXISTS (SELECT 1 FROM app_setting a
                WHERE a.key='retention_reservation_v1:' || q.unit_id)
            FROM learning_question q WHERE q.unit_id=? AND q.status='pending'""", (unit_id,)).fetchone()
        return (row[0], bool(row[1])) if row else (None, False)

    def diagnostic_scope_rows(self, *, exclude: Iterable[str] = ()) -> list[dict]:
        """Lessons with an unsuspended listed ability, in the order they were introduced.

        The abilities are aggregated per lesson in Python before joining content metadata:
        grouping the join in SQL puts every lesson's whole content_json into SQLite's sorter
        once per ability (which hit temp-file limits on Android, native8), and Python-side
        filtering excludes abilities retired by a content update.
        """
        from .read_only_lessons import retired_ability
        excluded = frozenset(exclude)
        stats: dict[str, list] = {}
        for cid, ability, review_count, stability in self._connection.execute("""SELECT content_id,ability,
                review_count,json_extract(scheduler_state_json,'$.stability')
                FROM learning_unit WHERE suspended=0"""):
            if cid in excluded or retired_ability(cid, ability):
                continue
            acc = stats.setdefault(cid, [0, 0.0, 0])
            acc[0] += int(review_count or 0)
            if stability is not None:
                acc[1] += float(stability)
                acc[2] += 1
        if not stats:
            return []
        result = []
        for row in self._connection.execute("""SELECT content_id,family,
                json_extract(content_json,'$.title') AS title,
                json_extract(content_json,'$.domain') AS domain
                FROM learning_content ORDER BY introduced_at_utc,content_id"""):
            acc = stats.get(row["content_id"])
            if acc is None:
                continue
            result.append({
                "content_id": row["content_id"],
                "family": row["family"],
                "title": row["title"],
                "domain": row["domain"],
                "reviews": acc[0],
                "stability": (acc[1] / acc[2]) if acc[2] else 0,
            })
        return result

    def review_observations(self, start, end, *, target=None, ability=None):
        """Only independent, unretracted results for the current course revision."""
        from .learning_evidence import tables_present
        if not tables_present(self._connection) or not self.has_course_table():
            return []
        sql = """SELECT e.target_id,e.ability,e.content_revision,e.outcome,e.occurred_at_utc
                 FROM learning_evidence e JOIN learning_content c
                 ON e.target_id=c.content_id AND e.content_revision=c.revision
                 WHERE e.eligible=1 AND e.retracted=0 AND e.assisted=0
                 AND e.outcome IN ('correct','incorrect') AND e.occurred_at_utc BETWEEN ? AND ?"""
        args = [start.isoformat(), end.isoformat()]
        if target is not None:
            sql += " AND e.target_id=? AND e.ability=?"
            args.extend([target, ability])
        sql += " ORDER BY e.occurred_at_utc DESC,e.event_id DESC LIMIT ?"
        return self._connection.execute(sql, (*args, 96 if target is not None else 256)).fetchall()

    def recent_evidence_rows(self) -> list[sqlite3.Row]:
        """Bounded raw 64-row tail; callers keep eligibility/retraction policy."""
        from .learning_evidence import tables_present
        if not tables_present(self._connection):
            return []
        return self._connection.execute("""SELECT target_id,eligible,retracted FROM (
            SELECT rowid AS event_order,target_id,eligible,retracted FROM learning_evidence
            ORDER BY rowid DESC LIMIT 64) ORDER BY event_order DESC""").fetchall()

    def unanswered_course_rows(self) -> list[sqlite3.Row]:
        """All unsubmitted retained course drafts, including paused/reserved units."""
        return self._connection.execute("""SELECT q.question_id,u.content_id,q.draft_json,u.ability
            FROM learning_question q JOIN learning_unit u ON u.unit_id=q.unit_id
            WHERE q.status='pending' AND q.result_json IS NULL""").fetchall()

    def course_suspensions(self, content_id: str) -> dict[str, int]:
        return {row['ability']: row['suspended'] for row in self._connection.execute(
            'SELECT ability,suspended FROM learning_unit WHERE content_id=?', (content_id,))}

    def pending_course_modes(self, content_id: str) -> set[tuple[str, str]]:
        return {(row['kind'], row['ability']) for row in self._connection.execute(
            """SELECT q.kind,u.ability FROM learning_question q JOIN learning_unit u USING(unit_id)
            WHERE u.content_id=? AND q.status='pending'""", (content_id,))}

    def assessed_course_candidates(self, *, exclude: Iterable[str] = ()) -> list[sqlite3.Row]:
        return _without(self._connection.execute("""SELECT c.content_id FROM learning_content c
        WHERE EXISTS (
            SELECT 1 FROM learning_unit u WHERE u.content_id=c.content_id
            AND u.suspended=0 AND u.instruction_ready<>0 AND u.review_count>0
            AND EXISTS (SELECT 1 FROM learning_event e WHERE e.unit_id=u.unit_id
                AND e.role='primary' AND e.assisted=0
                AND e.outcome IN ('correct','incorrect')))
        ORDER BY c.rowid""").fetchall(), exclude)

    def grammar_transfer_attempts(self, content_id: str, revision: str, event_ids: Iterable[str]) -> dict:
        """Exact unretracted mistakes and intervening successes of this application plan.

        The submitted form stays local to error matching. It never enters the
        general practice history, question snapshot or selection result.
        """
        return self._review_attempts(content_id, revision, event_ids, "grammar", "application")

    def word_segment_attempt(self, content_id: str, revision: str, event_id: str):
        """Read just this word-use receipt, with the same exclusions as grammar transfer."""
        return self._review_attempts(content_id, revision, (event_id,), "word", "use").get(event_id)

    def word_recovery_attempts(self, content_id: str, revision: str, event_ids: Iterable[str]) -> dict:
        """One recall miss and its two completed support steps, checked against live evidence."""
        ids = tuple(event_ids)
        if len(ids) != 3 or len(set(ids)) != 3:
            return {}
        return self._review_attempts(content_id, revision, ids, "word", "use", check_typo=ids[0])

    def _review_attempts(self, content_id, revision, event_ids, family, ability, *, check_typo=None):
        from .learning_evidence import tables_present
        ids = tuple(dict.fromkeys(event_ids))
        if not 1 <= len(ids) <= 24 or not self.has_course_table() or not tables_present(self._connection):
            return {}
        marks = ",".join("?" for _ in ids)
        rows = self._connection.execute(f"""
            SELECT e.event_id,q.question_id,q.snapshot_json,
                CASE WHEN e.outcome='incorrect' THEN json_extract(e.result_json,'$.answer.answered_text') END
            FROM learning_event e JOIN learning_question q USING(question_id)
            JOIN learning_unit u ON u.unit_id=e.unit_id
            JOIN learning_content c ON c.content_id=u.content_id
            JOIN learning_evidence v ON v.event_id='course:' || e.event_id
            WHERE e.event_id IN ({marks}) AND e.role='primary'
            AND e.assisted=0 AND q.status='completed'
            AND u.content_id=? AND c.revision=? AND c.family=?
            AND u.suspended=0 AND u.ability=?
            AND v.target_id=u.content_id AND v.ability=u.ability AND v.content_revision=c.revision
            AND v.source='course' AND v.role='primary' AND v.eligible=1
            AND v.outcome=e.outcome AND v.assisted=0 AND v.retracted=0
            AND q.kind=v.kind AND q.unit_id=u.unit_id
            AND json_type(e.result_json,'$.scheduled')='true'
            AND json_type(e.result_json,'$.answer.assisted')='false'
            AND json_extract(e.result_json,'$.answer.outcome')=e.outcome
            AND ((e.outcome='incorrect' AND json_type(e.result_json,'$.answer.correct')='false'
                  AND json_type(e.result_json,'$.answer.answered_text')='text')
                 OR (e.outcome='correct' AND e.rating>1 AND json_type(e.result_json,'$.answer.correct')='true'))
            """, (*ids, content_id, revision, family, ability))
        receipts = {}
        for event_id, question_id, snapshot, form in rows:
            if event_id == check_typo:
                key = question_id, content_id, revision
                if self.reading_reports([key]).get(key) == "typo":
                    return {}
            receipts[event_id] = snapshot, form
        return receipts

    def heard_transfer_words(self, expected: dict[str, tuple[str, str]]) -> set[str]:
        """Confirm a sound-first result for kana-only targets that have no reading task.

        The caller supplies the current lesson revision and exact spoken form.
        A later listening miss or an option preview displaces older successes.
        This is never returned as evidence of an independent reading answer.
        """
        from .learning_evidence import tables_present
        from .read_only_lessons import retired_ability
        if not expected or not self.has_course_table() or not tables_present(self._connection):
            return set()
        ids = tuple(expected)
        heard = set()
        for offset in range(0, len(ids), 400):
            chunk = ids[offset:offset + 400]
            marks = ",".join("?" for _ in chunk)
            rows = self._connection.execute(f"""
                SELECT u.content_id,c.revision,json_extract(q.snapshot_json,'$.audio_text')
                FROM learning_unit u JOIN learning_content c USING(content_id)
                JOIN learning_event e ON e.rowid=(
                    SELECT last.rowid FROM learning_event last
                    WHERE last.unit_id=u.unit_id AND last.role='primary' ORDER BY last.rowid DESC LIMIT 1)
                JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=u.unit_id
                JOIN learning_evidence v ON v.event_id='course:' || e.event_id
                WHERE u.content_id IN ({marks}) AND c.family='word'
                AND u.ability='listening' AND u.suspended=0 AND u.instruction_ready=1 AND u.review_count>0
                AND e.outcome='correct' AND e.assisted=0 AND e.rating>1
                AND v.target_id=u.content_id AND v.ability=u.ability AND v.content_revision=c.revision
                AND v.source='course' AND v.role='primary' AND v.eligible=1
                AND v.outcome='correct' AND v.assisted=0 AND v.retracted=0
                AND v.kind=q.kind AND q.kind IN ('vocab_audio_meaning','vocab_audio_word')
                AND json_type(q.draft_json,'$.audio_ok')='true'
                AND json_type(q.draft_json,'$.options_before_audio')='false'""", chunk)
            for cid, revision, text in rows:
                if expected[cid] == (revision, text) and not retired_ability(cid, "listening"):
                    heard.add(cid)
        return heard

    def word_background_answers(self, content_ids: Iterable[str]) -> dict[str, frozenset[str]]:
        """Latest scored word answers supported by current, unretracted course evidence.

        Find the latest formal attempt *before* judging success. Earlier successes
        cannot hide a later miss, hint or invalidation. Unrated checks never earn
        credit. A voluntary guess report can only qualify its own reading answer.
        """
        return self._background_answers(content_ids, "word")

    def grammar_background_answers(self, content_ids: Iterable[str]) -> dict[str, frozenset[str]]:
        """A rule needs a current independent comprehension answer, not merely an introduction."""
        return self._background_answers(content_ids, "grammar")

    def _background_answers(self, content_ids, family):
        from .learning_evidence import rule_comprehension_snapshot, tables_present
        from .read_only_lessons import retired_ability
        wanted = tuple(dict.fromkeys(content_ids))
        if not wanted or not self.has_course_table() or not tables_present(self._connection):
            return {}
        found = {}
        reading = []
        for offset in range(0, len(wanted), 400):
            chunk = wanted[offset:offset + 400]
            marks = ",".join("?" for _ in chunk)
            rows = self._connection.execute(f"""
                SELECT u.content_id,u.ability,e.question_id,c.revision,
                       CASE WHEN c.family='grammar' THEN q.snapshot_json END
                FROM learning_unit u JOIN learning_content c USING(content_id)
                JOIN learning_event e ON e.rowid=(
                    SELECT last.rowid FROM learning_event last
                    WHERE last.unit_id=u.unit_id AND last.role='primary' ORDER BY last.rowid DESC LIMIT 1)
                JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=u.unit_id
                JOIN learning_evidence v ON v.event_id='course:' || e.event_id
                WHERE u.content_id IN ({marks}) AND c.family=?
                AND (u.ability='understanding' OR (c.family='word' AND u.ability='reading')) AND u.suspended=0
                AND u.instruction_ready=1 AND u.review_count>0
                AND e.outcome='correct' AND e.assisted=0 AND e.rating>1
                AND json_type(e.result_json,'$.answer.presentation.translation_opened') IS NOT 'true'
                AND json_type(q.snapshot_json,'$.guided') IS NOT 'true'
                AND json_type(q.snapshot_json,'$.day0_practice') IS NOT 'true'
                AND v.kind=q.kind
                AND (c.family='word' OR q.kind='grammar_meaning' OR
                     (q.kind='grammar_audio_meaning' AND json_type(q.draft_json,'$.audio_ok')='true'
                      AND json_type(q.draft_json,'$.options_before_audio')='false'))
                AND v.target_id=u.content_id AND v.ability=u.ability AND v.content_revision=c.revision
                AND v.source='course' AND v.role='primary' AND v.eligible=1
                AND v.outcome='correct' AND v.assisted=0 AND v.retracted=0""", (*chunk, family))
            for cid, ability, question_id, revision, snapshot in rows:
                if retired_ability(cid, ability) or (snapshot and not rule_comprehension_snapshot(snapshot, cid, revision)):
                    continue
                found.setdefault(cid, set()).add(ability)
                if ability == "reading":
                    reading.append((question_id, cid, revision))
        for (_, cid, _), report in self.reading_reports(reading).items():
            if report in ("guessed", "unsure"):
                found[cid].discard("reading")
        return {cid: frozenset(keys) for cid, keys in found.items() if keys}

    def course_independent_evidence(self) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""
        SELECT unit_id,
            SUM(CASE WHEN assisted=0 AND outcome IN ('correct','incorrect') THEN 1 ELSE 0 END) AS attempts,
            SUM(CASE WHEN outcome='correct' AND assisted=0 AND rating>1 THEN 1 ELSE 0 END) AS successes
        FROM learning_event WHERE role='primary'
        AND json_type(result_json,'$.answer.presentation.translation_opened') IS NOT 'true'
        GROUP BY unit_id"""))

    def reading_reports(self, sources, now: datetime | None = None) -> dict:
        """Optional reports belong to the exact source question, word and revision."""
        from .learning_evidence import recheck_event_id
        owners = {(recheck_event_id(qid), cid, revision): (qid, cid, revision) for qid, cid, revision in sources}
        ids = list(dict.fromkeys(key[0] for key in owners))
        cutoff = now.isoformat() if now is not None else None
        reports = {}
        for offset in range(0, len(ids), 400):
            chunk = ids[offset:offset + 400]
            marks = ",".join("?" for _ in chunk)
            for event, cid, revision, report in self._connection.execute(f"""
                    SELECT event_id,target_id,content_revision,json_extract(snapshot_json,'$.reading_self_report')
                    FROM learning_evidence WHERE event_id IN ({marks}) AND source='course'
                    AND role='exposure' AND eligible=0 AND retracted=0 AND ability='reading'
                    AND (? IS NULL OR julianday(occurred_at_utc)<=julianday(?))
                    AND json_extract(snapshot_json,'$.selection_reason')='post_answer_reading_recheck'
                    """, (*chunk, cutoff, cutoff)):
                key = owners.get((event, cid, revision))
                if key and isinstance(report, str):
                    reports[key] = report
        return reports

    def reading_followups(self, start: datetime, now: datetime):
        """Retain assisted/unknown first attempts as boundaries, never skip ahead to a better result."""
        rows = list(self._connection.execute("""
            SELECT u.content_id, c.revision, e.question_id, e.occurred_at_utc, e.outcome, e.assisted, e.rating,
                   q.snapshot_json, q.result_json,
                   (v.source='course' AND v.role='primary' AND v.eligible=1 AND v.assisted=0
                    AND v.outcome=e.outcome AND v.ability=u.ability AND v.target_id=u.content_id
                    AND v.content_revision=c.revision AND v.kind=q.kind AND q.status='completed'
                    AND json_type(e.result_json,'$.scheduled')='true'
                    AND json_type(e.result_json,'$.answer.assisted')='false'
                    AND json_type(e.result_json,'$.answer.presentation.audio_used') IS NOT 'true'
                    AND json_type(e.result_json,'$.answer.presentation.translation_opened') IS NOT 'true'
                    AND json_extract(e.result_json,'$.answer.outcome')=e.outcome
                    AND json_extract(e.result_json,'$.answer.answered_text')=
                        json_extract(q.result_json,'$.answered_text')) AS current_evidence,
                   -- A scheduled answer can be an exposure in the evidence ledger
                   -- (revealed or helped). Count the work, never an independent hit.
                   (v.source='course' AND v.role IN ('primary','exposure') AND v.outcome=e.outcome
                    AND v.ability=u.ability AND v.target_id=u.content_id AND v.content_revision=c.revision
                    AND v.kind=q.kind AND q.status='completed' AND json_type(e.result_json,'$.scheduled')='true'
                    AND json_extract(e.result_json,'$.answer.outcome')=e.outcome
                    AND json_extract(e.result_json,'$.answer.answered_text')=
                        json_extract(q.result_json,'$.answered_text')) AS recorded_attempt
            FROM learning_event e JOIN learning_unit u ON e.unit_id=u.unit_id
            JOIN learning_content c ON c.content_id=u.content_id
            LEFT JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=u.unit_id
            LEFT JOIN learning_evidence v ON v.event_id='course:' || e.event_id
            WHERE c.family='word' AND u.ability='reading' AND e.role='primary' AND COALESCE(v.retracted,0)=0
              AND e.occurred_at_utc>=? AND e.occurred_at_utc<=?
              AND julianday(COALESCE(json_extract(e.result_json,'$.finalized_at_utc'),e.occurred_at_utc))<=julianday(?)
            ORDER BY e.occurred_at_utc, e.rowid""", (start.isoformat(), now.isoformat(), now.isoformat())))
        reports = self.reading_reports(((r["question_id"], r["content_id"], r["revision"]) for r in rows
                                        if r["question_id"]), now)
        for row in rows:
            yield row, reports.get((row["question_id"], row["content_id"], row["revision"]))

    def latest_word_checks(self, ability: str, now: datetime, *,
                           content_id: str | None = None) -> Iterator[tuple[sqlite3.Row, str | None]]:
        """One last formal answer per active word direction, with its own optional reading report."""
        if ability not in ("reading", "understanding", "listening", "use"):
            return
        rows = self._latest_checks("word", ability, now, content_id)
        reports = self.reading_reports(((r["question_id"], r["content_id"], r["revision"]) for r in rows
                                        if ability == "reading" or r["kind"] == "vocab_recall"), now)
        for row in rows:
            report = reports.get((row["question_id"], row["content_id"], row["revision"]))
            yield row, report

    def latest_grammar_checks(self, now: datetime, *, content_id: str | None = None):
        """Select the latest understanding event before checking which task it actually tested."""
        return self._latest_checks("grammar", "understanding", now, content_id)

    def _latest_checks(self, family, ability, now, content_id):
        # Withdrawing an answer must not revive an older mistake as the current one.
        return _listed(self._connection.execute("""
            SELECT u.content_id,u.ability,c.revision,e.question_id,e.outcome,e.assisted,e.rating,q.kind,
                   CASE WHEN q.kind IN ('grammar_meaning','listening_comprehension')
                             OR (? IS NOT NULL AND q.kind IN ('vocab_meaning','vocab_audio_meaning'))
                        THEN q.result_json END AS result_json,
                   (v.source='course' AND v.role='primary' AND v.eligible=1 AND v.assisted=0
                    AND v.outcome=e.outcome AND v.ability=u.ability AND v.target_id=u.content_id
                    AND v.content_revision=c.revision AND v.kind=q.kind
                    AND json_type(e.result_json,'$.scheduled')='true'
                    AND json_type(e.result_json,'$.answer.assisted')='false'
                    AND json_type(e.result_json,'$.answer.presentation.translation_opened') IS NOT 'true'
                    AND json_extract(e.result_json,'$.answer.outcome')=e.outcome
                    AND json_extract(e.result_json,'$.answer.answered_text')=
                        json_extract(q.result_json,'$.answered_text')) AS current_evidence,
                   CASE WHEN q.kind IN ('vocab_recall','vocab_meaning','vocab_audio_meaning','vocab_audio_word',
                                        'vocab_orthography','vocab_reading','vocab_reading_choice','grammar_meaning',
                                        'listening_comprehension')
                        THEN q.snapshot_json END AS snapshot_json,
                   julianday(COALESCE(json_extract(e.result_json,'$.finalized_at_utc'),
                                      e.occurred_at_utc)) AS finalized_day,
                   COALESCE(json_extract(e.result_json,'$.finalized_at_utc'),e.occurred_at_utc) AS finalized_at,
                   json_type(q.draft_json,'$.audio_ok') IS 'true' AS played,
                   json_type(q.draft_json,'$.options_before_audio') IS 'true' AS previewed,
                   json_extract(q.result_json,'$.reading_correct') AS reading_correct,
                   json_extract(q.result_json,'$.error_category') AS category,
                   json_type(q.result_json,'$.presentation.translation_opened') IS 'true' AS translated
            FROM learning_unit u JOIN learning_content c USING(content_id)
            JOIN learning_event e ON e.rowid=(
                SELECT last.rowid FROM learning_event last
                WHERE last.unit_id=u.unit_id AND last.role='primary'
                  AND julianday(COALESCE(json_extract(last.result_json,'$.finalized_at_utc'),
                                         last.occurred_at_utc)) <= julianday(?)
                ORDER BY last.rowid DESC LIMIT 1)
            JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=u.unit_id
            LEFT JOIN learning_evidence v ON v.event_id='course:' || e.event_id
            WHERE c.family=? AND u.ability=? AND u.suspended=0 AND u.instruction_ready=1
              AND (c.family!='grammar' OR (q.kind='grammar_meaning'
                   AND json_extract(c.content_json,'$.domain') IS NOT 'pronunciation'))
              AND (u.ability!='use' OR q.kind='vocab_recall' OR (q.kind='vocab_orthography'
                   AND json_extract(q.snapshot_json,'$.input_mode')='choice'))
              AND (? IS NULL OR u.content_id=?)
              AND q.status='completed' AND COALESCE(v.retracted,0)=0
              AND e.outcome IN ('incorrect','correct','revealed')
            """, (content_id, now.isoformat(), family, ability, content_id, content_id)))

    def recent_spelling_steps(self, content_ids: Iterable[str], now: datetime) -> Iterator[sqlite3.Row]:
        """At most three consecutive use events, newest first. Invalid rows must break a sequence."""
        ids = tuple(dict.fromkeys(content_ids))
        for offset in range(0, len(ids), 350):
            chunk = ids[offset:offset + 350]
            marks = ",".join("?" for _ in chunk)
            yield from self._connection.execute(f"""
                SELECT u.content_id,u.ability,c.revision,json_extract(c.content_json,'$.reading') AS reading,
                       e.question_id,e.outcome,e.rating,q.kind,q.snapshot_json,
                       julianday(COALESCE(json_extract(e.result_json,'$.finalized_at_utc'),
                                          e.occurred_at_utc)) AS finalized_day,
                       json_extract(q.result_json,'$.reading_correct') AS reading_correct,
                       json_extract(q.result_json,'$.error_category') AS category,
                       (e.role='primary' AND e.assisted=0 AND q.status='completed'
                        AND v.source='course' AND v.role='primary' AND v.eligible=1 AND v.retracted=0
                        AND v.assisted=0 AND v.target_id=u.content_id AND v.content_revision=c.revision
                        AND v.kind=q.kind AND v.ability=u.ability AND v.outcome=e.outcome
                        AND json_type(e.result_json,'$.scheduled')='true'
                        AND json_type(e.result_json,'$.answer.assisted')='false'
                        AND json_extract(e.result_json,'$.answer.outcome')=e.outcome
                        AND json_extract(q.result_json,'$.outcome')=e.outcome
                        AND json_type(q.result_json,'$.presentation')='object'
                        AND json_type(q.result_json,'$.presentation.translation_opened') IS NOT 'true'
                        AND json_type(e.result_json,'$.answer.presentation.translation_opened') IS NOT 'true'
                        AND json_type(e.result_json,'$.answer.correct')=
                            CASE e.outcome WHEN 'correct' THEN 'true' WHEN 'incorrect' THEN 'false' END
                       ) AS confirmed
                FROM learning_unit u JOIN learning_content c USING(content_id)
                JOIN learning_event e ON e.rowid IN (
                    SELECT last.rowid FROM learning_event last WHERE last.unit_id=u.unit_id
                    AND julianday(COALESCE(json_extract(last.result_json,'$.finalized_at_utc'),
                                           last.occurred_at_utc)) <= julianday(?)
                    ORDER BY last.rowid DESC LIMIT 3)
                LEFT JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=u.unit_id
                LEFT JOIN learning_evidence v ON v.event_id='course:' || e.event_id
                WHERE c.family='word' AND u.ability='use' AND u.suspended=0 AND u.instruction_ready=1
                AND u.content_id IN ({marks}) ORDER BY u.content_id,e.rowid DESC
                """, (now.isoformat(), *chunk))

    def latest_course_outcomes(self) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""
        SELECT unit_id,outcome,
            (assisted OR json_type(result_json,'$.answer.presentation.translation_opened') IS 'true') AS assisted,
            rating FROM learning_event
        WHERE rowid IN (SELECT MAX(rowid) FROM learning_event
                        WHERE role='primary' GROUP BY unit_id)"""))

    def kana_mode_evidence(self) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""
        SELECT e.card_id,COALESCE(json_extract(e.review_log_json,'$.ability_route.skill'),c.skill) AS actual_skill,
            COUNT(*) AS event_count,
            SUM(CASE WHEN assisted=0 AND outcome IN ('correct','answered','self_rated')
                AND rating>1 THEN 1 ELSE 0 END) AS success_count,
            SUM(CASE WHEN assisted=0 AND (outcome='incorrect' OR rating=1) THEN 1 ELSE 0 END) AS failure_count,
            SUM(assisted) AS assisted_count,MAX(occurred_at_utc) AS last_review_at_utc
        FROM review_event e JOIN study_card c USING(card_id) GROUP BY e.card_id,actual_skill"""))

    def recent_kana_history(self, content_id: str) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""
        SELECT e.event_id,e.session_id,e.card_id,e.occurred_at_utc,e.rating,
            e.answered_text,e.assisted,e.outcome,e.duration_ms,e.algorithm_version,
            c.content_id,COALESCE(json_extract(e.review_log_json,'$.ability_route.skill'),c.skill) AS skill,c.script
        FROM review_event e JOIN study_card c USING(card_id)
        WHERE c.content_id=? AND c.skill NOT IN ('word_kana','word_meaning_kana','word_romaji')
        ORDER BY e.occurred_at_utc DESC,e.rowid DESC LIMIT 20""", (content_id,)))

    def kana_skipped_attempts(self, content_id: str) -> sqlite3.Row | None:
        return self._connection.execute(
        """SELECT COUNT(*) FROM practice_attempt WHERE content_id=?
           AND skill NOT IN ('word_kana','word_meaning_kana','word_romaji')""", (content_id,)).fetchone()

    def _unretracted_prerequisite_sql(self) -> str:
        """Keep legacy events without evidence rows and exclude explicit withdrawals of event e."""
        from .learning_evidence import tables_present
        if not tables_present(self._connection):
            return ""
        return """AND NOT EXISTS (SELECT 1 FROM learning_evidence v
                   WHERE v.event_id='course:' || e.event_id AND v.retracted=1)"""

    def independent_prerequisite_rows(self) -> Iterator[sqlite3.Row]:
        """Lessons with a correct unassisted primary answer, then (as 1-tuples) lessons that are only read
        and were read: reading them is all they ask."""
        from itertools import chain
        from .read_only_lessons import read_lesson_ids
        valid = self._unretracted_prerequisite_sql()
        return chain(self._connection.execute(f"""SELECT DISTINCT u.content_id
        FROM learning_unit u WHERE u.ability IN ('understanding','application','reading','use')
        AND EXISTS (SELECT 1 FROM learning_event e WHERE e.unit_id=u.unit_id
            AND e.role='primary' AND e.outcome='correct' AND e.assisted=0 AND e.rating>1
            AND json_type(e.result_json,'$.answer.presentation.translation_opened') IS NOT 'true' {valid})"""),
                     ((cid,) for cid in sorted(read_lesson_ids(self._connection))))

    def course_has_primary_event(self, cid: str) -> sqlite3.Row | None:
        return self._connection.execute("""SELECT 1
        FROM learning_event e JOIN learning_unit u ON u.unit_id=e.unit_id
        WHERE u.content_id=? AND e.role='primary' LIMIT 1""", (cid,)).fetchone()

    def course_has_attempted_check(self, cid: str) -> sqlite3.Row | None:
        """An unretracted, finalized answer without a score counts as a first check attempt."""
        valid = self._unretracted_prerequisite_sql()
        return self._connection.execute(f"""SELECT 1
        FROM learning_event e JOIN learning_unit u ON u.unit_id=e.unit_id
        WHERE u.content_id=? AND e.role='unresolved' {valid} LIMIT 1""", (cid,)).fetchone()

    def course_pending_drafts(self, cid: str) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""SELECT q.draft_json,q.result_json
        FROM learning_question q JOIN learning_unit u ON u.unit_id=q.unit_id
        WHERE u.content_id=? AND q.status='pending'""", (cid,)))

    def suspended_kana_rows(self) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute(
        "SELECT content_id,skill,script,suspended FROM study_card WHERE suspended=1"))

    def kana_has_review_evidence(self, content_id: str, script: str) -> sqlite3.Row | None:
        return self._connection.execute("""SELECT 1 FROM study_card c WHERE c.content_id=? AND c.script=?
        AND (c.review_count>0 OR EXISTS (SELECT 1 FROM review_event e WHERE e.card_id=c.card_id))
        LIMIT 1""", (content_id, script)).fetchone()

    def kana_has_attempt(self, content_id: str, script: str) -> sqlite3.Row | None:
        return self._connection.execute("SELECT 1 FROM practice_attempt WHERE content_id=? AND script=? LIMIT 1",
        (content_id, script)).fetchone()

    def saved_question_snapshots(self, identity: str) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""SELECT json_extract(e.value,'$.question')
        FROM app_setting a, json_each(a.value_json,'$.entries') e
        WHERE (a.key IN ('ai_tutor_v1','ai_practice_v1') OR a.key GLOB 'retention_check_v[12]:*')
        AND json_extract(e.value,'$.question.id')=?""", (identity,)))

    def recent_word_exposures(self, now: datetime, limit: int) -> Iterator[sqlite3.Row]:
        return (row for row in self._connection.execute("""WITH exposures AS (
        SELECT content_id,script,occurred_at_utc,evidence_json FROM word_spelling_attempt
        UNION ALL
        SELECT c.content_id,c.script,e.occurred_at_utc,
            json_extract(CASE WHEN json_valid(e.review_log_json) THEN e.review_log_json ELSE '{}' END,
                '$.word_spelling_evidence') AS evidence_json
        FROM review_event e JOIN study_card c USING(card_id)
        WHERE c.skill IN ('word_kana','word_meaning_kana'))
        SELECT content_id,script,occurred_at_utc,
            json_extract(CASE WHEN json_valid(evidence_json) THEN evidence_json ELSE '{}' END,
                '$.expected') AS expected
        FROM exposures WHERE occurred_at_utc<=?
        ORDER BY occurred_at_utc DESC LIMIT ?""", (now.isoformat(), limit)))

    def first_unfinished_course(self) -> sqlite3.Row | None:
        identities = self.unfinished_course_ids()
        return self._connection.execute('SELECT content_id FROM learning_content WHERE content_id=?',
                                        (identities[0],)).fetchone() if identities else None

    def first_pending_course(self, enabled) -> sqlite3.Row | None:
        from .read_only_lessons import retired_ability
        kinds = tuple(enabled)
        if not kinds:
            return None
        for row in self._connection.execute("""SELECT u.content_id,u.ability FROM learning_question q
        JOIN learning_unit u USING(unit_id) WHERE q.status='pending' AND u.suspended=0
        AND q.kind IN (""" + ",".join("?" for _ in kinds) + ") ORDER BY q.created_at_utc,q.rowid", kinds):
            if not retired_ability(row["content_id"], row["ability"]):
                return row
        return None

    def review_counts_between(self, course: bool, start: str, end: str, now: datetime) -> Iterator[sqlite3.Row]:
        table, identity = ("learning_event", "unit_id") if course else ("review_event", "card_id")
        primary = " AND role='primary'" if course else ""
        return (row for row in self._connection.execute(f"""SELECT {identity},COUNT(*) FROM {table}
        WHERE occurred_at_utc>=? AND occurred_at_utc<? AND occurred_at_utc<=?{primary}
        GROUP BY {identity}""", (start, end, now.isoformat())))

    def kana_prerequisite_rows(self, kinds) -> Iterator[sqlite3.Row]:
        log = "CASE WHEN json_valid(e.review_log_json) THEN e.review_log_json ELSE '{}' END"
        return (row for row in self._connection.execute(f"""SELECT c.content_id,c.script,
        MAX(EXISTS(SELECT 1 FROM review_event e WHERE e.card_id=c.card_id
            AND e.outcome='correct' AND e.assisted=0 AND e.rating>1
            AND COALESCE(json_extract({log},'$.kana_answer_evidence.accepted_homophone'),0)<>1
            AND json_type({log},'$.spelling_correction') IS NULL)) AS ready
        FROM study_card c
        WHERE c.skill IN ({','.join('?' for _ in kinds)})
            AND c.script IN ('hiragana','katakana')
            AND EXISTS(SELECT 1 FROM review_event assessed WHERE assessed.card_id=c.card_id)
        GROUP BY c.content_id,c.script""", kinds))

    def tutor_material_candidates(self, message: str, terms: Iterable[str], candidate_limit: int, *,
                                  exclude: Iterable[str] = ()) -> list[sqlite3.Row]:
        """Scalar matching against independently attempted, unsuspended content."""
        direct = "((length(title)>=2 AND instr(?,title)>0) OR (length(reading)>=2 AND instr(?,reading)>0) OR instr(?,content_id)>0)"
        params = [message, message, message]
        clauses = [direct]
        for term in terms:
            clauses.append('(instr(title,?)>0 OR reading=? OR content_id=?)')
            params.extend([term, term, term])
        return _without(self._connection.execute("""SELECT c.content_id,c.family,
            json_extract(c.content_json,'$.title') AS title,
            json_extract(c.content_json,'$.reading') AS reading
            FROM learning_content c WHERE ("""
            + ' OR '.join(clauses) + """) AND EXISTS (
                SELECT 1 FROM learning_unit u WHERE u.content_id=c.content_id
                AND u.suspended=0 AND u.instruction_ready=1 AND u.review_count>0
                AND EXISTS (SELECT 1 FROM learning_event e WHERE e.unit_id=u.unit_id
                    AND e.role='primary' AND e.assisted=0 AND e.outcome IN ('correct','incorrect')))
            ORDER BY (instr(?,content_id)>0) DESC,
                (length(title)>=2 AND instr(?,title)>0) DESC,
                (length(reading)>=2 AND instr(?,reading)>0) DESC,c.rowid LIMIT ?""",
            [*params, message, message, message, candidate_limit]).fetchall(), exclude)

    def course_scope_rows(self) -> list[sqlite3.Row]:
        """Every enrolled lesson's content_id, family, domain and saved depends_on (JSON text or None).

        For the focus scope: one read of small fields, the
        lesson JSON is not decoded in Python. depends_on is the saved
        snapshot's list, before any overlay of the stored lesson views.
        """
        return self._connection.execute("""SELECT content_id,family,
            json_extract(content_json,'$.domain') AS domain,
            json_extract(content_json,'$.depends_on') AS depends_on
            FROM learning_content ORDER BY rowid""").fetchall()

    def enrolled_lessons_key(self) -> tuple[int, int | None, str | None]:
        """(count, greatest rowid, content_id of that row) of the enrolled lessons: a cheap key of the set.

        The study clock's line map is re-read only when it
        changes. Enrolling appends a row (a greater rowid); removing one lowers
        the count; a removed last row whose rowid is reused by the next
        enrolment shows in its content_id.
        """
        row = self._connection.execute("""SELECT (SELECT COUNT(*) FROM learning_content),rowid,content_id
            FROM learning_content ORDER BY rowid DESC LIMIT 1""").fetchone()
        return (0, None, None) if row is None else (int(row[0]), int(row[1]), str(row[2]))

    def course_content_json(self, content_id: str) -> sqlite3.Row | None:
        return self._connection.execute(
            'SELECT content_json FROM learning_content WHERE content_id=?', (content_id,)).fetchone()

    def latest_review_ratings(self, course: bool, limit: int, skills: Iterable[str] = (), *,
                              reach: int) -> list[int]:
        """Ratings (1-4) of the latest ``limit`` formal reviews among the latest ``reach`` log rows, newest first.

        Records page. A review is a formal answer on a
        scheduling state that had been reviewed before (its state_before_json
        has a last_review); a first rating is not one. Course: learning_event
        rows of role primary with a rating, among the latest ``reach`` primary
        rows. Kana: review_event rows whose routed skill (ability_route.skill,
        else the card's skill) is in ``skills``, word cards left out, among
        the latest ``reach`` review_event rows (word cards included in the
        reach). Newest by the answer's own instant: the reach is read through
        the time indexes (learning_events_day, reviews_time) and stops after
        ``reach`` rows, so the cost does not grow with the history even when
        a direction has fewer than ``limit`` reviews.
        """
        if course:
            return [row[0] for row in self._connection.execute("""SELECT rating FROM (
                SELECT rowid AS row,occurred_at_utc,rating,state_before_json FROM learning_event
                WHERE role='primary' ORDER BY occurred_at_utc DESC,rowid DESC LIMIT ?)
                WHERE rating IS NOT NULL AND json_extract(state_before_json,'$.last_review') IS NOT NULL
                ORDER BY occurred_at_utc DESC,row DESC LIMIT ?""", (int(reach), int(limit)))]
        skills = sorted(set(skills))
        marks = ",".join("?" for _ in skills)
        return [row[0] for row in self._connection.execute(f"""SELECT e.rating FROM (
            SELECT rowid AS row,card_id,occurred_at_utc,rating,review_log_json,state_before_json FROM review_event
            ORDER BY occurred_at_utc DESC,rowid DESC LIMIT ?) e
            JOIN study_card c USING(card_id)
            WHERE c.skill NOT IN ('word_kana','word_meaning_kana','word_romaji')
            AND COALESCE(json_extract(e.review_log_json,'$.ability_route.skill'),c.skill) IN ({marks})
            AND json_extract(e.state_before_json,'$.last_review') IS NOT NULL
            ORDER BY e.occurred_at_utc DESC,e.row DESC LIMIT ?""", (int(reach), *skills, int(limit)))] if skills else []

    def kana_review_exists(self, skills: Iterable[str]) -> bool:
        """Whether the whole kana log holds a formal review of these routed skills (latest_review_ratings' kana
        definition without its reach); one read that stops at the first. Records page: asked
        only for a direction whose latest rows hold none."""
        skills = sorted(set(skills))
        if not skills:
            return False
        marks = ",".join("?" for _ in skills)
        return self._connection.execute(f"""SELECT 1 FROM review_event e JOIN study_card c USING(card_id)
            WHERE c.skill NOT IN ('word_kana','word_meaning_kana','word_romaji')
            AND COALESCE(json_extract(e.review_log_json,'$.ability_route.skill'),c.skill) IN ({marks})
            AND json_extract(e.state_before_json,'$.last_review') IS NOT NULL LIMIT 1""", skills).fetchone() is not None

    def card_adjustment_moves(self, card_kind: str, card_id: str) -> list[sqlite3.Row]:
        """The card's effective auxiliary adjustments: occurred_at_utc, before_due_at_utc, after_due_at_utc.

        Whether a state's due was already brought
        forward within 24 hours is read from these rows. Retracted rows are
        left out; every source (tutor, word spelling, practice) is included.
        Through the index evidence_adjustment_anchor; empty without the table.
        """
        if not self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='learning_aux_adjustment'").fetchone():
            return []
        return self._connection.execute("""SELECT occurred_at_utc,before_due_at_utc,after_due_at_utc
            FROM learning_aux_adjustment WHERE card_kind=? AND card_id=? AND retracted=0""",
            (card_kind, card_id)).fetchall()

    def finalized_kana_reviews(self, batch):
        placeholders = ",".join("?" for _ in batch)
        return self._connection.execute(f"""SELECT c.content_id,c.script,e.review_log_json
                FROM study_card c JOIN review_event e ON e.rowid=(
                    SELECT MAX(previous.rowid) FROM review_event previous
                    WHERE previous.card_id=c.card_id
                    AND instr(previous.review_log_json, '"finalized_at_utc"')>0)
                WHERE c.content_id IN ({placeholders})
                AND c.skill NOT IN ('word_kana','word_meaning_kana','word_romaji')""", batch)

    def practice_exposures(self, content_ids: Iterable[str], since: str) -> list[sqlite3.Row]:
        """Kana practice answers that showed an answer after ``since``: target_id, ability, latest occurred_at_utc.

        A practice-only kana answer writes no
        review event; its one evidence row (source kana, role exposure, event id
        "practice:...") is what the queue's feedback wait reads instead. One
        row per (target, ability); ability is "<script>:<skill>". Through the
        index evidence_target_time; empty without the evidence table.
        """
        ids = list(dict.fromkeys(content_ids))
        if not ids or not self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='learning_evidence'").fetchone():
            return []
        marks = ",".join("?" for _ in ids)
        return self._connection.execute(f"""SELECT target_id,ability,MAX(occurred_at_utc) AS occurred_at_utc
            FROM learning_evidence WHERE target_id IN ({marks}) AND occurred_at_utc>? AND source='kana'
            AND role='exposure' AND retracted=0 AND event_id LIKE 'practice:%' GROUP BY target_id,ability""",
            (*ids, since)).fetchall()

    def practised_positions(self, session_id: str) -> set[int]:
        """Queue positions of a kana session whose practice-only answer was moved past.

        Each writes one evidence row "见过" with the event id
        "practice:<session_id>:<position>" when the learner leaves its result
        page. Read by an index-usable range on the primary key event_id;
        empty without the evidence table.
        """
        if not self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='learning_evidence'").fetchone():
            return set()
        prefix = f"practice:{session_id}:"
        result = set()
        for (event_id,) in self._connection.execute(
                "SELECT event_id FROM learning_evidence WHERE event_id>=? AND event_id<?",
                (prefix, prefix[:-1] + ";")):
            position = event_id[len(prefix):]
            if position.isdigit():
                result.add(int(position))
        return result

    def answered_positions(self, session_id: str) -> set[int]:
        """Queue positions of a kana session with a durable answer (a formal review or a word-spelling attempt)."""
        return {row[0] for row in self._connection.execute("""SELECT question_index FROM session_answer
            WHERE session_id=? UNION SELECT question_index FROM word_spelling_attempt WHERE session_id=?""",
            (session_id, session_id))}

    def repeated_course_attempts(self, question_ids):
        """Return only IDs with an earlier matching submission, regardless of the history filter."""
        ids = tuple(dict.fromkeys(question_ids))
        repeated = set()
        for offset in range(0, len(ids), 400):
            chunk = ids[offset:offset + 400]
            marks = ",".join("?" for _ in chunk)
            rows = self._connection.execute(f"""
                SELECT cur.question_id FROM learning_event cur
                JOIN learning_question q ON q.question_id=cur.question_id AND q.unit_id=cur.unit_id
                WHERE cur.question_id IN ({marks}) AND q.status='completed'
                  AND EXISTS (
                    SELECT 1 FROM learning_event prev
                    JOIN learning_question old ON old.question_id=prev.question_id AND old.unit_id=prev.unit_id
                    LEFT JOIN learning_evidence v ON v.event_id='course:' || prev.event_id
                    WHERE prev.unit_id=cur.unit_id AND old.kind=q.kind AND old.status='completed'
                      AND prev.outcome IN ('correct','incorrect','unresolved') AND COALESCE(v.retracted,0)=0
                      AND (prev.occurred_at_utc < cur.occurred_at_utc
                           OR (prev.occurred_at_utc=cur.occurred_at_utc AND prev.rowid < cur.rowid))
                      AND json_valid(old.snapshot_json) AND json_valid(prev.result_json)
                      AND json_extract(old.snapshot_json,'$.id')=prev.question_id
                      AND length(trim(json_extract(prev.result_json,'$.answer.answered_text')))>0
                      AND json_extract(prev.result_json,'$.answer.outcome')=prev.outcome
                      AND json_extract(old.snapshot_json,'$.target_id','$.revision','$.ability','$.kind',
                                       '$.input_mode','$.prompt','$.task','$.audio_text','$.answer')
                          =json_extract(q.snapshot_json,'$.target_id','$.revision','$.ability','$.kind',
                                        '$.input_mode','$.prompt','$.task','$.audio_text','$.answer')
                      AND CASE WHEN length(json_extract(old.snapshot_json,'$.audio_text'))>0
                          THEN json_type(prev.result_json,'$.answer.presentation.audio_used')='true'
                          ELSE json_type(old.snapshot_json,'$.prompt_visible') IS NOT 'false'
                           AND json_type(old.snapshot_json,'$.has_hidden_transcript') IS NOT 'true'
                           AND json_type(old.snapshot_json,'$.audio_only') IS NOT 'true'
                           AND json_type(old.snapshot_json,'$.requires_audio') IS NOT 'true' END)
                """, chunk)
            repeated.update(row[0] for row in rows)
        return repeated

    def recent_course_events(self, limit: int = 60, *, category: str = "all") -> list[sqlite3.Row]:
        """Bound the selected history, so unrelated later events do not displace rare attempts."""
        rated = "(e.role='primary' AND e.rating IS NOT NULL)"
        current = "COALESCE(v.retracted, 0)=0"
        filters = {
            "all": "1",
            "rated": rated,
            "unrated": f"NOT {rated}",
            "incorrect": f"{rated} AND {current} AND e.outcome='incorrect'",
            "help": f"{rated} AND {current} AND (e.assisted OR translated OR e.outcome='revealed')",
            "reply": f"""{current} AND choice_preview='false'
                AND e.outcome IN ('correct','incorrect','unresolved')
                AND json_type(e.result_json,'$.answer.presentation.audio_used')='true'
                AND json_type(e.result_json,'$.answer.presentation.options_before_audio')='false'
                AND json_type(e.result_json,'$.answer.presentation.reply_before_choices')='text'
                AND length(trim(answered_text))>0""",
        }
        if category not in filters:
            raise ValueError("Unknown course history category")
        if not self._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='learning_event'").fetchone():
            return []
        return self._connection.execute(f"""SELECT u.content_id,u.ability,e.rating,e.outcome,e.assisted,
            e.occurred_at_utc,q.kind,e.role,e.question_id,q.snapshot_json,v.retracted,
            json_type(e.result_json,'$.answer.presentation.translation_opened') IS 'true' AS translated,
            json_extract(e.result_json,'$.answer.presentation') AS presentation_json,
            CASE WHEN json_type(q.draft_json,'$.audio_ok')='true'
                    AND json_extract(q.snapshot_json,'$.audio_text')!=''
                    AND COALESCE(json_extract(q.snapshot_json,'$.input_mode'),'choice')='choice'
                THEN json_type(q.draft_json,'$.options_before_audio') END AS choice_preview,
            CASE WHEN json_extract(e.result_json,'$.answer.outcome') IN ('correct','incorrect','unresolved')
                THEN json_extract(e.result_json,'$.answer.answered_text') END AS answered_text
            FROM learning_event e
            JOIN learning_unit u USING(unit_id)
            LEFT JOIN learning_question q ON q.question_id=e.question_id AND q.unit_id=e.unit_id
                AND q.status='completed'
            LEFT JOIN learning_evidence v ON v.event_id='course:' || e.event_id
            WHERE {filters[category]}
            ORDER BY e.occurred_at_utc DESC,e.rowid DESC LIMIT ?""", (max(1, int(limit)),)).fetchall()
