"""Material identity is independent of grades, revocation and the short practice window."""
from .question_sentences import spoken_segments


def surfaces(text):
    return frozenset('s:' + part for part in spoken_segments(text or ''))


def material(row, question=None):
    if 'lines' in row:
        return surfaces('\n'.join(row['lines']))
    return surfaces(question.get('audio_text') or question.get('prompt'))


def identity(q):
    if q.get('bridge_key'):
        return q['bridge_key']
    return f"v:{q.get('target_id')}:{q.get('kind')}:{q.get('variant')}"


def tokens(rows):
    from .course_line.sentence_history import _object, _sources
    for row in rows:
        for _, _, text, _ in _sources([row], ''):
            if isinstance(text, str):
                yield from surfaces(text)
        if row['source'] == 'lesson':
            continue
        q = _object(row['snapshot_json'])
        if row['source'] == 'practice':
            q = q.get('assessment_question') or {}
        if isinstance(q, dict) and q.get('target_id'):
            yield identity(q)
            # Include open blanks and very short dialogue turns. A withdrawn
            # response or an uncertain playback is not proof of novelty.
            yield from surfaces(q.get('audio_text') or q.get('prompt'))


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dispatch_bridge(
        question_id TEXT NOT NULL, token TEXT NOT NULL, PRIMARY KEY(question_id,token))""")
    db.execute("CREATE INDEX IF NOT EXISTS dispatch_bridge_lookup ON dispatch_bridge(token)")
    for event in ('DELETE', 'UPDATE'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS bridge_forget_{event}
            AFTER {event} ON dispatch_sentence BEGIN
            DELETE FROM dispatch_bridge WHERE question_id=OLD.question_id; END""")


def reader(db, deltas):
    """One pass over unprojected sources. Indexed probes for retained attempts."""
    from .record_management import load_compacted_primary_counts
    from .learning_store import _unit_id
    trimmed = load_compacted_primary_counts(db)
    extra = set(tokens(deltas))

    def seen(row, q=None):
        if trimmed.get(_unit_id(row['target'], row['ability'])):
            return True
        key = 'bridge1/' + row['id'] if 'id' in row else identity(dict(row, target_id=row['target']))
        return any(t in extra or db.execute(
            "SELECT 1 FROM dispatch_bridge WHERE token=? LIMIT 1", (t,)).fetchone()
            for t in {key, *material(row, q)})
    return seen
