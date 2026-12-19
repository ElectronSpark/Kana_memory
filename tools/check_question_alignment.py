"""Check active questions after composition and grading policy resolution.

Run validate_learning_curriculum.py --check-alignment with the packaged
curriculum (and optionally an isolated installed extension). Errors are
contract failures. Review items are linguistic heuristics, not proof of error.
"""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from itertools import product
from math import prod
import re

from kanamemory import content_pack, learning_questions as questions, multi_cloze
from kanamemory.answer_policy.source import policy_for
from kanamemory.learning_content import learning_items
from kanamemory.question_instruction_ui import instruction_view
from kanamemory.question_presentation import question_presentation


def _compact(text):
    return re.sub(r'[、。！・？!?：:，\s「」…（）]', '', text)


def editorial_flags(q, accepted, retired, cue):
    """Review what is on screen, distinguishing independent recall from a model."""
    p, a, t, f = (q.get(k) or '' for k in ('prompt', 'answer', 'task', 'feedback'))
    practice = q.get('practice') or {}
    if (q['input_mode'] == 'reorder' and practice.get('task_family') == 'verb_group_order'
            and any(block.isspace() for block in q['choices'])):
        yield 'separator_as_verb'
    if q['input_mode'] == 'choice':
        if q['kind'] == 'vocab_meaning' and any(
                span.get('quote') == a.partition('（')[0] and re.fullmatch('[一-龥]+', span['quote'])
                for span in practice.get('target_spans', ())):
            yield 'identical_written_gloss'
        quotes = set(re.findall('[「“]([^」”]+)[」”]', f))
        removed = quotes.difference(q['choices'])
        if any(len(removed.intersection(old)) >= 2 for old in retired):
            yield 'retired_options_in_feedback'
        if (q['kind'] == 'vocab_meaning' and '标记部分在这里是什么意思' in t
                and re.search('点头|向.+道歉|在道谢|朋友要|对方听不|不能，它只回应', a)):
            yield 'situation_as_definition'
        if (q['kind'] == 'vocab_reading_choice' and p == '分' and cue == '选读音'
                and len(set(q['choices']).intersection(('ふん', 'ぷん', 'ぶん'))) > 1):
            yield 'missing_counter_context'
        if p.count('（　）') == 1 and _compact(p.replace('（　）', a)) not in _compact(f):
            if any(_compact(p.replace('（　）', x)) in _compact(f) for x in q['choices'] if x != a):
                yield 'feedback_completes_distractor'
    if q['input_mode'] != 'text':
        return
    if practice.get('scaffold') == 'retrieval':
        if (q['kind'] == 'vocab_recall' and practice.get('task_family') == 'expression_recall'
                and any(x and x == p.split('（')[0].partition('\n')[0] for x in accepted)):
            yield 'copyable_word'
        if (p.count('（　）') == 1 and a and a in p
                and (practice.get('task_family') == 'polite_ending_completion'
                     or (q['kind'] == 'vocab_usage' and len(a) >= 3 and '\n' in p))):
            yield 'echoed_recall'
    if re.search('用[平片]?假名', t) and '汉字' not in t and re.search('[一-龥]', a):
        yield 'kana_required'
    if any((re.search(r'非过去|ます形|([做去来吃喝看听])不\1', t) and x.endswith('ました') and not a.endswith('ました'))
           or ('过去否定' in t and x.endswith('ていません')) for x in accepted):
        yield 'tense_conflict'
    if p.count('（　）') != 1:
        return
    left, right = map(_compact, p.split('（　）'))
    first = f.partition('\n')[0]
    if p.endswith('（　）。') and a.endswith('ながら') and any(
            p.replace('（　）', x) in f for x in accepted if x != a):
        yield 'unfinished_predicate'
    # An explanation may just state a rule. Compare fixed text only when
    # the first line looks like an actual Japanese model sentence.
    if (q['kind'] == 'vocab_usage' and len(left + right) >= 5 and first.endswith('。')
            and not (left in _compact(f) and right in _compact(f))
            and not re.search('[「」]', first) and re.search('[ぁ-ん]', first)):
        matches = SequenceMatcher(None, left + right, _compact(f), autojunk=False)
        if sum(m.size for m in matches.get_matching_blocks()) < .65 * len(left + right):
            yield 'different_example'


