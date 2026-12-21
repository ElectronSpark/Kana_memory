"""Brief J6 R9-R11: the "word by its meaning" task lines, production questions with one gap, glosses beside
short answers. Made-up questions only."""
import pytest

from kanamemory import learning_questions, question_support
from kanamemory.question_presentation import gap_sentence_task, question_presentation, word_by_meaning_task
from kanamemory.question_support import gloss_reveals, learning_text_role


def test_reviewed_whole_word_reading_names_the_scope_without_looking_at_the_solution():
    from kanamemory.answer_input_ui import _field_scope
    from kanamemory.question_control_help import control_help
    from kanamemory.question_instruction_ui import instruction_view
    meta = dict(schema_version=1, reviewed=True, task_family="vocab_reading", context_id="c",
                scaffold="retrieval", background_ids=[], target_spans=[dict(start=0, end=2, quote="先生")])
    q = dict(kind="vocab_reading", input_mode="text", prompt="先生", task="本课义项：老师。写出本课所学的假名读法。",
             practice=meta, answer="せんせい")
    assert instruction_view(q)[0] == "读音 · 整词假名 · 老师"
    cue = instruction_view(q)[0]
    assert _field_scope(q) == "输入整词的假名"
    assert "词尾已有假名" in control_help(q, cue)
    assert control_help(dict(q, answer="べつ"), cue) == control_help(q, cue)
    sentence = dict(q, prompt="先生です。")
    assert _field_scope(sentence) == "只输入标记处的假名"
    assert "只写标记" in control_help(sentence, instruction_view(sentence)[0])
    assert not control_help(sentence, cue)
    for key in ("audio_only", "guided", "personal_rubric", "ai_generated", "requires_audio"):
        assert not control_help(dict(q, **{key: True}), cue)
    assert instruction_view(dict(q, answer="べつ")) == instruction_view(q)
    for other in [dict(q, prompt="先生です。"), dict(q, audio_only=True),
                  dict(q, practice=dict(meta, reviewed=False))]:
        assert "整词" not in instruction_view(other)[0]


@pytest.mark.parametrize(("task", "cue"), [
    ("写出本课单词，用假名作答。", "写本课词 · 假名"),
    ("写出本课学的单词。", "写本课词"),
])
def test_lesson_word_help_only_repeats_the_public_task(task, cue):
    from kanamemory.question_control_help import control_help, instruction_view

    q = dict(kind="vocab_recall", input_mode="text", prompt="碰巧", task=task, answer="たまたま")
    assert instruction_view(q)[0] == cue
    help_text = control_help(q, cue)
    assert "本课" in help_text and ("假名" in help_text) == ("假名" in task)
    assert all(term not in help_text for term in ("词典形", "基本形", "汉字", q["answer"]))
    assert control_help(dict(q, answer="偶然"), cue) == help_text
    for other in ("写出一个相同意思的单词。", "写出对应的日语假名读音。", "请用平假名写出本课所学的代词。"):
        changed = dict(q, task=other)
        assert instruction_view(changed)[0] != cue
        assert not control_help(changed, cue)


def test_base_form_recall_keeps_restrictions_separate_from_the_script_and_the_answer():
    from kanamemory.question_control_help import control_help, instruction_view
    from kanamemory.question_presentation import recall_input_cue

    task = "写出本课所学的单词基本形（接在人名后、日常最常用的敬称），可用本课汉字写法或假名。"
    q = dict(kind="vocab_recall", input_mode="text", prompt="…先生/女士", task=task, answer="さん")
    cue = instruction_view(q)[0]
    assert cue == "写本课词 · 汉字或假名（接在人名后、日常最常用的敬称）"
    assert "词典形" in control_help(q, cue)
    assert "さん" not in control_help(q, cue)
    assert instruction_view(dict(q, answer="别的")) == instruction_view(q)
    assert not recall_input_cue(dict(q, task=task + "只用平假名。"))
    assert not recall_input_cue(dict(q, task=task.replace("，可用本课汉字写法或假名", "")))
    assert not recall_input_cue(dict(q, audio_text="音"))


