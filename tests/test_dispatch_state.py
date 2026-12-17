"""Scheduling state must agree with retained history before and after mutation."""
from datetime import timedelta
import io
import sqlite3
import zipfile

from kanamemory import adaptive_checkpoint, dispatch_state, domain, practice_archive
from kanamemory.course_line.sentence_history import course_exposures
from kanamemory.course_planning import PassFacts
from kanamemory.learning_store import LearningStore
from support.learning_store_fixtures import START, item, question, ready, stores


def learn(learning, cid, count=1):
    learning.enroll([item(cid)], now=START)
    first = ready(learning, cid)
    for i in range(count):
        when = first + timedelta(days=i * 2)
        q = question(cid, f"{cid}-{i}")
        learning.append_questions(q, now=when)
        learning.submit(q["id"], "wrong", False, outcome="incorrect", now=when)
        result = learning.finalize(q["id"], 1, now=when)
        assert result["attempt_count"] == i + 1


def matches(store, learning, cid):
    unit = learning.get_unit(cid, "understanding")
    db = store._db
    uid = unit["unit_id"]
    count = db.execute("SELECT COUNT(*) FROM learning_event WHERE unit_id=?", (uid,)).fetchone()[0]
    assert unit["attempt_count"] == count
    assert learning.practice_history(cid, "understanding") == dispatch_state.recent_rows(db, uid, 24)
    parts = set()
    reference = course_exposures(store.queries.course_sentence_sources(), segments=parts)
    facts = PassFacts(store.queries)
    assert facts.course_exposures() == reference
    assert facts.exposed_segments() == parts


def test_window_survives_restart_without_history_replay(stores, monkeypatch):
    store, learning = stores
    cid = "grammar:tail"
    learn(learning, cid, 27)
    matches(store, learning, cid)
    with domain.StudyStore(store.data_dir, "UTC") as reopened:
        reader = LearningStore.reader(reopened)
        monkeypatch.setattr(dispatch_state, "recent_rows", lambda *args: (_ for _ in ()).throw(AssertionError()))
        reopened._db.execute("PRAGMA query_only=ON")
        tail = reader.practice_history(cid, "understanding")
        assert len(tail) == 24 and tail[0]["question_id"] == cid + "-3"
        tail[0].clear()
        assert reader.practice_history(cid, "understanding", 5) == tail[-5:]
        assert reader.practice_history(cid, "understanding")[0]
        assert reader.items_needing_questions()[0]["units"][0]["attempt_count"] == 27


def test_correction_rollback_other_writer_and_repair(stores):
    store, learning = stores
    a, b = "grammar:one", "grammar:two"
    learn(learning, a)
    learn(learning, b)
    db = store._db
    original = [tuple(row) for row in db.execute("SELECT * FROM dispatch_unit")]
    db.execute("BEGIN")
    db.execute("UPDATE learning_evidence SET retracted=1 WHERE event_id GLOB 'course:*'")
    matches(store, learning, a)
    assert learning.practice_history(a, "understanding")[0]["retracted"]
    db.rollback()
    assert [tuple(row) for row in db.execute("SELECT * FROM dispatch_unit")] == original
    with sqlite3.connect(store.path) as other:
        other.execute("""UPDATE learning_question SET snapshot_json=json_set(snapshot_json,'$.prompt','別の例文です。')
                       WHERE question_id=?""", (a + "-0",))
    matches(store, learning, a)
    assert "別の例文です" in PassFacts(store.queries).exposed_audio()
    assert db.execute("SELECT COUNT(*) FROM dispatch_unit").fetchone()[0] == 1
    with db:
        db.execute("BEGIN IMMEDIATE")
        dispatch_state.refresh_missing(db)
    matches(store, learning, b)
    with db:
        db.execute("DELETE FROM learning_event WHERE question_id=?", (a + "-0",))
    matches(store, learning, a)


