"""Real-store integration of app-instance rounds and durable learning evidence."""
from datetime import timedelta
from types import MethodType
import json

import pytest

from kanamemory import practice_round as rounds, domain
from kanamemory.app import KanaMemory
from kanamemory.domain import Question, StudyStore
from kanamemory.learning_store import LearningStore
from kanamemory.practice_archive import (
    COURSE_PREFIX, archive_previous_rounds, archived_attempts, archived_question,
)
from kanamemory.progress_backup import export_backup, import_backup, inspect_backup
from support.learning_store_fixtures import START, item, question, ready
from support.app_fixtures import setup_app, question_app
from support.learning_fixtures import learning_app
from support.study_path_runtime_support import path_app, home
from support import course_support as _cs
from support import kana_support as _ks

NOW = START + timedelta(minutes=10)


def _operation_review(learning, suffix, *, mode="choice", offset=0, initial_at=START,
                      initial_rating=4, queue_at=START + timedelta(days=40), queued_fields=None):
    cid = f"grammar:operation_group:{suffix}"
    template = question(cid, f"operation-initial:{suffix}")
    if mode == "reorder":
        template.update(ability="application", kind="grammar_reorder", input_mode="reorder",
                        parts=["本を", "読む"], answer="本を読む")
    at = initial_at + timedelta(minutes=offset)
    learning.enroll(item(cid, title=suffix, abilities=[template["ability"]]), now=at)
    first = ready(learning, cid, at)
    assert learning.append_questions(template, now=at) == [template["id"]]
    learning.submit(template["id"], template["answer"], True, now=first)
    learning.finalize(template["id"], initial_rating, now=first)
    queued = {**template, "id": f"operation-review:{suffix}", **(queued_fields or {})}
    assert learning.append_questions(queued, now=queue_at) == [queued["id"]]
    return queued


@pytest.mark.parametrize("fields, expected", [
    ({}, "choice"),
    ({"audio_text": "本を読む。"}, "listen_choice"),
    ({"kind": "grammar_audio_meaning"}, None),
    ({"audio_only": True}, None),
    ({"input_mode": "reorder"}, "reorder"),
    ({"input_mode": "multi_cloze"}, "multi_cloze"),
    ({"input_mode": "text", "kind": "vocab_reading"}, "word_reading"),
    ({"input_mode": "text", "kind": "vocab_recall", "prompt": "妹", "practice": {
        "task_family": "kana_reading_recall", "scaffold": "retrieval", "reviewed": True,
        "schema_version": 1, "context_id": "sister", "background_ids": [],
        "target_spans": [{"start": 0, "end": 1, "quote": "妹"}],
    }}, "word_reading"),
    ({"input_mode": "text", "kind": "grammar_cloze", "task": "用假名补全句子。",
      "prompt": "本を読んで（　）。"}, "fill_gap"),
    ({"input_mode": "text", "kind": "grammar_transform",
      "task": "把「朝」换成「昨日」，写出改后的整句（注意助词）。"}, "write_sentence"),
    ({"input_mode": "text", "kind": "vocab_recall", "task": "写出这个词。"}, None),
])
def test_operation_classifies_controls_and_known_text_answer_scope(fields, expected):
    from kanamemory.course_operation_group import _operation

    assert _operation({**question(), **fields}) == expected


def test_native_operation_group_uses_real_mature_heads_without_rewriting_the_queue(tmp_path):
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import perform_course
    from kanamemory.course_line.model import Ask

    enabled_kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41)
    with StudyStore(tmp_path / "operation-groups", time_zone="UTC") as store:
        learning = LearningStore(store)
        first = _operation_review(learning, "first")
        bypassed = _operation_review(learning, "bypassed", mode="reorder", offset=1)
        similar = [_operation_review(learning, f"similar-{i}", offset=i + 2) for i in range(3)]
        remaining = _operation_review(learning, "remaining", offset=5)
        dispatched = []
        app = type("Native", (), {})()
        app.store, app.learning_store = store, learning
        app.learning_preferences = lambda: {"enabled": enabled_kinds}
        app.show_learning_question = dispatched.append
        rounds.enable(store)
        plan = rounds.begin(store)
        baseline = learning.current(enabled_kinds, now=now, fair_new=True)
        rounds.seal(store)
        assert baseline["question"]["id"] == first["id"]
        assert _grouped_course_head(app, baseline, now, None, scope=None, serve=None) is None
        assert plan.course_operations is None
        store.set_setting(SETTING, True)
        frozen = plan.course_order
        bypassed_unit = learning.get_unit(bypassed["target_id"], bypassed["ability"])

        for expected in [first, *similar]:
            with learning.read_operation(now=now) as read:
                baseline = learning.current(enabled_kinds, now=now, fair_new=True, projection=read)
                head = _grouped_course_head(app, baseline, now, read, scope=None, serve=None)
            assert head["question"]["id"] == expected["id"]
            perform_course(app, Ask(head))
            assert dispatched[-1] is head
            learning.submit(expected["id"], expected["answer"], True, now=now)
            learning.finalize(expected["id"], 3, now=now)
            plan.course_operations.complete(expected["id"])
            now += timedelta(seconds=5)
        assert plan.course_order == frozen
        assert learning.get_unit(bypassed["target_id"], bypassed["ability"]) == bypassed_unit
        assert plan.course_operations.deferred[bypassed["id"]] == 3
        assert learning.get_question(bypassed["id"])["status"] == "pending"
        assert learning.get_question(remaining["id"])["status"] == "pending"
        baseline = learning.current(enabled_kinds, now=now, fair_new=True)
        head = _grouped_course_head(app, baseline, now, None, scope=None, serve=None)
        assert head["question"]["id"] == bypassed["id"]


