"""Real course/Tutor/diagnostic persistence; no personal data or model calls."""
from copy import deepcopy
from datetime import timedelta

import pytest

from kanamemory import multi_cloze as cloze
from kanamemory.ai_questions import build_learning_scope
from kanamemory.domain import StudyStore
from kanamemory.learning_questions import KIND_ABILITIES, build_learning_question
from kanamemory.learning_store import LearningStore, validate_backup_rows
from kanamemory.progress_backup import export_backup, import_backup, inspect_backup
from kanamemory.retention_session import DiagnosticStore, validate_database
from kanamemory.tutor_engine import local_question
from kanamemory.tutor_store import AITutorStore, validate_tutor_value
from support.multi_cloze_integration_support import (
    BACKGROUND, CID, KIND, cloze_case, enqueue, scheduling_state, score_primary,
)


def test_partial_draft_and_exact_snapshot_survive_database_close_reopen(cloze_case):
    case = cloze_case
    q = enqueue(case)
    partial = cloze.edit_slot(q, cloze.initial_draft(q), value="は")
    case.learning.save_draft(q["id"], partial)
    frozen = case.store._db.execute("SELECT snapshot_json FROM learning_question WHERE question_id=?", (q["id"],)).fetchone()[0]
    case.store.close()
    with StudyStore(case.path, time_zone="UTC") as reopened:
        learning = LearningStore(reopened)
        assert learning.get_question(q["id"])["draft"] == partial
        assert reopened._db.execute("SELECT snapshot_json FROM learning_question WHERE question_id=?", (q["id"],)).fetchone()[0] == frozen
        validate_backup_rows(reopened._db)


def test_incomplete_or_invalid_submission_cannot_freeze_a_result(cloze_case):
    case = cloze_case
    q = enqueue(case)
    partial = cloze.edit_slot(q, cloze.initial_draft(q), value="は")
    case.learning.save_draft(q["id"], partial)
    before = scheduling_state(case.learning)
    for answer in ("", 'cloze1:["は"]', "はへ"):
        with pytest.raises(ValueError):
            case.learning.submit(q["id"], answer, True, now=case.when)
        assert case.learning.get_question(q["id"])["result"] is None
    assert scheduling_state(case.learning) == before
    assert case.learning.get_question(q["id"])["draft"] == partial


def test_background_error_is_diagnostic_without_any_due_date_change(cloze_case):
    case = cloze_case
    q = enqueue(case)
    before = scheduling_state(case.learning)
    background = scheduling_state(case.learning, BACKGROUND)
    answer = cloze.encode_answer(["は", "で"])
    result = case.learning.submit(q["id"], answer, False, now=case.when)
    assert result["outcome"] == "unresolved" and result["correct"] is None
    assert result["primary_correct"] is True and result["background_errors"] == ["slot2"]
    event = case.learning.finalize(q["id"], rating=None, now=case.when)
    assert not event["scheduled"]
    assert scheduling_state(case.learning) == before
    assert scheduling_state(case.learning, BACKGROUND) == background
    validate_backup_rows(case.store._db)


def test_primary_error_uses_existing_again_settlement_once(cloze_case):
    case = cloze_case
    q = enqueue(case)
    before = scheduling_state(case.learning)
    background = scheduling_state(case.learning, BACKGROUND)
    result = case.learning.submit(q["id"], cloze.encode_answer(["を", "へ"]), True, now=case.when)
    assert result["outcome"] == "incorrect" and result["correct"] is False
    assert result["primary_correct"] is False
    event = case.learning.finalize(q["id"], rating=4, now=case.when)
    assert event["scheduled"] and event["rating"] == 1
    assert scheduling_state(case.learning)["review_count"] == before["review_count"] + 1
    assert case.learning.finalize(q["id"], rating=3, now=case.when) == event
    assert scheduling_state(case.learning, BACKGROUND) == background


