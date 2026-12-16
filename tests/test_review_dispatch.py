"""Actual due observations outrank untouched new work without rewriting FSRS."""
from datetime import timedelta

from support.learning_store_fixtures import START, item, question, ready, stores
from kanamemory.domain import Question
from kanamemory.review_dispatch import kana_resume_priority, review_priority


def scored(learning, cid, at, rating=3):
    learning.enroll(item(cid, abilities=["understanding"]), now=at)
    when = ready(learning, cid, at)
    q = question(cid, cid + ":first")
    learning.append_questions(q, now=at)
    learning.submit(q["id"], q["answer"], True, now=when)
    return learning.finalize(q["id"], rating, now=when)


def test_overdue_grammar_needs_completed_meaning_and_an_available_application(stores):
    store, learning = stores
    cid = "grammar:delayed"
    learning.enroll(item(cid), now=START)
    when = ready(learning, cid, START)
    learn = question(cid, "meaning")
    apply = question(cid, "apply", ability="application", kind="grammar_cloze")
    learning.append_questions(learn, now=START)
    learning.append_questions(apply, now=START)
    checks = store.teaching_queries.waiting_grammar_checks
    assert not list(checks(when))
    learning.submit("meaning", learn["answer"], True, now=when)
    learning.finalize("meaning", 3, now=when)
    assert not list(checks(START - timedelta(seconds=1)))
    assert [r["content_id"] for r in checks(when)] == [cid]
    learning.set_suspended(cid, "application", True)
    assert not list(checks(when))


def test_recall_history_counts_delay_after_success_and_not_immediate_retries():
    from kanamemory.tutor_review import recall_history
    from kanamemory.tutor.display import recall_description
    def history(attempts):
        return recall_history([dict(occurred_at_utc=(START + timedelta(hours=h)).isoformat(),
                                    outcome="correct" if ok else "incorrect") for h, ok in reversed(attempts)])
    failures = [(0, True), (48, False), (49, True), (50, True), (105, False)]
    before = history(failures)
    assert (before.delayed, before.forgotten, before.consecutive_retained) == (2, 2, 0)
    assert "再试" in recall_description(before)
    after = history(failures + [(173, True), (222, True), (300, True)])
    assert (after.delayed, after.forgotten, after.consecutive_retained) == (4, 2, 2)
    assert "最近两次" in recall_description(after)
    assert history([(0, True), (47, True), (48, False)]).delayed == 0


def test_pending_miss_explains_repeat_but_only_saved_results_change_dispatch(stores):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.learning_questions import build_learning_question
    from kanamemory.tutor_review import current_review, change_focus, review_offsets
    from support.ai_question_fixtures import CID, START as introduced, teach
    store, learning = stores
    teach(learning)
    q = build_learning_question(learning.get_item(CID), "grammar_meaning")
    q["id"] = "review:pending"
    now = introduced + timedelta(days=4)
    with store._db:
        store._db.execute("BEGIN")
        LearningEvidenceStore(store).record_attempt(
            "independent:previous", q, dict(outcome="incorrect", correct=False),
            trusted=True, role="primary", source="course", now=now - timedelta(days=3))
    learning.append_questions(q, now=now)
    wrong = next(option for option in q["choices"] if option != q["answer"])
    learning.submit(q["id"], wrong, False, now=now)
    pending = learning.get_question(q["id"])
    review = current_review(store, pending, now=now)
    assert review.status == "repeat" and review.pending_id == q["id"]
    assert review.history.observations == 1
    assert change_focus(store, review, now=now) and not review_offsets(store, now)
    learning.finalize(q["id"], 1, now=now)
    refreshed = current_review(store, pending, now=now)
    assert not refreshed.pending_id and refreshed.history.observations == 2
    assert refreshed.outcomes == ("incorrect", "incorrect")
    assert not change_focus(store, review, now=now)
    assert review_offsets(store, now)[(CID, q["ability"])] > 0


def test_targeted_interleaving_respects_recent_targets_and_enabled_directions():
    from kanamemory.tutor_review import interleave
    items = [dict(id=x, allowed_kinds=["meaning", "read"]) for x in ("a", "b", "c", "d")]
    abilities = {"read": "reading", "meaning": "understanding"}
    priority = {("d", "reading"): 3600, ("b", "understanding"): 1800}
    ranked, directions = interleave(items, [], priority, abilities)
    assert [i["id"] for i in ranked] == ["d", "b", "a", "c"] and directions["d"] == "reading"
    recent = [dict(target_id="d"), dict(target_id="a")]
    ranked, directions = interleave(items, recent, priority, abilities)
    assert [i["id"] for i in ranked][:2] == ["b", "c"] and "d" not in directions
    items[-1]["allowed_kinds"] = ["meaning"]
    assert interleave(items, [], priority, abilities)[1] == {"b": "understanding"}
    assert interleave(items, recent, {}, abilities) == (items, {})


