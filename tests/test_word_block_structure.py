"""A narrow sentence-ending diagnostic is not a general Japanese order judge."""
from copy import deepcopy

import pytest

from kanamemory.word_blocks import SENTENCE_END_ERROR, reorder_blanks_left, reorder_filled_prompt, reorder_labels, structure_diagnostic


@pytest.mark.parametrize(("kind", "family", "task", "prompt"), [
    ("vocab_usage", "translation_wordbank", "", "猫来了。"),
    ("grammar_reorder", "sentence_reconstruction", "排成一句话。", "例：犬が来た。"),
])
def test_reviewed_sentence_without_a_fixed_first_chip_uses_every_position(kind, family, task, prompt):
    meta = dict(schema_version=1, scaffold="cued", task_family=family, reviewed=True,
                target_spans=[dict(quote=prompt, start=0, end=len(prompt))])
    q = dict(kind=kind, practice=meta, task=task, prompt=prompt,
             choices=["はい、", "はい、", "猫が来た。"], input_mode="reorder")
    assert reorder_blanks_left(q, []) == 3
    assert reorder_blanks_left(dict(q, answer="irrelevant"), [1, 0]) == 1
    assert reorder_blanks_left(q, [1, 0, 2]) == 0
    assert reorder_blanks_left(q, [1, 1]) is None
    for change in (dict(prompt_visible=False), dict(audio_only=True), dict(requires_audio=True),
                   dict(task="选一部分"), dict(choices=["猫", "　"]), dict(personal_rubric={"v": 1}),
                   dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, target_spans=[]))):
        assert reorder_blanks_left(dict(q, **change), [1]) is None


@pytest.mark.parametrize(("family", "task", "prompt", "choices"), [
    ("sentence_reconstruction", "排成一句话。", "＿＿ ＿＿ ＿＿", ["日", "です。", "日"]),
    ("sentence_reconstruction", "按自然语序排成一句话。", "今天去学校。", ["学校へ", "行きます。", "今日"]),
    ("form_reconstruction", "依次点击词块，拼出句子。", "五段动词読む去掉む，加んで。", ["ん", "読", "で"]),
    ("verb_group_order", "按给定的变形归类。", "五段 → 一段 → 不規則", ["着る　", "行く　", "する"]),
])
def test_reviewed_closed_layouts_count_positions_only(family, task, prompt, choices):
    from kanamemory.word_blocks import reorder_submit_notice

    end = 2 if task.startswith("按自然") else len(prompt)
    meta = dict(schema_version=1, reviewed=True, scaffold="cued", task_family=family, coverage_scope="focused",
                target_spans=[dict(start=0, end=end, quote=prompt[:end])])
    q = dict(kind="grammar_reorder", practice=meta, input_mode="reorder", prompt=prompt, task=task, choices=choices)
    assert reorder_blanks_left(q, []) == 3
    assert reorder_submit_notice(q, [2], compact=True) == "还差 2 块"
    assert reorder_blanks_left(dict(q, answer="irrelevant"), [0, 2]) == 1
    assert not reorder_submit_notice(q, [1, 2, 0])
    for change in (dict(prompt_visible=False), dict(audio_only=True), dict(requires_audio=True),
                   dict(task="选用部分词块。"), dict(choices=choices + ["別です。"]), dict(input_mode="multi_cloze"),
                   dict(personal_rubric={"v": 1}), dict(local_edit={"fields": ["choices"]}), dict(ai_generated=True),
                   dict(practice=dict(meta, task_family="optional")), dict(practice=dict(meta, target_spans=[])),
                   dict(practice=dict(meta, reviewed=False)), dict(practice=dict(meta, coverage_scope="other"))):
        assert reorder_blanks_left(dict(q, **change), [1]) is None


def test_public_blank_count_uses_indices_including_old_prefilled_drafts():
    q = {"input_mode": "reorder", "choices": ["です。", "はい、", "はい、"], "prompt": "はい、 ＿＿ ＿＿"}
    assert reorder_blanks_left(q, []) == 2
    assert reorder_blanks_left(q, [1]) == 2
    assert reorder_blanks_left(q, [2]) == 1
    assert reorder_blanks_left(q, [1, 2, 0]) == reorder_blanks_left(q, [2, 0]) == 0
    for used in (None, [1, 1], [3], [False], ["0"]):
        assert reorder_blanks_left(q, used) is None
    assert reorder_blanks_left(dict(q, prompt="排成一句话。"), [1]) is None


