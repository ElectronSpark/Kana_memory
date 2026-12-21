"""G3: a copula gap's cue carries its answer's form category, never its text."""
from copy import deepcopy

import pytest

from kanamemory.question_kinds.grammar_cloze import COPULA_FORMS, copula_form_cue
from kanamemory.question_instruction_ui import control_help, instruction_view
from kanamemory.question_presentation import (prominent_instruction, question_presentation, response_instruction,
                                              typed_gap_instruction, typed_gap_parts)


def test_what_subject_in_a_location_keeps_the_location_outside_the_editor():
    prompt = "A：店の前に何がありますか。\nB：店の前に（　）あります。\n（原句：野菜は店の前にあります。）"
    start = prompt.index("（　）")
    q = dict(kind="grammar_transform", input_mode="text", prompt=prompt,
             task="根据 A 的提问「何が…」，把原句中的「野菜は」改写后填入（　）（只填改后的主语＋助词）。",
             practice=dict(schema_version=1, reviewed=True, task_family="form_transformation",
                           scaffold="retrieval", target_spans=[dict(start=start, end=start+3, quote="（　）")]))
    assert typed_gap_parts(q) == prompt.partition("（　）")
    assert "主语和助词" in instruction_view(q)[0]
    for invalid in (prompt.replace("B：店", "B：駅"), prompt.replace("野菜は", "花は"),
                    prompt.replace("あります。", "ありません。", 1), prompt + "（　）"):
        assert typed_gap_parts(dict(q, prompt=invalid)) is None
    assert typed_gap_parts(dict(q, task="请重写完整对话。")) is None


@pytest.mark.parametrize(("word", "reading"), [("七", "しち"), ("九", "く")])
def test_a_reading_prompt_hides_the_alternate_reading(word, reading):
    q = dict(kind="vocab_reading", input_mode="text", prompt=word,
             task=f"本课义项：{word}（也读 {reading}）。写出本课所学的假名读法。")
    cue = instruction_view(q)[0]
    assert "读音" in cue and word in cue and reading not in cue


@pytest.mark.parametrize(("scope", "example"), [
    ("只写地点和助词", "再接上助词"), ("只写动词到句尾", "从改后的动词"),
    ("写出整个名词短语", "中心名词"), ("只写句末动词", "整个动词"),
])
def test_short_rewrite_help_does_not_consult_the_expected_answer(scope, example):
    q = dict(kind="grammar_transform", input_mode="text", task=f"改成过去式，{scope}。",
             prompt="駅へ行きます。", answer="secret")
    cue = instruction_view(q)[0]
    tip = control_help(q, cue)
    assert example in tip and "secret" not in tip
    assert tip == control_help(dict(q, answer="x"), cue)
    for change in (dict(requires_audio=True), dict(prompt_visible=False), dict(guided=True)):
        assert not control_help(dict(q, **change), cue)


def test_address_note_is_not_part_of_the_rewritten_sentence():
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.question_presentation import sentence_addressee

    meta = dict(schema_version=1, reviewed=True, task_family="form_transformation", scaffold="retrieval")
    q = dict(kind="grammar_transform", input_mode="text", practice=meta, prompt="（弟に）音が大きいです。",
             task="改成提醒弟弟的说法：在句末加上终助词，写出整句。", answer="secret")
    cue = instruction_view(q)[0]
    assert "终助词" in cue and "不用写" in cue and "secret" not in cue
    assert "不含开头括号" in _field_scope(q)
    assert cue == instruction_view(dict(q, answer="x"))[0]
    for change in (dict(requires_audio=True), dict(prompt="（　）音が大きいです。"),
                   dict(prompt="（弟に）音（おと）が大きいです。"), dict(practice=dict(meta, reviewed=False)),
                   dict(prompt_visible=False), dict(task="把括号里的内容也写上，写出整句。")):
        assert not sentence_addressee(dict(q, **change))


def test_quoted_local_rewrite_needs_one_exact_source_and_explicit_scope():
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.question_presentation import local_transform_cue

    q = dict(kind="grammar_transform", input_mode="text", prompt="私は学生だ。", answer="です",
             task="改为礼貌体，只写改后的「だ」部分。")
    assert instruction_view(q)[0] == "只写改后的部分 · 「だ」改为礼貌体"
    assert _field_scope(q) == "只写改后的部分"
    assert local_transform_cue(q) == local_transform_cue(dict(q, answer="秘密"))
    for change in (dict(prompt="私だ。学生だ。"), dict(prompt="私です。"), dict(prompt_visible=False),
                   dict(task="写整句，或只写改后的「だ」部分。"), dict(prompt="（　）だ。")):
        assert not local_transform_cue(dict(q, **change))


@pytest.mark.parametrize(("task", "cue", "field"), [
    ("「待ちます」换「行きます」，写整句并调助词。", "整句 · 「待ちます」换「行きます」（注意调整助词）", "输入修改后的整句"),
    ("改为礼貌过去肯定句，写出改后的完整日语句子。", "整句 · 改为礼貌过去肯定句", "输入修改后的整句"),
    ("改为礼貌体，请用平假名写出改后的动词以确认读音。", "只写动词 · 平假名 · 改为礼貌体", "只写动词 · 平假名"),
])
def test_preserve_explicit_script_and_particle_rules(task, cue, field):
    from kanamemory.answer_input_ui import _field_scope

    q = dict(kind="grammar_transform", input_mode="text", prompt="駅で待ちます。", task=task)
    assert instruction_view(q)[0] == cue and _field_scope(q) == field
    assert control_help(q, cue)
    assert _field_scope(dict(q, task="只写动词，或，写整句。")) is None
    assert _field_scope(dict(q, requires_audio=True)) is None


def test_single_dialogue_gap_keeps_both_turns_and_public_situation_without_giving_the_answer():
    from kanamemory.course_line.gap_feedback import cloze_recheck

    prompt = "A：どなたですか。\nB：私の友達（　）。"
    start = prompt.index("（")
    meta = dict(schema_version=1, reviewed=True, task_family="dialogue_response", scaffold="recognition",
                context_id="friend", background_ids=[], target_spans=[dict(start=start, end=start + 3, quote="（　）")])
    scene = "场景：向老师介绍朋友。"
    task = "选出填入（　）最合适的一项。\n" + scene
    q = dict(kind="grammar_cloze", family="grammar", input_mode="choice", strict=True,
             prompt=prompt, choices=["です", "でした", "ます"], answer="です", task=task, practice=meta)
    miss = dict(correct=False, outcome="incorrect", answered_text="ます")
    cue = instruction_view(q)[0]
    assert cue == "选填空" and "直接提交" in control_help(q, cue)
    assert instruction_view(q)[2:] == (scene, False)
    assert instruction_view(dict(q, answer="ます"))[0] == cue
    past = dict(q, answer="でした")
    assert instruction_view(past) == ("选填空 · 过去", "ui", scene, False)
    assert "过去" in cloze_recheck(past, miss).title
    check = cloze_recheck(q, miss)
    assert check.sentence == prompt and scene in check.title
    assert check.solution == "A：どなたですか。\nB：私の友達【です】。"
    for change in (dict(prompt_visible=False), dict(task=task + "\n还有其他限制"),
                   dict(task=task + "「です」"), dict(practice=dict(meta, reviewed=False)),
                   dict(prompt=prompt.replace("A：", "甲：")), dict(input_mode="multi_cloze")):
        assert not cloze_recheck(dict(q, **change), miss)
    other = dict(q, task="补全句子：是我的朋友。")
    assert cloze_recheck(other, miss).context_hint == "是我的朋友。"


