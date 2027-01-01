"""Hierarchy selection is pure entry identity state, independent of expansion."""
from copy import deepcopy

import pytest

from kanamemory.study_path_selection import StudyPathSelection


def overview():
    def entry(identity, state="new", kind="learning"):
        return {"id": identity, "state": state, "kind": kind, "title": identity}
    return {"stages": [
        {"id": "first", "units": [
            {"id": "a", "sections": [
                {"id": "one", "entries": [entry("e1"), entry("e2", "added"), entry("e3")]},
                {"id": "two", "entries": [entry("e4", "started"), entry("e5", "completed")]}]},
            {"id": "b", "sections": [{"id": "three", "entries": [entry("r1", kind="reference")]}]}]},
        {"id": "last", "units": [{"id": "c", "sections": [
            {"id": "four", "entries": [entry("e6"), entry("e7")]}]}]}]}


def mixed_route():
    def lesson(identity, family, state="new"):
        return dict(id=identity, content_id=identity, kind="learning", family=family, title=identity, state=state)

    return {"stages": [dict(id="s", title="语法", units=[dict(id="u", title="听懂", sections=[
        dict(id="opt", title="选补", optional=True, entries=[
            lesson("word:a", "word"), lesson("word:b", "word", "completed")]),
        dict(id="main", title="讲解", entries=[lesson("grammar:x", "grammar")]),
    ])])]}


@pytest.mark.parametrize("key", [("stage", "s"), ("unit", "u")])
def test_bulk_enrollment_and_removal_keep_optional_choices_independent(key):
    route = mixed_route()
    selection = StudyPathSelection(route)
    assert selection.counts(key)["separate_count"] == 2
    assert selection.select_many([key]) == {"grammar:x"}
    assert selection.node_status(key).state == "all"
    assert selection.toggle(key) == []
    assert not selection.removed_entry_ids
    assert selection.toggle(("entry", "word:a")) == ["word:a"]
    assert selection.toggle(key) == ["word:a", "grammar:x"]
    selection.refresh(route)
    assert selection.toggle(key) == ["word:a"]
    assert selection.toggle(("entry", "word:b")) == ["word:a"]
    assert selection.removed_entry_ids == ["word:b"]
    assert selection.select_many([key]) == {"grammar:x"}
    assert selection.removed_entry_ids == ["word:b"]
    assert selection.select_many([("section", "opt")]) == {"word:b"}
    assert not selection.removed_entry_ids
    assert selection.node_status(key, line_filter="grammar").separate_count == 0
    assert selection.has_line(key, "word")
    assert not selection.node_status(key, line_filter="word").enabled
    assert selection.toggle(key, line_filter="word") == ["word:a", "grammar:x"]


@pytest.mark.parametrize("key", [("stage", "s"), ("unit", "u")])
def test_review_only_controls_the_same_lessons_as_the_enrollment_column(key):
    from kanamemory.study_path_selection import StudyPathReviewSelection

    review = StudyPathReviewSelection(mixed_route(), ("word:b",))
    assert review.toggle_plan(key) == (("grammar:x",), True)
    assert review.toggle_plan(key, line_filter="word") == ((), False)
    assert review.node_status(key).paused_count == 0
    assert review.toggle_plan(("section", "opt")) == (("word:a", "word:b"), False)
    review.set_paused(("grammar:x", "word:b"))
    assert review.toggle_plan(key) == (("grammar:x",), False)
    assert review.node_status(("entry", "word:b")).paused_count == 1
    route = mixed_route()
    route["stages"][0]["units"][0]["sections"].pop()
    review.refresh(route)
    assert review.toggle_plan(key) == (("word:a", "word:b"), True)