def test_component_hint_refuses_stale_missing_or_conflicting_evidence_without_writes(cloze_case, monkeypatch):
    from kanamemory.answer_result_ui import cloze_practice_hint

    case = cloze_case
    q = enqueue(case)
    saved = case.learning.submit(q["id"], cloze.encode_answer(["は", "で"]), False, now=case.when)
    assert "目标空已填对" in cloze_practice_hint(q, saved)
    rows = saved["slot_results"]
    for changes in (
        dict(question_id="other"), dict(outcome="incorrect"), dict(correct=False), dict(primary_correct=1),
        dict(primary_scorable=True), dict(overall_correct=True), dict(background_errors=[]),
        dict(assisted=True), dict(revealed=True), dict(diagnostic_needs_teaching=True),
        dict(answered_text=q["answer"]), dict(answered_text="cloze1:broken"),
        dict(slot_results=rows[::-1]), dict(slot_results=rows[:1]), dict(slot_results=[None, None]),
    ):
        assert cloze_practice_hint(q, {**saved, **changes}) is None
    for key, value in (("correct", 0), ("slot_id", "other"), ("role", "primary"), ("ability", "other"),
                       ("target_id", CID), ("outcome", "unresolved"), ("answered_text", "へ")):
        changed = [rows[0], {**rows[1], key: value}]
        assert cloze_practice_hint(q, {**saved, "slot_results": changed}) is None
    outside = cloze.encode_answer(["を", "外"])
    invalid = cloze.grade_answer(q, outside)
    assert cloze_practice_hint(q, dict(invalid, outcome=invalid["status"], answered_text=outside)) is None
    monkeypatch.setattr(cloze, "grade_answer", lambda *args: pytest.fail("Cannot infer missing evidence"))
    for missing in ("slot_results", "primary_correct", "primary_scorable", "overall_correct", "background_errors",
                    "answered_text", "outcome", "correct"):
        assert cloze_practice_hint(q, {key: v for key, v in saved.items() if key != missing}) is None
    assert case.learning.get_question(q["id"])["result"] == saved


def test_alternative_feedback_requires_a_jointly_valid_completion_and_matching_example():
    from kanamemory.answer_result_ui import cloze_practice_hint
    from support.multi_cloze_support import question

    q = question()
    spec = q["multi_cloze"]
    extra = dict(spec["slots"][0], id="slot3", start=len(q["prompt"]), end=len(q["prompt"]) + 3,
                 quote="（③）", choices=["よ", "ね"])
    q["prompt"] += extra["quote"]
    spec["slots"].append(extra)
    spec["accepted_combinations"] = [["は", "へ", "よ"], ["も", "に", "ね"]]
    q["answer"] = cloze.canonical_answer(q)
    q["accepted_answers"] = [q["answer"]]

    def check(values):
        entered = cloze.encode_answer(values)
        judged = cloze.grade_answer(q, entered)
        result = dict(judged, outcome=judged["status"], answered_text=entered)
        assert cloze_practice_hint(dict(q, answer="changed"), result) is None
        return cloze_practice_hint(q, result)

    assert check(["は", "へ", "よ"]) is None
    assert "你的填法也正确" in check(["も", "に", "ね"])
    assert "第 1、3 空可以保留" in check(["も", "で", "ね"])
    assert "暂不能判断" in check(["は", "で", "ね"])
    assert "无法定位" in check(["も", "へ", "ね"])


def test_bad_gap_records_never_look_like_a_draft_or_an_actual_submission(cloze_case):
    import json
    from kanamemory.records.service import archive_answer_text, course_history_response
    q = cloze_case.question
    event = dict(snapshot_json=json.dumps(q), question_id=q["id"], content_id=q["target_id"],
                 ability=q["ability"], kind=q["kind"], outcome="incorrect")
    for entered in ('cloze1:["は"]', 'cloze1:["別の語","へ"]', 'cloze1:broken'):
        assert not course_history_response(dict(event, answered_text=entered))
        archived = dict(lane="course", question=q, answered_text=entered)
        assert "无法还原" in archive_answer_text(archived)
    assert cloze.answer_label(q, 'cloze1:["は"]') == "未完成"