def test_confirmed_focus_only_reorders_nearby_due_reviews_with_independent_evidence(stores):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.tutor_review import change_focus, current_review, review_offsets

    store, learning = stores
    ledger = LearningEvidenceStore(store)
    items = ["grammar:older", "grammar:other", "grammar:focus"]
    for index, cid in enumerate(items):
        scored(learning, cid, START - timedelta(days=30) + timedelta(minutes=index * 5), 4)
        learning.append_questions(question(cid, cid + ":due"), now=START)
    def record(cid, suffix, correct, minutes, **kwargs):
        with store._db:
            store._db.execute("BEGIN")
            return ledger.record_attempt(cid + suffix, question(cid, cid + suffix),
                dict(outcome="correct" if correct else "incorrect", correct=correct, **kwargs),
                trusted=True, role="primary", source="course", now=START - timedelta(minutes=minutes))

    target = items[-1]
    for cid in items[1:]:
        record(cid, ":prior-success", True, 20 * 24 * 60)
        record(cid, ":first-error", False, 8)
        assert current_review(store, question(cid), now=START).status == "uncertain"
        record(cid, ":second-error", False, 7)
        record(cid, ":hint", True, 6, assisted=True)
    focus = current_review(store, question(target), now=START)
    assert focus.outcomes == ("incorrect", "incorrect") and focus.status == "repeat"
    assert current_review(store, question(target, ability="application"), now=START).outcomes == ()
    assert review_offsets(store, START) == {}
    assert learning.current(now=START)["question"]["target_id"] == items[0]
    dates = [learning.get_unit(cid, "understanding")["due_at_utc"] for cid in items]
    assert change_focus(store, focus, now=START)
    from kanamemory.tutor_context import build_learner_context
    from kanamemory.tutor_review import ASK, restrict_context
    context = {"question": question(target), "scope": {"targets": [], "background": []}}
    restrict_context(context, target)
    snapshot = build_learner_context(store, context, now=START, message=ASK)
    evidence = snapshot["evidence"]["targets"]
    assert len(evidence) == 1 and evidence[0]["target_id"] == target
    assert evidence[0]["recent_outcomes"] == ["incorrect", "incorrect"]
    assert evidence[0]["recall_history"]["observations"] == 3
    assert evidence[0]["recall_history"]["delayed"] == 1
    assert all(e["ability"] == "understanding" for e in evidence[0]["patterns"])
    offsets = review_offsets(store, START)
    assert offsets[(target, "understanding")] > offsets[(items[1], "understanding")] > 0
    assert learning.current(now=START)["question"]["target_id"] == target
    assert [learning.get_unit(cid, "understanding")["due_at_utc"] for cid in items] == dates
    assert not review_offsets(store, START + timedelta(days=3))
    assert change_focus(store, focus, cancel=True, now=START)
    assert not review_offsets(store, START)
    assert change_focus(store, focus, now=START)
    record(target, ":ok-1", True, 3)
    record(target, ":ok-2", True, 2)
    assert current_review(store, question(target), now=START).status == "improving"
    assert not review_offsets(store, START)
    assert not change_focus(store, focus, now=START)
    ledger.retract(items[1] + ":first-error", "incorrect attribution", now=START)
    assert current_review(store, question(items[1]), now=START).status == "uncertain"
    assert current_review(store, question(items[1], revision="v2"), now=START).outcomes == ()


def test_recent_question_keeps_only_its_own_live_eligibility_at_fourteen_days(stores, monkeypatch):
    import pytest
    from kanamemory import app_clock, practice_round as rounds
    from kanamemory.learning_store import CourseInputPaused

    store, learning = stores
    cid = "grammar:boundary"
    scored(learning, cid, START, 4)
    first = START + timedelta(seconds=61)
    again = first + timedelta(days=2)
    q = question(cid, "second")
    learning.append_questions(q, now=again)
    learning.submit(q["id"], q["answer"], True, now=again)
    result = learning.finalize(q["id"], 4, now=again)
    end = first + timedelta(days=14)
    assert result["due_at_utc"] > end.isoformat()
    opened = end - timedelta(seconds=12)
    q = question(cid, "boundary")
    learning.append_questions(q, now=opened)
    rounds.enable(store)
    rounds.begin(store)
    head = learning.current(now=opened)
    assert head["early_recent"] and head["question"]["id"] == q["id"]
    monkeypatch.setattr(app_clock, "utc_now", lambda: opened)
    rounds.note_course_head(store, head)
    assert rounds.recent_opened_at(store, "other", end) is None
    assert rounds.recent_opened_at(store, q["id"], end + timedelta(minutes=30)) is None
    rounds.restart(store)
    with pytest.raises(CourseInputPaused):
        learning.submit(q["id"], q["answer"], True, now=end)
    rounds.note_course_head(store, head)
    unit = learning.get_unit(cid, "understanding")
    floor = (end + timedelta(minutes=5)).isoformat()
    assert learning.effective_question_due(unit, dict(q, not_before_utc=floor), end, opened_at=opened) == floor
    learning.set_suspended(cid, "understanding", True)
    with pytest.raises(CourseInputPaused):
        learning.submit(q["id"], q["answer"], True, now=end)
    learning.set_suspended(cid, "understanding", False)
    assert learning.submit(q["id"], q["answer"], True, now=end)["correct"]
    learning.finalize(q["id"], 3, now=end)
    assert learning.get_unit(cid, "understanding")["review_count"] == 3


