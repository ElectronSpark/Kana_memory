"""The first answer to a course question is the one that counts, whatever is submitted afterwards."""
from datetime import timedelta

import pytest

from support.synthetic_course import ABILITY, NOW, add, course, question  # noqa: F401


def saved(learning, qid):
    row, = learning._db.execute("SELECT result_json FROM learning_question WHERE question_id=?", (qid,))
    return row[0]


def test_resubmitting_a_missed_question_as_correct_changes_nothing(course):
    add(course, "A")
    qid = question("A")["id"]
    first = course.submit(qid, "no", False, now=NOW)
    assert (first["outcome"], first["correct"]) == ("incorrect", False)
    before = saved(course, qid)

    for later in (NOW, NOW + timedelta(seconds=5)):
        again = course.submit(qid, "yes", True, now=later)
        assert again == first and again["answered_text"] == "no"
    assert saved(course, qid) == before

    # The miss still decides the review, even when the caller asks for the best rating.
    event = course.finalize(qid, 4, now=NOW + timedelta(seconds=10))
    assert event["scheduled"] and event["rating"] == 1
    assert (event["answer"]["outcome"], event["answer"]["answered_text"]) == ("incorrect", "no")
    row, = course._db.execute("SELECT rating,outcome FROM learning_event WHERE question_id=?", (qid,))
    assert tuple(row) == (1, "incorrect")


def test_resubmitting_after_settlement_changes_neither_answer_nor_schedule(course):
    add(course, "A")
    qid = question("A")["id"]
    first = course.submit(qid, "no", False, now=NOW)
    event = course.finalize(qid, now=NOW)
    unit, before = course.get_unit("A", ABILITY), saved(course, qid)
    assert course.submit(qid, "yes", True, now=NOW + timedelta(minutes=1)) == first
    assert course.finalize(qid, 4, now=NOW + timedelta(minutes=1)) == event
    assert saved(course, qid) == before and course.get_unit("A", ABILITY) == unit
    assert len(course.history()) == 1


@pytest.mark.parametrize("second", [dict(answered_text="no", correct=False), dict(outcome="revealed")])
def test_a_first_correct_answer_is_not_lost_either(course, second):
    add(course, "A")
    qid = question("A")["id"]
    first = course.submit(qid, "yes", True, now=NOW)
    assert first["correct"] is True
    assert course.submit(qid, now=NOW, **second) == first
    assert course.finalize(qid, 3, now=NOW)["rating"] == 3


def test_an_assisted_answer_stays_assisted_when_submitted_again(course):
    add(course, "A")
    qid = question("A")["id"]
    first = course.submit(qid, "yes", True, assisted=True, now=NOW)
    assert first["assisted"] is True
    assert course.submit(qid, "yes", True, now=NOW)["assisted"] is True
    assert course.finalize(qid, 4, now=NOW)["rating"] == 1
