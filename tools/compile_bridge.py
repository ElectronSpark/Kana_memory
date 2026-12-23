"""Compile reviewed source into target shards inside the authenticated teaching database."""
from collections import defaultdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from kanamemory import bridge_contract as spec
from kanamemory.bridge_exposure import material, surfaces
from kanamemory.bridge_contract import canonical, digest, require


def _read(path, limit):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, 'file size')
    raw = path.read_bytes()
    require(not raw or raw.endswith(b'\n'), 'missing LF')
    return raw


def _decode(raw):
    require(len(raw) <= 65536, 'row length')
    value = json.loads(raw.decode('utf8'))
    require(canonical(value) == raw, 'canonical JSON required')
    return value


def sources(path):
    require(not path.is_symlink() and {p.name for p in path.iterdir()} ==
            {'manifest.json', 'profiles.jsonl', 'listening.jsonl'}, 'file set')
    manifest = _decode(_read(path / 'manifest.json', 1024)[:-1])
    spec.fields(manifest, 'format major profiles listening')
    require(manifest['format'] == 'kanamemory.bridge' and type(manifest['major']) is int
            and manifest['major'] == 1, 'version')
    for table in ('profiles', 'listening'):
        raw = _read(path / (table + '.jsonl'), 32 << 20)
        require(digest(raw) == manifest[table], 'checksum ' + table)
        previous = None
        for n, line in enumerate(raw.split(b'\n')[:-1], 1):
            require(n <= 100000, 'row count')
            row = _decode(line)
            key = spec.validate_row(row, audio=table == 'listening')
            require(previous is None or previous < key, f'{table} order or duplicate at {n}')
            previous = key
            yield table, key, row


def _identity(row):
    return [row[k] for k in ('target', 'ability', 'facet', 'intent')]


def next_history(path, ledger):
    """Derive a proposed, external registry. Never mutate the last accepted registry."""
    raw = _read(ledger, 32 << 20)
    old = json.loads(raw.decode('utf8'))
    require(canonical(old) + b'\n' == raw, 'history encoding')
    spec.fields(old, 'version active retired')
    active, retired = old['active'], old['retired']
    require(type(old['version']) is int and old['version'] == 1 and isinstance(active, dict)
            and isinstance(retired, list) and retired == sorted(set(retired))
            and not set(retired).intersection(active), 'history format')
    for key in [*active, *retired]:
        spec.slug(key)
    for value in active.values():
        spec.strings(value, 4, 4)
    current = {}
    banned = set(retired)
    for table, key, row in sources(path):
        if table == 'listening':
            identity = _identity(row)
            require(key not in banned and active.get(key, identity) == identity, 'reused id ' + key)
            current[key] = identity
    return dict(version=1, active=current, retired=sorted(banned | (active.keys() - current.keys())))


def compile_index(path, abilities, card, *, retired=(), existing=None, legacy=None, archived=None):
    archived = archived or {}
    items = defaultdict(lambda: dict(profiles=[], listening=[]))
    ordinary, held, exposed = set(), {}, set()
    for table, key, row in sources(path):
        target, ability = row['target'], row['ability']
        historical = (table == 'profiles' and not row['holdout'] and abilities.get(target) == []
                      and ability in archived.get(target, ()))
        require((historical or ability in abilities.get(target, ()))
                and all(abilities.get(b) or (abilities.get(b) == [] and archived.get(b)) for b in row['background']),
                f'unknown target, ability or background {key}')
        if table == 'profiles':
            q = card(*key)
            require(q and spec.binding(q) == row['bind'] and ability == q['ability'], f'stale binding {key}')
            mode = q['input_mode']
            require(mode != 'choice' or row['scaffold'] == 'recognition', 'choice scaffold')
            require(mode in ('text', 'typing', 'free_text') or row['scaffold'] != 'retrieval', 'retrieval')
            focus = parts = material(row, q)
        else:
            identity = tuple(_identity(row))
            require(key not in retired and tuple((existing or {}).get(key, identity)) == identity, 'reused id')
            parts = material(row)
            focus = surfaces(row['lines'][row['focus']])
        group = target, ability, row['facet']
        require(not held.keys() & parts, f'held sentence reused {key}')
        if row['holdout']:
            require(focus and focus.isdisjoint(exposed), f'held sentence exposed {key}')
            held.update({s: (group, key) for s in focus})
        elif not historical:
            ordinary.add(group)
        exposed.update(parts)
        items[target][table].append(row)
    for group, key in held.values():
        require(group in ordinary, f'no distinct lead {group}')
    if held and legacy:
        for key, q in legacy():
            for part in surfaces(q.get('audio_text')) | surfaces(q.get('prompt')):
                if part in held:
                    require(held[part][1] == key, f'held sentence {held[part][1]} in {key}')
    payload = dict(schema_version=1, items=dict(items))
    spec.validate_namespace(payload)
    return payload