def test_meaning_help_does_not_refer_to_a_sentence_when_only_the_word_is_visible():
    from kanamemory.question_control_help import control_help, instruction_view

    meta = dict(schema_version=1, reviewed=True, task_family="vocab_meaning", context_id="c",
                scaffold="recognition", background_ids=[], target_spans=[dict(start=0, end=2, quote="先生")])
    q = dict(kind="vocab_meaning", input_mode="choice", prompt="先生", task="标记部分在这里是什么意思？",
             practice=meta, choices=["老师", "学生"])
    assert instruction_view(q)[0] == "选义"
    assert "这个词" in control_help(q, "选义")
    assert instruction_view(dict(q, prompt="先生です。"))[0] == "选义 · 标记处"


@pytest.mark.parametrize(("prompt", "prefix", "cue"), [
    ("くる", "", "选本课词义"),
    ("先生がくる。", "句中", "选本课词义 ·「くる」"),
])
def test_kana_meaning_cue_keeps_the_target_only_when_needed(prompt, prefix, cue):
    from kanamemory.question_control_help import control_help
    from kanamemory.question_instruction_ui import instruction_view
    start = prompt.index("くる")
    meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning",
                target_spans=[dict(start=start, end=start + 2, quote="くる")])
    q = dict(kind="vocab_meaning", input_mode="choice", prompt=prompt, task=f"{prefix}「くる」在本课中的意思是？",
             choices=["来", "去"], practice=meta)
    assert instruction_view(q) == (cue, "ui", "", False)
    if prefix:
        help_text = control_help(q, cue)
        assert "标记词" in help_text and "くる" not in help_text and "来" not in help_text
        assert not control_help(dict(q, has_hidden_transcript=True), cue)
    assert instruction_view(dict(q, answer="去")) == instruction_view(q)
    for other in [dict(q, audio_only=True), dict(q, practice=dict(meta, reviewed=False)),
                  dict(q, practice=dict(meta, target_spans=[])), dict(q, task=q["task"] + "注意语气。")]:
        assert instruction_view(other)[0] != cue


@pytest.mark.parametrize("task,scope", [
    ("句中「くる」对应本课的哪个意思？", "本课"),
    ("句中「くる」在本课的意思是？", "本课"),
    ("选出标记词在本课中的意思。", "本课"),
    ("句中假名词在本课中的意思是？", "本课"),
    ("句中画线部分在本课中的意思是？", "本课"),
    ("句中画线部分在本句中的意思是？", "句中"),
    ("句中「くる」的意思是？", "句中"),
    ("句中「くる」是什么意思？", "句中"),
    ("句中「くる」对应哪个意思？", "句中"),
    ("句中「くる」在这里的意思是？", "句中"),
    ("「くる」在本课中的意思是？", "本课"),
    ("句中标出的词在本课中的意思是？", "本课"),
    ("标记部分在这里是什么意思？", "句中"),
])
def test_legacy_kana_meaning_stays_in_the_authored_scope(task, scope):
    from kanamemory.question_instruction_ui import instruction_view
    from kanamemory.course_line.gap_feedback import meaning_recheck

    meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning",
                target_spans=[dict(start=3, end=5, quote="くる")])
    q = dict(kind="vocab_meaning", input_mode="choice", prompt="先生がくる。", task=task,
             choices=["来", "去"], answer="来", strict=True, practice=meta)
    cue = f"选{scope}词义 ·「くる」"
    assert instruction_view(q) == (cue, "ui", "", False)
    result = dict(answered_text="去", correct=False, outcome="incorrect")
    assert meaning_recheck(q, result).title == cue
    word = dict(q, family="word")
    assert question_support.meaning_recall_audio(word, "くる") == "くる"
    for audio in ("クル", "来る", "くる。", "きた", ""):
        assert not question_support.meaning_recall_audio(word, audio)
    for change in (dict(prompt_visible=False), dict(audio_text="くる"), dict(family="grammar"),
                   dict(practice=dict(meta, reviewed=False))):
        assert not question_support.meaning_recall_audio(dict(word, **change), "くる")
    repeated = dict(q, prompt="先生がくる。母もくる。")
    if "「くる」" not in task:
        assert instruction_view(repeated)[0] != cue
        assert meaning_recheck(repeated, result) is None
    else:
        assert meaning_recheck(repeated, result).sentence == "先生が【くる】。母もくる。"
    for other in (dict(q, task=task + "注意时间。"), dict(q, prompt_visible=False), dict(q, audio_only=True)):
        assert instruction_view(other)[0] != cue
        assert meaning_recheck(other, result) is None


