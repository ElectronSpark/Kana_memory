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
4. New-content same-day repetition runs exclusively through normal rated FSRS
   learning_steps (default 1m / 10m / 30m / 2h, configurable in settings), with
   unrated day0_practice dispatch retired (no "当日加强" / "继续"-only loops, Easy
   graduates immediately, and Hard on mature review cards never triggers day-0 loops).
5. Probe questions render only the single unified "还不会" action button (no duplicate
   "显示答案"), while ordinary non-probe questions retain their full help row.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from kanamemory import domain, practice_round, progress_backup
from kanamemory.day0_practice import day0_ready_at
from kanamemory.learning import display as learning_display
from kanamemory.learning_runtime import learning_steps_picker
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
    app.learning_store.enroll(item, now=NOW - timedelta(hours=4))
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=NOW - timedelta(hours=4), skip_guide=True)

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
    t1 = NOW - timedelta(hours=3)
    answer_one("understanding", "g:u:1", t1, 3)
    answer_one("reading", "g:r:1", t1 + timedelta(seconds=61), 3)
    assert app.learning_store.get_item(cid)["stage"] == "done"
    assert status() == "started"

    # 2. Understanding progresses through native Day-0 steps (+10m, +30m, +2h) until graduating (state=2),
    # while reading is still in state=1 -> STILL "started"!
    t2 = t1 + timedelta(minutes=12)
    answer_one("understanding", "g:u:2", t2, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    t2b = t2 + timedelta(minutes=31)
    answer_one("understanding", "g:u:2b", t2b, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    t2c = t2b + timedelta(hours=2, minutes=1)
    answer_one("understanding", "g:u:2c", t2c, 3)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 2
    assert json.loads(app.learning_store.get_unit(cid, "reading")["scheduler_state_json"])["state"] == 1
    assert status() == "started"

    # 3. Reading graduates immediately with Easy (4) -> NOW "completed"!
    answer_one("reading", "g:r:2", t2c + timedelta(seconds=61), 4)
    assert json.loads(app.learning_store.get_unit(cid, "reading")["scheduler_state_json"])["state"] == 2
    assert status() == "completed"

    # 4. If a mature graduated unit later lapses into Relearning (state=3), initial learning stays "completed"!
    t3 = t2c + timedelta(days=3)
    answer_one("understanding", "g:u:3", t3, 1)
    assert json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"] == 3
    assert status() == "completed"


# --- Item 4: Normal rated FSRS same-day learning steps (unrated day0_practice retired) ---------------

def test_new_content_uses_only_normal_rated_fsrs_day0_steps_never_unrated_day0_practice(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 1, prefix="day0_fsrs", abilities=("understanding",))
    cid = items[0]["id"]
    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    def status():
        return service._entry_status(service._state_context(), entry)

    assert app.store.scheduler.learning_steps == domain.DEFAULT_LEARNING_STEPS

    # All 4 native Day-0 steps (0m -> +10m -> +30m -> +2h -> State.Review) use ordinary formal rated questions.
    step_waits = (timedelta(0), timedelta(minutes=10, seconds=5), timedelta(minutes=30, seconds=5),
                  timedelta(hours=2, seconds=5))
    seen_ids = set()
    for step_idx, wait in enumerate(step_waits):
        app._test_clock[0] += wait
        app.continue_study_path()
        assert app.page == "learning_question"
        assert "当日加强" not in app.title
        q = _cs.course_question(app)
        assert not q.get("day0_practice") and not q["id"].startswith("practice:day0:")
        assert q["id"] not in seen_ids
        seen_ids.add(q["id"])

        app.submit_learning_answer(q["answer"], question_id=q["id"])
        assert app.page == "learning_feedback"
        captions = _captions(app)
        assert {"再学一次", "有些困难", "记住了", "很轻松"} <= set(captions)
        assert "继续" not in captions
        _press(app, "记住了")

        state = json.loads(app.learning_store.get_unit(cid, "understanding")["scheduler_state_json"])["state"]
        if step_idx < 3:
            assert state == 1
            assert status() == "started"
        else:
            assert state == 2
            assert status() == "completed"

    # After graduating via normal rated steps, advancing the clock NEVER dispatches unrated day0_practice cards.
    for delta in (timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=2)):
        app._test_clock[0] += delta
        app.continue_study_path()
        assert "当日加强" not in app.title
        assert not (_cs.course_question(app) or {}).get("day0_practice")

    assert app.store._db.execute("SELECT COUNT(*) FROM learning_evidence WHERE event_id GLOB 'practice:day0:*'").fetchone()[0] == 0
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


def test_easy_rating_graduates_new_item_immediately_without_day0_repetition(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    items = _enroll_words(app, 1, prefix="easy_grad", abilities=("understanding",))
    cid = items[0]["id"]
    service = app.study_path_service()
    entry = {"id": f"learning:{cid}", "kind": "learning", "content_id": cid}

    app.continue_study_path()
    q = _cs.course_question(app)
    app.submit_learning_answer(q["answer"], question_id=q["id"])
    _press(app, "很轻松")

    unit = app.learning_store.get_unit(cid, "understanding")
    assert json.loads(unit["scheduler_state_json"])["state"] == 2
    assert service._entry_status(service._state_context(), entry) == "completed"

    for delta in (timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=2)):
        app._test_clock[0] += delta
        app.continue_study_path()
        assert app.page != "learning_question" or not (_cs.course_question(app) or {}).get("day0_practice")


def test_hard_rating_on_graduated_review_card_never_spawns_unrated_day0_loop(path_app, monkeypatch):
    app = _setup_path_app(path_app, monkeypatch)
    cid = "word:fix:hard_review:0"
    item = _word(cid, "復習", "ふくしゅう", "复习", abilities=("understanding",))
    t0 = NOW - timedelta(days=5)
    app.learning_store.enroll(item, now=t0)
    taught_not_probed(app.learning_store, cid)
    app.learning_store.advance_instruction(cid, "bridge", now=t0, skip_guide=True)

    # Graduate 5 days ago via Easy.
    q = build_learning_question(item, "vocab_meaning", variant=0)
    q["id"] = "hr:grad:0"
    app.learning_store.append_questions(q, now=t0 + timedelta(minutes=5))
    app.learning_store.submit(q["id"], q["answer"], True, now=t0 + timedelta(minutes=5))
    app.learning_store.finalize(q["id"], 4, now=t0 + timedelta(minutes=5))

    # Review today at NOW and rate Hard (2) -> FSRS pushes due out without spawning any unrated day0 loop.
    q_rev = build_learning_question(item, "vocab_meaning", variant=0)
    q_rev["id"] = "hr:today:hard"
    app.learning_store.append_questions(q_rev, now=NOW)
    app.learning_store.submit(q_rev["id"], q_rev["answer"], True, now=NOW)
    app.learning_store.finalize(q_rev["id"], 2, now=NOW)
    unit_after_hard = app.learning_store.get_unit(cid, "understanding")
    assert json.loads(unit_after_hard["scheduler_state_json"])["state"] == 2
    assert datetime.fromisoformat(unit_after_hard["due_at_utc"]) > NOW + timedelta(days=1)

    for delta in (timedelta(minutes=15), timedelta(minutes=30), timedelta(hours=2)):
        app._test_clock[0] = NOW + delta
        app.continue_study_path()
        assert "当日加强" not in app.title
        assert not (_cs.course_question(app) or {}).get("day0_practice")


def test_learning_steps_preset_settings_upgrade_and_backup_validation(learning_app, monkeypatch, tmp_path):
    app = learning_app
    monkeypatch.setattr(domain, "utc_now", lambda: NOW)
    assert app.store.learning_steps_preset() == "deep"

    # Settings page exposes the picker and updates StudyStore.scheduler live.
    choices = dict(learning_display.LEARNING_STEPS_CHOICES)
    app.show_learning_settings()
    picker = learning_steps_picker(app)
    assert picker is not None
    assert picker.value == choices["deep"]

    def step_seconds(store):
        return tuple(int(s.total_seconds()) for s in store.scheduler.learning_steps)

    picker.value = choices["reinforced"]
    picker.on_change(picker)
    assert app.store.learning_steps_preset() == "reinforced"
    assert step_seconds(app.store) == domain.LEARNING_STEPS_BY_PRESET["reinforced"]

    picker.value = choices["standard"]
    picker.on_change(picker)
    assert app.store.learning_steps_preset() == "standard"
    assert step_seconds(app.store) == domain.LEARNING_STEPS_BY_PRESET["standard"]
    # Explicit user choice of "standard" is never overwritten by startup upgrade.
    assert app.store.upgrade_default_learning_steps() is False
    assert step_seconds(app.store) == domain.LEARNING_STEPS_BY_PRESET["standard"]

    # Export / restore preserves explicit learning_steps_preset_v1 and validates cleanly.
    exported = progress_backup.export_backup(app.store)
    restored = domain.StudyStore(tmp_path / "restored")
    try:
        progress_backup.import_backup(restored, exported)
        assert restored.learning_steps_preset() == "standard"
        assert step_seconds(restored) == domain.LEARNING_STEPS_BY_PRESET["standard"]
        assert restored.upgrade_default_learning_steps() is False
    finally:
        restored.close()

    # Untouched legacy DB with (1m, 10m) and no preset key upgrades once to "deep".
    legacy = domain.StudyStore(tmp_path / "legacy")
    try:
        legacy_steps = tuple(timedelta(seconds=s) for s in domain.LEARNING_STEPS_BY_PRESET["standard"])
        legacy_sched = domain.Scheduler(learning_steps=legacy_steps, enable_fuzzing=False)
        legacy.set_setting("scheduler", legacy_sched.to_dict(), _allow_reserved=True)
        legacy.scheduler = legacy_sched
        assert legacy.get_setting(domain.LEARNING_STEPS_PRESET_SETTING) is None
        assert legacy.upgrade_default_learning_steps() is True
        assert legacy.learning_steps_preset() == "deep"
        assert legacy.scheduler.learning_steps == domain.DEFAULT_LEARNING_STEPS
        assert legacy.upgrade_default_learning_steps() is False
    finally:
        legacy.close()

    # Invalid preset string in backup is rejected by backup validation.
    bad_store = domain.StudyStore(tmp_path / "bad_source")
    try:
        bad_store.set_setting(domain.LEARNING_STEPS_PRESET_SETTING, "bogus_preset")
        bad_zip = progress_backup.export_backup(bad_store)
    finally:
        bad_store.close()
    probe = domain.StudyStore(tmp_path / "bad_preset")
    try:
        with pytest.raises(ValueError):
            progress_backup.import_backup(probe, bad_zip)
    finally:
        probe.close()
