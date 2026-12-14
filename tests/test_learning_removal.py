"""Atomic study-path item removal, cascade-dependent toggle, backup integrity, and exit confirmation."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import sqlite3
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kanamemory import app as app_module
from kanamemory import ui_components as component_ui
from kanamemory.admission import display as add_display
from kanamemory.admission.assembly import StoreAdmission
from kanamemory.admission.model import AddInputs
from kanamemory.app import KanaMemory
from kanamemory.content import ContentRepository
from kanamemory.content_pack import lexicon_path
from kanamemory.domain import Question, StudyStore
from kanamemory.learning_store import LearningStore
from kanamemory.navigation import PageState
from kanamemory.study_path import StudyPathService
from kanamemory.study_path_selection import StudyPathSelection
from kanamemory.tree_checkbox import update_tree_checkbox
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.demo_runtime import demo_if_unbundled  # noqa: F401
from support.fake_ui import View, descendants
from support.learning_fixtures import learning_app  # noqa: F401
from support.study_path_service_support import lesson as synthetic_lesson

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def _make_lesson(cid: str, title: str, *, depends_on: list[str] | None = None, family: str = "grammar") -> dict:
    lesson = synthetic_lesson(cid, depends_on or ())
    lesson["family"] = family
    lesson["title"] = title
    lesson["abilities"] = ["understanding"]
    kind = "grammar_choice" if family == "grammar" else "vocab_choice"
    lesson["question_templates"] = {
        kind: [
            {
                "id": f"q:{cid}",
                "ability": "understanding",
                "kind": kind,
                "prompt": f"请选择 {title} 的意思",
                "answer": title,
                "choices": [title, "其他一", "其他二"],
                "accepted_answers": [title],
                "explanation": f"{title} 的说明",
            }
        ]
    }
    return lesson


def _complete_lesson_review(learning: LearningStore, cid: str, now: datetime) -> None:
    """Drive a lesson through intro/guide and one formal independent review so FSRS + evidence exist."""
    item = learning.get_item(cid)
    assert item is not None
    kind = next(iter(item["question_templates"]))
    q = item["question_templates"][kind][0]
    snapshot = {
        "id": f"qs:{cid}",
        "target_id": cid,
        "revision": item["revision"],
        "ability": "understanding",
        "kind": q["kind"],
        "prompt": q["prompt"],
        "answer": q["answer"],
        "choices": list(q["choices"]),
        "accepted_answers": list(q["accepted_answers"]),
        "explanation": q["explanation"],
        "guided": False,
        "input_mode": "choice",
    }
    learning.advance_instruction(cid, "intro_done", now=now)
    learning.advance_instruction(cid, "guide_correct", now=now, skip_guide=True)
    learning.append_questions([snapshot], now=now)
    later = now + timedelta(minutes=2)
    learning.submit(snapshot["id"], snapshot["answer"], True, now=later)
    learning.finalize(snapshot["id"], 3, now=later)


def _build_chain_service(tmp_path):
    repo = ContentRepository(lexicon_path())
    orig_kana_list = repo.kana_list
    if not any(r.get("category") == "historical_kana" for r in orig_kana_list()):
        extra_ref = {
            "id": "kana-wi-ref",
            "hiragana": "ゐ",
            "katakana": "",
            "romaji": "wi",
            "category": "historical_kana",
        }
        repo.kana_list = lambda: [*orig_kana_list(), extra_ref]
    store = StudyStore(tmp_path / "learner", time_zone="UTC")
    learning = LearningStore(store)
    catalogue = [
        _make_lesson("grammar:chain:a", "基础A"),
        _make_lesson("grammar:chain:b", "进阶B", depends_on=["grammar:chain:a"]),
        _make_lesson("grammar:chain:c", "高阶C", depends_on=["grammar:chain:b"]),
        _make_lesson("word:chain:d", "独立词D", family="word"),
    ]
    service = StudyPathService(repo, store, learning, catalogue=catalogue)
    return repo, store, learning, service


def _assert_backup_roundtrip(store: StudyStore, tmp_path, name: str) -> None:
    assert store._db.execute("PRAGMA foreign_key_check").fetchall() == []
    blob = store.export_backup()
    with StudyStore(tmp_path / f"restored_{name}", time_zone="UTC") as restored:
        LearningStore(restored)
        restored.import_backup(blob)
        assert restored._db.execute("PRAGMA foreign_key_check").fetchall() == []


# ------------------------------------------------------------------ 1. DB purge + cascade + backup roundtrip


def test_remove_course_entries_purges_records_respects_cascade_and_passes_backup_roundtrip(tmp_path):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        e_b = service.learning_entries["grammar:chain:b"]
        e_c = service.learning_entries["grammar:chain:c"]
        e_d = service.learning_entries["word:chain:d"]

        service.add_entries([e_c, e_d], start_learning=True)
        for cid in ("grammar:chain:a", "grammar:chain:b", "grammar:chain:c", "word:chain:d"):
            _complete_lesson_review(learning, cid, NOW)

        # Preview without cascade: detects transitive dependents B and C, removes only A.
        prev_no_cascade = service.preview_removal([e_a], cascade_dependents=False)
        assert prev_no_cascade["direct_entry_ids"] == [e_a]
        assert prev_no_cascade["dependent_entry_ids"] == [e_b, e_c]
        assert prev_no_cascade["entry_ids"] == [e_a]
        assert prev_no_cascade["total_count"] == 1

        # Preview with cascade: includes A, B, C, but never unrelated D.
        prev_cascade = service.preview_removal([e_a], cascade_dependents=True)
        assert prev_cascade["entry_ids"] == [e_a, e_b, e_c]
        assert prev_cascade["total_count"] == 3

        # Remove ONLY A (cascade=False): A is completely purged; B, C, D remain intact.
        removed = service.remove_entries([e_a], cascade_dependents=False)
        assert removed["removed_entry_ids"] == [e_a]
        assert removed["removed_learning"] == ["grammar:chain:a"]
        assert learning.get_item("grammar:chain:a") is None
        assert learning.get_item("grammar:chain:b") is not None
        assert learning.get_item("grammar:chain:c") is not None
        assert learning.get_item("word:chain:d") is not None

        rebuilt = StudyPathService(repo, store, learning, catalogue=list(service._base_items.values()))
        states = rebuilt._entry_states()
        assert states[e_a] == "new"
        assert states[e_b] != "new" and states[e_c] != "new" and states[e_d] != "new"
        assert e_a not in rebuilt._state()["reserved_entries"]

        # Full backup export + restore validation must pass cleanly.
        _assert_backup_roundtrip(store, tmp_path, "no_cascade")

        # Re-enrolling A starts fresh with stage="intro" and review_count=0.
        rebuilt.add_entries([e_a], start_learning=True)
        fresh_a = learning.get_item("grammar:chain:a")
        assert fresh_a is not None
        assert fresh_a["stage"] == "intro"
        assert all(u["review_count"] == 0 for u in fresh_a["units"])

        # Now remove A WITH cascade=True: A, B, C are all purged; D stays intact.
        removed_all = rebuilt.remove_entries([e_a], cascade_dependents=True)
        assert set(removed_all["removed_entry_ids"]) == {e_a, e_b, e_c}
        assert learning.get_item("grammar:chain:a") is None
        assert learning.get_item("grammar:chain:b") is None
        assert learning.get_item("grammar:chain:c") is None
        assert learning.get_item("word:chain:d") is not None
        _assert_backup_roundtrip(store, tmp_path, "cascade")
    finally:
        store.close()
        repo.close()


def test_remove_single_kana_and_reference_from_shared_session_preserves_other_kana_and_backup(tmp_path):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        kana_entries = [e for e in service.entries.values() if e["kind"] == "kana" and e.get("script") == "hiragana"]
        ref_entries = [e for e in service.entries.values() if e["kind"] == "reference"]
        assert len(kana_entries) >= 2 and len(ref_entries) >= 1
        k1, k2 = kana_entries[0], kana_entries[1]
        ref1 = ref_entries[0]

        service.add_entries([k1["id"], k2["id"], ref1["id"]], start_learning=True)
        service.mark_reference_entry_read(ref1["id"])

        q1 = Question(k1["content_id"], "kana_choice", "hiragana", k1["title"], "a", ["a", "i", "u", "e"])
        q2 = Question(k2["content_id"], "kana_choice", "hiragana", k2["title"], "i", ["a", "i", "u", "e"])
        sid = store.start_session([q1, q2], now=NOW)
        store.save_session_progress(sid, 0, 0)
        store.record_review(k1["content_id"], "kana_choice", "hiragana", 3,
                            session_id=sid, question_index=0, outcome="correct", now=NOW)
        store.record_review(k2["content_id"], "kana_choice", "hiragana", 3,
                            session_id=sid, question_index=1, outcome="correct", now=NOW)
        store.set_setting("kana_introductions_v1", {
            "version": 1,
            "introduced": {
                f"{k1['content_id']}|hiragana": NOW.isoformat(),
                f"{k2['content_id']}|hiragana": NOW.isoformat(),
            },
        })

        # Remove ONLY k1 and ref1; k2 must keep its review and completed status.
        assert service.removal_record_count([k1["id"], ref1["id"]]) == 1
        result = service.remove_entries([k1["id"], ref1["id"]])
        assert set(result["removed_entry_ids"]) == {k1["id"], ref1["id"]}

        states = service._entry_states()
        assert states[k1["id"]] == "new"
        assert states[ref1["id"]] == "new"
        assert states[k2["id"]] == "completed"
        assert ref1["id"] not in service._state()["reference_read"]
        assert f"{k1['content_id']}|hiragana" not in store.get_setting("kana_introductions_v1", {}).get("introduced", {})
        assert f"{k2['content_id']}|hiragana" in store.get_setting("kana_introductions_v1", {}).get("introduced", {})

        # Session compacted cleanly and full backup roundtrip succeeds.
        remaining_qs = store.get_session_questions(sid)
        assert [q.content_id for q in remaining_qs] == [k2["content_id"]]
        _assert_backup_roundtrip(store, tmp_path, "kana_and_ref")
    finally:
        store.close()
        repo.close()


# ------------------------------------------------------------------ 2. Selection model + tree checkbox


def test_selection_unchecking_enrolled_items_and_tree_checkbox_rendering():
    overview = {
        "stages": [
            {
                "id": "st1",
                "units": [
                    {
                        "id": "u1",
                        "sections": [
                            {
                                "id": "s1",
                                "entries": [
                                    {"id": "e1", "state": "added", "kind": "learning", "title": "A"},
                                    {"id": "e2", "state": "completed", "kind": "learning", "title": "B"},
                                ],
                            },
                            {
                                "id": "s2",
                                "entries": [
                                    {"id": "e3", "state": "new", "kind": "learning", "title": "C"},
                                ],
                            },
                        ],
                    }
                ],
            }
        ]
    }
    sel = StudyPathSelection(overview)
    assert sel.removed_entry_ids == []
    assert sel.node_status(("section", "s1")).enabled is True
    assert sel.node_status(("entry", "e1")).enabled is True

    # Uncheck enrolled leaf e1.
    sel.toggle(("entry", "e1"))
    assert sel.removed_entry_ids == ["e1"]
    assert sel.node_status(("entry", "e1")).removed_count == 1
    assert sel.node_status(("section", "s1")).removed_count == 1

    # Checkbox visuals for unchecked enrolled leaf & partially removed parent.
    platform = SimpleNamespace(current_platform="android")
    cb = SimpleNamespace(value=True, enabled=True, on_change=lambda w: None, _impl=SimpleNamespace(native=Mock()))
    update_tree_checkbox(cb, platform, sel.state(("entry", "e1")), sel.counts(("entry", "e1")), "A")
    assert cb._study_selection_state == "none" and cb.value is False and cb.enabled is True
    cb._impl.native.setTreeAccessibility.assert_called_with("选课，A", "待移出")

    update_tree_checkbox(cb, platform, sel.state(("section", "s1")), sel.counts(("section", "s1")), "节1")
    assert cb._study_selection_state == "partial" and cb.value is False and cb.enabled is True
    cb._impl.native.setTreeAccessibility.assert_called_with("选课，节1", "部分待移出")

    # Toggling partial section s1 restores all enrolled items under s1.
    sel.toggle(("section", "s1"))
    assert sel.removed_entry_ids == []

    # Toggling all-checked enrolled section s1 marks both e1 and e2 for removal.
    sel.toggle(("section", "s1"))
    assert sel.removed_entry_ids == ["e1", "e2"]

    # Clear restores everything.
    sel.clear()
    assert sel.removed_entry_ids == [] and sel.selected_entry_ids == []


# ------------------------------------------------------------------ 3. Admission service + cascade switch


def test_admission_service_cascade_toggle_and_removal_details(tmp_path):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        e_b = service.learning_entries["grammar:chain:b"]
        e_c = service.learning_entries["grammar:chain:c"]
        service.add_entries([e_c], start_learning=True)

        built = StoreAdmission.for_store(
            store,
            learning,
            paths=lambda: service,
            repository=lambda: repo,
            inputs=lambda _p: SimpleNamespace(
                course_kinds=("grammar_choice", "vocab_choice"),
                kana_kinds=("kana_choice",),
                speech_ready=False,
                handwriting_ready=False,
            ),
        )
        adm = built.service
        session, model = adm.open()
        assert not session.has_pending_removals

        # Uncheck A: shows 1 direct removal and 2 downstream dependents, cascade defaults OFF.
        delta = adm.toggle(session, ("entry", e_a))
        assert session.has_pending_removals
        assert delta.plan is not None
        assert delta.plan.can_submit is True
        assert delta.plan.removal is not None
        assert delta.plan.removal.direct_count == 1
        assert delta.plan.removal.dependent_count == 2
        assert delta.plan.removal.total_count == 1
        assert delta.plan.removal.cascade_dependents is False
        assert delta.plan.action_caption == "查看并确认移出（1 项）"
        assert "另有 2 项下游依赖" in delta.plan.summary

        # Turn cascade ON: total becomes 3 without modifying manual unchecked list.
        delta_on = adm.set_cascade_dependents(session, True)
        assert delta_on.plan.removal.total_count == 3
        assert delta_on.plan.removal.cascade_dependents is True
        assert delta_on.plan.action_caption == "查看并确认移出（3 项）"
        assert "连带移出下游 2 项" in delta_on.plan.summary

        details = adm.removal_details(session, open=True)
        assert details.titles == ("基础A",)
        assert details.dependent_titles == ("进阶B", "高阶C")

        # Turn cascade OFF again: still remembers manual uncheck of A.
        delta_off = adm.set_cascade_dependents(session, False)
        assert delta_off.plan.removal.total_count == 1
        assert session.selection.removed_entry_ids == [e_a]

        # Confirm message reflects destination and cascade state.
        msg_home = adm.removal_confirm_message(session, destination="home")
        assert "返回主界面" in msg_home and "另有 2 个下游已加入项" in msg_home
        assert "将清除「基础A」的学习进度" in msg_home
        assert "使用「暂不复习」保留进度" in msg_home
        assert "「进阶B」" not in msg_home
        adm.set_cascade_dependents(session, True)
        msg_cascade = adm.removal_confirm_message(session, destination="apply")
        assert "将清除「基础A」、「进阶B」、「高阶C」的学习进度" in msg_cascade
    finally:
        store.close()
        repo.close()


# ------------------------------------------------------------------ 4. Return-to-main-screen confirmation dialog


def _wire_confirm_app(app, service, monkeypatch):
    app.study_path_service = lambda: service
    app.continue_study_path = Mock()
    app.show_kana_detail = Mock()
    app.open_url = Mock()
    app._leave_confirmation_active = False
    app._returning_home = False
    app.main_window = SimpleNamespace(dialog=AsyncMock(return_value=False))
    pending = []
    app.loop = SimpleNamespace(create_task=lambda coro: pending.append(coro), call_soon=lambda cb: cb())
    app.pending_confirmation = pending
    monkeypatch.setattr(
        component_ui.toga,
        "ConfirmDialog",
        lambda title, message: SimpleNamespace(title=title, message=message),
    )
    app.go_back = MethodType(KanaMemory.go_back, app)
    app._go_back_navigate = MethodType(KanaMemory._go_back_navigate, app)
    app.show_home = MethodType(KanaMemory.show_home, app)
    app._navigating = False
    app._view_key = None
    app._render_key = None
    app._capture_page = Mock(return_value=None)
    app._sync_back_handler = Mock()
    app.entry_card = lambda *children: View(*children)
    app.show_tutor_center = Mock()
    app.show_retention_check_center = Mock()
    app.show_progress = Mock()
    app.refresh_home_actions = Mock()
    app.refresh_model_ui = Mock()
    app.refresh_shared_material_notice = Mock()
    app.content_slot = View(app.body)
    app.title_label = View(text="假名记忆")
    app.subtitle_label = View(text="")
    app.header_title_box = View(app.title_label, app.subtitle_label)
    app.header = View()
    app.navigation = View(text="nav")
    app.root = View(app.content_slot, app.navigation)
    app.header_back_slot = View()
    app.header_back_button = View(text="‹", on_press=app.go_back)
    app._page_scroll = None
    app._checkpoint = Mock(return_value=True)
    app.flush_drafts = Mock(return_value=True)
    app.save_material_reference_draft = Mock(return_value=True)
    return pending


def _resolve_confirm(app, pending, choice: bool) -> None:
    app.main_window.dialog.return_value = choice
    assert len(pending) == 1
    asyncio.run(pending.pop())


def test_returning_to_home_via_back_or_home_tab_prompts_and_honors_cancel_then_confirm(learning_app, tmp_path, monkeypatch):
    app = learning_app
    app.repo.kana_list.return_value = []
    catalogue = [
        _make_lesson("grammar:ui:a", "语法甲"),
        _make_lesson("grammar:ui:b", "语法乙", depends_on=["grammar:ui:a"]),
    ]
    service = StudyPathService(app.repo, app.store, app.learning_store, catalogue=catalogue)
    e_a = service.learning_entries["grammar:ui:a"]
    e_b = service.learning_entries["grammar:ui:b"]
    service.add_entries([e_b], start_learning=True)
    _complete_lesson_review(app.learning_store, "grammar:ui:a", NOW)
    _complete_lesson_review(app.learning_store, "grammar:ui:b", NOW)

    pending = _wire_confirm_app(app, service, monkeypatch)
    try:
        # Start on home, then navigate to study_path so back_stack has home underneath.
        app.screen("home", "今日学习", View(text="今日"))
        app.back_stack.pages.append(PageState(("show_home", None), "home", "今日学习", View(text="今日")))
        app.show_study_path()
        page = app._study_add.page

        # Expand down to e_a and uncheck it.
        sec_id = service.entry_sections[e_a]
        unit_id = next(u["id"] for st in service.path["stages"] for u in st["units"] for s in u["sections"] if s["id"] == sec_id)
        stage_id = next(st["id"] for st in service.path["stages"] for u in st["units"] if u["id"] == unit_id)
        page.expand(("stage", stage_id))
        page.expand(("unit", unit_id))
        page.expand(("section", sec_id))
        page.tick(("entry", e_a))
        assert app._has_pending_study_removals()

        # Flip the optional cascade switch ON inside dependencies!
        switches = [w for w in descendants(page.dependencies) if getattr(w, "on_change", None) is not None]
        assert len(switches) == 1
        switches[0].value = True
        switches[0].on_change(switches[0])
        assert page.action.text == "查看并确认移出（2 项）"

        # 1. Press Back -> asks ConfirmDialog; Cancel keeps user on study_path and preserves DB.
        app.go_back()
        assert app.page == "study_path"
        assert len(pending) == 1
        _resolve_confirm(app, pending, False)
        assert app.page == "study_path"
        assert app.learning_store.get_item("grammar:ui:a") is not None
        assert app.learning_store.get_item("grammar:ui:b") is not None
        assert app._has_pending_study_removals()

        # 2. Tap bottom nav "今日" (show_home) -> asks ConfirmDialog; Confirm purges BOTH A & B and returns to home!
        app.show_home()
        assert app.page == "study_path"
        assert len(pending) == 1
        _resolve_confirm(app, pending, True)
        assert app.page == "home"
        assert app.learning_store.get_item("grammar:ui:a") is None
        assert app.learning_store.get_item("grammar:ui:b") is None
        assert not app._leave_confirmation_active
    finally:
        for coro in pending:
            coro.close()


def test_top_submit_button_confirms_removal_and_refreshes_in_place(learning_app, monkeypatch):
    app = learning_app
    app.repo.kana_list.return_value = []
    catalogue = [_make_lesson("grammar:ui:solo", "单项语法")]
    service = StudyPathService(app.repo, app.store, app.learning_store, catalogue=catalogue)
    e_solo = service.learning_entries["grammar:ui:solo"]
    service.add_entries([e_solo], start_learning=True)

    pending = _wire_confirm_app(app, service, monkeypatch)
    try:
        app.show_study_path()
        page = app._study_add.page
        sec_id = service.entry_sections[e_solo]
        unit_id = next(u["id"] for st in service.path["stages"] for u in st["units"] for s in u["sections"] if s["id"] == sec_id)
        stage_id = next(st["id"] for st in service.path["stages"] for u in st["units"] if u["id"] == unit_id)
        page.expand(("stage", stage_id))
        page.expand(("unit", unit_id))
        page.expand(("section", sec_id))
        page.tick(("entry", e_solo))
        assert page.action.text == "查看并确认移出（1 项）"

        # Click top confirm button -> prompts dialog; Cancel does nothing; Confirm purges & refreshes in place.
        page.action.on_press(page.action)
        _resolve_confirm(app, pending, False)
        assert app.learning_store.get_item("grammar:ui:solo") is not None

        page.action.on_press(page.action)
        _resolve_confirm(app, pending, True)
        assert app.page == "study_path"
        assert app.learning_store.get_item("grammar:ui:solo") is None
        assert not app._has_pending_study_removals()
        assert page.action.text == add_display.SUBMIT
        app.continue_study_path.assert_not_called()
    finally:
        for coro in pending:
            coro.close()


def test_remove_entries_rolls_back_atomically_on_db_error(tmp_path):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        service.add_entries([e_a], start_learning=True)
        _complete_lesson_review(learning, "grammar:chain:a", NOW)
        before_dump = tuple(store._db.iterdump())
        store._db.execute(
            "CREATE TEMP TRIGGER fail_remove_content BEFORE DELETE ON learning_content "
            "BEGIN SELECT RAISE(ABORT, 'simulated removal failure'); END"
        )
        with pytest.raises(sqlite3.IntegrityError, match="simulated removal failure"):
            service.remove_entries([e_a])
        assert not store._db.in_transaction
        assert tuple(store._db.iterdump()) == before_dump
        assert learning.get_item("grammar:chain:a") is not None
    finally:
        store.close()
        repo.close()


def _change_session(repo, store, learning, service, remove_cid, add_cid, *, route_id=None):
    admission = StoreAdmission.for_store(
        store, learning, paths=lambda: service, repository=lambda: repo,
        inputs=lambda _pending: AddInputs(course_kinds=(), kana_kinds=(), speech_ready=False,
                                         handwriting_ready=False),
    ).service
    session, _ = admission.open(route_id=route_id)
    admission.toggle(session, ("entry", service.learning_entries[remove_cid]))
    if add_cid is not None:
        admission.toggle(session, ("entry", service.learning_entries[add_cid]))
    return admission, session

@pytest.mark.usefixtures("demo_if_unbundled")
@pytest.mark.parametrize("failure", ["removal", "insertion", "setting", "commit"])
def test_mixed_path_failure_preserves_all_progress(tmp_path, failure):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        service.add_entries([e_a], start_learning=True)
        _complete_lesson_review(learning, "grammar:chain:a", NOW)
        admission, session = _change_session(repo, store, learning, service, "grammar:chain:a", "word:chain:d")
        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation and confirmation.record_count == 1

        db = store._db
        if failure == "removal":
            db.execute("""CREATE TEMP TRIGGER refuse_change BEFORE DELETE ON learning_content
                          BEGIN SELECT RAISE(ABORT, 'injected removal failure'); END""")
        elif failure == "insertion":
            db.execute("""CREATE TEMP TRIGGER refuse_change BEFORE INSERT ON learning_content
                          BEGIN SELECT RAISE(ABORT, 'injected insertion failure'); END""")
        elif failure == "setting":
            db.execute("""CREATE TEMP TRIGGER refuse_change BEFORE UPDATE ON app_setting
                          WHEN NEW.key = 'study_path_v1' AND NEW.value_json LIKE '%word:chain:d%'
                          BEGIN SELECT RAISE(ABORT, 'injected reservation failure'); END""")
        else:
            assert db.execute("PRAGMA foreign_keys").fetchone()[0]
            db.execute("CREATE TABLE absent_parent (id INTEGER PRIMARY KEY)")
            db.execute("""CREATE TABLE commit_check (ref INTEGER REFERENCES absent_parent(id)
                          DEFERRABLE INITIALLY DEFERRED)""")
            db.execute("""CREATE TRIGGER refuse_change AFTER INSERT ON learning_content
                          BEGIN INSERT INTO commit_check VALUES (1); END""")
        before = tuple(db.iterdump())
        result = admission.submit(session, expanded=(), confirmation=confirmation)
        assert result.outcome == "failed"
        assert not result.added and not result.removed
        assert not db.in_transaction
        assert tuple(db.iterdump()) == before
    finally:
        store.close()
        repo.close()


@pytest.mark.usefixtures("demo_if_unbundled")
@pytest.mark.parametrize("added, cascade, personal", [
    ("grammar:chain:b", False, False),
    ("grammar:chain:c", False, False),
    ("grammar:chain:c", True, True),
])
def test_mixed_path_refuses_removing_needed_prerequisite(tmp_path, added, cascade, personal):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        e_b = service.learning_entries["grammar:chain:b"]
        service.add_entries([e_b if cascade else e_a], start_learning=True)
        _complete_lesson_review(learning, "grammar:chain:a", NOW)
        route_id = service.create_personal_route("含有前置的路线", [added]) if personal else None
        admission, session = _change_session(repo, store, learning, service, "grammar:chain:a", added,
                                             route_id=route_id)
        delta = admission.set_cascade_dependents(session, cascade)
        assert not delta.plan.can_submit
        assert "请保留该学习项" in delta.plan.summary
        assert admission.removal_confirm_message(session, destination="apply") is None
        before = tuple(store._db.iterdump())
        result = admission.submit(session, expanded=())
        assert result.outcome == "rejected"
        assert tuple(store._db.iterdump()) == before
    finally:
        store.close()
        repo.close()


def test_mixed_path_confirmation_does_not_expand_on_a_changed_cascade(tmp_path):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        e_b = service.learning_entries["grammar:chain:b"]
        service.add_entries([e_a], start_learning=True)
        _complete_lesson_review(learning, "grammar:chain:a", NOW)
        admission, session = _change_session(repo, store, learning, service, "grammar:chain:a", "word:chain:d")
        admission.set_cascade_dependents(session, True)
        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation is not None
        service.add_entries([e_b])
        before = tuple(store._db.iterdump())
        result = admission.submit(session, expanded=(), confirmation=confirmation)
        assert result.outcome == "rejected"
        assert "重新确认" in result.message
        assert tuple(store._db.iterdump()) == before
        confirmation = admission.removal_confirmation(session, destination="apply")
        assert "依赖它们的下游" in confirmation.message
        result = admission.submit(session, expanded=(), confirmation=confirmation)
        assert result.ok and result.added and result.removed
        assert learning.get_item("word:chain:d") is not None
        assert learning.get_item("grammar:chain:a") is None
        assert learning.get_item("grammar:chain:b") is None
    finally:
        store.close()
        repo.close()


def test_mixed_path_persists_personal_route_and_reports_refresh_failure(tmp_path, monkeypatch):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        e_a = service.learning_entries["grammar:chain:a"]
        e_d = service.learning_entries["word:chain:d"]
        route_id = service.create_personal_route("两课自选", ["grammar:chain:a", "word:chain:d"])
        service.add_entries([e_a], route_id=route_id)
        _complete_lesson_review(learning, "grammar:chain:a", NOW)
        admission, session = _change_session(repo, store, learning, service, "grammar:chain:a", "word:chain:d",
                                             route_id=route_id)
        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation and confirmation.record_count == 1
        monkeypatch.setattr(admission, "_restart", Mock(side_effect=OSError("injected refresh failure")))
        result = admission.submit(session, expanded=(), confirmation=confirmation)
        assert result.ok and result.added and result.removed
        assert "已保存" in result.message
        state = service._states_for(route_id)
        assert state[e_a] == "new" and state[e_d] == "added"
        assert learning.get_item("grammar:chain:a") is None
        assert learning.get_item("word:chain:d") is not None
        assert not session.has_pending_removals
    finally:
        store.close()
        repo.close()


def test_cancelling_removal_confirmation_leaves_pure_enrollment_available(tmp_path):
    repo, store, learning, service = _build_chain_service(tmp_path)
    try:
        a = "grammar:chain:a"
        e_a = service.learning_entries[a]
        service.add_entries([e_a])
        _complete_lesson_review(learning, a, NOW)
        admission, session = _change_session(repo, store, learning, service, a, "word:chain:d")
        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation is not None
        admission.toggle(session, ("entry", e_a))
        before = tuple(store._db.iterdump())
        assert admission.submit(session, expanded=(), confirmation=confirmation).outcome == "rejected"
        assert tuple(store._db.iterdump()) == before
        result = admission.submit(session, expanded=())
        assert result.ok and result.added and not result.removed
        assert learning.get_item(a) is not None
        assert learning.get_item("word:chain:d") is not None
    finally:
        store.close()
        repo.close()


def test_changed_review_count_and_missing_confirmation_leave_old_progress_intact(tmp_path):
    repo, store, learning, paths = _build_chain_service(tmp_path)
    try:
        old, new = "grammar:chain:a", "word:chain:d"
        paths.add_entries([paths.learning_entries[old]])
        admission, session = _change_session(repo, store, learning, paths, old, new)
        before = tuple(store._db.iterdump())
        assert admission.submit(session, expanded=()).outcome == "rejected"
        assert tuple(store._db.iterdump()) == before

        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation and confirmation.record_count == 0
        _complete_lesson_review(learning, old, NOW)
        reviewed = tuple(store._db.iterdump())
        rejected = admission.submit(session, expanded=(), confirmation=confirmation)
        assert rejected.outcome == "rejected" and "重新确认" in rejected.message
        assert tuple(store._db.iterdump()) == reviewed

        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation and confirmation.record_count == 1
        assert "1 条作答与复习记录" in confirmation.message
        result = admission.submit(session, expanded=(), confirmation=confirmation)
        assert result.ok and result.removed and result.added
        assert learning.get_item(old) is None and learning.get_item(new) is not None
        _assert_backup_roundtrip(store, tmp_path, "reconfirmed")
    finally:
        store.close()
        repo.close()


def test_pause_repaints_committed_state_when_the_round_refresh_fails(tmp_path, monkeypatch):
    from kanamemory.arrangement.assembly import StoreArrangement

    repo, store, learning, paths = _build_chain_service(tmp_path)
    try:
        content_id = "grammar:chain:a"
        entry = paths.learning_entries[content_id]
        paths.add_entries([entry])
        _complete_lesson_review(learning, content_id, NOW)
        before = learning.get_unit(content_id, "understanding")
        arrangement = StoreArrangement.for_store(store, routes=lambda: paths)
        admission = StoreAdmission.for_store(store, learning, paths=lambda: paths, repository=lambda: repo,
                                             inputs=lambda _: AddInputs(("grammar_choice",), (), False, False),
                                             arrangement=lambda: arrangement).service
        session, _ = admission.open()
        monkeypatch.setattr(arrangement.review_filter, "_restart", Mock(side_effect=OSError("round refresh failed")))
        result = admission.toggle_review(session, ("entry", entry))
        assert not result.rejection and result.notice == add_display.REVIEW_REFRESH_FAILED
        assert content_id in arrangement.review_filter.paused_members()
        assert session.review.node_status(("entry", entry)).paused_count == 1
        assert not session.has_pending_removals and learning.get_unit(content_id, "understanding") == before

        monkeypatch.setattr(arrangement.preferences, "set_review_filter", Mock(side_effect=OSError("write failed")))
        failure = admission.toggle_review(session, ("entry", entry))
        assert failure.rejection == add_display.REVIEW_SAVE_FAILED and not failure.notice
        assert session.review.node_status(("entry", entry)).paused_count == 1
    finally:
        store.close()
        repo.close()


def test_mixed_replacement_invalidates_same_connection_read_only_candidates(tmp_path):
    repo, store, learning, _ = _build_chain_service(tmp_path)
    try:
        a, b = (_make_lesson(f"grammar:readonly:{key}", key) for key in ("A", "B"))
        for item in a, b:
            item["abilities"] = []
        service = StudyPathService(repo, store, learning, catalogue=[a, b])
        service.add_entries([service.learning_entries[a["id"]]])
        assert set(store.queries.read_only_lessons()) == {a["id"]}
        admission, session = _change_session(repo, store, learning, service, a["id"], b["id"])
        confirmation = admission.removal_confirmation(session, destination="apply")
        assert confirmation and confirmation.record_count == 0
        result = admission.submit(session, expanded=(), confirmation=confirmation)
        assert result.ok and result.added and result.removed
        assert set(store.queries.read_only_lessons()) == {b["id"]}
    finally:
        store.close()
        repo.close()


def test_web_path_removal_cascade_and_leave_guard(tmp_path):
    from kanamemory.web.actor import StoreActor
    from kanamemory.web.handlers import register_all_handlers
    from kanamemory.web.shell import WebShellController

    actor = StoreActor(data_dir=tmp_path / "web_data")
    shell = WebShellController(actor)
    register_all_handlers(shell)
    try:
        # Open study path and enroll the first section's entries directly through runtime.
        def enroll_first(rt):
            svc = rt.study_path_service()
            sec = svc.overview()["stages"][0]["units"][0]["sections"][0]
            svc.add_sections([sec["id"]], start_learning=True)
            return sec["entries"][0]["id"]

        first_eid = shell.actor.call(enroll_first)
        shell.dispatch_action("path.open", {})
        assert shell.page == "study_path"

        # Uncheck the enrolled entry -> staged for removal.
        shell.dispatch_action("path.toggle_add", {"key": ["entry", first_eid]})
        assert shell.payload["plan"]["removal"]["direct_count"] == 1

        # Trying to go back opens confirmation dialog and keeps user on study_path.
        shell.dispatch_action("shell.back", {})
        assert shell.page == "study_path"
        assert shell.dialog is not None
        assert shell.dialog["id"] == "confirm_study_path_removal_leave"

        # Canceling keeps user on study_path and entry still enrolled.
        shell.dispatch_action("shell.dialog", {"id": shell.dialog["id"], "choice": "cancel"})
        assert shell.page == "study_path" and shell.dialog is None
        assert shell.actor.call(lambda rt: rt.study_path_service()._entry_states()[first_eid]) != "new"

        # Returning via home nav tab opens dialog; confirming purges entry and navigates to home.
        shell.dispatch_action("nav.tab", {"tab": "home"})
        assert shell.page == "study_path" and shell.dialog is not None
        shell.dispatch_action("shell.dialog", {"id": shell.dialog["id"], "choice": "confirm"})
        assert shell.page == "home" and shell.dialog is None
        assert shell.actor.call(lambda rt: rt.study_path_service()._entry_states()[first_eid]) == "new"
    finally:
        actor.close()


def test_web_mixed_pause_undo_hidden_removal_and_confirm(tmp_path):
    from kanamemory.web.actor import StoreActor
    from kanamemory.web.handlers import register_all_handlers
    from kanamemory.web.shell import WebShellController

    actor = StoreActor(data_dir=tmp_path / "web_mixed")
    shell = WebShellController(actor)
    register_all_handlers(shell)
    try:
        def prepare(rt):
            item = _make_lesson("local:web:one", "Web 词汇", family="word")
            paths = StudyPathService(rt.repo, rt.store, rt.learning_store, catalogue=[item])
            rt._study_path_service = paths
            first = paths.overview()["next_section"]
            paths.add_sections([first["id"]], start_learning=True)
            old = next(entry for entry in first["entries"] if entry["kind"] == "kana")
            word = paths.learning_entries[item["id"]]
            q = Question(old["content_id"], "kana_choice", old["script"], old["title"], "a", ["a", "i", "u", "e"])
            sid = rt.store.start_session([q], now=NOW)
            rt.store.record_review(old["content_id"], "kana_choice", old["script"], 3,
                                   session_id=sid, question_index=0, outcome="correct", now=NOW)
            return old["id"], word

        old, word = actor.call(prepare)
        opened = shell.dispatch_action("path.open", {})
        assert opened["ok"], opened.get("error")
        shell.dispatch_action("path.toggle_review", {"key": ["entry", old]})
        assert actor.call(lambda rt: old in rt.study_arrangement().review_filter.paused_members())
        assert actor.call(lambda rt: rt.study_path_service().removal_record_count([old])) == 1

        shell.dispatch_action("path.toggle_add", {"key": ["entry", old]})
        switched = shell.dispatch_action("path.set_line_filter", {"line_filter": "word"})
        assert switched["ok"], switched.get("error")
        added_choice = shell.dispatch_action("path.toggle_add", {"key": ["entry", word]})
        assert added_choice["ok"], added_choice.get("error")
        pending = shell.payload["pending_changes"]
        item_state = actor.call(lambda rt: (rt.study_path_service().entries[word].get("family"),
                                            rt.study_path_service()._entry_states()[word]))
        assert (pending["added"], pending["removed_outside_filter"], item_state) == (1, 1, ("word", "new"))
        assert "当前筛选之外还有待移出 1 项" in pending["outside_filter_text"]
        shell.dispatch_action("path.toggle_removal_details", {})
        assert shell.payload["removal_details"]["record_count"] == 1
        shell.dispatch_action("path.undo_removals", {})
        assert shell.payload["pending_changes"]["added"] == 1
        assert not shell.payload["pending_changes"]["removed"]
        assert actor.call(lambda rt: old in rt.study_arrangement().review_filter.paused_members())

        shell.dispatch_action("path.set_line_filter", {"line_filter": "all"})
        shell.dispatch_action("path.toggle_add", {"key": ["entry", old]})
        shell.dispatch_action("path.submit", {})
        assert shell.dialog["confirm_label"] == "确认加入和移出"
        assert "1 条作答与复习记录" in shell.dialog["message"]
        shell.dispatch_action("shell.dialog", {"id": shell.dialog["id"], "choice": "cancel"})
        assert actor.call(lambda rt: rt.study_path_service().removal_record_count([old])) == 1
        shell.dispatch_action("path.submit", {})
        confirmed = shell.dispatch_action("shell.dialog", {"id": shell.dialog["id"], "choice": "confirm"})
        assert confirmed["ok"], confirmed.get("error")
        assert shell.page != "study_path"
        states = actor.call(lambda rt: rt.study_path_service()._entry_states())
        assert states[old] == "new" and states[word] != "new", shell.payload.get("rejection")
    finally:
        actor.close()