def test_grammar_filter_does_not_turn_electives_into_required_lessons():
    from kanamemory.admission.display import visible_rows
    from kanamemory.grammar_taxonomy import GRAMMAR_CATEGORY_KIND, GRAMMAR_SECTION_KIND
    from kanamemory.study_path_selection import StudyPathReviewSelection

    route = mixed_route()
    optional = route["stages"][0]["units"][0]["sections"][0]
    for entry in optional["entries"]:
        entry.update(family="grammar")
    selection = StudyPathSelection(route)
    review = StudyPathReviewSelection(route)
    [group] = selection.grammar_taxonomy
    [section] = group["sections"]
    category = GRAMMAR_CATEGORY_KIND, group["id"]
    part = GRAMMAR_SECTION_KIND, section["id"]
    rows = {r.key: r for r in visible_rows(selection, {category, part}, review, line_filter="grammar")}
    for key in (category, part):
        assert rows[key].status.separate_count == 2
        assert rows[key].completed_count == 0 and rows[key].review_status.total_count == 1
        assert review.toggle_plan(key, line_filter="grammar") == (("grammar:x",), True)
        assert selection.toggle(key, line_filter="grammar") == ["grammar:x"]
        assert selection.toggle(key, line_filter="grammar") == []
    assert "选修" in rows["entry", "word:a"].accessibility_label()
    assert selection.toggle(("entry", "word:a")) == ["word:a"]


def test_review_directory_reuses_the_selection_taxonomy_and_entry_projections(monkeypatch):
    from kanamemory import study_path_selection as paths

    selection = paths.StudyPathSelection(mixed_route())
    expected = paths.StudyPathReviewSelection(selection.overview, ("word:b",))
    monkeypatch.setattr(paths, "build_grammar_taxonomy_tree", lambda _: pytest.fail("taxonomy rebuilt"))
    review = paths.StudyPathReviewSelection(selection.overview, ("word:b",),
                                            grammar_taxonomy=selection.grammar_taxonomy)
    for key in expected._descendant_entries:
        for line in (None, "word", "grammar"):
            assert review.node_status(key, line_filter=line) == expected.node_status(key, line_filter=line)
            assert review.toggle_plan(key, line_filter=line) == expected.toggle_plan(key, line_filter=line)
    assert review._descendant_entries["stage", "s"][0] is review._descendant_entries["entry", "grammar:x"][0]


def test_explicitly_optional_whole_group_still_accepts_a_direct_selection():
    route = mixed_route()
    route["stages"][0]["units"][0]["sections"].pop()
    selection = StudyPathSelection(route)
    assert selection.toggle(("unit", "u")) == ["word:a"]
    assert selection.node_status(("stage", "s")).separate_count == 0


def test_parent_row_scopes_progress_to_bulk_selection_and_keeps_optional_rows_visible():
    from kanamemory.admission.display import visible_rows
    selection = StudyPathSelection(mixed_route())
    parent, unit, section = ("stage", "s"), ("unit", "u"), ("section", "opt")
    rows = {row.key: row for row in visible_rows(selection, {parent, unit})}
    assert rows[parent].completed_count == 0 and rows[section].completed_count == 1
    assert "选修" in rows[section].compact_caption()
    assert "选修" in rows[section].accessibility_label()
    assert "选修" not in rows[("section", "main")].compact_caption()
    assert "另有 2 项选修" in rows[unit].accessibility_label()
    selection.toggle(parent)
    updated = rows[unit].with_status(selection.node_status(unit))
    assert "另选2项" in updated.compact_caption() and "待加入 1 项" in updated.readable_status()
    assert "另有 2 项选修" in updated.description
    words = {row.key: row for row in visible_rows(selection, {parent, unit}, line_filter="word")}
    assert not words[parent].enabled and words[section].enabled
    assert "0/0" not in words[parent].compact_caption()
    assert "展开后单独勾选" in words[parent].accessibility_label()