def test_pace_uses_finished_active_days_not_partial_sessions(stores):
    from kanamemory.adaptive_word_intake import NORMAL, OFF, SETTING, pace_limit, recent_limit, setting
    store, learning = stores
    assert setting(store) == NORMAL
    assert pace_limit([6, 0, 0]) is None
    assert pace_limit([0, 6, 6, 90]) == 1
    assert pace_limit([7, 10]) == 2
    assert pace_limit([15, 15]) == 3
    assert pace_limit([30, 90]) == 4
    for days in (0, 1, 8):
        scored(learning, f"grammar:pace{days}", START - timedelta(days=days))
    assert recent_limit(store, START + timedelta(hours=1)) is None
    scored(learning, "grammar:pace7", START - timedelta(days=7))
    assert recent_limit(store, START + timedelta(hours=1)) == 1
    store.set_setting(SETTING, OFF)
    assert setting(store) == OFF


def test_word_directions_have_independent_frequency_and_unchanged_stored_due(stores, monkeypatch):
    from kanamemory.arrangement.sources.recent import RecentFirsts
    from kanamemory import learning_evidence
    store, learning = stores
    cid = "word:separate"
    # Synthetic lessons have no catalogue. Limit trust to this fixture.
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda q: q["target_id"] == cid)
    learning.enroll(item(cid, family="word", abilities=["understanding", "reading"]), now=START)
    when = ready(learning, cid, START)
    def attempt(ability, number, at, rating):
        kind = "vocab_meaning" if ability == "understanding" else "vocab_reading_choice"
        q = question(cid, f"{ability}-{number}", ability=ability, kind=kind, choices=["正在读书", "其他"])
        learning.append_questions(q, now=at)
        learning.submit(q["id"], q["answer"], True, now=at)
        learning.finalize(q["id"], rating, now=at)

    attempt("understanding", 1, when, 4)
    reading = when + timedelta(minutes=4)
    attempt("reading", 1, reading, 2)
    attempt("reading", 2, reading + timedelta(days=1), 2)
    meaning = learning.get_unit(cid, "understanding")
    sound = learning.get_unit(cid, "reading")
    after = reading + timedelta(days=2)
    before = list(store._db.iterdump())
    firsts = RecentFirsts(store)
    firsts.prime([meaning["unit_id"], sound["unit_id"]])
    assert firsts.pace(meaning["unit_id"]) == "easy"
    assert firsts.pace(sound["unit_id"]) == "hard"
    assert learning.serviceable_due(meaning, {}, after)[0] == (when + timedelta(days=3)).isoformat()
    assert list(store._db.iterdump()) == before
    attempt("understanding", 2, when + timedelta(days=3), 4)
    stable = learning.get_unit(cid, "understanding")
    assert learning.serviceable_due(stable, {}, when + timedelta(days=6)) == (stable["due_at_utc"], False)
    assert learning.get_unit(cid, "reading")["due_at_utc"] == sound["due_at_utc"]


