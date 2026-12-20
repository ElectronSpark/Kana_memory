"""Local, single-slot question changes with real SQLite, planning, grading and navigation."""
import json
from copy import deepcopy
from types import MethodType
from unittest.mock import AsyncMock

import pytest

from kanamemory import course_planning, question_delta as delta
from kanamemory.app import KanaMemory
from kanamemory.browse_bank.edits import QuestionEdits
from kanamemory.browse_bank.service import QuestionBankService
from kanamemory.domain import StudyStore
from kanamemory.learning_questions import build_learning_question, grade_learning_answer
from kanamemory.learning_store import LearningStore
from kanamemory.question_presentation import question_presentation
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app, use_real_detail_back  # noqa: F401
from support.learning_practice_policy_support import CID, lesson
from support.learning_store_fixtures import START, ready, stores  # noqa: F401


KIND = "grammar_cloze"


def fixture(learning):
    source = lesson()
    bank = QuestionBankService(items_provider=lambda: [source])
    cmd = QuestionEdits(bank, learning)
    entries = bank.list_item_questions(CID)[1]
    return source, cmd, entries


def exported(store):
    return json.loads(delta.export_delta(store))["questions"]


def queue(learning, item, variant=0):
    learning.enroll(item, now=START)
    now = ready(learning, CID)
    q = build_learning_question(item, KIND, variant=variant)
    learning.append_questions(dict(q, id="pending"), now=now)
    return now


def test_replace_reset_and_isolation(stores, tmp_path):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    pristine = deepcopy(item)
    one = cmd.open(CID, entries[0])
    cmd.save(one, {"task": "第一版", "feedback": "旧解释"})
    with pytest.raises(ValueError, match="重新打开"):
        cmd.set_disabled(one)
    cmd.save(cmd.open(CID, entries[0]), {"feedback": "第二版"})
    assert len(exported(store)) == 1
    assert exported(store)[0]["changes"] == {"feedback": "第二版"}
    assert "第一版" not in delta.export_delta(store).decode()
    assert cmd.open(CID, entries[1]).question["feedback"] != "第二版"
    assert cmd.open(CID, entries[0]).question["task"] == one.original["task"]
    with StudyStore(tmp_path / "independent") as other:
        assert not exported(other)
    cmd.set_disabled(cmd.open(CID, entries[0]))
    cmd.set_disabled(cmd.open(CID, entries[0]), False)
    assert exported(store)[0]["changes"] == {"feedback": "第二版"}
    cmd.save(cmd.open(CID, entries[0]), {"feedback": one.original["feedback"]})
    assert not exported(store)
    assert item == pristine
    assert learning.get_item(CID) is None


def test_pending_swap_and_grade_do_not_change_original_due(stores):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    now = queue(learning, item)
    before = learning.get_unit(CID, "application")
    cmd.save(cmd.open(CID, entries[0]), {"answer": "報告", "task": "判断", "feedback": "新的说明"})
    q = learning.current([KIND], now=now)["question"]
    assert q["id"] != "pending" and q["answer"] == "報告"
    assert q["accepted_answers"] == ["報告"] and q["feedback"] == "新的说明"
    assert question_presentation(q)["instruction"] == "判断"
    assert not grade_learning_answer(q, "依頼")["correct"]
    assert learning.get_unit(CID, "application") == before
    assert not list(store._db.execute("SELECT * FROM learning_event"))
    result = learning.submit(q["id"], "報告", correct=False, now=now)
    assert result["correct"] is True
    cmd.restore(cmd.open(CID, entries[0]))
    assert learning.get_question(q["id"])["answer"] == "報告"
    learning.finalize(q["id"], 3, now=now)
    assert learning.get_question(q["id"])["feedback"] == "新的说明"
    assert len(list(store._db.execute("SELECT * FROM learning_event"))) == 1


def test_disabled_removed_before_selection_and_reenabled(stores):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    now = queue(learning, item)
    def plans():
        return [p.question for p in course_planning.iter_question_plans(learning.get_item(CID),
                enabled_kinds=[KIND], queries=store.queries, learning_store=learning, system_japanese_input=False)]
    cmd.set_disabled(cmd.open(CID, entries[0]))
    assert not learning.queries.pending_abilities(CID)
    assert learning.append_questions(build_learning_question(item, KIND, variant=0), now=now) == []
    assert plans()[0]["variant"] in (1, 2)
    for entry in entries[1:3]:
        cmd.set_disabled(cmd.open(CID, entry))
    assert not plans()
    assert not course_planning.selectable_kinds(item, "application", enabled_kinds=[KIND],
                                                queries=store.queries, learning_store=learning)
    assert len(exported(store)) == 3
    cmd.set_disabled(cmd.open(CID, entries[1]), False)
    assert plans()[0]["variant"] == 1
    assert len(exported(store)) == 2
    assert learning.get_unit(CID, "application")["review_count"] == 0