def test_reviewed_choice_gap_shows_only_the_action_then_reconstructs_one_exact_span():
    from kanamemory.course_line.gap_feedback import cloze_recheck

    meta = dict(schema_version=1, reviewed=True, task_family="contextual_completion", scaffold="recognition",
                context_id="gap", background_ids=[], target_spans=[dict(start=4, end=7, quote="（　）")])
    q = dict(kind="grammar_cloze", family="grammar", input_mode="choice", strict=True,
             prompt="学生です（　）。", choices=["か", "を", "の"], answer="か",
             task="按给定意思补全句子：是学生吗？", practice=meta)
    miss = dict(correct=False, outcome="incorrect", answered_text="を")
    before = deepcopy(q)
    cue = instruction_view(q)[0]
    assert cue == "选填空"
    help_text = control_help(q, cue)
    assert "直接提交" in help_text and "学生" not in help_text and "か" not in help_text
    assert help_text == control_help(dict(q, answer="の"), cue)
    check = cloze_recheck(q, miss)
    assert check.sentence == q["prompt"] and check.solution == "学生です【か】。"
    assert check.context_hint == "是学生吗？" and set(check.options) == {"か", "を"}
    assert q == before
    for change in (dict(prompt_visible=False), dict(audio_text="学生ですか。"), dict(prompt="（　）（　）"),
                   dict(practice=dict(meta, target_spans=[])), dict(practice=dict(meta, reviewed=False)),
                   dict(practice=dict(meta, task_family="unknown")), dict(task="说明区别。")):
        other = dict(q, **change)
        assert not control_help(other, cue)
        assert not cloze_recheck(other, miss)
    for change in (dict(assisted=True), dict(answered_text="か"), dict(answered_text="へ"),
                   dict(revealed=True), dict(presentation={"translation_opened": True})):
        assert not cloze_recheck(q, dict(miss, **change))


@pytest.mark.parametrize("family,suffix,cue,focus", [
    ("low_vocab_grammar_meaning", "是什么意思？", "选义", "含义"),
    ("low_vocab_grammar_meaning", "的作用是什么？", "选作用", "作用"),
    ("grammar_in_context", "表达什么关系？", "选关系", "关系"),
    ("grammar_in_context", "表示什么关系？", "选关系", "关系"),
    ("grammar_in_context", "对应本课的什么意思？", "选义", "含义"),
    ("low_vocab_grammar_meaning", "表达什么语气？", "选语气", "语气"),
    ("grammar_meaning_choice", "表示什么？", "选义", "含义"),
    ("grammar_in_context", "在这里表达什么？", "选义", "含义"),
    ("grammar_meaning_choice", "表达什么意思？", "选义", "含义"),
    ("grammar_in_context", "起什么作用？", "选作用", "作用"),
])
def test_marked_grammar_cue_matches_the_original_question_and_local_review(family, suffix, cue, focus):
    from kanamemory.course_line.gap_feedback import grammar_recheck
    from kanamemory.question_presentation import response_operation

    meta = dict(schema_version=1, reviewed=True, task_family=family, context_id="cause", scaffold="recognition",
                background_ids=[], target_spans=[dict(start=3, end=5, quote="から")])
    task = "句中「から」" + suffix
    question = dict(kind="grammar_meaning", family="grammar", input_mode="choice", strict=True,
                    task=task, prompt="雨ですから、休みます。", practice=meta,
                    choices=["说明理由", "表示起点", "限定时间"], answer="说明理由")
    saved = deepcopy(question)
    miss = dict(correct=False, outcome="incorrect", answered_text="表示起点")
    assert instruction_view(question)[0] == cue
    assert prominent_instruction(cue)
    assert response_operation(question) == "choose_meaning"
    assert instruction_view(dict(question, answer="限定时间"))[0] == cue
    check = grammar_recheck(question, miss)
    assert check.focus == focus and check.sentence == "雨です【から】、休みます。"
    assert set(check.options) == {"说明理由", "表示起点"}
    for change in (dict(task="句中「から」表达怎样的语气？"), dict(task=task + "请选择最委婉的一项。"),
                   dict(task="句中「です」" + suffix), dict(practice=dict(meta, reviewed=False)),
                   dict(practice=dict(meta, target_spans=[dict(start=0, end=1, quote="雨")]))):
        changed = dict(question, **change)
        assert instruction_view(changed)[0] != cue
        assert not grammar_recheck(changed, miss)
    assert not grammar_recheck(dict(question, prompt_visible=False), miss)
    assert not grammar_recheck(question, dict(miss, assisted=True))
    assert question == saved


@pytest.mark.parametrize("task,cue,focus", [
    ("B 的「います」在这里表达什么？", "选义", "含义"),
    ("B 的「います」是什么意思？", "选义", "含义"),
    ("B 的「います」在这里是什么意思？", "选义", "含义"),
    ("句中 B 说的「います」对应本课的什么意思？", "选义", "含义"),
    ("句中B的「います」在这句话里表达什么？", "选义", "含义"),
    ("B说的「います」是什么意思？", "选义", "含义"),
    ("句中 B 的「います」对应本课的什么作用？", "选作用", "作用"),
])
def test_grammar_reply_requires_the_marked_occurrence_in_the_named_speakers_turn(task, cue, focus):
    from kanamemory.course_line.gap_feedback import grammar_recheck, grammar_record_recall
    from kanamemory.question_presentation import grammar_context_focus

    prompt = "A：誰がいますか。\nB：先生がいます。"
    def annotated(sentence, at):
        span = dict(start=at, end=at + 3, quote="います")
        meta = dict(schema_version=1, reviewed=True, task_family="grammar_in_context", context_id="who",
                    scaffold="recognition", background_ids=[], target_spans=[span])
        return dict(kind="grammar_meaning", family="grammar", input_mode="choice", strict=True, practice=meta,
                    prompt=sentence, task=task, choices=["人或动物存在", "物品存在", "动作完成"], answer="人或动物存在")
    q = annotated(prompt, prompt.rindex("います"))
    before = deepcopy(q)
    assert instruction_view(q)[0] == cue + " · 看 B 的话"
    tip = control_help(q, instruction_view(q)[0])
    assert "B 怎样回应" in tip and "います" not in tip
    assert not control_help(dict(q, prompt_visible=False), instruction_view(q)[0])
    neutral = dict(q, task="「います」在这里是什么意思？")
    assert instruction_view(neutral)[0] == "选义"
    assert not grammar_context_focus(dict(neutral, task="朋友在问路。" + neutral["task"]), question_presentation(neutral))
    assert instruction_view(dict(q, prompt=prompt + "10:30です。"))[0] == cue + " · 看 B 的话"
    assert instruction_view(dict(q, answer="动作完成"))[0] == cue + " · 看 B 的话"
    wrong = dict(correct=False, outcome="incorrect", answered_text="动作完成")
    right = dict(correct=True, outcome="correct", assisted=True, answered_text=q["answer"])
    for check in (grammar_recheck(q, wrong), grammar_record_recall(q, right)):
        assert check.sentence == "A：誰がいますか。\nB：先生が【います】。"
        assert check.title == "选标记处的" + focus
    for other in (annotated(prompt, prompt.index("います")), dict(q, prompt=prompt.replace("B：", "C：")),
                  dict(q, prompt=prompt + "A：はい。"), dict(q, prompt=prompt + "C:はい。"),
                  dict(q, prompt=prompt.replace("誰が", "B：")), dict(q, prompt=prompt.replace("誰がいますか。", " " * 7)),
                  dict(q, prompt=prompt + "\nA：はい。"), dict(q, task=task.replace("います", "あります")),
                  dict(q, task="先比较两个人。" + task), dict(q, requires_audio=True)):
        assert not grammar_context_focus(other, question_presentation(other))
        assert not grammar_recheck(other, wrong)
        assert not grammar_record_recall(other, right)
        assert "看 B 的话" not in instruction_view(other)[0]
    assert q == before


