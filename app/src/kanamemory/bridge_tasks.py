"""Optional listening material. Keep item selection, frozen snapshots and exact scoring separate."""
from collections import Counter
from functools import lru_cache
from random import Random

from .bridge_contract import INTENTS, NAMESPACE, canonical, digest

KINDS = {'grammar': 'grammar_audio_meaning', 'word': 'vocab_audio_meaning'}


def profiles_for(item):
    """Restrict reserved variants on non-course paths, including guides and probes."""
    if item.get('family') not in KINDS or item.get('personal_revision') or item.get('ai_generated'):
        return {}
    from . import content_pack
    index = content_pack.load_core_namespace(NAMESPACE)
    extension = index['items'].get(item.get('id')) if index else None
    return {(r['kind'], r['variant']): r for r in extension['profiles']} if extension else {}


def for_pass(facts, store, item):
    if item.get('personal_revision') or item.get('personal_reading') or item.get('ai_generated') or item.get('family') not in KINDS:
        return None, False
    if not hasattr(facts, '_bridge'):
        from . import content_pack
        from .bridge_dispatch import mode
        index = content_pack.load_core_namespace(NAMESPACE)
        facts._bridge = (index['items'] if index else {}, mode(store) == 'limited')
    table, active = facts._bridge
    return table.get(item['id']), active


def material_revisions(extension):
    """Index one target across all active materials, including those outside this sitting."""
    if not extension:
        return {}
    return {('bridge1/' + row['id'] if 'id' in row else (row['kind'], row['variant'])):
            (row['facet'], tags(row)['bridge_revision'])
            for group in ('listening', 'profiles') for row in extension.get(group, ())}


def current_material(q, revisions):
    key = q.get('bridge_key') or (q.get('kind'), q.get('variant'))
    return revisions.get(key) == (q.get('bridge_facet'), q.get('bridge_revision'))


def current_history(history, extension):
    """Do not carry success or release a holdout across a changed stimulus."""
    if not history:
        return history
    revisions = None
    for i in range(len(history) - 1, -1, -1):
        q = history[i].get('question') or {}
        if not (q.get('bridge_revision') or q.get('bridge_key') or q.get('bridge_facet')):
            continue
        if revisions is None:
            revisions = material_revisions(extension)
        if not current_material(q, revisions):
            return history[i + 1:]
    return history


def exposure_check(facts, item, templates):
    """Lazy: ordinary banks without reserved rows incur no history read."""
    def seen(row):
        if not hasattr(facts, '_bridge_seen'):
            reader = getattr(facts._queries, 'bridge_reader', None)
            facts._bridge_seen = reader() if reader else lambda *_: True
        q = None
        if 'kind' in row:
            from .learning_questions import variant_template
            q = variant_template(item, row['kind'], row['variant'], templates)
        return facts._bridge_seen(row, q)
    return seen


def _recent_successes(history, revision, target, ability, *, audio):
    """Newest first. Grammar understanding shares one unit across text and sound."""
    for event in reversed(history or ()):
        q = event.get('question') or {}
        if (q.get('revision') != revision or q.get('target_id') != target
                or q.get('ability') != ability):
            return
        if bool(q.get('requires_audio')) != audio:
            continue
        if event.get('retracted'):
            return
        if event.get('role') != 'primary' or not event.get('scheduled'):
            continue
        if (event.get('outcome') != 'correct' or event.get('correct') is False
                or event.get('rating') == 1 or q.get('guided')
                or any(event.get(k) for k in ('assisted', 'translation_opened', 'hinted',
                                              'options_before_audio', 'reading_uncertain'))):
            return
        if audio:
            if event.get('audio_used') is not True:
                return
        elif event.get('audio_used'):
            return
        yield event, q


def eligible(row, known, history, revision, seen=None):
    if not known.issuperset(row['background']):
        return False
    if not row['holdout']:
        return True
    from .bridge_exposure import material, surfaces
    from .learning_practice_policy import HISTORY_LIMIT
    if seen is None and len(history or ()) >= HISTORY_LIMIT:
        return False  # Truncated history cannot prove novelty.
    # Look for exposure before applying grading boundaries (including undo).
    reserved = material(row) if 'lines' in row else set()
    for event in history or ():
        q = event.get('question') or {}
        if (('id' in row and q.get('bridge_key') == 'bridge1/' + row['id'])
                or ('kind' in row and (q.get('kind'), q.get('variant')) == (row['kind'], row['variant']))
                or reserved.intersection(surfaces(q.get('audio_text') or q.get('prompt')))):
            return False
    from .question_kinds import REGISTRY
    audio = 'lines' in row or row.get('kind') in REGISTRY.listening()
    successes = _recent_successes(history, revision, row['target'], row['ability'], audio=audio)
    for offset, (_, q) in enumerate(successes):
        if offset and q.get('bridge_facet') == row['facet'] and q.get('bridge_holdout') is False:
            return seen is None or not seen(row)
    return False


