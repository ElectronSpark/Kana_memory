"""Alignment regressions use small local templates and no installed library."""
from collections import Counter

import pytest

import check_question_alignment as audit
from check_question_alignment import editorial_flags, grade_errors
from kanamemory import material_review
from kanamemory.answer_policy.overlay import effective
from kanamemory.learning_questions import grade_learning_answer
from validate_learning_curriculum import can_compose, public_audio_matches


def test_public_audio_cannot_add_unquoted_answers():
    prompt = "第二天早上，在车站问候「おはよう」。"
    assert public_audio_matches(prompt, "おはよう")
    assert not public_audio_matches(prompt, "おはようございます")
    assert not public_audio_matches(prompt, prompt)
    assert not public_audio_matches("あした（　）行く。", "あしたに行く。")
    assert public_audio_matches("あした行く。", "あした行く。")


@pytest.fixture(autouse=True)
def synthetic_review(monkeypatch):
    """The synthetic questions have no editorial corrections or installed content pack."""
    data = {"format": "kanamemory-material-review", "version": 1, "questions": []}
    monkeypatch.setattr(material_review, "review_data", lambda: data)


def reading():
    return dict(kind='vocab_reading', input_mode='text', prompt='明日', answer='あした',
                accepted_answers=['あした', 'あす'], feedback='明天', strict=True)


@pytest.mark.parametrize('kind,family,prompt,answer,issue', [
    ('vocab_recall', 'expression_recall', '七（也读 しち）', '七', 'copyable_word'),
    ('vocab_usage', 'vocab_usage', 'A：こんにちは。\nB：（　）。', 'こんにちは', 'echoed_recall'),
    ('grammar_cloze', 'polite_ending_completion', 'A：行きますか。\nB：はい、行き（　）。', 'ます', 'echoed_recall'),
])
def test_copyable_responses_are_reviewed_only_for_independent_recall(kind, family, prompt, answer, issue):
    q = dict(kind=kind, input_mode='text', prompt=prompt, answer=answer,
             practice=dict(task_family=family, scaffold='retrieval'))
    assert list(editorial_flags(q, [answer], [], '')) == [issue]
    q['practice']['scaffold'] = 'cued'
    assert not list(editorial_flags(q, [answer], [], ''))


def test_kana_for_a_shared_written_form_and_attached_separators_are_safe():
    q = dict(kind='vocab_meaning', input_mode='choice', answer='日本', choices=['日本', '中国'],
             practice=dict(target_spans=[dict(quote='日本')]))
    assert list(editorial_flags(q, [], [], '')) == ['identical_written_gloss']
    q['practice']['target_spans'] = [dict(quote='にほん')]
    assert not list(editorial_flags(q, [], [], ''))
    q = dict(kind='grammar_reorder', input_mode='reorder', choices=['なる', '　', 'する'],
             practice=dict(task_family='verb_group_order'))
    assert list(editorial_flags(q, [], [], '')) == ['separator_as_verb']
    q['choices'] = ['なる　', 'する']
    assert not list(editorial_flags(q, [], [], ''))


def test_only_bound_readings_are_scorable():
    q = reading()
    old = effective(q)
    allowed = effective(q, {'accepted': ['あす']})
    assert grade_learning_answer(q, 'あす', policy=old)['unresolved_reason'] == 'alternative_reading'
    assert grade_learning_answer(q, 'あす', policy=allowed)['correct'] is True
    assert list(grade_errors(q, old, can_compose, Counter())) == [('alternative_rejected', 'あす')]
    assert not list(grade_errors(q, allowed, can_compose, Counter()))
    visible = dict(q, prompt='あした')
    assert grade_learning_answer(visible, 'あす', policy=allowed)['unresolved_reason'] == 'visible_reading'
    assert grade_learning_answer(q, 'あす', policy=old)['correct'] is None


def test_policy_may_add_one_reading_without_opening_all_alternatives():
    q = dict(reading(), accepted_answers=['あした'], alternative_answers=['あす', 'みょうにち'])
    allowed = effective(q, {'accepted': ['あす']})
    assert grade_learning_answer(q, 'あす', policy=allowed)['correct'] is True
    assert grade_learning_answer(q, 'みょうにち', policy=allowed)['correct'] is None


@pytest.mark.parametrize('key,task,values,flag', [
    ('歩き', '用假名补全', ['歩き', 'あるき'], 'kana_required'),
    ('きます', '礼貌非过去', ['きます', 'きました'], 'tense_conflict'),
    ('ませんでした', '礼貌过去否定', ['ませんでした', 'ていません'], 'tense_conflict'),
    ('しながら', '用假名补全', ['しながら', 'する'], 'unfinished_predicate'),
])
def test_form_constraints(key, task, values, flag):
    q = dict(kind='vocab_usage', input_mode='text', prompt='勉強を（　）。',
             answer=key, task=task, feedback='勉強をする。')
    assert flag in editorial_flags(q, values, [], '')


