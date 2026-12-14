"""Unit tests for CourseQueueService and context_support (Design 13 S7.7c)."""
from __future__ import annotations

from kanamemory.course_line.context_support import build_context_support_data
from kanamemory.course_line.queue import CourseQueueService
from support.learning_store_fixtures import START, item, question, stores


def test_course_queue_service_plans_queues_and_replaces(stores):
    store, learning = stores
    lesson = item(title="〜ている")
    learning.enroll(lesson, now=START)
    svc = CourseQueueService(store, learning)
    # No withdrawn items yet -> 0 exchanged
    assert svc.replace_withdrawn_questions() == 0
    # Prepare replacement returns None when nothing is blocked
    assert svc.prepare_replacement(question_ids=()) is None
    # Queueing with an explicit prebuilt plan appends to learning_store
    q = question(qid="q-svc-1")
    svc.queue_questions(
        lesson,
        plans_fn=lambda _item: [(None, q)],
    )
    assert learning.get_question("q-svc-1") is not None


def test_cue_reason_reaches_queued_snapshot_without_changing_review_state(stores, monkeypatch):
    from kanamemory import course_planning
    from support.learning_practice_policy_support import lesson, observed
    from support.learning_store_fixtures import ready

    store, learning = stores
    source = lesson()
    learning.enroll(source, now=START)
    ready(learning, source["id"])
    current = learning.get_item(source["id"])
    queue = CourseQueueService(store, learning)
    monkeypatch.setattr(learning, "practice_history", lambda *args: [observed(source, "grammar_cloze", 0)])
    before = learning.get_unit(source["id"], "application")
    plans = list(queue.question_plans(current, enabled_kinds=list(source["question_templates"])))
    (_, plan), = plans
    assert plan["selection_reason"] == "cued_step"
    queue.queue_questions(current, plans_fn=lambda _: plans)
    saved = learning.get_question(plan["id"])
    assert saved["selection_reason"] == "cued_step" and saved["result"] is None
    assert before == learning.get_unit(source["id"], "application")
    for reason in ("post_answer_reading_recheck", "unknown", None, []):
        snapshot = {}
        course_planning.carry_selection_reason({"selection_reason": reason}, snapshot)
        assert not snapshot


def test_non_typing_plans_and_previews_keep_the_same_enabled_kinds_and_old_settings(stores):
    from kanamemory import course_planning
    from kanamemory.answer_input import COURSE_NON_TYPING
    from support.learning_practice_policy_support import lesson
    from support.learning_store_fixtures import ready

    store, learning = stores
    source = lesson()
    learning.enroll(source, now=START)
    ready(learning, source["id"])
    saved = learning.get_item(source["id"])
    queue = CourseQueueService(store, learning)
    kinds = ["grammar_transform"]
    cache = {}
    def preview():
        return course_planning.preview_question_plans(
            cache, source["id"], lambda: saved, enabled_kinds=kinds, system_japanese_input=False,
            learning_store=learning, queries=store.queries)
    assert preview() and list(queue.question_plans(saved, enabled_kinds=kinds))
    store.set_setting(COURSE_NON_TYPING, True)
    assert preview() == [] and not list(queue.question_plans(saved, enabled_kinds=kinds))
    assert not course_planning.selectable_kinds(saved, "application", enabled_kinds=kinds,
                                               queries=store.queries, learning_store=learning)
    kinds.append("grammar_cloze")
    assert preview()[0].question["input_mode"] == "choice"
    assert preview() == list(queue.question_plans(saved, enabled_kinds=kinds))
    assert not list(learning.iter_pending_questions())