@pytest.mark.parametrize("suffix,cue,focus", [("在这句话里表达什么？", "选义", "含义"),
                                             ("对应本课的什么作用？", "选作用", "作用")])
def test_paired_grammar_scope_requires_both_exact_targets_and_their_original_order(suffix, cue, focus):
    from kanamemory.course_line.gap_feedback import grammar_recheck
    from kanamemory.browse_bank.progress import _meaning_target

    spans = [dict(start=2, end=4, quote="から"), dict(start=6, end=8, quote="まで")]
    meta = dict(schema_version=1, reviewed=True, task_family="grammar_in_context", context_id="range",
                scaffold="recognition", background_ids=[], target_spans=spans)
    q = dict(kind="grammar_meaning", family="grammar", input_mode="choice", strict=True, practice=meta,
             prompt="九時から五時まで働きます。", task="句中「から／まで」" + suffix,
             answer="起止范围", choices=["起止范围", "说明理由", "并列两件事"])
    result = dict(correct=False, outcome="incorrect", answered_text="说明理由")
    assert instruction_view(q)[0] == cue + " · 两处合看"
    tip = control_help(q, instruction_view(q)[0])
    assert "只选一项" in tip and not any(text in tip for text in ("から", "まで", q["answer"]))
    assert not control_help(dict(q, task="请逐项作答。"), instruction_view(q)[0])
    check = grammar_recheck(q, result)
    assert check.title == "选两处合起来的" + focus
    assert check.sentence == "九時【から】五時【まで】働きます。"
    assert check.solution == "から／まで · 起止范围"
    assert _meaning_target(q) is not None
    for patch in (dict(task="句中「から」" + suffix), dict(task="句中「まで／から」" + suffix),
                  dict(practice=dict(meta, target_spans=spans[::-1])),
                  dict(practice=dict(meta, target_spans=[spans[0], dict(spans[1], start=5)])),
                  dict(practice=dict(meta, target_spans=[spans[0], spans[0]]))):
        other = dict(q, **patch)
        assert not grammar_recheck(other, result)
        assert _meaning_target(other) is None
        assert "两处合看" not in instruction_view(other)[0]


@pytest.mark.parametrize("positive,negative,expected", [
    ("得体", "不妥", "这个场景下这样表达恰当吗？"),
    ("用对了", "用错了", "这种说法对不对？"),
    ("对", "不对", "这种说法对不对？"),
])
def test_usage_judgment_keeps_a_queued_task_aligned_with_its_choices_without_using_the_key(positive, negative, expected):
    from kanamemory.question_presentation import response_operation, usage_judgment_cue
    choices = [f"{positive}，和朋友交谈", f"{negative}，需要正式称呼", f"{negative}，不符合语境"]
    meta = dict(schema_version=1, reviewed=True, scaffold="recognition", task_family="usage_judgment",
                target_spans=[dict(start=0, end=4, quote="お願いだ")])
    q = dict(kind="grammar_meaning", input_mode="choice", prompt="お願いだ。", practice=meta,
             choices=choices, task="这句话中，本课的表达起什么作用？")
    before = deepcopy(q)
    for task in (q["task"], expected):
        for answer in choices:
            shown = dict(q, answer=answer, task=task)
            assert instruction_view(shown) == (expected, "ui", "", False)
            assert response_operation(shown) == "judge_usage"
            tip = control_help(shown, expected)
            assert "逗号后的理由" in tip and all(option not in tip for option in choices)
            assert not control_help(dict(shown, audio_only=True), expected)
    assert q == before
    for change in (dict(task="另选一个意思。"), dict(audio_text="お願いだ"), dict(prompt_visible=False),
                   dict(requires_audio=True), dict(audio_only=True), dict(kind="grammar_audio_meaning"),
                   dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, task_family="grammar_in_context")),
                   dict(choices=choices[1:]), dict(choices=[choices[0], negative]), dict(choices=[{}, "对"]),
                   dict(choices=choices + [choices[0]]), dict(choices=choices + ["不确定，缺少依据"])):
        assert not usage_judgment_cue(dict(q, **change))


@pytest.mark.parametrize("prompt,word,task,expected", [
    ("「行くよ。」と「行くぞ。」", "ぞ", "这句话中，本课的表达起什么作用？", "这两句在语气或用法上有什么区别？"),
    ("店员问「お箸は？」，怎么回？", "お箸は？", "这句话中，本课的表达起什么作用？", "选出符合题意的说法。"),
    ("「風・車」と「学・広」", "学・広", "句中「学・広」在这句话里表达什么？", "其中「学・広」在日语汉字字形上有什么特点？"),
])
def test_nuance_instruction_aligns_the_comparison_on_saved_and_current_tasks(prompt, word, task, expected):
    from kanamemory.question_presentation import nuance_instruction
    start = prompt.index(word)
    span = dict(start=start, end=start + len(word), quote=word)
    meta = dict(schema_version=1, reviewed=True, scaffold="recognition", task_family="nuance_contrast",
                target_spans=[span])
    q = dict(kind="grammar_meaning", target_id="grammar:zh_ja:shinjitai_shapes", input_mode="choice",
             practice=meta, prompt=prompt, choices=["第一项", "第二项"], task=task)
    for given in (task, expected):
        for answer in q["choices"]:
            assert instruction_view(dict(q, task=given, answer=answer)) == (expected, "ui", "", False)
            tip = control_help(dict(q, task=given, answer=answer), expected)
            if "语气或用法" in expected:
                assert "按原顺序" in tip and answer not in tip
            else:
                assert not tip
    for change in (dict(practice=dict(meta, reviewed=False)), dict(prompt_visible=False), dict(audio_text=prompt),
                   dict(practice=dict(meta, target_spans=[dict(span, start=-1)])), dict(task=task + "请选两项。"),
                   dict(requires_audio=True), dict(practice=dict(meta, task_family="grammar_in_context"))):
        assert not nuance_instruction(dict(q, **change))


