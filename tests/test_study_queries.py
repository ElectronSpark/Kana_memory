"""Read projections preserve queue ownership, eligibility and saved records."""
from unittest.mock import Mock

import pytest

from kanamemory.domain import Question
from support.learning_store_fixtures import START, item, question, stores


def test_word_check_priority_is_per_direction_and_precedes_pagination(stores, monkeypatch):
    from datetime import timedelta
    from kanamemory.browse_bank import service
    from kanamemory.records.display import build_records_page_model
    from kanamemory.records.service import learning_records_snapshot
    from support.learning_store_fixtures import ready

    store, learning = stores
    now = START + timedelta(days=100)
    ids = ["word:" + tag for tag in ("rating", "due", "older", "reserved", "other")]
    for i, cid in enumerate(ids):
        learning.enroll(item(cid, family="word", abilities=["understanding", "reading"],
                             title="見本" + str(i), reading="みほん", meaning="样本"), now=START)
        instant = ready(learning, cid) + timedelta(days=i)
        q = question(cid, f"first{i}", family="word", kind="vocab_meaning", prompt="見本",
                     answer="样本", choices=["样本", "书本"])
        learning.append_questions(q, now=instant)
        learning.submit(q["id"], "书本", False, now=instant)
        learning.finalize(q["id"], 1, now=instant)
        if i == 2:
            continue
        q = dict(q, id=f"next{i}")
        if i == 4:
            q.update(kind="vocab_reading_choice", ability="reading", choices=["みほん", "にほん"], answer="みほん")
        learning.append_questions(q, now=now)
        if i == 0:
            learning.submit(q["id"], "样本", True, now=now)
        elif i == 3:
            uid = learning.get_unit(cid, "understanding")["unit_id"]
            store.set_setting("retention_reservation_v1:" + uid, {"test_reservation": True})
    monkeypatch.setattr(service, "RECORDS_PAGE_SIZE", 2)
    before = store._db.total_changes
    records = service.ReadOnlyRecordsService(store, learning, None)
    expected = (ids[0], ids[1], ids[4], ids[3], ids[2])
    assert records.word_check_counts(now) == (("词义待确认", 5),)
    rows = []
    for offset in (0, 2, 4):
        page = records.load_page(status_filter="词义待确认", now=now, offset=offset)
        assert page.matched_course_ids == expected
        rows.extend(page.course_rows)
    assert tuple(r.content_id for r in rows) == expected
    assert "待评分" in rows[0].button_text and "现在可练" in rows[1].button_text
    assert "现在可练" not in rows[2].button_text and "检查掌握中" in rows[3].button_text
    assert "现在可练" not in rows[3].button_text
    snapshot = learning_records_snapshot(learning, now=now)
    reserved = next(it for it in snapshot["items"] if it["id"] == ids[3])
    assert not any(unit["due"] for unit in reserved["units"])
    page_model = build_records_page_model(snapshot, [], tz=store.zone)
    summary = next(it for it in page_model.items if it.content_id == ids[3])
    assert any("检查掌握中" in unit.title_line for unit in summary.units)
    assert records.load_page(query="見本4", status_filter="词义待确认", now=now).matched_course_ids == (ids[4],)
    assert store._db.total_changes == before


@pytest.mark.parametrize("reviewed", [False, True])
def test_word_recovery_receipts_exclude_withdrawn_suspended_or_mixed_attempts(stores, monkeypatch, reviewed):
    from datetime import timedelta
    from kanamemory import learning_evidence
    from kanamemory.learning_evidence import LearningEvidenceStore
    from support.learning_store_fixtures import ready

    store, learning = stores
    if reviewed:
        monkeypatch.setattr(learning_evidence, "reviewed_question", lambda _: True)
    cid = "word:ticket"
    learning.enroll(item(cid, family="word", title="切符", reading="きっぷ", meaning="车票", abilities=["use"]),
                    now=START)
    when = ready(learning, cid)
    for n in range(3):
        task = question(cid, f"test-{n}", family="word", ability="use", kind="vocab_orthography",
                        prompt="きっぷ", answer="切符", choices=["車", "切符"])
        if n == 0:
            task.update(kind="vocab_recall", prompt="车票", answer="きっぷ", accepted_answers=["きっぷ"],
                        input_mode="text", choices=[], strict=True)
        learning.append_questions(task, now=when)
        learning.submit(task["id"], "切符" if n else "きぷ", bool(n), now=when)
        learning.finalize(task["id"], 3 if n else 1, now=when)
        when += timedelta(days=2)
    history = learning.practice_history(cid, "use")
    ids = [r["event_id"] for r in history]
    read = store.queries.word_recovery_attempts
    before = store.read_revision()
    records = read(cid, "v1", ids)
    if not reviewed:
        assert not records
        return
    assert [records[i][1] for i in ids] == ["きぷ", None, None]
    assert "きぷ" not in str(history)
    assert not read(cid, "old", ids) and not read("word:other", "v1", ids)
    assert not read(cid, "v1", ids[:2]) and not read(cid, "v1", [ids[0]] * 3)
    assert store.read_revision() == before
    learning.set_suspended(cid, "use", True)
    assert not read(cid, "v1", ids)
    learning.set_suspended(cid, "use", False)
    LearningEvidenceStore(store).retract("course:" + ids[1], "invalid", now=when)
    assert ids[1] not in read(cid, "v1", ids)


