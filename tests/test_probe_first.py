"""Probe mechanisms retired (0.36.76): new knowledge points enter introduction directly and consolidate via
normal questions, with zero probe-first, zero free-retrieval probe jump-queue, zero kana reading-rule
auxiliary probes, and smooth upgrade compatibility for pre-existing databases and backups.

Synthetic lessons and temporary stores only.
"""
from datetime import datetime, timedelta, timezone
import json

import pytest
from record_test_support import decode_current, encode_current

from support.learning_fixtures import learning_app, click
from support.app_fixtures import question_app, setup_app  # noqa: F401 (fixtures used by learning_app)
from support.fake_ui import text_of
from kanamemory import (
    ability_teaching,
    kana_context_words,
    kana_routing,
    kana_rule_evidence,
    learning_probe,
    practice_round,
    probe_rules,
)
from kanamemory.arrangement.model import FirstRatings, RawEvent, Unit
from kanamemory.arrangement.rules.clock import attribute
from kanamemory.domain import Question, StudyStore
from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION
from kanamemory.learning_store import LearningStore, _ability_due, validate_backup_rows
from kanamemory.learning_ui import LEARNING_PREFS
from kanamemory.practice_archive import archive_previous_rounds
from support import course_support as _cs

CID = "word:synthetic:probe"
GID = "grammar:synthetic:probe"
PID = "pronunciation:synthetic:probe"
KINDS = [
    "vocab_meaning", "vocab_reading_choice", "vocab_reading", "vocab_usage",
    "grammar_meaning", "grammar_cloze", "pronunciation_rule", "pronunciation_application",
]
NOW = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
KANA_IDS = ("kana-3042", "kana-3044", "kana-3046")


def choice(prompt, answer, other, **extra):
    return {"prompt": prompt, "answer": answer, "choices": [answer, other], "feedback": "词一的说明",
            "input_mode": "choice", "safe": True, **extra}


def typed(prompt, answer, **extra):
    return {"prompt": prompt, "answer": answer, "input_mode": "text", "feedback": "词一的说明", "strict": True, **extra}


def word(cid=CID, *, reading_strict=True, use=True):
    templates = {"vocab_meaning": [choice("語一", "词一", "别的词")],
                 "vocab_reading_choice": [choice("語一", "ごいち", "ごに", task="読み方")],
                 "vocab_reading": [typed("語一", "ごいち", strict=reading_strict)]}
    if use:
        templates["vocab_usage"] = [typed("（词一）＿＿です。", "ごいち", task="按中文意思填词")]
    return {"id": cid, "content_id": cid, "family": "word", "title": "語一", "reading": "ごいち",
            "meaning": "词一", "revision": "1", "abilities": ["understanding", "reading", "use"], "source_ids": ["test"],
            "instruction": {"summary": "词一", "rule": "名词。", "steps": [], "example": "語一です。",
                            "translation": "是词一。", "prerequisite": "", "contrast": ""},
            "question_templates": templates}


def grammar(cid=GID, *, domain="grammar"):
    templates = (
        {
            "pronunciation_rule": [choice("本です。", "是书", "不是书", text_roles={"prompt": "study", "answer": "ui"})],
            "pronunciation_application": [choice("本（　）。", "です", "ます", text_roles={"prompt": "study", "answer": "study"})],
        }
        if domain == "pronunciation"
        else {
            "grammar_meaning": [choice("本です。", "是书", "不是书")],
            "grammar_cloze": [choice("本（　）。", "です", "ます")],
        }
    )
    return {"id": cid, "content_id": cid, "family": "grammar", "domain": domain, "title": "～です", "revision": "1",
            "abilities": ["understanding", "application"], "source_ids": ["test"],
            "instruction": {"summary": "判断", "rule": "名词＋です。", "steps": [], "example": "本です。",
                            "translation": "是书。", "prerequisite": "", "contrast": ""},
            "question_templates": templates}