def cloze(answer, task="补全句子：上周不是休息日。", **extra):
    return {"kind": "grammar_cloze", "prompt": "先週は休み（　）。", "task": task,
            "answer": answer, "input_mode": "text", **extra}


@pytest.mark.parametrize("answer,category", [
    ("ではありません", "否定"), ("じゃありません", "否定"), ("ではない", "否定"),
    ("でした", "过去"), ("だった", "过去"),
    ("ではありませんでした", "否定・过去"), ("じゃなかった", "否定・过去"),
    ("ではありませんでした。", "否定・过去"), (" でした ", "过去"),
])
def test_marked_copula_forms_add_only_their_category(answer, category):
    q = cloze(answer)
    before = deepcopy(q)
    view = question_presentation(q)
    assert view == {"instruction": "穴埋め · " + category, "target_spans": [],
                    "folded_hint": "上周不是休息日。", "fold_hint": False, "instruction_role": "ui"}
    assert answer.strip().removesuffix("。") not in view["instruction"] and q == before


@pytest.mark.parametrize("answer", ["です", "だ", "休みでした", "ません", "が", "", None, ["でした"]])
def test_plain_or_non_copula_answers_keep_the_cue(answer):
    assert copula_form_cue(answer) is None
    assert question_presentation(cloze(answer)) == {
        "instruction": "穴埋め", "target_spans": [], "folded_hint": "上周不是休息日。", "fold_hint": False,
        "instruction_role": "study"}


def test_plain_task_cue_also_gains_the_category():
    assert question_presentation(cloze("でした", task="补全括号中的部分。"))["instruction"] == "穴埋め · 过去"


def test_constraint_tasks_kept_verbatim_are_not_rewritten():
    task = "对老师提出请求，保持委婉。"
    assert question_presentation(cloze("ではありません", task=task))["instruction"] == task


@pytest.mark.parametrize("kind", ["grammar_meaning", "grammar_transform", "vocab_context_choice"])
def test_other_kinds_are_unchanged(kind):
    view = question_presentation(cloze("ではありませんでした", kind=kind))
    assert "否定" not in view["instruction"] and "过去" not in view["instruction"]


def test_every_listed_form_is_a_copula_form():
    assert all(form.startswith(("で", "じゃ", "だ")) for form in COPULA_FORMS)
    assert set(COPULA_FORMS.values()) == {None, "否定", "过去", "否定・过去"}


@pytest.mark.parametrize("answer,accepted,expected_suffix", [
    ("みます", ["みます", "見ます"], "礼貌形"),
    ("します", ["します"], "礼貌形"),
    ("のみました", ["のみました", "飲みました"], "礼貌过去"),
    ("おきません", ["おきません", "起きません"], "礼貌否定"),
    ("いいませんでした", ["いいませんでした"], "礼貌过去否定"),
    ("かいます", ["かいます", "買います", "かいました", "買いました"], "礼貌形"),
])
def test_polite_only_vocab_usage_adds_form_category_when_task_omits_it(answer, accepted, expected_suffix):
    q = {
        "kind": "vocab_usage",
        "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
        "prompt": "A：これ、田中さんの家です。\nB：そうですか。私も（　）。",
        "task": "用本课表示“看；观看”的单词补全，用假名作答。",
        "answer": answer,
        "accepted_answers": accepted,
        "input_mode": "text",
    }
    before = deepcopy(q)
    view = question_presentation(q)
    assert view["instruction"] == f"かなで穴埋め · {expected_suffix}"
    assert view["folded_hint"] == "看；观看"
    assert view["instruction_role"] == "ui"
    assert answer not in view["instruction"] and q == before


@pytest.mark.parametrize("q", [
    # Plain form also accepted: no polite-only cue needed.
    {"kind": "vocab_usage", "target_id": "word:jmdict:1456360:よむ:jmdict:1456360:sense:1",
     "prompt": "私は、日本語を少し（　）。", "task": "用本课表示“读”的单词补全，用假名作答。",
     "answer": "よみます", "accepted_answers": ["よみます", "よむ", "読む"], "input_mode": "text"},
    # Authored task already specifies form constraint.
    {"kind": "vocab_usage", "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
     "prompt": "私も（　）。", "task": "用本课表示“看；观看”的单词补全，用假名作答。（用礼貌形）",
     "answer": "みます", "accepted_answers": ["みます"], "input_mode": "text"},
    # Fixed greeting whose lemma itself ends in ます.
    {"kind": "vocab_usage", "target_id": "word:jmdict:2276200:しつれいします:jmdict:2276200:sense:1",
     "prompt": "A：先生、（　）。", "task": "用本课表示“打扰了”的单词补全，用假名作答。",
     "answer": "しつれいします", "accepted_answers": ["しつれいします"], "input_mode": "text"},
    # Choice question does not need a typed form cue.
    {"kind": "vocab_usage", "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
     "prompt": "私も（　）。", "task": "填入表示“看；观看”的本课单词。",
     "answer": "見ます", "choices": ["見ます", "行きます"], "input_mode": "choice"},
])
def test_vocab_usage_skips_polite_cue_when_unneeded(q):
    view = question_presentation(q)
    assert "礼貌" not in view["instruction"]


def test_vocab_usage_skips_polite_cue_when_answer_overlay_adds_plain_form(monkeypatch):
    from kanamemory.answer_policy import source as answer_source
    monkeypatch.setattr(answer_source, "question_row", lambda _q: {"accepted": ["みる", "見る"]})
    q = {
        "kind": "vocab_usage",
        "target_id": "word:jmdict:1259290:みる:jmdict:1259290:sense:1",
        "prompt": "私も（　）。",
        "task": "用本课表示“看；观看”的单词补全，用假名作答。",
        "answer": "みます",
        "accepted_answers": ["みます", "見ます"],
        "input_mode": "text",
    }
    assert question_presentation(q)["instruction"] == "かなで穴埋め"


def test_displayed_fill_instruction_retains_tense_and_necessary_translation():
    q = cloze("ではありませんでした")
    before = deepcopy(q)
    assert instruction_view(q) == ("补一处 · 否定・过去", "ui", "上周不是休息日。", False)
    assert q == before


def test_reviewed_kana_constraint_is_never_moved_to_the_hint():
    q = _reviewed_text_gap("食べ（　）。", "用假名补全句子。", "contextual_completion", "ました",
                           kind="grammar_cloze")
    before = deepcopy(q)
    assert instruction_view(q) == ("补一处 · 假名", "ui", "", False)
    assert q == before
    assert instruction_view({**q, "hint": "吃过了。"}) == ("补一处 · 假名", "ui", "吃过了。", False)