def test_model_sentence_must_retain_fixed_context():
    q = dict(kind='vocab_usage', input_mode='text', prompt='私は日本語を（　）聞きます。',
             answer='すこし', feedback='少し遠い店ですが、お客さんは多いです。')
    assert list(editorial_flags(q, [], [], '')) == ['different_example']
    for line in ['私は日本語を少し聞きます。', '「少し」修饰动词。']:
        assert not list(editorial_flags(dict(q, feedback=line), [], [], ''))


def test_removed_options_and_situation_do_not_match():
    q = dict(kind='vocab_meaning', input_mode='choice', task='标记部分在这里是什么意思？',
             prompt='いただきます。', answer='朋友要开始吃了', choices=['朋友要开始吃了', '已经吃完'],
             feedback='不是「明天」或「昨天」。')
    assert set(editorial_flags(q, [], [['明天', '昨天']], '')) == {
        'retired_options_in_feedback', 'situation_as_definition'}
    assert not list(editorial_flags(dict(q, task='接下来会发生什么？'), [], [], ''))


def test_other_counter_readings_need_context():
    q = dict(kind='vocab_reading_choice', input_mode='choice', prompt='分',
             answer='ふん', choices=['ふん', 'ぷん', 'ぶん'])
    assert list(editorial_flags(q, [], [], '选读音')) == ['missing_counter_context']
    assert not list(editorial_flags(q, [], [], '选五分里的读音'))


def test_distractor_in_solution_and_impossible_reorder():
    q = dict(kind='grammar_cloze', input_mode='choice', prompt='これ（　）本です。',
             choices=['は', 'の'], answer='は', feedback='これの本です。')
    assert list(editorial_flags(q, [], [], '')) == ['feedback_completes_distractor']
    q.update(input_mode='reorder', choices=['は', '本'], answer='これは本です。')
    assert ('blocks_cannot_form_answer', q['answer']) in grade_errors(q, effective(q), can_compose, Counter())


def test_dialogue_checks_more_than_the_first_line():
    q = dict(kind='vocab_usage', input_mode='text', prompt='A：何ですか。\nB：日本語の（　）です。',
             answer='ほん', feedback='A：何ですか。\nB：日本語の本です。\n这是一本日语书。')
    assert not list(editorial_flags(q, ['ほん'], [], ''))


def test_scan_compares_visible_tasks_and_respects_retirements(monkeypatch):
    items = [dict(id=k, reading='きる', abilities=['meaning']) for k in ['one', 'two']]
    items.append(dict(id='removed', abilities=[]))
    choices = ['剪', '穿']
    table = {'vocab_meaning': [dict(prompt='きる', answer='旧题'), dict(prompt='きる')]}
    monkeypatch.setattr(audit, 'learning_items', lambda: items)
    monkeypatch.setattr(audit.questions, 'practice_templates', lambda item: table if item['abilities'] else {})
    monkeypatch.setattr(audit.questions, 'retired_practice_variants',
                        lambda item, t: [('vocab_meaning', 0)] if t else [])
    monkeypatch.setattr(audit.questions, 'question_kinds', lambda item, templates: list(templates))
    monkeypatch.setattr(audit, 'policy_for', effective)
    monkeypatch.setattr(audit, 'question_presentation', lambda q: {'target_spans': []})
    monkeypatch.setattr(audit, 'instruction_view', lambda q: (q['task'], 'ui', '', False))

    def build(item, kind, variant, templates):
        assert variant == 1
        return dict(kind=kind, task=item.get('cue', '选义'), input_mode='choice', prompt='きる',
                    choices=choices, answer=choices[item['id'] == 'two'], feedback='例句。')

    monkeypatch.setattr(audit.questions, 'build_learning_question', build)
    report = audit.inspect_alignment(can_compose)
    assert report['passed'] and report['inactive'] == ['removed']
    assert report['questions_checked'] == 2
    assert [r['code'] for r in report['review']] == ['ambiguous_sound'] * 2
    items[0]['cue'] = '紙をきる'
    items[1]['cue'] = '服をきる'
    assert not audit.inspect_alignment(can_compose)['review']


def test_multi_gap_checks_entire_combination_not_primary_alone(monkeypatch):
    q = dict(input_mode='multi_cloze', answer=audit.multi_cloze.encode_answer(['は', 'です']),
             multi_cloze=dict(slots=[dict(choices=['は', 'を']), dict(choices=['です', 'で'])],
                              accepted_combinations=[['は', 'です']]))
    monkeypatch.setattr(audit.questions, 'grade_learning_answer',
                        lambda q, value, **kw: dict(correct=True, overall_correct=value == q['answer']))
    stats = Counter()
    assert not list(grade_errors(q, None, can_compose, stats))
    assert stats['combinations'] == 4
    monkeypatch.setattr(audit.questions, 'grade_learning_answer',
                        lambda q, value, **kw: dict(correct=True, overall_correct=True))
    assert len(list(grade_errors(q, None, can_compose, Counter()))) == 3
