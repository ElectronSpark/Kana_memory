"""Compatible practice editions must not rewrite teaching or grant arbitrary assessment."""
from copy import deepcopy
from datetime import timedelta

import pytest

from kanamemory import course_practice_source as source, learning_questions as questions
from kanamemory.course_line.answer import CourseAnswering
from kanamemory.course_line.answer_model import AnswerSession
from kanamemory.course_line.queue import CourseQueueService
from kanamemory.course_line.refresh import plan_refresh, apply_refresh
from kanamemory.learning_practice_policy import select_practice_plan
from kanamemory.material_review import item_fingerprint
from kanamemory.progress_backup import export_backup, inspect_backup
from support.learning_practice_policy_support import CID, lesson, observed, raw
from support.learning_store_fixtures import START, ready, stores  # noqa: F401


@pytest.fixture
def editions(monkeypatch):
    old = lesson()
    fresh = deepcopy(old)
    fresh["revision"] = "test-v2"
    fresh["question_templates"]["grammar_cloze"] = [raw("new"), raw("second")]
    old_id = item_fingerprint(old)
    history = {old_id: {"item_revision": old["revision"], "item_fingerprint": old_id, "templates": {}}}
    binding = {"item_revision": fresh["revision"], "item_fingerprint": item_fingerprint(fresh),
               "templates": {}, "history": history}
    monkeypatch.setattr(source.learning_content, "learning_item_view", lambda cid: fresh if cid == CID else None)
    monkeypatch.setattr(questions, "_PRACTICE", {"schema_version": 1, "items": {CID: binding}})
    return old, fresh


def test_retirement_checks_the_verified_question_edition(editions, monkeypatch):
    old, fresh = editions
    q = questions.build_learning_question(fresh, "grammar_cloze", variant=0)
    q["enrolled_revision"] = old["revision"]
    # Simulate a hash on the historical retirement list, with a reviewed
    # exercise in the current edition. Only a verified contract can keep it.
    key = questions._template_fingerprint(fresh["question_templates"]["grammar_cloze"][0])
    monkeypatch.setattr(questions, "_retired_template_hashes", lambda *args: {key})
    monkeypatch.setattr(questions, "retired_practice_variants", lambda *args: frozenset())
    q["practice_source"] = dict(q.get("practice_source") or {}, template_sha256=key,
                                item_fingerprint=item_fingerprint(fresh))
    assert not questions.retired_queued_question(old, q)
    assert questions.retired_queued_question(old, dict(q, enrolled_revision="other"))


def complete(learning, old):
    learning.enroll(old, now=START)
    now = ready(learning, CID)
    q = questions.build_learning_question(old, "grammar_cloze", variant=0)
    q["id"] = "reviewed"
    learning.append_questions(q, now=now)
    learning.submit(q["id"], q["answer"], correct=True, now=now)
    learning.finalize(q["id"], rating=3, now=now)
    return now + timedelta(days=10)


@pytest.mark.parametrize("refresh", [False, True])
def test_new_exercises_use_existing_unit_and_keep_previous_answers(stores, editions, refresh):
    store, learning = stores
    old, fresh = editions
    now = complete(learning, old)

    def frozen():
        return [tuple(store._db.execute(sql).fetchone()) for sql in (
            "SELECT * FROM learning_content", "SELECT * FROM learning_question WHERE question_id='reviewed'",
            "SELECT * FROM learning_unit", "SELECT * FROM learning_event")]

    previous = frozen()
    if refresh:
        q = questions.build_learning_question(old, "grammar_cloze", variant=2)
        q["id"] = "unseen"
        learning.append_questions(q, now=now)
        revision = store.read_revision()
        changes = plan_refresh(learning, ["grammar_cloze"], now=now)
        assert len(changes) == 1
        assert apply_refresh(learning, changes, expected_revision=revision, now=now)
    else:
        service = CourseQueueService(store, learning)
        service.queue_questions(learning.get_item(CID),
                                plans_fn=lambda item: service.question_plans(item, enabled_kinds=["grammar_cloze"]))
    assert frozen() == previous
    qid = store._db.execute("SELECT question_id FROM learning_question WHERE status='pending'").fetchone()[0]
    question = learning.get_question(qid)
    assert question["enrolled_revision"] == old["revision"]
    assert question["revision"] == fresh["revision"]
    assert question["prompt"] in {t["prompt"] for t in fresh["question_templates"]["grammar_cloze"]}
    assert question["assessment"]["assessment_eligible"]
    response = questions.grade_learning_answer(question, question["answer"])
    answer = learning.submit(qid, question["answer"], correct=response["correct"], now=now)
    assert answer["assessment"]["settlement_channel"] == "formal"
    service = CourseAnswering(learning, store, fair_new=lambda: False, early_submit=lambda _: {},
                              record_error=lambda *args: None)
    session = AnswerSession(question=question, state={})
    assert service.hint_item(session)["revision"] == fresh["revision"]
    session, _ = service.feedback(session, answer)
    assert session.feedback_view[1]["outcome"] == "correct"
    assert learning.finalize(qid, rating=3, now=now)["scheduled"]
    assert learning.get_unit(CID, "application")["review_count"] == 2
    inspect_backup(store, export_backup(store))


@pytest.mark.parametrize("fields", [
    {"stage": "guide"}, {"personal_revision": "my-edit"}, {"ai_generated": True},
    {"reading": "changed"}, {"meaning": "other sense"}, {"revision": "unregistered"},
    {"depends_on": ["grammar:other"]}, {"instruction": {"rule": "different"}},
    {"enrolled_abilities": ["application", "listening"]},
])
def test_no_implicit_upgrade_of_unrelated_or_protected_lesson(editions, fields):
    old, _ = editions
    item = dict(old, enrolled_abilities=old["abilities"], stage="done")
    item.update(fields)
    assert source.for_planning(item) is item


def test_new_revision_marker_alone_does_not_qualify_a_question(stores, editions):
    store, learning = stores
    old, fresh = editions
    now = complete(learning, old)
    q = questions.build_learning_question(fresh, "grammar_cloze", variant=0)
    for overrides in ({}, {"answer": "wrong", "enrolled_revision": old["revision"]},
                      {"enrolled_revision": "unknown"}, {"enrolled_revision": old["revision"], "feedback": "fake"}):
        forged = dict(q, **overrides)
        with pytest.raises(ValueError, match="revision differs"):
            learning.append_questions(forged, now=now)
    assert not learning.queued_questions(CID)


def test_new_practice_retains_previous_independent_successes(editions):
    old, fresh = editions
    history = [observed(old, "grammar_cloze", n) for n in (0, 1)]
    plan = select_practice_plan(fresh, "application", list(fresh["question_templates"]),
                                {"enrolled_revision": old["revision"]}, history)
    assert plan["input_mode"] == "text"