@pytest.mark.parametrize(("q", "instruction", "hint", "field"), [
    ({"kind": "grammar_transform", "input_mode": "text", "prompt": "手紙を書く。",
      "task": "把句末动词「書く」改成礼貌非过去形（ます形），只写出改后的动词（汉字或平假名均可）。",
      "answer": "書きます"},
     "只写动词 · 汉字或平假名\n書く → ます形（礼貌非过去）", "", "只写动词 · 汉字或平假名"),
    ({"kind": "controlled_sentence_production", "input_mode": "text",
      "prompt": "弟は（　）。", "task": "补全句子：（那时）没来（用礼貌体）", "answer": "来ませんでした"},
     "补一处", "（那时）没来（用礼貌体）", "只填括号中的空缺"),
    ({"kind": "grammar_transform", "input_mode": "text", "prompt": "大きく書きます。",
      "task": "改为请对方做；只写动词到句尾。", "answer": "書いてください"},
     "只写动词到句尾 · 改为请对方做", "", "只写动词到句尾"),
    ({"kind": "grammar_transform", "input_mode": "text", "prompt": "私はお茶を飲む。",
      "task": "只把「飲む」改成礼貌非过去形，写出改后的部分。", "answer": "飲みます"},
     "只写改后的部分 · 只把「飲む」改成礼貌非过去形", "", "只写改后的部分"),
    ({"kind": "grammar_transform", "input_mode": "text", "prompt": "学校に行く。",
      "task": "把「行く」改为礼貌非过去，写出动词即可。", "answer": "行きます"},
     "只写动词 · 把「行く」改为礼貌非过去", "", "只写动词"),
])
def test_local_scope_matches_native_field_and_web_instruction(q, instruction, hint, field):
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.web.serialize import web_question_instruction

    before = deepcopy(q)
    assert instruction_view(q) == (instruction, "ui", hint, False)
    web_text, web_role, _, web_hint, folded = web_question_instruction(q, None, q["prompt"])
    assert (web_text, web_role, web_hint, folded) == (instruction, "ui", hint, False)
    assert _field_scope(q) == field
    assert q["answer"] not in instruction and q == before


@pytest.mark.parametrize(("q", "expected"), [
    ({"kind": "grammar_meaning", "input_mode": "choice", "prompt": "橋を渡ります。",
      "task": "句中「渡ります」对应本课的什么作用？", "answer": "礼貌地描述动作"},
     "选作用"),
    ({"kind": "grammar_meaning", "input_mode": "choice", "prompt": "橋を渡ります。",
      "task": "这句话的意思是？", "answer": "我要过桥"},
     "选句意"),
    ({"kind": "vocab_reading_choice", "input_mode": "choice", "prompt": "妹",
      "task": "読み方", "answer": "いもうと"},
     "选读音"),
    ({"kind": "vocab_reading", "input_mode": "text", "prompt": "妹",
      "task": "本课义项：妹妹。写出日语假名读法。", "answer": "いもうと"},
     "读音 · 假名 · 妹妹"),
    ({"kind": "vocab_reading", "input_mode": "text", "prompt": "妹は元気です。",
      "task": "只写句中「妹」在本课中的假名读法，不必写整句。", "answer": "いもうと"},
     "读音 · 标记处假名"),
    ({"kind": "grammar_cloze", "input_mode": "text", "prompt": "買（　）ます。",
      "task": "用一个假名补全句子。", "answer": "い"},
     "补一处 · 一个假名"),
    ({"kind": "grammar_cloze", "input_mode": "text", "prompt": "友達に会わな（　）。",
      "task": "用普通体，用假名补全句子。", "answer": "かった"},
     "补一处 · 普通体 · 假名"),
    ({"kind": "grammar_cloze", "input_mode": "choice", "prompt": "友達（　）会います。",
      "task": "选出填入（　）最合适的一项。", "choices": ["に", "で"], "answer": "に"},
     "选填空"),
    ({"kind": "grammar_transform", "input_mode": "text", "prompt": "朝に本を読みました。",
      "task": "把「朝」换成「昨日」，写出改后的整句（注意助词）。", "answer": "昨日本を読みました。"},
     "整句 · 把「朝」换成「昨日」（注意助词）"),
    ({"kind": "grammar_reorder", "input_mode": "reorder", "prompt": "昨日、＿＿＿＿。",
      "task": "排成一句话。", "choices": ["映画を", "見ました"], "answer": "映画を見ました"},
     "重排"),
    ({"kind": "vocab_usage", "input_mode": "reorder", "prompt": "我要去车站接妹妹。",
      "task": "", "choices": ["妹を", "迎えに行きます"], "answer": "妹を迎えに行きます"},
     "重排"),
])
def test_known_response_labels_match_the_actual_controls(q, expected):
    before = deepcopy(q)
    assert response_instruction(q) == (expected, "ui")
    assert prominent_instruction(expected)
    assert q["answer"] not in expected and q == before


@pytest.mark.parametrize("ending", ["歩く。", "歩きます。"])
def test_reviewed_translation_only_requires_reordering_public_blocks(ending):
    from kanamemory.question_instruction_ui import instruction_view

    practice = {"schema_version": 1, "task_family": "translation_wordbank", "reviewed": True}
    q = {"kind": "vocab_usage", "input_mode": "reorder", "prompt": "我步行去车站。",
         "choices": [ending, "駅まで"], "task": "", "practice": practice}
    cue = "重排 · 不用变形"
    assert prominent_instruction(cue)
    assert instruction_view(q) == (cue, "ui", "", False)
    assert instruction_view(dict(q, choices=tuple(reversed(q["choices"])), answer="secret"))[0] == cue
    for change in (dict(prompt_visible=False), dict(has_hidden_transcript=True), dict(requires_audio=True),
                   dict(choices=[]), dict(choices=["一", None]), dict(task="按要求排列。"),
                   dict(practice=dict(practice, reviewed=False)), dict(practice=dict(practice, schema_version=2)),
                   dict(practice=dict(practice, task_family="other"))):
        assert instruction_view(dict(q, **change))[0] != cue


@pytest.mark.parametrize(("kind", "mode", "task", "expected", "placeholder"), [
    ("reading_comprehension", "choice", "选出整句的意思。", "选句意", None),
    ("vocab_orthography", "choice", "选择对应的常用写法。", "选写法 · 常用", None),
    ("grammar_reorder", "reorder", "按自然语序排成一句话。", "重排", None),
    ("vocab_recall", "text", "写出本课所学的单词基本形，可用本课汉字写法或假名。",
     "写本课词 · 汉字或假名", "输入本课基本形"),
    ("vocab_recall", "text", "写出本课所学的单词基本形（不用「なん」），可用本课汉字写法或假名。",
     "写本课词 · 汉字或假名（不用「なん」）", "输入本课基本形"),
    ("vocab_recall", "text", "写出本课单词，用假名作答。", "写本课词 · 假名", "输入本课单词的假名"),
    ("vocab_recall", "text", "写出本课学的单词。", "写本课词", "输入本课单词"),
    ("vocab_recall", "text", "写出对应的日语假名读音。", "读音 · 假名", "输入假名读音"),
    ("vocab_recall", "text", "写出该词的平假名读音（只写平假名）。", "读音 · 只写平假名", "只输入平假名"),
])
def test_short_cues_preserve_the_requested_input(kind, mode, task, expected, placeholder):
    from kanamemory.answer_input_ui import _field_scope

    q = dict(kind=kind, input_mode=mode, prompt="妹妹", task=task, answer="いもうと")
    original = deepcopy(q)
    assert instruction_view(q, set())[:2] == (expected, "ui")
    assert prominent_instruction(expected)
    if placeholder:
        assert _field_scope(q) == placeholder
    assert q == original
    assert response_instruction(dict(q, task=task + "保留敬语。"))[0] == task + "保留敬语。"


