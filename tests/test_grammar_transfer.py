"""Cross-word checks cannot create mistakes or bypass the normal practice pool."""
from copy import deepcopy
from datetime import datetime, timedelta
import json

import pytest

from kanamemory import content_pack, grammar_transfer as transfer, learning_questions as questions
from kanamemory.learning_practice_policy import select_practice_plan
from kanamemory.material_review import item_fingerprint
from support.learning_practice_policy_support import CID, lesson, raw


KIND = "grammar_transform"
WORDS = tuple(f"word:sample-{i}" for i in range(4))


@pytest.fixture
def bank(monkeypatch):
    item = lesson()
    variants = [raw(f"station-{i}", mode="text", scaffold="retrieval", family="produce",
                    background=[word]) for i, word in enumerate(WORDS)]
    for template in variants:
        template["known_wrong"] = ["見るて", "みるて", "見って"]
    item["question_templates"][KIND] = variants
    entry = {"item_fingerprint": item_fingerprint(item), "templates": {KIND: {}}}
    for index, template in enumerate(variants):
        entry["templates"][KIND][questions.template_fingerprint(template)] = {
            "word": WORDS[index], "rule": "other" if index == 2 else "shape",
            "errors": {"見るて": "extra_ru", "みるて": "extra_ru", "見って": "extra_tsu"}}
    document = {"schema_version": 1, "items": {CID: entry}}
    original = content_pack.load_core_namespace
    monkeypatch.setattr(content_pack, "load_core_namespace", lambda name, default=None:
                        document if name == transfer.NAMESPACE else original(name, default))
    monkeypatch.setattr(questions, "_practice_source", lambda item, kind, template: {
        "schema_version": 1, "item_fingerprint": item_fingerprint(item),
        "template_sha256": questions.template_fingerprint(template)})
    return item, document


def test_optional_mapping_rejects_unbounded_or_inexact_errors(bank):
    item, document = bank
    assert transfer.validate_namespace(document) == document
    for invalid in ({"word": CID}, {"rule": "x y"}, {"errors": {}},
                    {"errors": {"": "x"}}, {"errors": {" 見るて": "x"}},
                    {"errors": {str(i): "x" for i in range(25)}}, {"display": "unknown"}):
        bad = deepcopy(document)
        entry = bad["items"][CID]
        next(iter(entry["templates"][KIND].values())).update(invalid)
        with pytest.raises(content_pack.ContentPackError):
            content_pack._validate_shard_value(transfer.NAMESPACE, content_pack.WHOLE_KEY, bad)
        with pytest.raises(content_pack.ContentPackError):
            content_pack._validate_shard_value(transfer.NAMESPACE, content_pack.ITEM_PREFIX + CID, entry)
    with pytest.raises(ValueError):
        transfer.validate_namespace(dict(document, schema_version=True))


def test_audit_excludes_unknown_surfaces_even_from_a_simulated_full_background(bank, monkeypatch):
    from kanamemory import learning_content
    from tools.check_grammar_transfer import audit
    item, doc = bank
    entry = doc["items"][CID]
    mappings = entry["templates"][KIND]
    for row in mappings.values():
        row["rule"] = "shape"
    def lookup(cid):
        if cid == CID:
            return item
        return {"id": cid, "family": "word", "abilities": ["understanding", "reading"]}
    monkeypatch.setattr(learning_content, "get_learning_item", lookup)
    report = audit(doc)
    assert report["passed"] and report["usable_forms"] == 12
    assert [row["distinct_words"] for row in report["groups"]] == [4, 4]
    original = questions.template_requires
    token = questions.OOV_TOKEN_PREFIX + "一口"
    def requires(item, kind, raw):
        ids = original(item, kind, raw)
        return ids | {token} if ids and set(WORDS[:2]).intersection(ids) else ids
    monkeypatch.setattr(questions, "template_requires", requires)
    eligible = dict(transfer._eligible_templates(item, questions.practice_templates(item), entry, {*WORDS, token}))
    assert set(eligible) == {(KIND, 2), (KIND, 3)}
    report = audit(doc)
    assert not report["passed"] and report["thin_groups"] == 2
    assert [r["surfaces"] for r in report["problems"]] == [["一口"], ["一口"]]
    monkeypatch.setattr(questions, "template_requires", original)
    next(iter(mappings.values()))["errors"]["依頼"] = "extra_ru"
    report = audit(doc)
    assert not report["passed"] and report["problems"][0]["issue"] == "not_incorrect"
    entry["item_fingerprint"] = "0" * 64
    assert {r["issue"] for r in audit(doc)["problems"]} == {"lesson_mismatch"}