def test_native_operation_group_reduces_mode_switches_in_an_interleaved_round(tmp_path, monkeypatch):
    from time import perf_counter
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import decide_course, perform_course

    kinds = ["grammar_meaning", "grammar_reorder"]

    def run(grouping):
        now = START + timedelta(days=41)
        monkeypatch.setattr(domain, "utc_now", lambda: now)
        with StudyStore(tmp_path / f"switches-{grouping}", time_zone="UTC") as store:
            learning = LearningStore(store)
            due = [_operation_review(learning, str(i), mode="reorder" if i % 2 else "choice", offset=i)
                   for i in range(12)]
            app = SimpleNamespace(store=store, learning_store=learning,
                                  learning_preferences=lambda: {"enabled": kinds},
                                  continue_study_path=lambda: None, route_intro_batch=lambda *_: False,
                                  show_learning_question=lambda _: None)
            rounds.enable(store)
            plan = rounds.begin(store)
            store.set_setting(SETTING, grouping)
            learning.current(kinds, now=now, fair_new=True)
            rounds.seal(store)
            frozen = plan.course_order
            ids, modes = [], []
            elapsed = 0
            for _ in due:
                start = perf_counter()
                with learning.read_operation(now=now) as read:
                    original = learning.current(kinds, now=now, fair_new=True, projection=read)
                    preview = _grouped_course_head(app, original, now, read, scope=None, serve=None)
                    step = decide_course(app, restart_finished=False, selected_current=preview, projection=read)
                    assert preview is None or preview["question"]["id"] == step.current["question"]["id"]
                    perform_course(app, step)
                elapsed += perf_counter() - start
                current = step.current["question"]
                ids.append(current["id"])
                modes.append(current["input_mode"])
                learning.submit(current["id"], current["answer"], True, now=now)
                learning.finalize(current["id"], 3, now=now)
                plan.operation_sample.complete(current["id"], result=learning.get_question(current["id"])["result"])
                if plan.course_operations is not None:
                    plan.course_operations.complete(current["id"])
                now += timedelta(seconds=5)
            assert sorted(ids) == sorted(q["id"] for q in due)
            assert plan.course_order == frozen
            changes = sum(left != right for left, right in zip(modes, modes[1:]))
            assert plan.operation_sample.counts == {grouping: (12, 11, changes)}
            assert plan.operation_sample.responses == {
                (grouping, changed): (n, 0, 0, 0)
                for changed, n in ((False, 11 - changes), (True, changes)) if n}
            return changes, elapsed

    normal, normal_time = run(False)
    grouped, grouped_time = run(True)
    print(f"12 reviews: {normal} vs {grouped} switches; {normal_time * 1000:.2f} vs {grouped_time * 1000:.2f} ms")
    assert normal == 11
    assert grouped <= 5


def test_native_operation_group_resumes_the_shown_card_without_duplicate_exposure(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_line.answer import CourseAnswering
    from kanamemory.course_line.answer_model import AnswerSession
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import decide_course, perform_course
    from kanamemory.learning_runtime import leave_learning

    kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41)
    monkeypatch.setattr(domain, "utc_now", lambda: now)
    with StudyStore(tmp_path / "operation-resume", time_zone="UTC") as store:
        learning = LearningStore(store)
        anchor = _operation_review(learning, "anchor", mode="reorder")
        candidate = _operation_review(learning, "candidate", offset=1)
        exposures = []
        answering = CourseAnswering(learning, store, fair_new=None, early_submit=None, record_error=None)

        def show(head):
            before = store.read_revision()
            answering.presented(answering.begin(AnswerSession(), head))
            if store.read_revision() != before:
                exposures.append(head["question"]["id"])

        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds},
                              continue_study_path=lambda: None, route_intro_batch=lambda *_: False,
                              show_learning_question=show, show_home=lambda: None,
                              platform=SimpleNamespace(stop=lambda: None), back_stack=SimpleNamespace(pages=[]))
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        group = rounds.operation_group(store, create=True)
        group.operation, group.used = "choice", ("previous-target",)
        baseline = learning.current(kinds, now=now, fair_new=True)
        rounds.seal(store)
        assert baseline["question"]["id"] == anchor["id"]

        def preview_and_show():
            with learning.read_operation(now=now) as read:
                original = learning.current(kinds, now=now, fair_new=True, projection=read)
                assert original["question"]["id"] == anchor["id"]
                preview = _grouped_course_head(app, original, now, read, scope=None, serve=None)
                step = decide_course(app, restart_finished=False, selected_current=preview, projection=read)
                assert preview["question"]["id"] == step.current["question"]["id"] == candidate["id"]
                perform_course(app, step)
            return preview

        assert not preview_and_show()["operation_group_resume"]
        leave_learning(app)
        assert not group.used
        assert preview_and_show()["operation_group_resume"]
        assert exposures == [candidate["id"]]
        assert group.deferred == {anchor["id"]: 1}

        # An already displayed question that isn't the one being resumed is a boundary.
        group.interrupt()
        group.operation, group.used = "choice", ("previous-target",)
        grouped = _grouped_course_head(app, baseline, now, None, scope=None, serve=None)
        assert grouped["question"]["id"] == anchor["id"]