def test_unrated_gap_history_shows_only_the_selected_sentence_and_searches_it(cloze_case, monkeypatch):
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.practice_archive import archive_previous_rounds, archived_attempts
    from kanamemory.records.service import RecordsService

    case = cloze_case
    q = enqueue(case)
    answer = cloze.encode_answer(["を", "に"])
    case.learning.submit(q["id"], answer, False, now=case.when)
    archive_previous_rounds(case.store, now=case.when + timedelta(minutes=1))
    attempts = archived_attempts(case.store)
    assert attempts[0]["answered_text"] == answer
    state = scheduling_state(case.learning)
    monkeypatch.setattr(cloze, "grade_answer", lambda *args: pytest.fail("Archive must not be regraded"))
    _, model = RecordsService(case.store, case.learning).load_page()
    assert model.observations[0].answered_text == "私を学校に行きます。"
    history = ReadOnlyRecordsService(case.store, case.learning, None)

    def search(query):
        return history.load_page(active_tab="history", status_filter="未评级作答", query=query).history_rows

    row, = search("学校に")
    assert "私を学校に行きます。" in row.detail_line and "私は" not in row.detail_line
    assert not search("cloze1:") and not search("学校へ")
    assert archived_attempts(case.store) == attempts and scheduling_state(case.learning) == state


@pytest.mark.parametrize("values,category,expected", [
    (["を", "に"], "课程错答", "私を学校に行きます。"),
    (["は", "で"], "课程未计分", "私は学校で行きます。"),
    (["は", "に"], "课程评分", "私は学校に行きます。"),
])
def test_completed_history_separates_the_grade_from_the_frozen_selection(
        cloze_case, monkeypatch, values, category, expected):
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.learning_evidence import LearningEvidenceStore

    case = cloze_case
    q = enqueue(case)
    svc = ReadOnlyRecordsService(case.store, case.learning, None, include_course_responses=True)

    def rows(chosen, query=expected):
        return svc.load_page(active_tab="history", status_filter=chosen, query=query).history_rows

    answer = cloze.encode_answer(values)
    result = case.learning.submit(q["id"], answer, now=case.when)
    assert not rows("全部来源")
    case.learning.finalize(q["id"], 3 if result["correct"] else None, now=case.when)
    state = scheduling_state(case.learning), case.store.read_revision()
    monkeypatch.setattr(cloze, "grade_answer", lambda *args: pytest.fail("Do not regrade history"))
    entry, = rows(category)
    assert entry.response == expected and rows("全部来源") == (entry,)
    assert "cloze1:" not in str(entry) and not rows("全部来源", "cloze1:")
    assert not rows("课程提示或揭晓")
    if category == "课程未计分":
        assert entry.source_label == category and "仅记录" in entry.detail_line
        assert not rows("课程评分") and not rows("课程错答")
    else:
        assert entry.source_label == "课程评分" and rows("课程评分") == (entry,)
        assert ("未答对" in entry.detail_line) == (category == "课程错答")
    assert (scheduling_state(case.learning), case.store.read_revision()) == state
    if category == "课程错答":
        event_id = case.learning.practice_history(CID, q["ability"])[-1]["event_id"]
        LearningEvidenceStore(case.store).retract("course:" + event_id, "invalid", now=case.when)
        assert not rows(category) and not rows("全部来源")
        withdrawn, = rows("课程评分", "证据已撤回")
        assert not withdrawn.response and "未答对" not in withdrawn.detail_line


def test_profile_uses_the_original_gap_question_and_keeps_the_valid_second_choice(cloze_case):
    from kanamemory.learning_evidence import LearningEvidenceStore
    from kanamemory.tutor.service import TutorAppService

    case = cloze_case
    q = enqueue(case)
    entered = cloze.encode_answer(["を", "に"])
    case.learning.submit(q["id"], entered, False, now=case.when)
    case.learning.finalize(q["id"], 1, now=case.when)
    before = scheduling_state(case.learning)
    ledger = LearningEvidenceStore(case.store)
    context = ledger.context([CID], now=case.when)
    example = context["targets"][0]["patterns"][0]["examples"][0]
    assert example["answered_text"] == entered and "assessment_question" not in example
    assert not ledger.frozen_error_question(BACKGROUND, example)
    assert not ledger.frozen_error_question(CID, dict(example, answered_text=q["answer"]))
    service = TutorAppService(case.store, case.learning)
    model, exposed = service.load_profile({}, {}, target_ids_fn=lambda *_: [CID])
    target, = model.targets
    assert "答对 0/1 次" in target.header and "独立应用" not in target.header
    event, = target.events
    assert event.event_id == example["event_id"] and exposed == {CID: {"application"}}
    assert event.text == "我的回答　私を学校に行きます。\n参考　私は学校に行きます。"
    assert "assessment_question" not in event.feedback_fragment["event"]
    assert ledger.context([CID], now=case.when) == context
    assert scheduling_state(case.learning) == before
    service.retract_evidence(event.event_id)
    assert ledger.frozen_error_question(CID, example) is None
    after, _ = service.load_profile({}, {}, target_ids_fn=lambda *_: [CID])
    assert not any(target.events for target in after.targets)


