"""Independent introductions for abilities added to an existing memory item.

The original content row, its self-report and its units remain their owners.
This sidecar supplies a virtual instruction row for newly admitted abilities
and untouched abilities whose first teaching is deferred until encountered.
"""
from datetime import datetime
from hashlib import sha256
import json
from uuid import uuid4

PREFIX = 'ability_teaching_v1:'
FIELDS = {'introduction_id', 'stage', 'checkpoint_json', 'exposure_group',
          'introduced_at_utc', 'guided_at_utc', 'retrieval_at_utc'}


def key(cid):
    return PREFIX + sha256(cid.encode()).hexdigest()


def read(db, cid):
    row = db.execute('SELECT value_json FROM app_setting WHERE key=?', (key(cid),)).fetchone()
    return json.loads(row[0]) if row else None


def write(db, state):
    from .learning_store import _dump
    if not db.in_transaction:
        raise RuntimeError('Ability teaching requires the admission transaction')
    db.execute('INSERT INTO app_setting VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',
               (key(state['content_id']), _dump(state)))


def original_abilities(db, cid):
    state = read(db, cid)
    return state['original_abilities'] if state else [row[0] for row in db.execute(
        'SELECT ability FROM learning_unit WHERE content_id=? ORDER BY rowid', (cid,))]


def state_map(db):
    return {value['content_id']: value for raw, in db.execute(
        "SELECT value_json FROM app_setting WHERE key GLOB 'ability_teaching_v1:*'") if (value := json.loads(raw))}


def dispatch_states(db, owner):
    """Private, read-only states. A write or rollback changes the exact JSON keys."""
    previous = getattr(owner, "_dispatch_teaching", {})
    kept, states = {}, {}
    for raw, in db.execute("SELECT value_json FROM app_setting WHERE key GLOB 'ability_teaching_v1:*'"):
        value = previous.get(raw)
        if value is None:
            value = json.loads(raw)
        if value:
            states[value['content_id']] = value
            if len(kept) < 1024 and len(raw) < 8192:
                kept[raw] = value
    owner._dispatch_teaching = kept
    return states


def _title_exposure(raw, previous, current):
    if raw not in previous:
        checkpoint = json.loads(raw)
        profile = checkpoint.get('initial_familiarity', {})
        values = [checkpoint.get('instruction_exposed_at_utc'),
                  profile.get('selected_at_utc') if profile.get('title_answer_exposed') else None]
        value = max((datetime.fromisoformat(v) for v in values if v), default=None)
    else:
        value = previous[raw]
    if len(current) < 2048 and len(raw) <= 4096:
        current[raw] = value
    return value


def exposure_times(db, now, *, states=None, cache=None):
    from datetime import timedelta
    from .learning_store import FEEDBACK_COOLDOWN_SECONDS
    result = {}
    previous = getattr(cache, "_teaching_dates", {})
    current = {}
    if states is None:
        states = state_map(db)
    if not states:
        return result
    originals = {row["content_id"]: row for row in db.execute(
        "SELECT content_id,checkpoint_json FROM learning_content WHERE content_id IN "
        "(SELECT value FROM json_each(?))", (json.dumps(list(states)),))}
    for cid, state in states.items():
        admitted = {*state['original_abilities'], *state['additions']}
        original = originals.get(cid)
        sources = [(set(state['original_abilities']), original),
                   *(({ability}, row) for ability, row in state['additions'].items())]
        for source, row in sources:
            value = _title_exposure(row['checkpoint_json'], previous, current)
            if not value:
                continue
            until = value + timedelta(seconds=FEEDBACK_COOLDOWN_SECONDS)
            if until <= now:
                continue
            for target in admitted - source:
                pair = (cid, target)
                result[pair] = max(result.get(pair, until.isoformat()), until.isoformat())
    if cache is not None:
        cache._teaching_dates = current
    return result