def test_retained_typing_is_not_due_in_no_text_but_a_submitted_result_remains_rateable(stores):
    from datetime import timedelta
    from kanamemory.answer_input import COURSE_NON_TYPING
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    from kanamemory.records.display import build_records_page_model
    from kanamemory.records.service import learning_records_snapshot
    from support.learning_store_fixtures import ready

    store, learning = stores
    cid = "word:kept"
    learning.enroll(item(cid, family="word", abilities=["reading"], title="見本", reading="みほん"), now=START)
    first = ready(learning, cid)
    q = question(cid, "first", family="word", kind="vocab_reading", input_mode="text", ability="reading",
                 prompt="見本", answer="みほん")
    learning.append_questions(q, now=first)
    learning.submit("first", "にほん", False, now=first)
    learning.finalize("first", 1, now=first)
    now = START + timedelta(days=100)
    learning.append_questions(dict(q, id="next"), now=now)
    records = ReadOnlyRecordsService(store, learning, None)
    store.set_setting(COURSE_NON_TYPING, True)
    assert not records.load_page(status_filter="有待练", now=now).matched_course_ids
    assert "免键入中" in records.course_item_detail(cid, now=now).abilities[0].title_line
    summary = learning_records_snapshot(learning, now=now)
    assert not summary["due"] and not summary["items"][0]["units"][0]["due"]
    assert "免键入中" in build_records_page_model(summary, [], tz=store.zone).items[0].units[0].title_line
    store.set_setting(COURSE_NON_TYPING, False)
    assert records.load_page(status_filter="有待练", now=now).matched_course_ids == (cid,)
    learning.submit("next", "みほん", True, now=now)
    store.set_setting(COURSE_NON_TYPING, True)
    before = store._db.total_changes
    assert "待评分" in records.course_item_detail(cid, now=now).abilities[0].title_line
    assert records.load_page(status_filter="有待练", now=now).matched_course_ids == (cid,)
    summary = learning_records_snapshot(learning, now=now)
    assert summary["due"] == 1 and summary["items"][0]["units"][0]["due"]
    assert "待评分" in build_records_page_model(summary, [], tz=store.zone).items[0].units[0].title_line
    assert store._db.total_changes == before


def test_review_record_does_not_bypass_bridge_on_submitted_snapshot(stores):
    from datetime import timedelta
    from kanamemory.learning_store import pending_review_state
    from support.learning_store_fixtures import ready
    store, learning = stores
    cid = item()["id"]
    learning.enroll(item(), now=START)
    when = ready(learning)
    learning.append_questions(question(), now=when)
    learning.submit("q1", "正在读书", True, now=when)
    unit = learning.get_unit(cid, "understanding")
    deadline = when + timedelta(minutes=5)
    content = dict(store.queries.course_row(cid), stage="bridge", retrieval_at_utc=deadline.isoformat(),
                   guided_at_utc=None)
    before = store._db.total_changes
    def status(instant):
        return pending_review_state(learning, unit, content, enabled={"grammar_meaning"}, non_typing=False,
                                    available=True, blocked=False, now=instant)
    assert status(when)["awaiting_rating"] and not status(when)["due"]
    assert status(deadline)["due"]
    assert store._db.total_changes == before