def test_draft_and_existing_feedback_frozen(stores):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    queue(learning, item)
    learning.save_draft("pending", {"text": "keep-secret"})
    original = learning.get_question("pending")
    cmd.save(cmd.open(CID, entries[0]), {"feedback": "changed"}, disabled=True)
    assert learning.get_question("pending") == original
    data = delta.export_delta(store)
    assert b"keep-secret" not in data and b"learning_event" not in data
    assert b"pending" not in data


def test_cannot_rebind_at_same_revision_or_lose_orphan(stores):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    old = cmd.open(CID, entries[0])
    cmd.save(old, {"feedback": "changed"}, disabled=True)
    row = exported(store)[0]
    item["question_templates"][KIND][0]["feedback"] = "new library"
    current = cmd.existing(row)
    assert current.stale and current.question["feedback"] == "new library"
    assert not delta.disabled_slots(learning, item, item["question_templates"], None)
    with pytest.raises(ValueError):
        cmd.save(current, {"task": "stale"})
    item["question_templates"].pop(KIND)
    assert cmd.existing(row).stale
    cmd.restore(cmd.existing(row))
    assert exported(store) == []


@pytest.mark.parametrize("bad", [{"answer": "不存在"}, {"choices": ["依頼", "依頼"]}, {"feedback": " "},
                                 {"variant": 8}, {"prompt": "丢失目标"}, {"accepted_answers": ["x"]}])
def test_invalid_form_never_overwrites_previous(stores, bad):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    cmd.save(cmd.open(CID, entries[0]), {"feedback": "先前保存"})
    before = delta.export_delta(store)
    with pytest.raises(ValueError):
        cmd.save(cmd.open(CID, entries[0]), bad)
    assert delta.export_delta(store) == before


def test_text_contract_and_backup(stores, tmp_path):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    entry = next(e for e in entries if e["kind"] == "grammar_transform")
    cmd.save(cmd.open(CID, entry), {"answer": "変更", "accepted_answers": ["へんこう"]})
    q = cmd.open(CID, entry).question
    assert grade_learning_answer(q, "へんこう")["correct"]
    assert not grade_learning_answer(q, "依頼")["correct"]
    cmd.set_disabled(cmd.open(CID, entries[0]))
    data = store.export_backup()
    with StudyStore(tmp_path / "second", time_zone="UTC") as other:
        other.import_backup(data)
        assert delta.export_delta(store) == delta.export_delta(other)
        assert QuestionEdits(cmd.bank, LearningStore(other)).open(CID, entry).question["answer"] == "変更"


def test_transaction_rollback(stores, monkeypatch):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    queue(learning, item)
    def fail(*args, **kwargs):
        raise ValueError("模拟插入失败")
    monkeypatch.setattr(learning, "_append_questions_in_transaction", fail)
    with pytest.raises(ValueError, match="模拟"):
        cmd.save(cmd.open(CID, entries[0]), {"feedback": "新说明"})
    assert learning.get_question("pending") and not exported(store)


def test_manager_and_editor_roundtrip(learning_app, monkeypatch):
    from support.fake_ui import View
    from kanamemory import ui_components as u
    monkeypatch.setattr(u.toga, "MultilineTextInput", View)
    monkeypatch.setattr(u.toga, "ConfirmDialog", lambda *_: object())
    app = use_real_detail_back(learning_app)
    for name in ("show_question_bank", "show_question_bank_item", "show_question_bank_detail"):
        monkeypatch.setattr(app, name, MethodType(getattr(KanaMemory, name), app))
    item, cmd, entries = fixture(app.learning_store)
    app._view_key = None
    app._question_bank_service = cmd.bank
    app.platform.export_backup = AsyncMock(return_value=True)
    def press(label):
        btn = next(w for w in descendants(app.body) if label in str(w.text) and callable(w.on_press))
        btn.on_press(btn)
        return btn
    app.show_question_bank()
    app.show_question_bank_item(CID)
    press("#1 ·")
    press("修改本题")
    assert app.page == "question_editor"
    next(w for w in descendants(app.body) if w.placeholder == "解析").value = "本机解析"
    old = press("保存修改")
    assert app.page == "question_bank_detail" and "本机解析" in text_of(app.body)
    old.on_press(old)
    assert len(exported(app.store)) == 1
    app.go_back()
    assert "已修改" in text_of(app.body)
    app.go_back()
    press("我的修改")
    press("导出全部增量")
    args = app.platform.export_backup.await_args.args
    assert args[0] == delta.export_delta(app.store) and args[1].endswith(".json")
    press("窓を開けて")
    next(w for w in descendants(app.body) if w.value is False).value = True
    press("保存修改")
    assert app.page == "question_changes" and "已停用" in text_of(app.body)
    press("窓を開けて")
    press("恢复原题并启用")
    assert not exported(app.store)