def separate_untouched(db, row, *, first_ability=None):
    """Give untouched enrolled abilities their existing independent intro owner.

    No unit, question, schedule or snapshot is rewritten. A started/exposed
    original introduction retains its complete scope and historical self-report.
    The caller owns the transaction and validates the current introduction ID.
    """
    from .learning_store import _load, _dump
    from .learning_dependencies import has_started_answer
    cid = row['content_id']
    admitted = original_abilities(db, cid)
    if first_ability in admitted:
        admitted = [first_ability, *(a for a in admitted if a != first_ability)]
    checkpoint = _load(row['checkpoint_json'])
    if (dict(row).get('instruction_scope') or len(admitted) < 2 or row['stage'] != 'intro'
            or set(checkpoint) - {'supports_initial_familiarity', 'prerequisite_acknowledged',
                                  'prerequisite_acknowledged_at_utc', 'prerequisite_evidence', 'prerequisite_version'}):
        return False
    if any(db.execute('SELECT 1 FROM learning_event WHERE unit_id IN (SELECT unit_id FROM learning_unit WHERE content_id=? AND ability=?) LIMIT 1',
                      (cid, ability)).fetchone() for ability in admitted):
        return False
    if any(unit['instruction_ready'] or unit['review_count'] or unit['scheduler_state_json'] is not None
           or unit['due_at_utc'] is not None for unit in db.execute('SELECT * FROM learning_unit WHERE content_id=?', (cid,))
           if unit['ability'] in admitted):
        return False
    for pending in db.execute('''SELECT q.draft_json,q.result_json,u.ability FROM learning_question q
            JOIN learning_unit u ON q.unit_id=u.unit_id WHERE u.content_id=? AND q.status='pending' ''', (cid,)):
        if pending['ability'] in admitted and (pending['result_json'] is not None or has_started_answer(_load(pending['draft_json']))):
            return False
    state = read(db, cid) or {'version': 1, 'content_id': cid, 'revision': row['revision'],
        'source_sha256': sha256(row['content_json'].encode()).hexdigest(),
        'original_abilities': admitted, 'additions': {}}
    # Preserve the active explicit-start anchor for the ability now requested.
    state['original_abilities'] = admitted[:1]
    for ability in admitted[1:]:
        state['additions'][ability] = {name: row[name] for name in FIELDS}
        state['additions'][ability].update(introduction_id=uuid4().hex, exposure_group=uuid4().hex,
            checkpoint_json=_dump(checkpoint))
    write(db, state)
    return True


def rows(db, states=None, *, teaching_only=False):
    states = state_map(db) if states is None else states
    columns = 'content_id,stage,checkpoint_json,guided_at_utc' if teaching_only else '*'
    for row in db.execute('SELECT ' + columns + ' FROM learning_content'):
        yield row
        state = states.get(row['content_id'])
        for scope, values in (state or {}).get('additions', {}).items():
            yield {**dict(row), **values, 'instruction_scope': scope}


def untaught_ids(scope_rows):
    """Content ids of unfinished lessons whose first teaching was shown in none of their scopes (design 12 N14).

    ``scope_rows``: rows(..., teaching_only=True). A lesson taught in one scope
    whose later ability still waits in teaching is not untaught;
    probe_rules.explanation_shown decides "shown".
    """
    from .probe_rules import explanation_shown
    scopes = {}
    for row in scope_rows:
        scopes.setdefault(row['content_id'], []).append(row)
    result = []
    for content_id, found in scopes.items():
        if all(row['stage'] == 'done' for row in found):
            continue
        checkpoints = [json.loads(row['checkpoint_json'] or '{}') for row in found]
        if not explanation_shown(checkpoints, batch_route=checkpoints[0].get('intro_route') == 'batch_v1'):
            result.append(content_id)
    return tuple(result)


def first_events(db, states=None):
    """First post-guide score per added/original scope, using per-unit seeks."""
    states = state_map(db) if states is None else states
    for cid, state in states.items():
        content = db.execute('SELECT * FROM learning_content WHERE content_id=?', (cid,)).fetchone()
        scopes = [(dict(content), state['original_abilities']), *(
            ({**dict(content), **value, 'instruction_scope': a}, [a]) for a, value in state['additions'].items())]
        for row, admitted in scopes:
            if not row['guided_at_utc']:
                continue
            yield from _scope_first_events(db, row, admitted)