@pytest.mark.parametrize("latest", ["correct", "preview", "unknown", "assisted", "incorrect", "retracted"])
def test_heard_word_requires_an_independent_sound_first_answer(stores, monkeypatch, latest):
    from datetime import timedelta
    from kanamemory import learning_evidence
    from support.learning_store_fixtures import ready
    store, learning = stores
    cid = "word:kana"
    learning.enroll(item(cid, family="word", abilities=["listening"], title="できる",
                         reading="できる", meaning="会"), now=START)
    when = ready(learning, cid)
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda _: True)
    read = store.queries.heard_transfer_words
    expected = {cid: ("v1", "できる")}
    def play(qid, now, condition):
        q = question(cid, qid, kind="vocab_audio_meaning", ability="listening", audio_text="できる",
                     answer="会", choices=["会", "去"], family="word")
        learning.append_questions(q, now=now)
        draft = {"audio_ok": True}
        if condition != "unknown":
            draft["options_before_audio"] = condition == "preview"
        learning.save_draft(qid, draft)
        correct = condition != "incorrect"
        learning.submit(qid, "会" if correct else "去", correct, assisted=condition == "assisted", now=now)
        learning.finalize(qid, 3 if correct and condition != "assisted" else 1, now=now)
    play("heard1", when, "correct")
    assert read(expected) == {cid}
    assert not read({cid: ("v1", "できた")}) and not read({cid: ("old", "できる")})
    later = when + timedelta(days=90)
    play("heard2", later, latest)
    if latest == "retracted":
        event = learning.practice_history(cid, "listening")[-1]
        learning_evidence.LearningEvidenceStore(store).retract("course:" + event["event_id"], "invalid", now=later)
    before = store._db.total_changes
    assert read(expected) == ({cid} if latest == "correct" else set())
    assert not store.queries.word_background_answers([cid])
    from kanamemory.browse_bank.service import ReadOnlyRecordsService
    records = ReadOnlyRecordsService(store, learning, None)
    page = records.load_page(status_filter="听词待确认", now=later)
    reasons = {"incorrect": "未答对", "preview": "提前看选项后答对", "assisted": "用提示后答对"}
    if latest in reasons:
        assert page.matched_course_ids == (cid,)
        assert "上次听词 · " + reasons[latest] in page.course_rows[0].button_text
        assert records.word_check_counts(later) == (("听词待确认", 1),)
        detail = records.course_item_detail(cid, now=later, browse_ids=page.matched_course_ids, status_filter="听词待确认")
        assert detail.progress_lines[0] == "上次听词 · " + reasons[latest]
        assert "先听完整个词" in detail.progress_lines[1]
    else:
        assert page.matched_course_ids == () and not records.word_check_counts(later)
    assert store._db.total_changes == before


def test_spelling_steps_bound_the_history_before_filtering_withdrawn_rows(stores, monkeypatch):
    from datetime import timedelta
    from kanamemory import learning_evidence
    from support.learning_store_fixtures import ready
    store, learning = stores
    cid = "word:window"
    learning.enroll(item(cid, family="word", title="駅", reading="えき", abilities=["use"]), now=START)
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda q: True)
    start = ready(learning, cid)
    for n in range(4):
        now = start + timedelta(days=n * 90)
        q = question(cid, f"try-{n}", kind="vocab_orthography", ability="use", family="word",
                     prompt="えき", answer="駅", choices=["駅", "川"])
        learning.append_questions(q, now=now)
        learning.submit(q["id"], "駅", True, now=now)
        learning.finalize(q["id"], 3, now=now)
    ev = learning.practice_history(cid, "use")[-2]
    learning_evidence.LearningEvidenceStore(store).retract("course:" + ev["event_id"], "invalid", now=now)
    before = store._db.total_changes
    ids = [*(f"word:{n}" for n in range(790)), cid, cid]
    rows = list(store.queries.recent_spelling_steps(ids, now))
    assert [r["question_id"] for r in rows] == ["try-3", "try-2", "try-1"]
    assert [r["confirmed"] for r in rows] == [1, 0, 1]
    assert not list(store.queries.recent_spelling_steps([], now))
    assert store._db.total_changes == before


@pytest.mark.parametrize("last", ["incorrect", "again", "assisted", "translation", "retracted", "reading",
                                  "paused", "untrusted", "audio", "preview", "wrong_family", "independent"])
def test_listening_background_uses_latest_rule_comprehension_not_just_an_introduction(stores, monkeypatch, last):
    from datetime import timedelta
    from kanamemory import learning_evidence
    from support.learning_store_fixtures import ready
    store, learning = stores
    cid = "grammar:synthetic:rule"
    learning.enroll(item(cid, abilities=["understanding"]), now=START)
    start = ready(learning, cid)
    query = store.queries.grammar_background_answers
    assert not query([cid])

    def grade(qid, when, mode):
        monkeypatch.setattr(learning_evidence, "reviewed_question", lambda _: mode != "untrusted")
        audio = mode in ("audio", "preview")
        task = "句中「駅」正确的假名读音是什么？" if mode == "reading" else "选出句意。"
        q = question(cid, qid, kind="grammar_audio_meaning" if audio else "grammar_meaning",
                     family="word" if mode == "wrong_family" else "grammar",
                     task=task, prompt="駅へ行きます。", answer="去车站", choices=["去车站", "回家"],
                     **({"requires_audio": True, "audio_text": "駅へ行きます。"} if audio else {}))
        learning.append_questions(q, now=when)
        presentation = None
        if audio:
            learning.save_draft(qid, dict(audio_ok=True, options_before_audio=mode == "preview"))
            presentation = dict(audio_used=True, options_before_audio=mode == "preview")
        if mode == "translation":
            learning.save_draft(qid, {}, translation_opened=True)
        correct = mode != "incorrect"
        learning.submit(qid, "去车站" if correct else "回家", correct, assisted=mode == "assisted", now=when,
                        presentation=presentation)
        learning.finalize(qid, 1 if mode in ("incorrect", "again", "assisted") else 3, now=when)

    grade("initial-rule", start, "independent")
    assert query([cid]) == {cid: {"understanding"}}
    later = start + timedelta(days=90)
    grade("next-rule", later, last)
    if last == "retracted":
        event = learning.practice_history(cid, "understanding")[-1]
        learning_evidence.LearningEvidenceStore(store).retract("course:" + event["event_id"], "invalid", now=later)
    if last == "paused":
        learning.set_suspended(cid, "understanding", True)
    before = store._db.total_changes
    assert query([cid, cid]) == ({cid: {"understanding"}} if last in ("independent", "audio") else {})
    assert not store.queries.word_background_answers([cid])
    assert store._db.total_changes == before


