"""Tests for targeted_correction local-slot splice grading (C2) and non-aligned partial refusal (C1)."""
from __future__ import annotations

from types import SimpleNamespace

from kanamemory.answer_input_ui import _input_placeholder, prepare_submission
from kanamemory.answer_result_ui import known_wrong_note
from kanamemory.course_line.answer import CourseAnswering
from kanamemory.course_line.answer_model import AnswerSession, Graded, Refused
from kanamemory.learning_questions import correction_partial_refusal, grade_learning_answer
from kanamemory.question_kinds.grammar_production import (
    CORRECTION_CUE,
    CORRECTION_LOCAL_CUE,
    PARTIAL_CORRECTION_REFUSAL,
    correction_slot,
)
from kanamemory.question_presentation import prominent_instruction, question_presentation


def _aligned_question(*, strict: bool = True, prompt: str = "昨日、公園で友達に会います。",
                      span_text: str = "会います", answer: str = "昨日、公園で友達に会いました",
                      accepted=None, known_wrong=None, task: str = "只修正标出部分，写完整句子。"):
    start = prompt.index(span_text)
    end = start + len(span_text)
    return {
        "id": "q:tc:aligned",
        "target_id": "grammar:verb:mashita",
        "family": "grammar",
        "domain": "grammar",
        "kind": "targeted_correction",
        "input_mode": "text",
        "prompt": prompt,
        "task": task,
        "answer": answer,
        "accepted_answers": list(accepted or [answer, "きのう、こうえんでともだちにあいました"]),
        "known_wrong": list(known_wrong if known_wrong is not None else [prompt.rstrip("。")]),
        "strict": strict,
        "feedback": "过去动作要用ました。",
        "practice": {
            "schema_version": 1,
            "task_family": "targeted_correction",
            "context_id": "ctx:tc:1",
            "scaffold": "retrieval",
            "target_spans": [{"start": start, "end": end, "quote": span_text}],
            "background_ids": [],
            "reviewed": True,
        },
    }


def test_correction_recall_keeps_dialogue_and_refuses_unproven_or_hidden_content():
    from kanamemory.course_line.gap_feedback import correction_recall
    q = _aligned_question(prompt="A：いつですか。\nB：昨日、公園で友達に会います。")
    check = correction_recall(q)
    assert check.original == "A：いつですか。\nB：昨日、公園で友達に【会います】。"
    assert check.example == "A：いつですか。\nB：昨日、公園で友達に【会いました】。"
    assert correction_recall(dict(q, answer="昨日公園で友達に会いました")) == check
    punctuation = _aligned_question(prompt="このかばんは、値段わりに、すぐ壊れました。", span_text="値段わりに",
                                     answer="このかばんは値段のわりにすぐ壊れました")
    assert correction_recall(punctuation).example == "このかばんは、【値段のわりに】、すぐ壊れました。"
    for change in (dict(guided=True), dict(prompt_visible=False), dict(audio_text="hidden"),
                   dict(answer="昨日、友達に会いました"), dict(answer="昨日、公園で友達に会います"),
                   dict(practice=dict(q["practice"], reviewed=False)),
                   dict(practice=dict(q["practice"], target_spans=q["practice"]["target_spans"] * 2))):
        assert correction_recall(dict(q, **change)) is None
    assert correction_recall(_non_aligned_question()) is None


def _non_aligned_question(*, strict: bool = False, prompt: str = "公園を本を読みます。",
                          answer: str = "公園で本を読みます"):
    return {
        "id": "q:tc:nospan",
        "target_id": "grammar:particle_de:location",
        "family": "grammar",
        "domain": "grammar",
        "kind": "targeted_correction",
        "input_mode": "text",
        "prompt": prompt,
        "task": "只修正标出部分，写完整句子。",
        "answer": answer,
        "accepted_answers": [answer, "こうえんでほんをよみます"],
        "known_wrong": [prompt.rstrip("。")],
        "strict": strict,
        "feedback": "动作发生的场所用で。",
    }


