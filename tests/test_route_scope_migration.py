"""Stored scopes across synthetic course packs and a real backup round trip."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from kanamemory.arrangement.assembly import StoreArrangement
from kanamemory.arrangement.model import Focus, FocusScope, Orientation, ReviewFilterSetting, Tilt
from kanamemory.arrangement.settings import SCOPE_SNAPSHOTS_KEY
from kanamemory.domain import Question, StudyStore
from kanamemory.learning.model import LEARNING_PREFS
from kanamemory.learning_store import LearningStore
from kanamemory.study_routes import CORE_ROUTE_ID, RouteSet
from support.study_path_service_support import BASE, MORE, NOW, old_learning_draft


FOCUS = FocusScope.node(CORE_ROUTE_ID, "unit:migration")
PAUSE = FocusScope.node(CORE_ROUTE_ID, "stage:paused")
PAUSED_WORD = "word:migration:paused"
NEW = "word:migration:new"
EXTRA = "word:migration:extra"


def layout(*units, paused=()):
    def stage(stage_id, units):
        return {"id": stage_id, "title": stage_id, "units": [
            {"id": unit_id, "title": unit_id, "sections": [
                {"id": "section:" + unit_id, "title": unit_id, "new_count": len(members), "entries": [
                    {"id": member, "kind": "learning", "content_id": member, "state": "new"} for member in members
                ]},
            ]} for unit_id, members in units
        ]}

    return {"stages": [stage("stage:main", units), stage("stage:paused", [("unit:paused", paused)])]}


def arrangement(store, tree, *, enabled=True):
    routes = RouteSet(tree)
    catalogue = SimpleNamespace(route_set=lambda: routes, route_state=lambda _route: {"enabled": enabled},
                                overview=lambda: tree)
    return StoreArrangement.for_store(store, routes=lambda: catalogue)


def writable_state(store, learning):
    unit = learning.get_unit(BASE, "understanding")
    return {
        "unit": unit,
        "history": learning.get_question("path-old-question"),
        "draft": learning.get_question("path-next-question"),
        "kana_queue": store.load_session_progress(lane="main"),
        "preferences": store.get_setting(LEARNING_PREFS),
    }


def test_reconcile_remembered_stage_does_not_load_route_tree(tmp_path, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        LearningStore(store)
        original = arrangement(store, layout(paused=(PAUSED_WORD,)))
        original.review_filter.pause(PAUSE)
        saved = original.preferences.scope_snapshots()
        assert saved[PAUSE.id]["kind"] == "stage"
        migrated = arrangement(store, layout(paused=(EXTRA,)))
        monkeypatch.setattr(type(migrated.catalog), "node_snapshot", lambda *_: pytest.fail("eager route load"))
        assert migrated.reconcile_scopes()["paused_expanded"] == 0
        assert migrated.preferences.scope_snapshots() == saved


def test_reused_node_backup_restore_retains_focus_pause_and_existing_work(tmp_path):
    previous = layout(("unit:migration", (BASE, MORE)), paused=(PAUSED_WORD,))
    updated = layout(("unit:migration", (BASE, NEW)), paused=(PAUSED_WORD, EXTRA))
    with StudyStore(tmp_path / "old", time_zone="UTC") as store:
        learning = LearningStore(store)
        old_learning_draft(learning)
        q = Question("kana:migration", "kana_choice", "hiragana", "あ", "a", ["a", "i", "u", "e"])
        session_id = store.start_session([q], now=NOW)
        store.save_session_progress(session_id, 0, 0)
        store.set_setting(LEARNING_PREFS, {"enabled": ["grammar_meaning"]})
        original = arrangement(store, previous)
        prefs = original.preferences
        prefs.set_orientation(Orientation.THOROUGH)
        original.focus.with_scope(FOCUS)
        original.review_filter.pause(PAUSE)
        prefs.set_review_filter(replace(prefs.review_filter(), only=True))
        expected = writable_state(store, learning)
        raw_snapshots = prefs.scope_snapshots()
        backup = store.export_backup()

    with StudyStore(tmp_path / "new", time_zone="UTC") as store:
        learning = LearningStore(store)
        store.import_backup(backup)
        migrated = arrangement(store, updated)
        assert migrated.reconcile_scopes() == {"focus": "preserved_members", "paused_expanded": 0}
        assert migrated.preferences.scope_snapshots() == raw_snapshots
        assert migrated.catalog.members(FOCUS) == {BASE}
        rev = store.read_revision()
        display = migrated.presenter.focus_model()
        assert "原重点共 2 项，目前可用 1 项" in display.scope_line
        assert "新版分组新增的 1 项未自动纳入重点" in display.scope_line
        assert "原重点共" not in migrated.presenter.focus_model().scopes[1].title
        assert store.read_revision() == rev
        assert migrated.catalog.next_section(FOCUS) is None
        assert migrated.review_filter.paused_members() == {PAUSED_WORD}
        serve = migrated.review_filter.current(NOW)
        assert serve.only == {BASE} and not serve.allows(NEW)
        assert not migrated.review_filter.offers_section(serve, CORE_ROUTE_ID, "section:unit:migration")
        assert writable_state(store, learning) == expected
        assert migrated.preferences.chosen_orientation() is Orientation.THOROUGH
        migrated.focus.change(replace(migrated.preferences.focus(), tilt=Tilt.NEW))
        assert migrated.preferences.scope_snapshots() == raw_snapshots
        revision = store.read_revision()
        migrated.reconcile_scopes()
        assert store.read_revision() == revision
        backup = store.export_backup()

    with StudyStore(tmp_path / "old-again", time_zone="UTC") as store:
        learning = LearningStore(store)
        store.import_backup(backup)
        disabled = arrangement(store, previous, enabled=False)
        disabled.reconcile_scopes()
        assert disabled.catalog.members(FOCUS) is None
        assert disabled.preferences.scope_snapshots() == raw_snapshots
        reverted = arrangement(store, previous)
        reverted.reconcile_scopes()
        assert reverted.catalog.members(FOCUS) == {BASE, MORE}
        assert "原重点共" not in reverted.presenter.focus_model().scope_line
        assert writable_state(store, learning) == expected
        reverted.review_filter.restore(PAUSE)
        assert not reverted.review_filter.paused_members()
        assert reverted.preferences.scope_snapshots() == {FOCUS.id: raw_snapshots[FOCUS.id]}


@pytest.mark.parametrize("units,remapped", [
    ((("unit:exact", (BASE, MORE)),), True),
    ((("unit:near", (BASE, MORE, NEW)),), False),
    ((("unit:tied-1", (BASE, MORE)), ("unit:tied-2", (BASE, MORE))), False),
])
def test_vanished_node_requires_a_unique_exact_replacement(tmp_path, units, remapped):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        LearningStore(store)
        original = arrangement(store, layout(("unit:migration", (BASE, MORE))))
        original.focus.with_scope(FOCUS)
        migrated = arrangement(store, layout(*units))
        result = migrated.reconcile_scopes()
        expected = FocusScope.node(CORE_ROUTE_ID, "unit:exact") if remapped else FOCUS
        assert migrated.preferences.focus() == Focus(scope=expected)
        assert migrated.catalog.members(expected) == {BASE, MORE}
        assert result["focus"] == ("remapped" if remapped else "preserved_members")
        assert ("新版路线已没有原来的分组" in migrated.presenter.focus_model().scope_line) is not remapped


def test_legacy_frozen_members_precede_reused_node_and_materialize_volatile_pause(tmp_path, monkeypatch):
    from kanamemory import study_path_catalog

    old = {"kind": "unit", "title": "旧单元", "members": [BASE, MORE]}
    monkeypatch.setattr(study_path_catalog, "legacy_node_snapshot",
                        lambda node_id: old if node_id == "unit:migration" else None)
    updated = layout(("unit:migration", (BASE, NEW)))
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        LearningStore(store)
        migrated = arrangement(store, updated)
        migrated.preferences.set_focus(Focus(scope=FOCUS))
        migrated.preferences.set_review_filter(ReviewFilterSetting(only=True, excluded=(FOCUS,)))
        assert store.get_setting(SCOPE_SNAPSHOTS_KEY) is None
        assert migrated.reconcile_scopes() == {"focus": "preserved_members", "paused_expanded": 1}
        assert migrated.preferences.scope_snapshots() == {FOCUS.id: old}
        prefs = migrated.preferences.review_filter()
        assert prefs.excluded == () and set(prefs.excluded_members) == {BASE, MORE}
        serve = migrated.review_filter.current(NOW)
        assert serve.only == {BASE} and not serve.allows(BASE) and not serve.allows(NEW)
        migrated.review_filter.set_members_paused((BASE,), False)
        assert migrated.preferences.review_filter().excluded_members == (MORE,)


def test_reused_node_without_surviving_members_leaves_only_scope_empty(tmp_path):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        LearningStore(store)
        previous = arrangement(store, layout(("unit:migration", (BASE, MORE))))
        previous.focus.with_scope(FOCUS)
        previous.preferences.set_review_filter(ReviewFilterSetting(only=True))
        migrated = arrangement(store, layout(("unit:migration", (NEW,))))
        migrated.reconcile_scopes()
        assert migrated.catalog.members(FOCUS) == frozenset()
        display = migrated.presenter.focus_model()
        assert display.scope_resolves and display.only_switch.on
        assert "目前可用 0 项" in display.scope_line and "改为先做范围内" in display.scope_line
        assert "改为先做范围内" not in display.scopes[1].title
        serve = migrated.review_filter.current(NOW)
        assert serve.limits_to_scope and not serve.allows(NEW)
        assert set(migrated.preferences.scope_snapshots()[FOCUS.id]["members"]) == {BASE, MORE}


def test_cross_stage_update_keeps_mixed_work_and_previews_scope_differences(tmp_path, monkeypatch):
    from datetime import timedelta
    from kanamemory.arrangement.ui.focus_part import FocusPart, u
    from support.fake_ui import View, descendants, text_of
    from support.study_path_service_support import lesson

    for control in ("col", "row", "selection"):
        monkeypatch.setattr(u, control, View)
    monkeypatch.setattr(u, "label", lambda text, **kw: View(text=text, **kw))
    monkeypatch.setattr(u, "button", lambda text, action, **kw: View(text=text, on_press=action, **kw))
    missing = "word:previous:unavailable"
    additions = tuple(f"word:added:{n}" for n in range(7))
    original = layout(("unit:migration", (BASE, MORE, missing)), paused=(PAUSED_WORD,))
    revised = layout(("unit:migration", (BASE, *additions)), paused=(PAUSED_WORD, EXTRA))
    moved = layout(("unit:later", (MORE,)))["stages"][0]
    moved.update(id="stage:later", title="进阶")
    revised["stages"].append(moved)
    for stage in revised["stages"]:
        for unit in stage["units"]:
            for section in unit["sections"]:
                for entry in section["entries"]:
                    cid = entry["content_id"]
                    if cid in additions:
                        entry["title"] = f"新增词{additions.index(cid)}"
                    elif cid == MORE:
                        entry["title"] = "移到进阶的课"

    def state(store, learning):
        return (writable_state(store, learning), learning.get_question("path-unrated"),
                learning.get_unit(BASE, "application"), learning.get_unit(MORE, "understanding"),
                learning.get_unit(MORE, "application"), learning.history(BASE), learning.history(MORE))

    with StudyStore(tmp_path / "before", time_zone="UTC") as store:
        learning = LearningStore(store)
        old_learning_draft(learning)
        learning.set_suspended(BASE, "application", True)
        learning.enroll(lesson(MORE), now=NOW)
        learning.advance_instruction(MORE, "intro_done", now=NOW)
        learning.advance_instruction(MORE, "guide_correct", now=NOW)
        q = dict(id="path-unrated", target_id=MORE, ability="understanding", kind="grammar_meaning",
                 prompt="雨が降っています。", answer="正在下雨", input_mode="choice", revision="test-v1")
        learning.append_questions(q, now=NOW)
        learning.submit(q["id"], q["answer"], True, now=NOW + timedelta(minutes=2))
        question = Question("kana:migration", "kana_choice", "hiragana", "あ", "a", ["a", "i", "u", "e"])
        store.save_session_progress(store.start_session([question], now=NOW), 0, 0)
        before = arrangement(store, original)
        before.focus.with_scope(FOCUS)
        before.review_filter.pause(PAUSE)
        before.preferences.set_review_filter(replace(before.preferences.review_filter(), only=True))
        snapshots = before.preferences.scope_snapshots()
        expected = state(store, learning)
        backup = store.export_backup()

    for index, tree in enumerate((revised, original, revised)):
        with StudyStore(tmp_path / f"replay-{index}", time_zone="UTC") as store:
            learning = LearningStore(store)
            store.import_backup(backup)
            view = arrangement(store, tree)
            view.reconcile_scopes()
            rev = store.read_revision()
            view.reconcile_scopes()
            assert view.preferences.scope_snapshots() == snapshots
            assert state(store, learning) == expected
            assert view.review_filter.paused_members() == {PAUSED_WORD}
            model = view.presenter.focus_model()
            if tree is revised:
                assert view.catalog.members(FOCUS) == {BASE, MORE}
                assert view.catalog.preserved_counts(FOCUS) == (3, 2, 7)
                assert not any(view.review_filter.current(NOW).allows(cid) for cid in additions)
                root = FocusPart(model, Orientation.THOROUGH).box()

                def press(label):
                    button = next(w for w in descendants(root) if getattr(w, "text", "") == label)
                    button.on_press(button)
                    return button

                assert "移到进阶的课" not in text_of(root)
                press("核对路线更新后的重点")
                assert "仍在原重点，已不在当前分组 · 移到进阶的课" in text_of(root)
                assert "分组新增，未纳入重点 · 新增词0" in text_of(root)
                assert "新增词6" not in text_of(root)
                old = press("看下一组变化")
                assert "新增词6" in text_of(root) and "1 项暂无名称" in text_of(root)
                assert missing not in text_of(root)
                press("看上一组变化")
                old.on_press(old)
                assert "新增词6" not in text_of(root)
                press("收起重点变化")
                assert "新增词0" not in text_of(root)
            else:
                assert not model.scope_changes
                assert view.catalog.members(FOCUS) == {BASE, MORE, missing}
            assert store.read_revision() == rev
            assert state(store, learning) == expected
            backup = store.export_backup()
            if index == 2:
                at = NOW + timedelta(minutes=3)
                learning.finalize(q["id"], 3, now=at)
                assert len(learning.history(MORE)) == 1
                assert writable_state(store, learning) == expected[0]


def test_interrupted_exact_relocation_can_replay_from_either_snapshot(tmp_path, monkeypatch):
    with StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        LearningStore(store)
        previous = arrangement(store, layout(("unit:migration", (BASE, MORE))))
        previous.focus.with_scope(FOCUS)
        updated = layout(("unit:exact", (BASE, MORE)))
        interrupted = arrangement(store, updated)

        def fail(_focus):
            raise OSError("induced interruption before replacing the focus setting")

        monkeypatch.setattr(interrupted.preferences, "set_focus", fail)
        with pytest.raises(OSError, match="induced interruption"):
            interrupted.reconcile_scopes()
        assert interrupted.preferences.focus().scope == FOCUS
        assert interrupted.catalog.members(FOCUS) == {BASE, MORE}
        reopened = arrangement(store, updated)
        assert reopened.reconcile_scopes()["focus"] == "remapped"
        current = reopened.preferences.focus().scope
        assert current == FocusScope.node(CORE_ROUTE_ID, "unit:exact")
        assert reopened.catalog.members(current) == {BASE, MORE}
        assert set(reopened.preferences.scope_snapshots()) == {current.id}