@pytest.mark.parametrize("trial,disable_at", [(False, None), (True, None), (True, "draft"), (True, "feedback")])
@pytest.mark.parametrize("mode", ["reorder", "fill_gap"])
def test_return_to_the_same_edited_review_and_its_unrated_feedback(learning_app, trial, disable_at, mode):
    """The promoted review stays resumable without moving it ahead in the frozen plan."""
    from kanamemory.answer_input import SETTING as KEYBOARD
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import decide_course, perform_course
    from kanamemory.learning_runtime import leave_learning

    app = learning_app
    now = app._test_clock[0] = START + timedelta(days=41)
    learning = app.learning_store
    other = _operation_review(learning, "other", offset=int(not trial))
    fields = (dict(choices=["本を", "読む"], prompt="请排成一句话。", task="排成一句话。")
              if mode == "reorder" else
              dict(input_mode="text", kind="grammar_cloze", choices=[], prompt="（　）です。",
                   task="用假名补全句子。", answer="カメラ"))
    q = _operation_review(learning, "editing", offset=int(trial), mode="reorder",
                          queued_fields=dict(fields, family="grammar", feedback="合成结果"))
    kinds = ["grammar_meaning", q["kind"]]
    app.store.set_setting("learning_preferences_v1", {"enabled": kinds})
    app.store.set_setting(SETTING, trial)
    rounds.enable(app.store)
    plan = rounds.begin(app.store)
    if trial:
        group = rounds.operation_group(app.store, create=True)
        group.operation, group.used = mode, ("previous-target",)
    learning.current(kinds, now=now, fair_new=True)
    rounds.seal(app.store)
    frozen = plan.course_order
    assert frozen == ((other["id"], q["id"]) if trial else (q["id"], other["id"]))

    def turn_off():
        from kanamemory.learning.service import LearningViewService
        LearningViewService(app.store, learning).set_group_course_operations(False)
        assert not group.used and group.pending.question_id == q["id"]

    def enter():
        with learning.read_operation(now=now) as read:
            original = learning.current(kinds, now=now, fair_new=True, projection=read)
            preview = _grouped_course_head(app, original, now, read, scope=None, serve=None)
            step = decide_course(app, restart_finished=False, selected_current=preview or original, projection=read)
            assert step.current["question"]["id"] == q["id"]
            perform_course(app, step)
        assert _cs.course_question(app)["id"] == q["id"] and plan.course_order == frozen

    enter()
    if trial:
        _cs.press(app, "为什么练这题")
        assert any("操作相同" in line for line in _cs.texts(app))
    if mode == "reorder":
        _cs.press(app, "本を")
        _cs.press(app, "読む")
        _cs.press(app, "撤回末项")
        stale = _cs.control(app, "撤回末项")
    else:
        _cs.press(app, "罗马音")
        _cs.type_into(_cs.answer_field(app), "kamera")
        _cs.press(app, "あいう")
        stale = _cs.control(app, "アイウ")
    app.flush_learning_draft()
    saved = learning.get_question(q["id"])["draft"]
    leave_learning(app)
    if disable_at == "draft":
        turn_off()
    app.store.set_setting(KEYBOARD, {"system_japanese": True})
    enter()
    _cs.press(app, "为什么练这题")
    assert any("输入已保留" in line for line in _cs.texts(app))
    stale.on_press(stale)
    assert learning.get_question(q["id"])["draft"] == saved
    if mode == "reorder":
        assert _cs.chosen_blocks(app) == ["本を"]
        _cs.press(app, "読む")
    else:
        assert _cs.answer_field(app).value == "kamera" and "カメラ" in _cs.texts(app)
    send = _cs.control(app, "提交")
    send.on_press(send)
    result = learning.get_question(q["id"])["result"]
    assert result["correct"]
    leave_learning(app)
    if disable_at == "feedback":
        turn_off()
    enter()
    assert app.page == "learning_feedback"
    send.on_press(send)
    assert learning.get_question(q["id"])["result"] == result
    assert not learning.get_question(other["id"])["draft"]
    if trial:
        assert group.deferred == {other["id"]: 1}
    app.continue_learning = lambda *args, **kwargs: setattr(app, "page", "home")
    save = _cs.control(app, "记住了")
    count = len(learning.history())
    save.on_press(save)
    save.on_press(save)
    assert len(learning.history()) == count + 1
    assert plan.course_order == frozen
    remaining = learning.current(kinds, now=now, fair_new=True)
    assert remaining["question"]["id"] == other["id"]
    if not trial or disable_at:
        assert _grouped_course_head(app, remaining, now, None, scope=None, serve=None) is None


@pytest.mark.parametrize("change", ["audio_lost", "kind_disabled", "suspended"])
def test_native_operation_group_revalidates_preview_when_inputs_change(tmp_path, monkeypatch, change):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import decide_course

    kinds = ["grammar_meaning", "grammar_reorder", "grammar_audio_meaning"]
    now = START + timedelta(days=41)
    monkeypatch.setattr(domain, "utc_now", lambda: now)
    with StudyStore(tmp_path / "audio-operation", time_zone="UTC") as store:
        learning = LearningStore(store)
        anchor = _operation_review(learning, "anchor", mode="reorder")
        audible = _operation_review(learning, "audible", offset=1, queued_fields={
            "kind": "grammar_audio_meaning", "audio_text": "今、本を読んでいます。", "prompt_visible": False,
        })
        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds},
                              continue_study_path=lambda: None, route_intro_batch=lambda *_: False,
                              platform=SimpleNamespace(tts_ready=True))
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        group = rounds.operation_group(store, create=True)
        group.operation, group.used = "listen_choice", ("previous-target",)
        baseline = learning.current(kinds, now=now, fair_new=True)
        rounds.seal(store)
        assert baseline["question"]["id"] == anchor["id"]
        preview = _grouped_course_head(app, baseline, now, None, scope=None, serve=None)
        assert preview["question"]["id"] == audible["id"]
        if change == "audio_lost":
            app.platform.tts_ready = False
        elif change == "kind_disabled":
            kinds.remove("grammar_audio_meaning")
        else:
            learning.set_suspended(audible["target_id"], audible["ability"], True)
        step = decide_course(app, restart_finished=False, selected_current=preview)
        assert step.current["question"]["id"] == anchor["id"]
        assert not step.current.get("operation_group_anchor_id")
        assert learning.get_question(audible["id"])["status"] == "pending"
        ungrouped = _grouped_course_head(app, step.current, now, None, scope=None, serve=None)
        assert ungrouped["question"]["id"] == anchor["id"]


def test_native_operation_group_yields_to_urgent_question_inserted_after_preview(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import decide_course

    kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41)
    monkeypatch.setattr(domain, "utc_now", lambda: now)
    with StudyStore(tmp_path / "operation-urgent", time_zone="UTC") as store:
        learning = LearningStore(store)
        anchor = _operation_review(learning, "anchor", mode="reorder")
        candidate = _operation_review(learning, "candidate", offset=1)
        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds},
                              continue_study_path=lambda: None, route_intro_batch=lambda *_: False)
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        group = rounds.operation_group(store, create=True)
        group.operation, group.used = "choice", ("previous-target",)
        learning.current(kinds, now=now, fair_new=True)
        rounds.seal(store)
        urgent = _operation_review(learning, "urgent", mode="reorder", initial_at=now - timedelta(hours=2),
                                   initial_rating=1, queue_at=now - timedelta(minutes=2))

        with learning.read_operation(now=now) as read:
            baseline = learning.current(kinds, now=now, fair_new=True, projection=read)
            assert baseline["question"]["id"] == anchor["id"]
            preview = _grouped_course_head(app, baseline, now, read, scope=None, serve=None)
            assert preview["question"]["id"] == candidate["id"]
            revision = store.read_revision()
            assert rounds.admit_course_question(store, urgent["id"], (2, 0))
            assert store.read_revision() == revision
            step = decide_course(app, restart_finished=False, selected_current=preview, projection=read)
            assert step.current["question"]["id"] == urgent["id"]
            assert not step.current.get("operation_group_anchor_id")