def test_multilevel_tristate_only_counts_new_descendants_and_stays_in_directory_order():
    model = StudyPathSelection(overview())
    assert model.toggle(("entry", "e3")) == ["e3"]
    assert model.state(("section", "one")) == "partial"
    assert model.state(("unit", "a")) == "partial"
    assert model.state(("stage", "first")) == "partial"
    assert model.toggle(("stage", "last")) == ["e3", "e6", "e7"]
    assert model.toggle(("stage", "first")) == ["e1", "e3", "r1", "e6", "e7"]
    assert model.selected_count == 5
    assert model.state(("unit", "a")) == "all"
    assert model.state(("stage", "first")) == "all"
    assert model.counts(("stage", "first")) == {
        "total_count": 6, "new_count": 3, "added_count": 3, "selected_count": 3}
    assert model.toggle(("section", "one")) == ["r1", "e6", "e7"]
    assert model.state(("stage", "first")) == "partial"
    assert model.toggle(("stage", "first")) == ["e1", "e3", "r1", "e6", "e7"]


@pytest.mark.parametrize("key", [("entry", "e2"), ("entry", "e4"), ("entry", "e5"),
                                  ("section", "two")])
def test_already_added_started_or_completed_nodes_are_not_selectable(key):
    model = StudyPathSelection(overview())
    assert model.counts(key)["new_count"] == 0
    assert model.select(key) == []
    assert model.toggle(key) == []
    assert model.state(key) == "none"


def test_reference_selectable_and_clear_does_not_mutate_original_or_returned_snapshots():
    source = overview(); original = deepcopy(source)
    model = StudyPathSelection(source, ["e7", "r1", "e2", "e7"])
    assert model.selected_entry_ids == ["r1", "e7"]
    ids = model.selected_entry_ids
    ids.append("e1")
    model.counts(("stage", "first"))["new_count"] = 99
    assert model.selected_entry_ids == ["r1", "e7"]
    assert source == original
    assert model.clear() == []
    assert model.selected_count == 0


def test_refresh_keeps_choices_across_rebuild_and_drops_newly_enrolled_or_removed_entries():
    source = overview()
    model = StudyPathSelection(source, ["e1", "e3", "r1", "e6"])
    assert model.refresh(deepcopy(source)) == ["e1", "e3", "r1", "e6"]
    source["stages"][0]["units"][0]["sections"][0]["entries"][0]["state"] = "added"
    source["stages"][1]["units"][0]["sections"][0]["entries"] = []
    assert model.refresh(source) == ["e3", "r1"]
    assert model.state(("section", "one")) == "all"
    assert model.state(("stage", "last")) == "none"


def test_typed_node_identity_and_invalid_keys_cannot_select_an_unrelated_node():
    source = overview()
    source["stages"][0]["id"] = "one"  # Reuse a section ID at another level.
    model = StudyPathSelection(source)
    model.select(("section", "one"))
    assert model.state(("stage", "one")) == "partial"
    with pytest.raises(KeyError):
        model.toggle(("entry", "one"))
    with pytest.raises(ValueError):
        model.select(("section", "one"), "yes")
    assert model.selected_entry_ids == ["e1", "e3"]


def test_refresh_rejects_duplicate_entry_identity_without_losing_old_choices():
    model = StudyPathSelection(overview(), ["e1"])
    broken = overview()
    broken["stages"][1]["units"][0]["sections"][0]["entries"][0]["id"] = "e1"
    with pytest.raises(ValueError, match="重复"):
        model.refresh(broken)
    assert model.selected_entry_ids == ["e1"]


def test_node_status_is_an_immutable_read_not_a_live_progress_cache():
    from dataclasses import FrozenInstanceError

    model = StudyPathSelection(overview(), ["e1"])
    key = ("section", "one")
    status = model.node_status(key)
    assert status.state == "partial"
    assert status.counts() == model.counts(key)
    with pytest.raises(FrozenInstanceError):
        status.selected_count = 100
    model.select(key)
    assert status.selected_count == 1
    assert model.node_status(key).state == "all"
    updated = overview()
    updated["stages"][0]["units"][0]["sections"][0]["entries"][0]["state"] = "added"
    model.refresh(updated)
    assert model.node_status(key).counts() == {
        "total_count": 3, "new_count": 1, "added_count": 2, "selected_count": 1,
    }


