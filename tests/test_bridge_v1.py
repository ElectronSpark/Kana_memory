"""No production content or real user history is needed for the bridge."""
from datetime import timedelta

import pytest

from support.app_fixtures import question_app as question_app, setup_app as setup_app  # noqa: F401
from support.learning_fixtures import learning_app as learning_app  # noqa: F401

from kanamemory import bridge_contract as contract, bridge_tasks as tasks
from kanamemory.bridge_dispatch import Direction, Window, choose, recent_failures
from kanamemory.learning_questions import grade_learning_answer
from kanamemory.study_goal import Goal
from kanamemory.word_blocks import requires_all_blocks
from support.learning_store_fixtures import START, item, ready, stores  # noqa: F401

TARGET = 'grammar:synthetic:bridge'
CLIP = dict(target=TARGET, ability='understanding', id='sample', facet='repetition',
            background=[], holdout=False, lines=['またまた来た。'], focus=0,
            intent='sequence', mode='order', options=['来た。', 'また', 'また'],
            solutions=[[1, 2, 0]], why='两次重复。')
CHOICE = dict(CLIP, id='check', mode='choice', options=['来了', '没来'], intent='meaning', solutions=[[0]])


@pytest.mark.parametrize('bad', [
    dict(id='A B'), dict(ability='listening'), dict(background=[TARGET]), dict(holdout=1),
    dict(focus=False), dict(solutions=[[0, 2, 1]]), dict(solutions=[[1, 1, 0]]),
    dict(solutions=[[1, 2, 0], [2, 1, 0]]), dict(options=['', 'b', 'c']), dict(intent='place'),
    dict(lines=['A：またまた来た。']), dict(lines=['あ' * 65]), dict(other=None),
])
def test_reject_entire_invalid_row(bad):
    with pytest.raises(ValueError):
        contract.validate_row(dict(CLIP, **bad), audio=True)


def test_holdout_and_profile_gates():
    reserved = dict(CHOICE, holdout=True, id='later', background=['x'], lines=['明日行く。'])
    q = tasks.build(item(TARGET), CLIP, 0)
    event = dict(question=q, scheduled=True, role='primary', outcome='correct')
    other = dict(event, question=dict(q, bridge_facet='other'))
    valid = [event, other]
    assert tasks.eligible(reserved, {'x'}, valid, 'v1')
    assert not tasks.eligible(reserved, set(), valid, 'v1')
    for history in ([], [event], [event, dict(other, retracted=True)], [other, other],
                    [event, dict(other, question=dict(q, bridge_key='bridge1/later'))]):
        assert not tasks.eligible(reserved, {'x'}, history, 'v1')
    raw = dict(kind='grammar_meaning', variant=1, stage=0)
    profiles = {(raw['kind'], 1): dict(reserved, scaffold='cued')}
    assert tasks.profile_candidates([raw], profiles, {'x'}, valid, 'v1', True) == [dict(raw, stage=1)]
    assert tasks.profile_candidates([raw], profiles, {'x'}, [], 'v1', True) == []
    assert raw['stage'] == 0


def test_progression_on_success_and_scarce_audio():
    def pick(previous, **changes):
        event = dict(question=tasks.build(item(TARGET), previous, 0),
                     scheduled=True, role='primary', outcome='correct', audio_used=True, bridge_plays=1)
        return tasks.select([CLIP, CHOICE], set(), [dict(event, **changes)], 'v1')
    assert pick(CHOICE) == CLIP
    assert pick(CLIP) == CHOICE
    for change in (dict(bridge_plays=2), dict(assisted=True), dict(retracted=True),
                   dict(role='practice'), dict(outcome='incorrect'), dict(translation_opened=True)):
        assert pick(CHOICE, **change) == CHOICE
    assert tasks.select([CLIP], set(), [], 'v1') == CLIP
    # A reserved test can't serve as the first recognition step.
    assert tasks.select([dict(CHOICE, holdout=True), CLIP], set(), [], 'v1') == CLIP
    assert tasks.select([dict(CLIP, background=['x'])], set(), [], 'v1') is None


def test_mixed_listening_waits_for_a_real_choice_before_ordering():
    choice = dict(CHOICE, background=['x'])
    for attempt in range(4):
        bank = [CLIP, choice]
        assert tasks.select(bank, set(), [], 'v1', attempt) is None
        assert tasks.select(bank, {'x'}, [], 'v1', attempt) == choice
        event = dict(question=tasks.build(item(TARGET), choice, 0), scheduled=True,
                     role='primary', outcome='correct', audio_used=True, bridge_plays=1)
        assert tasks.select(bank, {'x'}, [event], 'v1', attempt) == CLIP
        for change in (dict(bridge_plays=None), dict(hinted=True), dict(assisted=True),
                       dict(retracted=True), dict(options_before_audio=True)):
            assert tasks.select(bank, set(), [dict(event, **change)], 'v1', attempt) is None
        assert tasks.select(bank, set(), [event], 'v2', attempt) is None


def test_blocks_must_form_a_permutation_by_value():
    q = tasks.build(item(TARGET), CLIP, 0)
    assert requires_all_blocks(q)
    assert q['choices'] == [CLIP['options'][i] for i in q['bridge_indices']]
    assert grade_learning_answer(q, ['また', 'また', '来た。'])['correct']
    assert grade_learning_answer(q, 'また来た。また')['status'] == 'incorrect'
    assert grade_learning_answer(q, 'また来た。')['status'] == 'invalid'
    assert grade_learning_answer(q, 'またまたまた')['status'] == 'invalid'
    other = tasks.build(item(TARGET), dict(CLIP, why='新解释'), 0)
    assert other['bridge_key'] == q['bridge_key'] and other['bridge_revision'] != q['bridge_revision']


