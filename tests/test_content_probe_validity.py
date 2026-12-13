"""Legacy kana_rule_probe_v1 parking, history compatibility, and retirement contracts (0.36.76)."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest

from support.kana_context_words_support import setup
from support.kana_context_words_support import learn
from support.word_context_memory_support import NOW
from support.word_context_memory_support import KA
from support.word_context_memory_support import KI
from support.kana_context_words_support import KINDS
from support.kana_rule_evidence_support import record
from kanamemory.domain import Question, WORD_KIND_PAUSE, StudyStore
from kanamemory.kana_rule_evidence import (
    HISTORY_PREFIX,
    SETTING,
    SOKUON_RULE,
    active_probe,
    next_rule_probe,
    retire_probe_question,
    validate_probe_history,
)
from kanamemory.kana_context_words import context_active, context_priority
from kanamemory.learning_evidence import LearningEvidenceStore
from kanamemory.practice_availability import summarize_queue_availability


def seed_legacy_probe_word(store, periodic, *, context_id='word:かっき', probe_id='rule-probe:legacy-1',
                           content_id='context:kakki', trigger=None):
    """Seed a pre-0.36.76 reserved kana_rule_probes_v1 entry + matching session Question."""
    if trigger is None:
        learn(store)
        trigger = record(store, 'old-word-trigger', rule=SOKUON_RULE, context='word:がっこう',
                         outcome='incorrect', source='word', now=NOW - timedelta(minutes=2))
    state = deepcopy(store.get_setting(SETTING))
    state['rules'][SOKUON_RULE]['probes'].append({
        'probe_id': probe_id, 'context_id': context_id, 'content_id': content_id,
        'kind': 'word_meaning_kana', 'script': 'hiragana', 'source': 'word', 'status': 'reserved',
        'reserved_at_utc': NOW.isoformat(), 'completed_at_utc': None, 'outcome': None,
    })
    store.set_setting(SETTING, state)
    marker = {'version': 1, 'review_count': 6}
    if periodic is not None:
        marker['periodic'] = periodic
    probe_marker = {
        'rule_id': SOKUON_RULE, 'probe_id': probe_id, 'context_id': context_id,
        'trigger_event_id': trigger['event_id'],
    }
    q = Question(content_id, 'word_meaning_kana', 'hiragana', 'kakki', 'かっき', ['か', 'っ', 'き'],
                 metadata={'kana_context_v1': marker, 'kana_rule_probe_v1': probe_marker})
    return q, trigger


def test_next_rule_probe_is_disabled(setup):
    _, store, _ = setup
    learn(store)
    record(store, 'old-word-trigger', rule=SOKUON_RULE, context='word:がっこう',
           outcome='incorrect', source='word', now=NOW - timedelta(minutes=2))
    candidate = {'rule_id': SOKUON_RULE, 'context_id': 'word:かっき', 'content_id': 'context:kakki',
                 'kind': 'word_meaning_kana', 'script': 'hiragana', 'source': 'word', 'required_kana_ids': [KA, KI]}
    assert next_rule_probe(store, [candidate], enabled_kinds=KINDS, now=NOW, reserve=False) is None


@pytest.mark.parametrize('periodic,remains', [(None, True), (True, True), (False, False)])
def test_only_proven_error_only_context_is_parked(setup, periodic, remains):
    _, store, _ = setup
    q, trigger = seed_legacy_probe_word(store, periodic)
    reservation = deepcopy(store.get_setting(SETTING))
    # Even before retraction, reading-rule probes are retired so periodic=False words are parked immediately.
    assert context_active(q, store) is remains
    assert (context_priority(q, store) is not None) is remains
    LearningEvidenceStore(store).retract(trigger['event_id'], 'corrected-source', now=NOW)
    assert active_probe(store, q.metadata['kana_rule_probe_v1']) is None
    assert context_active(q, store) is remains
    assert store.get_setting(SETTING) == reservation


def test_legacy_error_only_probe_word_parks_draft_across_toggle_restart_and_rejects_submit(setup):
    repo, store, tmp = setup
    word, _ = seed_legacy_probe_word(store, False)
    independent = Question(KA, 'kana_choice', 'hiragana', 'か', 'ka', ['ka', 'ki'])
    sid = store.start_session([word, independent], now=NOW)
    draft = {'page': 'word_question', 'word_answer': 'かっ'}
    store.save_session_progress(sid, 0, state=draft)
    before = [tuple(r) for r in store._db.execute('SELECT * FROM review_event')]
    available = summarize_queue_availability(store, now=NOW)
    assert available.ready_count == 1
    current = store.prepare_next_question(sid, now=NOW)
    assert current['questions'][current['question_index']].content_id == KA
    parked = next(q for q in current['questions'] if q.content_id == word.content_id)
    assert parked.metadata[WORD_KIND_PAUSE]['state'] == draft
    assert current['state'].get('word_answer') is None
    store.reconcile_session_kinds(sid, ['kana_choice'], now=NOW)
    store.reconcile_session_kinds(sid, KINDS, now=NOW)
    with StudyStore(tmp / 'learner', 'UTC') as reopened:
        resumed = reopened.prepare_next_question(sid, now=NOW)
        pos = next(i for i, q in enumerate(resumed['questions']) if q.content_id == word.content_id)
        assert resumed['questions'][pos].metadata[WORD_KIND_PAUSE]['state'] == draft
        with pytest.raises(ValueError, match='依据已修订'):
            reopened.record_review(word.content_id, word.kind, word.script, None, session_id=sid,
                question_index=pos, answered_text=word.answer, outcome='correct', now=NOW, kana_rows=repo.kana_list())
    assert [tuple(r) for r in store._db.execute('SELECT * FROM review_event')] == before


def test_retired_probe_does_not_cancel_independent_kana_or_correction(setup):
    _, store, _ = setup
    word, _ = seed_legacy_probe_word(store, False)
    kana = Question(KA, 'kana_choice', 'hiragana', 'か', 'ka', ['ka', 'ki'],
        metadata={'kana_rule_probe_v1': word.metadata['kana_rule_probe_v1']})
    assert context_active(kana, store) and context_priority(kana, store) is None
    word.metadata['spelling_correction_of'] = 'previous-answer'
    assert context_active(word, store)


def test_historical_probe_history_and_retirements_remain_valid(setup):
    from kanamemory.content_queue import PREFIX
    from kanamemory.material_workflow import dump
    _, store, _ = setup
    word1, trigger = seed_legacy_probe_word(store, False)
    word2, _ = seed_legacy_probe_word(store, False, context_id='word:きっか', probe_id='rule-probe:legacy-2',
                                      content_id='context:kikka', trigger=trigger)
    old = deepcopy(store.get_setting(SETTING)['rules'][SOKUON_RULE])
    for index, marker in enumerate((word1.metadata['kana_rule_probe_v1'], word2.metadata['kana_rule_probe_v1'])):
        receipt = {'id': 'retired-question-' + str(index), 'entry': {'question':
            {'metadata': {'kana_rule_probe_v1': marker}}}}
        with store._db:
            store._db.execute('BEGIN IMMEDIATE')
            store._db.execute('INSERT INTO app_setting VALUES (?,?)', (PREFIX + receipt['id'], dump(receipt)))
            retire_probe_question(store, receipt)
        assert active_probe(store, marker) is None
    assert store.get_setting(SETTING)['rules'][SOKUON_RULE] == old
    stamp = NOW + timedelta(days=2)
    fresh = record(store, 'new-error-after-retired-tasks', rule=SOKUON_RULE, context='word:きって',
                   outcome='incorrect', source='word', now=stamp)
    records = [json.loads(raw) for raw, in store._db.execute(
        'SELECT value_json FROM app_setting WHERE key GLOB ?', (HISTORY_PREFIX + '*',))]
    assert len(records) == 1 and records[0]['successor_event_id'] == fresh['event_id']
    validate_probe_history(store._db)
