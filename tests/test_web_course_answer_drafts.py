"""Exercise the Web handlers against the shared course draft and judging rules."""
from __future__ import annotations

from copy import deepcopy
from inspect import getclosurevars
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import multi_cloze
from kanamemory.course_line.answer import CourseAnswering
from kanamemory.course_line.answer_model import Busy
from kanamemory.web import handlers_course
from support.multi_cloze_support import question as cloze_question


@pytest.fixture
def web_question(monkeypatch):
    answers = {}
    drafts = {}
    questions = {}
    actions = {}
    reads = Mock(return_value={})
    store = SimpleNamespace(get_setting=reads)
    runtime = SimpleNamespace(
        store=store,
        platform=SimpleNamespace(capabilities=SimpleNamespace(viewport_width=420, font_scale=1), tts_ready=False),
    )
    shell = SimpleNamespace(payload={}, register_action=lambda key, handler: actions.update({key: handler}),
                            set_draft_flusher=Mock(), toast=Mock())

    def navigate(_runtime, _page, _title, payload, **_kwargs):
        shell.payload = payload

    shell.navigate = navigate

    def save_draft(question_id, draft, *, return_question=True):
        saved = {**drafts.get(question_id, {}), **deepcopy(draft)}
        multi_cloze.validate_draft(questions[question_id], saved)
        drafts[question_id] = saved
        return {"status": "pending", "draft": saved} if return_question else None

    runtime.learning_store = SimpleNamespace(save_draft=save_draft)
    answering = CourseAnswering(runtime.learning_store, store, fair_new=lambda: True,
                               early_submit=lambda _: {}, enabled_kinds=lambda: (), record_error=lambda *_: None)
    answering.known_ids = frozenset
    answering.item = lambda _: {"title": "课程标题"}
    answering.system_japanese = lambda: False

    def record(session, answer, grade):
        answers[session.question["id"]] = (answer, grade)
        return Busy()  # The existing record call is the boundary of this adapter test.

    answering.record = record
    monkeypatch.setattr(handlers_course, "_course_answering", lambda _: answering)
    monkeypatch.setattr(handlers_course, "build_context_support_data", lambda *_args, **_kwargs: SimpleNamespace(
        rule_hints=({"title": "课程规则"},), context_hint="场景提示", gloss_text="学校：学校"))
    handlers_course.register_course_handlers(shell)
    course_head = getclosurevars(actions["continue.run"]).nonlocals["_handle_course_head"]

    def open_question(q):
        questions[q["id"]] = q
        assert course_head(runtime, {"type": "question", "question": q, "draft": drafts.get(q["id"], {})})
        assert drafts[q["id"]]["presented"] is True

    def flush(data):
        return shell.set_draft_flusher.call_args.args[0](runtime, "course_answer", data)

    def action(name, **params):
        return actions[name](runtime, params)

    return SimpleNamespace(open=open_question, flush=flush, action=action, shell=shell,
                           answers=answers, drafts=drafts)


def test_multi_cloze_restores_partial_draft_and_submits_saved_answer(web_question):
    w = web_question
    q = cloze_question()
    w.open(q)
    assert w.shell.payload["cloze_values"] == ["", ""]
    assert w.shell.payload["context_hint"] == "场景提示"
    assert w.flush({"question_id": q["id"], "cloze_values": ["は", ""]})
    assert w.drafts[q["id"]]["answer"] == ""
    assert w.drafts[q["id"]][multi_cloze.STATE_KEY]["values"] == {"slot1": "は"}
    w.open(q)
    assert w.shell.payload["cloze_values"] == ["は", ""]
    w.action("course.submit")
    assert q["id"] not in w.answers

    # Disallow a value from another gap or an unrelated question silently retrying an old draft.
    with pytest.raises(ValueError):
        w.flush({"cloze_values": ["へ", ""]})
    assert w.flush({"question_id": "question-already-left", "cloze_values": ["も", ""]})
    assert w.shell.payload["cloze_values"] == ["は", ""]
    assert w.flush({"cloze_values": ["は", "に"]})
    w.open(q)
    assert w.shell.payload["cloze_values"] == ["は", "に"]
    w.action("course.submit")
    answer, graded = w.answers[q["id"]]
    assert answer == multi_cloze.encode_answer(["は", "に"])
    assert graded.outcome == "correct"


def _reorder_question():
    return {
        "id": "course-reorder-test", "kind": "grammar_reorder", "input_mode": "reorder",
        "target_id": "grammar:reorder:test", "prompt": "＿＿＿＿", "task": "词块重排。",
        "choices": ["は", "私", "は"], "answer": "私はは", "accepted_answers": ["私はは"],
        "feedback": "重排结果。", "strict": True,
    }


def test_web_reorder_restores_distinct_indices_undo_and_server_side_answer(web_question):
    w = web_question
    q = _reorder_question()
    w.open(q)
    for index in (1, 2, 0):
        w.action("course.word_block", index=index)
    assert w.shell.payload["selected_indices"] == [1, 2, 0]
    assert w.shell.payload["parts"] == ["私", "は", "は"]
    w.action("course.word_block")
    assert w.shell.payload["selected_indices"] == [1, 2]
    w.flush({"answer": ""})
    w.open(q)
    assert w.shell.payload["selected_indices"] == [1, 2]
    w.action("course.word_block", index=0)
    w.action("course.submit")
    answer, graded = w.answers[q["id"]]
    assert answer == "私はは"
    assert graded.outcome == "correct"


def test_cued_reorder_uses_shared_action_and_keeps_prefilled_block_out_of_draft(web_question):
    w = web_question
    q = {**_reorder_question(), "prompt": "私＿＿＿＿ ＿＿＿＿", "task": "把下面的词块排列成日语句子。"}
    w.open(q)
    assert w.shell.payload["instruction"]
    assert w.shell.payload["reorder_cue_index"] == 1
    w.action("course.word_block", index=1)
    assert w.shell.payload["selected_indices"] == []
    for index in (0, 2):
        w.action("course.word_block", index=index)
    w.action("course.submit")
    assert w.answers[q["id"]][1].outcome == "correct"


def test_web_listening_question_keeps_transcript_off_visible_prompt(web_question):
    w = web_question
    q = {**_reorder_question(), "input_mode": "choice", "kind": "grammar_audio_meaning",
         "prompt": "妹は学校に行きます。", "task": "听完后选择句意。", "audio_text": "妹は学校に行きます。"}
    w.open(q)
    assert w.shell.payload["prompt"] == ""
    assert w.shell.payload["prompt_segments"] == []
    assert w.shell.payload["target_spans"] == []
    assert w.shell.payload["target_title"] == "课程练习"
    assert w.shell.payload["instruction"] == q["task"]
    assert w.shell.payload["context_hint"] == ""
    assert w.shell.payload["gloss_text"] == ""
    assert w.shell.payload["rule_hints"] == []


def test_web_sentence_reading_names_the_marked_text_without_printing_the_answer(web_question):
    w = web_question
    q = {
        "id": "reading-with-focus", "kind": "vocab_reading", "target_id": "local:word:dog",
        "input_mode": "text", "prompt": "犬が寝ました。",
        "task": "只写句中「犬」在本课中的假名读法，不必写整句。",
        "answer": "いぬ",
    }
    w.open(q)
    assert w.shell.payload["instruction"] == "读音 · 「犬」的假名"
    assert w.shell.payload["target_spans"] == [{"start": 0, "end": 1, "quote": "犬"}]
    assert w.shell.payload["answer"] == ""