@pytest.mark.parametrize("supply", ["anchor_only", "last_allowed", "one_too_far"])
def test_operation_group_never_extends_lookahead_to_fill_the_group(tmp_path, supply):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import LOOKAHEAD, SETTING

    kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41)
    with StudyStore(tmp_path / "limited-supply", time_zone="UTC") as store:
        learning = LearningStore(store)
        anchor = _operation_review(learning, "anchor", mode="reorder")
        expected = anchor
        if supply != "anchor_only":
            position = LOOKAHEAD if supply == "last_allowed" else LOOKAHEAD + 1
            for offset in range(1, position):
                _operation_review(learning, f"unmatched-{offset}", mode="reorder", offset=offset)
            matching = _operation_review(learning, "matching", offset=position)
            if supply == "last_allowed":
                expected = matching
        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds})
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        group = rounds.operation_group(store, create=True)
        group.operation, group.used = "choice", ("previous-target",)
        baseline = learning.current(kinds, now=now, fair_new=True)
        rounds.seal(store)
        frozen, revision = rounds.frozen_course_ids(store), store.read_revision()
        assert baseline["question"]["id"] == anchor["id"]
        for _ in range(2):
            preview = _grouped_course_head(app, baseline, now, None, scope=None, serve=None)
            assert preview["question"]["id"] == expected["id"]
        assert not group.deferred and group.pending is None
        assert (rounds.frozen_course_ids(store), store.read_revision()) == (frozen, revision)


@pytest.mark.parametrize("change", ["pause", "focus", "focus_restored", "new_round", "draft"])
def test_native_operation_group_discards_a_preview_after_a_round_boundary(tmp_path, monkeypatch, change):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING
    from kanamemory.course_runtime import decide_course, perform_course

    kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41)
    monkeypatch.setattr(domain, "utc_now", lambda: now)
    with StudyStore(tmp_path / "operation-boundary", time_zone="UTC") as store:
        learning = LearningStore(store)
        anchor = _operation_review(learning, "first", mode="reorder")
        candidate = _operation_review(learning, "second", offset=1)
        shown = []
        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds},
                              continue_study_path=lambda: None, route_intro_batch=lambda *_: False,
                              show_learning_question=shown.append)
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        group = rounds.operation_group(store, create=True)
        group.operation, group.used = "choice", ("previous-target",)
        baseline = learning.current(kinds, now=now, fair_new=True)
        rounds.seal(store)
        frozen = rounds.frozen_course_ids(store)
        units = [learning.get_unit(q["target_id"], q["ability"]) for q in (anchor, candidate)]
        with learning.read_operation(now=now) as read:
            preview = _grouped_course_head(app, baseline, now, read, scope=None, serve=None)
            assert preview["question"]["id"] == candidate["id"]
            revision = store.read_revision()
            if change == "pause":
                rounds.interrupt_operations(store, keep_pending=True)
            elif change.startswith("focus"):
                scope = {anchor["target_id"]}
                changed = _grouped_course_head(app, baseline, now, read, scope=scope, serve=None)
                assert changed["question"]["id"] == anchor["id"]
                if change == "focus_restored":
                    _grouped_course_head(app, baseline, now, read, scope=None, serve=None)
            elif change == "new_round":
                rounds.restart(store)
                learning.current(kinds, now=now, fair_new=True)
                rounds.seal(store)
                group = rounds.operation_group(store, create=True)
                group.operation, group.used = "choice", ("previous-target",)
            else:
                learning.save_draft(candidate["id"], {"answer": "入力済み"})
            if change != "draft":
                assert store.read_revision() == revision
            assert rounds.frozen_course_ids(store) == frozen
            step = decide_course(app, restart_finished=False, selected_current=preview, projection=read)
            assert not step.current.get("operation_group_anchor_id")
            perform_course(app, step)
        assert len(shown) == 1 and not group.deferred
        assert shown[0]["question"]["id"] == anchor["id"]
        pending = learning.get_question(candidate["id"])
        assert pending["status"] == "pending"
        if change == "draft":
            assert pending["draft"]["answer"] == "入力済み"
        assert rounds.frozen_course_ids(store) == frozen
        assert [learning.get_unit(q["target_id"], q["ability"]) for q in (anchor, candidate)] == units


@pytest.mark.parametrize("obstacle", ["focus", "due_distance", "started_draft", "different_line"])
def test_native_operation_group_stops_at_real_dispatch_boundaries(tmp_path, obstacle):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING

    kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41)
    with StudyStore(tmp_path / "operation-boundary", time_zone="UTC") as store:
        learning = LearningStore(store)
        anchor = _operation_review(learning, "anchor", mode="reorder")
        candidate = _operation_review(learning, "candidate", offset=16 if obstacle == "due_distance" else 1)
        if obstacle == "started_draft":
            learning.save_draft(candidate["id"], {"answer": "入力済み"})
        if obstacle == "different_line":
            # Expressions share the word line even though they use grammar question kinds.
            row = store._db.execute("SELECT content_json FROM learning_content WHERE content_id=?",
                                    (candidate["target_id"],)).fetchone()
            updated = {**json.loads(row[0]), "domain": "expression"}
            with store._db:
                store._db.execute("UPDATE learning_content SET content_json=? WHERE content_id=?",
                                  (json.dumps(updated), candidate["target_id"]))
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        scope = frozenset({anchor["target_id"]}) if obstacle == "focus" else None
        group = rounds.operation_group(store, create=True)
        group.scope, group.operation, group.used = scope, "choice", ("previous-target",)
        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds})
        original = learning.current(kinds, now=now, fair_new=True, scope_content_ids=scope)
        rounds.seal(store)
        grouped = _grouped_course_head(app, original, now, None, scope=scope, serve=None)
        if obstacle == "started_draft":
            assert original["question"]["id"] == candidate["id"]
            assert grouped is None and not group.used
        else:
            assert original["question"]["id"] == anchor["id"]
            assert grouped["question"]["id"] == anchor["id"]
        assert group.deferred == {}