def rebuild(path, documents, resources, *, retired=(), existing=None, ledger=None, proposal=None):
    from kanamemory import content_pack
    from build_teaching_content import build
    db = resources / 'teaching_content.sqlite3'
    if not path.exists():
        return None
    if ledger is not None:
        registry = next_history(path, ledger)
        # Production accepts only an explicitly reviewed registry. Staging
        # writes a proposal outside the package only after deep validation.
        if proposal is None:
            require(ledger.read_bytes() == canonical(registry) + b'\n', 'unapproved id changes')
        retired, existing = set(registry['retired']), registry['active']
    with content_pack.bundled_resources(resources), content_pack.shard_reads():
        # Both imports initialize the catalogue. A clean checkout has no bundled lessons
        # until the newly assembled teaching database is in scope.
        from kanamemory import learning_questions as questions, pronunciation_curriculum, sound_lessons
        from kanamemory.learning_content import learning_items

        catalogue = {it['id']: it for it in learning_items()}
        # A sound demonstration can still be taught as background. Keep its
        # original question bindings verifiable for saved answers, without
        # restoring any live ability, listening target or holdout lead.
        archived = {}
        for original in pronunciation_curriculum.pronunciation_items():
            target = original['id']
            item = catalogue.get(target)
            if item and not item['abilities'] and item.get('sound_mode') in ('demo', 'context', 'optional'):
                if sound_lessons.lesson(item) and sound_lessons.lesson(original):
                    archived[target] = original['abilities']

        def card(target, kind, variant):
            item = catalogue[target]
            if target in archived:
                item = dict(item, abilities=archived[target])
            templates = questions.practice_templates(item)
            if (kind not in questions.question_kinds(item, templates=templates)
                    or variant >= (len(templates.get(kind, ())) or 2)
                    or (kind, variant) in questions.retired_practice_variants(item, templates)):
                return None
            return questions.build_learning_question(item, kind, variant=variant, templates=templates)

        def legacy():
            for target, item in catalogue.items():
                table = questions.practice_templates(item)
                removed = questions.retired_practice_variants(item, table)
                for kind in questions.question_kinds(item, templates=table):
                    for variant in range(len(table.get(kind, ())) or 2):
                        if (kind, variant) not in removed:
                            yield (target, kind, variant), questions.build_learning_question(
                                item, kind, variant=variant, templates=table)

        payload = compile_index(path, {k: i['abilities'] for k, i in catalogue.items()}, card,
                                retired=retired, existing=existing, legacy=legacy if ledger is not None else None,
                                archived=archived)
    dest = documents / (spec.NAMESPACE + '.json')
    document = content_pack.namespace_document(spec.NAMESPACE, payload)
    with TemporaryDirectory(dir=resources) as tmp:
        scratch = Path(tmp) / db.name
        with dest.open('xb') as f:
            f.write(canonical(document))
        try:
            result = build(documents, scratch, profile='personal', layout='sharded', reuse_pack=db)
            content_pack.validate_pack(scratch, deep=True)
            if ledger is not None and proposal is not None:
                with proposal.open('xb') as out:
                    out.write(canonical(registry) + b'\n')
            scratch.replace(db)
            return result
        finally:
            dest.unlink()