def test_c2_single_line_local_and_full_answers_and_cue_placeholder():
    q = _aligned_question()
    slot = correction_slot(q)
    assert slot == ("昨日、公園で友達に", "会います", "。")

    pres = question_presentation(q)
    assert pres["instruction"] == CORRECTION_LOCAL_CUE
    assert prominent_instruction(pres["instruction"]) is True
    assert "高亮部分或完整句子" in _input_placeholder(q, native=False)
    assert "高亮部分或完整句子" in _input_placeholder(q, native=True)
    assert "高亮部分或完整句子" in _input_placeholder(q, native=True, group="罗马音")

    # Full sentence and local-only correction both pass.
    assert grade_learning_answer(q, "昨日、公園で友達に会いました")["correct"] is True
    assert grade_learning_answer(q, "会いました")["correct"] is True
    assert grade_learning_answer(q, "会いました。")["correct"] is True
    # Katakana script fold on local kana fix also passes.
    q_kana = _aligned_question(prompt="今、雨が降るいます。", span_text="降るいます", answer="今、雨が降っています",
                               accepted=["今、雨が降っています", "いま、あめがふっています"])
    assert grade_learning_answer(q_kana, "降っています")["correct"] is True
    assert grade_learning_answer(q_kana, "降ッテイマス")["correct"] is True

    # Unchanged highlighted wrong span splices into known_wrong -> incorrect.
    unchanged = grade_learning_answer(q, "会います")
    assert unchanged["status"] == "incorrect"
    assert unchanged["correct"] is False
    # Wrong local conjugation under strict=True -> incorrect; under strict=False -> unresolved.
    assert grade_learning_answer(q, "会いません")["status"] == "incorrect"
    q_loose = _aligned_question(strict=False)
    assert grade_learning_answer(q_loose, "会いません")["status"] == "unresolved"
    # Even on strict=False, submitting unchanged wrong fragment hits known_wrong -> incorrect.
    assert grade_learning_answer(q_loose, "会います")["status"] == "incorrect"


def test_standard_correction_instruction_follows_local_grading_and_keeps_unknown_restrictions():
    from copy import deepcopy
    from kanamemory.question_instruction_ui import instruction_view

    task = "找出句中标出部分的错误并改正，输入改正后的完整日语句子。"
    q = _aligned_question(task=task)
    original = deepcopy(q)
    assert instruction_view(q)[0] == CORRECTION_LOCAL_CUE
    assert grade_learning_answer(q, "会いました")["correct"]
    assert grade_learning_answer(q, q["answer"])["correct"]
    assert q == original
    unaligned = dict(q, answer="昨日は友人と話しました", accepted_answers=["昨日は友人と話しました"])
    assert correction_slot(unaligned) is None
    assert instruction_view(unaligned)[0] == CORRECTION_CUE
    assert "高亮部分或" not in _input_placeholder(unaligned, native=True)
    extra = task + "必须保留称呼。"
    assert instruction_view(dict(q, task=extra))[0] == extra


def test_correction_verb_scope_is_preserved_with_and_without_a_local_slot():
    from kanamemory.question_control_help import control_help, instruction_view

    q = _aligned_question(task="只修正标出的动词，写完整句子。")
    assert instruction_view(dict(q, practice={}))[0] == q["task"]
    unaligned = dict(q, answer="昨日は友人と話しました", accepted_answers=["昨日は友人と話しました"])
    for form, expected in ((q, CORRECTION_LOCAL_CUE), (unaligned, CORRECTION_CUE)):
        cue = instruction_view(form)[0]
        assert cue == expected + "（只改动词）"
        assert instruction_view(form)[1] == "ui"
        assert control_help(form, cue)
    assert grade_learning_answer(q, "会いました")["correct"]
    assert grade_learning_answer(q, q["answer"])["correct"]


def test_c2_dialogue_line_and_punctuation_differences_align_and_grade():
    q = _aligned_question(
        prompt="A：明日、図書館に行きますか。\nB：いいえ、明日は行きます。",
        span_text="行きます",
        answer="いいえ、明日は行きません",
        accepted=["いいえ、明日は行きません", "いいえ明日はいきません"],
        task="只修正标出部分，写出B的完整句子。",
    )
    # Use the second occurrence of 行きます (on line B).
    b_start = q["prompt"].rindex("行きます")
    q["practice"]["target_spans"] = [{"start": b_start, "end": b_start + 4, "quote": "行きます"}]

    slot = correction_slot(q)
    assert slot == ("いいえ、明日は", "行きます", "。")
    assert question_presentation(q)["instruction"] == "改错 · 修正B的高亮处或写完整句子"
    assert grade_learning_answer(q, "行きません")["correct"] is True
    assert grade_learning_answer(q, "いいえ、明日は行きません")["correct"] is True

    # Comma differences between prompt and answer align via normalized prefix/suffix.
    q_comma = _aligned_question(
        prompt="最近、どんどん暑くなっていきました。",
        span_text="なっていきました",
        answer="最近どんどん暑くなってきました",
        accepted=["最近どんどん暑くなってきました"],
    )
    assert correction_slot(q_comma) is not None
    assert grade_learning_answer(q_comma, "なってきました")["correct"] is True
    assert grade_learning_answer(q_comma, "最近どんどん暑くなってきました")["correct"] is True