@pytest.mark.parametrize("last", ["incorrect", "assisted", "retracted", "paused", "untrusted", "translation"])
def test_background_word_needs_current_independent_evidence(stores, monkeypatch, last):
    from datetime import timedelta
    from kanamemory import learning_evidence
    from support.learning_store_fixtures import ready
    store, learning = stores
    cid = "word:evidence"
    learning.enroll(item(cid, family="word", abilities=["understanding"], title="会議",
                         reading="かいぎ", meaning="会议"), now=START)
    when = ready(learning, cid)
    def read():
        before = store._db.total_changes
        answer = store.queries.word_background_answers([cid, *("word:test-" + str(i) for i in range(810)), cid])
        assert store._db.total_changes == before
        return answer
    assert not read()
    monkeypatch.setattr(learning_evidence, "reviewed_question", lambda q: True)
    def grade(qid, now, *, correct=True, assisted=False):
        q = question(cid, qid, kind="vocab_meaning", prompt="会議", answer="会议", choices=["会议", "校长"],
                     family="word")
        learning.append_questions(q, now=now)
        if last == "translation" and qid == "second":
            learning.save_draft(qid, {}, translation_opened=True)
        learning.submit(qid, "会议" if correct else "校长", correct, assisted=assisted, now=now)
        learning.finalize(qid, 3 if correct and not assisted else 1, now=now)
    grade("first", when)
    assert read() == {cid: {"understanding"}}
    if last == "paused":
        learning.set_suspended(cid, "understanding", True)
        assert not read()
        learning.set_suspended(cid, "understanding", False)
        assert read() == {cid: {"understanding"}}
        return
    if last == "untrusted":
        monkeypatch.setattr(learning_evidence, "reviewed_question", lambda q: False)
    later = when + timedelta(days=90)
    grade("second", later, correct=last != "incorrect", assisted=last == "assisted")
    if last == "translation":
        assert learning.get_question("second")["result"]["assisted"] is False
        latest, = store.queries.latest_course_outcomes()
        assert latest["assisted"] and latest["outcome"] == "correct"
        counted, = store.queries.course_independent_evidence()
        assert counted["attempts"] == counted["successes"] == 1
        assert cid in {r[0] for r in store.queries.independent_prerequisite_rows()}
    if last == "retracted":
        event = learning.practice_history(cid, "understanding")[-1]
        learning_evidence.LearningEvidenceStore(store).retract("course:" + event["event_id"], "invalid", now=later)
    assert not read()


def test_translation_alone_never_claims_an_independent_prerequisite(stores, tmp_path):
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore
    from support.learning_store_fixtures import ready
    store, learning = stores
    cid = "word:translated"
    learning.enroll(item(cid, family="word", abilities=["understanding"], title="会議",
                         reading="かいぎ", meaning="会议"), now=START)
    when = ready(learning, cid)
    q = question(cid, "with-hint", kind="vocab_meaning", prompt="会議", answer="会议", choices=["会议", "校长"],
                 family="word")
    learning.append_questions(q, now=when)
    learning.save_draft("with-hint", {}, translation_opened=True)
    learning.submit("with-hint", "会议", True, now=when)
    learning.finalize("with-hint", 3, now=when)
    assert not list(store.queries.independent_prerequisite_rows())
    assert not list(store.queries.course_independent_evidence())
    with StudyStore(tmp_path / "translation-restored", "UTC") as restored:
        restored.import_backup(store.export_backup())
        assert not list(restored.queries.independent_prerequisite_rows())
        history = LearningStore(restored).practice_history(cid, "understanding")
        assert len(history) == 1 and history[0]["translation_opened"] and not history[0]["assisted"]