@pytest.mark.parametrize("prompt,task,short", [
    ("左边", "写出该词（方位名词“左边”）对应的日语平假名读音。", "读音 · 只写平假名 · 方位名词"),
    ("道路", "写出该词（单独名词“道路；路”）对应的日语平假名读音。", "读音 · 只写平假名 · 单独名词“道路；路”"),
    ("一天", "写出该词（单独名词“日子；一天；太阳”，非日期后缀）对应的日语平假名读音。",
     "读音 · 只写平假名 · 单独名词“日子；一天；太阳”，非日期后缀"),
    ("声音", "写出该词（单独名词“声音；嗓音”（人或动物发出的声音））对应的日语平假名读音。",
     "读音 · 只写平假名 · 单独名词“声音；嗓音”（人或动物发出的声音）"),
    ("哥哥", "写出该词（向外人提起自己的“哥哥”）对应的日语平假名读音。", "读音 · 只写平假名 · 向外人提起自己的“哥哥”"),
    ("妹妹", "请用平假名写出该词的标准读音（4 个假名，注意长音）。", "读音 · 4 个平假名，注意长音"),
])
def test_reading_recall_scope_stays_visible_without_inferencing_from_the_answer(prompt, task, short):
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.question_presentation import recall_input_cue
    practice = dict(schema_version=1, task_family="kana_reading_recall", reviewed=True, scaffold="retrieval")
    q = dict(kind="vocab_recall", input_mode="text", task=task, prompt=prompt, practice=practice)
    assert instruction_view(q, set()) == (short, "ui", "", False)
    assert _field_scope(q) == "只输入平假名" and prominent_instruction(short)
    assert instruction_view(dict(q, answer="ひみつ")) == instruction_view(q)
    for change in (dict(practice=None), dict(practice=dict(practice, reviewed=False)), dict(audio_only=True),
                   dict(practice=dict(practice, scaffold="cued")), dict(task=task + "注意语气。"),
                   dict(task="写出该词（名词“みぎ”）对应的日语平假名读音。"), dict(options=["あ", "い"])):
        assert recall_input_cue(dict(q, **change)) is None


def test_listening_cue_retains_the_scene_but_never_prints_a_hidden_japanese_line():
    q = dict(kind="grammar_audio_meaning", input_mode="choice", prompt="また明日。",
             audio_text="また明日。", task="两个同学在校门口分别。听录音，这里的表达是什么意思？")
    assert instruction_view(q, set()) == ("听句 · 选义 · 两个同学在校门口分别。", "ui", "", False)
    unsafe = dict(q, task="同学说「また明日」。听录音，这里的表达是什么意思？")
    assert instruction_view(unsafe, set()) == ("听句 · 选义", "ui", "", False)
    special = dict(q, task="听录音，只选最后一句的含义，注意礼貌程度。")
    assert instruction_view(special)[0] == special["task"]
    custom = dict(q, task="不用听录音，这里的表达是什么意思？")
    assert instruction_view(custom)[0] == custom["task"]


@pytest.mark.parametrize(("kind", "family", "prompt", "expected"), [
    ("grammar_meaning", "contextual_meaning", "窓を開けてください。", "选句意"),
    ("grammar_cloze", "sentence_cloze", "窓を（　）ください。", "选填空"),
])
def test_reviewed_empty_choice_tasks_get_a_public_action_only(kind, family, prompt, expected):
    from support.learning_practice_policy_support import raw

    q = dict(raw("窓", family=family), kind=kind, task="", prompt=prompt)
    original = deepcopy(q)
    assert instruction_view(q) == (expected, "ui", "", False)
    assert instruction_view(dict(q, answer="答え"))[0] == expected
    assert q == original
    assert instruction_view(dict(q, task="选出最恰当的敬语。"))[0] == "选出最恰当的敬语。"
    for change in (dict(audio_text="まど"), dict(prompt_visible=False), dict(choices=[]),
                   dict(prompt="（　）を（　）。"), dict(practice=dict(q["practice"], reviewed=False))):
        assert instruction_view(dict(q, **change))[0] != expected


@pytest.mark.parametrize(("kind", "family", "task"), [
    ("vocab_usage", "vocab_usage", "用本课表示“喝”的单词的礼貌形补全，用假名作答。"),
    ("grammar_cloze", "contextual_completion", "用假名补全句子（用过去普通体）。"),
    ("vocab_usage", "polite_form_completion", "填入本课动词的礼貌非过去形。"),
    ("vocab_usage", "vocab_usage", "本课词（な形容词，只写这个词）：这个钱包真漂亮！"),
    ("vocab_usage", "vocab_usage", "“晚上”单字（不用「よる」），写假名。"),
    ("vocab_usage", "vocab_usage", "用本课表示“接受；受到”的动词（て形，不用「聞く」），用假名作答。"),
])
def test_reviewed_single_gap_preserves_register_and_does_not_depend_on_answer(kind, family, task):
    from support.learning_practice_policy_support import raw
    q = dict(raw("水", mode="text", scaffold="cued", family=family), kind=kind, task=task,
             prompt="水を（　）。", answer="のみます")
    assert typed_gap_parts(q) == ("水を", "（　）", "。")
    assert typed_gap_parts(dict(q, answer="other")) == typed_gap_parts(q)
    view = instruction_view(q)
    assert view[0] == task
    expected = (("补一处 · 假名 · 礼貌形", "ui", "本课词 · 喝", False)
                if task == "用本课表示“喝”的单词的礼貌形补全，用假名作答。" else view)
    assert typed_gap_instruction(q, view) == typed_gap_instruction(dict(q, answer="other"), view) == expected
    for change in (dict(choices=["a", "b"]), dict(task="补全后写出完整句子。"), dict(task="补全后写出全句。"),
                   dict(task="用本课词翻译下列短句。"), dict(task="不要填空，读出句子。"),
                   dict(prompt="（　）を（　）。"), dict(practice=dict(q["practice"], reviewed=False)),
                   dict(practice=dict(q["practice"], task_family="unknown")), dict(audio_text="みず")):
        assert typed_gap_parts(dict(q, **change)) is None


@pytest.mark.parametrize("separator", ["，", "。"])
def test_joining_te_form_only_requests_the_verb_and_keeps_the_original_reading(separator):
    from kanamemory.question_presentation import local_transform_cue
    from kanamemory.answer_input_ui import _field_scope

    q = dict(kind="grammar_transform", input_mode="text", prompt="友達を誘います。映画を見ます。",
             task=f"用て形把两句连成一句{separator}只写「誘います」改成的形式。")
    assert instruction_view(q)[0] == "只写动词 · 「誘います」的て形"
    assert _field_scope(q) == "只写动词的て形"
    assert local_transform_cue(q, annotated=q["task"].replace("誘", "誘（さそ）"))[0] == "只写动词 · 「誘（さそ）います」的て形"
    assert local_transform_cue(q, annotated=q["task"].replace("誘", "買"))[0] == instruction_view(q)[0]
    for changes in (dict(audio_text="こえ"), dict(choices=["誘って"]), dict(prompt="別の文。"),
                    dict(task=q["task"] + "也可以写整句。")):
        assert local_transform_cue(dict(q, **changes)) is None