def history_for(item, *sequence):
    history, receipts = [], {}
    for i, (variant, form) in enumerate(sequence):
        q = questions.build_learning_question(item, KIND, variant=variant)
        event = f"event-{i}"
        history.append({"question": q, "event_id": event, "question_id": q["question_id"],
                        "scheduled": True, "role": "primary", "assisted": False,
                        "correct": False, "outcome": "incorrect"})
        receipts[event] = (deepcopy(q), form)
    return history, receipts


def state_for(receipts):
    return {"attempt_count": 2, "review_count": 2, "known_background_ids": WORDS,
            "transfer_answers": lambda: {w: {"understanding", "reading"} for w in WORDS},
            "transfer_attempts": lambda cid, revision, ids: {
                event: (json.dumps(q), text) for event, (q, text) in receipts.items()}}


def plan(item, history, state, avoid=None):
    return select_practice_plan(item, "application", [KIND], state, history,
                                templates=questions.practice_templates(item), shared=True, avoid=avoid)


def test_two_distinct_misses_can_change_only_the_selected_variant(bank):
    item, document = bank
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = state_for(receipts)
    original = deepcopy((history, receipts, document))
    usual = plan(item, history, dict(state, transfer_attempts=None))
    assert usual["variant"] == 2
    assert plan(item, history, state) == dict(usual, variant=3)
    explain = dict(state, explain_selection=True)
    assert plan(item, history, explain) == dict(usual, variant=3, selection_reason="grammar_transfer")
    assert plan(item, history, explain, avoid=(KIND, 2)).get("selection_reason") is None
    assert plan(item, history, state, avoid=(KIND, 3)) == usual
    assert plan(item, history, dict(state, known_background_ids=WORDS[:3])) == usual
    assert plan(item, history, dict(state, non_typing_only=True)) is None
    assert (history, receipts, document) == original


@pytest.mark.parametrize("source", ["sentence", "template", "lesson", "audio", "hidden", "unopened", "not_heard"])
def test_transfer_checks_beyond_recent_history_without_removing_the_normal_candidate(bank, source):
    from unittest.mock import Mock
    from kanamemory.course_planning import PassFacts
    item, _ = bank
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = dict(state_for(receipts), explain_selection=True)
    ordinary = plan(item, history, dict(state, transfer_attempts=None))
    q = questions.build_learning_question(item, KIND, variant=3)
    text = q["prompt"].replace("。", "！")
    payload, draft, cid = {"prompt": text}, {"presented": True}, "grammar:other"
    if source == "template":
        cid, payload = CID, dict(q, prompt="昨日（　）に行く。")
    elif source == "lesson":
        payload = {"instruction": {"example": text}}
        draft = {"instruction_exposed_at_utc": "2026-01-01T00:00:00Z"}
    elif source in ("audio", "not_heard"):
        payload = {"audio_text": text}
        draft["audio_ok"] = source == "audio"
    elif source == "hidden":
        payload["prompt_visible"] = False
    elif source == "unopened":
        draft = {}
    prior = dict(content_id=cid, source="lesson" if source == "lesson" else "question",
                 snapshot_json=json.dumps(payload), draft_json=json.dumps(draft), result_json=None)
    later = dict(prior, source="question", snapshot_json=json.dumps({"prompt": "ほかの文。"}))
    reader = Mock()
    reader.course_sentence_sources.return_value = iter([prior, *([later] * 40)])
    facts = PassFacts(reader)
    state["transfer_exposures"] = facts.course_exposures
    plan(item, history[:1], state)
    reader.course_sentence_sources.assert_not_called()
    result = plan(item, history, state)
    if source in ("hidden", "unopened", "not_heard"):
        assert result["selection_reason"] == "grammar_transfer"
    else:
        assert result == ordinary
    facts.exposed_audio()
    reader.course_sentence_sources.assert_called_once_with()