@pytest.mark.parametrize('clip', [CLIP, CHOICE])
@pytest.mark.parametrize('heard', [False, True])
def test_pending_and_settlement_once(stores, clip, heard):
    store, learning = stores
    lesson = item(TARGET)
    learning.enroll(lesson, now=START)
    now = ready(learning, TARGET)
    q = tasks.build(lesson, clip, 0)
    qid = q['id']
    assert learning.append_questions(q, now=now) == [qid]
    if heard:
        learning.save_draft(qid, {'audio_ok': True, 'bridge_plays': 2})
        learning.save_draft(qid, {'bridge_plays': 1})
    restored = learning.current([q['kind']], now=now)
    assert restored['question']['bridge_indices'] == q['bridge_indices']
    result = learning.submit(qid, q['answer'], False, now=now)
    assert result['outcome'] == ('correct' if heard else 'device_failure')
    assert result['presentation']['bridge_plays'] == (2 if heard else 0)
    assert learning.submit(qid, 'x', False, now=now) == result
    event = learning.finalize(qid, 3 if heard else None, now=now)
    assert bool(event['scheduled']) == heard
    assert learning.finalize(qid, 3 if heard else None, now=now) == event
    unit = learning.get_unit(TARGET, 'understanding')
    assert unit['review_count'] == int(heard)
    assert learning.get_unit(TARGET, 'application')['review_count'] == 0
    evidence = list(store.teaching_queries.review_window([unit['unit_id']]))
    if heard:
        assert evidence[0]['hinted'] and evidence[0]['heard']
        from kanamemory.dispatch_state import recent_rows
        assert recent_rows(store._db, unit['unit_id'], 1)[0]['bridge_plays'] == 2


def test_direction_evidence_and_boundaries():
    missed = dict(assisted=False, retracted=False, eligible=True, outcome='incorrect', scheduled=True,
                  independent=True, translated=False, hinted=False, revision='v1', content_revision='v1',
                  occurred_at_utc=START.isoformat())
    assert recent_failures([missed, missed], START)
    for change in (dict(heard=True), dict(task_family='partial_segment_completion'),
                   dict(task_family='initial_mora_completion'), dict(revision='v2', content_revision='v2')):
        assert not recent_failures([missed, dict(missed, **change)], START)
    assert not recent_failures([missed], START)
    for change in (dict(retracted=True), dict(eligible=False), dict(assisted=True), dict(content_revision='v2'),
                   dict(outcome='correct'), dict(translated=True), dict(hinted=True), dict(independent=False)):
        assert not recent_failures([dict(missed, **change), missed], START)
    for days in (-1, 22):
        assert not recent_failures([missed, missed], START + timedelta(days=days))
    a, b, c = ('1', 'reading'), ('1', 'use'), ('2', 'reading')
    directions = [Direction(a, START), Direction(b, START, weak=True), Direction(c, START)]
    assert choose(directions, [], {}, START) == (1, 'weak')
    assert choose(directions, ['1'], {}, START) == (2, 'recent_exposure')
    assert choose(directions, [], {c: 3}, START) == (2, 'wait')


def test_shadow_and_limited_preserve_peers_and_protected_work():
    rows = [dict(unit_id=i, question_id=i, content_id=str(i), ability='use', result_json=None,
                 instruction_ready=True, draft_json='{}', due_at_utc=START.isoformat()) for i in range(6)]
    goal = Goal(frozenset((r['content_id'], 'use') for r in rows))
    for mode in ('shadow', 'limited'):
        win = Window(mode)
        reads = []

        def order(tier=3):
            return list(win.order(goal, rows, lambda r: tier, lambda r: (False, 'weak' if r['unit_id'] == 3 else ''),
                                  lambda ids: reads.append(ids) or [], START))
        assert order(2) == rows
        ordered = order()
        assert ordered[0]['unit_id'] == (0 if mode == 'shadow' else 3)
        assert sorted(r['unit_id'] for r in ordered) == list(range(6))
        assert order() == ordered and len(reads) == 1 and not win.skipped
        rows[0]['draft_json'] = '{"presented":true}'
        assert order() == rows
        rows[0]['draft_json'] = '{}'
        win.complete(('3', 'use'))
        assert bool(win.skipped) == (mode == 'limited')
        win.reset()
        assert not win.evidence and not win.skipped