def test_context_controls_help_is_limited_to_known_modes_and_tasks():
    from kanamemory.question_instruction_ui import context_choice_help

    q = dict(kind="vocab_context_choice", input_mode="multi_cloze", task="文脈で選ぶ · 語群",
             prompt="（　）に（　）。", answer="hidden")
    assert "点编号可重选" in context_choice_help(q)
    assert "hidden" not in context_choice_help(q)
    for change in (dict(kind="grammar_cloze"), dict(input_mode="choice"), dict(task="自定义要求"),
                   dict(prompt_visible=False), dict(audio_text="音声")):
        assert context_choice_help(dict(q, **change)) is None


def test_control_examples_require_visible_matching_controls_and_do_not_echo_content():
    reorder = dict(kind="grammar_reorder", input_mode="reorder", prompt="secret", answer="secret")
    gaps = dict(kind="grammar_cloze", input_mode="multi_cloze", multi_cloze=dict(slots=[{}, {}]), answer="secret")
    for q, cue, action in ((gaps, "选填空 · 2 处", "撤销 ②"), (reorder, "重排", "撤回末项"),
                           (reorder, "重排 · 第一个词块已给出", "句首已固定")):
        help_text = control_help(q, cue)
        assert action in help_text and "secret" not in help_text
        for change in (dict(audio_only=True), dict(prompt_visible=False), dict(requires_audio=True),
                       dict(has_hidden_transcript=True), dict(input_mode="text")):
            assert not control_help(dict(q, **change), cue)
        assert not control_help(q, "自定指令")
    assert not control_help(gaps, "选填空 · 3 处")


@pytest.mark.parametrize("family,task,prompt,cue,help_word", [
    ("sentence_reconstruction", "排成一句话。", "例：私は音楽が好きです。", "重排 · 另组一句", "另组一句"),
    ("verb_group_order", "按给定的变形归类。", "五段 → 一段 → 不規則", "重排 · 按动词类别", "箭头"),
    (None, "依次点击词块，拼出句子。", "五段动词休む去掉む，加んで。", "重排 · 拼出て形", "一个动词"),
])
def test_non_sentence_and_example_reorder_help_only_uses_the_explicit_public_task(family, task, prompt, cue, help_word):
    from kanamemory.question_presentation import response_operation

    q = dict(kind="grammar_reorder", input_mode="reorder", prompt=prompt, task=task, answer="private")
    if family:
        q["practice"] = dict(schema_version=1, reviewed=True, task_family=family, scaffold="cued",
                             target_spans=[dict(start=0, end=len(prompt), quote=prompt)])
    else:
        q["target_id"] = "grammar:te_form:godan_mu"
    original = deepcopy(q)
    assert instruction_view(q)[0] == cue and prominent_instruction(cue)
    assert instruction_view(dict(q, answer="changed"))[0] == cue
    assert response_operation(q) == "reorder"
    assert help_word in control_help(q, cue) and "private" not in control_help(q, cue)
    for patch in (dict(prompt_visible=False), dict(audio_only=True), dict(requires_audio=True),
                  dict(task=task + "按对话顺序。"), dict(prompt=prompt + "追加")):
        assert instruction_view(dict(q, **patch))[0] != cue
    if family:
        assert instruction_view(dict(q, practice=dict(q["practice"], reviewed=False)))[0] != cue
    else:
        assert instruction_view(dict(q, target_id="grammar:other"))[0] != cue
    assert q == original


def test_marked_writing_cue_needs_a_visible_anchor_and_context_choice_keeps_its_japanese_task():
    q = dict(kind="vocab_orthography", input_mode="choice", task="选出标记词的写法。", prompt="はし")
    assert instruction_view(q)[0] == q["task"]
    marked = dict(question_presentation(q), target_spans=[dict(start=0, end=2, quote="はし")])
    assert response_instruction(q, marked) == ("选写法 · 标记处", "ui")
    assert response_instruction(dict(q, prompt_visible=False), marked)[0] != "选写法 · 标记处"
    context = dict(kind="vocab_context_choice", input_mode="choice", prompt="（　）に行く。", task="文脈で選ぶ")
    assert instruction_view(context)[0] == "文脈で選ぶ"


@pytest.mark.parametrize(("q", "expected"), [
    (cloze("ではありません", task="对老师提出请求，保持委婉。"), "对老师提出请求，保持委婉。"),
    ({"kind": "grammar_cloze", "input_mode": "multi_cloze", "task": "用假名补全句子。",
      "prompt": "（　）で（　）を食べた。"}, "用假名补全句子。"),
    ({"kind": "grammar_cloze", "input_mode": "text", "audio_text": "録音",
      "task": "用假名补全句子。", "prompt": "（　）を食べた。"}, "用假名补全句子。"),
    ({"kind": "grammar_transform", "input_mode": "text", "task": "只写出修改处，不必写出整句。",
      "prompt": "朝に本を読みました。"}, "只写出修改处，不必写出整句。"),
    ({"kind": "grammar_reorder", "input_mode": "reorder", "task": "按给定的变形归类。",
      "prompt": "第一组：＿＿。"}, "按给定的变形归类。"),
])
def test_unclear_response_scope_or_authored_constraints_keep_the_existing_cue(q, expected):
    assert response_instruction(q)[0] == expected


def _sentence_parts(rule):
    return {"kind": "controlled_sentence_production", "input_mode": "text", "choices": [],
            "practice": {"task_family": "controlled_sentence_production"},
            "prompt": "这件毛衣又便宜又结实。", "task": f"このセーター／安い／丈夫。{rule}。",
            "answer": "このセーターは安くて丈夫です"}


def test_sentence_parts_move_with_their_readings_and_never_use_the_answer(monkeypatch):
    from kanamemory import question_readings
    from kanamemory.answer_input_ui import _field_scope

    q = _sentence_parts("用礼貌体")
    before = deepcopy(q)

    def annotate(question, instruction, known_ids):
        assert instruction == before["task"] and known_ids == set()
        return instruction.replace("安い", "安（やす）い").replace("丈夫", "丈夫（じょうぶ）")

    monkeypatch.setattr(question_readings, "instruction_label", annotate)
    assert _field_scope(q) == "输入整句"
    assert instruction_view(q)[0] == "整句 · 用礼貌体\nこのセーター／安い／丈夫"
    assert instruction_view(q, set())[0] == "整句 · 用礼貌体\nこのセーター／安（やす）い／丈夫（じょうぶ）"
    assert instruction_view({**q, "answer": "别的答案"}, set()) == instruction_view(q, set())
    assert q == before


@pytest.mark.parametrize("rule", ["用礼貌体，只改动词", "用普通体，仅给出词组", "用一个单词", "另有要求"])
def test_local_or_unknown_sentence_parts_keep_original_task(rule):
    from kanamemory.answer_input_ui import _field_scope

    q = _sentence_parts(rule)
    assert instruction_view(q)[0] == q["task"]
    assert not _field_scope(q)