def test_correct_answer_freezes_first_result_and_finalizes_only_once(cloze_case):
    case = cloze_case
    q = enqueue(case)
    before = scheduling_state(case.learning)
    result = case.learning.submit(q["id"], q["answer"], False, now=case.when)
    assert result["correct"] is True and len(result["slot_results"]) == 2
    assert case.learning.submit(q["id"], "changed", False, now=case.when) == result
    event = case.learning.finalize(q["id"], rating=3, now=case.when)
    assert event["scheduled"] and event["rating"] == 3
    assert case.learning.finalize(q["id"], rating=4, now=case.when + timedelta(days=1)) == event
    assert scheduling_state(case.learning)["review_count"] == before["review_count"] + 1
    assert case.store._db.execute("SELECT COUNT(*) FROM learning_event WHERE question_id=?", (q["id"],)).fetchone()[0] == 1
    validate_backup_rows(case.store._db)


def test_backup_restores_partial_draft_without_rebuilding_new_content(cloze_case, tmp_path):
    case = cloze_case
    q = enqueue(case)
    partial = cloze.edit_slot(q, cloze.initial_draft(q), value="は")
    case.learning.save_draft(q["id"], partial)
    old = deepcopy(case.learning.get_question(q["id"]))
    backup = export_backup(case.store)
    with StudyStore(tmp_path / "restored", time_zone="UTC") as restored:
        inspect_backup(restored, backup)
        import_backup(restored, backup)
        learning = LearningStore(restored)
        assert learning.get_question(q["id"]) == old
        assert scheduling_state(learning) == scheduling_state(case.learning)
        validate_backup_rows(restored._db)


def test_frozen_guided_multi_gap_is_exposure_and_retains_partial_draft(cloze_case):
    case = cloze_case
    guide = build_learning_question(case.item, KIND, guided=True)
    assert guide["input_mode"] == "multi_cloze" and guide["evidence_mode"] == "exposure_only"
    partial = cloze.edit_slot(guide, cloze.initial_draft(guide), value="は")
    checkpoint = {"guide_question": guide, "guide_draft": partial}
    cloze.validate_checkpoint(CID, case.item["revision"], checkpoint)
    with pytest.raises(ValueError):
        case.learning.append_questions(guide, now=case.when)
    assert scheduling_state(case.learning)["review_count"] == 0


def tutor_case(case):
    score_primary(case)
    now = case.when + timedelta(days=30)
    enabled = tuple(KIND_ABILITIES)
    scope = build_learning_scope(case.learning, enabled, now=now, supported_kinds=enabled)
    tutor = AITutorStore(case.store)
    tutor.start()
    q = local_question(case.learning.get_item(CID), KIND)
    row = tutor.append_question(q, scope, enabled, now=now)
    return tutor, row, scope, enabled, now


def test_tutor_resumes_partial_multi_gap_and_rejects_incomplete_submit(cloze_case):
    case = cloze_case
    tutor, row, scope, enabled, now = tutor_case(case)
    q = row["question"]
    partial = cloze.edit_slot(q, cloze.initial_draft(q), value="は")
    tutor.save_draft(row["id"], partial)
    reopened = AITutorStore(case.store)
    assert reopened.current()["draft"] == {**partial, "presented": False}
    before = reopened.snapshot()
    with pytest.raises(ValueError):
        reopened.submit(row["id"], "", enabled, scope, now=now)
    assert reopened.snapshot() == before
    validate_tutor_value(before)