def _scope_first_events(db, row, admitted):
    from .learning_store import _unit_id
    for ability in admitted:
        event = db.execute("""SELECT occurred_at_utc,
            COALESCE(json_extract(result_json,'$.finalized_at_utc'),occurred_at_utc) AS finalized_at
            FROM learning_event WHERE unit_id=? AND role='primary'
            AND julianday(occurred_at_utc)>=julianday(?)
            ORDER BY julianday(COALESCE(json_extract(result_json,'$.finalized_at_utc'),occurred_at_utc)),rowid LIMIT 1""",
            (_unit_id(row['content_id'], ability), row['guided_at_utc'])).fetchone()
        if event:
            yield {**dict(event), 'content_id': row['content_id'], 'guided_at_utc': row['guided_at_utc'],
                   'instruction_scope': dict(row).get('instruction_scope')}


def scope_for(db, cid, ability):
    state = read(db, cid)
    return ability if state and ability in state['additions'] else None


def project(db, row, scope=None, *, state=None):
    if row is None or not scope:
        return row
    state = state if state is not None else read(db, row['content_id'])
    if not state or scope not in state['additions']:
        raise ValueError('This ability has no separate introduction')
    return {**dict(row), **state['additions'][scope], 'instruction_scope': scope}


def update(db, row, **fields):
    if not set(fields) <= FIELDS or not fields:
        raise ValueError('Invalid instruction fields')
    scope = dict(row).get('instruction_scope')
    if scope:
        state = read(db, row['content_id'])
        state['additions'][scope].update(fields)
        write(db, state)
    else:
        db.execute('UPDATE learning_content SET ' + ','.join(name + '=?' for name in fields) + ' WHERE content_id=?',
                   (*fields.values(), row['content_id']))


def abilities(db, row):
    scope = dict(row).get('instruction_scope')
    return [scope] if scope else original_abilities(db, row['content_id'])


def ready_units(db, row):
    for ability in abilities(db, row):
        db.execute('UPDATE learning_unit SET instruction_ready=1 WHERE content_id=? AND ability=?',
                   (row['content_id'], ability))


def _admissible(content):
    """A frozen word snapshot predating listening can still gain that one unit."""
    abilities = set(content['abilities'])
    return abilities | {'listening'} if content.get('family') == 'word' else abilities


def word_listening_candidates(db, limit, *, batch_open=None, available=None):
    """Oldest actually studied words without a listening unit, in insertion order.

    For a batch-introduced word (四之二) the caller's batch_open(content_id)
    replaces "any review": listening is admitted only once its ability gate
    is open. Without that reader such words keep the original rule.
    """
    from .learning_store import _load
    from .intro_batch import ROUTE
    result = []
    for row in db.execute("""SELECT content_id,content_json,
            json_extract(checkpoint_json,'$.intro_route') IS ? AS batch_route,
            EXISTS (SELECT 1 FROM learning_unit u WHERE u.content_id=c.content_id
                AND u.suspended=0 AND u.review_count>0) AS reviewed
            FROM learning_content c
            WHERE family='word' AND NOT EXISTS (SELECT 1 FROM learning_unit u
                WHERE u.content_id=c.content_id AND u.ability='listening')
            ORDER BY c.rowid""", (ROUTE,)):
        if not (batch_open(row['content_id']) if row['batch_route'] and batch_open is not None else row['reviewed']):
            continue
        content = _load(row['content_json'])
        if (row['content_id'].startswith('local:') or content.get('ai_generated')
                or not content.get('title') or not content.get('reading')
                or content.get('instruction_status') == 'instruction_missing'):
            continue
        if available is not None and not available(content):
            continue
        result.append(content)
        if len(result) >= limit:
            break
    return result


