"""Conservative tie breakers. No grading, date changes or persistent learner fields."""
from datetime import datetime, timedelta
from statistics import median

from .knowledge_graph import relation

# Explicit distinctions in grammar:existence:aru_iru and the 要る word lesson.
# Full sense IDs and revisions prevent accidental matches on homophones.
_ARU = 'word:jmdict:1296400:ある:jmdict:1296400:sense:1'
_IRU = 'word:jmdict:1577980:いる:jmdict:1577980:sense:1'
_NEED = 'word:jmdict:1546640:いる:jmdict:1546640:sense:1'
_REVISIONS = {
    _ARU: 'vocabulary-lessons-20261025-v1-90fcd062027019b7-land51f1b',
    _IRU: 'vocabulary-lessons-20261025-v1-6c1cea2fee54cf37-land51f1b',
    _NEED: 'vocabulary-lessons-20261025-v1-d4c519d0990bf6fe',
}
_PAIRS = (relation('confusable_with', _ARU, _IRU, revision=1, provenance='grammar:existence:aru_iru'),
          relation('confusable_with', _IRU, _NEED, revision=1, provenance=_NEED))


def reviewed_target(q):
    cid = q.get('target_id')
    if (cid in _REVISIONS and q.get('revision') == _REVISIONS[cid]
            and not any(q.get(k) for k in ('personal_revision', 'ai_generated', 'guided', 'personal_rubric'))
            and 'contrast' not in str((q.get('practice') or {}).get('task_family', ''))):
        return cid
    return None


def neighbours(cid):
    return frozenset(edge[key] for edge in _PAIRS for key, other in
                     (('target', 'source'), ('source', 'target')) if edge[other] == cid)


def reading_probe(q):
    """Only a reviewed, unaided text task can check a word's reading."""
    from .learning_practice_policy import practice_metadata_view, question_scaffold
    return (q.get('ability') == 'reading' and q.get('kind') == 'vocab_reading'
            and not q.get('requires_audio') and not q.get('guided')
            and practice_metadata_view(q) is not None and question_scaffold(q) == 'retrieval')


def verified(events, reading, question, editions):
    """Newest first. A retired or changed material ends the valid history."""
    from . import bridge_tasks, content_pack
    from .learning_practice_policy import _PARTIAL_TEXT_FAMILIES
    for event in events:
        e = dict(event)
        if question:
            if (not e.get('revision') or e['revision'] != question.get('revision')
                    or e['revision'] != e['content_revision']):
                return False
            if e.get('bridge_key') or e.get('bridge_revision') or e.get('bridge_facet'):
                cid = question['target_id']
                if cid not in editions:
                    index = content_pack.load_core_namespace(bridge_tasks.NAMESPACE)
                    extension = index['items'].get(cid) if index else None
                    editions[cid] = bridge_tasks.material_revisions(extension)
                active = editions[cid]
                if not bridge_tasks.current_material(e, active):
                    return False
                if not bridge_tasks.current_material(question, active):
                    continue
            if e.get('bridge_facet') != question.get('bridge_facet'):
                continue
        if (not e['correct'] or e['outcome'] != 'correct' or not e['eligible']
                or not e['scheduled'] or e['assisted'] or e['hinted'] or e['translated']
                or e['retracted'] or e['revision'] != e['content_revision']):
            continue
        if not reading:
            if e['listening'] and e['heard']:
                return True
        elif (e['independent'] and not e['heard'] and e['kind'] == 'vocab_reading'
              and e.get('reviewed', True) and e.get('task_family') not in _PARTIAL_TEXT_FAMILIES):
            return True
    return False


def load_key(q):
    audio = q.get('audio_text') or ''
    text = audio or q.get('prompt') or ''
    size = len(text) + len(q.get('task') or '') + sum(len(str(c)) for c in q.get('choices') or ())
    return q.get('input_mode', 'choice'), bool(audio), 0 if size < 40 else 1 if size < 90 else 2


def observe(store, sample, q, result):
    """Consume the existing interruption-aware foreground timer once, after rating."""
    from .bridge_dispatch import mode
    if (not result or not getattr(sample, 'submitted_timing', None) or not sample.pending or sample.pending[0] != q['id']
            or result.get('outcome') not in ('correct', 'incorrect') or result.get('assisted')
            or sample.help_opened or sample.input_returned or mode(store) != 'limited'):
        return
    prep, active, played = sample.submitted_timing
    # Timer already subtracts playback and discards stale contexts / interruptions.
    if (not all(type(x) is int for x in (prep, active, played)) or not 0 <= prep <= 3000
            or not 300 <= active <= 60000 or not 0 <= played <= 60000
            or bool(q.get('audio_text')) != bool(played)):
        return
    key = load_key(q)
    if key[0] not in ('text', 'typing', 'free_text', 'choice', 'multi_cloze', 'reorder'):
        return
    bins = getattr(store, '_bridge_timings', {})
    store._bridge_timings = {**bins, key: (*bins.get(key, ())[-29:], active)}


def burden(q, bins):
    key = load_key(q)
    times = bins.get(key, ())
    if len(times) < 10:
        return key[2]
    ms = median(times)
    return 0 if ms < 4000 else 1 if ms < 12000 else 2


def settled_contexts(history, item, ability, profiles):
    """Only reduce optional repeats of proven retrieval. Never suppress an ability."""
    from .learning_practice_policy import question_scaffold
    from .bridge_tasks import tags
    times, contexts, direction = [], set(), None
    for event in reversed(history or ()):
        if event.get('role') != 'primary':
            continue
        q = event.get('question') or {}
        if (event.get('outcome') != 'correct' or not event.get('scheduled')
                or not event.get('bridge_clean') or event.get('rating') not in (3, 4)
                or any(event.get(f) for f in ('assisted', 'retracted', 'reading_uncertain', 'translation_opened'))
                or q.get('revision') != item['revision'] or q.get('target_id') != item['id']
                or q.get('ability') != ability or q.get('requires_audio') or q.get('guided')
                or event.get('hinted') or event.get('audio_used') or question_scaffold(q) != 'retrieval'):
            break
        meta = q.get('practice') or {}
        profile = profiles.get((q.get('kind'), q.get('variant')))
        if profile:
            if (profile.get('scaffold') != 'retrieval' or profile.get('ability') != ability
                    or profile.get('target') != item['id'] or not profile.get('facet')
                    or any(q.get(k) != v for k, v in tags(profile).items())):
                break
            current = ('reviewed', profile['facet'])
        elif any(k in q for k in ('bridge_revision', 'bridge_facet', 'bridge_scaffold')):
            break
        else:
            current = ('legacy', q.get('kind'), meta.get('task_family'))
        if direction and current != direction:
            break
        direction = current
        prompt = str(q.get('prompt') or '').strip()
        if (meta.get('reviewed') is not True or meta.get('scaffold') != 'retrieval'
                or not meta.get('context_id') or not prompt):
            break
        try:
            at = datetime.fromisoformat(event['occurred_at_utc'])
        except (KeyError, TypeError, ValueError):
            break
        if not at.tzinfo or (times and at > times[-1][0]):
            break
        times.append((at, prompt))
        contexts.add((q['kind'], meta['context_id']))
        if len(times) == 2:
            if len(contexts) == 2 and times[0][1] != prompt and times[0][0] - at >= timedelta(days=1):
                return contexts
            break
    return set()