def test_transfer_compares_a_completed_gap_without_counting_unanswered_text_as_its_solution():
    from kanamemory.course_line.sentence_history import course_exposures, transfer_utterance
    q = dict(kind="grammar_cloze", prompt="A：妹は（　）へ行きます。", answer="学校")
    row = dict(content_id="grammar:other", source="question", snapshot_json=json.dumps(q),
               draft_json=json.dumps({"presented": True}), result_json=None)
    key = transfer_utterance("grammar_cloze", q)
    assert key == "妹は学校へ行きます"
    assert transfer_utterance("vocab_usage", q) == key
    assert key not in course_exposures([row])[0]
    row["result_json"] = json.dumps({"outcome": "revealed"})
    assert key in course_exposures([row])[0]
    assert not transfer_utterance("grammar_cloze", dict(q, prompt="（ ）も（ ）も。"))
    assert not transfer_utterance("grammar_cloze", dict(q, prompt_visible=False))
    assert not transfer_utterance("grammar_cloze", dict(q, answer="学校／会社"))


def test_only_a_shown_cancelled_transcript_counts_as_reading_beyond_recent_history():
    from types import SimpleNamespace
    from kanamemory.course_line.sentence_history import compare, course_exposures
    from kanamemory.question_sentences import spoken_units

    text = "来週は休みです。明日も休みです。"
    q = {"kind": "listening_comprehension", "prompt": "听句子回答", "audio_text": text}
    prior = dict(content_id="word:first", source="question", snapshot_json=json.dumps(q),
                 draft_json=json.dumps({"transcript_shown": True}), result_json=json.dumps({"outcome": "cancelled"}))
    for row in [dict(prior, draft_json="{}"), dict(prior, result_json=None),
                dict(prior, draft_json=json.dumps({"transcript_shown": 1})),
                dict(prior, result_json=json.dumps({"outcome": "device_failure"}))]:
        assert not course_exposures([row])[0]
    later = dict(prior, draft_json="{}")
    rows = [prior] + [later] * 100
    key, parts = spoken_units(text)
    seen = set()
    assert key in course_exposures(rows, segments=seen)[0] and seen == parts
    queries = SimpleNamespace(course_sentence_sources=lambda _exclude: iter(rows))
    full, part = compare(queries, [dict(target_id="grammar:other", audio_text=text),
                                  dict(target_id="grammar:other", audio_text="明日も休みです。学校に行きません。")])
    assert full.other_lesson and full.sources == {"阅读自测"}
    assert not part.sources and part.part_sources == {"阅读自测"} and part.part_numbers == {1}


def test_only_finished_reviewed_reorder_exposes_its_verified_sentence_across_lessons():
    from types import SimpleNamespace
    from kanamemory.course_line.sentence_history import compare, exposed_utterances

    question = dict(kind="grammar_reorder", input_mode="reorder", prompt="例：犬が来た。",
                    answer="猫も犬も来た。", choices=["も", "来た。", "犬", "も", "猫"],
                    practice=dict(schema_version=1, reviewed=True, task_family="sentence_reconstruction"))
    row = dict(content_id="grammar:other", source="question", snapshot_json=json.dumps(question),
               draft_json=json.dumps({"presented": True}), result_json=None)
    key = "猫も犬も来た"
    assert key not in exposed_utterances([row])
    row["result_json"] = json.dumps({"outcome": "incorrect"})
    archived = dict(row, source="practice", snapshot_json=json.dumps({"assessment_question": question}))
    for event in (row, archived):
        assert key in exposed_utterances([event])
        queries = SimpleNamespace(course_sentence_sources=lambda _, e=event: iter([e]))
        match, = compare(queries, [dict(audio_text=key, target_id="grammar:new")])
        assert match.lines() == ("相同原句（含其他课） · 重排答案",)
    for change in (dict(choices=["も", "来た。", "犬", "は", "猫"]), dict(prompt_visible=False),
                   dict(practice=dict(question["practice"], task_family="verb_group_order"))):
        assert key not in exposed_utterances([dict(row, snapshot_json=json.dumps(dict(question, **change)))])
    assert key not in exposed_utterances([dict(row, result_json=json.dumps({"outcome": "unresolved"}))])