def test_additional_intro_examples_accept_only_the_exact_displayed_study_text():
    import json
    from kanamemory.course_line.sentence_history import exposed_utterances
    from kanamemory.example_catalogue import example_identity

    def seen(draft, extra="水を飲みます。"):
        snapshot = dict(family="grammar", instruction=dict(example="雨です。", examples=[
            dict(text=extra), dict(text="見本です。", text_role="ui"), dict(text="休みます。")]))
        return exposed_utterances([dict(source="lesson", content_id="grammar:g",
            snapshot_json=json.dumps(snapshot), draft_json=json.dumps(draft))])

    keys = [example_identity(t) for t in ("水を飲みます。", "見本です。")]
    checkpoint = dict(instruction_exposed_at_utc=START.isoformat(), shown_example_ids=keys)
    assert seen(checkpoint) == {"雨です", "水を飲みます"}
    assert seen(checkpoint, "水を飲みません。") == {"雨です"}
    assert seen({"shown_example_ids": keys}) == set()
    assert seen({"instruction_exposed_at_utc": START.isoformat()}) == {"雨です"}
    assert seen(dict(checkpoint, shown_example_ids=[{}])) == {"雨です"}


def test_separate_ability_intro_exposure_survives_without_marking_the_original_scope(stores):
    from kanamemory import ability_teaching
    from kanamemory.course_line.sentence_history import exposed_utterances
    store, learning = stores
    cid = "grammar:separate"
    learning.enroll(item(cid, abilities=["understanding", "application"],
                         instruction={"rule": "例句", "example": "雨です。"}), now=START)
    with learning._db:
        learning._transaction()
        ability_teaching.separate_untouched(learning._db, learning.instruction_row(cid, None),
                                           first_ability="understanding")
    assert not exposed_utterances(store.queries.course_sentence_sources())
    learning.mark_instruction_exposed(cid, now=START, instruction_scope="application")
    assert "instruction_exposed_at_utc" not in learning.instruction_item(cid)["checkpoint"]
    assert exposed_utterances(store.queries.course_sentence_sources()) == {"雨です"}


def test_sentence_history_crosses_lessons_and_lanes_without_turning_queued_text_into_exposure(stores):
    from kanamemory.course_planning import PassFacts
    from kanamemory.course_line.sentence_history import compare
    from kanamemory.learning_evidence import LearningEvidenceStore

    store, learning = stores
    text = "A：学校はあそこです。\nB：ありがとうございます！"
    listening = {"audio_text": "学校はあそこです。 ありがとうございます。", "target_id": "grammar:hear"}
    for name in ("reading", "hear", "unopened"):
        cid = "grammar:" + name
        learning.enroll(item(cid, instruction={"rule": "看例句", "example": text}), now=START)
        extra = {"kind": "grammar_audio_meaning", "audio_text": text} if name == "hear" else {}
        learning.append_questions(question(cid, qid=name, prompt=text, **extra), now=START)
    learning.save_draft("hear", {"presented": True, "options_before_audio": True})
    assert not compare(store.queries, [listening])[0].sources
    assert PassFacts(store.queries).exposed_audio() == set()
    learning.save_draft("reading", {"presented": True})
    learning.set_suspended("grammar:reading", "understanding", True)
    assert PassFacts(store.queries).exposed_audio() == {"学校はあそこですありがとうございます"}
    match, = compare(store.queries, [listening])
    assert match.sources == {"阅读题"} and match.other_lesson
    assert not compare(store.queries, [listening], exclude_id="reading")[0].sources
    learning.mark_instruction_exposed("grammar:hear", now=START)
    learning.save_draft("hear", {"audio_ok": True})
    practice = question("grammar:unopened", qid="extra", prompt=text)
    receipt = LearningEvidenceStore(store)
    receipt.record_course_practice_exposure("practice-1", practice, {"outcome": "correct"}, now=START)
    changes = store._db.total_changes
    match, = compare(store.queries, [listening])
    assert match.sources == {"讲解例句", "阅读题", "听力播放", "练习记录"}
    assert "含其他课" in match.lines()[0]
    assert compare(store.queries, [listening], exclude_id="hear")[0].sources == {"讲解例句", "阅读题", "练习记录"}
    assert store._db.total_changes == changes and not store._db.in_transaction
    assert receipt.retract("practice-1", "withdrawn", now=START)
    assert "练习记录" not in compare(store.queries, [listening])[0].sources