@pytest.mark.parametrize("rating, event_age", [(1, timedelta(hours=2)), (4, timedelta(days=3))])
def test_native_operation_group_yields_to_due_learning_steps_and_recent_reviews(tmp_path, rating, event_age):
    from types import SimpleNamespace
    from kanamemory.continue_runtime import _grouped_course_head
    from kanamemory.course_operation_group import SETTING

    kinds = ["grammar_meaning", "grammar_reorder"]
    now = START + timedelta(days=41, hours=1)
    with StudyStore(tmp_path / "operation-priority", time_zone="UTC") as store:
        learning = LearningStore(store)
        _operation_review(learning, "older-choice")
        protected = _operation_review(learning, "protected", mode="reorder", initial_at=now - event_age,
                                      initial_rating=rating, queue_at=now - timedelta(minutes=2))
        rounds.enable(store)
        rounds.begin(store)
        store.set_setting(SETTING, True)
        group = rounds.operation_group(store, create=True)
        group.operation, group.used = "choice", ("earlier-target",)
        app = SimpleNamespace(store=store, learning_store=learning, learning_preferences=lambda: {"enabled": kinds})
        original = learning.current(kinds, now=now, fair_new=True)
        rounds.seal(store)
        assert original["question"]["id"] == protected["id"]
        assert original["dispatch_priority"][0] == (2 if rating == 1 else 3)
        assert original["recent_unit"] is True
        assert _grouped_course_head(app, original, now, None, scope=None, serve=None) is None
        assert group.used == ()


def test_control_explanation_counts_only_offered_second_questions_once_in_their_sitting(learning_app):
    from kanamemory.course_answer_runtime import instruction_tracker
    from kanamemory.course_operation_group import Review
    from support.fake_ui import descendants
    app = learning_app
    rounds.enable(app.store)
    rounds.begin(app.store)
    sample = rounds.operation_sample(app.store, create=True)

    def show(qid, operation="choice", trial=True):
        sample.show(Review(qid, "lesson", operation, "word", 0), trial)
        return instruction_tracker(app, qid)

    show("first")(True)
    sample.complete("first")
    assert not sample.instructions
    old = show("opened")
    old(False)
    old(True)
    old(True)
    show("opened")(False)
    sample.complete("opened")
    sample.complete("opened")
    assert sample.instructions == {(True, False): (1, 1)}
    show("anchor")
    sample.complete("anchor")
    show("unopened")(False)
    old(True)
    sample.complete("unopened")
    show("no-button")
    sample.complete("no-button")
    show("switch", "reorder")(True)
    sample.complete("switch")
    show("interrupted", "reorder")(True)
    sample.interrupt()
    show("off", trial=False)(True)
    sample.complete("off")
    show("switch-off", "multi_cloze", False)(False)
    sample.complete("switch-off")
    assert sample.instructions == {(True, False): (1, 2), (True, True): (1, 1), (False, True): (0, 1)}
    assert "switch-off" not in repr(sample)
    rounds.mark_finished(app.store)
    before = app.store.read_revision()
    app.show_learning_settings()
    more = next(w for w in descendants(app.body) if w.text == "本轮操作切换")
    more.on_press(more)
    labels = [w.text for w in descendants(app.body)]
    assert "继续同操作 · 展开「怎么答」1/2 题" in labels
    assert "换操作后 · 展开「怎么答」1/1 题" in labels
    assert "换操作后 · 展开「怎么答」0/1 题" in labels
    assert app.store.read_revision() == before
    rounds.begin(app.store, restart_finished=True)
    fresh = rounds.operation_sample(app.store, create=True)
    fresh.show(Review("opened", "lesson", "choice", "word", 0), True)
    old(True)
    assert fresh.help_opened is None and not fresh.instructions


def test_operation_responses_keep_help_reveal_and_unassisted_answers_separate_in_settings(learning_app):
    from kanamemory.course_operation_group import Review
    from support.fake_ui import descendants

    app = learning_app
    rounds.enable(app.store)
    rounds.begin(app.store)
    sample = rounds.operation_sample(app.store, create=True)
    right = dict(outcome="correct", correct=True, assisted=False, presentation={}, answered_text="private response")
    wrong = dict(right, outcome="incorrect", correct=False)

    def finish(key, operation, result, *, trial=True):
        sample.show(Review(key, key, operation, "grammar", 0), trial)
        sample.complete(key, result=result)

    finish("anchor", "choice", right)
    finish("unassisted", "choice", wrong)
    finish("help", "choice", dict(right, assisted=True))
    finish("reveal", "reorder", dict(wrong, outcome="revealed", revealed=True, assisted=True))
    finish("translate", "choice", dict(right, presentation={"translation_opened": True}))
    finish("audio", "listen_choice", dict(right, presentation={"audio_used": True, "options_before_audio": True}))
    finish("heard", "listen_choice", dict(right, presentation={"audio_used": True, "options_before_audio": False}))
    finish("after", "choice", right, trial=False)
    finish("other", "reorder", right, trial=False)
    assert sample.responses == {(True, False): (1, 1, 1, 0), (True, True): (0, 0, 2, 1),
                                (False, True): (1, 0, 0, 0)}
    assert "private response" not in repr(sample)
    rounds.mark_finished(app.store)
    before = app.store.read_revision()
    app.show_learning_settings()
    def labels():
        return [w.text for w in descendants(app.body)]
    assert not any("继续同操作" in line for line in labels())
    more = next(w for w in descendants(app.body) if w.text == "本轮操作切换")
    more.on_press(more)
    assert "继续同操作 · 未用提示答对 1/2 题，用提示 1 题" in labels()
    assert "换操作后 · 用提示 2 题，看答案 1 题" in labels()
    assert "换操作后 · 未用提示答对 1/1 题" in labels()
    assert "private response" not in str(labels())
    assert app.store.read_revision() == before
    more.on_press(more)
    assert not any("继续同操作" in line for line in labels())
    rounds.begin(app.store, restart_finished=True)
    assert rounds.operation_sample(app.store, create=True).responses == {}