def test_word_evidence_boundaries_and_uncertain_reading_do_not_promote_a_streak():
    from kanamemory.arrangement.sources.recent import _observations
    from kanamemory.arrangement.rules.recent import word_pace
    row = dict(kind="vocab_reading_choice", question_id="q", content_id="word:one", revision="1",
               ability="reading", content_revision="1", scheduled=True, rating=4, correct=True,
               outcome="correct", eligible=True, assisted=False, retracted=False, translated=False,
               heard=False, finalized=None, occurred_at_utc=START.isoformat())
    reports = {("q", "word:one", "1"): "guessed"}
    assert _observations([row], reports)[0][1] == "hard"
    reveal = dict(row, eligible=False, assisted=True, rating=1, correct=False, outcome="revealed")
    assert word_pace(_observations([reveal, reveal, row], reports)) == "support"
    assert word_pace(_observations([reveal, row, reveal], reports)) is None
    assert word_pace(_observations([row, reveal, row], reports)) is None
    for boundary in (dict(retracted=True), dict(content_revision="2"), dict(scheduled=False)):
        assert word_pace(_observations([reveal, dict(reveal, **boundary), reveal], reports)) is None
    from kanamemory.course_line.answer_display import practice_reason
    current = dict(question={"ability": "reading"}, word_focus="support")
    assert "读音时都看了答案" in practice_reason(current)
    resume = dict(current, dispatch_priority=(1, 0))
    assert "上次的输入已保留" in practice_reason(resume, started=True)
    assert not _observations([dict(row, eligible=False, rating=1, outcome="incorrect", correct=False)], {})
    for changed in (dict(retracted=True), dict(heard=True), dict(assisted=True), dict(eligible=False),
                    dict(content_revision="2"), dict(translated=True), dict(scheduled=False)):
        assert word_pace(_observations([dict(row, **changed), row, row], reports)) is None


def test_old_new_intro_cannot_hide_later_due_review(stores):
    store, learning = stores
    result = scored(learning, "grammar:old", START - timedelta(days=30), 4)
    learning.enroll(item("grammar:new"), now=START)
    learning.append_questions(question("grammar:new", "new"), now=START)
    learning.append_questions(question("grammar:old", "due"), now=START)
    before = list(store._db.iterdump())
    current = learning.current(now=START)
    assert current["question"]["id"] == "due"
    assert current["dispatch_priority"][0] == 3
    assert learning.get_unit("grammar:old", "understanding")["due_at_utc"] == result["due_at_utc"]
    assert list(store._db.iterdump()) == before


def test_due_short_step_precedes_older_mature_review_but_not_actual_draft(stores):
    _, learning = stores
    scored(learning, "grammar:mature", START - timedelta(days=30), 4)
    learning.append_questions(question("grammar:mature", "mature"), now=START)
    scored(learning, "grammar:short", START - timedelta(minutes=4), 1)
    learning.append_questions(question("grammar:short", "short"), now=START)
    assert learning.current(now=START)["question"]["id"] == "short"
    learning.save_draft("mature", {"text": "my unfinished answer"})
    assert learning.current(now=START)["question"]["id"] == "mature"
    learning.set_suspended("grammar:mature", "understanding", True)
    assert learning.current(now=START)["question"]["id"] == "short"


def test_real_kana_due_without_snapshot_timer_precedes_new_queue_entry(stores):
    store, _ = stores
    result = store.record_review("kana-old", "kana_choice", "hiragana", 4,
                                 now=START-timedelta(days=30))
    config = {"practice_config": {"schedule_mode": "spaced"}}
    questions = [Question("kana-new", "kana_choice", "hiragana", "い", "i", ["i", "a"], metadata=config),
                 Question("kana-old", "kana_choice", "hiragana", "あ", "a", ["i", "a"], metadata=config)]
    sid = store.start_session(questions, now=START)
    questions = store.get_session_questions(sid)
    store.save_session_progress(sid, 0, state={})
    before = store.get_card("kana-old", "kana_choice", "hiragana")
    pending = store.prepare_next_question(sid, now=START)
    assert pending["questions"][pending["question_index"]].content_id == "kana-old"
    assert store.get_card("kana-old", "kana_choice", "hiragana") == before
    assert before["due_at_utc"] == result["due_at_utc"]
    assert sorted((vars(q) for q in questions), key=lambda q: q["content_id"]) == sorted(
        (vars(q) for q in pending["questions"]), key=lambda q: q["content_id"])


def test_attempt_priority_does_not_treat_empty_widgets_as_answers():
    assert kana_resume_priority({"page": "question", "romaji_answer": "", "question_audio_ok": True}) is None
    assert kana_resume_priority({"page": "word_question", "word_romaji_parts": ["", ""]}) is None
    assert kana_resume_priority({"page": "ink_question", "strokes": [[(1, 2, 3)]]}) == (1, 0)
    assert kana_resume_priority({"page": "feedback", "answered_text": ""}) == (0, 0)


def test_long_learning_step_is_regular_review_and_future_due_is_not_accelerated():
    card = {"review_count": 2, "due_at_utc": START.isoformat(),
            "scheduler_state": {"state": 1, "last_review": (START-timedelta(days=2)).isoformat()}}
    assert review_priority(card, now=START)[0] == 3
    assert review_priority(card, now=START-timedelta(seconds=1))[0] == 4
