"""Regression tests for retired queued question detection and untouched probe/diagnostic replacement."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from kanamemory import content_caches, learning_questions as lq, learning_replacement, probe_rules
from kanamemory.learning_store import validate_backup_rows
from kanamemory.learning_ui import LEARNING_PREFS
from kanamemory.material_review import item_fingerprint
from support import course_support as _cs
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401

NOW = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
CID = "grammar:synthetic:retired_q"
WORD_CID = "word:synthetic:retired_probe"
KINDS = [
    "vocab_meaning",
    "vocab_reading_choice",
    "vocab_reading",
    "vocab_usage",
    "grammar_meaning",
    "grammar_reorder",
    "grammar_cloze",
]


def _choice(prompt, answer, other, **extra):
    return {
        "prompt": prompt,
        "answer": answer,
        "choices": [answer, other],
        "feedback": "说明文字",
        "input_mode": "choice",
        "safe": True,
        "strict": True,
        **extra,
    }


def _reorder(prompt, answer, tiles, **extra):
    return {
        "prompt": prompt,
        "answer": answer,
        "choices": list(tiles),
        "feedback": "语序说明",
        "input_mode": "reorder",
        "safe": True,
        "strict": True,
        **extra,
    }


def _typed(prompt, answer, **extra):
    return {
        "prompt": prompt,
        "answer": answer,
        "input_mode": "text",
        "feedback": "输入说明",
        "strict": True,
        **extra,
    }


def _grammar_item(revision="1", *, reorder_templates=None, meaning_templates=None):
    return {
        "id": CID,
        "content_id": CID,
        "family": "grammar",
        "title": "～から～まで",
        "revision": revision,
        "abilities": ["understanding", "application"],
        "source_ids": ["test"],
        "instruction": {
            "summary": "起点到终点",
            "rule": "名词から名词まで。",
            "steps": [],
            "example": "家から駅まで歩きます。",
            "translation": "从家走到车站。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "grammar_meaning": meaning_templates
            or [
                _choice("家から駅まで歩きます。", "从家走到车站", "去车站买东西"),
                _choice("九時から五時まで働きます。", "从九点工作到五点", "九点回家"),
            ],
            "grammar_reorder": reorder_templates
            or [
                _reorder("排成一句话。", "家から駅まで歩く。", ["家から", "駅まで", "歩く。"]),
                _reorder("排成一句话。", "家から学校まで走ります。", ["家から", "学校まで", "走ります。"]),
            ],
        },
    }


def _word_probe_item(revision="1", *, reading_templates=None, meaning_templates=None):
    return {
        "id": WORD_CID,
        "content_id": WORD_CID,
        "family": "word",
        "title": "読む",
        "reading": "よむ",
        "meaning": "读",
        "revision": revision,
        "abilities": ["understanding", "reading"],
        "source_ids": ["test"],
        "instruction": {
            "summary": "读",
            "rule": "五段他动词。",
            "steps": [],
            "example": "本を読みます。",
            "translation": "读书。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_meaning": meaning_templates
            or [
                _choice("友達は読みます。", "朋友读", "朋友吃"),
                _choice("本を読みます。", "读书", "买书"),
            ],
            "vocab_reading_choice": [
                _choice("読む", "よむ", "のむ", task="読み方"),
            ],
            "vocab_reading": reading_templates
            or [
                _typed("読む（旧）", "よむ"),
                _typed("読む（新）", "よむ"),
            ],
        },
    }


def _set_practice(monkeypatch, practice_data):
    monkeypatch.setattr(lq, "_PRACTICE", practice_data)
    content_caches.clear_all()


def test_retired_queued_question_matches_history_source_sha_across_fingerprints(monkeypatch):
    old_tpl = _choice("友達は読みます。", "朋友读", "朋友吃")
    new_tpl = _choice("本を読みます。", "读书", "买书")
    old_item = _grammar_item(revision="1", meaning_templates=[old_tpl])
    new_item = _grammar_item(revision="1-land52r02", meaning_templates=[new_tpl])
    old_fp = item_fingerprint(old_item)
    old_sha = lq.template_fingerprint(old_tpl)

    # Current item has NO retired variants under its own new fingerprint; only old_fp retired old_sha.
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                CID: {
                    old_fp: {"grammar_meaning": [old_sha]},
                }
            },
        },
    )
    queued = {
        "id": "q-old-hist",
        "target_id": CID,
        "kind": "grammar_meaning",
        "variant": 0,
        "revision": "1",
        "prompt": old_tpl["prompt"],
        "answer": old_tpl["answer"],
        "choices": list(old_tpl["choices"]),
        "practice_source": {
            "schema_version": 1,
            "item_fingerprint": old_fp,
            "template_sha256": old_sha,
        },
    }
    assert lq.retired_queued_question(new_item, queued) is True

    # Derived audio twin whose source grammar_meaning template was retired under old_fp is also retired.
    derived_queued = {
        **queued,
        "kind": "grammar_audio_meaning",
    }
    assert lq.retired_queued_question(new_item, derived_queued) is True

    # Active template with a different source_sha is not retired.
    active_queued = {
        **queued,
        "prompt": new_tpl["prompt"],
        "answer": new_tpl["answer"],
        "choices": list(new_tpl["choices"]),
        "practice_source": {
            "schema_version": 1,
            "item_fingerprint": item_fingerprint(new_item),
            "template_sha256": lq.template_fingerprint(new_tpl),
        },
    }
    assert lq.retired_queued_question(new_item, active_queued) is False


def test_retired_queued_question_without_source_sha_matches_across_revision_bumps(monkeypatch):
    retired_reorder = _reorder("排成一句话。", "家から駅まで歩く。", ["家から", "駅まで", "歩く。"])
    active_reorder = _reorder("排成一句话。", "家から学校まで走ります。", ["家から", "学校まで", "走ります。"])
    new_item = _grammar_item(revision="1-land52r02", reorder_templates=[retired_reorder, active_reorder])
    new_fp = item_fingerprint(new_item)
    retired_sha = lq.template_fingerprint(retired_reorder)

    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                CID: {
                    new_fp: {"grammar_reorder": [retired_sha]},
                }
            },
        },
    )

    # Early snapshot without practice_source, queued before revision bump ("1" != "1-land52r02"), shuffled tiles.
    stale_rev_snapshot = {
        "id": "q-early-reorder",
        "target_id": CID,
        "kind": "grammar_reorder",
        "variant": 0,
        "revision": "1",
        "prompt": retired_reorder["prompt"],
        "answer": retired_reorder["answer"],
        "choices": ["歩く。", "家から", "駅まで"],
    }
    assert lq.retired_queued_question(new_item, stale_rev_snapshot) is True

    # Different choices must NOT falsely match the retired template.
    different_choices = {
        **stale_rev_snapshot,
        "choices": ["家から", "駅まで", "歩きます。"],
    }
    assert lq.retired_queued_question(new_item, different_choices) is False

    # Active template with stale revision stays non-retired.
    active_snapshot = {
        "id": "q-active-reorder",
        "target_id": CID,
        "kind": "grammar_reorder",
        "variant": 1,
        "revision": "1",
        "prompt": active_reorder["prompt"],
        "answer": active_reorder["answer"],
        "choices": list(reversed(active_reorder["choices"])),
    }
    assert lq.retired_queued_question(new_item, active_snapshot) is False

    # If a non-retired duplicate slot exists with the exact same prompt+answer+choices, do NOT retire.
    dup_active_item = _grammar_item(
        revision="1-land52r02",
        reorder_templates=[retired_reorder, {**retired_reorder, "feedback": "新版说明"}],
    )
    dup_fp = item_fingerprint(dup_active_item)
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                CID: {
                    dup_fp: {"grammar_reorder": [retired_sha]},
                }
            },
        },
    )
    assert lq.retired_queued_question(dup_active_item, stale_rev_snapshot) is False


def test_retired_queued_question_without_source_sha_matches_history_when_removed_from_current(monkeypatch):
    old_reorder = _reorder("排成一句话。", "いいえ、違います。私は学生です。", ["いいえ、", "違います。", "私は", "学生です。"])
    new_reorder = _reorder("排成一句话。", "いいえ、違います。私は会社員です。", ["いいえ、", "違います。", "私は", "会社員です。"])
    old_item = _grammar_item(revision="1", reorder_templates=[old_reorder])
    new_item = _grammar_item(revision="1-land52r02", reorder_templates=[new_reorder])
    old_fp = item_fingerprint(old_item)
    old_sha = lq.template_fingerprint(old_reorder)

    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {
                CID: {
                    "item_fingerprint": item_fingerprint(new_item),
                    "item_revision": new_item["revision"],
                    "templates": {},
                    "history": {
                        old_fp: {
                            "item_fingerprint": old_fp,
                            "item_revision": "1",
                            "templates": {"grammar_reorder": [old_reorder]},
                        }
                    },
                }
            },
            "template_retirements": {
                CID: {
                    old_fp: {"grammar_reorder": [old_sha]},
                }
            },
        },
    )
    old_snapshot = {
        "id": "q-hist-nosha",
        "target_id": CID,
        "kind": "grammar_reorder",
        "variant": 0,
        "revision": "1",
        "prompt": old_reorder["prompt"],
        "answer": old_reorder["answer"],
        "choices": ["私は", "いいえ、", "学生です。", "違います。"],
    }
    assert lq.retired_queued_question(new_item, old_snapshot) is True


def test_untouched_open_probe_with_retired_template_is_exchanged_for_qualifying_probe(learning_app, monkeypatch):
    app = learning_app
    app.store.set_setting(
        LEARNING_PREFS,
        {"enabled": KINDS, lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION},
    )
    item = _word_probe_item()
    app.learning_store.enroll([item])
    app.continue_learning()
    assert app.page == "learning_question"
    old_q = _cs.course_question(app)
    assert old_q["kind"] == "vocab_meaning"
    assert old_q["prompt"] == "友達は読みます。"
    head_before = app.learning_store.current(KINDS)
    assert head_before["probe"] is True

    # Retire the queued probe's template after it was presented (untouched draft: no answer, no help).
    retired_tpl = item["question_templates"]["vocab_meaning"][0]
    fp = item_fingerprint(item)
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                WORD_CID: {
                    fp: {"vocab_meaning": [lq.template_fingerprint(retired_tpl)]},
                }
            },
        },
    )

    # 1) retired_pending_ids now includes the untouched open probe.
    assert old_q["id"] in app.learning_store.retired_pending_ids()

    # 2) Continuing silently replaces the retired probe with the qualifying active probe template.
    app.continue_learning()
    assert app.page == "learning_question"
    new_q = _cs.course_question(app)
    assert new_q["id"] != old_q["id"]
    assert new_q["id"].startswith("replacement:")
    assert new_q["replacement_of"] == old_q["id"]
    assert new_q["kind"] == "vocab_meaning"
    assert new_q["prompt"] == "本を読みます。"

    # 3) Replacement stays a valid open probe and passes full DB/receipt validation.
    head_after = app.learning_store.current(KINDS)
    assert head_after["probe"] is True
    assert head_after["question"]["id"] == new_q["id"]
    assert learning_replacement.question_receipt(app.store, old_q["id"]) is not None
    validate_backup_rows(app.learning_store._db)

    # 4) Declining the replaced probe still writes the failed diagnostic cleanly.
    app.learning_store.decline_probe(new_q["id"], now=NOW)
    scope = app.learning_store.ability_instruction_scope(WORD_CID, "understanding")
    saved_item = app.learning_store.instruction_item(WORD_CID, scope)
    assert saved_item["stage"] == "intro"
    assert saved_item["checkpoint"]["initial_familiarity"]["diagnostic_state"] == "needs_teaching"
    assert saved_item["checkpoint"]["initial_familiarity"]["probe_declined"] is True
    validate_backup_rows(app.learning_store._db)


def test_open_probe_replacement_keeps_probe_qualification_for_typed_reading_probe(learning_app, monkeypatch):
    """Replacing a retired typed reading probe must NOT downgrade to vocab_reading_choice."""
    app = learning_app
    app.store.set_setting(
        LEARNING_PREFS,
        {"enabled": KINDS, lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION},
    )
    item = _word_probe_item()
    app.learning_store.enroll([item])
    # Open reading probe directly via a reading-only probe profile.
    app.continue_learning()
    # Pass understanding probe so reading probe becomes active.
    q1 = _cs.course_question(app)
    now = app._test_clock[0]
    app.learning_store.submit(q1["id"], q1["answer"], True, outcome="correct", now=now)
    app.learning_store.finalize(q1["id"], 4, now=now)
    app._test_clock[0] += timedelta(minutes=11)
    app.continue_learning()
    old_reading = _cs.course_question(app)
    assert old_reading["ability"] == "reading"
    assert old_reading["kind"] == "vocab_reading"
    assert old_reading["prompt"] == "読む（旧）"

    # Retire the first typed reading template while vocab_reading_choice is also enabled.
    retired_tpl = item["question_templates"]["vocab_reading"][0]
    fp = item_fingerprint(item)
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                WORD_CID: {
                    fp: {"vocab_reading": [lq.template_fingerprint(retired_tpl)]},
                }
            },
        },
    )

    app.continue_learning()
    new_reading = _cs.course_question(app)
    assert new_reading["id"] != old_reading["id"]
    assert new_reading["kind"] == "vocab_reading"
    assert new_reading["prompt"] == "読む（新）"
    assert probe_rules.qualifies(new_reading, "word", "reading", kana_answer=True)
    validate_backup_rows(app.learning_store._db)


def test_drafted_or_unreplaceable_probe_stays_intact(learning_app, monkeypatch):
    app = learning_app
    app.store.set_setting(
        LEARNING_PREFS,
        {"enabled": KINDS, lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION},
    )
    item = _word_probe_item()
    app.learning_store.enroll([item])
    app.continue_learning()
    old_q = _cs.course_question(app)

    retired_tpl = item["question_templates"]["vocab_meaning"][0]
    fp = item_fingerprint(item)
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                WORD_CID: {
                    fp: {"vocab_meaning": [lq.template_fingerprint(retired_tpl)]},
                }
            },
        },
    )

    # Started draft (typed text or assisted flag) must prevent silent replacement.
    app.learning_store.save_draft(old_q["id"], {"text": "朋友读", "presented": True})
    assert old_q["id"] not in app.learning_store.retired_pending_ids()
    with pytest.raises(ValueError, match="无需替换"):
        learning_replacement.LearningReplacementStore(app.learning_store).prepare_question(
            old_q["id"], retired=True
        )
    app.learning_store.save_draft(old_q["id"], {"assisted": True, "presented": True})
    assert old_q["id"] not in app.learning_store.retired_pending_ids()

    # Clear draft, then retire ALL vocab_meaning templates: fail closed without error/corruption.
    app.learning_store.save_draft(old_q["id"], {"presented": True})
    all_shas = [lq.template_fingerprint(t) for t in item["question_templates"]["vocab_meaning"]]
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                WORD_CID: {fp: {"vocab_meaning": all_shas}},
            },
        },
    )
    app.continue_learning()
    assert _cs.course_question(app)["id"] == old_q["id"]
    validate_backup_rows(app.learning_store._db)


def test_untouched_legacy_initial_diagnostic_is_replaced_when_retired(learning_app, monkeypatch):
    app = learning_app
    app.store.set_setting(
        LEARNING_PREFS,
        {"enabled": KINDS, lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION},
    )
    item = _word_probe_item()
    app.learning_store.enroll([item])
    enrolled = app.learning_store.instruction_item(WORD_CID)
    app.learning_store.set_initial_familiarity(
        WORD_CID,
        {"understanding": "familiar", "reading": "familiar"},
        expected_introduction_id=enrolled["introduction_id"],
        now=app._test_clock[0],
    )
    app._queue_missing_learning_questions()
    head = app.learning_store.current(KINDS)
    assert head["type"] == "question" and head.get("probe") is True
    old_q = head["question"]
    assert old_q["prompt"] == "友達は読みます。"

    retired_tpl = item["question_templates"]["vocab_meaning"][0]
    fp = item_fingerprint(item)
    _set_practice(
        monkeypatch,
        {
            "schema_version": 1,
            "items": {},
            "template_retirements": {
                WORD_CID: {fp: {"vocab_meaning": [lq.template_fingerprint(retired_tpl)]}},
            },
        },
    )
    assert old_q["id"] in app.learning_store.retired_pending_ids()
    assert app._replace_withdrawn_questions(old_q["id"]) == 1
    receipt = learning_replacement.question_receipt(app.store, old_q["id"])
    assert receipt is not None
    replaced_q = app.learning_store.get_question(receipt["question"]["id"])
    assert replaced_q["status"] == "pending"
    assert replaced_q["replacement_of"] == old_q["id"]
    assert replaced_q["prompt"] == "本を読みます。"
    new_head = app.learning_store.current(["vocab_meaning"])
    assert new_head["probe"] is True
    assert new_head["question"]["id"] == replaced_q["id"]
    validate_backup_rows(app.learning_store._db)
