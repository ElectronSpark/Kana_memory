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


def _retired_round(app, monkeypatch, count):
    from kanamemory import practice_round

    mode = "vocab_meaning"
    app.store.set_setting(LEARNING_PREFS, {"enabled": [mode], lq.SOUND_PREFERENCE_VERSION: lq.PREFERENCE_VERSION})
    retirement = {}
    questions = []
    for i in range(count):
        cid = f"word:synthetic:sealed-{i}"
        item = {**_word_probe_item(), "id": cid, "content_id": cid}
        app.learning_store.enroll(item, now=NOW)
        when = ready(app.learning_store, cid, when=NOW)
        q = lq.build_learning_question(item, mode, variant=0)
        app.learning_store.append_questions(q, now=when)
        questions.append(q)
        retired = lq.template_fingerprint(item["question_templates"][mode][0])
        retirement[cid] = {item_fingerprint(item): {mode: [retired]}}
    app._test_clock[0] = when + timedelta(hours=1)
    _set_practice(monkeypatch, {"schema_version": 1, "items": {}, "template_retirements": retirement})
    practice_round.enable(app.store)
    practice_round.begin(app.store)
    return questions


@pytest.mark.parametrize("tail", [8, 9])
def test_late_replacement_stays_at_the_front_of_the_frozen_round(learning_app, monkeypatch, tail):
    from kanamemory import practice_round

    app = learning_app
    old = _retired_round(app, monkeypatch, tail + 1)
    _cs.set_withdrawn_pass_seconds(monkeypatch, 0)
    assert _cs.withdrawn_pass(app) == 1
    remaining = app.learning_store.retired_pending_ids()
    assert len(remaining) == tail
    first = next(q for q in old if q["id"] not in remaining)
    prior = learning_replacement.question_receipt(app.store, first["id"])["question"]["id"]
    order = [*remaining, prior]
    practice_round.freeze_course_rows(app.store, [{"id": i} for i in order], lambda row: (3,))
    practice_round.seal(app.store)
    app.continue_learning()
    shown = _cs.course_question(app)
    receipt = learning_replacement.question_receipt(app.store, remaining[0])
    assert receipt and shown["id"] == receipt["question"]["id"]
    assert shown["variant"] == 1 and shown["prompt"] == "本を読みます。"
    assert practice_round.frozen_course_ids(app.store) == (shown["id"], *order[1:])
    assert app.learning_store.retired_pending_ids() == remaining[1:]
    assert not app.learning_store.history()


@pytest.mark.parametrize("repeated", [False, True])
def test_bounded_exchange_never_displays_an_unchecked_head(learning_app, monkeypatch, repeated):
    from kanamemory import practice_round

    app = learning_app
    questions = _retired_round(app, monkeypatch, 9)
    heads = [dict(type="question", content=app.learning_store.get_item(q["target_id"]), question=q,
                  draft={}, result=None) for q in questions]
    practice_round.freeze_course_rows(app.store, questions, lambda row: (3,))
    practice_round.seal(app.store)
    with monkeypatch.context() as patch:
        # A new stale head on every read, or an already-exchanged ID read twice.
        _cs.replace_course_heads(app, patch, *(heads[:1] if repeated else heads))
        exchanges = _cs.record_withdrawn_exchange(app, patch, answer=lambda qid=None: 1)
        app.continue_learning()
        assert len(exchanges) == (1 if repeated else 8)
        assert app.page == "learning_wait" and not practice_round.finished(app.store)
        assert "还有题目需要检查" in _cs.texts(app)
        assert not app.learning_store.history() and not app._learning_wait_due
        check = _cs.control(app, "检查并继续")
    check.on_press(check)
    assert app.page == "learning_question"
    assert _cs.course_question(app)["variant"] == 1
    saved = practice_round.frozen_course_ids(app.store)
    check.on_press(check)
    assert practice_round.frozen_course_ids(app.store) == saved and not app.learning_store.history()


def test_failed_sqlite_commit_keeps_original_round_and_receipt(stores):
    import sqlite3
    from kanamemory import practice_round

    store, learning = stores
    old, when = _queued_withdrawn_audio(learning)
    practice_round.enable(store)
    plan = practice_round.begin(store)
    plan.course_order = (old,)
    practice_round.seal(store)
    db = store._db
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("CREATE TEMP TABLE parent(id INTEGER PRIMARY KEY)")
    db.execute("CREATE TEMP TABLE child(id REFERENCES parent(id) DEFERRABLE INITIALLY DEFERRED)")
    service = learning_replacement.LearningReplacementStore(learning)
    prepared = service.prepare_question(old, withdrawn=True, now=when)

    def defer_failure(event):
        db.execute("INSERT INTO child VALUES (1)")
        assert learning_replacement.question_receipt(store, old) == event
        assert plan.course_order == (old,)

    with pytest.raises(sqlite3.IntegrityError):
        service.commit(prepared, _after_commit=defer_failure)
    assert plan.course_order == (old,) and practice_round.sealed(store)
    assert not learning_replacement.question_receipt(store, old)
    assert learning.withdrawn_pending_ids() == [old] and not learning.history()