@pytest.mark.parametrize("prompt,word,task,cue", [
    ("いい", "いい", "选出「いい」的意思。", "选本课词义"),
    ("二まい。", "まい", "句中假名量词对应本课的哪个意思？", "选本课量词义 ·「まい」"),
    ("本をうけました。", "うけました", "句中「うけました」原形在本课的意思是？", "选原形的本课词义 ·「うけました」"),
    ("本をうけます。", "うけます", "句中「うけます」的原形在本课中的意思是？", "选原形的本课词义 ·「うけます」"),
])
def test_kana_meaning_replay_keeps_the_counter_and_base_form_scope(prompt, word, task, cue):
    from kanamemory.question_presentation import kana_meaning_prompt
    start = prompt.index(word)
    meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning",
                target_spans=[dict(start=start, end=start + len(word), quote=word)])
    q = dict(kind="vocab_meaning", input_mode="choice", prompt=prompt, task=task,
             choices=["一", "二"], practice=meta)
    assert kana_meaning_prompt(q) == (cue, prompt, word)
    assert kana_meaning_prompt(dict(q, task=task + "注意语体。")) is None
    assert kana_meaning_prompt(dict(q, prompt_visible=False)) is None


def test_ambiguous_kana_recheck_marks_only_the_reviewed_occurrence_without_changing_the_question():
    from kanamemory.course_line.gap_feedback import meaning_recheck

    meta = dict(schema_version=1, reviewed=True, task_family="kana_form_meaning",
                target_spans=[dict(start=0, end=2, quote="はは")])
    q = dict(kind="vocab_meaning", input_mode="choice", prompt="ははは先生です。", task="句中「はは」在本课中的意思是？",
             choices=["母亲", "父亲"], answer="母亲", strict=True, practice=meta)
    result = dict(answered_text="父亲", correct=False, outcome="incorrect")
    assert meaning_recheck(q, result).sentence == "【はは】は先生です。"
    assert q["prompt"] == "ははは先生です。"
    assert meaning_recheck(dict(q, prompt="ははは【先生】です。"), result) is None
    last = dict(q, prompt="ははとはは", practice=dict(meta, target_spans=[dict(start=3, end=5, quote="はは")]))
    assert meaning_recheck(last, result).sentence == "ははと【はは】"
    particle = dict(q, prompt="子供ははが痛い。", task="句中「は」在本课中的意思是？",
                    practice=dict(meta, target_spans=[dict(start=2, end=3, quote="は")]),
                    choices=["牙齿", "眼睛"], answer="牙齿")
    wrong = dict(result, answered_text="眼睛")
    assert meaning_recheck(particle, wrong) is None
    unique = dict(particle, prompt="白いはが見える。")
    assert meaning_recheck(unique, wrong).sentence == unique["prompt"]


def test_single_gap_hiragana_requirement_moves_only_from_visible_authored_instructions():
    from kanamemory.question_presentation import typed_gap_instruction
    task = "根据对话填入本课名词（只用平假名作答）。"
    q = dict(kind="vocab_usage", prompt="（　）です。", task=task, input_mode="text",
             practice=dict(task_family="contextual_completion", schema_version=1, reviewed=True))
    view = ("补一处", "ui", task, False)
    assert typed_gap_instruction(q, view) == ("补一处 · 只写平假名", "ui", "根据对话填入本课名词。", False)
    for unchanged in [(*view[:3], True), ("补一处", "ui", "其他", False)]:
        assert typed_gap_instruction(q, unchanged) == unchanged
    for other in [dict(q, practice={}), dict(q, audio_only=True), dict(q, choices=["う", "む"])]:
        assert typed_gap_instruction(other, view) == view