def test_restore_rebuilds_and_clear_removes_all_learner_projections(stores, tmp_path):
    store, learning = stores
    cid = "grammar:restore"
    learn(learning, cid)
    store.record_review("ka", "kana_choice", "hiragana", 3, now=START, outcome="correct")
    raw = store.export_backup()
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert not any("dispatch_" in name for name in archive.namelist())
    with domain.StudyStore(tmp_path / "copy", "UTC") as target:
        target.import_backup(raw)
        reader = LearningStore.reader(target)
        matches(target, reader, cid)
        target.import_backup(raw)
        matches(target, reader, cid)
        target.clear_learning_data()
        for table in ("dispatch_unit", "dispatch_sentence", "dispatch_seen", "dispatch_kana"):
            assert not target._db.execute("SELECT 1 FROM " + table).fetchone()


def test_repeated_sentences_survive_partial_removal_and_projection_rebuild(stores):
    store, learning = stores
    cid = "grammar:repeated"
    learn(learning, cid, 3)
    db = store._db
    assert db.execute("SELECT copies FROM dispatch_seen").fetchone()[0] == 3
    # Reopen a previous projection version and rebuild with the source records intact.
    with db:
        db.execute("UPDATE dispatch_meta SET version=0")
    LearningStore(store)
    matches(store, learning, cid)
    for index in range(3):
        with db:
            qid = f"{cid}-{index}"
            db.execute("DELETE FROM learning_event WHERE question_id=?", (qid,))
            db.execute("DELETE FROM learning_question WHERE question_id=?", (qid,))
        assert db.execute("SELECT COALESCE(SUM(copies),0) FROM dispatch_seen").fetchone()[0] == 2 - index
        matches(store, learning, cid)


def test_delayed_event_before_checkpoint_restarts_chronological_fold(stores):
    store, _ = stores
    for day in (0, 2):
        store.record_review("ka", "kana_choice", "hiragana", 3,
                            now=START + timedelta(days=day), outcome="correct")
    practice_archive.archive_previous_rounds(store, checkpoint_dispatch=True)
    with store._db as db:
        db.execute("""INSERT INTO review_event SELECT 'late',session_id,card_id,?,1,answered_text,assisted,
            'incorrect',duration_ms,state_before_json,state_after_json,algorithm_version,review_log_json
            FROM review_event ORDER BY rowid LIMIT 1""", ((START + timedelta(days=1)).isoformat(),))
    when = START + timedelta(days=3)
    assert domain._adaptive_stages(store, "hiragana", when) == {"ka": 0}
    practice_archive.archive_previous_rounds(store, checkpoint_dispatch=True)
    with domain.StudyStore(store.data_dir, "UTC") as reopened:
        assert domain._adaptive_stages(reopened, "hiragana", when) == {"ka": 0}


def test_kana_prefix_reads_only_suffix_and_handles_rewind_and_backfill(stores, monkeypatch):
    store, _ = stores
    for day in (0, 1, 3):
        store.record_review("ka", "kana_choice", "hiragana", 3,
                            now=START + timedelta(days=day), outcome="correct")
    practice_archive.archive_previous_rounds(store, checkpoint_dispatch=True)
    store.record_review("ka", "kana_choice", "hiragana", 3, now=START + timedelta(days=4), outcome="correct")
    rows, read = [], domain._adaptive_event_rows

    def track(*args):
        events = read(*args)
        rows.append(len(events))
        return events

    monkeypatch.setattr(domain, "_adaptive_event_rows", track)

    def compare(when):
        with domain.StudyStore(store.data_dir, "UTC") as reopened:
            assert domain._adaptive_stages(reopened, "hiragana", when) == domain._adaptive_stages_uncached(
                reopened, "hiragana", when)

    compare(START + timedelta(days=5))
    assert rows == [1]
    compare(START)
    assert rows[-1] == 4
    with store._db as db:
        db.execute("BEGIN IMMEDIATE")
        adaptive_checkpoint.checkpoint(db)
    with store._db as db:
        db.execute("UPDATE review_event SET outcome='incorrect', rating=1 WHERE rowid=3")
    compare(START + timedelta(days=5))
    assert rows[-1] == 4