def test_guide_replacement_does_not_exchange_a_course_slot(stores, monkeypatch):
    from kanamemory import practice_round

    store, learning = stores
    store.set_setting(LEARNING_PREFS, {"enabled": ["vocab_meaning"]})
    learning.enroll(_word_probe_item(), now=NOW)
    learning.advance_instruction(WORD_CID, "intro_done", now=NOW)
    item = learning.instruction_item(WORD_CID)
    question = learning.guided_question(item, "vocab_meaning")
    learning.advance_instruction(WORD_CID, "guide", state={"guide_question": question, "guide_draft": {}}, now=NOW)
    monkeypatch.setattr(learning, "content_question_blocked", lambda item, q: q == question)
    monkeypatch.setattr(practice_round, "after_question_edit", lambda *_: pytest.fail("guide exchanged a slot"))
    service = learning_replacement.LearningReplacementStore(learning)
    receipt = service.commit(service.prepare_guide(WORD_CID, now=NOW))
    assert receipt["type"] == "guide" and not learning.history()


def test_round_exchange_updates_once_after_commit_only(stores, monkeypatch):
    from kanamemory import practice_round, study_goal
    from kanamemory.bridge_dispatch import Window
    from kanamemory.course_candidates import Candidates
    from kanamemory.course_line.queue import CourseQueueService, ReplacementCandidate

    store, learning = stores
    old, when = _queued_withdrawn_audio(learning)
    later = when + timedelta(hours=1)
    with store._db:
        store._db.execute("UPDATE learning_question SET not_before_utc=? WHERE question_id=?", (later.isoformat(), old))
    practice_round.enable(store)
    plans = [practice_round.begin(store), practice_round.AppRunPlan()]
    store._practice_run_plans["extra"] = plans[1]
    for plan in plans:
        plan.course_order = ("left", old, "right")
        plan.priorities = {("course", old): (3, 7), ("cross-course", old): (4, 2)}
        plan.promoted = ("course", old)
        plan.recent_presentation = (old, when)
        plan.candidates = Candidates()
    goal = store._study_goal = study_goal.Goal(frozenset({(WORD_CID, "listening")}), {old: "choice"})
    goal.window = Window.from_questions("limited", {old: learning.get_question(old)})
    queue = CourseQueueService(store, learning)
    replacement = learning_replacement.LearningReplacementStore(learning)
    sync = practice_round.after_question_edit
    calls = []

    def committed(connection, original, replaced):
        assert not connection._db.in_transaction
        calls.append(replaced)
        sync(connection, original, replaced)

    monkeypatch.setattr(practice_round, "after_question_edit", committed)

    def fail(event):
        assert store._db.in_transaction and not calls
        raise RuntimeError("abort transaction")

    with pytest.raises(RuntimeError, match="abort transaction"):
        replacement.commit(replacement.prepare_question(old, withdrawn=True, now=when), _after_commit=fail)
    assert not learning_replacement.question_receipt(store, old)
    assert not calls and old in goal.modes and all(not p.candidates.invalidated for p in plans)
    assert all(p.course_order == ("left", old, "right") for p in plans)
    prepared = replacement.prepare_question(old, withdrawn=True, now=when)
    candidate = ReplacementCandidate(replacement, prepared, False, {})
    queue.commit_replacement(candidate)
    queue.commit_replacement(candidate)
    receipt = learning_replacement.question_receipt(store, old)
    new = receipt["question"]["id"]
    assert replacement.commit(replacement.prepare_question(old, withdrawn=True)) == receipt
    assert calls == [(old, new)]
    for plan in plans:
        assert plan.course_order == ("left", new, "right")
        assert plan.priorities == {("course", new): (3, 7), ("cross-course", new): (4, 2)}
        assert plan.promoted == ("course", new) and plan.recent_presentation is None
        assert (WORD_CID, "vocab_audio_word", 0) in plan.candidates.invalidated
    assert goal.modes == {new: "choice"} and goal.totals() == (0, 1, 0)
    assert goal.window.heard == {new} and set(goal.window.probes) == {new}
    assert learning.get_question(new)["not_before_utc"] == later.isoformat()
    assert not learning.history()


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