@pytest.mark.parametrize("kind,family,task,hint,expected,scene", [
    ("vocab_usage", "contextual_completion", "用本课表示“老师”的单词补全，可写汉字或假名。", "老师",
     "补一处 · 本课写法或假名", "老师"),
    ("vocab_usage", "polite_form_completion", "用本课表示“回家”的单词补全，用礼貌体过去形，可写汉字或假名。",
     "回家 · 用礼貌体过去形", "补一处 · 本课写法或假名", "回家 · 用礼貌体过去形"),
    ("vocab_usage", "vocab_usage", "填入表示“懂”的本课单词（词典形），他懂日语，可写假名或汉字。",
     "懂 · 词典形 · 他懂日语", "补一处 · 本课写法或假名", "懂 · 词典形 · 他懂日语"),
    ("grammar_cloze", "contextual_completion", "用假名补全句子：他也去。（礼貌非过去形）", None,
     "补一处 · 假名", "他也去。（礼貌非过去形）"),
    ("grammar_cloze", "dialogue_response", "补全句子（礼貌体）。\n场景：在老师面前。", None,
     "补一处 · 礼貌体", "场景：在老师面前。"),
    ("grammar_cloze", "contextual_completion", "用一个假名补全句子。\n学生的书。", None,
     "补一处 · 一个假名", "学生的书。"),
    ("vocab_usage", "vocab_usage", "用本课表示“朋友”的单词补全（可用汉字或平假名作答）。",
     "朋友 · 可用汉字或平假名作答", "补一处 · 可用汉字或平假名", "朋友"),
    ("vocab_usage", "contextual_completion", "补全句子：山田老师。（可用汉字或平假名作答）",
     "山田老师。（可用汉字或平假名作答）", "补一处 · 可用汉字或平假名", "山田老师。"),
])
def test_short_gap_cue_moves_only_an_explicit_requirement(kind, family, task, hint, expected, scene):
    from kanamemory.question_presentation import typed_gap_instruction

    meta = dict(reviewed=True, schema_version=1, task_family=family, scaffold="retrieval",
                context_id="gap:scene", background_ids=[], target_spans=[dict(start=1, end=4, quote="（　）")])
    q = dict(kind=kind, input_mode="text", prompt="あ（　）。", task=task, practice=meta)
    learning_questions.validate_practice(q)
    original = ("补一处", "ui", hint or task, False)
    assert typed_gap_instruction(q, original) == (expected, "ui", scene, False)
    assert typed_gap_instruction(dict(q, answer="secret"), original) == (expected, "ui", scene, False)
    for altered in (dict(prompt="（　）あ（　）"), dict(practice=dict(meta, reviewed=False)), dict(prompt_visible=False),
                    dict(audio_text="あ"), dict(ai_generated=True), dict(input_mode="choice"), dict(task="改写整句")):
        assert typed_gap_instruction(dict(q, **altered), original) == original
    for view in ((*original[:3], True), ("补一处", "ui", "其他条件", False)):
        assert typed_gap_instruction(q, view) == view


# R9


@pytest.mark.parametrize(("task", "cue", "detail"), [
    ("用本课表示“（风）吹”的动词て形补全，用假名作答。", "补一处 · 假名 · て形", "本课动词 · （风）吹"),
    ("用本课表示“喝”的单词的礼貌形补全，用假名作答。", "补一处 · 假名 · 礼貌形", "本课词 · 喝"),
    ("用本课表示“黄油”的片假名单词补全。", "补一处 · 片假名", "本课词 · 黄油"),
    ("用本课表示“一只（鸟）”的词语补全，用假名作答。", "补一处 · 假名", "本课词 · 一只（鸟）"),
    ("用基本形补全“保护”，填假名。", "补一处 · 假名 · 基本形", "保护"),
    ("朋友问你是不是要当老师，你回答：嗯，要当。填入表示“成为”的本课动词（假名）（用词典形）。",
     "补一处 · 假名 · 词典形", "本课动词 · 成为\n朋友问你是不是要当老师，你回答：嗯，要当。"),
    ("拿着照片问田中：要看这个吗？填入表示“看”的本课动词（ます形，汉字或假名）。",
     "补一处 · 汉字或假名 · ます形", "本课动词 · 看\n拿着照片问田中：要看这个吗？"),
])
def test_native_single_gap_preserves_authored_form_and_meaning(task, cue, detail):
    from kanamemory.question_presentation import typed_gap_instruction, typed_gap_parts
    question = dict(kind="vocab_usage", prompt="ここで（　）。", task=task, input_mode="text",
                    practice=dict(reviewed=True, schema_version=1, task_family="vocab_usage"))
    assert typed_gap_parts(question) == ("ここで", "（　）", "。")
    view = (task, "ui", "", False)
    assert typed_gap_instruction(question, view) == (cue, "ui", detail, False)
    assert typed_gap_instruction(dict(question, practice={}), view) == view
    for unchanged in ((task, "ui", "已有提示", True), (task, "ui", "已有提示", False)):
        assert typed_gap_instruction(question, unchanged) == unchanged