@pytest.mark.parametrize("change", [
    dict(prompt_visible=False), dict(audio_only=True), dict(has_hidden_transcript=True), dict(audio_text="ねこ"),
])
def test_unavailable_prompt_cannot_give_a_free_first_block_or_claim_one_is_shown(change):
    from kanamemory.learning_questions import grade_learning_answer, reorder_cue
    from kanamemory.question_instruction_ui import instruction_view

    q = dict(kind="grammar_reorder", input_mode="reorder", task="排成一句话。", choices=["です。", "猫"],
             prompt="猫 ＿＿", strict=True, answer="猫です。")
    assert reorder_cue(q) == "猫"
    assert grade_learning_answer(q, ["です。"])["correct"] is True
    hidden = dict(q, **change)
    assert reorder_cue(hidden) == ""
    assert "第一个词块已给出" not in instruction_view(hidden)[0]
    assert grade_learning_answer(hidden, ["です。"])["correct"] is not True
    assert grade_learning_answer(hidden, ["猫", "です。"])["correct"] is True


def test_older_positioned_cue_cannot_clip_the_last_block_and_undo_counts_use_positions():
    from kanamemory.word_blocks import reorder_undo_notice

    q = dict(input_mode="reorder", choices=["です。", "猫", "犬"], prompt="猫 ＿＿ ＿＿")
    labels = {"猫": "猫（ねこ）", "犬": "犬（いぬ）"}
    assert reorder_filled_prompt(q, ["犬", "猫", "です。"], labels=labels, used=[2, 1, 0]) == "原草稿 · 犬（いぬ）猫（ねこ）です。"
    assert reorder_undo_notice(q, [2, 1, 0]) == "句首已固定，请撤回 2 块"
    assert reorder_undo_notice(q, [2, 1]) == "句首已固定，请撤回 1 块"
    for used in ([1, 2], [2], [], None):
        assert not reorder_undo_notice(q, used)
    assert not reorder_undo_notice(dict(q, audio_only=True), [2, 1, 0])
    repeated = dict(q, choices=["です。", "猫", "猫"])
    assert not reorder_undo_notice(repeated, [2, 1, 0])
    assert reorder_filled_prompt(repeated, ["猫", "猫", "です。"], used=[2, 1, 0]) == "猫 猫 です。"
    assert reorder_filled_prompt(repeated, ["猫"], used=[2]) == "猫 猫 ＿＿"


def test_swapped_equal_chips_keep_the_printed_prefix_when_returning_a_block():
    from kanamemory.word_blocks import block_slots, can_undo_block, proposed_blocks

    q = dict(input_mode="reorder", choices=["です。", "猫", "猫"], prompt="猫 ＿＿ ＿＿")
    original = {"used": [2, 1], "parts": ["猫", "猫"], "answer": "猫猫", "translation_opened": True}
    assert block_slots(q["choices"], original, 1) == [2, None]
    assert not proposed_blocks(q["choices"], original, 1, fixed=1, action="return")
    updated = proposed_blocks(q["choices"], original, 2, fixed=1, action="return")
    assert updated == proposed_blocks(q["choices"], original, fixed=1)
    assert updated == dict(used=[1], parts=["猫"], answer="猫", translation_opened=True)
    assert not can_undo_block(updated["used"], 1)
    assert not proposed_blocks(q["choices"], updated, fixed=1)
    assert not proposed_blocks(q["choices"], {}, 1, fixed=1)
    assert proposed_blocks(q["choices"], updated, 2, fixed=1)["used"] == [1, 2]
    assert proposed_blocks(q["choices"], {"used": [2]}, fixed=1)["used"] == []
    assert original["used"] == [2, 1]


def test_sparse_slots_keep_identity_and_grade_in_visual_order():
    from kanamemory.word_blocks import block_slots, proposed_blocks, slot_segments

    choices = ["店員", "は", "人", "です。", "あの"]
    q = dict(prompt="店員 ＿＿ ＿＿、＿＿ ＿＿")
    draft = {"assisted": True, "translation_opened": True}

    def edit(index=None, action=None):
        return proposed_blocks(choices, draft, index, fixed=0, action=action)

    for index in (2, 4, 1, 3):
        draft = edit(index)
    draft = edit(2, "return")
    draft = edit(1, "return")
    assert not edit(1, "return") and not edit(3) and not edit(0)
    assert draft["block_slots"] == [None, 4, None, 3]
    assert list(slot_segments(q, draft["block_slots"], 0)) == [
        ("店員", None), ("", 0), ("", 1), ("、", None), ("", 2), ("", 3)]
    assert edit()["block_slots"] == [None, 4, None, None]
    assert block_slots(choices, {**draft, "block_slots": [3, None, 4, None]}, 0) == [4, 3, None, None]
    empty = edit(action="reset")
    assert empty == dict(assisted=True, translation_opened=True, used=[], answer="", parts=[], block_slots=[])
    draft = edit(1)
    assert draft["block_slots"] == [1, 4, None, 3]
    draft = edit(2)
    assert draft["used"] == [1, 4, 2, 3] and draft["answer"] == "はあの人です。"
    assert not draft["block_slots"]