def grade_errors(q, policy, compose, stats):
    def correct(value):
        stats['grades'] += 1
        return questions.grade_learning_answer(q, value, policy=policy)['correct'] is True

    a, mode, choices = q['answer'], q['input_mode'], q.get('choices', ())
    if not a or not correct(a):
        yield 'reference_rejected', a
    if mode == 'choice':
        if a not in choices or len(set(choices)) != len(choices) or len(choices) < 2:
            yield 'invalid_options', a
        for x in choices:
            if x != a and correct(x):
                yield 'distractor_accepted', x
    elif mode == 'reorder':
        if not compose(a, choices):
            yield 'blocks_cannot_form_answer', a
    elif mode == 'text':
        for x in dict.fromkeys([*q.get('accepted_answers', ()), *policy.accepted]):
            if x != a and not correct(x):
                yield 'alternative_rejected', x
        for x in policy.known_wrong:
            if correct(x):
                yield 'known_wrong_accepted', x
    elif mode == 'multi_cloze':
        spec = q['multi_cloze']
        pools = [slot['choices'] for slot in spec['slots']]
        allowed = {tuple(values) for values in spec['accepted_combinations']}
        if prod(map(len, pools)) > 100000:
            yield 'combination_limit', len(pools)
            return
        for values in product(*pools):
            stats['combinations'] += 1
            stats['grades'] += 1
            result = questions.grade_learning_answer(q, multi_cloze.encode_answer(list(values)))
            # The primary skill can pass while a background slot is wrong.
            if (result['overall_correct'] is True) != (values in allowed):
                yield 'combination_mismatch', values


def inspect_alignment(compose):
    errors, review, inactive = [], [], []
    kinds, stats = Counter(), Counter()
    stems = defaultdict(list)
    with content_pack.shard_reads():
        items = learning_items()
        for item in items:
            table = questions.practice_templates(item)
            retired = questions.retired_practice_variants(item, table)
            old = defaultdict(list)
            for k, v in retired:
                raw = table[k][v]
                old[k, raw['prompt'], raw['answer']].append(raw.get('choices') or ())
            count = 0
            for k in questions.question_kinds(item, templates=table):
                for v in range(len((table or {}).get(k, ())) or 2):
                    if (k, v) in retired:
                        continue
                    ref = dict(content_id=item['id'], kind=k, variant=v)
                    count += 1
                    kinds[k] += 1
                    try:
                        q = questions.build_learning_question(item, k, variant=v, templates=table)
                        cue, _, hint, _ = instruction_view(q)
                        p, a = q['prompt'], q['answer']
                        if not (p.strip() or q.get('audio_text')):
                            errors.append(dict(ref, code='missing_prompt'))
                        if not q.get('feedback', '').strip():
                            errors.append(dict(ref, code='missing_feedback'))
                        for span in question_presentation(q)['target_spans']:
                            if p[span['start']:span['end']] != span['quote']:
                                errors.append(dict(ref, code='wrong_target'))
                        policy = policy_for(q)
                        for code, value in grade_errors(q, policy, compose, stats):
                            errors.append(dict(ref, code=code, value=value))
                        for code in editorial_flags(q, policy.accepted if policy else (),
                                                    old.get((k, p, a), ()), cue):
                            review.append(dict(ref, code=code, prompt=p, answer=a))
                        if k == 'vocab_meaning' and q['input_mode'] == 'choice' and p == item.get('reading'):
                            stems[p, cue, hint].append((ref, a, q['choices']))
                    except Exception as exc:
                        errors.append(dict(ref, code='exception', detail=str(exc)))
            if not count:
                # _listed_kinds treats an explicitly empty ability list as
                # historical only, even if old templates remain on disk.
                if item.get('abilities') in ([], ()):
                    inactive.append(item['id'])
                else:
                    errors.append(dict(content_id=item['id'], code='empty_course'))
    for (p, cue, hint), rows in stems.items():
        for ref, a, choices in rows:
            if any(b != a and b in choices and r['content_id'] != ref['content_id'] for r, b, _ in rows):
                review.append(dict(ref, code='ambiguous_sound', prompt=p, answer=a))
    if not kinds:
        errors.append(dict(code='empty_library'))
    return dict(passed=not errors, content_count=len(items), questions_checked=sum(kinds.values()),
                inactive=inactive, question_kinds=dict(kinds), counts=dict(stats), failures=errors, review=review)