@pytest.mark.parametrize("consolidation", [True, False])
def test_practice_listening_exposure_requires_playback_and_survives_backup(stores, tmp_path, consolidation):
    import json
    from kanamemory.arrangement.model import StateRef
    from kanamemory.arrangement.sources.practice_exposure import ConsolidationExposure, StorePracticeExposure
    from kanamemory.course_line.sentence_history import compare, course_exposures
    from kanamemory.domain import StudyStore
    from kanamemory.learning_evidence import LearningEvidenceStore, validate_backup_rows

    store, learning = stores
    cid = "grammar:heard-practice"
    learning.enroll(item(cid), now=START)
    before = learning.get_unit(cid, "understanding")
    q = question(cid, "extra", kind="grammar_audio_meaning", audio_text="水を飲みます。",
                 answer="喝水", choices=["喝水", "买水"])
    ref = StateRef.course(cid, "understanding")
    exposure = StorePracticeExposure(store, learning)
    if consolidation:
        exposure = ConsolidationExposure(exposure)
    old = LearningEvidenceStore(store)
    old.record_course_practice_exposure("legacy", q, dict(outcome="correct"), now=START)
    assert not compare(store.queries, [q])[0].sources
    exposure.record(ref, q, START, correct=False, event_id="unconfirmed", answered_text="买水")
    assert not course_exposures(store.queries.course_sentence_sources())[0]
    exposure.record(ref, q, START, correct=False, event_id="heard", answered_text="买水", audio_played=True)
    saved = old.practice_exposure("heard")
    receipt = json.loads(saved["snapshot_json"])
    assert receipt["course_audio_played"] is True and "course_audio_played" not in receipt["assessment_question"]
    assert not saved["eligible"] and learning.get_unit(cid, "understanding") == before
    assert compare(store.queries, [q])[0].sources == {"练习记录"}
    assert course_exposures(store.queries.course_sentence_sources())[0] == {"水を飲みます"}
    with StudyStore(tmp_path / "restored-playback", "UTC") as restored:
        restored.import_backup(store.export_backup())
        assert compare(restored.queries, [q])[0].sources == {"练习记录"}
        assert LearningEvidenceStore(restored).retract("heard", "withdrawn", now=START)
        assert not compare(restored.queries, [q])[0].sources
    with store._db:
        for bad in ({"course_audio_played": 1}, {"course_audio_played": "true"},
                    {"assessment_question": dict(receipt["assessment_question"], audio_text="")}):
            store._db.execute("UPDATE learning_evidence SET snapshot_json=? WHERE event_id='heard'",
                              (json.dumps({**receipt, **bad}),))
            with pytest.raises(ValueError, match="playback"):
                validate_backup_rows(store._db)
        store._db.execute("UPDATE learning_evidence SET snapshot_json=? WHERE event_id='heard'",
                          (saved["snapshot_json"],))


@pytest.mark.parametrize("played", [False, True])
def test_saved_playback_precedes_a_stale_presentation_claim(stores, played):
    from kanamemory.course_line.sentence_history import compare
    from support.learning_store_fixtures import ready

    store, learning = stores
    cid = "grammar:heard-formal"
    learning.enroll(item(cid), now=START)
    now = ready(learning, cid)
    q = question(cid, "formal-audio", kind="grammar_audio_meaning", audio_text="水を飲みます。",
                 answer="喝水", choices=["喝水", "买水"])
    learning.append_questions(q, now=now)
    if played:
        learning.save_draft(q["id"], {"audio_ok": True})
    saved = learning.submit(q["id"], "喝水", True, presentation={"audio_used": not played}, now=now)
    assert saved["outcome"] == ("correct" if played else "device_failure")
    assert saved["presentation"]["audio_used"] is played
    assert bool(compare(store.queries, [q])[0].sources) is played


def test_sentence_history_uses_the_whole_retained_feed_and_marks_context_without_claiming_novelty():
    import json
    from kanamemory.course_line.sentence_history import compare

    def row(text, *, context="", draft=None, result=None, **fields):
        payload = dict(prompt=text, practice={"context_id": context}, **fields)
        return dict(content_id="other", source="question", snapshot_json=json.dumps(payload),
                    draft_json=json.dumps({"presented": True} if draft is None else draft),
                    result_json=json.dumps(result))

    queries = Mock()
    queries.course_sentence_sources.return_value = iter([
        row("スーパーへ行きます。"), row("母：夕飯を作ります。\n子供：もう帰ります。"),
        row("今日は学校です。", context="room"), row("明日も歩きます。", draft={"answer": ""}),
        row("手紙を読みます。", audio_text="手紙を読みます。", result={"outcome": "device_failure"}),
        row("明日も歩きます。", prompt_visible=False),
        row("私は（　）へ行く。", answer="駅", kind="grammar_cloze"),
        row("僕は（　）へ行く。", answer="駅", kind="grammar_cloze", result={"outcome": "revealed"}),
        row("", audio_text="山に行きます。", result={"presentation": {"audio_used": True}}),
        dict(row(""), snapshot_json="broken"),
        *[row("別の練習。") for _ in range(160)],
    ])
    candidates = [{"audio_text": text, "practice": {"context_id": "room" if i == 3 else ""}}
                  for i, text in enumerate(("ｽｰﾊﾟｰへ行きます！", "スパへ行きます。", "夕飯を作ります。食べますか。",
                                            "あしたは休みです。", "明日も歩きます。", "手紙を読みます。",
                                            "私は駅へ行く。", "僕は駅へ行く。", "山に行きます。"))]
    hits = compare(queries, candidates)
    assert hits[0].sources == {"阅读题"}
    assert hits[2].shared_part and not hits[2].sources
    assert hits[2].lines() == ("第 1 句也出现在阅读题中，整段不同。",)
    assert hits[3].shared_context and not hits[3].sources
    for i in (1, 4, 5, 6):
        assert hits[i].lines() == ("保留的课程记录中未找到相同原句。",)
    assert hits[7].sources == {"练习记录"} and hits[8].sources == {"听力播放"}
    queries.course_sentence_sources.assert_called_once_with("")


