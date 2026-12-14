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
        serve = migrated.review_filter.current(NOW)
        assert serve.limits_to_scope and not serve.allows(NEW)
        assert set(migrated.preferences.scope_snapshots()[FOCUS.id]["members"]) == {BASE, MORE}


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