def profile_candidates(candidates, profiles, known, history, revision, active, seen=None):
    allowed = []
    for c in candidates:
        meta = profiles.get((c['kind'], c['variant']))
        if meta is not None:
            if not eligible(meta, known, history, revision, seen) or (meta['holdout'] and not active):
                continue
            if active:
                c = dict(c, stage=('recognition', 'cued', 'retrieval').index(meta['scaffold']))
        allowed.append(c)
    return allowed


def tags(row):
    result = dict(bridge_facet=row['facet'], bridge_holdout=row['holdout'],
                  bridge_revision=digest(canonical(row)))
    if 'scaffold' in row:
        result['bridge_scaffold'] = row['scaffold']
    return result


def _ready_for_order(clips, history, revision):
    """Repeat a clean listening choice before suggesting sentence ordering."""
    if not clips:
        return False
    successes = _recent_successes(history, revision, clips[0]['target'], clips[0]['ability'], audio=True)
    for offset, (event, q) in enumerate(successes):
        if (type(event.get('bridge_plays')) is not int or event['bridge_plays'] != 1
                or q.get('input_mode') != 'choice'):
            return False
        if not any(r['mode'] == 'choice' and 'bridge1/' + r['id'] == q.get('bridge_key')
                   and tags(r)['bridge_revision'] == q.get('bridge_revision') for r in clips):
            return False
        if offset:
            return True
    return False


def select(clips, known, history, revision, attempt=0, *, seen=None):
    """Require recognition before ordering in a mixed bank, even across background gaps."""
    recent = {(e.get('question') or {}).get('audio_text') for e in (history or [])[-5:]}
    ordered = _ready_for_order(clips, history, revision)
    # A standalone ordering bank has no recognition step to unlock it.
    wait_for_choice = not ordered and any(r['mode'] == 'choice' and not r['holdout'] for r in clips)

    def cost(row):
        text = '\n'.join(row['lines'])
        return ((row['mode'] == 'order') != ordered, text in recent,
                not row['holdout'], len(text) + sum(map(len, row['options'])), row['id'])

    # Walk the eligible bank once. Rotate its start by attempt count and
    # balance the two forms before comparing at most eight fresh alternatives.
    buckets = {'choice': [], 'order': []}
    for offset in range(len(clips)):
        row = clips[(attempt + offset) % len(clips)]
        if wait_for_choice and row['mode'] == 'order':
            continue
        group = buckets[row['mode']]
        if len(group) < 8 and eligible(row, known, history, revision, seen):
            group.append(row)
        if all(len(v) >= 4 for v in buckets.values()):
            break
    a, b = buckets.values()
    sample = a[:4] + b[:4] + a[4:] + b[4:]
    return min(sample[:8], key=cost, default=None)


def lighter_peer(pool, selected, state, recent, protected, settled=()):
    """A rotating shortlist after task, step and specialist protections are fixed."""
    i, first = selected
    if i in protected or not state.get('bridge_active') or first.get('relaxed'):
        return selected
    profiles = state.get('bridge_profiles') or {}

    def group(c):
        profile = profiles.get((c['kind'], c.get('variant'))) or {}
        return (c['kind'], c['stage'], c['input_mode'], c['family'], profile.get('facet'),
                profile.get('scaffold'), profile.get('holdout'))

    required = group(first)
    # A reserved transfer check must keep its original stimulus.
    if required[-1]:
        return selected
    size = len(pool)
    start = int(state.get('attempt_count', 0)) % size
    choices = [selected]
    for offset in range(size):
        j, c = pool[(start + offset) % size]
        if (i == j or j in protected or c.get('relaxed') or c.get('early_rules')
                or c.get('stem_gloss') or required != group(c)):
            continue
        choices.append((j, c))
        if len(choices) == 8:
            break

    def rank(pair):
        _, c = pair
        source = c.get('sentence_source') or {}
        from .bridge_evidence import burden
        return (c.get('load_unknown', 2), c['fingerprint'] in recent,
                (c['kind'], c.get('context')) in settled,
                burden(source, state.get('bridge_timings', {})))

    return min(choices, key=rank)