@pytest.mark.parametrize("change", [
    {"presentation": None}, {"outcome": "device_failure"}, {"outcome": "unresolved"},
    {"assisted": None}, {"initial_diagnostic": True}, {"correct": False},
    {"presentation": {"audio_used": False, "options_before_audio": True}},
    {"presentation": {"audio_used": True}},
])
def test_operation_comparison_excludes_uncertain_results_without_destroying_switch_counts(change):
    from kanamemory.course_operation_group import OperationSample, Review
    sample = OperationSample()
    sample.show(Review("1", "a", "choice", "grammar", 0), False)
    sample.complete("1")
    sample.show(Review("2", "b", "listen_choice", "word", 0), False)
    right = dict(outcome="correct", correct=True, assisted=False,
                 presentation={"audio_used": True, "options_before_audio": False})
    sample.complete("2", result=dict(right, **change))
    assert sample.counts == {False: (2, 1, 1)} and not sample.responses
    sample.complete("2", result=right)
    assert not sample.responses and sample.previous is None


def test_operation_comparison_only_counts_adjacent_finished_questions_and_resets(learning_app):
    from kanamemory.course_operation_group import Review
    from support.fake_ui import descendants

    app = learning_app
    rounds.enable(app.store)
    rounds.begin(app.store)
    sample = rounds.operation_sample(app.store, create=True)
    def complete(key, op, trial):
        row = Review(key, key, op, "grammar", 0)
        sample.show(row, trial)
        sample.show(row, trial)
        sample.complete(key)

    complete("one", "choice", False)
    complete("two", "reorder", False)
    sample.show(Review("abandoned", "x", "choice", "grammar", 0), False)
    rounds.interrupt_operations(app.store, keep_pending=True)
    sample.complete("abandoned")
    complete("three", "choice", False)
    complete("four", "reorder", True)
    complete("five", "reorder", True)
    assert sample.counts == {False: (3, 1, 1), True: (2, 1, 0)}
    rounds.mark_finished(app.store)
    app.show_learning_settings()
    def labels():
        return [w.text for w in descendants(app.body)]
    assert not any("相邻题" in label for label in labels())
    more = next(w for w in descendants(app.body) if w.text == "本轮操作切换")
    more.on_press(more)
    assert "关闭时完成 3 题，1 对相邻题中切换 1 次。" in labels()
    assert "开启时完成 2 题，1 对相邻题中切换 0 次。" in labels()
    more.on_press(more)
    assert not any("相邻题" in label for label in labels())
    rounds.begin(app.store, restart_finished=True)
    assert rounds.operation_sample(app.store) is None


def test_operation_switch_from_an_earlier_drawing_is_ignored(learning_app):
    from kanamemory.course_operation_group import enabled
    from support.fake_ui import descendants

    app = learning_app
    def draw():
        app.show_learning_settings()
        return next(w for w in descendants(app.body) if w.text == "相同操作连续练习（试用）")

    old, current = draw(), draw()
    old.value = True
    old.on_change(old)
    assert not enabled(app.store)
    current.value = True
    current.on_change(current)
    assert enabled(app.store)
    app.page = "home"
    current.value = False
    current.on_change(current)
    assert enabled(app.store)


def test_operation_group_switch_defaults_off_and_backup_keeps_only_the_preference(learning_app, tmp_path):
    from kanamemory.course_operation_group import enabled
    from kanamemory.practice_setup.service import PracticeSetupService
    from support.fake_ui import descendants

    app = learning_app
    assert not enabled(app.store)
    app.show_learning_settings()
    switch = next(w for w in descendants(app.body) if w.text == "相同操作连续练习（试用）")
    assert switch.value is False
    switch.value = True
    switch.on_change(switch)
    assert enabled(app.store)
    rounds.enable(app.store)
    rounds.begin(app.store)
    group = rounds.operation_group(app.store, create=True)
    group.operation, group.used = "choice", ("test-target",)
    setup = PracticeSetupService(app.store, app.repo)
    setup.set_practice_lane("word_romaji")
    setup.set_practice_lane("main")
    assert not group.used
    group.operation, group.used = "choice", ("before-backup",)
    switch.on_change(switch)
    switch.value = None
    switch.on_change(switch)
    assert enabled(app.store) and group.used == ("before-backup",)
    payload = export_backup(app.store)
    with StudyStore(tmp_path / "restored-operation-setting", time_zone="UTC") as target:
        LearningStore(target)
        import_backup(target, payload)
        assert enabled(target) and rounds.operation_group(target) is None and rounds.operation_sample(target) is None
    switch.value = False
    switch.on_change(switch)
    assert not enabled(app.store) and not group.used


def test_protected_native_draft_captures_whole_round_and_preserves_remaining_instances(tmp_path):
    with StudyStore(tmp_path / 'native-fixed', time_zone='UTC') as store:
        LearningStore(store)
        a = Question('kana-3042', 'kana_romaji', 'hiragana', 'あ', 'a')
        b = Question('kana-3044', 'kana_romaji', 'hiragana', 'い', 'i')
        sid = store.start_session([a, b, a], now=NOW)
        store.save_session_progress(sid, 0, state={'page': 'question', 'romaji_answer': 'a'})
        rounds.enable(store)
        plan = rounds.begin(store)
        protected = store.prepare_next_question(sid, now=NOW)
        assert protected['state']['romaji_answer'] == 'a'
        assert len(plan.native_orders[sid]) == 3
        rounds.seal(store)
        store.save_session_progress(sid, 1, state={})
        next_head = store.prepare_next_question(sid, now=NOW)
        assert [q.content_id for q in next_head['questions'][1:]] == [b.content_id, a.content_id]
        assert next_head['question_index'] == 1
        assert rows(store, 'review_event') == []