@pytest.mark.parametrize('clip', [CLIP, CHOICE])
def test_ui_no_choices_before_saved_playback(learning_app, monkeypatch, clip):
    from kanamemory import course_answer_runtime as runtime, learning_ui
    from support.fake_ui import text_of
    app = learning_app
    monkeypatch.setattr(learning_ui, 'autoplay_prompt', lambda *a, **kw: None)
    lesson = item(TARGET)
    app.learning_store.enroll(lesson, now=START)
    now = ready(app.learning_store, TARGET)
    q = tasks.build(lesson, clip, 0)
    app.learning_store.append_questions(q, now=now)
    current = app.learning_store.current([q['kind']], now=now)
    app.show_learning_question(current)
    shown = runtime.answer_session(app).question
    assert q['task'] in text_of(app.body)
    assert q['audio_text'] not in text_of(app.body)
    assert all(option not in text_of(app.body) for option in q['choices'])
    stale = app._learning_listening_options
    stale(shown, failed=True)
    stale(shown, save_failed=True)
    assert all(option not in text_of(app.body) for option in q['choices'])
    runtime.audio_played(app, shown)
    assert runtime.answer_session(app).audio_ok
    assert all(option in text_of(app.body) for option in q['choices'])
    stale(shown, failed=True)
    assert all(option in text_of(app.body) for option in q['choices'])
    runtime.audio_played(app, runtime.answer_session(app).question)
    assert runtime.answer_session(app).state['bridge_plays'] == 2
    app.submit_learning_answer(q['answer'], question_id=q['id'])
    assert text_of(app.body).count(q['feedback']) == 1


def test_full_dispatch_on_saved_reviews(stores):
    store, learning = stores
    keys = set()
    for i in range(5):
        cid = f'{TARGET}_{i}'
        lesson = item(cid, abilities=['understanding'])
        learning.enroll(lesson, now=START)
        now = ready(learning, cid)
        q = tasks.build(lesson, dict(CHOICE, id=f'item_{i}', target=cid), 0)
        learning.append_questions(q, now=now)
        learning.save_draft(q['id'], {'audio_ok': True})
        learning.submit(q['id'], q['answer'], True, now=now)
        learning.finalize(q['id'], 3, now=now)
        keys.add((cid, 'understanding'))
        learning.append_questions(tasks.build(lesson, dict(CHOICE, id=f'item_{i}', target=cid), 1), now=now)
    when = now + timedelta(days=30)
    enabled = [q['kind']]
    baseline = learning.current(enabled, now=when)
    assert baseline['type'] == 'question'
    goal = store._study_goal = Goal(frozenset(keys), window=Window('shadow'))
    shadow = learning.current(enabled, now=when)
    assert baseline['question']['id'] == shadow['question']['id']
    goal.window.policy = 'limited'
    goal.recent = [baseline['question']['target_id']]
    new = learning.current(enabled, now=when)
    assert new['question']['target_id'] != goal.recent[0]
    assert new['bridge_reason'] == 'recent_exposure'
    assert len(goal.window.evidence) == len(keys)


def test_cold_start_preserves_playback_and_result(stores):
    from kanamemory.practice_archive import archive_previous_rounds
    store, learning = stores
    lesson = item(TARGET)
    learning.enroll(lesson, now=START)
    now = ready(learning, TARGET)
    q = tasks.build(lesson, CLIP, 0)
    learning.append_questions(q, now=now)
    draft = dict(audio_ok=True, bridge_plays=1, parts=q['choices'][:1], used=[0])
    learning.save_draft(q['id'], draft)
    archive_previous_rounds(store, now=now, keep_route_kana=True, checkpoint_dispatch=True)
    restored = learning.current([q['kind']], now=now)
    assert restored['draft']['parts'] == q['choices'][:1]
    saved = learning.submit(q['id'], q['answer'], True, now=now)
    archive_previous_rounds(store, now=now, keep_route_kana=True, checkpoint_dispatch=True)
    assert learning.current([q['kind']], now=now)['result'] == saved
    assert learning.finalize(q['id'], 3, now=now)['scheduled']


def test_reviewed_pair_respects_revisions_contrast_and_priority():
    from kanamemory.bridge_evidence import _ARU, _IRU, _NEED, _REVISIONS
    first, next_, other = _ARU, _IRU, 'word:unrelated'
    questions = {cid: dict(id=cid, target_id=cid, revision=_REVISIONS.get(cid, 'other'), ability='use')
                 for cid in (first, next_, other, _NEED)}
    window = Window.from_questions('limited', questions)
    goal = Goal(frozenset((cid, 'use') for cid in questions), window=window)
    goal.complete(questions[first])
    assert window.adjacent == {next_}  # not all words with that sound
    rows = [dict(content_id=cid, unit_id=cid, question_id=cid, ability='use', due_at_utc=START.isoformat(),
                 instruction_ready=True, result_json=None, draft_json='{}') for cid in (next_, other)]

    def take(weak=False):
        return next(window.order(goal, rows, lambda r: 3,
                                 lambda r: (False, 'weak' if weak and r is rows[0] else ''),
                                 lambda _: (), START))['content_id']
    assert take() == other
    assert take(True) == next_
    window.skipped[(next_, 'use')] = 3
    assert take() == next_
    window.reset()
    assert take() == next_
    for change in (dict(revision='other'), dict(practice={'task_family': 'contrast'}),
                   dict(personal_revision='new'), dict(ai_generated=True)):
        window.shown(dict(questions[first], **change))
        assert take() == next_
    window.shown(questions[next_])
    assert window.adjacent == {first, _NEED}


def test_tail_ties_do_not_displace_a_weak_or_first_listen():
    rows = [Direction((cid, ability), START) for cid, ability in
            [('a', 'reading'), ('b', 'reading'), ('b', 'use')]]
    assert choose(rows, [], {}, START)[0] == 1
    assert choose(rows, [], {rows[0].key: 3}, START) == (0, 'wait')
    assert choose(rows, ['b'], {}, START)[0] == 0
    for signal in ('weak', 'pending'):
        changed = [Direction(rows[0].key, START, **{signal: True}), *rows[1:]]
        assert choose(changed, [], {}, START)[0] == 0