def start(app, *items, kinds=KINDS):
    app.store.set_setting(LEARNING_PREFS, {"enabled": list(kinds), SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    app.learning_store.enroll(list(items) or [word()])
    app.continue_learning()


def later(app, minutes=11):
    app._test_clock[0] += timedelta(minutes=minutes)


def profile(app, cid=CID, ability="understanding"):
    item = app.learning_store.instruction_item(cid, app.learning_store.ability_instruction_scope(cid, ability))
    return item["checkpoint"].get("initial_familiarity"), item["stage"]


def restart(app):
    archive_previous_rounds(app.store, now=app._test_clock[0])
    practice_round.reset(app.store)
    practice_round.enable(app.store)


def _seed_legacy_open_probe(learning, cid, *, first_ability="understanding", split_siblings=True,
                            explanation_shown=False, now=NOW):
    """Simulate a pre-0.36.76 DB with an open probe_v1 scope (optionally split into sibling scopes)."""
    with learning._db:
        learning._transaction()
        row = learning.instruction_row(cid, None)
        if split_siblings:
            ability_teaching.separate_untouched(learning._db, row, first_ability=first_ability)
            row = learning.instruction_row(cid, None)
        cp = json.loads(row["checkpoint_json"])
        cp["initial_familiarity"] = probe_rules.probe_profile(first_ability, now)
        if explanation_shown:
            cp["instruction_exposed_at_utc"] = now.isoformat()
        ability_teaching.update(learning._db, row, stage="check",
                                checkpoint_json=json.dumps(cp, ensure_ascii=False))
        ability_teaching.ready_units(learning._db, learning.instruction_row(cid, None))


# ------------------------------------------------------------------ Pure rules (compat helpers)

def test_pure_order_kinds_and_qualification():
    assert probe_rules.order("word") == ("understanding", "reading", "use")
    assert probe_rules.order("grammar") == probe_rules.order("pronunciation") == ("understanding", "application")
    assert not probe_rules.probed("word", "listening")
    assert probe_rules.track("grammar", "pronunciation") == "pronunciation"
    meaning = {"kind": "vocab_meaning", "ability": "understanding", "input_mode": "choice", "guided": False}
    assert probe_rules.qualifies(meaning, "word", "understanding", kana_answer=False)
    assert not probe_rules.qualifies({**meaning, "guided": True}, "word", "understanding", kana_answer=False)
    assert not probe_rules.qualifies(meaning, "word", "understanding", kana_answer=False, candidate={"relaxed": 1})
    reading = {"kind": "vocab_reading", "ability": "reading", "input_mode": "text", "strict": True}
    assert probe_rules.qualifies(reading, "word", "reading", kana_answer=True)
    assert not probe_rules.qualifies({**reading, "strict": False}, "word", "reading", kana_answer=True)
    assert not probe_rules.qualifies(reading, "word", "reading", kana_answer=False)
    usage_choice = {"kind": "vocab_usage", "ability": "use", "input_mode": "choice"}
    assert not probe_rules.qualifies(usage_choice, "word", "use", kana_answer=True)
    assert probe_rules.accepts_kana({"answer": "語一", "accepted_answers": ["ごいち"]})


def test_pure_spacing_and_profiles():
    assert probe_rules.spacing_ready(None, 0, NOW)
    assert not probe_rules.spacing_ready(NOW, 2, NOW + timedelta(minutes=9))
    assert probe_rules.spacing_ready(NOW, 3, NOW + timedelta(seconds=1))
    assert probe_rules.spacing_ready(NOW, 0, NOW + timedelta(minutes=10))
    assert probe_rules.probe_profile("reading", NOW) == {
        "version": 1, "evidence": "probe_v1", "levels": {"reading": "familiar"}, "route": "diagnostic",
        "selected_at_utc": NOW.isoformat(), "diagnostic_state": "active"}
    assert probe_rules.explanation_shown([{"instruction_exposed_at_utc": NOW.isoformat()}])
    assert not probe_rules.probing([{"initial_familiarity": {"diagnostic_state": "needs_teaching"}}])
    view = probe_rules.bare_view({"prompt": "語一", "support": {"segments": [{"reading": "ごいち"}]},
                                  "optional_audio_text": "語一"})
    assert view["support"]["segments"] == [] and view["optional_audio_text"] == ""


def test_pure_reduced_result_needs_both_conditions():
    assert probe_rules.reduced_result(lesson_probing=True, next_probe_available=True)
    assert not probe_rules.reduced_result(lesson_probing=False, next_probe_available=True)
    assert not probe_rules.reduced_result(lesson_probing=True, next_probe_available=False)


# ------------------------------------------------------------------ Mechanism 1 retired: direct intro -> normal practice

@pytest.mark.parametrize("lesson_factory,cid", [
    (lambda: word(), CID),
    (lambda: grammar(GID, domain="grammar"), GID),
    (lambda: grammar(PID, domain="pronunciation"), PID),
])
def test_new_knowledge_point_opens_intro_directly_and_consolidates_without_probe(learning_app, lesson_factory, cid):
    app = learning_app
    start(app, lesson_factory())
    assert app.page == "learning_intro"
    assert app.learning_store.intro_batch() is None
    saved, stage = profile(app, cid)
    assert stage == "intro"
    assert (saved["evidence"], saved["route"], saved["diagnostic_state"]) == ("probe_v1", "full", "not_requested")
    assert not learning_probe.LessonView(app.learning_store, cid).probing

    # Continuing from intro enters bridge directly (no guide, no probe).
    click(app, "开始练习")
    assert app.page != "learning_guide"
    assert app.learning_store.instruction_item(cid)["stage"] == "bridge"

    later(app)
    app.continue_learning()
    assert app.page == "learning_question"
    head = app.learning_store.current(KINDS)
    assert head["type"] == "question" and not head.get("probe")
    q = _cs.course_question(app)
    assert not app.learning_store.probe_result_reduced(q["id"], enabled_kinds=KINDS)
    captions = [c.text for c in _cs.controls(app) if getattr(c, "text", None)]
    assert "还不会" not in captions
    assert {"再看讲解", "问 AI", "显示答案"} <= set(captions)

    # Full feedback page on right answer (never reduced probe result).
    if q.get("input_mode", "choice") == "choice":
        click(app, q["answer"])
    else:
        app._learning_input.value = q["answer"]
        click(app, "提交")
    assert app.page == "learning_feedback"
    body = text_of(app.body)
    assert "还有待测项，暂不展开讲解。" not in body
    assert "详细" in [c.text for c in _cs.controls(app) if getattr(c, "text", None)]
    click(app, "记住了")
    validate_backup_rows(app.learning_store._db)


def test_later_unlocked_ability_on_taught_lesson_opens_directly_into_normal_consolidation(learning_app):
    app = learning_app
    app.store.set_setting(LEARNING_PREFS, {"enabled": list(KINDS), SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    app.learning_store.enroll([word()], selected_abilities={CID: ["understanding", "reading"]}, now=app._test_clock[0])
    app.continue_learning()
    assert app.page == "learning_intro"
    click(app, "开始练习")
    assert app.learning_store.instruction_item(CID)["checkpoint"].get("instruction_exposed_at_utc")

    # Unlock a new ability later on an already-taught lesson -> no intro repeat, no probe.
    app.learning_store.enroll([word()], selected_abilities={CID: ["use"]}, now=app._test_clock[0])
    scope = app.learning_store.ability_instruction_scope(CID, "use")
    added = app.learning_store.instruction_item(CID, scope)
    opened = app.learning_store.open_new_scope(
        CID,
        instruction_scope=scope,
        expected_introduction_id=added["introduction_id"],
        enabled_kinds=KINDS,
        now=app._test_clock[0],
    )
    assert opened["route"] == "check"
    after = app.learning_store.instruction_item(CID, scope)
    assert after["stage"] == "bridge"
    assert after["checkpoint"]["initial_familiarity"]["route"] == "full"
    validate_backup_rows(app.learning_store._db)


# ------------------------------------------------------------------ Bridge spacing (kept for direct teaching)

def _taught(learning, at):
    learning.advance_instruction(CID, "intro_done", now=at)
    learning.advance_instruction(CID, "guide_correct", now=at)
    row = learning.instruction_row(CID)
    assert row["stage"] == "bridge"
    return row


def _kana_answers(store, count, at):
    for index in range(count):
        store.record_review(KANA_IDS[index], "kana_choice", "hiragana", 3, outcome="correct",
                            now=at + timedelta(seconds=index + 1))


@pytest.fixture
def stores(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        learning = LearningStore(store)
        learning.enroll(word(), now=NOW)
        yield store, learning


def test_a_lesson_taught_directly_waits_for_three_others_or_ten_minutes(stores):
    store, learning = stores
    item = learning.instruction_item(CID)
    opened = learning.open_new_scope(CID, expected_introduction_id=item["introduction_id"],
                                     enabled_kinds=KINDS, now=NOW)
    assert opened["route"] == "teach"
    row = _taught(learning, NOW)
    assert row["retrieval_at_utc"] == (NOW + timedelta(minutes=10)).isoformat()
    _kana_answers(store, 1, NOW)
    assert not learning.retrieval_ready(row, NOW + timedelta(seconds=61))
    assert not learning.retrieval_ready(row, NOW + timedelta(minutes=9, seconds=59))
    _kana_answers(store, 3, NOW + timedelta(seconds=5))
    assert learning.retrieval_ready(row, NOW + timedelta(seconds=61))


def test_a_lesson_taught_directly_is_ready_after_ten_minutes_alone(stores):
    store, learning = stores
    item = learning.instruction_item(CID)
    learning.open_new_scope(CID, expected_introduction_id=item["introduction_id"],
                            enabled_kinds=KINDS, now=NOW)
    row = _taught(learning, NOW)
    assert not learning.retrieval_ready(row, NOW + timedelta(minutes=9, seconds=59))
    assert learning.retrieval_ready(row, NOW + timedelta(minutes=10))


def test_an_earlier_release_record_keeps_the_earlier_spacing(stores):
    store, learning = stores
    item = learning.instruction_item(CID)
    learning.set_initial_familiarity(CID, {"understanding": "new", "reading": "new", "use": "new"},
                                     expected_introduction_id=item["introduction_id"], now=NOW)
    row = _taught(learning, NOW)
    assert row["retrieval_at_utc"] == (NOW + timedelta(seconds=60)).isoformat()
    assert not learning.retrieval_ready(row, NOW + timedelta(seconds=59))
    assert learning.retrieval_ready(row, NOW + timedelta(seconds=60))
    learning.enroll(grammar(), now=NOW)
    other = learning.get_unit(GID, "understanding")
    with learning._db:
        learning._db.execute("INSERT INTO learning_question (question_id,unit_id,kind,snapshot_json,status,draft_json,"
                             "created_at_utc,exposure_group) VALUES (?,?,?,?,?,?,?,?)",
                             ("q-other", other["unit_id"], "grammar_meaning", "{}", "completed", "{}",
                              NOW.isoformat(), "g-other"))
        learning._db.execute("INSERT INTO learning_event (event_id,question_id,unit_id,occurred_at_utc,rating,role,"
                             "outcome,assisted,result_json) VALUES (?,?,?,?,?,?,?,?,?)",
                             ("e-other", "q-other", other["unit_id"], (NOW + timedelta(seconds=5)).isoformat(), 3,
                              "primary", "correct", 0, "{}"))
    assert learning.retrieval_ready(row, NOW + timedelta(seconds=10))


# ------------------------------------------------------------------ Upgrade recovery for mid-flight open probes

def test_legacy_recovery_observes_only_ratings_in_the_original_scope(learning_app, monkeypatch):
    app = learning_app
    learning = app.learning_store
    learning.enroll([word()], now=app._test_clock[0])
    _seed_legacy_open_probe(learning, CID, split_siblings=True, now=app._test_clock[0])
    db = learning._db
    with db:
        db.execute("UPDATE learning_unit SET review_count=1 WHERE content_id=? AND ability='understanding'", (CID,))
    with monkeypatch.context() as patch:
        def unexpected_write():
            raise AssertionError("Already rated scope should require no write transaction")
        patch.setattr(learning, "_transaction", unexpected_write)
        assert learning.recover_open_probes() == 0
    with db:
        db.execute("UPDATE learning_unit SET review_count=(ability<>'understanding') WHERE content_id=?", (CID,))
    assert learning.recover_open_probes(now=app._test_clock[0]) == 1
    assert learning.instruction_item(CID, None)["stage"] == "intro"


def test_upgrade_recovers_untaught_open_probe_to_intro_and_unblocks_siblings(learning_app):
    """Upgrading from 0.36.75 while a word had an untaught open probe (and separated reading/use scopes):
    - archive_previous_rounds + recover_open_probes reverts the open probe to stage='intro', plain_profile,
      instruction_ready=0;
    - sibling scopes stay held until intro is shown, so the user sees the intro page first;
    - after '开始练习', both original and sibling scopes consolidate as normal questions."""
    app = learning_app
    app.store.set_setting(LEARNING_PREFS, {"enabled": KINDS, SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    app.learning_store.enroll([word()], now=app._test_clock[0])
    _seed_legacy_open_probe(app.learning_store, CID, first_ability="understanding", split_siblings=True,
                            explanation_shown=False, now=app._test_clock[0])

    # Simulate app upgrade restart (archive_previous_rounds triggers recover_open_probes).
    restart(app)
    orig = app.learning_store.instruction_item(CID, None)
    assert orig["stage"] == "intro"
    assert orig["checkpoint"]["initial_familiarity"]["route"] == "full"
    assert orig["checkpoint"]["initial_familiarity"]["diagnostic_state"] == "not_requested"
    assert app.learning_store.get_unit(CID, "understanding")["instruction_ready"] == 0
    validate_backup_rows(app.learning_store._db)

    # Sibling 'reading' is held while original scope hasn't shown intro yet.
    reading_row = app.learning_store.ability_instruction_row(CID, "reading")
    gate = learning_probe.GateReader(app.learning_store, app._test_clock[0])
    assert gate.unit(CID, "reading", reading_row) == "hold"

    # Continue enters introduction page for the lesson (not a probe!).
    app.continue_learning()
    assert app.page == "learning_intro"
    click(app, "开始练习")
    assert app.learning_store.instruction_item(CID, None)["stage"] == "bridge"
    assert app.learning_store.get_unit(CID, "understanding")["instruction_ready"] == 1

    # Now explanation_shown is True -> sibling 'reading' is unblocked and auto-opened into bridge (no repeat intro).
    reading_after = app.learning_store.instruction_item(CID, "reading")
    assert reading_after["stage"] == "bridge"
    assert reading_after["checkpoint"]["initial_familiarity"]["route"] == "full"
    validate_backup_rows(app.learning_store._db)


def test_upgrade_recovers_already_taught_open_probe_to_normal_consolidation(learning_app):
    """If an existing DB has an open diagnostic scope on a lesson whose explanation was already shown,
    recovery converts it to normal consolidation (stage='check', plain_profile, probe=False)."""
    app = learning_app
    app.store.set_setting(LEARNING_PREFS, {"enabled": KINDS, SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    app.learning_store.enroll([word()], now=app._test_clock[0])
    _seed_legacy_open_probe(app.learning_store, CID, first_ability="understanding", split_siblings=False,
                            explanation_shown=True, now=app._test_clock[0])

    restart(app)
    orig = app.learning_store.instruction_item(CID, None)
    assert orig["stage"] == "check"
    assert orig["checkpoint"]["initial_familiarity"]["route"] == "full"
    assert app.learning_store.get_unit(CID, "understanding")["instruction_ready"] == 1
    app.continue_learning()
    assert app.page == "learning_question"
    head = app.learning_store.current(KINDS)
    assert not head.get("probe")
    validate_backup_rows(app.learning_store._db)


def test_upgrade_after_prior_passed_probe_shows_intro_once_for_remaining_ability(learning_app):
    """If ability 1 already passed a probe before upgrade (review_count=1, stage='done', not explanation_shown)
    and sibling ability 2 ('reading') & 3 ('use') are untouched, opening 'reading' shows intro once and 'use'
    then goes directly to bridge without repeating intro."""
    app = learning_app
    app.store.set_setting(LEARNING_PREFS, {"enabled": KINDS, SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION})
    app.learning_store.enroll([word()], now=app._test_clock[0])
    _seed_legacy_open_probe(app.learning_store, CID, first_ability="understanding", split_siblings=True,
                            explanation_shown=False, now=app._test_clock[0])
    # Mark understanding as already formally rated (passed probe before upgrade).
    with app.learning_store._db:
        app.learning_store._db.execute(
            "UPDATE learning_content SET stage='done' WHERE content_id=?", (CID,))
        app.learning_store._db.execute(
            "UPDATE learning_unit SET review_count=1 WHERE content_id=? AND ability='understanding'", (CID,))
    reading_row = app.learning_store.ability_instruction_row(CID, "reading")
    opened_r = app.learning_store.open_new_scope(
        CID, instruction_scope="reading",
        expected_introduction_id=reading_row["introduction_id"],
        enabled_kinds=KINDS, now=app._test_clock[0],
    )
    assert opened_r["route"] == "teach"
    app.learning_store.mark_instruction_exposed(CID, instruction_scope="reading", now=app._test_clock[0])
    use_row = app.learning_store.ability_instruction_row(CID, "use")
    opened_u = app.learning_store.open_new_scope(
        CID, instruction_scope="use",
        expected_introduction_id=use_row["introduction_id"],
        enabled_kinds=KINDS, now=app._test_clock[0],
    )
    assert opened_u["route"] == "check"


# ------------------------------------------------------------------ Mechanism 2 & 3 retired + legacy compatibility

def test_course_and_kana_probe_due_at_utc_ignored_and_legacy_floors_cleared(stores):
    store, learning = stores
    later_due = (NOW + timedelta(days=14)).isoformat()
    earlier_probe = (NOW + timedelta(days=1)).isoformat()
    unit = {"unit_id": learning.get_unit(CID, "reading")["unit_id"], "content_id": CID, "ability": "reading",
            "due_at_utc": later_due, "probe_due_at_utc": earlier_probe}
    text_q = {"id": "q1", "target_id": CID, "ability": "reading", "kind": "vocab_reading", "input_mode": "text"}
    assert _ability_due(unit, text_q) == later_due
    # Legacy pending question whose not_before_utc equalled an old probe_due_at_utc no longer blocks independence_wait.
    assert learning.independence_wait(unit, text_q, earlier_probe, now=NOW) is None
    # Kana routing probe_due always returns None and never overrides due_at_utc.
    assert kana_routing.probe_due({"ability": "reading", "probe_due_at_utc": earlier_probe}) is None
    projected = kana_routing.projected_card(
        {"unit_id": "u", "ability": "reading", "carrier_skill": "kana_choice", "probe_due_at_utc": earlier_probe},
        {"card_id": "c", "due_at_utc": later_due, "scheduler_state_json": json.dumps({"state": 2})},
        "kana_romaji",
    )
    assert projected["due_at_utc"] == later_due and "probe_due_at_utc" not in projected


def test_kana_rule_probes_disabled_and_leftover_probe_word_parked(tmp_path):
    with StudyStore(tmp_path / "kana_rule_off", time_zone="UTC") as store:
        # Failing a multi-char kana never creates kana_rule_probes_v1 or kana_rule_application evidence.
        q = Question("kana-kya", "kana_choice", "hiragana", "きゃ", "kya",
                     options=["kya", "sha"], metadata={"kana_symbol": "きゃ"})
        sid = store.start_session([q], now=NOW)
        store.record_review("kana-kya", "kana_choice", "hiragana", 1, outcome="incorrect",
                            session_id=sid, question_index=0, answered_text="sha", now=NOW)
        assert store.get_setting(kana_rule_evidence.SETTING) is None
        assert store._db.execute(
            "SELECT COUNT(*) FROM learning_evidence WHERE kind=?", (kana_rule_evidence.KIND,)
        ).fetchone()[0] == 0
        assert kana_rule_evidence.next_rule_probe(store, [], enabled_kinds=["kana_choice"], now=NOW) is None
        assert kana_context_words.ensure_kana_rule_probe(None, store, ["kana_choice"], now=NOW) == {
            "added": 0, "session_id": None}

        # Leftover non-periodic rule-probe word from a prior release is parked/inactive and has no jump priority.
        leftover = Question("word:test", "word_meaning_kana", "hiragana", "prompt", "きゃく",
                            metadata={"kana_context_v1": {"version": 1, "review_count": 3, "periodic": False},
                                      "kana_rule_probe_v1": {"rule_id": "pronunciation:small_kana",
                                                             "probe_id": "rule-probe:old",
                                                             "context_id": "きゃ"}})
        assert kana_context_words.context_active(leftover, store) is False
        assert kana_context_words.context_priority(leftover, store) is None
        # Normal periodic context word stays active and prioritized.
        periodic = Question("word:ok", "word_meaning_kana", "hiragana", "prompt", "ねこ",
                            metadata={"kana_context_v1": {"version": 1, "review_count": 6, "periodic": True}})
        assert kana_context_words.context_active(periodic, store) is True
        assert kana_context_words.context_priority(periodic, store) == (2.5, 0)


# ------------------------------------------------------------------ Historical backup compatibility

def test_backup_round_trip_keeps_historical_probe_and_declined_profiles(stores, tmp_path):
    store, learning = stores
    _seed_legacy_open_probe(learning, CID, first_ability="understanding", split_siblings=True,
                            explanation_shown=False, now=NOW)
    with learning._db:
        learning._db.execute(
            "INSERT INTO learning_question (question_id,unit_id,kind,snapshot_json,status,draft_json,created_at_utc,exposure_group) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("legacy:probe:0", learning.get_unit(CID, "understanding")["unit_id"], "vocab_meaning",
             json.dumps({"id": "legacy:probe:0", "target_id": CID, "ability": "understanding",
                         "kind": "vocab_meaning", "input_mode": "choice", "prompt": "語一",
                         "answer": "词一", "choices": ["词一", "别的词"], "revision": "1"}, ensure_ascii=False),
             "pending", "{}", NOW.isoformat(), CID),
        )
    learning.decline_probe("legacy:probe:0", now=NOW)
    saved = learning.instruction_item(CID)["checkpoint"]["initial_familiarity"]
    assert saved["probe_declined"] is True and saved["evidence"] == "probe_v1"
    backup = store.export_backup()
    with StudyStore(tmp_path / "restored", time_zone="UTC") as restored:
        restored.import_backup(backup)
        assert LearningStore(restored).instruction_item(CID)["checkpoint"]["initial_familiarity"] == saved


@pytest.mark.parametrize("change", ["declined_without_teaching", "declined_false", "unknown_evidence"])
def test_invalid_probe_profiles_are_rejected(stores, change):
    store, learning = stores
    item = learning.instruction_item(CID)
    learning.open_new_scope(CID, expected_introduction_id=item["introduction_id"], enabled_kinds=KINDS, now=NOW)
    payload = decode_current(store.export_backup())
    row = payload["tables"]["learning_content"][0]
    checkpoint = json.loads(row["checkpoint_json"])
    profile_value = checkpoint["initial_familiarity"]
    if change == "declined_without_teaching":
        profile_value["probe_declined"] = True
    elif change == "declined_false":
        profile_value.update(probe_declined=False, diagnostic_state="needs_teaching", route="full",
                             diagnostic_ability="understanding", diagnostic_failed_at_utc=NOW.isoformat())
    else:
        profile_value["evidence"] = "probe_v2"
    row["checkpoint_json"] = json.dumps(checkpoint)
    with pytest.raises(ValueError):
        store.import_backup(encode_current(payload))


def test_old_self_report_records_stay_valid_and_open_diagnostic_recovers(stores, tmp_path):
    store, learning = stores
    item = learning.instruction_item(CID)
    learning.set_initial_familiarity(CID, {"understanding": "new", "reading": "familiar", "use": "familiar"},
                                     expected_introduction_id=item["introduction_id"], now=NOW)
    validate_backup_rows(learning._db)
    with StudyStore(tmp_path / "restored", time_zone="UTC") as restored:
        restored.import_backup(store.export_backup())
        assert LearningStore(restored).instruction_item(CID)["checkpoint"]["initial_familiarity"]["evidence"] == "self_report"
    # A legacy open self_report diagnostic recovers smoothly to intro with plain_profile.
    learning.enroll(grammar(), now=NOW)
    g_item = learning.instruction_item(GID)
    learning.set_initial_familiarity(GID, {"understanding": "familiar", "application": "familiar"},
                                     expected_introduction_id=g_item["introduction_id"], now=NOW)
    assert learning.recover_open_probes(now=NOW) == 1
    recovered = learning.instruction_item(GID)
    assert recovered["stage"] == "intro"
    assert recovered["checkpoint"]["initial_familiarity"]["route"] == "full"
    assert recovered["checkpoint"]["initial_familiarity"]["diagnostic_state"] == "not_requested"
    validate_backup_rows(learning._db)


def test_new_content_attribution_covers_probe_failure_teaching_and_first_rating():
    """Design 12 section 3 (kept): everything up to the item's first formal rating is new content."""
    first = FirstRatings(NOW + timedelta(minutes=30), "d")
    events_ = [RawEvent(NOW, "d", "course", "u1"), RawEvent(NOW + timedelta(minutes=5), "d", "course", "u1", teaching_mark=True),
               RawEvent(NOW + timedelta(minutes=30), "d", "course", "u1", formal=True),
               RawEvent(NOW + timedelta(days=2), "d2", "course", "u1", formal=True),
               RawEvent(NOW + timedelta(days=15), "d15", "course", "u1", formal=True)]
    units = [event.unit for event in attribute(events_, {"u1": first})]
    assert units == [Unit.NEW, Unit.NEW, Unit.NEW, Unit.COURSE, Unit.COURSE]