@pytest.mark.parametrize("task", [
    "用本课表示“情况”的词补全（不用「とき」）。",
    "用本课表示“（风吹”的动词て形补全，用假名作答。",
    "用本课表示“吃”的单词的礼貌形补全，用假名作答。（不能用过去形）",
    "用本课表示“喝”的动词て形补全，用假名作答。然后重写整句。",
])
def test_unknown_gap_qualifications_stay_in_the_original_direction(task):
    from kanamemory.question_presentation import typed_gap_instruction
    q = dict(kind="vocab_usage", prompt="（　）です。", input_mode="text", task=task,
             practice=dict(reviewed=True, schema_version=1, task_family="vocab_usage"))
    view = (task, "ui", "", False)
    assert typed_gap_instruction(q, view) == view

@pytest.mark.parametrize("task,choice,expected", [
    ("用本课表示“车票”的单词补全，用假名作答。", False, ("かなで穴埋め", "车票")),
    ("用本课表示‘车票’的单词补全，可写汉字或假名。", False, ("穴埋め", "车票")),
    ('用本课表示"车票"的单词补全。', False, ("穴埋め", "车票")),
    ("填入表示“老师”的本课单词。", True, ("穴埋め", "老师")),
    ("用本课表示“吃”的单词补全，用假名作答。（用词典形）", False, ("かなで穴埋め", "吃 · 用词典形")),
    ("用本课表示“吃”的单词补全（用「〜ました」形），用假名作答。", False,
     ("かなで穴埋め", "吃 · 用「〜ました」形")),
    ("用本课表示“漂亮”的单词补全，用假名作答（不用「きれい」）。", False, ("かなで穴埋め", "漂亮 · 不用「きれい」")),
    ("用本课表示“一点”的单词补全，用假名作答（三个假名）。", False, ("かなで穴埋め", "一点 · 三个假名")),
    ("用本课表示“热”的单词补全，说现在的情况（非过去），可写汉字或假名。", False,
     ("穴埋め", "热 · 说现在的情况（非过去）")),
    ("用本课表示“合适”的单词补全，用礼貌体，非过去，可写汉字或假名。", False, ("穴埋め", "合适 · 用礼貌体 · 非过去")),
    # A choice question gives 穴埋め whatever the line says about the input.
    ("用本课表示“车票”的单词补全，用假名作答。", True, ("穴埋め", "车票")),
])
def test_the_reader_of_the_word_by_meaning_family(task, choice, expected):
    assert word_by_meaning_task(task, choice=choice) == expected


@pytest.mark.parametrize("task", [
    "填入表示“热”的い形容词（四个假名）。",      # another frame: shown as written
    "用本课表示“热”的单词补全（未闭合。",          # unbalanced brackets
    "用本课表示“热的单词补全。",                  # unmatched quote
    "补全句子。",
])
def test_a_task_that_fits_no_frame_is_not_read(task):
    assert word_by_meaning_task(task, choice=False) is None


def test_the_page_shows_the_cue_and_the_line_and_keeps_an_unread_task():
    question = {"kind": "vocab_usage", "prompt": "（　）を買いました。", "input_mode": "text", "answer": "きっぷ",
                "task": "用本课表示‘车票’的单词补全，用假名作答。（三个假名）"}
    view = question_presentation(question)
    assert (view["instruction"], view["folded_hint"], view["instruction_role"]) == (
        "かなで穴埋め", "车票 · 三个假名", "study")
    unread = {**question, "task": "填入表示“车票”的名词（两个假名）。"}
    assert question_presentation(unread)["instruction"] == unread["task"]
    chosen = {**question, "input_mode": "choice", "choices": ["きっぷ", "かさ"], "task": "填入表示“车票”的本课单词。"}
    assert question_presentation(chosen)["instruction"] == "穴埋め"


# R10

PRODUCTION = {"kind": "controlled_sentence_production", "prompt": "明日、学校へ（　）。", "answer": "行きます",
              "task": "补全句子：明天去学校。", "input_mode": "text"}


@pytest.mark.parametrize("kind", ["controlled_sentence_production", "grammar_transform", "targeted_correction"])
@pytest.mark.parametrize("task,hint", [("补全句子：明天去学校。", "明天去学校。"),
                                       ("按给定意思补全句子：明天去学校。", "明天去学校。")])
def test_a_production_question_with_one_gap_is_shown_as_a_cloze(kind, task, hint):
    question = {**PRODUCTION, "kind": kind, "task": task}
    view = question_presentation(question)
    gap = question["prompt"].index("（")
    assert (view["instruction"], view["folded_hint"], view["instruction_role"]) == ("穴埋め", hint, "study")
    assert view["target_spans"] == [{"start": gap, "end": gap + 3, "quote": "（　）"}]
    assert learning_text_role(question) == "study"