def test_active_clock_excludes_audio_unstable_pages_and_invalid_samples(stores):
    from kanamemory.bridge_evidence import observe, burden, load_key
    from kanamemory.course_operation_group import OperationSample
    store, _ = stores
    store.set_setting('listen_read_order_v1', 'limited')
    q = dict(id='a', prompt='', audio_text='読みます。', input_mode='choice')
    outcome = {'outcome': 'correct'}
    sample = OperationSample()
    sample.pending = ('a', False, 'listen_choice')
    sample.preparing_ns = 1000000000
    sample.ready('a', now_ns=1200000000, context=(1, 2))
    sample.start_audio('a', now_ns=1300000000, context=(1, 2))
    assert sample.shown_ns is None  # stale playback serial
    sample.preparing_ns = 1000000000
    sample.ready('a', now_ns=1200000000, context=(1, 2))
    sample.start_audio('a', now_ns=1300000000, context=(1, 3))
    sample.finish_audio('a', now_ns=4300000000, completed=True)
    sample.submitted('a', now_ns=17200000000, context=(1, 3))
    assert sample.submitted_timing == (200, 13000, 3000)
    for i in range(10):
        observe(store, sample, q, outcome)
        assert burden(q, store._bridge_timings) == (0 if i < 9 else 2)
    assert burden(dict(q, input_mode='text'), store._bridge_timings) == 0
    assert burden(dict(q, audio_text='', prompt='本です'), store._bridge_timings) == 0
    assert burden(dict(q, audio_text='あ' * 50), store._bridge_timings) == 1
    observe(store, sample, q, dict(outcome, assisted=True))
    for timing in ((10, 0, 1), (10, 90000, 1), (5000, 800, 1), (50, 500, 0), None):
        sample.submitted_timing = timing
        observe(store, sample, q, outcome)
    sample.interrupt()
    observe(store, sample, q, outcome)
    assert store._bridge_timings[load_key(q)] == (13000,) * 10


def test_context_discount_conservative_and_reversible():
    from kanamemory.bridge_evidence import settled_contexts
    from kanamemory.learning_practice_policy import question_scaffold
    lesson = item(TARGET)

    def attempt(idx):
        q = dict(target_id=TARGET, revision=lesson['revision'], kind='grammar_cloze', input_mode='text',
                 prompt=f'{idx}日（　）', answer='に', ability='application',
                 practice=dict(schema_version=1, task_family='contextual_completion', scaffold='retrieval',
                               context_id=f'test:context:{idx}', background_ids=[], target_spans=[], reviewed=True))
        return dict(question=q, outcome='correct', role='primary', rating=3, scheduled=True, bridge_clean=True,
                    occurred_at_utc=(START + timedelta(days=idx)).isoformat())
    a, b = attempt(0), attempt(1)

    def settled(x, y):
        return settled_contexts([x, y], lesson, 'application', {})
    proven = settled(a, b)
    assert len(proven) == 2 and not settled(a, a)
    assert question_scaffold(dict(b['question'], bridge_scaffold='cued')) == 'cued'
    for change in (dict(retracted=True), dict(assisted=True), dict(bridge_clean=False), dict(outcome='incorrect'),
                   dict(translation_opened=True), dict(occurred_at_utc=(START + timedelta(hours=23)).isoformat()),
                   dict(question=dict(b['question'], revision='other')),
                   dict(question=dict(b['question'], prompt=a['question']['prompt'])),
                   dict(question=dict(b['question'], requires_audio=True)),
                   dict(question=dict(b['question'], bridge_scaffold='cued'))):
        assert not settled(a, dict(b, **change))
    first = dict(kind='grammar_cloze', stage=2, input_mode='text', family='contextual_completion',
                 fingerprint='old', context='test:context:0')
    alt = dict(first, context='test:context:new', fingerprint='fresh')
    pool = [(0, first), (1, alt)]
    state = {'bridge_active': True}
    assert tasks.lighter_peer(pool, pool[0], state, set(), set(), proven) == pool[1]
    assert tasks.lighter_peer(pool, pool[0], state, set(), {0}, proven) == pool[0]
    assert tasks.lighter_peer(pool[:1], pool[0], state, set(), set(), proven) == pool[0]
    assert tasks.lighter_peer(pool, pool[0], state, set(), set()) == pool[0]


def test_opened_dialogue_does_not_change_turn_at_cold_start(stores):
    from kanamemory.practice_archive import archive_previous_rounds
    from support.learning_store_fixtures import question
    store, learning = stores
    learning.enroll(item(TARGET), now=START)
    now = ready(learning, TARGET)
    q = question(TARGET, kind="grammar_audio_meaning", audio_text="はい。\nありがとう。",
                 prompt="A：はい。\nB：ありがとう。", requires_audio=True, heard_turn=1,
                 heard_goal="meaning", answer="谢谢", choices=["再见", "谢谢"])
    learning.append_questions(q, now=now)
    learning.save_draft(q["id"], {"presented": True})
    archive_previous_rounds(store, now=now, keep_route_kana=True, checkpoint_dispatch=True)
    restored = learning.current([q["kind"]], now=now)
    assert restored["question"]["id"] == q["id"]
    assert restored["question"]["heard_turn"] == 1
    assert restored["draft"]["presented"] is True