def test_history_numbers_the_current_audio_with_short_turns_without_printing_personal_quotes():
    from kanamemory.course_line.sentence_history import compare

    queries = Mock()
    queries.course_sentence_sources.return_value = iter(())
    hit, = compare(queries, [dict(audio_text="A：はい！\nB：もう帰ります。\nA：もう帰ります？")],
                   personal_quotes=["私だけのメモ。もう帰ります。"])
    assert hit.lines() == ("第 2、3 句也出现在个人摘录中，整段不同。",)


def test_visible_headers_and_eligible_pending_have_different_reservation_filters(stores):
    store, learning = stores
    for suffix in "dcab":
        learning.enroll(item("grammar:" + suffix, abilities=["understanding"]), now=START)
    for suffix in "abc":
        learning.append_questions(question("grammar:" + suffix, qid=suffix,
            kind="grammar_fill" if suffix == "c" else "grammar_meaning"), now=START)
    learning.set_suspended("grammar:b", "understanding", True)
    unit = learning.get_unit("grammar:a", "understanding")["unit_id"]
    # Eligibility checks the reservation's existence, not its payload.
    store.set_setting("retention_reservation_v1:" + unit, {"test_reservation": True})
    before, changes = tuple(store._db.iterdump()), store._db.total_changes
    reader = store.queries
    assert [tuple(row) for row in reader.pending_course_headers(["grammar_meaning"])] == [
        ("grammar:a", "understanding", "intro")]
    assert list(learning.iter_pending_questions(["grammar_meaning"])) == []
    assert [row["question_id"] for row in learning.iter_pending_questions()] == ["c"]
    assert [row[0] for row in reader.unqueued_course_ids(["understanding"])] == ["grammar:d"]
    assert reader.pending_course_headers([]) == reader.unqueued_course_ids([]) == []
    assert reader.course_ids() == ("grammar:a", "grammar:b", "grammar:c", "grammar:d")
    assert reader.course_ids_page(2, 1) == ("grammar:c", "grammar:a")
    assert reader.course_count() == 4 and reader.reviewed_course_count() == 0
    assert reader.pending_abilities("grammar:b") == {"understanding"}
    assert reader.instruction_ready_ids() == set()
    assert reader.first_pending_question_id(unit) == "a"
    assert reader.latest_primary_rating(unit) is None
    assert reader.course_row("grammar:a")["stage"] == "intro"
    # The original draft lookup has no ordering contract; all saved IDs remain.
    assert sorted(row[0] for row in reader.unanswered_course_rows()) == ["a", "b", "c"]
    assert [row["content_id"] for row in reader.diagnostic_scope_rows()] == ["grammar:a", "grammar:c", "grammar:d"]
    assert reader.recent_evidence_rows() == []
    assert set(reader.unfinished_course_ids()) == set(reader.course_ids())
    assert len(reader.course_progress_rows()) == 4
    assert reader.active_review_units() == []
    assert reader.reviewed_kana_rows() == []
    assert tuple(store._db.iterdump()) == before
    assert store._db.total_changes == changes


def test_introduced_kana_are_kana_cards_by_script_without_word_skills(stores):
    store, _ = stores
    assert store.queries.introduced_kana_ids() == set()
    for content_id, skill, script, suspended in (("kana-3042", "kana_choice", "hiragana", 0),
                                                 ("kana-3042", "kana_romaji", "hiragana", 0),
                                                 ("kana-30a2", "romaji_kana", "katakana", 1),
                                                 ("word-neko", "word_meaning_kana", "hiragana", 0)):
        store._db.execute("""INSERT INTO study_card(card_id,content_id,content_version,skill,script,
            scheduler_state_json,scheduler_version,due_at_utc,introduced_at_utc,review_count,suspended)
            VALUES (?,?,?,?,?,'{}','v',?,?,1,?)""",
            (f"{content_id}:{skill}:{script}", content_id, "1", skill, script, START.isoformat(),
             START.isoformat(), suspended))
    store._db.commit()
    before, changes = tuple(store._db.iterdump()), store._db.total_changes
    # The study path's kana entry id form, which question_dependencies "kana" lists use.
    assert store.queries.introduced_kana_ids() == {"kana:kana-3042:hiragana", "kana:kana-30a2:katakana"}
    assert tuple(store._db.iterdump()) == before and store._db.total_changes == changes