@pytest.mark.parametrize("prompt", ["明日、学校へ行きます。", "（　）、学校へ（　）。"])
def test_without_exactly_one_gap_the_presentation_is_unchanged(prompt):
    question = {**PRODUCTION, "prompt": prompt}
    assert gap_sentence_task(question) is None
    view = question_presentation(question)
    assert view["instruction"] == question["task"] and view["target_spans"] == []
    assert learning_text_role(question) == "ui"


def test_the_answer_and_judging_do_not_change():
    from kanamemory.learning_questions import grade_learning_answer
    question = {**PRODUCTION, "id": "q", "target_id": "grammar:synthetic:x", "accepted_answers": ["行きます"]}
    before = dict(question)
    assert grade_learning_answer(question, "行きます")["correct"] is True
    question_presentation(question)
    assert question == before


# R11

def test_whole_words_show_the_weekday_beside_the_answer_ni():
    assert not gloss_reveals("日曜日", "星期日", "にちようび", "に")


@pytest.mark.parametrize("surface,meaning,reading,value,japanese", [
    ("二", "二", "に", "に", True),               # read like the answer
    ("在", "在で", "", "で", True),               # the meaning holds the answer as a word
    ("学生", "学生", "がくせい", "学校", True),    # a kanji shared with a Japanese answer
    ("日曜日", "星期日", "にちようび", "星期日那天", False),  # its meaning inside a Chinese answer
])
def test_real_leaks_are_still_caught(surface, meaning, reading, value, japanese):
    assert gloss_reveals(surface, meaning, reading, value, japanese)


def test_a_chinese_answer_is_compared_by_its_words():
    assert not gloss_reveals("日曜日", "星期日", "にちようび", "那天", japanese=False)


def test_the_practice_display_test_uses_whole_words(monkeypatch):
    prompt = "日曜日（　）二人で行きます。"
    gloss = {"start": 0, "end": 3, "surface": "日曜日", "reading": "にちようび", "meaning": "星期日",
             "target_id": "word:synthetic:sunday"}
    leak = {"start": 6, "end": 7, "surface": "二", "reading": "に", "meaning": "二", "target_id": None}
    monkeypatch.setattr(learning_questions, "reviewed_practice_context",
                        lambda question: {"background_glosses": [gloss, leak]})
    question = {"kind": "grammar_cloze", "practice_source": "x", "prompt": prompt, "answer": "に",
                "accepted_answers": ["に"], "target_id": "grammar:synthetic:ni", "ability": "application",
                "practice": {"target_spans": []}}
    shown = question_support._practice_background_context(question)["background_glosses"]
    assert [part["surface"] for part in shown] == ["日曜日"]
    blocked = question_support._practice_background_context({**question, "answer": "日", "accepted_answers": ["日"]})
    assert blocked == {} or all(part["surface"] != "日曜日" for part in blocked["background_glosses"])


@pytest.mark.parametrize("kind,raw", [
    ("vocab_usage", {"prompt": "（　）を買いました。", "answer": "きっぷ", "accepted_answers": ["きっぷ"],
                     "input_mode": "text", "task": "用本课表示‘车票’的单词补全，用假名作答。（三个假名）"}),
    ("controlled_sentence_production", {"prompt": "明日、学校へ（　）。", "answer": "行きます", "input_mode": "text",
                                        "task": "补全句子：明天去学校。"}),
])
def test_with_a_fold_row_the_whole_line_under_the_cue_is_folded(monkeypatch, kind, raw):
    """J6M meeting 7: R9/R10 lines (X and its form hints) follow the overlay row's fold mark as one line."""
    from copy import deepcopy
    from kanamemory import content_caches
    from kanamemory.answer_policy import source as policy_source
    from kanamemory.learning_questions import template_fingerprint
    cid = "word:demo:kippu" if kind == "vocab_usage" else "grammar:demo:iku"
    lesson = {"id": cid, "family": "word" if kind == "vocab_usage" else "grammar", "title": "切符",
              "reading": "きっぷ", "revision": "r1", "abilities": ["understanding", "use"]
              if kind == "vocab_usage" else ["understanding", "application"]}
    rows = {}
    monkeypatch.setattr("kanamemory.learning_content.get_learning_item", lambda c: deepcopy(lesson) if c == cid else None)
    monkeypatch.setattr("kanamemory.learning_content.learning_item_view", lambda c: deepcopy(lesson) if c == cid else None)
    monkeypatch.setattr("kanamemory.learning_questions.question_template",
                        lambda item, question, **_: (item, deepcopy(raw)))
    monkeypatch.setattr(policy_source, "_OVERLAY", {"schema_version": 1, "items": {cid: {kind: rows}}})
    question = {"id": "q", "target_id": cid, "content_id": cid, "family": lesson["family"], "kind": kind,
                "variant": 0, "revision": "r1", "content_revision": "r1", **deepcopy(raw)}
    try:
        policy_source._LOCATED.clear()
        before = question_presentation(question)
        assert before["fold_hint"] is False and " · " in before["folded_hint"] or kind != "vocab_usage"
        rows[template_fingerprint(raw)] = {"fold": True}
        policy_source._LOCATED.clear()
        content_caches.clear_all()
        view = question_presentation(question)
        assert view["fold_hint"] is True and view["folded_hint"] == before["folded_hint"]
        assert view["instruction"] in {"かなで穴埋め", "穴埋め"}
    finally:
        policy_source._LOCATED.clear()
        content_caches.clear_all()