@pytest.mark.parametrize("values,outcome", [
    (["は", "へ"], "correct"), (["は", "に"], "correct"), (["は", "で"], "unresolved"),
])
def test_tutor_uses_auxiliary_policy_and_preserves_component_diagnostics(cloze_case, values, outcome):
    from kanamemory.tutor.display import build_feedback_model

    case = cloze_case
    tutor, row, scope, enabled, now = tutor_case(case)
    before = scheduling_state(case.learning)
    background = scheduling_state(case.learning, BACKGROUND)
    history = deepcopy(case.learning.history())
    result = tutor.submit(row["id"], cloze.encode_answer(values), enabled, scope, now=now)
    assert result["outcome"] == outcome and result["scheduled"] is False and result["training_only"]
    assert result["primary_correct"] is True and len(result["slot_results"]) == 2
    model = build_feedback_model(row["question"], result, has_answer_audio=False, has_near_miss=False,
                                 has_detail_item=False)
    if outcome == "unresolved":
        assert "目标空已填对" in model.practice_hint and "第 2 空" in model.practice_hint
        assert "cloze1:" not in model.wrong_answer_line
    elif values[1] == "に":
        assert "你的填法也正确" in model.practice_hint
    else:
        assert model.practice_hint is None
    assert tutor.submit(row["id"], "changed", [], {}, now=now) == result
    assert tutor.complete(row["id"], now=now) == result
    assert tutor.complete(row["id"], now=now) == result
    assert case.learning.history() == history
    assert scheduling_state(case.learning)["review_count"] == before["review_count"]
    assert scheduling_state(case.learning, BACKGROUND) == background
    if outcome == "unresolved":
        assert scheduling_state(case.learning) == before
    validate_tutor_value(tutor.snapshot())


@pytest.mark.parametrize("purpose", ["check_only", "check_and_adjust"])
@pytest.mark.parametrize("values,expected", [(["は", "で"], "目标空已填对"), (["を", "へ"], "第 1 空")])
def test_diagnostic_gap_advice_and_footer_match_actual_settlement(cloze_case, purpose, values, expected):
    from kanamemory.retention.display import build_diagnostic_result_model, classify_diagnostic_target

    case = cloze_case
    score_primary(case)
    case.when += timedelta(days=30)
    enqueue(case, "gap-advice")
    service = DiagnosticStore(case.store, case.learning)
    episode = service.start([CID], [KIND], "gap-advice-" + purpose, purpose=purpose, now=case.when)
    eid, rid = episode["id"], episode["entries"][0]["id"]
    service.present(eid, rid, now=case.when)
    before = scheduling_state(case.learning, BACKGROUND)
    submitted = service.submit(eid, rid, cloze.encode_answer(values), [KIND], now=case.when)
    frozen = service.get(eid)
    row = frozen["entries"][0]
    model = build_diagnostic_result_model(frozen, row, audio_text="", is_pitch=False, pitch_entered_label=None,
                                          answer_text_role="study", prompt_text_role="study")
    assert model.practice_hint and expected in model.practice_hint
    label = classify_diagnostic_target(frozen["entries"])
    assert label == ("目标空答对，其他空待核对" if values[0] == "は" else "需要补学")
    if values[0] == "は":
        changed = dict(row, result={**submitted, "slot_results": []})
        assert classify_diagnostic_target([changed]) == "暂不确定"
    assert "cloze1:" not in model.entered_wrong_text and not model.formal_correct
    assert service.get(eid) == frozen and row["result"] == submitted
    settled = service.advance(eid, rid, [KIND], now=case.when)["entries"][0]["settlement"]
    assert settled["scheduled"] is (purpose == "check_and_adjust" and values[0] == "を")
    assert ("按本次作答调整" in model.footer_note) is settled["scheduled"]
    assert ("间隔不变" in model.footer_note) is not settled["scheduled"]
    assert scheduling_state(case.learning, BACKGROUND) == before
    validate_database(case.store._db)