def test_non_typing_pauses_typed_draft_and_never_hides_a_submitted_result(stores):
    import pytest
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory.learning_questions import build_learning_question
    from support.learning_practice_policy_support import lesson
    from support.learning_store_fixtures import ready

    store, learning = stores
    source = lesson()
    learning.enroll(source, now=START)
    when = ready(learning, source["id"])
    q = build_learning_question(source, "grammar_transform", variant=0)
    learning.append_questions(q, now=when)
    learning.save_draft(q["id"], {"answer": "い", "presented": True})
    original = learning.get_question(q["id"])
    unit = learning.get_unit(source["id"], "application")
    store.set_setting(COURSE_NON_TYPING, True)
    kinds = ["grammar_transform", "grammar_cloze"]
    assert learning.current(kinds, now=when)["type"] == "disabled"
    assert not list(learning.dispatch_pending(kinds))
    assert len(list(learning.iter_pending_questions())) == 1
    assert learning.counts(kinds, now=when)["disabled"] == 1
    assert learning.counts(kinds, now=when)["paused_text"] == 1
    assert not learning.counts(["grammar_cloze"], now=when).get("paused_text")
    assert learning.early_head(source["id"], "application", now=when) is None
    with pytest.raises(ValueError, match="免键入"):
        learning.submit(q["id"], q["answer"], True, outcome="correct", now=when)
    assert learning.get_question(q["id"]) == original
    assert learning.get_unit(source["id"], "application") == unit
    store.set_setting(COURSE_NON_TYPING, False)
    assert learning.current(kinds, now=when)["draft"]["answer"] == "い"
    learning.submit(q["id"], q["answer"], True, outcome="correct", now=when)
    store.set_setting(COURSE_NON_TYPING, True)
    assert learning.current(kinds, now=when)["result"]["correct"] is True
    assert learning.counts(kinds, now=when)["disabled"] == 0
    assert not learning.counts(kinds, now=when).get("paused_text")


def test_retired_guide_input_never_blocks_a_formal_choice(stores):
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory.learning_questions import build_learning_question
    from support.learning_practice_policy_support import lesson

    store, learning = stores
    source = lesson()
    cid = source["id"]
    learning.enroll(source, now=START)
    learning.advance_instruction(cid, "intro_done", now=START)
    old = build_learning_question(source, "grammar_transform", guided=True, variant=0)
    learning.advance_instruction(cid, "guide", now=START, state={
        "guide_question": old, "guide_draft": {"answer": "い"}, "guide_answer": None})
    choice = build_learning_question(source, "grammar_cloze", variant=0)
    learning.append_questions(choice, now=START)
    store.set_setting(COURSE_NON_TYPING, True)
    kinds = ["grammar_transform", "grammar_cloze"]
    assert learning.current(kinds, now=START)["type"] == "instruction"
    counts = learning.counts(kinds, now=START)
    assert counts["instruction"] == 1 and counts["disabled"] == 0
    assert learning.get_item(cid)["checkpoint"]["guide_draft"] == {"answer": "い"}
    assert not learning.history(cid)


def test_future_home_counts_ignore_later_typing_only_lesson(stores):
    from datetime import timedelta
    from types import SimpleNamespace
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory.home.previews import course_preview
    from support.learning_practice_policy_support import lesson, raw
    from support.learning_store_fixtures import ready

    store, learning = stores
    for day in (1, 2):
        source = lesson()
        source["id"] += f":day{day}"
        if day == 2:
            source["question_templates"]["grammar_cloze"] = [raw("door", mode="text")]
        learning.enroll(source, now=START)
        ready(learning, source["id"])
        with store._db:
            store._db.execute("UPDATE learning_unit SET due_at_utc=? WHERE content_id=?",
                              ((START + timedelta(days=day)).isoformat(), source["id"]))
    def preview():
        with learning.read_operation(now=START + timedelta(minutes=5)) as projection:
            return course_preview(store, learning, course_kinds=lambda: ["grammar_cloze"],
                                  costs=lambda: SimpleNamespace(plan_preview=dict), projection=projection)[0]
    before = preview()
    assert before["waiting"] == 2
    store.set_setting(COURSE_NON_TYPING, True)
    assert preview() == {**before, "waiting": 1}
    store.set_setting(COURSE_NON_TYPING, False)
    assert preview() == before


def test_build_context_support_data_filters_probe_and_formats_glosses(stores, monkeypatch):
    from kanamemory import question_support

    store, learning = stores
    q = {
        "id": "q1",
        "kind": "grammar_meaning",
        "target_id": "word:target",
        "prompt": "本を読む",
        "context_hint": "日常对话",
        "background_glosses": [
            {"target_id": "word:target", "surface": "本", "meaning": "书", "start": 0, "end": 1},
            {"target_id": "word:other", "surface": "読む", "meaning": "读", "start": 2, "end": 4},
        ],
    }
    monkeypatch.setattr(question_support, "learning_question_display", lambda question: question)
    normal = build_context_support_data(store, learning, q, known=set(), probe=False)
    assert normal.context_hint == "日常对话"
    assert normal.gloss_text == "本：书 · 読む：读"
    assert normal.gloss_study_ranges == ((0, 1), (6, 8))

    probed = build_context_support_data(store, learning, q, known=set(), probe=True)
    assert probed.gloss_text == "読む：读"
    assert probed.gloss_study_ranges == ((0, 2),)