def test_grammar_meaning_vocab_usage_and_recall_boilerplate_cues_fold():
    g_quoted = {
        "kind": "grammar_meaning", "prompt": "私は学生です。",
        "task": "句中「です」在这句话里表达什么？", "answer": "礼貌肯定",
    }
    view = question_presentation(g_quoted)
    assert (view["instruction"], view["instruction_role"]) == ("意味", "study")
    assert view["target_spans"] == [{"start": 4, "end": 6, "quote": "です"}]

    # Without target_spans, word-focus grammar_meaning tasks must NOT collapse to bare 意味.
    assert question_presentation({
        "kind": "grammar_meaning", "prompt": "おやすみ。",
        "task": "这句话里的本课表达是什么意思？", "answer": "晚安",
    })["instruction"] == "这句话里的本课表达是什么意思？"
    assert question_presentation({
        "kind": "grammar_meaning", "prompt": "もう寝るね。おやすみ。",
        "task": "这句话里的本课表达是什么意思？", "answer": "晚安",
        "practice": {
            "schema_version": 1, "task_family": "grammar_in_context", "context_id": "c",
            "scaffold": "recognition",
            "target_spans": [{"start": 6, "end": 10, "quote": "おやすみ"}],
            "background_ids": [], "reviewed": True,
        },
    })["instruction"] == "意味"
    assert question_presentation({
        "kind": "grammar_meaning", "prompt": "音楽を聞きながら勉強します。",
        "task": "这句话的意思是？", "answer": "边听音乐边学习。",
    })["instruction"] == "文の意味"

    vm_whole = {
        "kind": "vocab_meaning", "prompt": "日本語の先生が来ました。",
        "task": "「先生」在本课中的意思是？", "answer": "老师",
        "practice": {
            "schema_version": 1, "task_family": "contextual_meaning", "context_id": "c",
            "scaffold": "recognition",
            "target_spans": [{"start": 0, "end": 12, "quote": "日本語の先生が来ました。"}],
            "background_ids": [], "reviewed": True,
        },
    }
    vm_view = question_presentation(vm_whole)
    assert (vm_view["instruction"], vm_view["instruction_role"]) == ("意味", "study")
    assert vm_view["target_spans"] == [{"start": 4, "end": 6, "quote": "先生"}]

    vu_read = {
        "kind": "vocab_usage", "prompt": "友達と食事をしました。", "task": "用假名写出标记词的读音。",
        "answer": "しょくじ", "input_mode": "text",
        "practice": {
            "schema_version": 1, "task_family": "contextual_reading", "context_id": "c",
            "scaffold": "retrieval", "target_spans": [{"start": 3, "end": 5, "quote": "食事"}],
            "background_ids": [], "reviewed": True,
        },
    }
    assert (question_presentation(vu_read)["instruction"],
            question_presentation(vu_read)["instruction_role"]) == ("読み", "study")

    assert question_presentation({
        "kind": "vocab_recall", "prompt": "漂亮",
        "task": "写出本课所学的单词基本形（な形容词），可用本课汉字写法或假名。",
        "answer": "きれい", "input_mode": "text",
    })["instruction"] == "基本形 · 漢字 / かな（な形容词）"

