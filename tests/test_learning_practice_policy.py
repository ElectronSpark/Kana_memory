"""Future selection changes; immutable work and memory state do not."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

from kanamemory.learning_practice_policy import (
    select_practice_plan, question_scaffold, guided_practice_sequence, practice_candidates, _fingerprint,
)
from kanamemory.learning_questions import build_learning_question

from support.learning_practice_policy_support import CID, raw, lesson, observed, choose


def test_segment_followup_requires_a_live_same_question_and_a_single_available_gap(monkeypatch):
    import json
    from kanamemory import segment_recall

    item = {"id": "word:short", "revision": "r1"}
    q = dict(id="q", target_id=item["id"], revision="r1", kind="vocab_usage", answer="どういたしまして")
    latest = dict(question=q, question_id="q", event_id="e", correct=False, assisted=False, outcome="incorrect")
    gap = dict(kind="vocab_usage", variant=0, family="partial_segment_completion", cued_text=True)
    monkeypatch.setattr(segment_recall, "_eligible", lambda *args: True)
    monkeypatch.setattr(segment_recall, "build_learning_question", lambda *args, **kwargs: {})
    monkeypatch.setattr(segment_recall, "_contrast", lambda t, target, entered: entered == "どいたしまして")

    def check(receipt, event=latest, pool=(gap,)):
        return segment_recall.preferred_segment(item, event, pool, lambda *args: receipt, {})

    good = json.dumps(q), "どいたしまして"
    assert check(good) == 0
    for event in (dict(latest, assisted=True), dict(latest, outcome="revealed"), dict(latest, correct=True)):
        assert check(good, event) is None
    for receipt in (None, ("{", "どいたしまして"), (json.dumps(dict(q, id="other")), good[1]),
                    (json.dumps(dict(q, revision="r0")), good[1]), (good[0], "どういたしました")):
        assert check(receipt) is None
    for pool in ((), (gap, dict(gap, variant=1)), (dict(gap, relaxed=1),), (dict(gap, cued_text=False),)):
        assert check(good, pool=pool) is None


def test_new_content_begins_with_recognition_but_does_not_only_rotate_kinds():
    assert choose() == {"kind": "grammar_cloze", "variant": 0, "input_mode": "choice"}
    item = lesson()
    result = choose(item, [observed(item, "grammar_cloze", 0)], {"attempt_count": 1})
    assert result == {"kind": "grammar_transform", "variant": 0, "input_mode": "text"}


def test_non_typing_filters_mixed_templates_before_retrieval_and_background_relaxation():
    from kanamemory.learning_practice_policy import has_practice_candidate

    item = lesson()
    cloze = item["question_templates"]["grammar_cloze"]
    cloze[0] = raw("written", mode="text", scaffold="retrieval", family="produce")
    history = [observed(item, "grammar_cloze", n) for n in (1, 2)]
    state = dict(non_typing_only=True, system_japanese_input=True, attempt_count=2)
    assert choose(item, history, state)["input_mode"] == "choice"
    assert choose(item, history, dict(state, non_typing_only=False))["input_mode"] == "text"
    kinds = list(item["question_templates"])
    assert all(row["input_mode"] == "choice" for row in practice_candidates(item, kinds, non_typing_only=True))
    assert [q["input_mode"] for q in guided_practice_sequence(item, kinds, non_typing_only=True)] == ["choice"] * 2
    cloze[1:] = [raw("unmet", mode="text", family="produce", scaffold="retrieval", background=["word:later"])]
    assert choose(item, history, state) is None
    assert not has_practice_candidate(item, "application", kinds, state)
    assert not guided_practice_sequence(item, kinds, non_typing_only=True)


@pytest.mark.parametrize("change", [dict(rating=1), dict(rating=3, retracted=True)])
def test_again_and_withdrawal_break_the_progression_but_keep_seen_questions(change):
    item = lesson()
    history = [observed(item, "grammar_cloze", 0), dict(observed(item, "grammar_cloze", 1), **change)]
    state = dict(attempt_count=2, explain_selection=True, due_at_utc="2031-01-01T00:00:00+00:00")
    before = deepcopy((history, state))
    expected = {"kind": "grammar_cloze", "variant": 2, "input_mode": "choice"}
    if change["rating"] == 1:
        expected["selection_reason"] = "requested_again"
    assert choose(item, history, state) == expected
    assert choose(item, history, dict(state, non_typing_only=True))["input_mode"] == "choice"
    assert before == (history, state)
    history.append(observed(item, "grammar_cloze", 2))
    assert choose(item, history, state)["selection_reason"] == "cued_step"
    history.append(observed(item, "grammar_transform", 0))
    assert choose(item, history, state)["selection_reason"] == "after_cue"


@pytest.mark.parametrize("rating", [1, 2, 3, 4])
def test_only_again_on_a_correct_cue_blocks_advancement(rating):
    item = lesson()
    history = [observed(item, "grammar_cloze", 0), dict(observed(item, "grammar_transform", 0), rating=rating)]
    plan = choose(item, history, dict(attempt_count=3, explain_selection=True))
    if rating == 1:
        assert plan["kind"] == "grammar_cloze" and plan["selection_reason"] == "requested_again"
    else:
        assert plan["kind"] == "grammar_transform" and plan["selection_reason"] == "after_cue"


def test_again_reason_requires_the_latest_independent_voluntary_choice():
    item = lesson()
    prior = dict(observed(item, "grammar_cloze", 0), rating=1)
    state = dict(attempt_count=1, explain_selection=True)
    assert choose(item, [prior], state)["selection_reason"] == "requested_again"
    for changes in (dict(rating=True), dict(assisted=True), dict(translation_opened=True), dict(assisted=None),
                    dict(correct=False, outcome="incorrect"), dict(outcome="revealed"), dict(scheduled=False),
                    dict(retracted=True), dict(role="exposure"), dict(question=dict(prior["question"], guided=True))):
        assert choose(item, [{**prior, **changes}], state).get("selection_reason") != "requested_again"
    for later in (dict(prior, role="exposure"), dict(prior, question=dict(prior["question"], revision="old"))):
        assert choose(item, [prior, later], state).get("selection_reason") != "requested_again"
    assert "selection_reason" not in choose(item, [prior], dict(state, explain_selection=False))
    plan = select_practice_plan(item, "application", ["grammar_cloze"], state, [prior], avoid=("grammar_cloze", 0))
    assert "selection_reason" not in plan


def test_two_recognition_successes_require_enabled_actual_retrieval():
    item = lesson()
    history = [observed(item, "grammar_cloze", n) for n in (0, 1)]
    assert choose(item, history, {"attempt_count": 2}) == {
        "kind": "grammar_transform", "variant": 1, "input_mode": "text"}


def test_cued_typing_does_not_claim_independent_production():
    item = lesson()
    history = [observed(item, "grammar_cloze", 0), observed(item, "grammar_transform", 0)]
    plan = choose(item, history, {"attempt_count": 2})
    assert plan["variant"] == 1 and plan["kind"] == "grammar_transform"
    assert question_scaffold(dict(raw("x", scaffold="retrieval"), kind="vocab_recall")) == "recognition"


@pytest.mark.parametrize("family", ["partial_segment_completion", "initial_mora_completion"])
def test_reviewed_local_completion_is_cued_without_rewriting_signed_metadata(family):
    from kanamemory.learning_store import free_retrieval

    item = lesson()
    partial = raw("partial", mode="text", scaffold="retrieval", family=family)
    item["question_templates"]["grammar_transform"][0] = partial
    question = build_learning_question(item, "grammar_transform", variant=0)
    assert question_scaffold(question) == "cued"
    assert not free_retrieval(question)
    assert question["practice"] == partial["practice"]
    assert question["assessment_contract"]["scaffold"] == "cued_retrieval"
    assert free_retrieval(build_learning_question(item, "grammar_transform", variant=1))
    assert free_retrieval({"input_mode": "text"})
    assert not free_retrieval({"input_mode": "text", "practice": {}})


def test_cue_projection_preserves_pending_and_rated_older_backups(tmp_path, monkeypatch):
    from kanamemory import learning_practice_policy as policy
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from record_test_support import decode_current
    from support.learning_store_fixtures import START, ready

    item = lesson()
    for template in item["question_templates"]["grammar_transform"][:2]:
        template["practice"].update(task_family="partial_segment_completion", scaffold="retrieval")
    with StudyStore(tmp_path / "source", time_zone="UTC") as store:
        learning = LearningStore(store)
        # Recreate this older release's projection while scoring and saving a
        # draft, then import the untouched backup under the current policy.
        with monkeypatch.context() as old:
            old.setattr(policy, "_PARTIAL_TEXT_FAMILIES", frozenset())
            learning.enroll(item, now=START)
            when = ready(learning, item["id"])
            scored, pending = [build_learning_question(item, "grammar_transform", variant=n) for n in (0, 1)]
            learning.append_questions(scored, now=when)
            submitted = learning.submit(scored["id"], scored["answer"], True, outcome="correct", now=when)
            assert submitted["assessment_contract"]["scaffold"] == "free_retrieval"
            assert learning.finalize(scored["id"], 3, now=when)["scheduled"]
            learning.append_questions(pending, now=when + timedelta(days=1))
            learning.save_draft(pending["id"], {"answer": "い", "presented": True})
            backup = store.export_backup()
    original = decode_current(backup)["tables"]
    with StudyStore(tmp_path / "restored", time_zone="UTC") as restored:
        restored.import_backup(backup)
        learning = LearningStore(restored)
        result = learning.get_question(scored["id"])
        assert result["assessment_contract"]["scaffold"] == "free_retrieval"
        result = learning.get_question(pending["id"])
        assert result["assessment_contract"]["scaffold"] == "cued_retrieval"
        assert result["draft"]["answer"] == "い"
        current = decode_current(restored.export_backup())["tables"]
        for table in ("learning_question", "learning_event", "learning_unit"):
            assert current[table] == original[table]


def _recovery_example():
    import json
    from kanamemory.learning_questions import template_fingerprint
    cid = "word:ticket"
    recall = raw("ticket", mode="text", scaffold="retrieval", family="kana_reading_recall")
    recall.update(prompt="车票", task="用平假名写出本课读音。", answer="きっぷ", accepted_answers=["きっぷ"],
                  known_wrong=["きぷ"], strict=True)
    recall["practice"]["target_spans"] = [dict(start=0, end=2, quote="车票")]
    other = raw("other", mode="text", scaffold="retrieval", family="produce")
    item = dict(id=cid, revision="r1", family="word", title="切符", meaning="车票", reading="きっぷ",
                instruction={"title": "切符", "meaning": "车票"}, abilities=["use"])
    table = {"vocab_recall": [recall, other], "vocab_orthography": [raw("one"), raw("two")]}
    history, receipts = [], {}
    for n, (kind, variant) in enumerate((("vocab_recall", 0), ("vocab_orthography", 0), ("vocab_orthography", 1))):
        template = table[kind][variant]
        event, qid = f"e{n}", f"q{n}"
        q = dict(template, kind=kind, variant=variant, target_id=cid, revision="r1", ability="use")
        saved = dict(q, id=qid, family="word", practice_source={"template_sha256": template_fingerprint(template)})
        receipts[event] = json.dumps(saved), None if n else "きぷ"
        history.append(dict(question=q, event_id=event, question_id=qid, role="primary", scheduled=True,
                            correct=bool(n), assisted=False, outcome="correct" if n else "incorrect"))
    return item, table, history, receipts


def test_due_word_returns_to_its_exact_failed_reading_only_when_already_ready_for_free_recall():
    from kanamemory.course_planning import carry_selection_reason
    item, table, history, receipts = _recovery_example()
    original = deepcopy((item, table, history, receipts))
    calls = []

    def read(cid, revision, ids):
        calls.append((cid, revision, ids))
        return receipts

    def plan(rows=history, *, avoid=None, **overrides):
        state = dict(explain_selection=True, word_recovery_attempts=read, attempt_count=3)
        return select_practice_plan(item, "use", list(table), dict(state, **overrides), rows,
                                    templates=table, shared=True, avoid=avoid)

    usual = plan(word_recovery_attempts=None)
    assert usual["variant"] == 1 and usual["input_mode"] == "text"
    assert plan(non_typing_only=True)["input_mode"] == "choice"
    assert plan(avoid=("vocab_recall", 0)) == usual
    assert plan(history[:2]).get("selection_reason") != "kana_recovery"
    assert not calls
    recovered = plan()
    assert recovered == dict(kind="vocab_recall", variant=0, input_mode="text", selection_reason="kana_recovery")
    assert calls == [(item["id"], "r1", ["e0", "e1", "e2"])]
    snapshot = {}
    carry_selection_reason(recovered, snapshot)
    assert snapshot == {"selection_reason": "kana_recovery"}
    assert (item, table, history, receipts) == original


@pytest.mark.parametrize("case", ["retracted", "translated", "assisted", "missing", "revision", "exposure",
                                    "changed", "binding", "guided", "same", "personal", "repeated", "last_gap"])
def test_kana_recovery_does_not_override_ordinary_selection_on_unconfirmed_evidence(case):
    import json
    item, table, history, receipts = _recovery_example()
    source = json.loads(receipts["e0"][0])
    if case == "missing":
        del receipts["e1"]
    elif case == "retracted":
        history[1]["retracted"] = True
    elif case == "translated":
        history[0]["translation_opened"] = True
    elif case == "assisted":
        history[0]["assisted"] = True
    elif case == "revision":
        history[1]["question"]["revision"] = "old"
    elif case == "exposure":
        history[1]["role"] = "exposure"
    elif case == "same":
        receipts["e0"] = receipts["e0"][0], "きっぷ"
    elif case == "personal":
        item["personal_reading"] = {"pending": True}
    elif case == "last_gap":
        history.append({})
    else:
        if case == "changed":
            source["id"] = "different"
        elif case == "binding":
            source["practice_source"] = []
        elif case == "repeated":
            source["selection_reason"] = "kana_recovery"
        elif case == "guided":
            source["guided"] = True
        receipts["e0"] = json.dumps(source), "きぷ"

    def choose_with(reader):
        return select_practice_plan(item, "use", list(table), dict(explain_selection=True, word_recovery_attempts=reader),
                                    history, templates=table, shared=True)

    assert choose_with(lambda *_: receipts) == choose_with(None)


def test_segment_reason_only_when_the_specific_contrast_changed_the_selected_variant(monkeypatch):
    from kanamemory import learning_practice_policy as policy, segment_recall

    item = {"id": "word:short", "revision": "r1", "family": "word"}
    q = dict(id="q", target_id=item["id"], revision="r1", kind="vocab_usage", ability="use",
             input_mode="text", prompt="请回应", answer="どういたしまして")
    history = [dict(question=q, role="primary", scheduled=True, correct=False, assisted=False, outcome="incorrect")]
    bank = [dict(kind="vocab_usage", variant=i, stage=1, input_mode="text", context=str(i), fingerprint=str(i),
                 family="partial_segment_completion", cued_text=True) for i in range(2)]
    monkeypatch.setattr(policy, "_candidate_questions", lambda *args, **kwargs: bank)

    def plan(match, explain=True):
        monkeypatch.setattr(segment_recall, "preferred_segment", lambda *args: match)
        state = dict(explain_selection=explain, segment_attempt=lambda *args: None, attempt_count=0)
        return select_practice_plan(item, "use", ["vocab_usage"], state, history)

    usual = plan(None)
    assert usual["variant"] == 0 and plan(0) == usual
    assert plan(1, False) == dict(usual, variant=1)
    assert plan(1) == dict(usual, variant=1, selection_reason="segment_followup")


def test_explaining_a_cued_step_and_its_followup_does_not_change_the_plan():
    item = lesson()
    state = {"explain_selection": True}
    assert "selection_reason" not in choose(item, [], state)
    history = [observed(item, "grammar_cloze", 0)]
    assert choose(item, history, state) == dict(choose(item, history), selection_reason="cued_step")
    history.append(observed(item, "grammar_transform", 0))
    assert choose(item, history, state) == dict(choose(item, history), selection_reason="after_cue")
    history[-1]["translation_opened"] = True
    assert "selection_reason" not in choose(item, history, state)


@pytest.mark.parametrize("kind,ability", [("vocab_meaning", "understanding"), ("vocab_orthography", "use")])
def test_two_recent_word_choices_do_not_repeat_the_last_one_after_a_clean_success(kind, ability):
    item = dict(id="word:small", revision="r1", family="word", title="窓", reading="まど",
                question_templates={kind: [raw("room"), raw("street")]})
    history = []
    for i in range(2):
        row = observed(item, kind, i)
        row["question"]["ability"] = ability
        history.append(dict(row, rating=3, occurred_at_utc=f"2031-02-02T08:{10*i:02d}:00+00:00"))
    state = dict(due_at_utc="2031-02-02T08:40:00+00:00", due_on_later_day=lambda *_: False,
                 attempt_count=2, known_background_ids=set())
    def pick(**changes):
        return select_practice_plan(item, ability, [kind], dict(state, **changes), history)["variant"]
    assert pick() == 0
    assert pick(non_typing_only=True) == 0
    assert pick(due_on_later_day=lambda *_: True) == 1
    item["question_templates"][kind][0]["practice"]["background_ids"] = ["word:future"]
    assert pick() == 1


def test_tiny_word_pool_rotates_after_free_success_only_on_same_study_day():
    item = dict(id="word:small", revision="r1", family="word", title="窓", reading="まど",
                question_templates={"vocab_usage": [raw("gap", mode="text", scaffold="cued")],
                                    "vocab_recall": [raw("bare", mode="text", scaffold="retrieval")]})
    def passed(kind, minute):
        row = observed(item, kind, 0)
        row["question"]["ability"] = "use"
        return dict(row, rating=3, occurred_at_utc=f"2031-02-02T08:{minute:02d}:00+00:00")

    cue, free = passed("vocab_usage", 0), passed("vocab_recall", 10)
    state = dict(due_at_utc="2031-02-02T08:20:00+00:00", due_on_later_day=lambda start, due: False,
                 known_background_ids=set(), system_japanese_input=True)
    def pick(*history, enabled=None, **changes):
        return select_practice_plan(item, "use", enabled or list(item["question_templates"]),
                                    dict(state, **changes), history)["kind"]

    assert pick(cue) == "vocab_recall"
    assert pick(cue, free) == "vocab_usage"
    assert pick(cue, free, passed("vocab_usage", 15)) == "vocab_recall"
    assert pick(cue, free, due_on_later_day=lambda *_: True) == "vocab_recall"
    assert pick(cue, free, due_at_utc="bad") == "vocab_recall"
    assert pick(cue, free, enabled=["vocab_recall"]) == "vocab_recall"
    assert pick(cue, free, non_typing_only=False, due_on_later_day=None) == "vocab_recall"
    item["question_templates"]["vocab_recall"].append(raw("alternate", mode="text", scaffold="retrieval"))
    assert pick(cue, free) == "vocab_recall"


def test_cued_step_gets_its_own_turn_after_recognition_and_then_a_fresh_context():
    item = lesson()
    item["question_templates"]["grammar_transform"][0]["practice"]["task_family"] = "partial_segment_completion"
    item["question_templates"]["grammar_transform"][0]["practice"]["scaffold"] = "retrieval"
    source, fresh = item["question_templates"]["grammar_transform"][1:]
    source["practice"]["task_family"] = "expression_recall"
    source["prompt"] = "请用礼貌方式请求对方开窗。"  # an expression prompt, not a Japanese sentence
    source["practice"]["target_spans"][0]["quote"] = source["prompt"][0]
    fresh["practice"]["task_family"] = "novel_dialogue_application"
    history = [observed(item, "grammar_cloze", 0)]
    assert choose(item, history)["variant"] == 0
    # A correct reorder is useful cue evidence, but does not skip the typed
    # local completion when it is the only successful previous activity.
    reorder = observed(item, "grammar_transform", 0)
    reorder["question"].update(input_mode="reorder")
    reorder["question"].pop("practice")
    assert choose(item, [reorder])["variant"] == 0
    history.append(observed(item, "grammar_transform", 0))
    plan = choose(item, history, {"met_sentences": lambda: {}})
    assert plan == {"kind": "grammar_transform", "variant": 2, "input_mode": "text"}
    # Start rotation on the familiar form. Only choosing a different
    # context over that form warrants the explicit change-of-sentence reason.
    state = dict(met_sentences=lambda: {}, attempt_count=0, explain_selection=True)
    assert choose(item, history, state) == dict(plan, selection_reason="context_retrieval")
    from kanamemory.learning_questions import template_fingerprint
    from kanamemory.question_sentences import spoken_units
    key = spoken_units(fresh["prompt"])[0]
    for retained in (({key}, set()), (set(), {(item["id"], template_fingerprint(fresh))})):
        after_exposure = choose(item, history, dict(state, transfer_exposures=lambda: retained))
        assert after_exposure["variant"] == 1
        assert after_exposure.get("selection_reason") != "context_retrieval"
    unrelated = dict(state, transfer_exposures=lambda: ({"別の文"}, {("other", template_fingerprint(fresh))}))
    assert choose(item, history, unrelated) == dict(plan, selection_reason="context_retrieval")
    history.append(observed(item, "grammar_transform", 2))
    assert choose(item, history, {"met_sentences": lambda: {}, "attempt_count": 4})["variant"] != 2


def test_successful_only_cue_is_not_immediately_repeated_during_recovery():
    item = lesson()
    history = [observed(item, "grammar_transform", 1, correct=False),
               observed(item, "grammar_transform", 0, correct=False),
               observed(item, "grammar_transform", 0)]
    # With other supported operations disabled, continue to a fresh
    # stimulus. A later miss may use the same local cue again.
    state = {"due_at_utc": "2031-01-01T00:00:00+00:00"}
    assert choose(item, history, state, ["grammar_transform"]) == {
        "kind": "grammar_transform", "variant": 2, "input_mode": "text"}
    assert choose(item, history[:-1], state, ["grammar_transform"])["variant"] == 0
    # Without any eligible independent input, another support operation
    # is still available instead of immediately reusing the cue.
    item["question_templates"]["grammar_transform"] = item["question_templates"]["grammar_transform"][:1]
    assert choose(item, history, state)["kind"] == "grammar_cloze"


@pytest.mark.parametrize("previous", ["clean", "assisted", "miss", "fresh_cue", "no_alternative", "locked"])
def test_second_recovery_can_vary_a_recently_passed_cue_without_removing_support(previous):
    item = lesson()
    table = item["question_templates"]
    table["grammar_reorder"] = [raw(name, mode="reorder", scaffold="cued", family="arrange")
                                for name in ("park", "bus", "airport")]
    if previous == "fresh_cue":
        table["grammar_transform"].append(raw("train", mode="text", scaffold="cued", family="transform"))
    if previous == "no_alternative":
        table["grammar_reorder"].pop()
    if previous == "locked":
        table["grammar_reorder"][-1]["practice"]["opens_after_reviews"] = 30
    history = [
        observed(item, "grammar_transform", 1, correct=False),
        observed(item, "grammar_transform", 0, correct=previous != "miss", assisted=previous == "assisted"),
        observed(item, "grammar_reorder", 0),
        observed(item, "grammar_transform", 2, correct=False),
        observed(item, "grammar_reorder", 1),
    ]
    before = deepcopy(history)
    plan = choose(item, history)
    if previous == "clean":
        assert plan == {"kind": "grammar_reorder", "variant": 2, "input_mode": "reorder"}
        assert choose(item, history, kinds=["grammar_transform"])["variant"] == 0
        assert choose(item, [*history, observed(item, "grammar_reorder", 2)])["kind"] == "grammar_transform"
    else:
        assert plan == {"kind": "grammar_transform", "variant": 3 if previous == "fresh_cue" else 0,
                        "input_mode": "text"}
    assert history == before


def test_support_after_another_miss_varies_non_typing_cues_of_the_same_level():
    item = lesson()
    table = item["question_templates"]
    table["grammar_transform"].pop(0)
    table["grammar_cloze"] = [raw("first", mode="multi_cloze", scaffold="cued", family="slot")]
    table["grammar_reorder"] = [raw(name, mode="reorder", scaffold="cued", family="arrange")
                                for name in ("park", "bus", "airport")]
    history = [observed(item, "grammar_transform", 0, correct=False),
               observed(item, "grammar_cloze", 0), observed(item, "grammar_reorder", 0),
               observed(item, "grammar_transform", 1, correct=False), observed(item, "grammar_reorder", 1)]
    assert choose(item, history) == {"kind": "grammar_reorder", "variant": 2, "input_mode": "reorder"}
    table["grammar_reorder"].pop()
    assert choose(item, history)["kind"] == "grammar_cloze"


def test_disabled_retrieval_does_not_create_a_question_or_change_due():
    item = lesson()
    history = [observed(item, "grammar_cloze", n) for n in (0, 1)]
    state = {"due_at_utc": "2031-01-01T00:00:00+00:00", "probe_due_at_utc": "2027-01-01T00:00:00+00:00"}
    before = deepcopy(state)
    result = choose(item, history, state, ["grammar_cloze"])
    assert result["kind"] == "grammar_cloze" and state == before
    assert select_practice_plan(item, "application", [], state, history) is None


def test_actual_error_returns_support_with_another_context():
    item = lesson()
    history = [observed(item, "grammar_transform", 1, correct=False)]
    result = choose(item, history)
    assert result == {"kind": "grammar_transform", "variant": 0, "input_mode": "text"}


@pytest.mark.parametrize("interruption", [
    {"correct": False}, {"correct": False, "outcome": "revealed"}, {"assisted": True},
])
def test_one_success_after_interruption_gets_a_cued_variation_before_independent_recall(interruption):
    item = lesson()
    history = [observed(item, "grammar_cloze", 0), observed(item, "grammar_cloze", 1),
               observed(item, "grammar_transform", 1, **interruption),
               observed(item, "grammar_cloze", 2)]
    state = {"attempt_count": 7, "due_at_utc": "2031-01-01T00:00:00+00:00"}
    before = deepcopy(state)
    plan = choose(item, history, state)
    assert plan == {"kind": "grammar_transform", "variant": 0, "input_mode": "text"}
    history.append(observed(item, "grammar_transform", 0))
    state["attempt_count"] += 1
    plan = choose(item, history, state)
    assert plan == {"kind": "grammar_transform", "variant": 2, "input_mode": "text"}
    assert state["due_at_utc"] == before["due_at_utc"]


def test_reported_guess_rechecks_a_fresh_reading_choice_without_changing_the_score(monkeypatch):
    from kanamemory import learning_practice_policy as policy
    word = dict(id="word:letter", family="word", revision="1")
    first = dict(kind="vocab_reading_choice", target_id=word["id"], ability="reading", revision="1",
                 input_mode="choice", prompt="手紙", task="読み方", answer="てがみ", choices=["てがみ", "てかみ"])
    other = dict(first, choices=["てがみ", "でがみ"])
    typed = dict(first, kind="vocab_reading", input_mode="text", choices=[])
    bank = [first, other, typed]

    def candidates(*args, **kwargs):
        for i, q in enumerate(bank):
            yield dict(policy._descriptor(q), kind=q["kind"], input_mode=q["input_mode"], variant=i)
    monkeypatch.setattr(policy, "_candidate_questions", candidates)
    answer = dict(question=first, correct=True, outcome="correct", scheduled=True, assisted=False,
                  rating=3, role="primary", reading_uncertain=True)
    before = deepcopy(answer)

    def plan(history):
        return select_practice_plan(word, "reading", [], {"explain_selection": True}, history)
    again = plan([answer])
    assert again["kind"] == "vocab_reading_choice" and again["variant"] == 1
    assert again["selection_reason"] == "reading_uncertain"
    assert answer == before
    assert plan([dict(answer, retracted=True)]).get("selection_reason") != "reading_uncertain"
    clean = dict(answer, question=other, reading_uncertain=False)
    assert plan([answer, clean])["kind"] == "vocab_reading"
    bank.remove(other)
    assert plan([answer])["kind"] == "vocab_reading"
    assert plan([clean, clean])["kind"] == "vocab_reading"
    bank.remove(typed)
    assert plan([answer]).get("selection_reason") is None
    difficult = dict(clean, rating=2)
    assert plan([difficult, difficult])["selection_reason"] == "reading_before_choices"
    for broken in (answer, dict(clean, assisted=True), dict(clean, rating=1), dict(clean, retracted=True),
                   dict(clean, correct=False, outcome="incorrect")):
        assert plan([difficult, broken]).get("selection_reason") != "reading_before_choices"


@pytest.mark.parametrize("correct,reason", [(False, "change_after_misses"), (True, "check_another_form")])
def test_alternate_task_requires_two_same_kind_attempts_and_fresh_equal_support(correct, reason):
    from kanamemory.learning_practice_policy import _alternate_task

    row = dict(question={"kind": "grammar_cloze"}, role="primary", scheduled=True, context="door",
               correct=correct, rating=3 if correct else 1, outcome="correct" if correct else "incorrect")
    chosen = dict(kind="grammar_cloze", stage=0, input_mode="choice")
    peer = dict(kind="grammar_reorder", stage=0, input_mode="reorder", context="window", fingerprint="new")
    pool = [(1, peer), (2, dict(peer, stage=2)), (3, dict(peer, relaxed=True)), (4, dict(peer, context="door"))]
    assert _alternate_task([row, row], pool, chosen, set(), set()) == ([(1, peer)], reason)
    assert not _alternate_task([row, row], pool, chosen, {"new"}, set())[0]
    assert not _alternate_task([row, row], pool, chosen, set(), {1})[0]
    for change in (dict(scheduled=False), dict(assisted=True), dict(retracted=True),
                   dict(question={"kind": "grammar_transform"}), dict(reading_uncertain=True)):
        assert not _alternate_task([row, dict(row, **change)], pool, chosen, set(), set())[0]


def test_spelling_difficulties_are_not_erased_by_a_different_word_task():
    from kanamemory.learning_practice_policy import _waiting_word_task
    miss = dict(question={"kind": "vocab_orthography"}, outcome="incorrect", rating=1)
    recall = dict(question={"kind": "vocab_recall"}, outcome="correct", rating=3)
    assert _waiting_word_task([miss, recall, miss]) is None
    assert _waiting_word_task([miss, recall, miss, recall]) == "vocab_orthography"
    for resolved in (dict(miss, outcome="correct", rating=3), dict(miss, assisted=True)):
        assert _waiting_word_task([miss, miss, resolved, recall]) is None


def test_assisted_success_does_not_promote_scaffolding():
    item = lesson()
    history = [observed(item, "grammar_cloze", 0, assisted=True)]
    result = choose(item, history)
    assert result["kind"] == "grammar_cloze" and result["variant"] != 0


def test_opened_translation_breaks_clean_streak_without_regrading_either_attempt():
    item = lesson()
    history = [observed(item, "grammar_cloze", n) for n in (0, 1)]
    independent = choose(item, history)
    history[-1]["translation_opened"] = True
    before = deepcopy(history)
    result = choose(item, history)
    assert history == before
    assert result == choose(item, [history[0], observed(item, "grammar_cloze", 1, assisted=True)])
    assert result != independent


def test_exposure_only_success_is_not_independent_production_evidence():
    item = lesson()
    history = [observed(item, "grammar_cloze", n) for n in (0, 1)]
    for row in history:
        row.update(role="exposure", scheduled=False)
    result = choose(item, history)
    assert result["kind"] == "grammar_cloze" and result["variant"] == 2


def test_same_kind_changes_actual_context_and_not_only_choice_order():
    item = lesson()
    history = [observed(item, "grammar_cloze", 0)]
    result = choose(item, history, kinds=["grammar_cloze"])
    assert result["variant"] == 1
    duplicate = deepcopy(item["question_templates"]["grammar_cloze"][0])
    duplicate["choices"].reverse()
    item["question_templates"]["grammar_cloze"].insert(1, duplicate)
    result = choose(item, history, kinds=["grammar_cloze"])
    assert result["variant"] == 2


def test_first_grammar_prefers_less_vocabulary_even_before_the_first_word_score():
    item = lesson()
    item["question_templates"] = {"grammar_cloze": [
        raw("first", background=["word:a", "word:b"]), raw("second", background=["word:b"]),
        raw("third", background=["word:c"])]}
    state = {"known_background_ids": {"word:a", "word:b"}, "word_answers": lambda: {},
             "explain_selection": True}
    plan = choose(item, state=state)
    assert (plan["variant"], plan["selection_reason"]) == (1, "background_word")
    assert choose(item, state=dict(state, review_count=1))["variant"] == 0
    assert choose(item, state=dict(state, word_answers=lambda: {
        "word:a": {"understanding", "reading"}}))["variant"] == 0


def test_reading_breaks_a_first_grammar_tie_without_changing_reviews_or_prompting_a_new_word():
    item = lesson()
    item["question_templates"] = {"grammar_cloze": [
        raw("first", background=["word:a"]), raw("second", background=["word:b"]),
        raw("third", background=["word:c"])]}
    state = {"known_background_ids": {"word:a", "word:b"},
             "word_answers": lambda: {"word:a": {"understanding"}, "word:b": {"reading"},
                                      "word:c": {"reading", "understanding"}}}
    assert choose(item, state=state)["variant"] == 1
    explained = dict(state, explain_selection=True)
    assert choose(item, state=explained)["selection_reason"] == "background_reading"
    more = dict(explained, word_answers=lambda: {"word:b": {"reading", "understanding"}})
    assert choose(item, state=more)["selection_reason"] == "background_word"
    # The usual order would already have chosen the first template.
    same = dict(explained, word_answers=lambda: {"word:a": {"reading", "understanding"}})
    assert "selection_reason" not in choose(item, state=same)
    assert "selection_reason" not in choose(item, state=dict(explained, word_answers=lambda: {}))
    def forbidden():
        pytest.fail("a review read first-contact evidence")
    assert choose(item, state=dict(state, review_count=1, word_answers=forbidden))["variant"] == 0
    assert choose(item, state=dict(state, word_answers=lambda: {}))["variant"] == 0
    history = [observed(item, "grammar_cloze", 1)]
    assert choose(item, history, dict(state, word_answers=forbidden))["variant"] == 0


def test_unknown_background_is_not_silently_assumed_from_enrollment():
    item = lesson()
    item["question_templates"] = {"grammar_cloze": [raw("x", background=["word:unknown"])]}
    # Design 11 §5 D4/D5 (R1): the only template is served by the relaxed pass, still flagged as
    # one unmet requirement; enrollment never makes the background known.
    assert choose(item) == {"kind": "grammar_cloze", "variant": 0, "input_mode": "choice"}
    assert [c["relaxed"] for c in practice_candidates(item, ["grammar_cloze"])] == [1]
    assert choose(item, state={"known_background_ids": ["word:unknown"]})["variant"] == 0
    assert "relaxed" not in next(practice_candidates(item, ["grammar_cloze"], known_background_ids=["word:unknown"]))


@pytest.mark.parametrize("missing", ["word:old", "grammar:prior"])
def test_listening_reserve_waits_for_its_actual_background_without_blocking_other_practice(missing):
    from kanamemory.learning_practice_policy import has_practice_candidate
    kind = "listening_comprehension"
    required = {"word:old", "grammar:prior"}
    target = dict(id="word:synthetic", title="昨日", family="word", revision="1", abilities=["listening"])
    hold = raw("market", family="unseen_short_sentence_listening", background=sorted(required))
    hold.update(audio_text="昨日買いました。", requires_audio=True)
    hold["practice"]["opens_after_reviews"] = 3
    table = {kind: [hold]}
    options = dict(templates=table, shared=True)
    state = dict(review_count=3, known_background_ids=required - {missing}, non_typing_only=True,
                 early_allowance=True, gloss_allowance=True, enrolled_ids=lambda: required)

    def choose_at(settings):
        offered = has_practice_candidate(target, "listening", [kind], settings, **options)
        plan = select_practice_plan(target, "listening", [kind], settings, [], **options)
        assert offered == bool(plan)
        return plan

    assert not choose_at(state)
    ready = dict(state, known_background_ids=required)
    assert not choose_at(dict(ready, review_count=2))
    assert choose_at(ready)["variant"] == 0
    other = deepcopy(hold)
    other["practice"]["opens_after_reviews"] = 0
    other["audio_text"] = "昨日は休みでした。"
    table[kind].append(other)
    assert choose_at(state)["variant"] == 1


def test_malformed_metadata_is_not_a_legacy_escape_hatch():
    item = lesson()
    item["question_templates"] = {"grammar_cloze": [raw("x")]}
    item["question_templates"]["grammar_cloze"][0]["practice"]["reviewed"] = False
    assert choose(item) is None


@pytest.mark.parametrize("extra", [
    {"opens_after_reviews": 0}, {"opens_after_reviews": 40}, {"scenario_id": "s"},
    {"scenario_id": "station_ticket_office", "opens_after_reviews": 6}, {"scenario_id": "a" * 64},
])
def test_pacing_keys_are_accepted_practice_metadata(extra):
    from kanamemory.learning_questions import validate_practice
    template = raw("x")
    template["practice"].update(extra)
    assert validate_practice(template, target_id=CID) == template["practice"]


@pytest.mark.parametrize("extra", [
    {"opens_after_reviews": -1}, {"opens_after_reviews": 41}, {"opens_after_reviews": True},
    {"opens_after_reviews": 2.0}, {"opens_after_reviews": "2"}, {"opens_after_reviews": None},
    {"scenario_id": ""}, {"scenario_id": "Station"}, {"scenario_id": "1st"}, {"scenario_id": "a-b"},
    {"scenario_id": "a" * 65}, {"scenario_id": "station\n"}, {"scenario_id": 7}, {"scenario_id": None},
    {"opens_after": 2}, {"scenario": "station"},
])
def test_malformed_pacing_keys_are_rejected_like_any_other_practice_metadata(extra):
    from kanamemory.learning_questions import validate_practice
    template = raw("x")
    template["practice"].update(extra)
    with pytest.raises(ValueError):
        validate_practice(template, target_id=CID)
    item = lesson()
    item["question_templates"] = {"grammar_cloze": [template]}
    assert choose(item) is None  # Malformed metadata is not a legacy escape hatch.


def test_legacy_templates_still_work_without_metadata_and_are_not_mutated():
    item = lesson()
    for values in item["question_templates"].values():
        for value in values:
            value.pop("practice")
    before = deepcopy(item)
    result = choose(item)
    assert result["kind"] == "grammar_cloze" and item == before


def test_legacy_text_probe_due_is_ignored_while_retrieval_classification_stays():
    item = lesson()
    for values in item['question_templates'].values():
        for value in values:
            value.pop('practice')
    # Legacy probe_due_at_utc no longer forces early free-retrieval; normal 2-success progression still does.
    state = {'attempt_count': 2, 'probe_due_at_utc': '2026-10-31T12:00:00+00:00',
             'due_at_utc': '2026-11-03T12:00:00+00:00'}
    assert choose(item, state=state)['kind'] == 'grammar_cloze'
    history = [observed(item, 'grammar_cloze', 0), observed(item, 'grammar_cloze', 1)]
    result = choose(item, history, state=state)
    assert result['kind'] == 'grammar_transform' and result['input_mode'] == 'text'
    assert question_scaffold({'kind':'grammar_transform','input_mode':'text'}) == 'retrieval'
    # Explicitly reviewed new tasks still require independent retrieval evidence.
    assert question_scaffold(dict(raw('x', mode='text', scaffold='cued'), kind='grammar_transform')) == 'cued'


def test_coverage_slot_visits_an_uncovered_family_instead_of_repeating_recall():
    item = lesson()
    history = [observed(item, "grammar_transform", 1), observed(item, "grammar_transform", 2),
               observed(item, "grammar_transform", 0)]
    result = choose(item, history, {"attempt_count": 3})
    assert result["kind"] == "grammar_cloze"


def test_foreign_ability_and_revision_do_not_diagnose_current_task():
    item = lesson()
    history = [observed(item, "grammar_transform", 2, correct=False)]
    history[0]["question"]["ability"] = "understanding"
    assert choose(item, history) == choose(item)
    history[0]["question"].update(ability="application", revision="other")
    assert choose(item, history) == choose(item)


def test_selector_uses_registered_append_provider_without_reindexing(monkeypatch):
    from kanamemory import learning_questions
    item = lesson()
    extra = raw("added", mode="text", scaffold="retrieval", family="produce")
    combined = deepcopy(item["question_templates"])
    combined["grammar_transform"].append(extra)
    monkeypatch.setattr(learning_questions, "practice_templates", lambda target: combined, raising=False)
    history = [observed(item, "grammar_transform", i) for i in (1, 2)]
    assert choose(item, history, {"attempt_count": 2})["variant"] == 3


def test_only_latest_24_completed_observations_affect_selection():
    item = lesson()
    recent = [observed(item, "grammar_cloze", n % 3) for n in range(24)]
    old = [observed(item, "grammar_transform", 0, correct=False)] * 100
    assert choose(item, old + recent, {"attempt_count": 24}) == choose(item, recent, {"attempt_count": 24})


# ---- Listening tasks that differ only in what is read aloud

HEARD = "vocab_audio_meaning"
# Literal digests from before the audio text joined the listening fingerprint. Do not edit to follow a change:
# completed history is matched to candidates by these values.
FORMER_FINGERPRINTS = [
    ({"kind": "vocab_meaning", "prompt": "切符", "task": "这个词在本课中的意思是？", "answer": "票",
      "choices": ["票", "邮票"], "audio_text": "きっぷ"},
     "9334e805b26ccf1c7b0b2ec6bf8d068969f8ae7d43e040a4ba53e3586aadc931"),
    ({"kind": "vocab_reading", "input_mode": "text", "prompt": "切符", "task": "写出假名读法。", "answer": "きっぷ"},
     "cbae639fb8ece7a0f23b202db7c9ce0895dd7b16825a117f0ddedd74c4c1a542"),
    ({"kind": "grammar_cloze", "input_mode": "choice", "prompt": "本を読んで（　）。", "task": "", "answer": "います",
      "choices": ["います", "でした"]},
     "0db15459e9cd7ec721a86f30055f832b0f6b2a87532742f38163d417a682ae86"),
    ({"kind": "vocab_context_choice", "prompt": "（　）を買います。", "task": "文脈で選ぶ", "answer": "切符",
      "choices": ["切符", "切手"]},
     "2e8e2c740c9572b40cb9fa22f30c9e0ea9426eb8b4cbbbba9cea1ba0af47bb34"),
    ({"kind": "vocab_audio_word", "prompt": "音声を聞いて、単語を選んでください。", "task": "聞いて、単語を選ぶ",
      "answer": "切符", "choices": ["切符", "切手", "雑誌", "火"], "audio_text": "きっぷ"},
     "3c65894a2ac46893c5708c4937cd3fa6b50a71f0dabdca21bc05e7b22ff1cbe9"),
    ({"kind": "vocab_reading_choice", "prompt": "切符", "task": "読み方", "answer": "きっぷ",
      "choices": ["きっぷ", "きぷ", "ぎっぷ", "きっふ"]},
     "255963296f5d343f931f11e97c4889278f405c82f049d171bcf233cf984040e4"),
    ({"prompt": "x", "answer": "y", "audio_text": "z"},
     "9a4718e008391506feb232c6db95effed7a1579c8aefa32cfea69438d7f1a967"),
    # A listening question without audio text (an old or projected snapshot) keeps its former digest too.
    ({"kind": HEARD, "prompt": "音声", "task": "听音频，选择意思。", "answer": "票", "choices": ["票", "邮票"]},
     "6203618ab35f5473fe4f61d81a36cf2c21d3b5a33a19ce5525c16f71b942a0dc"),
]


def heard(audio, **extra):
    return {"prompt": "音声", "task": "听音频，选择意思。", "answer": "票", "choices": ["票", "邮票"],
            "audio_text": audio, "feedback": "说明", **extra}


def heard_lesson(*audio, kind=HEARD):
    return {"id": "word:policy-heard", "revision": "1", "family": "word", "title": "切符", "reading": "きっぷ",
            "meaning": "票", "abilities": ["listening"], "instruction": {"rule": "名词。", "example": "切符"},
            "question_templates": {kind: [heard(text) for text in audio]}}


@pytest.fixture
def no_word_pool(monkeypatch):
    """Keep the generated sound kinds out: the lesson has only its authored listening templates."""
    from kanamemory import learning_questions
    monkeypatch.setattr(learning_questions, "_word_pool", lambda: ())


@pytest.mark.parametrize("question, digest", FORMER_FINGERPRINTS, ids=lambda value: None)
def test_fingerprints_without_a_heard_stimulus_keep_their_former_digests(question, digest):
    assert _fingerprint(question) == digest


@pytest.mark.parametrize("kind, former", [
    (HEARD, "6203618ab35f5473fe4f61d81a36cf2c21d3b5a33a19ce5525c16f71b942a0dc"),
    ("listening_comprehension", "590aa0d16343d57979085b4448a3b68b171876f28244ea72ab9d3f67b32c4957")])
def test_heard_stimulus_fingerprint_includes_the_normalized_audio_text(kind, former):
    first, second = (_fingerprint(dict(heard(text), kind=kind)) for text in ("きっぷ", "切符を 買います。"))
    assert len({first, second, former}) == 3
    assert _fingerprint(dict(heard(" きっ ぷ\n"), kind=kind)) == first  # normalized like every other field
    # Choice order and options are not the stimulus of these kinds.
    assert _fingerprint(dict(heard("きっぷ"), kind=kind, choices=["邮票", "票", "车"])) == first


@pytest.mark.parametrize("kind", [HEARD, "listening_comprehension"])
def test_templates_differing_only_in_audio_text_are_separate_candidates(no_word_pool, kind):
    item = heard_lesson("きっぷ", "きって", "きっぷ", kind=kind)
    candidates = list(practice_candidates(item, [kind]))
    # The third template repeats the first one's audio text: still one stimulus.
    assert [c["variant"] for c in candidates] == [0, 1]
    assert len({c["fingerprint"] for c in candidates}) == 2
    for candidate in candidates:
        question = build_learning_question(item, kind, variant=candidate["variant"])
        assert question["audio_text"] and _fingerprint(question) == candidate["fingerprint"]


def test_an_answered_listening_task_is_recognised_by_its_audio_text(no_word_pool):
    item = heard_lesson("きっぷ", "きって")

    def answered(variant):
        snapshot = build_learning_question(item, HEARD, variant=variant)
        return {"question": snapshot, "correct": True, "assisted": False, "outcome": "correct",
                "scheduled": True, "role": "primary"}
    state = {"attempt_count": 0}  # No rotation: only the recent stimulus decides.
    assert select_practice_plan(item, "listening", [HEARD], state, [])["variant"] == 0
    assert select_practice_plan(item, "listening", [HEARD], state, [answered(0)])["variant"] == 1
    assert select_practice_plan(item, "listening", [HEARD], state, [answered(1)])["variant"] == 0


def test_rotate_actual_audio_even_when_the_prompt_changes_or_every_choice_is_recent(no_word_pool):
    kind = "listening_comprehension"
    item = heard_lesson("Ａ：切符を買います。", "駅まで歩きます。", "切符を 買います！", kind=kind)
    item["question_templates"][kind][2]["task"] = "选出刚刚听到的动作。"
    state = {"met_sentences": lambda: {}, "attempt_count": 0}
    history = [{"question": build_learning_question(item, kind, variant=i)} for i in (1, 0)]
    original = deepcopy(history)
    for count in range(7):
        state["attempt_count"] = count
        assert select_practice_plan(item, "listening", [kind], state, history)["variant"] == 1
    assert history == original
    # Consolidation's explicit skip wins over the audio preference.
    assert select_practice_plan(item, "listening", [kind], state, history, avoid=(kind, 1))["variant"] != 1
    history[-1]["question"]["revision"] = "obsolete"
    assert select_practice_plan(item, "listening", [kind], state, history)["variant"] != 1


def test_competing_listening_sentences_use_whole_matches_only_after_gates(no_word_pool):
    kind = "listening_comprehension"
    item = heard_lesson("スーパーへ行きます。", "スパへ行きます。", kind=kind)
    calls = []
    def read():
        calls.append(1)
        return {"スーパーへ行きます"}
    state = {"met_sentences": lambda: {}, "exposed_audio": read}
    assert select_practice_plan(item, "listening", [kind], state, [], avoid=(kind, 1))["variant"] == 0
    assert not calls
    assert select_practice_plan(item, "listening", [kind], state, [])["variant"] == 1
    assert calls == [1]
    state["explain_selection"] = True
    plan = select_practice_plan(item, "listening", [kind], state, [])
    assert plan["selection_reason"] == "listening_sentence_change"
    assert calls == [1, 1]
    state["exposed_audio"] = lambda: {"スパへ行きます"}
    assert "selection_reason" not in select_practice_plan(item, "listening", [kind], state, [])
    state["exposed_audio"] = lambda: {"スーパーへ行きます", "スパへ行きます"}
    assert select_practice_plan(item, "listening", [kind], state, [])["variant"] == 0
    assert "selection_reason" not in select_practice_plan(item, "listening", [kind], state, [])


def test_listening_segment_match_never_beats_a_whole_repeat_or_changes_the_task(no_word_pool):
    kind = "listening_comprehension"
    item = heard_lesson("駅まで歩きます。行きますか。", "バスで帰ります。", kind=kind)
    state = dict(met_sentences=lambda: {}, exposed_audio=lambda: set(), explain_selection=True)

    def choose_audio(parts, **kwargs):
        return select_practice_plan(item, "listening", [kind], dict(state, exposed_segments=lambda: parts), [], **kwargs)

    assert choose_audio({"駅まで歩きます"})["selection_reason"] == "listening_part_change"
    assert choose_audio({"行きますか"})["variant"] == 1
    assert choose_audio({"行きます"})["variant"] == 0
    assert choose_audio({"駅まで歩きます"}, avoid=(kind, 1))["variant"] == 0
    assert "selection_reason" not in choose_audio({"駅まで歩きます", "バスで帰ります"})
    state["exposed_audio"] = lambda: {"バスで帰ります"}
    assert choose_audio({"駅まで歩きます"})["variant"] == 0


def test_support_rotates_to_fresh_lower_stage_before_repeating_recent_cued_task():
    item = lesson()
    # First retrieval lapse picks the sole cued (stage=1) task.
    first_lapse = [observed(item, "grammar_transform", 1, correct=False)]
    assert choose(item, first_lapse) == {"kind": "grammar_transform", "variant": 0, "input_mode": "text"}
    # After passing that cued task and lapsing again on retrieval, do not immediately repeat the
    # same recent cued task while fresh recognition (stage=0) support tasks remain available.
    second_lapse = [
        observed(item, "grammar_transform", 1, correct=False),
        observed(item, "grammar_transform", 0, correct=True),
        observed(item, "grammar_transform", 1, correct=False),
    ]
    plan = choose(item, second_lapse)
    assert plan["kind"] == "grammar_cloze" and plan["input_mode"] == "choice"