def test_audio_upgrade_survives_intervening_read_but_not_unreliable_evidence():
    lesson = item(TARGET)
    first = dict(question=tasks.build(lesson, CHOICE, 0), audio_used=True, scheduled=True,
                 role='primary', outcome='correct', bridge_plays=1)
    read = dict(first, question=dict(revision='v1', kind='grammar_meaning'))

    def pick(events, choice=CHOICE):
        return tasks.select([choice, CLIP], set(), events, 'v1')['mode']

    assert pick([first, read]) == 'order'
    for change in (dict(hinted=True), dict(options_before_audio=True), dict(bridge_plays=None),
                   dict(audio_used=False), dict(bridge_plays=True), dict(bridge_plays=2)):
        assert pick([dict(first, **change), read]) == 'choice'
    assert pick([first, read], dict(CHOICE, why='修订')) == 'choice'
    for boundary in (dict(retracted=True), dict(assisted=True), dict(outcome='incorrect'),
                     dict(hinted=True), dict(options_before_audio=True),
                     dict(question=dict(revision='v2'))):
        assert pick([first, dict(read, **boundary)]) == 'choice'
    assert pick([first, dict(read, outcome='incorrect'), first]) == 'order'


def test_lower_load_keeps_target_and_transfer_status():
    first = dict(kind='grammar_meaning', stage=0, input_mode='choice', family='meaning',
                 variant=1, fingerprint='a', load_unknown=1)
    second = dict(first, variant=2, fingerprint='b', load_unknown=0)
    pool = [(0, first), (1, second)]
    profile = dict(facet='time', scaffold='recognition', holdout=False)
    profiles = {(first['kind'], 1): profile}
    state = dict(bridge_active=True, bridge_profiles=profiles)

    def pick():
        return tasks.lighter_peer(pool, pool[0], state, set(), set())

    assert pick() == pool[0]  # unbound alternative
    for change in (dict(facet='location'), dict(scaffold='cued'), dict(holdout=True)):
        profiles[first['kind'], 2] = dict(profile, **change)
        assert pick() == pool[0]
    profiles[first['kind'], 2] = profile
    assert pick() == pool[1]
    profile['holdout'] = True
    assert pick() == pool[0]


def test_archive_window_and_undo_do_not_restore_novelty(stores):
    from kanamemory.learning_evidence import LearningEvidenceStore
    store, learning = stores
    lesson = item(TARGET)
    learning.enroll(lesson, now=START)
    now = ready(learning, TARGET)
    q = tasks.build(lesson, dict(CHOICE, lines=['またまた来た。', '雨。']), 0)
    learning.append_questions(q, now=now)
    learning.save_draft(q['id'], dict(audio_ok=True, bridge_plays=1, options_before_audio=True))
    held = dict(CHOICE, holdout=True, id='other', lines=['雨！'])
    assert store.queries.bridge_reader()(held, None)
    learning.submit(q['id'], q['answer'], True, now=now)
    learning.finalize(q['id'], 3, now=now)
    e = learning.practice_history(TARGET, 'understanding')[-1]
    assert e['hinted'] and e['options_before_audio']
    uid = learning.get_unit(TARGET, 'understanding')['unit_id']
    assert next(store.teaching_queries.review_window([uid]))['hinted']
    LearningEvidenceStore(store).retract('course:' + e['event_id'], 'test', now=now)
    assert learning.practice_history(TARGET, 'understanding')[-1]['retracted']
    lead = dict(e, question=tasks.build(lesson, CHOICE, 1))
    seen = store.queries.bridge_reader()
    assert seen(dict(CHOICE, lines=['違う。']), None)
    assert not tasks.eligible(held, set(), [lead] * 24, 'v1', seen)
    assert not tasks.eligible(held, set(), [lead] * 24, 'v1')
    assert tasks.eligible(dict(held, lines=['明日は休みです。']), set(), [lead] * 24, 'v1', seen)


def test_wait_is_per_direction_and_streak_breaks_only_ties():
    window = Window('limited')
    keys = [('a', 'use'), ('b', 'use'), ('b', 'reading')]
    goal = Goal(frozenset(keys), {0: 'choice', 1: 'text', 2: 'choice'}, streak=3, last='choice')
    rows = [dict(unit_id=i, question_id=i, content_id=k, ability=a, result_json=None, draft_json='{}',
                 instruction_ready=True, due_at_utc=START.isoformat()) for i, (k, a) in enumerate(keys)]

    def step():
        return next(window.order(goal, rows, lambda _: 3, lambda _: (0, ''), lambda _: [], START))

    assert step()['unit_id'] == 1
    window.skipped[keys[2]] = 2
    window.complete(keys[1])
    assert window.skipped[keys[2]] == 2
    goal.completed.add(keys[1])
    window.skipped[keys[0]] = 3
    assert step()['unit_id'] == 0
    window.complete(keys[0])
    assert window.skipped[keys[2]] == 3 and step()['unit_id'] == 2
    window.reset()
    assert not window.skipped