def test_session_headers_keep_completed_prefix_and_disabled_kinds_without_hydration(stores, monkeypatch):
    store, _ = stores
    questions = [Question("kana-a", "kana_choice", "hiragana", "あ", "a", ["a", "i"]),
                 Question("kana-ki", "romaji_handwriting", "katakana", "ki", "キ", []),
                 Question("word-cat", "word_kana", "hiragana", "", "ねこ", ["ね", "こ"])]
    sid = store.start_session(questions, now=START)
    store.save_session_progress(sid, 1, 1, state={"word_answer": "き"})
    store.set_setting("practice_preferences", {"enabled": ["kana_choice"]})
    store._session_snapshot(sid)  # Already read by the containing route action.
    before, changes = tuple(store._db.iterdump()), store._db.total_changes
    monkeypatch.setattr(store, "get_session_questions", Mock(side_effect=AssertionError("No hydration")))
    monkeypatch.setattr(store._snapshot_reader, "_parse", Mock(side_effect=AssertionError("No redecoding")))
    headers = store.session_question_headers(sid)
    assert headers == (("kana-a", "kana_choice", "hiragana"),
                       ("kana-ki", "romaji_handwriting", "katakana"),
                       ("word-cat", "word_kana", "hiragana"))
    assert tuple(store._db.iterdump()) == before
    assert store._db.total_changes == changes


def test_readers_see_transactional_enrollment_and_do_not_commit_it(stores):
    store, learning = stores
    learning.enroll(item("grammar:existing", abilities=["understanding"]), now=START)
    before = tuple(store._db.iterdump())
    reader, teaching = store.queries, store.teaching_queries
    with pytest.raises(RuntimeError, match="rollback boundary"):
        with store._db:
            store._db.execute("BEGIN IMMEDIATE")
            store._db.execute("UPDATE learning_content SET stage='guide' WHERE content_id='grammar:existing'")
            changes = store._db.total_changes
            trace = []
            store._db.set_trace_callback(trace.append)
            try:
                header = reader.course_introduction_header("grammar:existing")
                assert header["stage"] == "guide" and store.in_transaction
                entry = {"kind": "learning", "content_id": "grammar:existing",
                         "introduction_id": header["introduction_id"]}
                assert teaching.explicit_entry_alive(entry)
                assert reader.course_suspensions("grammar:existing") == {"understanding": 0}
                assert reader.pending_course_modes("grammar:existing") == set()
                assert store._db.total_changes == changes
                assert all(sql.lstrip().upper().startswith("SELECT") for sql in trace)
            finally:
                store._db.set_trace_callback(None)
            raise RuntimeError("rollback boundary")
    assert reader.course_introduction_header("grammar:existing")["stage"] == "intro"
    assert not store.in_transaction
    assert tuple(store._db.iterdump()) == before


def test_untaught_lessons_are_those_whose_first_teaching_was_not_shown():
    """Design 12 N14 (the add page's 待初学): an ability that opens later on a taught lesson does not count."""
    import json
    from kanamemory.study_queries import StudyQueries

    def row(cid, stage, checkpoint, scope=None):
        return {"content_id": cid, "stage": stage, "checkpoint_json": json.dumps(checkpoint),
                "guided_at_utc": None, **({"instruction_scope": scope} if scope else {})}
    probe = {"supports_initial_familiarity": True, "initial_familiarity": {
        "version": 1, "evidence": "probe_v1", "levels": {"understanding": "familiar"}, "route": "diagnostic",
        "selected_at_utc": "2026-11-25T12:45:15+00:00", "diagnostic_state": "active"}}
    declined = {"supports_initial_familiarity": True, "initial_familiarity": {
        **probe["initial_familiarity"], "route": "full", "diagnostic_state": "needs_teaching", "probe_declined": True}}
    rows = [
        # Taught and rated; its listening ability, opened later, still waits in teaching.
        row("word:taught", "done", {"instruction_exposed_at_utc": "2026-11-25T12:09:19+00:00"}),
        row("word:taught", "intro", {"supports_initial_familiarity": True}, "listening"),
        row("grammar:probing", "check", probe),          # its probe is open: never taught yet
        row("grammar:declined", "intro", declined),      # 还不会: its teaching is ready, not shown yet
        row("word:fresh", "intro", {"supports_initial_familiarity": True}),
        row("word:finished", "done", {"instruction_exposed_at_utc": "2026-11-25T12:09:19+00:00"}),
        row("word:batch", "intro", {"intro_route": "batch_v1"}),   # an earlier release's cards were shown
    ]
    reader = StudyQueries(Mock())
    assert reader.untaught_course_ids(rows) == ("grammar:probing", "grammar:declined", "word:fresh")
    assert set(reader.unfinished_course_ids(rows)) == {"word:taught", "grammar:probing", "grammar:declined",
                                                       "word:fresh", "word:batch"}