@pytest.mark.parametrize("kind", ["controlled_sentence_production", "grammar_transform"])
def test_single_gap_exposure_agrees_before_and_after_archiving_without_shortening_the_sentence(kind):
    from kanamemory.course_line.sentence_history import course_exposures, transfer_utterance

    prompt = "A：水を（　）ください。"
    q = dict(kind=kind, input_mode="text", prompt=prompt, answer="のんで", task="补全句子：喝（て形）",
             target_id="grammar:other", ability="application", practice_source={"template_sha256": "a" * 64})
    key = "水をのんでください"
    assert transfer_utterance(kind, q) == key
    assert transfer_utterance(kind, {k: v for k, v in q.items() if k != "kind"}) == key
    row = dict(content_id=q["target_id"], source="question", snapshot_json=json.dumps(q),
               draft_json=json.dumps({"presented": True}), result_json=None)
    opened, templates = course_exposures([row])
    assert not opened and templates == {(q["target_id"], "a" * 64)}
    row["result_json"] = json.dumps({"outcome": "cancelled"})
    assert not course_exposures([row])[0]
    row["result_json"] = json.dumps({"outcome": "incorrect"})
    assert course_exposures([row])[0] == {key}

    def archive(task):
        return dict(source="practice", content_id=q["target_id"],
                    snapshot_json=json.dumps({"assessment_question": task}))

    assert course_exposures([archive(q)]) == ({key}, templates)
    for change in (dict(task="补全句子：请写完整句子。"), dict(prompt_visible=False),
                   dict(choices=["飲んで"]), dict(answer=" "), dict(prompt="（　）を（　）ください。")):
        altered = {**q, **change}
        assert not transfer_utterance(kind, altered)
        assert not course_exposures([dict(row, snapshot_json=json.dumps(altered)), archive(altered)])[0]
    assert not course_exposures([archive(dict(q, kind="unknown"))])[0]


def test_disputed_pair_is_not_reused_but_new_attempts_can_stand_on_their_own(bank):
    item, _ = bank
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = state_for(receipts)
    history[1]["transfer_disputed"] = True
    assert plan(item, history, state)["variant"] == 2
    history[1].pop("transfer_disputed")
    history[0]["transfer_disputed"] = True
    assert plan(item, history, state)["variant"] == 3


def test_only_kana_without_a_reading_ability_can_use_listening_for_transfer(bank, monkeypatch):
    item, _ = bank
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = state_for(receipts)
    heard = WORDS[1]
    scores = state["transfer_answers"]()
    scores[heard].remove("reading")
    state["transfer_answers"] = lambda: scores
    kana = dict(id=heard, family="word", title="できる", reading="できる", revision="v1",
                abilities=["understanding", "listening"])
    from kanamemory import learning_content
    lookup = learning_content.get_learning_item
    monkeypatch.setattr(learning_content, "get_learning_item", lambda cid: kana if cid == heard else lookup(cid))
    assert plan(item, history, state)["variant"] == 2
    def evidence(expected):
        assert expected == {heard: ("v1", "できる")}
        return {heard}
    state["transfer_heard"] = evidence
    assert plan(item, history, state)["variant"] == 3
    assert scores[heard] == {"understanding"}
    for alteration in (dict(abilities=["reading", "listening"]), dict(title="出来る"),
                       dict(title="できた"), dict(personal_revision=1), dict(ai_generated=True)):
        with monkeypatch.context() as patch:
            for key, value in alteration.items():
                patch.setitem(kana, key, value)
            assert plan(item, history, state)["variant"] == 2
    scores[heard].clear()
    assert plan(item, history, state)["variant"] == 2