def rows(store, table):
    return [tuple(row) for row in store._db.execute('SELECT * FROM ' + table + ' ORDER BY rowid')]


def course(store, suffix, *, kind='grammar_meaning', now=NOW):
    learning = LearningStore(store)
    cid, qid = 'grammar:round_lifecycle:' + suffix, 'round-question:' + suffix
    ability = 'application' if kind == 'grammar_cloze' else 'understanding'
    learning.enroll(item(cid, title='合成轮次', abilities=[ability]), now=now - timedelta(minutes=5))
    ready(learning, cid, when=now - timedelta(minutes=5))
    snapshot = question(cid, qid, kind=kind, ability=ability, family='grammar',
                        feedback='合成结果', choices=['正在读书', '已经结束'])
    assert learning.append_questions(snapshot, now=now) == [qid]
    return learning, snapshot


def startup(store, *, now=NOW):
    """The explicit archive/enable sequence used by production app startup."""
    summary = archive_previous_rounds(store, now=now)
    rounds.enable(store)
    return summary


def test_controller_home_resume_keeps_initial_order_when_other_draft_priority_changes(path_app):
    app = path_app
    now = app._test_clock[0]
    learning, first = course(app.store, 'home-first', now=now)
    _, second = course(app.store, 'home-second', now=now)
    app.store.set_setting('learning_preferences_v1', {'enabled': ['grammar_meaning']})
    rounds.enable(app.store)
    app.continue_study_path()
    assert app.page == 'learning_question'
    assert _cs.course_question(app)['id'] == first['id']
    plan = rounds.begin(app.store)
    initial = plan.course_order
    assert initial == (first['id'], second['id'])
    learning.save_draft(second['id'], {'answer': '后来开始的草稿'})
    before = rows(app.store, 'learning_question')
    home(app)
    app.continue_study_path()
    assert rounds.begin(app.store) is plan
    assert plan.course_order == initial
    assert _cs.course_question(app)['id'] == first['id']
    assert rows(app.store, 'learning_question') == before
    assert rows(app.store, 'learning_event') == []


def test_new_store_startup_archives_old_draft_and_reissues_new_question_id(tmp_path):
    directory = tmp_path / 'restart'
    with StudyStore(directory, time_zone='UTC') as store:
        learning, original = course(store, 'restart')
        rounds.enable(store)
        first_run = rounds.begin(store).run_id
        assert learning.current(['grammar_meaning'], now=NOW)['question']['id'] == original['id']
        rounds.seal(store)
        learning.save_draft(original['id'], {'answer': '原始未提交草稿'})
        before_units = rows(store, 'learning_unit')
    with StudyStore(directory, time_zone='UTC') as store:
        learning = LearningStore(store)
        # A worker connection alone does not archive anything or create a round.
        assert not rounds.active(store)
        assert learning.get_question(original['id'])['status'] == 'pending'
        assert startup(store)['course'] == 1
        assert rounds.begin(store).run_id != first_run
        receipt = archived_question(store, original['id'])
        assert receipt['evidence']['draft'] == {'answer': '原始未提交草稿'}
        assert receipt['evidence']['result'] is None
        added = learning.append_questions(original, now=NOW)
        assert len(added) == 1 and added[0].startswith(original['id'] + ':round:')
        assert learning.append_questions(original, now=NOW) == []
        assert learning.current(['grammar_meaning'], now=NOW)['question']['id'] == added[0]
        assert rows(store, 'learning_unit') == before_units
        assert rows(store, 'learning_event') == []


def test_confirmed_native_and_course_reviews_survive_restart_without_reapplication(tmp_path):
    directory = tmp_path / 'confirmed'
    with StudyStore(directory, time_zone='UTC') as store:
        learning, q = course(store, 'confirmed')
        learning.submit(q['id'], q['answer'], True, outcome='correct', now=NOW)
        learning.finalize(q['id'], 3, now=NOW)
        sid = store.start_session([Question('kana-3042', 'kana_romaji', 'hiragana', 'あ', 'a')], now=NOW)
        store.save_session_progress(sid, 0)
        store.record_review('kana-3042', 'kana_romaji', 'hiragana', 3, session_id=sid,
                            question_index=0, answered_text='a', outcome='correct', now=NOW)
        before = {name: rows(store, name) for name in ('learning_unit', 'learning_event',
                  'review_event', 'session_answer', 'study_card')}
    with StudyStore(directory, time_zone='UTC') as store:
        learning = LearningStore(store)
        startup(store)
        learning.finalize(q['id'], 3, now=NOW + timedelta(hours=1))
        startup(store, now=NOW + timedelta(hours=1))
        for name, original_rows in before.items():
            assert rows(store, name) == original_rows, name
        assert archived_question(store, q['id']) is None
        assert archived_attempts(store) == []


def test_submitted_unrated_answer_archives_as_evidence_without_a_review(tmp_path):
    directory = tmp_path / 'unrated'
    with StudyStore(directory, time_zone='UTC') as store:
        learning, q = course(store, 'unrated')
        learning.save_draft(q['id'], {'answer': '错误原回答'})
        result = learning.submit(q['id'], '错误原回答', False, outcome='incorrect', now=NOW)
        units = rows(store, 'learning_unit')
        assert rows(store, 'learning_event') == []
    with StudyStore(directory, time_zone='UTC') as store:
        LearningStore(store)
        startup(store)
        attempts = archived_attempts(store)
        assert len(attempts) == 1
        assert attempts[0]['answered_text'] == '错误原回答'
        assert attempts[0]['result'] == result
        assert attempts[0]['correct'] is False and attempts[0]['outcome'] == 'incorrect'
        assert attempts[0]['rating'] is None and attempts[0]['scheduled'] is False
        assert rows(store, 'learning_unit') == units
        assert rows(store, 'learning_event') == []
        startup(store)
        assert archived_attempts(store) == attempts