def test_disabled_skips_unstarted_guides_and_day_zero(stores):
    from kanamemory.day0_practice import _build_reinforcement_question
    store, learning = stores
    item, cmd, entries = fixture(learning)
    learning.enroll(item, now=START)
    cmd.set_disabled(cmd.open(CID, entries[0]))
    guide = learning.guided_question(item, KIND, variant=0)
    assert guide and guide["variant"] != 0
    assert all(q["variant"] != 0 for q in learning.guided_sequence(item, [KIND]))
    cmd.save(cmd.open(CID, entries[1]), {"feedback": "个人说明"})
    def reinforced():
        return _build_reinforcement_question(store, learning, item, learning.get_unit(CID, "application"),
            enabled_kinds=(KIND,), system_japanese=False, pass_facts=course_planning.PassFacts(store.queries),
            recent_pairs=[])
    q = reinforced()
    assert q and q["variant"] == 1 and q["feedback"] == "个人说明"
    cmd.set_disabled(cmd.open(CID, entries[1]))
    cmd.set_disabled(cmd.open(CID, entries[2]))
    assert learning.guided_question(item, KIND, variant=0) is None
    assert reinforced() is None


def test_reanchor_and_two_edits_rebuild_same_pending_slot(stores):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    now = queue(learning, item)
    q = cmd.open(CID, entries[0]).original
    cmd.save(cmd.open(CID, entries[0]), {"prompt": "新" + q["prompt"]})
    first = learning.current([KIND], now=now)["question"]
    assert first["prompt"].startswith("新") and first["practice"]["target_spans"][0]["start"] == 1
    cmd.save(cmd.open(CID, entries[0]), {"feedback": "第二次"})
    second = learning.current([KIND], now=now)["question"]
    assert second["prompt"] == q["prompt"] and second["feedback"] == "第二次"
    assert len(exported(store)) == 1
    cmd.restore(cmd.open(CID, entries[0]))
    restored = learning.current([KIND], now=now)["question"]
    assert "local_edit" not in restored and restored["feedback"] == q["feedback"]
    assert len(list(store._db.execute("SELECT * FROM learning_question"))) == 1


def test_original_choices_reordered_still_match_but_replacement_does_not(stores):
    store, learning = stores
    item, cmd, entries = fixture(learning)
    editor = cmd.open(CID, entries[0])
    cmd.set_disabled(editor)
    q = editor.original
    shuffled = dict(q, choices=q["choices"][::-1], options=q["choices"][::-1])
    index = delta.for_store(store)
    assert delta.for_practice(shuffled, index) is None
    other = dict(q, feedback="different")
    assert delta.for_practice(other, index) == other
    row = exported(store)[0]
    with pytest.raises(ValueError):
        delta.validate(delta.key(row), dict(row, variant=1))
    with pytest.raises(ValueError):
        delta.validate(delta.key(row), dict(row, changes={"assessment": True}))


def test_real_catalogue_browse_edit_export_and_restore(stores):
    store, learning = stores
    bank = QuestionBankService()
    cmd = QuestionEdits(bank, learning)
    for item in bank.snapshot_items():
        cid = item["id"]
        _, entries = bank.list_item_questions(cid)
        if not entries:
            continue
        editor = cmd.open(cid, entries[0])
        cmd.save(editor, {"feedback": "例题解析改写"})
        changes = delta.for_store(store)[cid]
        model, updated = bank.list_item_questions(cid, query="例题解析改写", deltas=changes)
        assert len(updated) == 1 and "已修改" in model.rows[0].button_text
        assert "例题解析改写" in bank.question_detail(cid, updated, 0, deltas=changes).feedback_text
        cmd.restore(cmd.open(cid, entries[0]))
        assert cmd.open(cid, entries[0]).original == editor.original and not exported(store)
        break
    else:
        pytest.fail("real catalogue unavailable")


@pytest.mark.parametrize("late", [True, False])
def test_background_reader_ignores_only_edited_variant(stores, late):
    from kanamemory.course_candidates import Candidates
    _, learning = stores
    _, cmd, entries = fixture(learning)
    original, other = [cmd.open(CID, e).original for e in entries[:2]]
    batch = Candidates()
    unit = {"content_id": CID, "unit_id": "same-ability"}
    rows = {}
    for qid, q in [("changed", original), ("sibling", other)]:
        batch.add(qid, unit, {"kind": KIND})
        rows[qid] = (qid, unit["unit_id"], KIND, json.dumps(q), "pending", "{}", None, "", None, "")
    view = batch.subset(batch.rows)
    if not late:
        batch.lessons[CID].set_result(rows)
        for qid in rows:
            assert view.question(learning, qid)
    view.invalidate_question(original)
    if late:
        batch.lessons[CID].set_result(rows)
    assert view.question(learning, "changed") is None and "changed" not in view.built
    assert view.question(learning, "sibling") and view.built["sibling"] == rows["sibling"]