@pytest.mark.parametrize("change", [
    "assisted", "translation", "exposure", "unrated", "correct", "other_error", "unlisted", "withdrawn",
    "same_word", "new_task", "new_template", "new_lesson", "not_familiar", "unknown_candidate",
    "missing_pack", "invalid_entry", "regraded", "interrupted", "used_candidate", "wrong_dependency",
])
def test_uncertain_or_mixed_evidence_keeps_regular_rotation(bank, monkeypatch, change):
    item, document = bank
    entry = document["items"][CID]
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = state_for(receipts)
    q, _ = receipts["event-0"]
    if change == "assisted":
        history[0]["assisted"] = True
    elif change == "translation":
        history[0]["translation_opened"] = True
    elif change == "exposure":
        history[0]["role"] = "exposure"
    elif change == "unrated":
        history[0]["scheduled"] = False
    elif change == "correct":
        history[0].update(outcome="correct", correct=True)
    elif change in {"other_error", "unlisted"}:
        receipts["event-0"] = (q, "見って" if change == "other_error" else "見るて。")
    elif change == "withdrawn":
        del receipts["event-0"]
    elif change == "same_word":
        history, receipts = history_for(item, (0, "見るて"), (0, "みるて"))
        state = state_for(receipts)
    elif change == "new_task":
        q["task"] += "?"
    elif change == "new_template":
        q["practice_source"]["template_sha256"] = "a" * 64
    elif change == "new_lesson":
        entry["item_fingerprint"] = "a" * 64
    elif change in {"not_familiar", "unknown_candidate"}:
        skip = WORDS[0 if change == "not_familiar" else 3]
        state["transfer_answers"] = lambda: {w: {"understanding", "reading"} for w in WORDS if w != skip}
    elif change == "missing_pack":
        document.clear()
    elif change == "invalid_entry":
        entry.clear()
    elif change == "regraded":
        monkeypatch.setattr(questions, "grade_learning_answer", lambda *_: {"status": "unresolved"})
    elif change == "interrupted":
        history.insert(1, dict(history[0], assisted=True))
    elif change == "used_candidate":
        history.insert(0, history_for(item, (3, "見るて"))[0][0])
    elif change == "wrong_dependency":
        next(iter(entry["templates"][KIND].values()))["word"] = WORDS[2]
    assert plan(item, history, state) == plan(item, history, dict(state, transfer_attempts=None))


@pytest.mark.parametrize("gap", ["none", "assisted", "withdrawn", "stale", "third", "free", "mismatched"])
def test_successful_support_does_not_settle_the_free_recall_error(bank, gap):
    item, _ = bank
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = state_for(receipts)
    def success(index, kind="grammar_cloze"):
        q = questions.build_learning_question(item, kind, variant=index)
        eid = "pass-" + str(len(receipts))
        receipts[eid] = deepcopy(q), None
        return {"event_id": eid, "question_id": q["question_id"], "question": q,
                "outcome": "correct", "correct": True, "role": "primary", "scheduled": True, "assisted": False}
    first = success(0, KIND if gap == "free" else "grammar_cloze")
    history[1:1] = [first, success(1)]
    if gap == "assisted":
        first["assisted"] = True
    elif gap == "withdrawn":
        receipts.pop(first["event_id"])
    elif gap == "stale":
        first["question"]["revision"] = "retired"
    elif gap == "third":
        history.insert(2, success(2))
    elif gap == "mismatched":
        receipts[first["event_id"]][0]["question_id"] = "other"
    history.extend([success(1), success(2)])
    regular = plan(item, history, dict(state, transfer_attempts=None))
    assert regular["variant"] == 2
    assert plan(item, history, state)["variant"] == (3 if gap == "none" else 2)