def test_archived_evidence_backup_roundtrip_and_tamper_rejection(tmp_path):
    with StudyStore(tmp_path / 'source', time_zone='UTC') as source, StudyStore(
            tmp_path / 'restored', time_zone='UTC') as target:
        learning, q = course(source, 'backup')
        learning.submit(q['id'], q['answer'], True, outcome='correct', now=NOW)
        startup(source)
        payload = export_backup(source)
        inspect_backup(target, payload)
        import_backup(target, payload)
        LearningStore(target)
        assert archived_attempts(target) == archived_attempts(source)
        assert rows(target, 'learning_unit') == rows(source, 'learning_unit')
        assert rows(target, 'learning_event') == []
        before = rows(target, 'app_setting')
        key = source._db.execute('SELECT key FROM app_setting WHERE key GLOB ?',
                                 (COURSE_PREFIX + '*',)).fetchone()[0]
        receipt = archived_question(source, q['id'])
        receipt['evidence']['result']['answered_text'] = '篡改后的回答'
        source.set_setting(key, receipt)
        with pytest.raises(ValueError):
            inspect_backup(target, export_backup(source))
        assert rows(target, 'app_setting') == before


def test_explicit_extended_round_admits_late_question_but_home_resume_does_not(tmp_path):
    with StudyStore(tmp_path / 'append', time_zone='UTC') as store:
        learning, first = course(store, 'append-first')
        rounds.enable(store)
        plan = rounds.begin(store)
        assert learning.current(['grammar_meaning'], now=NOW)['question']['id'] == first['id']
        rounds.seal(store)
        _, late = course(store, 'append-late')
        assert learning.current(['grammar_meaning'], now=NOW)['question']['id'] == first['id']
        assert late['id'] not in plan.course_order
        learning.submit(first['id'], first['answer'], True, outcome='correct', now=NOW)
        learning.finalize(first['id'], 3, now=NOW)
        assert learning.current(['grammar_meaning'], now=NOW) is None
        assert rounds.begin(store) is plan
        second = rounds.restart(store)
        assert second.run_id != plan.run_id
        assert learning.current(['grammar_meaning'], now=NOW)['question']['id'] == late['id']


def test_sealed_course_order_still_honors_live_kind_and_suspension_gates(tmp_path):
    with StudyStore(tmp_path / 'settings', time_zone='UTC') as store:
        learning, first = course(store, 'settings-first')
        _, second = course(store, 'settings-second', kind='grammar_cloze')
        rounds.enable(store)
        rounds.begin(store)
        assert learning.current(['grammar_meaning', 'grammar_cloze'], now=NOW)['question']['id'] == first['id']
        rounds.seal(store)
        units = rows(store, 'learning_unit')
        assert learning.current(['grammar_cloze'], now=NOW)['question']['id'] == second['id']
        assert learning.current([], now=NOW)['type'] == 'disabled'
        learning.set_suspended(second['target_id'], 'application', True)
        blocked = learning.current(['grammar_cloze'], now=NOW)
        assert blocked is None or blocked['type'] != 'question'
        learning.set_suspended(second['target_id'], 'application', False)
        assert learning.current(['grammar_meaning'], now=NOW)['question']['id'] == first['id']
        assert rows(store, 'learning_unit') == units
        assert rows(store, 'learning_event') == []


def test_native_feedback_is_durable_before_navigation_and_lanes_restart_independently(path_app, monkeypatch):
    app = path_app
    store, directory = app.store, app.store.data_dir
    now = app._test_clock[0]
    monkeypatch.setattr(domain, 'utc_now', lambda: now)
    main = Question('kana-3042', 'kana_romaji', 'hiragana', 'あ', 'a')
    sid = store.start_session([main], now=now)
    store.save_session_progress(sid, 0)
    word = Question('word:round-test', 'word_meaning_kana', 'hiragana', '水', 'みず',
                    metadata={'word_romaji_drill': True})
    word_sid = store.start_session([word], now=now)
    store.save_session_progress(word_sid, 0, state={'word_answer': 'み'})
    _ks.set_session_id(app, sid)
    _ks.set_questions(app, store.get_session_questions(sid))
    _ks.set_question_index(app, 0)
    _ks.set_session_right(app, 0)
    _ks.set_question(app, _ks.questions(app)[0])
    app.page = 'question'
    _ks.set_question_audio_ok(app, True)
    _ks.set_answer_revealed(app, False)
    _ks.set_answer_submitted_at(app, None)
    app._checkpoint = MethodType(KanaMemory._checkpoint, app)
    app.check_answer('wrong')
    assert app.page == 'feedback'
    checkpoint = store.load_session_progress(lane='main')['state']
    # No home/navigation call has occurred: check_answer itself must persist.
    assert checkpoint['feedback_pending'] is True
    assert checkpoint['answered_text'] == 'wrong' and checkpoint['answer_correct'] is False
    assert store.load_session_progress(lane='word_romaji')['state'] == {'word_answer': 'み'}
    before = {name: rows(store, name) for name in ('study_card', 'review_event',
              'session_answer', 'practice_attempt')}
    store.close()
    with StudyStore(directory, time_zone='UTC') as reopened:
        LearningStore(reopened)
        assert startup(reopened, now=now)['native'] == 2
        assert reopened.load_session_progress(lane='main') is None
        assert reopened.load_session_progress(lane='word_romaji') is None
        attempts = archived_attempts(reopened)
        assert len(attempts) == 1 and attempts[0]['answered_text'] == 'wrong'
        assert attempts[0]['rating'] is None and not attempts[0]['scheduled']
        assert attempts[0]['correct'] is False
        for name, original_rows in before.items():
            assert rows(reopened, name) == original_rows
        second = reopened.start_session([main], now=now)
        reopened.save_session_progress(second, 0)
        second_word = reopened.start_session([word], now=now)
        reopened.save_session_progress(second_word, 0)
        assert second != sid and second_word != word_sid
        assert reopened.load_session_progress(lane='main')['session_id'] == second
        assert reopened.load_session_progress(lane='word_romaji')['session_id'] == second_word
        assert reopened.load_session_progress(lane='main')['state'] == {}
        assert reopened.load_session_progress(lane='word_romaji')['state'] == {}
        inspect_backup(reopened, export_backup(reopened))