def build(item, row, attempt):
    choice = row['mode'] == 'choice'
    mode = 'choice' if choice else 'reorder'
    kind = KINDS[item['family']]
    key = 'bridge1/' + row['id']
    meta = tags(row)
    identity = f"{key}/{meta['bridge_revision']}/{attempt}"
    options = row['options']
    indices = list(range(len(options)))
    Random(identity).shuffle(indices)
    choices = [options[i] for i in indices]
    answers = [''.join(options[i] for i in order) for order in row['solutions']]
    focus = row['focus']
    speaker = 'AB'[focus % 2]
    prefix = f"听 {speaker} 的第 {focus // 2 + 1} 句，" if len(row['lines']) > 1 else '听后'
    task = prefix + ('选' + INTENTS[row['intent']] if choice else '按顺序拼句')
    return dict(**meta, id=identity, question_id=identity, target_id=item['id'], content_id=item['id'],
                revision=item['revision'], content_revision=item['revision'], family=item['family'],
                kind=kind, ability=row['ability'], dimension=row['ability'], input_mode=mode, response=mode,
                label='听音选择' if choice else '听音排序', prompt='', task=task,
                answer=answers[0], accepted_answers=answers, choices=choices, options=choices,
                bridge_key=key, bridge_indices=indices, bridge_focus=focus, bridge_intent=row['intent'],
                audio_text='\n'.join(row['lines']), requires_audio=True, audio_only=True, prompt_visible=False,
                support={'segments': []}, spans=[], feedback=row['why'], strict=True, guided=False, guide='',
                evidence_mode='primary', known_wrong=[], alternative_answers=[], optional_audio_text='',
                exposure_group=item['id'] + ':' + item['revision'])


def current_clip(question):
    """Only the same edition may supply context for a saved listening question."""
    from . import content_pack
    if not question.get('bridge_key'):
        return None
    index = content_pack.load_core_namespace(NAMESPACE)
    extension = index['items'].get(question.get('content_id')) if index else None
    if not extension:
        return None
    for clip in extension['listening']:
        if ('bridge1/' + clip['id'] == question['bridge_key']
                and tags(clip)['bridge_revision'] == question.get('bridge_revision')):
            return clip
    return None


def matches_current_clip(item, question):
    """Only the active catalog can authenticate a listening snapshot."""
    if (item.get('personal_revision') or item.get('family') not in KINDS
            or item.get('id') != question.get('content_id')):
        return False
    clip = current_clip(question)
    identity = question.get('id')
    if not clip or not isinstance(identity, str):
        return False
    from .course_planning import review_id
    # Archived queue slots may be reissued with a fresh round suffix. The
    # clip's own key and revision still determine its material and shuffle.
    base, sep, suffix = identity.rpartition(':round:')
    if not sep:
        base = identity
    elif len(suffix) != 32 or any(c not in '0123456789abcdef' for c in suffix):
        return False
    attempt = base.rsplit(':', 1)[-1].rsplit('/', 1)[-1]
    if not (attempt.isascii() and attempt.isdigit() and len(attempt) <= 19):
        return False
    expected = build(item, clip, int(attempt))
    if base not in (expected['id'], review_id(item['id'], clip['ability'], int(attempt))):
        return False
    expected['id'] = expected['question_id'] = identity
    return all(question.get(k) == v for k, v in expected.items())


def grade(q, answer):
    choices = q['choices']
    if not answer:
        return dict(status='empty', message='请先作答。', correct=None, scorable=False)
    parts = answer if isinstance(answer, (list, tuple)) else None
    if parts is not None:
        if not all(isinstance(part, str) for part in parts):
            return dict(status='invalid', correct=None, scorable=False, message='请用给出的选项完成作答。')
        answer = ''.join(parts)
    if q['input_mode'] == 'choice':
        valid = answer in choices
    elif parts is not None:
        # Re-segmenting joined text could disguise repeated or missing blocks.
        valid = Counter(parts) == Counter(choices)
    else:
        # At most eight blocks. Exact segmentation handles repeated blocks and
        # overlapping prefixes even on clients which submit the joined text.
        @lru_cache(None)
        def complete(pos, mask):
            if not mask:
                return pos == len(answer)
            return any(mask & (1 << i) and answer.startswith(s, pos)
                       and complete(pos + len(s), mask ^ (1 << i)) for i, s in enumerate(choices))
        valid = complete(0, (1 << len(choices)) - 1)
    if not valid:
        return dict(status='invalid', correct=None, scorable=False, message='请用给出的选项完成作答。')
    correct = answer in q['accepted_answers']
    return dict(status='correct' if correct else 'incorrect', correct=correct, scorable=True, message=q['feedback'])