def test_reorder_hides_no_chip_for_an_unavailable_stimulus_and_never_renders_its_text():
    for change in (dict(prompt_visible=False), dict(has_hidden_transcript=True), dict(audio_text="ねこ")):
        q = dict(input_mode="reorder", choices=["猫", "です。"], prompt="猫 ＿＿", **change)
        assert reorder_blanks_left(q, []) is None
        assert reorder_filled_prompt(q, []) == ""
    labels = {"猫": "猫（ねこ）"}
    shown = reorder_labels(["猫", "　", "\n", "です。"], labels)
    assert shown == {"猫": "猫（ねこ）", "　": "〔空格〕", "\n": "〔换行〕"}
    assert labels == {"猫": "猫（ねこ）"}


def question(blocks=None):
    blocks = blocks or ["庭で遊んでいる", "猫", "を見ました。"]
    return {"input_mode": "reorder", "choices": blocks, "answer": "".join(blocks),
            "accepted_answers": ["".join(blocks)], "strict": False,
            "practice": {"schema_version": 1, "task_family": "translation_wordbank", "reviewed": True}}


@pytest.mark.parametrize("legacy", [False, True])
def test_sentence_end_with_printed_first_chip_respects_the_original_response(legacy):
    q = question(["私は", "本を", "読みます。"])
    q.update(kind="grammar_reorder", prompt="私は ＿＿ ＿＿")
    q["practice"].update(task_family="sentence_reconstruction", scaffold="cued")
    prefix = "私は" if legacy else ""
    assert structure_diagnostic(q, prefix + "読みます。本を") == SENTENCE_END_ERROR
    assert not structure_diagnostic(q, prefix + "本を読みます。")
    assert not structure_diagnostic(q, prefix + "読みます。")
    assert not structure_diagnostic(q, "本を読みます。私は")
    for change in (dict(accepted_answers=["私は読みます。本を"]), dict(prompt_visible=False),
                   dict(retired_ambiguous_answers=["読みます。本を", "私は読みます。本を"]),
                   dict(assessment_blocked_reason="pending"), dict(audio_only=True)):
        assert not structure_diagnostic(dict(q, **change), prefix + "読みます。本を")


def test_misplaced_complete_sentence_end_is_diagnosed_without_mutation():
    q = question()
    frozen = deepcopy(q)
    assert structure_diagnostic(q, "猫を見ました。 庭で遊んでいる") == SENTENCE_END_ERROR
    assert structure_diagnostic(q, q["answer"]) is None
    assert q == frozen


@pytest.mark.parametrize("blocks", [
    ["私は", "図書館で", "本を読みます。"],
    ["私は", "本を", "読みました。"],
])
def test_unlisted_movable_arguments_are_not_marked_wrong(blocks):
    q = question(blocks)
    assert structure_diagnostic(q, blocks[1] + blocks[0] + blocks[2]) is None


def test_explicit_accepted_alternative_wins():
    q = question()
    other = q["choices"][1] + q["choices"][2] + q["choices"][0]
    q["accepted_answers"].append(other)
    assert structure_diagnostic(q, other) is None


@pytest.mark.parametrize("blocks", [
    ["雨です。", "今日は", "休みます。"],
    ["「雨です。", "」と", "言いました。"],
    ["（雨です。）", "今日は", "休みます。"],
    ["今日は", "雨", "です"],
    ["今日は", "雨です", "。"],
    ["今日は", "雨", "ですか？"],
    ["補足：今日は", "雨", "です。"],
    ["私は", "…", "読みました。"],
    ["あ", "あ", "です。"],
    ["あ", "ああ", "です。"],
])
def test_unproven_quotes_dialogue_duplicates_and_ambiguous_blocks_stay_unknown(blocks):
    q = question(blocks)
    assert structure_diagnostic(q, "".join(reversed(blocks))) is None


@pytest.mark.parametrize("answer", ["猫", "を見ました。", "猫を見ました。別の言葉", ""])
def test_partial_or_non_block_input_cannot_be_evidence_of_forgetting(answer):
    assert structure_diagnostic(question(), answer) is None


@pytest.mark.parametrize("field,value", [("input_mode", "text"), ("practice", {}),
    ("choices", ["あ"] * 13), ("answer", "別の正解。")])
def test_other_controls_and_malformed_contracts_are_not_reinterpreted(field, value):
    q = question()
    q[field] = value
    assert structure_diagnostic(q, "猫を見ました。庭で遊んでいる") is None
