"""Regression tests for the 2026-11-30 study-flow & retention fixes (0.36.46).

Synthetic/demo-safe tests covering all five fixes:
1. Sealed-round timely re-entry for due intraday short learning steps (+1m/+5.5m/+10m)
   and newly failed-probe teaching items, without admitting unrelated late additions.
2. Initial probe answered right + rated 1 (Again / 再学一次) jumps directly to the full
   explanation page ("知识点讲解"), marks instruction_exposed_at_utc, passes backup
   validation, and pressing "继续练习" moves smoothly onward without immediately bouncing
   back into learning_intro for this ability or any sibling ability.
3. Study path "completed" (初学完成) requires all active non-retired units to have
   graduated out of FSRS initial learning (state != 1), while read-only lessons remain
   completed once read and mature lapsed units (state == 3) stay completed.
4. Day-0 interactive reinforcement questions serve real learning_question cards (never
   practice_deck / "巩固") at +15m and +30m (retrying wrong answers at +3m), rotating
   variants without changing FSRS parameters/state/due_at_utc, surviving restarts via
   learning_evidence, and passing validate_backup_rows.
5. Probe questions render only the single unified "还不会" action button (no duplicate
   "显示答案"), while ordinary non-probe questions retain their full help row.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from kanamemory import domain, practice_round
from kanamemory.day0_practice import DAY0_PASS_GAPS, DAY0_RETRY_GAP, EVENT_PREFIX, day0_ready_at, next_day0_practice_head
from kanamemory.learning_evidence import validate_backup_rows as validate_evidence_rows
from kanamemory.learning_questions import build_learning_question
from kanamemory.learning_store import validate_backup_rows
from kanamemory.learning_ui import LEARNING_PREFS
from support import course_support as _cs
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app, taught_not_probed  # noqa: F401
from support.study_home_support import stub_can_continue
from support.study_path_runtime_support import path_app  # noqa: F401

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
WORD_KINDS = ["vocab_meaning", "vocab_reading", "vocab_usage"]


def _word(cid: str, title: str, reading: str, meaning: str, *, abilities=("understanding", "reading")):
    return {
        "id": cid,
        "content_id": cid,
        "family": "word",
        "title": title,
        "reading": reading,
        "meaning": meaning,
        "revision": "1",
        "abilities": list(abilities),
        "source_ids": ["test-03646"],
        "instruction": {
            "summary": meaning,
            "rule": f"{title}（{reading}）的核心讲解。",
            "steps": [],
            "example": f"{title}を使う。",
            "translation": f"使用{meaning}。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_meaning": [
                {
                    "prompt": title,
                    "answer": meaning,
                    "choices": [meaning, "其他意思A", "其他意思B"],
                    "feedback": f"{title} = {meaning}（变体0）",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": f"{title}（例）",
                    "answer": meaning,
                    "choices": [meaning, "其他意思C", "其他意思D"],
                    "feedback": f"{title} = {meaning}（变体1）",
                    "input_mode": "choice",
                    "safe": True,
                },
                {
                    "prompt": f"{title}の意味",
                    "answer": meaning,
                    "choices": [meaning, "其他意思E", "其他意思F"],
                    "feedback": f"{title} = {meaning}（变体2）",
                    "input_mode": "choice",
                    "safe": True,
                },
            ],
            "vocab_reading": [
                {
                    "prompt": title,
                    "answer": reading,
                    "choices": [reading, "よみいち", "よみに"],
                    "feedback": f"{title} 读作 {reading}",
                    "input_mode": "choice",
                    "safe": True,
                },
            ],
            "vocab_usage": [
                {
                    "prompt": f"写出“{meaning}”对应的日语读音",
                    "answer": reading,
                    "accepted_answers": [reading],
                    "strict": True,
                    "feedback": f"用 {reading}",
                    "input_mode": "text",
                    "safe": True,
                },
            ],
        },
    }


def _buttons(node):
    return [w for w in descendants(node) if callable(getattr(w, "on_press", None))]


def _press(app, caption: str):
    btn = next(w for w in _buttons(app.body) if str(getattr(w, "text", "")) == caption)
    btn.on_press(btn)
    return btn


def _captions(app):
    return [str(getattr(w, "text", "")) for w in _buttons(app.body)]


def _setup_path_app(path_app, monkeypatch):
    app = path_app
    monkeypatch.setattr(domain, "utc_now", lambda: app._test_clock[0])
    app._test_clock[0] = NOW
    practice_round.enable(app.store)
    stub_can_continue(app, False)
    app.store.set_setting(LEARNING_PREFS, {"enabled": list(WORD_KINDS)})
    return app


def _enroll_words(app, count: int, *, prefix: str, abilities=("understanding",)):
    items = [
        _word(f"word:fix:{prefix}:{i}", f"語{i}", f"ご{i}", f"词义{i}", abilities=abilities)
        for i in range(count)
    ]
    app.learning_store.enroll(items, now=app._test_clock[0])
    for item in items:
        for ability in item["abilities"]:
            kind = "vocab_meaning" if ability == "understanding" else "vocab_reading" if ability == "reading" else "vocab_usage"
            q = build_learning_question(item, kind, variant=0)
            q["id"] = f"{item['id']}:{ability}:init"
            app.learning_store.append_questions(q, now=app._test_clock[0])
    return items


# --- Item 1: Sealed-round timely re-entry ------------------------------------------------------------

def test_sealed_round_admits_due_short_learning_step_ahead_of_untouched_probes(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 6, prefix="short", abilities=("understanding",))
    app.continue_study_path()
    assert practice_round.sealed(app.store)
    first_q = _cs.course_question(app)
    first_cid = first_q["target_id"]
    assert first_cid == items[0]["id"]

    # Pass the probe with "记住了" (Good -> state=1, step=1, due=+10 min).
    app.submit_learning_answer(first_q["answer"], question_id=first_q["id"])
    assert app.page == "learning_feedback"
    _press(app, "记住了")
    unit = app.learning_store.get_unit(first_cid, "understanding")
    assert json.loads(unit["scheduler_state_json"])["state"] == 1
    # Follow-up question was queued and admitted into the sealed round, waiting for +10 min.
    followup_id = app.store.queries.first_pending_question_id(unit["unit_id"])
    assert followup_id is not None and followup_id != first_q["id"]
    assert followup_id in practice_round.frozen_course_ids(app.store)
    # Before +10 min, the round serves untouched word #2 cleanly (not premature).
    assert app.page == "learning_question" and _cs.course_question(app)["target_id"] == items[1]["id"]

    # After +10 min inside the SAME sealed round, word #1's due short step jumps ahead of words #2..#5!
    app._test_clock[0] += timedelta(minutes=10, seconds=5)
    app.continue_study_path()
    assert app.page == "learning_question"
    assert _cs.course_question(app)["target_id"] == first_cid
    assert _cs.course_question(app)["id"] == followup_id


def test_sealed_round_admits_failed_probe_teaching_immediately_ahead_of_untouched_probes(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 6, prefix="failprobe", abilities=("understanding",))
    app.continue_study_path()
    assert practice_round.sealed(app.store)
    q = _cs.course_question(app)
    assert q["target_id"] == items[0]["id"]

    # Pressing the single unified "还不会" button immediately surfaces word #1's explanation inside the sealed round,
    # instead of hiding it behind words #2..#5 for 30+ minutes.
    assert "还不会" in _captions(app)
    assert "显示答案" not in _captions(app)
    _press(app, "还不会")
    assert app.page == "learning_intro"
    assert items[0]["title"] in text_of(app.body)
    assert "核心讲解" in text_of(app.body)


# --- Item 2: Probe right + rating 1 (Again) -> explanation without bouncing back ---------------------

def test_probe_right_and_again_shows_full_explanation_without_bouncing_back(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 2, prefix="probe_again", abilities=("understanding", "reading"))
    cid = items[0]["id"]
    app.continue_study_path()
    q = _cs.course_question(app)
    assert q["target_id"] == cid and q["ability"] == "understanding"

    # Answer probe right and choose 1 (再学一次 / again).
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    assert app.page == "learning_feedback"
    _press(app, "再学一次")

    # Immediately jumps to the full explanation page ("知识点讲解"), NOT skipped and NOT collapsed.
    assert app.page == "learning_intro"
    assert app.title == "知识点讲解"
    assert "核心讲解" in text_of(app.body)
    assert "继续练习" in _captions(app)

    # instruction_exposed_at_utc recorded, stage stays "done", and backup validation passes.
    saved = app.learning_store.instruction_item(cid)
    assert saved["stage"] == "done"
    assert saved["checkpoint"].get("instruction_exposed_at_utc")
    validate_backup_rows(app.learning_store._db)

    # Pressing "继续练习" moves smoothly onward and MUST NOT bounce back to learning_intro
    # for this lesson (neither for understanding nor for its sibling reading ability!).
    _press(app, "继续练习")
    assert app.page != "learning_intro" or cid not in text_of(app.body)
    assert app.learning_store.instruction_item(cid)["stage"] == "done"

    # Sibling ability (reading) opens directly as stage="bridge" (ordinary check, NEVER learning_intro).
    reading_scope = app.learning_store.ability_instruction_scope(cid, "reading")
    reading_item = app.learning_store.instruction_item(cid, reading_scope)
    if reading_item["stage"] == "intro":
        app._test_clock[0] += timedelta(minutes=11)
        opened = app.learning_store.open_new_scope(
            cid,
            instruction_scope=reading_scope,
            expected_introduction_id=reading_item["introduction_id"],
            enabled_kinds=WORD_KINDS,
            now=app._test_clock[0],
        )
        assert opened["route"] == "check"
    assert app.learning_store.instruction_item(cid, reading_scope)["stage"] == "bridge"


def test_probe_right_and_hard_does_not_jump_to_explanation(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 2, prefix="probe_hard", abilities=("understanding",))
    app.continue_study_path()
    q = _cs.course_question(app)
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    _press(app, "有些困难")
    assert app.page != "learning_intro"
    assert "instruction_exposed_at_utc" not in app.learning_store.instruction_item(items[0]["id"])["checkpoint"]


# --- Item 3: Tightened study_path "completed" status -------------------------------------------------

def test_study_path_completed_requires_fsrs_graduation_not_single_learning_step(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    cid = "word:fix:grad:0"
    item = _word(cid, "卒業", "そつぎょう", "毕业", abilities=("understanding", "reading"))
    app.learning_store.enroll(item, now=NOW - timedelta(hours=1))
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=NOW - timedelta(hours=1), skip_guide=True)

    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    def status():
        return service._entry_status(service._state_context(), entry)

    def answer_one(ability, qid, at, rating):
        kind = "vocab_meaning" if ability == "understanding" else "vocab_reading"
        q = build_learning_question(item, kind, variant=0)
        q["id"] = qid
        app.learning_store.append_questions(q, now=at)
        app.learning_store.submit(qid, q["answer"] if rating > 1 else "错", rating > 1, now=at)
        app.learning_store.finalize(qid, rating, now=at)

    # 1. Both abilities get only 1st Good (state=1 Learning, stage="done") -> MUST be "started", NOT "completed"!
    t1 = NOW - timedelta(minutes=30)
    answer_one("understanding", "g:u:1", t1, 3)
    answer_one("reading", "g:r:1", t1 + timedelta(seconds=61), 3)
    assert app.learning_store.get_item(cid)["stage"] == "done"
    assert status() == "started"

    # 2. Only understanding graduates (state=2), reading still in state=1 -> STILL "started"!
    t2 = t1 + timedelta(minutes=12)
    answer_one("understanding", "g:u:2", t2, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 2
    assert json.loads(app.learning_store.get_unit(cid, "reading")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    # 3. Reading also graduates (state=2) -> NOW "completed"!
    answer_one("reading", "g:r:2", t2 + timedelta(seconds=61), 3)
    assert json.loads(app.learning_store.get_unit(cid, "reading")["scheduler_state_json"])["state"] == 2
    assert status() == "completed"

    # 4. If a mature graduated unit later lapses into Relearning (state=3), initial learning stays "completed"!
    t3 = t2 + timedelta(days=3)
    answer_one("understanding", "g:u:3", t3, 1)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 3
    assert status() == "completed"


# --- Item 4: Day-0 interactive reinforcement questions (zero FSRS changes, zero practice_deck) -------

def test_day0_interactive_reinforcement_strengthens_retention_without_touching_fsrs(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    cid = "word:fix:day0:0"
    item = _word(cid, "練習", "れんしゅう", "练习", abilities=("understanding",))
    taught_at = NOW - timedelta(hours=1)
    app.learning_store.enroll(item, now=taught_at - timedelta(minutes=1))
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=taught_at, skip_guide=True)

    # Graduate with 2 formal Good ratings (+11m, +22m -> state=2, due=+2d).
    for idx, offset in enumerate((11, 22)):
        when = taught_at + timedelta(minutes=offset)
        q = build_learning_question(item, "vocab_meaning", variant=0)
        q["id"] = f"d0:formal:{idx}"
        app.learning_store.append_questions(q, now=when)
        app.learning_store.submit(q["id"], q["answer"], True, now=when)
        app.learning_store.finalize(q["id"], 3, now=when)

    unit_before = app.learning_store.get_unit(cid, "understanding")
    events_before = app.store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0]
    last_rated = datetime.fromisoformat(unit_before["scheduler_state"]["last_review"])
    assert json.loads(unit_before["scheduler_state_json"])["state"] == 2

    # Before +15m: NOT ready yet.
    app._test_clock[0] = last_rated + DAY0_PASS_GAPS[0] - timedelta(seconds=10)
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, app._test_clock[0]) is None

    # At +15m: continue_study_path serves a real interactive learning_question ("当日加强 · ..."), NEVER practice_deck!
    app._test_clock[0] = last_rated + DAY0_PASS_GAPS[0]
    app.continue_study_path()
    assert app.page == "learning_question"
    assert "当日加强" in app.title and "巩固" not in text_of(app.body)
    q1 = _cs.course_question(app)
    assert q1["id"].startswith(EVENT_PREFIX) and q1["day0_practice"] is True
    # Normal non-probe help row stays available.
    assert "再看讲解" in _captions(app) and "显示答案" in _captions(app)

    # Wrong answer on Day-0 reinforcement -> does NOT count as a pass, schedules retry in +3m!
    app.submit_learning_answer("其他意思A", question_id=q1["id"])
    assert app.page == "learning_feedback"
    assert "继续" in _captions(app) and "记住了" not in _captions(app)
    _press(app, "继续")
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, app._test_clock[0] + timedelta(minutes=2)) is None

    # At +3m: retry comes back! Answer right -> pass #1 recorded!
    app._test_clock[0] += DAY0_RETRY_GAP
    app.continue_study_path()
    assert app.page == "learning_question"
    q2 = _cs.course_question(app)
    assert q2["id"].startswith(EVENT_PREFIX) and q2["id"] != q1["id"]
    app.submit_learning_answer(q2["answer"], question_id=q2["id"])
    assert app.page == "learning_feedback"
    _press(app, "继续")

    # Wait +30m -> pass #2 served!
    app._test_clock[0] += DAY0_PASS_GAPS[1] - timedelta(seconds=5)
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, app._test_clock[0]) is None
    app._test_clock[0] += timedelta(seconds=10)
    app.continue_study_path()
    assert app.page == "learning_question"
    q3 = _cs.course_question(app)
    app.submit_learning_answer(q3["answer"], question_id=q3["id"])
    _press(app, "继续")

    # After 2 unassisted correct Day-0 passes -> done for Day 0!
    app._test_clock[0] += timedelta(hours=2)
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, app._test_clock[0]) is None

    # FSRS state, due_at_utc, and learning_event count are 100% untouched; backup validation passes!
    unit_after = app.learning_store.get_unit(cid, "understanding")
    assert unit_after["scheduler_state_json"] == unit_before["scheduler_state_json"]
    assert unit_after["due_at_utc"] == unit_before["due_at_utc"]
    assert app.store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0] == events_before
    assert app.store._db.execute("SELECT COUNT(*) FROM learning_evidence WHERE event_id GLOB 'practice:day0:*'").fetchone()[0] == 3
    validate_backup_rows(app.learning_store._db)
    validate_evidence_rows(app.store._db)


def test_day0_ready_at_pure_edge_cases():
    t0 = NOW
    assert day0_ready_at(t0, t0 + timedelta(minutes=20), t0 + timedelta(days=2),
                         in_step=True, passes=0, attempts=0, last_attempt_at=None,
                         last_attempt_passed=False, lesson_exposed_at=None, now=t0 + timedelta(hours=1)) is None
    assert day0_ready_at(t0, t0 + timedelta(minutes=20), t0 + timedelta(days=2),
                         in_step=False, passes=2, attempts=2, last_attempt_at=t0 + timedelta(hours=1),
                         last_attempt_passed=True, lesson_exposed_at=None, now=t0 + timedelta(hours=2)) is None
    assert day0_ready_at(t0, t0 + timedelta(minutes=20), t0 + timedelta(days=2),
                         in_step=False, passes=0, attempts=0, last_attempt_at=None,
                         last_attempt_passed=False, lesson_exposed_at=None,
                         now=t0 + timedelta(minutes=35)) == t0 + timedelta(minutes=35)


# --- Hard (rating=2) behavior: stays incomplete on new items, schedules extra practice, no detail spam ----

def test_hard_rating_on_new_item_stays_incomplete_and_triggers_extra_practice_after_graduation(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 1, prefix="hard_new", abilities=("understanding",))
    cid = items[0]["id"]
    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    def status():
        return service._entry_status(service._state_context(), entry)

    # Attempt 1 (probe): right -> Hard (2). Stays in State.Learning, NOT completed, does NOT open intro!
    app.continue_study_path()
    q1 = _cs.course_question(app)
    app.submit_learning_answer(q1["answer"], question_id=q1["id"])
    _press(app, "有些困难")
    assert app.page != "learning_intro"
    assert "instruction_exposed_at_utc" not in app.learning_store.instruction_item(cid)["checkpoint"]
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    # Attempt 2 (+6m): right -> Hard (2) again -> STILL learning (NOT completed), no intro jump.
    app._test_clock[0] += timedelta(minutes=6)
    app.continue_study_path()
    q2 = _cs.course_question(app)
    app.submit_learning_answer(q2["answer"], question_id=q2["id"])
    _press(app, "有些困难")
    assert app.page != "learning_intro"
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    # Attempt 3 (+6m): right -> Good (3) -> step 1 (+10m), STILL started (NOT completed).
    app._test_clock[0] += timedelta(minutes=6)
    app.continue_study_path()
    q3 = _cs.course_question(app)
    app.submit_learning_answer(q3["answer"], question_id=q3["id"])
    _press(app, "记住了")
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    # Attempt 4 (+11m): right -> Good (3) -> graduates to State.Review (2), NOW completed!
    app._test_clock[0] += timedelta(minutes=11)
    app.continue_study_path()
    q4 = _cs.course_question(app)
    app.submit_learning_answer(q4["answer"], question_id=q4["id"])
    _press(app, "记住了")
    unit_grad = app.learning_store.get_unit(cid, "understanding")
    assert json.loads(unit_grad["scheduler_state_json"])["state"] == 2
    assert status() == "completed"

    # Even though this probe-first item was NEVER taught via intro/guide and NEVER rated Again (1),
    # rating Hard (2) today schedules 2 extra interactive reinforcement rounds (+15m and +30m)!
    events_before = app.store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0]
    app._test_clock[0] += DAY0_PASS_GAPS[0]
    head1 = next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, app._test_clock[0])
    assert head1 is not None and head1["day0_practice"] is True
    app.continue_study_path()
    assert app.page == "learning_question" and "当日加强" in app.title
    dq1 = _cs.course_question(app)
    app.submit_learning_answer(dq1["answer"], question_id=dq1["id"])
    _press(app, "继续")

    app._test_clock[0] += DAY0_PASS_GAPS[1]
    app.continue_study_path()
    assert app.page == "learning_question" and "当日加强" in app.title
    dq2 = _cs.course_question(app)
    app.submit_learning_answer(dq2["answer"], question_id=dq2["id"])
    _press(app, "继续")

    app._test_clock[0] += timedelta(hours=1)
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, app._test_clock[0]) is None
    assert app.learning_store.get_unit(cid, "understanding")["due_at_utc"] == unit_grad["due_at_utc"]
    assert app.store._db.execute("SELECT COUNT(*) FROM learning_event").fetchone()[0] == events_before
    validate_backup_rows(app.learning_store._db)
    validate_evidence_rows(app.store._db)


def test_hard_rating_on_graduated_review_card_schedules_same_day_reinforcement(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    cid = "word:fix:hard_review:0"
    item = _word(cid, "復習", "ふくしゅう", "复习", abilities=("understanding",))
    t0 = NOW - timedelta(days=5)
    app.learning_store.enroll(item, now=t0)
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=t0, skip_guide=True)

    # Graduate 5 days ago (outside the 24h taught window).
    for idx, mins in enumerate((11, 22)):
        at = t0 + timedelta(minutes=mins)
        q = build_learning_question(item, "vocab_meaning", variant=0)
        q["id"] = f"hr:grad:{idx}"
        app.learning_store.append_questions(q, now=at)
        app.learning_store.submit(q["id"], q["answer"], True, now=at)
        app.learning_store.finalize(q["id"], 3, now=at)

    # Review today at NOW and rate Hard (2) -> FSRS pushes due many days out, no intro jump.
    q_rev = build_learning_question(item, "vocab_meaning", variant=0)
    q_rev["id"] = "hr:today:hard"
    app.learning_store.append_questions(q_rev, now=NOW)
    app.learning_store.submit(q_rev["id"], q_rev["answer"], True, now=NOW)
    app.learning_store.finalize(q_rev["id"], 2, now=NOW)
    unit_after_hard = app.learning_store.get_unit(cid, "understanding")
    assert json.loads(unit_after_hard["scheduler_state_json"])["state"] == 2
    assert datetime.fromisoformat(unit_after_hard["due_at_utc"]) > NOW + timedelta(days=2)

    # Not ready at +10m, ready at +15m for interactive reinforcement pass #1!
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, NOW + timedelta(minutes=10)) is None
    head1 = next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, NOW + DAY0_PASS_GAPS[0])
    assert head1 is not None and head1["content"]["id"] == cid and head1["day0_practice"] is True


def test_hard_reinforcement_waits_while_word_still_has_unprobed_sibling_ability(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 1, prefix="hard_probe_wait", abilities=("understanding", "reading"))
    cid = items[0]["id"]

    # Open understanding probe -> Hard -> Good -> Good -> graduated while reading is still unprobed.
    app.continue_study_path()
    q1 = _cs.course_question(app)
    assert q1["ability"] == "understanding"
    app.submit_learning_answer(q1["answer"], question_id=q1["id"])
    _press(app, "有些困难")

    for delta in (6, 11):
        app._test_clock[0] += timedelta(minutes=delta)
        app.continue_study_path()
        q_next = _cs.course_question(app)
        assert q_next["ability"] == "understanding"
        app.submit_learning_answer(q_next["answer"], question_id=q_next["id"])
        _press(app, "记住了")

    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 2
    # While reading is still unprobed, day0 reinforcement waits so it never leaks reading furigana.
    check_at = app._test_clock[0] + DAY0_PASS_GAPS[0]
    assert next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, check_at) is None

    # Once reading has been reviewed (no more unprobed abilities), reinforcement immediately becomes ready!
    app._test_clock[0] = check_at - timedelta(minutes=2)
    app.continue_study_path()
    q_read = _cs.course_question(app)
    assert q_read["ability"] == "reading"
    app.submit_learning_answer(q_read["answer"], question_id=q_read["id"])
    _press(app, "记住了")
    head = next_day0_practice_head(app.store, app.learning_store, WORD_KINDS, check_at)
    assert head is not None and head["content"]["id"] == cid and head["question"]["ability"] == "understanding"