def test_review_selection_follows_same_hierarchical_tri_state_rules_independently():
    from kanamemory.study_path_selection import StudyPathReviewSelection

    source = {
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
                                    {"id": "e1", "kind": "learning", "content_id": "word:a", "state": "new"},
                                    {"id": "kana:a:hiragana", "kind": "kana", "content_id": "kana:a", "state": "added"},
                                    {"id": "ref:1", "kind": "reference", "content_id": "ref:1", "state": "new"},
                                ],
                            },
                            {
                                "id": "s2",
                                "entries": [
                                    {"id": "ref:2", "kind": "reference", "content_id": "ref:2", "state": "new"},
                                ],
                            },
                        ],
                    }
                ],
            }
        ]
    }
    review = StudyPathReviewSelection(source)
    assert review.node_status(("stage", "st1")).state == "all"
    assert review.node_status(("section", "s1")).counts() == {
        "total_count": 3, "reviewable_count": 2, "reviewed_count": 2, "paused_count": 0,
    }
    assert not review.node_status(("entry", "ref:1")).enabled
    assert not review.node_status(("section", "s2")).enabled
    assert review.toggle_plan(("section", "s2")) == ((), False)

    # Toggling an all-checked parent pauses all reviewable descendants (excluding references).
    members, paused = review.toggle_plan(("stage", "st1"))
    assert set(members) == {"word:a", "kana:a:hiragana"} and paused is True
    review.set_paused(members)
    assert review.state(("stage", "st1")) == "none"
    assert review.state(("entry", "e1")) == "none"
    assert review.state(("entry", "kana:a:hiragana")) == "none"

    # Re-enabling a single leaf turns ancestors partial; toggling partial parent restores all.
    members_one, paused_one = review.toggle_plan(("entry", "e1"))
    assert members_one == ("word:a",) and paused_one is False
    review.set_paused({"kana:a:hiragana"})
    assert review.state(("entry", "e1")) == "all"
    assert review.state(("section", "s1")) == "partial"
    assert review.state(("unit", "u1")) == "partial"
    assert review.state(("stage", "st1")) == "partial"
    members_all, paused_all = review.toggle_plan(("stage", "st1"))
    assert set(members_all) == {"word:a", "kana:a:hiragana"} and paused_all is False