def test_formal_history_uses_only_live_receipts_and_does_not_export_written_forms(bank, tmp_path, monkeypatch):
    from kanamemory import learning_evidence
    from kanamemory.course_planning import iter_question_plans
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from support.learning_practice_store_support import START
    item, _ = bank
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda _: True)
    with StudyStore(tmp_path / "synthetic", time_zone="UTC") as store:
        learning = LearningStore(store)
        learning.enroll(item, now=START)
        learning.advance_instruction(CID, "intro_done", now=START)
        learning.advance_instruction(CID, "guide_correct", now=START)
        when = START + timedelta(minutes=2)
        for index in range(2):
            q = questions.build_learning_question(item, KIND, variant=index)
            learning.append_questions(q, now=when)
            learning.submit(q["id"], "見るて", False, now=when)
            result = learning.finalize(q["id"], 1, now=when)
            when = datetime.fromisoformat(result["due_at_utc"]) + timedelta(minutes=2)
        history = learning.practice_history(CID, "application")
        assert "見るて" not in str(history)
        ids = [row["event_id"] for row in history]
        read = store.queries.grammar_transfer_attempts
        before = store._db.total_changes
        receipts = read(CID, item["revision"], ids)
        assert set(receipts) == set(ids) and all(value == "見るて" for _, value in receipts.values())
        assert not read(CID, "stale", ids)
        monkeypatch.setattr("kanamemory.course_planning.known_ids", lambda _: frozenset(WORDS))
        queries = store.queries
        monkeypatch.setattr(queries, "word_background_answers",
                            lambda words: {word: {"reading", "understanding"} for word in words})
        def pick(expected):
            (_, chosen), = iter_question_plans(item, enabled_kinds=[KIND], queries=queries,
                                               learning_store=learning, system_japanese_input=False)
            assert chosen["variant"] == expected
            assert chosen.get("selection_reason") == ("grammar_transfer" if expected == 3 else None)
            return chosen
        pick(3)
        assert store._db.total_changes == before
        for index in range(2):
            q = questions.build_learning_question(item, "grammar_cloze", variant=index)
            learning.append_questions(q, now=when)
            learning.submit(q["id"], q["answer"], True, now=when)
            result = learning.finalize(q["id"], 3, now=when)
            when = datetime.fromisoformat(result["due_at_utc"]) + timedelta(minutes=2)
        later = learning.practice_history(CID, "application")
        recovery = [row["event_id"] for row in later[-2:]]
        assert [v for _, v in read(CID, item["revision"], recovery).values()] == [None, None]
        planned = pick(3)
        learning_evidence.LearningEvidenceStore(store).retract("course:" + ids[0], "invalid", now=when)
        assert set(read(CID, item["revision"], ids)) == {ids[1]}
        pick(2)
        # Exercise the real queue's conversion of a projected plan to a stored snapshot.
        from kanamemory.course_line.queue import CourseQueueService
        service = CourseQueueService(store, learning)
        service.queue_questions(item, plans_fn=lambda _: [(None, planned)])
        qid = planned["id"]
        assert learning.get_question(qid)["selection_reason"] == "grammar_transfer"
        learning.save_draft(qid, {"transfer_disputed": True})
        learning.save_draft(qid, {"transfer_disputed": False, "answer": "見るて"})
        learning.submit(qid, "見るて", False, now=when)
        learning.finalize(qid, 1, now=when)
        history = learning.practice_history(CID, "application")
        assert history[-1]["transfer_disputed"] and not history[-1]["assisted"]
        assert all("transfer_disputed" not in r for r in history[:-1])


@pytest.mark.parametrize("change", ["assisted", "cancelled", "exposure", "unrated", "disputed",
                                    "day0_practice", "initial_diagnostic", "stale_receipt", "translated"])
def test_transfer_never_bridges_an_ineligible_second_attempt(bank, change):
    item, _ = bank
    history, receipts = history_for(item, (0, "見るて"), (1, "みるて"))
    state = dict(state_for(receipts), explain_selection=True)
    assert plan(item, history, state).get("selection_reason") == "grammar_transfer"
    latest = history[-1]
    if change in ("initial_diagnostic", "day0_practice"):
        receipts["event-1"][0][change] = True
    elif change == "stale_receipt":
        receipts["event-1"][0]["revision"] = "old"
    else:
        latest.update({
            "assisted": {"assisted": True}, "cancelled": {"outcome": "cancelled"},
            "exposure": {"role": "exposure"}, "unrated": {"scheduled": False},
            "disputed": {"transfer_disputed": True}, "translated": {"translation_opened": True}
        }[change])
    assert plan(item, history, state) == plan(item, history, dict(state, transfer_attempts=None))
    assert plan(item, history, dict(state, non_typing_only=True)) is None
    assert select_practice_plan(item, "application", [], state, history,
                                templates=questions.practice_templates(item), shared=True) is None