def test_discount_requires_matching_current_direction():
    from kanamemory.bridge_evidence import settled_contexts
    lesson = item(TARGET)
    profiles, history = {}, []
    for n, kind in enumerate(('grammar_cloze', 'grammar_transform')):
        profile = dict(target=TARGET, ability='application', facet='ending', kind=kind, variant=0,
                       scaffold='retrieval', background=[], holdout=False, bind=str(n) * 64)
        profiles[kind, 0] = profile
        q = dict(target_id=TARGET, revision='v1', kind=kind, variant=0, input_mode='text', answer='に',
                 prompt=f'{n}日（　）', ability='application', **tasks.tags(profile),
                 practice=dict(schema_version=1, task_family='contextual_completion', scaffold='retrieval',
                               context_id=f'test:context:{n}', background_ids=[], target_spans=[], reviewed=True))
        history.append(dict(question=q, outcome='correct', role='primary', rating=3, scheduled=True,
                            bridge_clean=True, occurred_at_utc=(START + timedelta(days=n)).isoformat()))
    assert len(settled_contexts(history, lesson, 'application', profiles)) == 2
    profiles['grammar_cloze', 0]['bind'] = 'a' * 64
    assert not settled_contexts(history, lesson, 'application', profiles)
    for e in history:
        for k in tasks.tags(profile):
            e['question'].pop(k)
    assert not settled_contexts(history, lesson, 'application', {})


@pytest.mark.parametrize('stage', ['draft', 'result', 'rated'])
def test_backup_actual_zip_roundtrip(stores, tmp_path, stage):
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from kanamemory.learning_evidence import LearningEvidenceStore
    store, learning = stores
    lesson = item(TARGET)
    learning.enroll(lesson, now=START)
    now = ready(learning, TARGET)
    q = tasks.build(lesson, CLIP, 0)
    key = q['id']
    learning.append_questions(q, now=now)
    learning.save_draft(key, dict(audio_ok=True, bridge_plays=1, used=[0], parts=q['choices'][:1]))
    if stage != 'draft':
        learning.submit(key, q['answer'], True, now=now)
    if stage == 'rated':
        learning.finalize(key, 3, now=now)
    archive = tmp_path / 'progress.zip'
    archive.write_bytes(store.export_backup())
    assert archive.read_bytes()[:2] == b'PK'
    with StudyStore(tmp_path / 'restored', time_zone='UTC') as other:
        for _ in range(2):
            other.import_backup(archive.read_bytes())
            restored = LearningStore(other)
            assert other.queries.bridge_reader()(CLIP, None)
            if stage != 'rated':
                view = restored.current([q['kind']], now=now)
                assert view['question']['bridge_revision'] == q['bridge_revision']
                if stage == 'draft':
                    assert view['draft']['parts'] == q['choices'][:1]
                else:
                    assert view['result']['outcome'] == 'correct'
                assert restored.submit(key, q['answer'], True, now=now)['outcome'] == 'correct'
            receipt = restored.finalize(key, 3, now=now)
            assert restored.finalize(key, 3, now=now) == receipt
            e, = restored.practice_history(TARGET, 'understanding')
            LearningEvidenceStore(other).retract('course:' + e['event_id'], 'test', now=now)
            assert restored.finalize(key, 3, now=now) == receipt
            assert restored.get_unit(TARGET, 'understanding')['review_count'] == 1
            assert other.queries.bridge_reader()(CLIP, None)


@pytest.mark.parametrize('change', ['audio_text', 'bridge_key', 'bridge_revision'])
@pytest.mark.parametrize('opened', [False, True])
def test_refresh_audio_material_only(stores, monkeypatch, change, opened):
    from kanamemory import course_planning
    from kanamemory.course_line.refresh import plan_refresh, apply_refresh, stimulus
    store, learning = stores
    lesson = item(TARGET)
    learning.enroll(lesson, now=START)
    now = ready(learning, TARGET)
    q = tasks.build(lesson, CHOICE, 0)
    learning.append_questions(q, now=now)
    if opened:
        learning.save_draft(q['id'], dict(presented=True))
    updated = dict(q)
    updated[change] = {'audio_text': 'また来た。', 'bridge_key': 'bridge1/replacement',
                       'bridge_revision': 'b' * 64}[change]
    monkeypatch.setattr(course_planning, 'iter_question_plans', lambda *a, **kw: [(None, updated)])
    old = learning.get_unit(TARGET, 'understanding')
    revision = store.read_revision()
    changes = plan_refresh(learning, [q['kind']], now=now,
                           history={(TARGET, 'understanding'): (stimulus(updated),)})
    assert len(changes) == int(not opened)
    if changes:
        assert apply_refresh(learning, changes, expected_revision=revision, now=now)
    head = learning.current([q['kind']], now=now)
    assert head['question'][change] == (q if opened else updated)[change]
    assert old == learning.get_unit(TARGET, 'understanding')


def test_changed_lead_no_longer_unlocks_holdout():
    event = dict(question=tasks.build(item(TARGET), CHOICE, 0), scheduled=True,
                 outcome='correct', role='primary', audio_used=True, bridge_plays=1)
    read = dict(event, question=dict(target_id=TARGET, ability='understanding', revision='v1'))
    ext = dict(listening=[CHOICE], profiles=[])
    hold = dict(CHOICE, id='hold', holdout=True, lines=['明日来る。'])
    assert tasks.eligible(hold, set(), tasks.current_history([event, read], ext), 'v1')
    ext['listening'] = [dict(CHOICE, why='修订')]
    assert not tasks.eligible(hold, set(), tasks.current_history([event, read], ext), 'v1')


def _reading(cid):
    return dict(target_id=cid, ability='reading', kind='vocab_reading', revision='v1',
                prompt='切符', input_mode='text', practice=dict(schema_version=1, reviewed=True,
                task_family='contextual_reading', context_id='ticket', scaffold='retrieval',
                target_spans=[dict(start=0, end=2, quote='切符')], background_ids=[]))


