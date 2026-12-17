"""Regression tests for retired queued question detection and untouched probe/diagnostic replacement."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import pytest

from kanamemory import content_caches, learning_questions as lq, learning_replacement, probe_rules
from kanamemory.learning_store import validate_backup_rows
from kanamemory.learning_ui import LEARNING_PREFS
from kanamemory.material_review import item_fingerprint
from support import course_support as _cs
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.learning_fixtures import learning_app  # noqa: F401
from support.learning_store_fixtures import ready, stores  # noqa: F401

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


def _queued_withdrawn_audio(learning):
    # A heard-meaning replacement is derived only from a bare-word meaning task.
    item = _word_probe_item(meaning_templates=[_choice("読む", "读", "写")])
    item["abilities"].append("listening")
    learning.store.set_setting(LEARNING_PREFS, {"enabled": ["vocab_audio_meaning"],
                                              lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION})
    learning.enroll(item, now=NOW)
    when = ready(learning, WORD_CID, when=NOW)
    question = _choice("听后选择。", "よむ", "のむ", audio_text="よむ", requires_audio=True)
    question.update(id="old-audio-spelling", target_id=WORD_CID, kind="vocab_audio_word", variant=0,
                    ability="listening", family="word", revision=item["revision"], guided=False)
    assert lq.withdrawn_task(question)
    learning.append_questions(question, now=when)
    return question["id"], when


@pytest.mark.parametrize("activity", [{"answer": "よ"}, {"hint_used": True}, {"answer_revealed": True}])
def test_withdrawn_audio_with_draft_or_help_is_never_automatically_exchanged(stores, activity):
    store, learning = stores
    qid, when = _queued_withdrawn_audio(learning)
    learning.save_draft(qid, {"presented": True, "audio_ok": True, **activity})
    original = learning.get_question(qid)
    before = tuple(store._db.iterdump())
    assert qid not in learning.withdrawn_pending_ids()
    replacement = learning_replacement.LearningReplacementStore(learning)
    with pytest.raises(ValueError, match="原草稿和已看的提示"):
        replacement.prepare_question(qid, withdrawn=True, retired=True, now=when)
    assert learning.get_question(qid) == original
    assert learning_replacement.question_receipt(store, qid) is None
    assert tuple(store._db.iterdump()) == before


def test_untouched_withdrawn_audio_keeps_receipt_and_refuses_a_stale_exchange(stores):
    store, learning = stores
    qid, when = _queued_withdrawn_audio(learning)
    assert learning.withdrawn_pending_ids() == [qid]
    replacement = learning_replacement.LearningReplacementStore(learning)
    stale = replacement.prepare_question(qid, withdrawn=True, now=when)
    # A presentation/play mark does not own the answer, but invalidates the earlier read receipt.
    learning.save_draft(qid, {"presented": True, "audio_ok": True})
    with pytest.raises(ValueError, match="记录已变化"):
        replacement.commit(stale)
    assert learning.withdrawn_pending_ids() == [qid]
    prepared = replacement.prepare_question(qid, withdrawn=True, now=when)
    receipt = replacement.commit(prepared)
    assert json.loads(receipt["before"]["draft_json"]) == {"presented": True, "audio_ok": True}
    original = learning.get_question(qid)
    assert original["status"] == "superseded" and original["answer"] == "よむ"
    successor = learning.get_question(receipt["question"]["id"])
    assert successor["replacement_of"] == qid and successor["kind"] == "vocab_audio_meaning"
    assert learning.get_unit(WORD_CID, "listening")["review_count"] == 0
    validate_backup_rows(store._db)


def test_heard_replacement_keeps_its_receipt_hidden_until_the_new_answer(learning_app, monkeypatch):
    app = learning_app
    _cs.disable_prompt_autoplay(monkeypatch)
    learning = app.learning_store
    old_id, when = _queued_withdrawn_audio(learning)
    app._test_clock[0] = when + timedelta(hours=1)
    learning.save_draft(old_id, {"presented": True, "audio_ok": True})
    replacements = learning_replacement.LearningReplacementStore(learning)
    receipt = replacements.commit(replacements.prepare_question(old_id, withdrawn=True, now=when))
    new_id = receipt["question"]["id"]
    original = learning.get_question(old_id)
    head = learning.current(["vocab_audio_meaning"])
    assert head["question"]["id"] == new_id
    app.show_learning_question(head)
    assert "原题与草稿" not in _cs.captions(app) and "读" not in _cs.captions(app)
    assert not learning.get_question(new_id)["draft"].get("audio_ok")
    _cs.press(app, "🔊")
    assert "原题与草稿" not in _cs.captions(app)
    _cs.press(app, "读")
    result = learning.get_question(new_id)["result"]
    assert result["correct"] and not result["assisted"]
    _cs.press(app, "原题与草稿")
    assert "原题的题干已隐藏。" in _cs.texts(app) and original["prompt"] not in _cs.texts(app)
    _cs.press(app, "收起原题与草稿")
    assert learning.get_question(new_id)["result"] == result
    assert learning.get_question(old_id) == original
    validate_backup_rows(app.store._db)


@pytest.mark.parametrize("activity", ["unopened", "played", "answer", "hint", "awaiting_rating", "no_audio"])
def test_new_homophone_only_replaces_unanswered_unassisted_generated_audio(stores, monkeypatch, activity):
    from kanamemory import word_sound_questions as sound

    store, learning = stores
    item = dict(_word_probe_item(), title="火", reading="ひ", meaning="火", abilities=["listening"])
    words = [dict(id=f"word:{i}", title=title, reading=reading)
             for i, (title, reading) in enumerate([("日", "にち"), ("手", "て"), ("木", "き"), ("目", "め"),
                                                    ("山", "やま"), ("水", "みず"), ("雨", "あめ")])]
    pool = sound.word_pool([item, *words])
    monkeypatch.setattr(lq, "_word_pool", lambda: pool)
    store.set_setting(LEARNING_PREFS, {"enabled": [sound.AUDIO_WORD],
                                      lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION})
    learning.enroll(item, now=NOW)
    when = ready(learning, WORD_CID, when=NOW)
    titles = [title for title, _ in sound._audio_candidates(item, pool)]
    number = sound._encode([titles.index(t) for t in ("日", "木", "手")])
    old = lq.build_learning_question(item, sound.AUDIO_WORD, variant=number)
    qid = old["id"]
    learning.append_questions(old, now=when)
    if activity != "unopened":
        draft = {"presented": True, "audio_ok": activity != "no_audio"}
        if activity == "answer":
            draft["answer"] = "火"
        if activity == "hint":
            draft["hint_used"] = True
        learning.save_draft(qid, draft)
        if activity == "awaiting_rating":
            learning.submit(qid, "火", True, now=when)
    assert qid not in learning.retired_pending_ids()
    pool = sound.word_pool([item, *words, dict(id="word:day", title="日", reading="ひ")])
    before = learning.get_question(qid)
    service = learning_replacement.LearningReplacementStore(learning)
    if activity == "no_audio":
        saved = learning.submit(qid, "日", False, now=when)
        assert saved["outcome"] == "device_failure" and "unresolved_reason" not in saved
        return
    if activity in {"answer", "hint", "awaiting_rating"}:
        assert qid not in learning.retired_pending_ids()
        with pytest.raises(ValueError):
            service.prepare_question(qid, retired=True, now=when)
        assert learning.get_question(qid) == before
        assert learning_replacement.question_receipt(store, qid) is None
        if activity == "answer":
            unit = learning.get_unit(WORD_CID, "listening")
            saved = learning.submit(qid, "日", False, now=when)
            assert saved["outcome"] == "unresolved" and saved["correct"] is None
            assert saved["unresolved_reason"] == "retired_ambiguous"
            assert learning.get_unit(WORD_CID, "listening") == unit
            validate_backup_rows(store._db)
    else:
        assert learning.retired_pending_ids() == [qid]
        receipt = service.commit(service.prepare_question(qid, retired=True, now=when))
        new = learning.get_question(receipt["question"]["id"])
        assert new["replacement_of"] == qid and new["answer"] == "火" and "日" not in new["choices"]
        assert learning.get_question(qid)["status"] == "superseded"
        assert not learning.retired_pending_ids()
        assert learning.get_unit(WORD_CID, "listening")["review_count"] == 0
        validate_backup_rows(store._db)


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


@pytest.mark.parametrize("kind", ["grammar_meaning", "grammar_audio_meaning"])
@pytest.mark.parametrize("has_replacement", [False, True])
@pytest.mark.parametrize("current_retirement", [False, True])
def test_missing_queue_prefers_a_replacement_but_only_current_retirements_are_excluded(
        stores, monkeypatch, kind, has_replacement, current_retirement):
    from kanamemory.course_line.queue import CourseQueueService
    from kanamemory import content_gaps

    store, learning = stores
    removed = _choice("本を読みます。", "读书", "买书")
    active = _choice("本を買います。", "买书", "读书")
    old_item = _grammar_item(revision="v1", meaning_templates=[removed])
    new_item = _grammar_item(revision="v2", meaning_templates=[removed, active] if has_replacement else [removed])
    old_item["domain"] = new_item["domain"] = "expression"
    old_fp = item_fingerprint(old_item)
    new_fp = item_fingerprint(new_item)
    assert new_fp != old_fp
    _set_practice(monkeypatch, {
        "schema_version": 1, "items": {}, "template_retirements": {
            CID: {new_fp if current_retirement else old_fp: {"grammar_meaning": [lq.template_fingerprint(removed)]}},
        },
    })
    learning.enroll(new_item, now=NOW)
    ready(learning, CID, when=NOW)
    service = CourseQueueService(store, learning)
    gaps = []
    monkeypatch.setattr(content_gaps, "record_gap", lambda *args: gaps.append(args))

    def collect(item, tables, *, facts):
        service.queue_questions(item, plans_fn=lambda item, facts: service.question_plans(
            item, enabled_kinds=(kind,), facts=facts), exposure_tables=tables, facts=facts)

    service.queue_missing_questions(replace_withdrawn_fn=lambda: 0, queue_item_fn=collect)
    rows = list(learning.iter_pending_questions())
    if has_replacement or not current_retirement:
        (row,) = rows
        question = learning.get_question(row["question_id"])
        assert question["kind"] == kind and question["variant"] == int(has_replacement)
        assert question["answer"] == (active if has_replacement else removed)["answer"]
        assert not learning.retired_pending_ids() and gaps == []
    else:
        assert rows == []
        assert learning.get_unit(CID, "understanding")["attempt_count"] == 0
        assert gaps == [(CID, "understanding", 0, {kind})]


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
    same_rev_snapshot = {**stale_rev_snapshot, "revision": dup_active_item["revision"]}
    assert lq.retired_queued_question(dup_active_item, same_rev_snapshot) is False
    assert lq.retired_queued_question({**new_item, "personal_revision": "local-edit"}, stale_rev_snapshot) is False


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


def test_untouched_normal_queued_question_with_retired_template_is_exchanged(learning_app, monkeypatch):
    app = learning_app
    app.store.set_setting(
        LEARNING_PREFS,
        {"enabled": KINDS, lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION},
    )
    item = _word_probe_item()
    app.learning_store.enroll([item])
    app.continue_learning()
    assert app.page == "learning_intro"
    _cs.press(app, "开始练习")
    app._test_clock[0] += timedelta(minutes=11)
    app.continue_learning()
    assert app.page == "learning_question"
    old_q = _cs.course_question(app)
    assert old_q["kind"] == "vocab_meaning"
    assert old_q["prompt"] == "友達は読みます。"
    head_before = app.learning_store.current(KINDS)
    assert not head_before.get("probe")

    # Retire the queued question's template after it was presented (untouched draft: no answer, no help).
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

    assert old_q["id"] in app.learning_store.retired_pending_ids()

    # Continuing silently replaces the retired question with the active template and writes a receipt.
    app.continue_learning()
    assert app.page == "learning_question"
    receipt = learning_replacement.question_receipt(app.store, old_q["id"])
    assert receipt is not None
    new_q = app.learning_store.get_question(receipt["question"]["id"])
    assert new_q["id"] != old_q["id"]
    assert new_q["id"].startswith("replacement:")
    assert new_q["replacement_of"] == old_q["id"]
    assert new_q["kind"] == "vocab_meaning"
    assert new_q["prompt"] == "本を読みます。"
    assert not app.learning_store.current(["vocab_meaning"]).get("probe")
    validate_backup_rows(app.learning_store._db)


def test_drafted_or_unreplaceable_queued_question_stays_intact(learning_app, monkeypatch):
    app = learning_app
    app.store.set_setting(
        LEARNING_PREFS,
        {"enabled": KINDS, lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION},
    )
    item = _word_probe_item()
    app.learning_store.enroll([item])
    app.continue_learning()
    _cs.press(app, "开始练习")
    app._test_clock[0] += timedelta(minutes=11)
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


def test_bulk_retirement_and_restore_keep_started_draft_pending_rating_and_history(stores, tmp_path, monkeypatch):
    from kanamemory.course_line.queue import CourseQueueService
    from kanamemory.domain import StudyStore
    from kanamemory.learning_store import LearningStore

    store, learning = stores
    mode = "vocab_meaning"
    store.set_setting(LEARNING_PREFS, {"enabled": [mode],
                                      lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION})
    saved_questions = {}
    retirements = {}
    for state in ("untouched-a", "untouched-b", "draft", "rating", "history"):
        cid = f"word:synthetic:bulk-{state}"
        item = {**_word_probe_item(), "id": cid, "content_id": cid}
        learning.enroll(item, now=NOW)
        when = ready(learning, cid, when=NOW)
        q = lq.build_learning_question(item, mode, variant=0)
        learning.append_questions(q, now=when)
        saved_questions[state] = q["id"]
        retired = lq.template_fingerprint(item["question_templates"][mode][0])
        retirements[cid] = {item_fingerprint(item): {mode: [retired]}}
        if state == "draft":
            learning.save_draft(q["id"], {"presented": True, "answer": "读"})
        if state in ("rating", "history"):
            learning.submit(q["id"], q["answer"], True, now=when)
            if state == "history":
                learning.finalize(q["id"], 3, now=when)

    target_ids = {saved_questions["untouched-a"], saved_questions["untouched-b"]}
    copies = {key: learning.get_question(saved_questions[key]) for key in ("draft", "rating", "history")}
    old_history = learning.history()
    _set_practice(monkeypatch, {"schema_version": 1, "items": {}, "template_retirements": retirements})
    assert set(learning.retired_pending_ids()) == target_ids
    queue = CourseQueueService(store, learning)
    assert queue.replace_withdrawn_questions(pass_seconds=10) == 2
    assert queue.replace_withdrawn_questions(pass_seconds=10) == 0
    assert learning.history() == old_history
    for key, snapshot in copies.items():
        assert learning.get_question(saved_questions[key]) == snapshot
    for question_id in target_ids:
        receipt = learning_replacement.question_receipt(store, question_id)
        assert receipt is not None
        assert learning.get_question(receipt["question"]["id"])["prompt"] == "本を読みます。"
    with StudyStore(tmp_path / "bulk-retirement-restored", time_zone="UTC") as target:
        target.import_backup(store.export_backup())
        restored = LearningStore(target)
        assert restored.history() == old_history
        for key, snapshot in copies.items():
            assert restored.get_question(saved_questions[key]) == snapshot
        for question_id in target_ids:
            assert learning_replacement.question_receipt(target, question_id) == (
                learning_replacement.question_receipt(store, question_id))


def test_legacy_open_diagnostic_recovers_and_replaces_retired_template(learning_app, monkeypatch):
    """A pre-0.36.76 DB with an open diagnostic scope recovers cleanly:
    - untaught -> reverts to stage='intro' with plain_profile
    - already taught -> converts to stage='check' normal consolidation and still replaces retired templates."""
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
    # Mark explanation as already shown to verify the taught-open-diagnostic -> normal consolidation + replacement path.
    with app.learning_store._db:
        row = app.learning_store.instruction_row(WORD_CID, None)
        cp = json.loads(row["checkpoint_json"])
        cp["instruction_exposed_at_utc"] = app._test_clock[0].isoformat()
        app.learning_store._db.execute(
            "UPDATE learning_content SET checkpoint_json=? WHERE content_id=?",
            (json.dumps(cp, ensure_ascii=False), WORD_CID),
        )
    app._queue_missing_learning_questions()
    head = app.learning_store.current(KINDS)
    assert head["type"] == "question" and not head.get("probe")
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
    assert not new_head.get("probe")
    assert new_head["question"]["id"] == replaced_q["id"]
    validate_backup_rows(app.learning_store._db)