def append(db, item, selected, now):
    from .learning_store import _load, _dump, _unit_id, ALGORITHM_VERSION
    row = db.execute('SELECT * FROM learning_content WHERE content_id=?', (item['id'],)).fetchone()
    original = _load(row['content_json'])
    enrolled = {r[0] for r in db.execute('SELECT ability FROM learning_unit WHERE content_id=?', (item['id'],))}
    missing = [a for a in selected if a not in enrolled]
    if not missing:
        return []
    if (_dump({k: item.get(k) for k in original}) != _dump(original)
            or not set(missing) <= _admissible(original)):
        raise ValueError('新能力的教案版本与原记录不同，请先核对内容修订。')
    state = read(db, item['id']) or {'version': 1, 'content_id': item['id'],
        'revision': row['revision'], 'source_sha256': sha256(row['content_json'].encode()).hexdigest(),
        'original_abilities': list(original_abilities(db, item['id'])), 'additions': {}}
    for ability in missing:
        db.execute('INSERT INTO learning_unit (unit_id,content_id,ability,scheduler_version) VALUES (?,?,?,?)',
                   (_unit_id(item['id'], ability), item['id'], ability, ALGORITHM_VERSION))
        state['additions'][ability] = {'introduction_id': uuid4().hex, 'stage': 'intro',
            'checkpoint_json': _dump({'supports_initial_familiarity': True}), 'exposure_group': uuid4().hex,
            'introduced_at_utc': now.isoformat(), 'guided_at_utc': None, 'retrieval_at_utc': None}
    write(db, state)
    return missing


def validate_database(db):
    from .learning_store import STAGES, FAMILIARITY_LEVELS
    for saved_key, raw in db.execute("SELECT key,value_json FROM app_setting WHERE key GLOB 'ability_teaching_*'"):
        state = json.loads(raw)
        if (not isinstance(state, dict) or set(state) != {'version', 'content_id', 'revision',
                'source_sha256', 'original_abilities', 'additions'} or type(state['version']) is not int
                or state['version'] != 1 or not isinstance(state['content_id'], str)
                or saved_key != key(state['content_id']) or not isinstance(state['original_abilities'], list)
                or not state['original_abilities'] or any(not isinstance(a, str) for a in state['original_abilities'])
                or len(set(state['original_abilities'])) != len(state['original_abilities'])
                or not isinstance(state['additions'], dict) or not state['additions']):
            raise ValueError('Invalid additional-ability introduction')
        content = db.execute('SELECT * FROM learning_content WHERE content_id=?', (state['content_id'],)).fetchone()
        if (not content or content['revision'] != state['revision']
                or sha256(content['content_json'].encode()).hexdigest() != state['source_sha256']):
            raise ValueError('Additional ability lost its original teaching snapshot')
        actual = {r[0] for r in db.execute('SELECT ability FROM learning_unit WHERE content_id=?', (state['content_id'],))}
        if (set(state['original_abilities']) & set(state['additions'])
                or set(state['original_abilities']) | set(state['additions']) != actual
                or not actual <= _admissible(json.loads(content['content_json']))):
            raise ValueError('Additional ability scope disagrees with enrolled units')
        for ability, value in state['additions'].items():
            if not isinstance(value, dict) or set(value) != FIELDS or value['stage'] not in STAGES:
                raise ValueError('Invalid additional ability checkpoint')
            for name in ('introduction_id', 'exposure_group'):
                if not isinstance(value[name], str) or len(value[name]) != 32:
                    raise ValueError('Invalid additional ability introduction identity')
            for name in ('introduced_at_utc', 'guided_at_utc', 'retrieval_at_utc'):
                if value[name] is not None and datetime.fromisoformat(value[name]).tzinfo is None:
                    raise ValueError('Invalid additional ability time')
            checkpoint = json.loads(value['checkpoint_json'])
            if not isinstance(checkpoint, dict):
                raise ValueError('Invalid additional ability checkpoint')
            profile = checkpoint.get('initial_familiarity')
            if profile and (set(profile.get('levels', {})) != {ability}
                    or profile['levels'][ability] not in FAMILIARITY_LEVELS):
                raise ValueError('Additional ability inherited another self-report')
            guides = [checkpoint.get('guide_question'), *checkpoint.get('guide_sequence', [])]
            if any(q is not None and (not isinstance(q, dict) or q.get('ability') != ability) for q in guides):
                raise ValueError('Additional ability guide belongs to another ability')
            from .pitch_practice import validate_checkpoint
            from .learning_practice_policy import validate_practice_guide
            validate_checkpoint(state['content_id'], state['revision'], checkpoint)
            from .multi_cloze import validate_checkpoint as validate_cloze_checkpoint
            validate_cloze_checkpoint(state['content_id'], state['revision'], checkpoint)
            validate_practice_guide(state['content_id'], state['revision'], checkpoint,
                                    item=json.loads(content['content_json']), validate_result=False,
                                    allow_archived_template=(value['stage'] == 'done'))