def _observed(**changes):
    event = dict(unit_id='a', correct=True, heard=False, eligible=True, translated=False,
                 assisted=False, retracted=False, outcome='correct', scheduled=True,
                 revision='v1', content_revision='v1', hinted=False, kind='vocab_reading',
                 independent=True, listening=False, bridge_key=None, bridge_revision=None)
    return {**event, **changes}


def _first(questions, observations, policy='limited', tier=3):
    window = Window.from_questions(policy, questions)
    goal = Goal(frozenset((q['target_id'], q['ability']) for q in questions.values()))
    rows = [dict(unit_id=k, question_id=k, content_id=q['target_id'], ability=q['ability'],
                 result_json=None, draft_json='{}', instruction_ready=True, review_count=2,
                 due_at_utc=START.isoformat()) for k, q in questions.items()]
    result = window.order(goal, rows, lambda r: tier, lambda r: (0, ''), lambda ids: observations, START)
    return next(result)['question_id'], window.comparison[-1:]


@pytest.mark.parametrize('invalid', [
    dict(heard=True), dict(hinted=True), dict(assisted=True), dict(retracted=True),
    dict(eligible=False), dict(translated=True), dict(scheduled=False), dict(reviewed=None),
    dict(independent=False), dict(kind='vocab_reading_choice'), dict(content_revision='old'),
    dict(task_family='initial_mora_completion'), dict(task_family='partial_segment_completion'),
])
def test_only_verified_reading_releases_pending_priority(invalid):
    tasks = {k: _reading(k) for k in 'ab'}
    known = _observed()
    uncertain = _observed(unit_id='b', **invalid)
    events = [known, uncertain]
    assert _first(tasks, events) == ('b', ('unseen_reading',))
    assert _first(tasks, events, 'shadow')[0] == 'a'
    assert _first(tasks, events, tier=2) == ('a', ())
    assert _first(tasks, [known, _observed(unit_id='b')]) == ('a', ('due',))
    assert _first(tasks, [dict(uncertain, unit_id='a'), dict(known, unit_id='b')])[0] == 'a'


@pytest.mark.parametrize('change', [
    dict(input_mode='choice'), dict(input_mode='reorder'), dict(guided=True),
    dict(practice=None), dict(bridge_scaffold='cued'), dict(requires_audio=True),
])
def test_cued_reading_cannot_claim_retrieval_priority(change):
    assert _first({'a': _reading('a'), 'b': dict(_reading('b'), **change)}, [_observed()])[0] == 'a'


def test_window_uses_active_target_material_not_only_queued_keys(monkeypatch):
    from kanamemory import content_pack
    item = dict(id=TARGET, family='grammar', revision='v1')
    live = dict(CHOICE, id='valid', lines=['来ました。'])
    other = dict(CHOICE, id='other', facet='other')
    extension = dict(profiles=[], listening=[CHOICE, live, other])
    monkeypatch.setattr(content_pack, 'load_core_namespace', lambda key: {'items': {TARGET: extension}})
    questions = dict(a=dict(target_id='first', revision='v1', ability='understanding', input_mode='choice'),
                     b=tasks.build(item, CHOICE, 2))

    def prior(row):
        return _observed(unit_id='b', heard=True, listening=True, independent=False,
                         bridge_key='bridge1/' + row['id'], **tasks.tags(row))

    valid = prior(live)
    assert _first(questions, [valid]) == ('a', ('due',))
    for row in (other, dict(live, id='retired'), dict(live, why='改版。')):
        assert _first(questions, [prior(row)]) == ('b', ('unseen_listening',))
    assert _first(questions, [dict(valid, bridge_revision=None)])[0] == 'b'
    assert _first(questions, [prior(dict(live, id='retired')), valid])[0] == 'b'
    assert _first(questions, [valid, prior(dict(live, id='retired'))])[0] == 'a'


@pytest.mark.parametrize('clip', [CHOICE, CLIP])
def test_reviewed_audio_requires_exact_live_snapshot(monkeypatch, clip):
    from kanamemory import content_pack, learning_content
    from kanamemory.learning_evidence import reviewed_question
    item = dict(id=TARGET, family='grammar', revision='v1')
    index = {'items': {TARGET: dict(profiles=[], listening=[clip])}}
    monkeypatch.setattr(content_pack, 'load_core_namespace', lambda k: index)
    monkeypatch.setattr(learning_content, 'get_learning_item', lambda cid: item)
    q = tasks.build(item, clip, 3)
    assert reviewed_question(q)
    from kanamemory.course_planning import review_id
    slot = review_id(TARGET, clip['ability'], 3)
    for identity in (slot, slot + ':round:' + 'd' * 32):
        stored = dict(q, id=identity, question_id=identity)
        assert reviewed_question(stored)
        assert not reviewed_question(dict(stored, audio_text='changed'))
    for identity in (slot + ':round:xyz', slot + ':round:', 'other:understanding:review:3'):
        assert not reviewed_question(dict(q, id=identity, question_id=identity))
    for key, value in dict(id='forged', answer='違います', accepted_answers=['wrong'], guided=True,
                           audio_text='changed', bridge_revision='stale', bridge_key='unknown',
                           ai_generated=True, learning_conditions={}, bridge_facet='other').items():
        assert not reviewed_question(dict(q, **{key: value}))
    index['items'][TARGET]['listening'] = [dict(clip, why='修正。')]
    assert not reviewed_question(q)
    index['items'].clear()
    assert not reviewed_question(q)