def test_c2_kana_local_fix_for_kanji_span_grades_correct_via_reading_forms(monkeypatch):
    from kanamemory import learning_questions as lq
    from kanamemory import result_readings

    # Demo content packs have no "財布" dictionary entry; supply deterministic spans so the
    # reading_form_answers splice path is verified identically on demo and full packs.
    monkeypatch.setattr(lq, "_READING_FORMS", {})
    monkeypatch.setattr(
        result_readings,
        "annotation_reader",
        lambda _q: (lambda text: [(0, 2, "さいふ"), (3, 4, "お")] if text == "財布が落ちました" else []),
    )
    q = _aligned_question(
        prompt="A：何か落ちましたよ。\nB：財布を落ちました。",
        span_text="財布を",
        answer="財布が落ちました",
        accepted=["財布が落ちました", "さいふがおちました"],
        known_wrong=["財布を落ちました"],
    )
    assert correction_slot(q) == ("", "財布を", "落ちました。")
    assert grade_learning_answer(q, "財布が")["correct"] is True
    # Built-in kana keypad user typing kana-only local correction must also pass!
    assert grade_learning_answer(q, "さいふが")["correct"] is True
    assert grade_learning_answer(q, "財布を")["correct"] is False


def test_c2_explicit_raw_known_wrong_and_spliced_overlay_feedback(monkeypatch):
    from kanamemory.answer_policy import overlay as ans_ov

    q = _aligned_question(
        prompt="私は日本語が勉強します。",
        span_text="日本語が",
        answer="私は日本語を勉強します。",
        accepted=["私は日本語を勉強します。", "わたしはにほんごをべんきょうします。"],
        known_wrong=["私は日本語が勉強します"],
    )
    policy = ans_ov.effective(
        q,
        {"known_wrong": [{"answer": "私は日本語が勉強します", "feedback": "宾语不能用が。"}]},
    )
    # Submitting unchanged local wrong span triggers spliced known_wrong overlay feedback.
    res = grade_learning_answer(q, "日本語が", policy=policy)
    assert res["status"] == "incorrect"
    assert "宾语不能用が。" in res["message"]

    monkeypatch.setattr(
        "kanamemory.answer_policy.source.known_wrong_feedback",
        lambda _q, text: "宾语不能用が。" if text.rstrip("。") == "私は日本語が勉強します" else "",
    )
    assert known_wrong_note(q, {"correct": False, "answered_text": "日本語が"}) == "宾语不能用が。"


def test_c1_non_aligned_short_partial_refused_before_grading_and_short_answers_allowed():
    q = _non_aligned_question(strict=True)
    assert correction_slot(q) is None
    assert question_presentation(q)["instruction"] == CORRECTION_CUE
    assert "修改后的完整句子" in _input_placeholder(q, native=False)

    # Short fragment on a long non-aligned sentence is refused before grading.
    assert correction_partial_refusal(q, "で") == PARTIAL_CORRECTION_REFUSAL
    assert correction_partial_refusal(q, "公園で") == PARTIAL_CORRECTION_REFUSAL
    # Full sentence (correct or wrong) is NOT refused.
    assert correction_partial_refusal(q, "公園で本を読みます") is None
    assert correction_partial_refusal(q, "公園を本を読みます") is None

    # UI prepare_submission refuses partial input cleanly with near-field note, never penalizing.
    status = SimpleNamespace(text="")
    notes = []
    field = SimpleNamespace(refusal_note=notes.append)
    ok, _ = prepare_submission(q, "で", status, revealed=False, field=field)
    assert ok is False
    assert status.text == PARTIAL_CORRECTION_REFUSAL
    assert notes == [PARTIAL_CORRECTION_REFUSAL]
    # Revealed bypasses refusal.
    ok_rev, _ = prepare_submission(q, "", status, revealed=True, field=field)
    assert ok_rev is True

    # CourseAnswering.grade refuses partial input before calling grade_learning_answer.
    answering = CourseAnswering(None, None, fair_new=lambda: False, early_submit=lambda _qid: {}, record_error=lambda *a: None)
    session = AnswerSession(question=q)
    refused = answering.grade(session, "公園で", revealed=False)
    assert isinstance(refused, Refused)
    assert refused.message == PARTIAL_CORRECTION_REFUSAL
    graded = answering.grade(session, "公園で本を読みます", revealed=False)
    assert isinstance(graded, Graded)
    assert graded.result["correct"] is True

    # Short canonical answers like 飲むて -> 飲んで must NEVER be refused.
    short_q = _non_aligned_question(prompt="飲むて", answer="飲んで")
    short_q["accepted_answers"] = ["飲んで", "のんで"]
    assert correction_partial_refusal(short_q, "んで") is None
    assert correction_partial_refusal(short_q, "飲んで") is None
    assert grade_learning_answer(short_q, "飲んで")["correct"] is True
