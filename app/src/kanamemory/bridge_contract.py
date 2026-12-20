"""Bridge v1. Pure validation shared by the compiler and teaching shards."""
import hashlib
import json
import re
import unicodedata

NAMESPACE = 'bridge_v1'
COMMON = 'target ability facet background holdout '
INTENTS = dict(meaning='意思', reply='回应', person='人物', place='地点', time='时间',
               polarity='肯否', reason='原因', change='变化', sequence='所听顺序')


def require(ok, label):
    if not ok:
        raise ValueError('Bridge v1: ' + label)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def binding(q):
    return digest(canonical(dict(w=q['content_id'], k=q['kind'], v=q['variant'], a=q['ability'],
                                 mode=q['input_mode'], prompt=q['prompt'], task=q['task'], answer=q['answer'],
                                 choices=sorted(q.get('choices') or []),
                                 audio=q.get('audio_text', '') if q.get('requires_audio') else '')))


def text(value, limit=1024):
    require(isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value
            and unicodedata.normalize('NFC', value) == value
            and not any(unicodedata.category(x).startswith('C') for x in value), 'text')


def slug(value):
    text(value, 64)
    require(re.fullmatch('[a-z][a-z0-9_]*', value), 'slug')


def strings(values, low, high, limit=1024):
    require(type(values) is list and low <= len(values) <= high, 'list length')
    for v in values:
        text(v, limit)


def fields(obj, names):
    require(isinstance(obj, dict) and set(obj) == set(names.split()), names)


def validate_row(row, *, audio):
    extra = 'id lines focus intent mode options solutions why' if audio else 'kind variant bind scaffold'
    fields(row, COMMON + extra)
    target, ability = row['target'], row['ability']
    text(target)
    slug(ability)
    slug(row['facet'])
    require(type(row['holdout']) is bool, 'holdout')
    bg = row['background']
    strings(bg, 0, 32)
    require(len(set(bg)) == len(bg) and target not in bg, 'background')
    if not audio:
        slug(row['kind'])
        require(type(row['variant']) is int and row['variant'] >= 0, 'variant')
        text(row['bind'], 64)
        require(re.fullmatch('[0-9a-f]{64}', row['bind']), 'bind')
        require(row['scaffold'] in ('recognition', 'cued', 'retrieval'), 'scaffold')
        return target, row['kind'], row['variant']

    slug(row['id'])
    require((target.startswith('word:') and ability == 'listening') or
            (target.startswith('grammar:') and ability == 'understanding'), 'listening ability')
    lines, focus = row['lines'], row['focus']
    strings(lines, 1, 4, 64)
    for line in lines:
        require(not re.search(r'[<>]|^.{1,8}[:：]|https?://', line) and
                re.search('[ぁ-ゖァ-ヺ一-龯]', line), 'speech')
    require(type(focus) is int and 0 <= focus < len(lines), 'focus')
    text(row['why'], 160)
    choice = row['mode'] == 'choice'
    slug(row['intent'])
    require(row['mode'] in ('choice', 'order') and row['intent'] in INTENTS and
            choice == (row['intent'] != 'sequence'), 'intent')
    options, solutions = row['options'], row['solutions']
    strings(options, 2 if choice else 3, 4 if choice else 8, 40)
    require(type(solutions) is list and 1 <= len(solutions) <= 8, 'solutions')
    forms = set()
    for indices in solutions:
        require(type(indices) is list and all(type(i) is int and 0 <= i < len(options)
                                              for i in indices), 'index')
        if choice:
            require(len(set(options)) == len(options) and len(indices) == len(solutions) == 1, 'choice')
        else:
            require(sorted(indices) == list(range(len(options))), 'permutation')
            form = ''.join(options[i] for i in indices)
            require(form not in forms and (forms or form == lines[focus]), 'transcription')
            forms.add(form)
    return row['id']


def validate_item(target, item):
    fields(item, 'profiles listening')
    for table in item:
        rows = item[table]
        require(type(rows) is list and len(rows) <= 2048, 'target size')
        keys = [validate_row(row, audio=table == 'listening') for row in rows]
        require(keys == sorted(set(keys)) and all(row['target'] == target for row in rows), 'item key')


def validate_namespace(data):
    fields(data, 'schema_version items')
    require(type(data['schema_version']) is int and data['schema_version'] == 1 and
            isinstance(data['items'], dict), 'index version')
    for target, item in data['items'].items():
        validate_item(target, item)