@pytest.mark.parametrize("lines,focus,lead", [
    (["駅です。", "本当ですか。ここに呼んで。"], 1, "听 B 说的话，"),
    (["まだ。", "本当？", "まだ。", "そう？急いで。"], 3, "听 B 第 2 次说的话，"),
    (["もう。", "そう？", "はい。"], 0, "听 A 第 1 次说的话，"),
    (["来た。"], 0, "听后"),
])
def test_listening_cue_targets_turn_without_changing_snapshot(lines, focus, lead):
    from kanamemory.course_listening_runtime import task_label
    question = tasks.build(item(TARGET), dict(CHOICE, lines=lines, focus=focus), 0)
    frozen = question.copy()
    assert task_label(question) == lead + "选" + tasks.INTENTS["meaning"]
    assert question == frozen


def test_listening_result_combines_course_and_sidecar_readings(monkeypatch):
    from kanamemory import answer_furigana as ruby, result_readings as readings, sentence_annotations as ann
    from kanamemory.answer_furigana import furigana_cells
    text = "先生の学校です。"
    q = {"audio_text": text, "prompt": "", "answer": "老师的学校"}
    segment = dict(start=3, end=5, surface="学校", reading="がっこう")
    expected = [("先生", "せんせい"), ("の", ""), ("学校", "がっこう"), ("です。", "")]
    monkeypatch.setattr(readings, "annotation_spans", lambda *_: [(0, 2, "せんせい")])
    monkeypatch.setattr(ruby, "explanation_line_segments", lambda *_: None)
    monkeypatch.setattr(ann, "sentence_annotation_plan",
                        lambda s: dict(status="fallback", text=s, segments=[segment]))
    assert furigana_cells(text, ruby.listening_line_spans(q, text, {})) == expected
    monkeypatch.setattr(readings, "annotation_spans", lambda *_: [(0, 2, "せんせい"), (3, 5, "こう")])
    monkeypatch.setattr(ruby, "explanation_line_segments", lambda *_: [segment])
    assert furigana_cells(text, ruby.listening_line_spans(q, text, {})) == expected
    assert q == {"audio_text": text, "prompt": "", "answer": "老师的学校"}


def test_audio_context_requires_matching_edition_and_unambiguous_stem(monkeypatch):
    from kanamemory import bridge_tasks, content_pack, result_readings as readings
    clip = dict(id="test", lines=["駅に呼んで。"], facet="meaning", holdout=False,
                background=["word:eki", "word:yobu", "word:au", "word:ai"])
    item = {"listening": [clip]}
    monkeypatch.setattr(content_pack, "load_core_namespace", lambda _: {"items": {"target": item}})
    words = {"word:eki": ("駅", "えき"), "word:yobu": ("呼ぶ", "よぶ"),
             "word:au": ("合う", "あう"), "word:ai": ("合", "ごう")}
    monkeypatch.setattr(readings, "_lesson", lambda k: dict(zip(("title", "reading"), words[k])))
    q = dict(content_id="target", bridge_key="bridge1/test", audio_text=clip["lines"][0],
             **bridge_tasks.tags(clip))
    assert readings.listening_words(q) == {"駅": "えき", "呼": "よ"}
    assert not readings.listening_words(dict(q, bridge_revision="old"))
    assert not readings.listening_words(dict(q, audio_text="別の話"))

    monkeypatch.setattr(readings, "annotation_spans", lambda *_: [])
    from kanamemory import answer_furigana, sentence_annotations
    monkeypatch.setattr(answer_furigana, "explanation_line_segments", lambda *_: None)
    monkeypatch.setattr(sentence_annotations, "sentence_annotation_plan", lambda _: {})
    assert answer_furigana.listening_line_spans(q, q["audio_text"], readings.listening_words(q)) == [
        (0, 1, "えき"), (2, 3, "よ")]
    assert not answer_furigana.listening_line_spans(q, "駅前", {"駅": "えき", "前": "まえ"})


@pytest.mark.parametrize("clip", [CHOICE, CLIP])
def test_worker_resolves_ranked_listening_slot(stores, monkeypatch, clip):
    from kanamemory.course_candidates import Candidates, _rank_inputs
    from kanamemory.course_line.queue import CourseQueueService, QueuePass
    store, learning = stores
    lesson = item(TARGET, abilities=['understanding'])
    learning.enroll(lesson, now=START)
    ready(learning, TARGET)
    extension = dict(profiles=[], listening=[clip])
    monkeypatch.setattr(tasks, 'for_pass', lambda *args: (extension, True))
    kinds = ['grammar_meaning', 'grammar_audio_meaning']
    batch = Candidates()
    render = _rank_inputs(learning, kinds, learning.exposure_tables(), batch)
    service = CourseQueueService(store, learning)
    facts = QueuePass(store.queries)
    service.queue_questions(learning.get_item(TARGET), facts=facts,
                            plans_fn=lambda it, f: service.question_plans(it, enabled_kinds=kinds, facts=f))
    proposal, = batch.rows
    batch.lessons[TARGET].set_result({row[0]: row for row in render(facts.questions)})
    row = batch.result(proposal)
    assert row and row[2] == 'grammar_audio_meaning'
    learning.append_prepared_rows([row])
    q = learning.current(kinds, now=START + timedelta(days=1))['question']
    assert q['id'] == proposal and q['bridge_key'] == 'bridge1/' + clip['id']