def test_diagnostic_translation_commits_with_course_and_survives_backup(cloze_case, tmp_path, monkeypatch):
    from kanamemory.retention.display import classify_diagnostic_target
    case = cloze_case
    score_primary(case)
    case.when += timedelta(days=30)
    q = enqueue(case, "diagnostic-translation")
    service = DiagnosticStore(case.store, case.learning)
    episode = service.start([CID], [KIND], "check-translation", now=case.when)
    identity = episode["id"]
    entry = episode["entries"][0]["id"]
    with pytest.raises(ValueError):
        service.save_draft(identity, entry, {}, translation_opened=True)
    service.present(identity, entry, now=case.when)
    with pytest.raises(ValueError):
        service.save_draft(identity, entry, {"kana_script": "katakana"})
    service.save_draft(identity, entry, {"translation_opened": True})
    assert not service.current(identity, [KIND])["draft"].get("translation_opened")

    def fail(*args, **kwargs):
        raise ValueError("could not save")

    with monkeypatch.context() as patch:
        patch.setattr(case.learning, "_save_draft_in_transaction", fail)
        with pytest.raises(ValueError, match="could not save"):
            service.save_draft(identity, entry, {}, translation_opened=True)
    assert not service.current(identity, [KIND])["draft"].get("translation_opened")
    service.save_draft(identity, entry, {}, translation_opened=True)
    service.save_draft(identity, entry, {"translation_opened": False})
    assert case.learning.get_question(q["id"])["draft"]["translation_opened"] is True
    with StudyStore(tmp_path / "translation-restored", time_zone="UTC") as restored:
        import_backup(restored, export_backup(case.store))
        resumed = DiagnosticStore(restored, LearningStore(restored))
        assert resumed.current(identity, [KIND])["draft"]["translation_opened"] is True
        result = resumed.submit(identity, entry, q["answer"], [KIND], now=case.when)
        assert result["presentation"]["translation_opened"] is True and not result["assisted"]
        assert classify_diagnostic_target(resumed.get(identity)["entries"]) == "看中文提示后完成"
        with pytest.raises(ValueError):
            resumed.save_draft(identity, entry, {}, translation_opened=True)
        validate_database(restored._db)


@pytest.mark.parametrize("purpose", ["check_only", "check_and_adjust"])
def test_diagnostic_multi_gap_draft_restore_and_scope_owned_settlement(cloze_case, tmp_path, purpose):
    case = cloze_case
    score_primary(case)
    case.when += timedelta(days=30)
    q = enqueue(case, "diagnostic")
    service = DiagnosticStore(case.store, case.learning)
    episode = service.start([CID], [KIND], "synthetic-cloze-" + purpose, purpose=purpose, now=case.when)
    assert len(episode["entries"]) == 1
    row = episode["entries"][0]
    assert row["course_question_id"] == q["id"] and row["question"]["input_mode"] == "multi_cloze"
    partial = cloze.edit_slot(q, cloze.initial_draft(q), value="は")
    service.save_draft(episode["id"], row["id"], partial)
    backup = export_backup(case.store)
    with StudyStore(tmp_path / "diagnostic-restored", time_zone="UTC") as restored:
        inspect_backup(restored, backup)
        import_backup(restored, backup)
        learning = LearningStore(restored)
        resumed = DiagnosticStore(restored, learning)
        current = resumed.current(episode["id"], [KIND])
        assert current["draft"] == partial
        before = scheduling_state(learning)
        background = scheduling_state(learning, BACKGROUND)
        with pytest.raises(ValueError):
            resumed.submit(episode["id"], row["id"], "", [KIND], now=case.when)
        result = resumed.submit(episode["id"], row["id"], q["answer"], [KIND], now=case.when)
        assert result.get("observed_judgement", result)["correct"] is True
        final = resumed.advance(episode["id"], row["id"], [KIND], rating=3, now=case.when)
        scheduled = final["entries"][0]["settlement"]["scheduled"]
        assert scheduled is (purpose == "check_and_adjust")
        assert scheduling_state(learning)["review_count"] == before["review_count"] + int(scheduled)
        assert scheduling_state(learning, BACKGROUND) == background
        validate_database(restored._db)