def test_line_filter_scopes_selection_and_review_without_touching_other_line():
    source = {
        "stages": [
            {
                "id": "st_kana",
                "units": [{
                    "id": "u_kana",
                    "sections": [{
                        "id": "s_kana",
                        "entries": [
                            {"id": "k1", "kind": "kana", "content_id": "k1", "state": "completed"},
                        ],
                    }],
                }],
            },
            {
                "id": "st_mix",
                "units": [{
                    "id": "u_mix",
                    "sections": [
                        {
                            "id": "s_g",
                            "entries": [
                                {"id": "g1", "kind": "learning", "family": "grammar", "content_id": "grammar:1", "state": "completed"},
                                {"id": "g2", "kind": "learning", "family": "grammar", "content_id": "grammar:2", "state": "new"},
                            ],
                        },
                        {
                            "id": "s_w",
                            "entries": [
                                {"id": "w1", "kind": "learning", "family": "word", "content_id": "word:1", "state": "new"},
                                {"id": "e1", "kind": "learning", "family": "grammar", "domain": "expression", "content_id": "grammar:expr", "state": "added"},
                            ],
                        },
                    ],
                }],
            },
        ]
    }
    selection = StudyPathSelection(source)
    from kanamemory.study_path_selection import StudyPathReviewSelection

    review = StudyPathReviewSelection(source)

    assert not selection.has_line(("stage", "st_kana"), "grammar")
    assert not selection.has_line(("stage", "st_kana"), "word")
    assert selection.has_line(("stage", "st_mix"), "grammar")
    assert selection.has_line(("stage", "st_mix"), "word")
    assert not selection.has_line(("section", "s_w"), "grammar")
    assert selection.has_line(("section", "s_w"), "word")

    # Ticking the mixed stage under 语法 selects only new grammar entries.
    selection.toggle(("stage", "st_mix"), line_filter="grammar")
    assert selection.selected_entry_ids == ["g2"]
    assert selection.node_status(("stage", "st_mix"), line_filter="grammar").checked_count == 2
    assert selection.node_status(("stage", "st_mix"), line_filter="word").selected_count == 0

    # Switching to 词汇表达 and toggling selects only word/expression entries while preserving g2.
    selection.toggle(("stage", "st_mix"), line_filter="word")
    assert selection.selected_entry_ids == ["g2", "w1"]

    # Toggling 词汇表达 again unchecks only word/expression items (g2 stays selected, g1 is not removed).
    selection.toggle(("stage", "st_mix"), line_filter="word")
    assert selection.selected_entry_ids == ["g2"]
    assert selection.removed_entry_ids == ["e1"]

    # Review toggle under 语法 only pauses grammar members, leaving word/expression active.
    members_g, paused_g = review.toggle_plan(("stage", "st_mix"), line_filter="grammar")
    assert set(members_g) == {"grammar:1", "grammar:2"} and paused_g is True
    review.set_paused(members_g)
    assert review.state(("stage", "st_mix"), line_filter="grammar") == "none"
    assert review.state(("stage", "st_mix"), line_filter="word") == "all"
    assert review.state(("stage", "st_mix")) == "partial"


def test_grammar_taxonomy_nodes_share_leaf_selection_and_review_state_across_views():
    from kanamemory.grammar_taxonomy import GRAMMAR_CATEGORY_KIND, GRAMMAR_SECTION_KIND
    from kanamemory.study_path_selection import StudyPathReviewSelection

    source = {
        "stages": [{
            "id": "st1",
            "units": [{
                "id": "u1",
                "sections": [{
                    "id": "s1",
                    "entries": [
                        {"id": "grammar:topic:wa", "content_id": "grammar:topic:wa", "kind": "learning",
                         "family": "grammar", "title": "は", "state": "completed"},
                        {"id": "grammar:particle_mo:additive", "content_id": "grammar:particle_mo:additive",
                         "kind": "learning", "family": "grammar", "title": "も", "state": "new"},
                        {"id": "word:neko", "content_id": "word:neko", "kind": "learning",
                         "family": "word", "title": "猫", "state": "new"},
                    ],
                }],
            }],
        }]
    }
    selection = StudyPathSelection(source)
    review = StudyPathReviewSelection(source)

    cat_key = (GRAMMAR_CATEGORY_KIND, "case_particles_quantity")
    sec_mo = (GRAMMAR_SECTION_KIND, "additive_listing")
    assert selection.has_line(cat_key, "grammar")
    assert selection.node_status(cat_key, line_filter="grammar").counts() == {
        "total_count": 2, "new_count": 1, "added_count": 1, "selected_count": 0,
    }
    # Ticking a grammar taxonomy section selects the underlying leaf and updates stage status in 全部 view.
    selection.toggle(sec_mo, line_filter="grammar")
    assert selection.selected_entry_ids == ["grammar:particle_mo:additive"]
    assert selection.node_status(("stage", "st1")).selected_count == 1
    assert selection.state(("stage", "st1")) == "partial"

    # Pausing review on a grammar taxonomy section pauses only its grammar member.
    members, paused = review.toggle_plan(sec_mo, line_filter="grammar")
    assert members == ("grammar:particle_mo:additive",) and paused is True
    review.set_paused(members)
    assert review.state(sec_mo, line_filter="grammar") == "none"
    assert review.state(cat_key, line_filter="grammar") == "partial"
    assert review.state(("stage", "st1"), line_filter="word") == "all"
