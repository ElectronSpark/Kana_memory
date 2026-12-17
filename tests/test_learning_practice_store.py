"""Bounded history and frozen guided groups on real, disposable SQLite stores."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

import pytest

from kanamemory.course_planning import iter_question_plans, selectable_kinds
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore, TABLES, validate_backup_rows, _ability_due
from kanamemory.learning_questions import build_learning_question
from kanamemory.learning_practice_policy import select_practice_plan
from support.learning_practice_policy_support import lesson, raw
from support.learning_practice_policy_support import CID
from support.learning_store_fixtures import question

from support.learning_practice_store_support import START, all_rows, answer_guide


@pytest.fixture
def stores(tmp_path):
    with StudyStore(tmp_path / 'synthetic', time_zone='UTC') as store:
        yield store, LearningStore(store)


def test_frozen_guide_accepts_only_the_original_or_exact_locally_reviewed_view(monkeypatch):
    from kanamemory import learning_questions, material_review
    from kanamemory.learning_practice_policy import validate_practice_guide

    item = lesson()
    binding = {"item_fingerprint": material_review.item_fingerprint(item),
               "templates": item["question_templates"]}
    monkeypatch.setattr(learning_questions, "_practice_binding", lambda *_args: binding)
    original = build_learning_question(item, "grammar_cloze", guided=True, apply_review=False)
    assert original["practice_source"]

    def reviewed(source):
        assert "material_review" not in source
        return dict(source, material_review="local-review", task="选择空缺处的表达。")

    monkeypatch.setattr(material_review, "reviewed_question", reviewed)
    monkeypatch.setattr(material_review, "reviewed_item", lambda value: {
        **value, "instruction": {**value["instruction"], "rule": "本课修订过的规则"}})
    corrected = build_learning_question(item, "grammar_cloze", guided=True)
    assert corrected["guide"] != original["guide"]

    def validate(row):
        validate_practice_guide(item["id"], item["revision"], {"guide_question": row}, item=item)

    for row in (original, corrected):
        saved = deepcopy(row)
        validate(row)
        assert row == saved
    for change in ({"material_review": "other"}, {"task": "改写"}, {"answer": "伪造"},
                   {"guide": original["guide"]}, {"accepted_answers": ["另一个答案"]}):
        with pytest.raises(ValueError, match="differs from its reviewed template"):
            validate({**corrected, **change})


def introduced(learning, item):
    learning.enroll(item, now=START)
    learning.advance_instruction(item['id'], 'intro_done', now=START)
    learning.advance_instruction(item['id'], 'guide_correct', now=START)
    return START + timedelta(seconds=61)


def formal(learning, item, kind, variant, qid, now):
    q = build_learning_question(item, kind, variant=variant)
    q['id'] = qid
    learning.append_questions(q, now=now)
    learning.submit(qid, q['answer'], True, now=now)
    return learning.finalize(qid, 3, now=now)


def _meaning_word():
    def meaning(context, prompt):
        entry = raw(context, family="kana_form_meaning")
        start = prompt.index("くる")
        entry.update(prompt=prompt, task="「くる」在本课中的意思是？" if prompt == "くる" else "句中「くる」是什么意思？",
                     choices=["来", "去"], answer="来", accepted_answers=["来"], feedback="くる · 来")
        entry["practice"]["target_spans"] = [dict(start=start, end=start + 2, quote="くる")]
        return entry

    return dict(id="word:meaning-case", revision="v1", family="word", title="来る",
                reading="くる", meaning="来", instruction={"title": "来る", "meaning": "来"},
                abilities=["understanding"], question_templates={"vocab_meaning": [
                    meaning("teacher", "明日先生がくる。"), meaning("friend", "今夜友達がくる。"), meaning("alone", "くる")]})


@pytest.mark.parametrize("change", ["assist", "translation", "withdraw", "again", "guided", "miss", "hidden",
                                    "unknown", "avoid", "unreviewed", "wrong_revision", "late"])
def test_alternate_meaning_obeys_the_formal_history_and_eligible_pool(change):
    item = _meaning_word()
    kind = "vocab_meaning"
    q = dict(item["question_templates"][kind][0], kind=kind, ability="understanding", target_id=item["id"],
             revision=item["revision"])
    row = dict(question=q, role="primary", outcome="correct", correct=True, scheduled=True,
               rating=3, assisted=False)
    state = dict(attempt_count=1, met_sentences=lambda: {}, explain_selection=True)
    history = [row]

    def plan(enabled=True, avoid=None):
        return select_practice_plan(item, "understanding", [kind], dict(state, alternate_meaning=enabled),
                                    history, avoid=avoid)

    assert plan(False)["variant"] == 1
    assert plan() == dict(kind=kind, variant=2, input_mode="choice", selection_reason="meaning_alone")
    if change == "assist":
        row.update(assisted=True)
    elif change == "translation":
        row.update(translation_opened=True)
    elif change == "withdraw":
        row.update(retracted=True)
    elif change == "again":
        row.update(rating=1)
    elif change == "guided":
        q.update(guided=True)
    elif change == "miss":
        row.update(correct=False, outcome="incorrect")
    elif change == "hidden":
        q.update(prompt_visible=False)
    elif change == "unknown":
        row.pop("assisted")
    elif change == "unreviewed":
        item["question_templates"][kind][2]["practice"]["reviewed"] = False
    elif change == "wrong_revision":
        history.append(dict(row, question=dict(q, revision="old")))
    elif change == "late":
        history.append(dict(row, role="unresolved"))
    avoid = (kind, 2) if change == "avoid" else None
    assert plan(avoid=avoid) == plan(False, avoid)


def test_other_meaning_choices_can_intervene_without_skipping_failed_or_unknown_attempts():
    item = _meaning_word()
    kind = "vocab_meaning"
    q = dict(item["question_templates"][kind][0], kind=kind, ability="understanding", target_id=item["id"],
             revision=item["revision"])
    first = dict(question=q, role="primary", outcome="correct", correct=True, scheduled=True,
                 rating=3, assisted=False)
    old = dict(q, prompt="来る", task="这个词是什么意思？")
    old.pop("practice")
    middle = dict(first, question=old)

    def plan(history, enabled=True):
        state = dict(attempt_count=1, met_sentences=lambda: {}, alternate_meaning=enabled, explain_selection=True)
        return select_practice_plan(item, "understanding", [kind], state, history)

    assert plan([first, middle], False)["variant"] == 1
    assert plan([first, middle])["selection_reason"] == "meaning_alone"
    for change in (dict(assisted=True), dict(translation_opened=True), dict(retracted=True), dict(rating=1),
                   dict(correct=False, outcome="incorrect"), dict(role="unresolved"), dict(scheduled=False),
                   dict(question=dict(old, practice={})), dict(question=dict(old, audio_only=True)),
                   dict(question=dict(old, choices=[])), dict(question=dict(old, choices=1)),
                   dict(question=dict(old, choices=["来", "来 "])), dict(rating=3.0),
                   dict(question=dict(old, choices=["来", None])), dict(question=dict(old, kind="vocab_reading_choice")),
                   dict(question=dict(old, revision="other"))):
        history = [first, dict(middle, **change), middle]
        assert plan(history) == plan(history, False)


@pytest.mark.parametrize("changed", ["source", "chosen", "alternative"])
def test_alternate_meaning_requires_the_same_reviewed_kana_across_intervening_choices(changed):
    item = _meaning_word()
    kind = "vocab_meaning"
    templates = item["question_templates"][kind]
    first = dict(templates[0], kind=kind, ability="understanding", target_id=item["id"], revision=item["revision"])
    old = dict(first, prompt="来る", task="选择词义")
    old.pop("practice")
    event = dict(question=first, role="primary", outcome="correct", correct=True,
                 scheduled=True, rating=3, assisted=False)
    history = [event, dict(event, question=old)]
    state = dict(attempt_count=1, met_sentences=lambda: {}, explain_selection=True)

    def plan(enabled):
        return select_practice_plan(item, "understanding", [kind], dict(state, alternate_meaning=enabled), history)

    assert plan(True)["selection_reason"] == "meaning_alone"
    target = {"source": first, "chosen": templates[1], "alternative": templates[2]}[changed]
    for field in ("prompt", "task"):
        target[field] = target[field].replace("くる", "きた")
    target["practice"]["target_spans"][0]["quote"] = "きた"
    assert plan(True) == plan(False)


@pytest.mark.parametrize("change", ["moved", "wrong_answer", "retired", "other_sense", "invalid"])
def test_matching_kana_cannot_override_a_stale_or_different_meaning(change, monkeypatch):
    from kanamemory import learning_questions
    from kanamemory.browse_bank.service import _formal_answer_progress, _meaning_recall_card

    item, kind = _meaning_word(), "vocab_meaning"
    forms = item["question_templates"][kind]
    now = datetime(2026, 1, 5, tzinfo=timezone.utc)
    source = build_learning_question(item, kind, variant=0)
    other = build_learning_question(item, kind, variant=2)

    def row(question, days):
        return dict(unit_id="u", occurred_at_utc=(now - timedelta(days=days)).isoformat(),
                    outcome="correct", assisted=False, rating=3, snapshot_json=json.dumps(question))

    def summary(first, second):
        return _formal_answer_progress([row(first, 2), row(second, 1), row(second, 0)],
                                       datetime.date, now, item=item)["u"]

    def plan():
        event = dict(question=source, role="primary", outcome="correct", correct=True,
                     scheduled=True, rating=3, assisted=False)
        state = dict(attempt_count=1, met_sentences=lambda: {}, explain_selection=True, alternate_meaning=True)
        return select_practice_plan(item, "understanding", [kind], state, [event])

    assert plan()["selection_reason"] == "meaning_alone"
    assert summary(source, other)["meaning_followup"] == (1, "假名单词选义", "独立答对")
    assert _meaning_recall_card(row(source, 1), item)[1] == "来"
    if change == "moved":
        source["variant"] = 1
    elif change == "wrong_answer":
        source.update(answer="去", accepted_answers=["去"])
    elif change == "retired":
        monkeypatch.setattr(learning_questions, "retired_practice_variants", lambda *_: {(kind, 0)})
    elif change == "invalid":
        source["variant"] = False
    else:
        forms[2].update(answer="去", accepted_answers=["去"])
        other = build_learning_question(item, kind, variant=2)
    assert "selection_reason" not in plan()
    assert not summary(source, other).get("meaning_followup")
    assert not summary(other, source).get("meaning_followup")
    assert summary(other, source)["correct"] == 3
    assert bool(_meaning_recall_card(row(source, 1), item)) == (change == "other_sense")


def test_inflected_meaning_switch_uses_the_exact_active_lesson_variant_and_answer():
    item = _meaning_word()
    kind = "vocab_meaning"
    table = item["question_templates"]
    forms = table[kind]
    for task in forms[:2]:
        task["prompt"] = task["prompt"].replace("くる", "きます")
        task["task"] = "句中「きます」的原形在本课中的意思是？"
        span = task["practice"]["target_spans"][0]
        span.update(quote="きます", end=span["start"] + 3)
    q = build_learning_question(item, kind, variant=0)
    event = dict(question=q, role="primary", outcome="correct", correct=True, scheduled=True, rating=3, assisted=False)
    state = dict(attempt_count=1, met_sentences=lambda: {}, explain_selection=True, alternate_meaning=True)

    def plan(snapshot):
        return select_practice_plan(item, "understanding", [kind], state, [dict(event, question=snapshot)])

    assert plan(q)["selection_reason"] == "meaning_alone"
    for change in (dict(variant=1), dict(variant=-1), dict(variant=True), dict(variant=12), dict(answer="去")):
        assert "selection_reason" not in plan(dict(q, **change))
    forms[2].update(answer="去", accepted_answers=["去"])
    assert "selection_reason" not in plan(q)


@pytest.mark.parametrize("withdraw", [False, True])
def test_formal_again_or_withdrawal_keeps_the_next_task_supported_across_restore(stores, tmp_path, withdraw):
    from kanamemory.learning_evidence import LearningEvidenceStore

    store, learning = stores
    target = lesson()
    now = introduced(learning, target)
    q = build_learning_question(target, "grammar_cloze", variant=0)
    q["id"] = "try-again"
    learning.append_questions(q, now=now)
    learning.submit(q["id"], q["answer"], True, now=now)
    learning.finalize(q["id"], 3 if withdraw else 1, now=now)
    if withdraw:
        last, = learning.practice_history(CID, "application")
        LearningEvidenceStore(store).retract("course:" + last["event_id"], "invalid", now=now + timedelta(seconds=1))

    def check(db, current):
        unchanged = all_rows(db)
        history = current.practice_history(CID, "application")
        assert history[0]["correct"] is True and not history[0]["assisted"]
        assert history[0]["rating"] == (3 if withdraw else 1)
        assert bool(history[0].get("retracted")) == withdraw
        plan = select_practice_plan(target, "application", ["grammar_cloze", "grammar_transform"],
                                    {"attempt_count": 1, "explain_selection": True}, history)
        assert plan["kind"] == "grammar_cloze" and plan["variant"] != 0
        expected_reason = None if withdraw else "requested_again"
        assert plan.get("selection_reason") == expected_reason
        saved = current.get_item(CID)
        (_, planned), = iter_question_plans(saved, enabled_kinds=["grammar_cloze", "grammar_transform"],
                                           queries=db.queries, learning_store=current, system_japanese_input=False)
        assert planned.get("selection_reason") == expected_reason and all_rows(db) == unchanged
        return plan

    expected = check(store, learning)
    with StudyStore(tmp_path / "again-restored", time_zone="UTC") as restored:
        restored.import_backup(store.export_backup())
        assert check(restored, LearningStore(restored)) == expected


@pytest.mark.parametrize("outcome", ["incorrect", "revealed"])
def test_requested_retry_pause_roundtrips_even_before_a_new_question_is_queued(stores, tmp_path, outcome):
    from kanamemory.learning_store import RetryPauseUnavailable
    store, learning = stores
    target = lesson()
    now = introduced(learning, target)
    def exercise(n):
        return dict(build_learning_question(target, "grammar_cloze", variant=n), id=f"trial-{n}")

    for n in range(2):
        q = exercise(n)
        learning.append_questions(q, now=now)
        result = learning.submit(q["id"], "報告" if outcome == "incorrect" else "", False,
                                 outcome=outcome, assisted=outcome == "revealed", now=now)
        assert learning.can_pause_retry(q, result) == bool(n)
        if not n:
            with pytest.raises(RetryPauseUnavailable):
                learning.finalize(q["id"], 1, now=now, pause_retry=True)
            assert not learning.history()
            event = learning.finalize(q["id"], 1, now=now)
            now = datetime.fromisoformat(event["due_at_utc"]) + timedelta(seconds=5)

    saved = learning.get_question(q["id"])
    before = store.export_backup()
    later = now + timedelta(minutes=4)
    event = learning.finalize(q["id"], 1, now=later, pause_retry=True)
    assert event["retry_pause"] is True and event["rating"] == 1 and event["answer"] == result
    assert event == learning.finalize(q["id"], 1, now=later + timedelta(minutes=3))
    assert saved["result"] == learning.get_question(q["id"])["result"]
    unit = learning.get_unit(CID, "application")
    assert len(learning.history()) == unit["review_count"] == 2
    for value in (False, 1, "true", None):
        with pytest.raises(ValueError, match="Invalid course retry pause"), store._db:
            store._db.execute("UPDATE learning_event SET result_json=? WHERE question_id=?",
                              (json.dumps(dict(event, retry_pause=value)), q["id"]))
            validate_backup_rows(store._db)
    assert learning.history()[-1] == event
    normal = later + timedelta(minutes=1)
    available = later + timedelta(minutes=10)
    with StudyStore(tmp_path / "immediate", time_zone="UTC") as other:
        other.import_backup(before)
        ordinary = LearningStore(other)
        baseline = ordinary.finalize(q["id"], 1, now=later)
        assert "retry_pause" not in baseline and baseline["due_at_utc"] == event["due_at_utc"]
        assert ordinary.get_unit(CID, "application") == unit
        assert ordinary.planned_question_due(unit, exercise(2), now=later) == normal.isoformat()
    for queued in (False, True):
        if queued:
            learning.append_questions(exercise(2), now=later)
        with StudyStore(tmp_path / f"restored-{queued}", time_zone="UTC") as restored:
            restored.import_backup(store.export_backup())
            current = LearningStore(restored)
            if not queued:
                assert current.planned_question_due(unit, exercise(2), now=later) == available.isoformat()
                current.append_questions(exercise(2), now=later)
            assert current.get_question("trial-2")["not_before_utc"] == available.isoformat()
            with pytest.raises(ValueError, match="not currently due"):
                current.submit("trial-2", "依頼", True, now=available - timedelta(seconds=1), early=True)
            assert len(current.history()) == 2
            current.submit("trial-2", "依頼", True, now=available)
            current.finalize("trial-2", 3, now=available)
            assert len(current.history()) == 3
            validate_backup_rows(restored._db)


def test_retry_pause_is_limited_to_the_specific_direction(stores):
    from support.learning_store_fixtures import item
    _, learning = stores
    now = introduced(learning, item(CID))
    for index in range(2):
        q = question(CID, "fail-" + str(index), choices=["正在读书", "已经结束"], strict=True)
        learning.append_questions(q, now=now)
        learning.submit(q["id"], "已经结束", False, now=now)
        learning.finalize(q["id"], 1, now=now, pause_retry=bool(index))
        if not index:
            now += timedelta(minutes=3)
    other = question(CID, "application", ability="application", kind="grammar_cloze", choices=["で", "に"],
                     prompt="家（　）食べます。", answer="で", strict=True)
    learning.append_questions(other, now=now)
    after = now + timedelta(seconds=61)
    assert learning.get_question("application")["not_before_utc"] < after.isoformat()
    learning.submit("application", "で", True, now=after)
    learning.finalize("application", 3, now=after)
    assert learning.get_unit(CID, "application")["review_count"] == 1
    next_q = question(CID, "next", choices=["正在读书", "已经结束"], strict=True)
    learning.append_questions(next_q, now=after)
    assert learning.get_question("next")["not_before_utc"] == (now + timedelta(minutes=10)).isoformat()


def test_retry_pause_checks_the_last_formal_evidence_again_when_saving(stores):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.learning_store import RetryPauseUnavailable
    store, learning = stores
    target = lesson()
    now = introduced(learning, target)
    for n in range(2):
        q = build_learning_question(target, "grammar_cloze", variant=n)
        learning.append_questions(q, now=now)
        result = learning.submit(q["id"], "報告", False, now=now)
        if not n:
            learning.finalize(q["id"], 1, now=now)
            now += timedelta(minutes=4)
    assert learning.can_pause_retry(q, result)
    for patch in (dict(revision="old"), dict(guided=True), dict(ability="understanding")):
        assert not learning.can_pause_retry(dict(q, **patch), result)
    for patch in (dict(outcome="correct"), dict(outcome="unresolved"), dict(initial_diagnostic=True)):
        assert not learning.can_pause_retry(q, dict(result, **patch))
    last, = learning.practice_history(CID, "application")
    LearningEvidenceStore(store).retract("course:" + last["event_id"], "invalid", now=now)
    before = all_rows(store)
    with pytest.raises(RetryPauseUnavailable):
        learning.finalize(q["id"], 1, now=now, pause_retry=True)
    assert before == all_rows(store)
    assert "retry_pause" not in learning.finalize(q["id"], 1, now=now)


def test_alternate_meaning_in_plans_is_read_only_and_tracks_withdrawal(stores):
    from kanamemory.learning_evidence import LearningEvidenceStore
    store, learning = stores
    item = _meaning_word()
    now = introduced(learning, item)
    kind = "vocab_meaning"
    formal(learning, item, kind, 0, "first", now)
    saved = learning.get_item(item["id"])

    def preview():
        before = all_rows(store)
        (_, question), = iter_question_plans(saved, enabled_kinds=[kind], queries=store.queries,
                                            learning_store=learning, system_japanese_input=False)
        assert all_rows(store) == before
        return question

    first = preview()
    assert first["variant"] == 2 and first["selection_reason"] == "meaning_alone"
    assert preview() == first
    event = learning.practice_history(item["id"], "understanding")[-1]
    LearningEvidenceStore(store).retract("course:" + event["event_id"], "invalid", now=now + timedelta(seconds=1))
    assert learning.practice_history(item["id"], "understanding")[-1]["retracted"]
    assert "selection_reason" not in preview()


def test_new_meaning_form_survives_the_queue_restart_and_one_final_rating(stores):
    from kanamemory.course_line.queue import CourseQueueService
    store, learning = stores
    item = _meaning_word()
    cid, kind = item["id"], "vocab_meaning"
    now = introduced(learning, item)
    first = formal(learning, item, kind, 0, "first", now)
    due = datetime.fromisoformat(first["due_at_utc"])
    queue = CourseQueueService(store, learning)
    saved = learning.get_item(cid)

    def plans(value):
        return queue.question_plans(value, enabled_kinds=[kind])

    queue.queue_questions(saved, plans_fn=plans)
    (_, q), = learning.queued_questions(cid)
    assert q["selection_reason"] == "meaning_alone" and q["prompt"] == "くる"
    assert learning.get_unit(cid, "understanding")["due_at_utc"] == first["due_at_utc"]
    before = all_rows(store)
    reopened = LearningStore(store)
    again = CourseQueueService(store, reopened)
    again.queue_questions(saved, plans_fn=lambda value: again.question_plans(value, enabled_kinds=[kind]))
    assert reopened.queued_questions(cid) == [("understanding", q)]
    assert all_rows(store) == before
    later = max(now + timedelta(days=1), due + timedelta(seconds=61))
    reopened.submit(q["id"], q["answer"], True, now=later)
    reopened.finalize(q["id"], 3, now=later)
    assert reopened.get_unit(cid, "understanding")["review_count"] == 2
    assert len(reopened.practice_history(cid, "understanding")) == 2
    assert not reopened.queued_questions(cid)


@pytest.mark.parametrize("numbered", [False, True])
def test_alternating_to_context_does_not_reuse_a_sentence_from_another_ability(numbered):
    from kanamemory.learning_practice_policy import met_sentences
    item = _meaning_word()
    kind = "vocab_meaning"
    variants = item["question_templates"][kind]
    # A second reviewed isolated stimulus with a different accepted gloss.
    second = deepcopy(variants[2])
    second.update(answer="到来", accepted_answers=["到来"], choices=["到来", "离开"])
    second["practice"]["context_id"] = "other"
    variants[:] = [variants[2], second, variants[0]]
    q = dict(variants[0], kind=kind, target_id=item["id"], revision=item["revision"], ability="understanding")
    if numbered:
        q = build_learning_question(item, kind, variant=0)
    event = dict(question=q, correct=True, outcome="correct", assisted=False, role="primary", rating=3, scheduled=True)

    def choose(met, alternate=True):
        state = dict(attempt_count=1, met_sentences=lambda: met, explain_selection=True, alternate_meaning=alternate)
        return select_practice_plan(item, "understanding", [kind], state, [event])

    assert choose({}, False)["variant"] == 1
    assert choose({}) == dict(kind=kind, variant=2, input_mode="choice", selection_reason="meaning_in_context")
    seen = met_sentences([dict(variants[2], kind="vocab_usage", task="別の問題")])
    assert seen and choose(seen) == choose(seen, False)
    # The alternative must match the learner's answer, not the ordinary pick.
    variants[2].update(answer="到来", accepted_answers=["到来"], choices=["到来", "离开"])
    assert choose({}) == choose({}, False)


def start_sequence(learning):
    item = lesson()
    learning.enroll(item, now=START)
    saved = learning.get_item(CID)
    seq = learning.guided_sequence(saved, list(item['question_templates']))
    assert len(seq) == 2
    learning.advance_instruction(CID, 'intro_done', now=START)
    learning.advance_instruction(CID, 'guide', now=START, state={
        'guide_sequence': seq, 'guide_index': 0, 'guide_completed_ids': [],
        'guide_question': seq[0], 'guide_draft': {}})
    return seq


def test_history_is_bounded_indexed_detached_and_does_not_load_other_abilities(stores):
    store, learning = stores
    item = lesson()
    now = introduced(learning, item)
    for n in range(27):
        event = formal(learning, item, 'grammar_cloze', n % 3, 'q' + str(n), now)
        now = datetime.fromisoformat(event['due_at_utc']) + timedelta(seconds=61)
    before = all_rows(store)
    queries = []
    store._db.set_trace_callback(queries.append)
    rows = learning.practice_history(CID, 'application')
    store._db.set_trace_callback(None)
    assert len(rows) == 24
    assert [row['question_id'] for row in rows] == ['q' + str(n) for n in range(3, 27)]
    assert len(queries) == 1 and 'FROM dispatch_unit WHERE unit_id=' in queries[0]
    assert 'learning_event' not in queries[0] and 'learning_question' not in queries[0]
    assert learning.practice_history(CID, 'understanding') == []
    rows[-1]['question']['practice']['context_id'] = 'mutated'
    assert learning.practice_history(CID, 'application', 1)[0]['question']['practice']['context_id'] != 'mutated'
    assert all_rows(store) == before


@pytest.mark.parametrize('limit', [True, 0, -1, 25, None])
def test_history_rejects_unbounded_requests(stores, limit):
    with pytest.raises(ValueError):
        stores[1].practice_history(CID, 'application', limit)


def test_selection_and_restart_preserve_pending_snapshot_draft_due_and_events(stores):
    store, learning = stores
    item = lesson()
    now = introduced(learning, item)
    done = formal(learning, item, 'grammar_cloze', 0, 'graded', now)
    q = build_learning_question(item, 'grammar_transform', variant=1)
    q['id'] = 'old-pending'
    learning.append_questions(q, now=now)
    learning.save_draft(q['id'], {'answer': '窓', 'assisted': True})
    before = all_rows(store)
    plan = select_practice_plan(item, 'application', ['grammar_cloze'],
        learning.get_unit(CID, 'application'), learning.practice_history(CID, 'application'))
    assert plan['kind'] == 'grammar_cloze'
    reopened = LearningStore(store)
    assert reopened.current([], now=now)['type'] == 'disabled'
    assert reopened.get_question(q['id'])['draft'] == {'answer': '窓', 'assisted': True}
    assert learning.get_unit(CID, 'application')['due_at_utc'] == done['due_at_utc']
    assert all_rows(store) == before


def test_unavailable_old_input_yields_to_answerable_review_without_consuming_either(stores):
    store, learning = stores
    item = lesson()
    item['abilities'].append('understanding')
    now = introduced(learning, item)
    blocked = question(CID, 'blocked-input', ability='application', kind='grammar_transform', family='grammar')
    blocked.update(input_mode='text', prompt='（　）へ行きます。', answer='靐靐', revision=item['revision'])
    working = question(CID, 'ready-choice', family='grammar', choices=['正在读书', '将去读书'])
    working['revision'] = item['revision']
    learning.append_questions([blocked, working], now=now)
    draft = {'answer': 'がっ', 'assisted': True}
    learning.save_draft(blocked['id'], draft)
    before = all_rows(store)

    kinds = ['grammar_transform', 'grammar_meaning']
    counts = learning.counts(kinds, now=now)
    assert (counts['ready'], counts['blocked_input']) == (1, 1)
    current = learning.current(kinds, now=now)
    assert current['question']['id'] == working['id']
    assert not current.get('input_recovery')
    recovery = learning.current(['grammar_transform'], now=now)
    assert (recovery['type'], recovery['question']['id'], recovery['draft']) == ('question', blocked['id'], draft)
    assert recovery['input_recovery'] is True and recovery['dispatch_priority'] == (1, 0)
    assert learning.current([], now=now)['type'] == 'disabled'
    assert all_rows(store) == before


def test_plan_skips_missing_or_paused_unit_and_keeps_enabled_supported_kind(stores):
    store, learning = stores
    item = lesson()
    item['abilities'].append('understanding')
    item['question_templates']['grammar_meaning'] = [raw('meaning')]
    introduced(learning, item)
    saved = learning.get_item(CID)
    kinds = ['grammar_cloze', 'grammar_meaning']
    before = all_rows(store)

    def plans(enabled, **kwargs):
        return [(question['ability'], question['kind']) for _, question in iter_question_plans(
            saved, enabled_kinds=enabled, queries=store.queries,
            learning_store=learning, system_japanese_input=False, **kwargs)]

    assert plans(kinds) == [('application', 'grammar_cloze'), ('understanding', 'grammar_meaning')]
    available_unit = learning.get_unit(CID, 'application')
    assert plans(kinds, unit_states={'application': available_unit}) == [('application', 'grammar_cloze')]
    assert plans(['grammar_cloze']) == [('application', 'grammar_cloze')]
    assert plans([]) == []
    assert all_rows(store) == before

    learning.set_suspended(CID, 'understanding', True)
    before = all_rows(store)
    assert plans(kinds) == [('application', 'grammar_cloze')]
    assert not selectable_kinds(saved, 'understanding', enabled_kinds=kinds,
                                queries=store.queries, learning_store=learning)
    assert all_rows(store) == before


def test_cued_typing_does_not_set_independent_production_but_retrieval_does(stores):
    store, learning = stores
    item = lesson()
    now = introduced(learning, item)
    done = formal(learning, item, 'grammar_transform', 0, 'cued', now)
    assert learning.get_unit(CID, 'application')['last_unassisted_success_at_utc'] is None
    now = datetime.fromisoformat(done['due_at_utc']) + timedelta(seconds=61)
    q = build_learning_question(item, 'grammar_transform', variant=1)
    q['id'] = 'retrieve'
    learning.append_questions(q, now=now)
    projected = next(learning.dispatch_pending())
    future_due = (now + timedelta(days=10)).isoformat()
    probe_unit = {**dict(projected), 'due_at_utc': future_due,
                  'probe_due_at_utc': now.isoformat()}
    # Free-retrieval probe jump-queue is retired: due_at_utc always governs scheduling.
    assert _ability_due(probe_unit, json.loads(projected['snapshot_json'])) == future_due
    learning.submit(q['id'], q['answer'], True, now=now)
    result = learning.finalize(q['id'], 3, now=now)
    assert learning.get_unit(CID, 'application')['probe_due_at_utc'] is None
    assert learning.get_unit(CID, 'application')['last_unassisted_success_at_utc'] == now.isoformat()
    before = all_rows(store)
    assert learning.finalize(q['id'], 4, now=now + timedelta(days=1)) == result
    assert all_rows(store) == before
    validate_backup_rows(store._db)


@pytest.mark.parametrize('metadata', [None, [], {'reviewed': False}])
def test_dispatch_projection_cannot_turn_invalid_metadata_into_legacy_retrieval(stores, metadata):
    _, learning = stores
    item = lesson()
    now = introduced(learning, item)
    q = build_learning_question(item, 'grammar_transform', variant=1)
    q['practice'] = metadata
    learning.append_questions(q, now=now)
    projected = next(learning.dispatch_pending())
    unit = {**dict(projected), 'due_at_utc': (now + timedelta(days=10)).isoformat(),
            'probe_due_at_utc': now.isoformat()}
    assert _ability_due(unit, json.loads(projected['snapshot_json'])) == _ability_due(unit, q)
    assert _ability_due(unit, q) == unit['due_at_utc']


def test_two_guides_resume_atomically_without_any_formal_review(stores):
    store, learning = stores
    sequence = start_sequence(learning)
    first, second = sequence
    assert first['practice']['context_id'] != second['practice']['context_id']
    assert first['input_mode'] == 'choice' and second['input_mode'] == 'text'
    learning.advance_instruction(CID, 'guide', now=START, state={'guide_draft': {'answer': '依頼'}})
    reopened = LearningStore(store)
    assert reopened.guided_question(reopened.get_item(CID), 'grammar_cloze') == first
    answer_guide(reopened, first)
    stepped = reopened.advance_guided_sequence(CID, question_id=first['id'])
    assert not stepped['finished'] and stepped['item']['checkpoint']['guide_index'] == 1
    assert stepped['item']['checkpoint']['guide_draft'] == {}
    assert 'guide_answer' not in stepped['item']['checkpoint']
    assert reopened.advance_guided_sequence(CID, question_id=first['id']) == stepped
    reopened.advance_instruction(CID, 'guide', now=START, state={'guide_draft': {'answer': '依'}})
    again = LearningStore(store)
    assert again.guided_question(again.get_item(CID), 'grammar_cloze') == second
    assert again.get_item(CID)['checkpoint']['guide_draft']['answer'] == '依'
    answer_guide(again, second)
    assert again.advance_guided_sequence(CID, question_id=second['id'])['finished']
    again.advance_instruction(CID, 'guide_correct', now=START)
    assert again.get_unit(CID, 'application')['review_count'] == 0
    assert again.get_unit(CID, 'application')['due_at_utc'] is None
    assert again.history() == []
    validate_backup_rows(store._db)


@pytest.mark.parametrize('tamper', ['index', 'prompt', 'answer', 'draft', 'completed', 'current', 'sequence'])
def test_damaged_guide_backup_is_rejected_not_replayed(stores, tamper):
    store, learning = stores
    seq = start_sequence(learning)
    state = deepcopy(learning.get_item(CID)['checkpoint'])
    if tamper == 'index': state['guide_index'] = True
    elif tamper == 'prompt': state['guide_sequence'][0]['prompt'] = state['guide_question']['prompt'] = 'unreviewed'
    elif tamper == 'answer': state['guide_sequence'][0]['answer'] = state['guide_question']['answer'] = 'unreviewed'
    elif tamper == 'draft': state['guide_draft'] = {'answer': []}
    elif tamper == 'completed': state['guide_completed_ids'] = [seq[1]['id']]
    elif tamper == 'current': state['guide_question'] = seq[1]
    else: state['guide_sequence'] = [seq[0]]
    with store._db:
        store._db.execute('UPDATE learning_content SET checkpoint_json=? WHERE content_id=?',
                         (json.dumps(state), CID))
    with pytest.raises(ValueError):
        validate_backup_rows(store._db)


def test_paused_current_guide_preserves_group_and_allows_other_content(stores):
    store, learning = stores
    seq = start_sequence(learning)
    # Legacy guide rows are no longer paused when a guide kind is disabled, so teaching auto-bridges them.
    own = build_learning_question(lesson(), 'grammar_transform', variant=1)
    learning.append_questions(own, now=START)
    other = lesson()
    other['id'] = 'grammar:other-policy'
    learning.enroll(other, now=START)
    q = build_learning_question(other, 'grammar_transform', variant=0)
    learning.append_questions(q, now=START)
    before = all_rows(store)
    current = learning.current(['grammar_transform'], now=START)
    assert current['content']['id'] == CID
    assert learning.counts(['grammar_transform'], now=START)['disabled'] == 0
    reopened = LearningStore(store)
    assert reopened.guided_question(reopened.get_item(CID), 'grammar_transform') == seq[0]
    assert reopened.current(['grammar_cloze', 'grammar_transform'], now=START)['content']['id'] == CID
    assert all_rows(store) == before


def test_old_answered_choice_guide_is_not_replaced_by_new_group(stores):
    store, learning = stores
    item = lesson()
    for variants in item['question_templates'].values():
        for variant in variants: variant.pop('practice')
    learning.enroll(item, now=START)
    learning.advance_instruction(CID, 'intro_done', now=START)
    q = build_learning_question(item, 'grammar_cloze', guided=True)
    learning.advance_instruction(CID, 'guide', now=START, state={'guide_question': q, 'guide_answer': q['answer'], 'guide_correct': True})
    before = all_rows(store)
    assert learning.guided_sequence(learning.get_item(CID), ['grammar_cloze']) == []
    assert learning.guided_question(learning.get_item(CID), 'grammar_cloze') == q
    validate_backup_rows(store._db)
    assert all_rows(store) == before