@pytest.mark.parametrize("frame", ["补全句子", "用假名补全", "补全对话"])
def test_gap_with_a_whole_sentence_requirement_keeps_the_original_task(frame):
    q = {**_sentence_parts("用礼貌体"), "prompt": "弟は（　）。", "task": f"{frame}：请写出完整句子。"}
    assert typed_gap_parts(q) is None
    assert instruction_view(q)[0] == q["task"]


def _reviewed_text_gap(prompt, task, family, answer, *, kind="vocab_usage"):
    start = prompt.index("（　）")
    return {"id": "synthetic-gap", "kind": kind, "input_mode": "text", "prompt": prompt, "task": task,
            "answer": answer, "accepted_answers": [answer], "choices": [],
            "practice": {"schema_version": 1, "task_family": family, "context_id": "synthetic-gap",
                         "scaffold": "retrieval", "reviewed": True, "background_ids": [],
                         "target_spans": [{"start": start, "end": start + 3, "quote": "（　）"}]}}


@pytest.mark.parametrize(("prompt", "task", "family", "answer", "label"), [
    ("こちら：どう（　）まして。", "按「どう｜いたし｜まして」三段结构，只填入中间缺失的 3 个平假名（前后已给出，勿重复输入）。",
     "partial_segment_completion", "いたし", "补一处 · 3 个平假名"),
    ("こちら：（　）いたしまして。", "按「どう｜いたし｜まして」三段结构，只填入开头缺失的 2 个平假名（注意长音）。",
     "partial_segment_completion", "どう", "补一处 · 2 个平假名 · 注意长音"),
    ("本とは（　）います。", "用平假名补全「違います（ちがいます）」前面缺失的 2 个假名（后面的「います」已给出）。",
     "initial_mora_completion", "ちが", "补一处 · 2 个平假名"),
])
def test_reviewed_partial_answer_quotes_are_removed_from_native_web_and_keyboard(prompt, task, family, answer, label):
    from kanamemory.answer_input import public_characters
    from kanamemory.web.serialize import web_question_instruction

    q = _reviewed_text_gap(prompt, task, family, answer)
    before = deepcopy(q)
    assert instruction_view(q) == (label, "ui", "", False)
    web_text, role, spans, hint, folded = web_question_instruction(q, None, prompt)
    assert (web_text, role, hint, folded) == (label, "ui", "", False)
    assert [span["quote"] for span in spans] == ["（　）"]
    assert answer not in web_text
    assert "違" not in public_characters(q)
    assert q == before


@pytest.mark.parametrize("label,answer,head,tail,short", [
    ("开头", "どう", "", "いたしまして", "ど"),
    ("中间", "いたし", "どう", "まして", "いた"),
    ("末尾", "まして", "どういたし", "", "ます"),
])
def test_local_segment_retry_requires_reviewed_exact_error_and_hides_future_dialogue(
        monkeypatch, label, answer, head, tail, short):
    from kanamemory import segment_recall
    from kanamemory.course_line.gap_feedback import recall_prompt, scope_feedback

    task = f"按「どう｜いたし｜まして」三段结构，只填入{label}缺失的 {len(answer)} 个平假名。"
    prompt = f"A：ありがとうございます。\nB：{head}（　）{tail}。"
    q = _reviewed_text_gap(prompt, task, "partial_segment_completion", answer)
    row = {"known_wrong": [{"answer": short, "feedback": "核对这一段。"}]}
    monkeypatch.setattr(segment_recall, "question_row", lambda _: row)
    target, entered = head + answer + tail, head + short + tail
    cue = f"补一处 · {len(answer)} 个平假名"
    assert recall_prompt(q) == (cue, prompt)
    assert "整个表达" in scope_feedback(q, dict(outcome="incorrect", correct=False, answered_text=target))
    assert segment_recall._contrast(q, target, entered) == ("核对这一段。", (cue, f"{head}（　）{tail}"))
    for other in (target, "あ" + entered, entered + "よ", head + tail):
        assert segment_recall._contrast(q, target, other) is None
    assert segment_recall._contrast(dict(q, answer="あ"), target, entered) is None
    assert segment_recall._contrast(dict(q, accepted_answers=[short]), target, entered) is None
    row["known_wrong"].clear()
    assert segment_recall._contrast(q, target, entered) is None


def test_reviewed_gap_cue_falls_back_when_anchor_or_constraints_are_unfamiliar():
    prompt = "こちら：どう（　）まして。"
    task = "按「どう｜いたし｜まして」三段结构，只填入中间缺失的 3 个平假名（前后已给出，勿重复输入）。"
    q = _reviewed_text_gap(prompt, task, "partial_segment_completion", "いたし")
    q["practice"]["target_spans"] = [{"start": 0, "end": 3, "quote": "こちら"}]
    assert instruction_view(q)[0] == task
    unknown_task = task.replace("前后已给出，勿重复输入", "保留说话人的语气")
    q = _reviewed_text_gap(prompt, unknown_task, "partial_segment_completion", "いたし")
    assert instruction_view(q)[0] == unknown_task


@pytest.mark.parametrize(("prompt", "task", "fixed"), [
    ("買（　）ます。", "用一个假名补全句子。", ("買", "（　）", "ます。")),
    ("彼は買（　）。", "用本课的礼貌形补全（写假名）。", ("彼は買", "（　）", "。")),
    ("駅で切符を買（　）、電車で京都へ行きました。", "用假名补全句子。",
     ("駅で切符を買", "（　）", "、電車で京都へ行きました。")),
])
def test_native_typed_gap_keeps_exact_given_text_and_does_not_copy_the_answer(prompt, task, fixed):
    q = {**cloze("秘密", task=task), "prompt": prompt}
    assert typed_gap_parts(q) == fixed
    assert typed_gap_parts({**q, "answer": "另一种答案", "accepted_answers": ["第三种答案"]}) == fixed


@pytest.mark.parametrize("extra", [
    {"audio_text": "秘密"}, {"audio_only": True}, {"has_hidden_transcript": True}, {"requires_audio": True},
    {"prompt_visible": False}, {"input_mode": "choice"}, {"choices": ["い"]},
    {"prompt": "買（　）に（　）ます。"}, {"task": "保留语体，写出改后的整句。"},
])
def test_native_typed_gap_defers_to_the_original_layout_when_local_scope_is_unclear(extra):
    q = {**cloze("い", task="用一个假名补全句子。"), "prompt": "買（　）ます。", **extra}
    assert typed_gap_parts(q) is None


def test_native_gap_instruction_combines_a_repeated_rule_and_keeps_a_separate_hint():
    task = "用本课的礼貌形补全（写假名）。"
    q = {**cloze("います", task=task), "prompt": "彼は買（　）。"}
    assert typed_gap_instruction(q, ("补一处", "ui", task, False)) == ("补一处 · 本课礼貌形 · 假名", "ui", "", False)
    assert typed_gap_instruction(q, ("补一处", "ui", "他买。", True)) == (
        "补一处 · 本课礼貌形 · 假名", "ui", "他买。", True)
