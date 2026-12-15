"""The four rules of the two-line design's first part (study_lines; pure, made-up routes).

The line of a lesson and of a section, each line's next section (optional
sections and finished lines left out), the suggestion (a: the only line without
unlearned content, b: route order, c: a grammar section made ready by a word
section; 深度优先: the route's next section) and the readiness verdict (the
floor min(templates, 3), the missing lessons in route order, ticked lessons
known), on hand-made overviews and readiness tables.
"""
import ast
from pathlib import Path

import pytest

from kanamemory import study_lines as lines
from kanamemory.route_mix.readiness import Readiness, choice_key


def entry(eid, family="word", domain=None, state="new", kind="learning", title=None):
    return {"id": eid, "content_id": eid, "kind": kind, "family": family, "domain": domain, "state": state,
            "title": title or eid}


def section(sid, *entries, optional=False, title=None):
    new = sum(item["state"] == "new" for item in entries)
    return {"id": sid, "title": title or sid, "entries": list(entries), "new_count": new, "optional": optional}


def overview(*sections):
    return {"stages": [{"id": "stage:1", "units": [{"id": "unit:1", "sections": list(sections)}]}]}


def grammar(eid, state="new"):
    return entry(eid, "grammar", None, state)


# ------------------------------------------------------------------ L1: the line of a lesson and of a section

@pytest.mark.parametrize("family, domain, line", [
    ("word", None, lines.WORD), ("grammar", "pronunciation", lines.WORD), ("grammar", "expression", lines.WORD),
    ("grammar", None, lines.GRAMMAR), ("grammar", "usage", lines.GRAMMAR), (None, None, None), ("kana", None, None)])
def test_words_rules_and_expressions_are_the_word_line_other_grammar_the_grammar_line(family, domain, line):
    assert lines.line_of(family, domain) == line


def test_taxonomy_and_line_progress_use_the_same_lesson_members():
    from kanamemory.grammar_taxonomy import build_grammar_taxonomy_tree

    entries = [entry("word"), entry("expression", "grammar", "expression"),
               entry("sound", "grammar", "pronunciation"), grammar("form"),
               entry("kana", kind="kana"), entry("ref", "grammar", kind="reference")]
    categories = build_grammar_taxonomy_tree(overview(section("mixed", *entries)))
    grammar_ids = [row["id"] for category in categories
                   for group in category["sections"] for row in group["entries"]]
    assert grammar_ids == [row["id"] for row in entries if lines.entry_line(row) == lines.GRAMMAR] == ["form"]


def test_a_section_is_grammar_only_when_all_its_lessons_are_of_the_grammar_line():
    assert lines.section_line(section("g", grammar("g1"), grammar("g2"))) == lines.GRAMMAR
    assert lines.section_line(section("m", grammar("g1"), entry("w1"))) == lines.WORD
    assert lines.section_line(section("e", entry("x1", "grammar", "expression"))) == lines.WORD
    assert lines.section_line(section("k", entry("あ", kind="kana", family=None))) is None
    assert lines.section_line(section("r", entry("ref", kind="reference", family=None))) is None
    # A kana entry beside lessons does not change the lessons' line.
    assert lines.section_line(section("gk", grammar("g1"), entry("あ", kind="kana", family=None))) == lines.GRAMMAR


# ------------------------------------------------------------------ L2: each line's next section

MIXED = overview(section("w1", entry("a", state="completed")), section("g1", grammar("p")),
                 section("opt", entry("o"), optional=True), section("w2", entry("b")),
                 section("g2", grammar("q")), section("w3", entry("c")))


def test_each_line_has_its_own_next_sections_in_route_order_and_optional_ones_are_skipped():
    assert [s["id"] for s in lines.next_sections(MIXED, 5)] == ["g1", "w2", "g2", "w3"]
    assert [s["id"] for s in lines.next_sections(MIXED, 5, lines.WORD)] == ["w2", "w3"]
    assert [s["id"] for s in lines.next_sections(MIXED, 1, lines.GRAMMAR)] == ["g1"]
    assert [s["id"] for s in lines.next_sections(MIXED, 2, lines.GRAMMAR)] == ["g1", "g2"]


def test_together_the_two_lines_are_the_route_order():
    """AC4: the two lines' next sections, merged by route position, are the route's next sections."""
    route = lines.next_sections(MIXED, 99)
    merged = sorted(lines.next_sections(MIXED, 99, lines.WORD) + lines.next_sections(MIXED, 99, lines.GRAMMAR),
                    key=route.index)
    assert merged == route


def test_a_finished_line_shows_nothing():
    done = overview(section("w1", entry("a", state="added")), section("g1", grammar("p")))
    result = lines.route_lines(done)
    assert [item.line for item in result.lines] == [lines.GRAMMAR]
    assert result.get(lines.WORD) is None


def test_while_the_route_asks_for_kana_first_the_lines_wait():
    kana = overview(section("k", entry("あ", kind="kana", family=None)), section("w", entry("a")),
                    section("g", grammar("p")))
    result = lines.route_lines(kana, breadth=True)
    assert result.lines == ()
    assert result.suggestion == lines.Suggestion(None, "k", "k")


# ------------------------------------------------------------------ L3: what to add first

def test_suggestion_a_the_only_line_without_unlearned_content():
    route = overview(section("w1", entry("a", state="added")), section("w2", entry("b")),
                     section("g1", grammar("p")))
    result = lines.route_lines(route, breadth=True)
    assert result.suggestion.line == lines.GRAMMAR and result.suggestion.section_id == "g1"
    assert result.suggestion.reason == ""


def test_suggestion_b_both_lines_with_unlearned_content_take_route_order():
    route = overview(section("w1", entry("a", state="started")), section("g0", grammar("o", state="added")),
                     section("g1", grammar("p")), section("w2", entry("b")))
    assert lines.route_lines(route, breadth=True).suggestion.section_id == "g1"
    nothing = overview(section("w2", entry("b")), section("g1", grammar("p")))
    assert lines.route_lines(nothing, breadth=True).suggestion.section_id == "w2"


def test_thorough_suggests_the_route_next_section_as_today():
    route = overview(section("w1", entry("a", state="added")), section("w2", entry("b")),
                     section("g1", grammar("p")))
    suggestion = lines.route_lines(route, breadth=False).suggestion
    assert (suggestion.line, suggestion.section_id) == (lines.WORD, "w2")


def test_no_suggestion_when_nothing_is_left():
    route = overview(section("w1", entry("a", state="completed")))
    result = lines.route_lines(route, breadth=True)
    assert result.lines == () and result.suggestion is None


# ------------------------------------------------------------------ L4: is a section ready

GATED = overview(section("w1", entry("a", state="completed")),
                 section("g1", grammar("p")),
                 section("w2", entry("b", title="猫"), entry("c", title="犬"), title="动物"),
                 section("w3", entry("d", title="鸟"), title="更多动物"))


def table(**rows):
    return Readiness(rows)


def test_counts_sum_over_the_lessons_and_the_floor_is_min_of_templates_and_three():
    readiness = table(p={"understanding": [("t1", ["a"]), ("t2", []), ("t3", ["a"])],
                         "application": [("t4", ["a"]), ("t5", ["b"])]})
    result = lines.route_lines(GATED, readiness=readiness, breadth=True)
    verdict = result.get(lines.GRAMMAR).verdict
    # understanding: 3 of 3; application: 1 of 2 below min(2, 3) = 2: missing b, in its section.
    assert verdict.counts == (("understanding", 3), ("application", 1))
    assert not verdict.ready
    assert verdict.missing == (lines.Missing("b", "猫", "w2", "动物"),)
    assert lines.counts_text(verdict.counts) == "按计划学后预计：理解 3／应用 1"


def test_a_lesson_with_few_templates_needs_only_those():
    readiness = table(p={"understanding": [("t1", ["a"])], "application": [("t2", []), ("t3", ["a"])]})
    verdict = lines.route_lines(GATED, readiness=readiness).get(lines.GRAMMAR).verdict
    assert verdict.ready and verdict.missing == ()


def test_ticked_lessons_count_as_known():
    readiness = table(p={"application": [("t1", ["b"]), ("t2", ["c"]), ("t3", ["d"])]})
    before = lines.route_lines(GATED, readiness=readiness).get(lines.GRAMMAR).verdict
    assert [item.entry_id for item in before.missing] == ["b", "c", "d"]
    after = lines.route_lines(GATED, readiness=readiness, ticked=("b", "c", "d")).get(lines.GRAMMAR).verdict
    assert after.ready and after.counts == (("application", 3),)


def test_the_cheapest_templates_are_named_first_and_unreachable_lessons_are_counted():
    readiness = table(p={"application": [("t1", ["b", "c", "d"]), ("t2", ["d"]), ("t3", ["x"])]})
    verdict = lines.route_lines(GATED, readiness=readiness).get(lines.GRAMMAR).verdict
    # Floor 3 with nothing met: every template is needed; x is no lesson of this route.
    assert [item.entry_id for item in verdict.missing] == ["b", "c", "d"]
    assert verdict.unreachable == 1
    one = table(p={"application": [("t1", ["b", "c"]), ("t2", ["d"]), ("t3", [])]})
    # Floor 3, one met: the two cheapest of the others; t2 (one lesson) before t1 (two).
    assert [m.entry_id for m in lines.route_lines(GATED, readiness=one).get(lines.GRAMMAR).verdict.missing] == \
        ["b", "c", "d"]


def test_optional_word_benefit_is_individual_and_does_not_steer_the_next_section():
    route = overview(section("g", grammar("p")),
                     section("extra", entry("b"), entry("c"), entry("d"), optional=True),
                     section("w", entry("a")))
    ready = table(p={"application": [("t1", ["b"]), ("t1", ["c"]), ("t2", ["b"])],
                     "understanding": [("t3", ["b", "c"]), ("t4", ["d"]), ("t4", []), ("t5", ["b"])]})
    result = lines.route_lines(route, readiness=ready, breadth=True)
    assert result.suggestion.section_id == "g"
    before = result.get(lines.GRAMMAR).verdict
    assert before.missing == () and not before.unreachable
    assert before.optional_words == (
        lines.WordBenefit("b", "b", (("understanding", 1), ("application", 2))),
        lines.WordBenefit("c", "c", (("application", 1),)),
    )
    after = lines.route_lines(route, readiness=ready, ticked=["b"]).get(lines.GRAMMAR).verdict
    assert after.counts == (("understanding", 2), ("application", 2))
    assert after.selection_gains == (("understanding", 1), ("application", 2))
    assert not before.selection_gains
    both = lines.route_lines(route, readiness=ready, ticked=["b", "c", "d"]).get(lines.GRAMMAR).verdict
    assert both.selection_gains == (("understanding", 2), ("application", 2))
    assert both.counts == (("understanding", 3), ("application", 2))
    assert not lines.route_lines(route, readiness=ready, ticked=[]).get(lines.GRAMMAR).verdict.selection_gains
    assert after.optional_words == (lines.WordBenefit("c", "c", (("understanding", 1),)),)


def test_paired_word_gains_are_only_joint_never_duplicate_or_required():
    route = overview(section("g", grammar("p"), grammar("q")),
                     section("extra", entry("b"), entry("a"), entry("c"), optional=True),
                     section("w", entry("d")))
    ready = table(p={"understanding": [("first", ["b", "a"]), ("first", ["a", "b"]),
                                        ("easy", ["b", "a"]), ("easy", []),
                                        ("single", ["b", "a"]), ("single", ["c"]),
                                        ("two", ["b", "a"]), ("too_many", ["a", "b", "c"]),
                                        ("mixed", ["a", "d"])]},
                  q={"application": [("first", ["a", "b"])]})

    def report(*ticked):
        return lines.route_lines(route, readiness=ready, ticked=ticked).get(lines.GRAMMAR).verdict

    assert report().word_pairs == (
        lines.WordPairBenefit(("b", "a"), ("b", "a"), (("understanding", 2), ("application", 1)), ("p", "q")),)
    assert not report().missing and not report().unreachable
    assert [pair.entry_ids for pair in report("a").word_pairs] == [("b", "c")]
    assert report("a", "b").selection_gains == (("understanding", 3), ("application", 1))
    assert not report("b", "a").word_pairs


def test_unselected_optional_word_never_joins_the_bulk_action():
    route = overview(section("g", grammar("p")), section("extra", entry("b"), optional=True),
                     section("w", entry("a")))
    ready = table(p={"application": [("t1", ["b"]), ("t2", ["a"]), ("t3", ["a", "b"])]})
    verdict = lines.route_lines(route, readiness=ready).get(lines.GRAMMAR).verdict
    assert [m.entry_id for m in verdict.missing] == ["a"]
    assert verdict.optional_words[0].gains == (("application", 1),)


def test_local_optional_has_priority_only_if_it_actually_adds_questions():
    route = overview(section("extra", entry("b"), entry("c"), optional=True),
                     section("completed", grammar("done", state="completed")),
                     section("local", entry("a"), entry("d"), optional=True), section("g", grammar("p")))
    ready = table(p={"application": [("t1", ["b"]), ("t2", ["b"]), ("t3", ["c"]), ("t4", ["c"]),
                                     ("t5", ["a"]), ("t6", ["d", "b"])]})
    choices = lines.route_lines(route, readiness=ready).get(lines.GRAMMAR).verdict.optional_words
    assert [word.entry_id for word in choices] == ["a", "b"]


def test_choice_keys_are_not_shown():
    readiness = table(p={"application": [("t1", [])], choice_key("application"): [("t1", [])]})
    assert lines.route_lines(GATED, readiness=readiness).get(lines.GRAMMAR).verdict.counts == (("application", 1),)


def test_without_the_lessons_in_the_table_there_is_no_verdict():
    assert lines.route_lines(GATED).get(lines.GRAMMAR).verdict is None
    other = table(zzz={"understanding": [("t1", [])]})
    assert lines.route_lines(GATED, readiness=other).get(lines.GRAMMAR).verdict is None


def test_suggestion_c_a_grammar_section_made_ready_by_a_word_section():
    route = overview(section("w1", entry("a", state="completed")), section("g1", grammar("p"), title="は"),
                     section("w2", entry("b", title="猫"), title="动物"))
    readiness = table(p={"application": [("t1", ["b"])]}, b={})
    result = lines.route_lines(route, readiness=readiness, breadth=True)
    assert result.suggestion == lines.Suggestion(
        lines.WORD, "w2", "动物", "「は」的题还要用到 1 项没加入的内容，先加「动物」。")
    # Ticking the word makes the grammar section ready: the suggestion is the grammar section again.
    ready = lines.route_lines(route, readiness=readiness, ticked=("b",), breadth=True)
    assert ready.suggestion == lines.Suggestion(lines.GRAMMAR, "g1", "は")
    # Under 深度优先 the route's next section stays the suggestion.
    assert lines.route_lines(route, readiness=readiness, breadth=False).suggestion.section_id == "g1"


def test_readiness_ids_are_the_lessons_of_each_lines_next_section():
    assert lines.readiness_ids(GATED) == ("b", "c", "p")


def test_the_module_imports_no_toga_store_or_app():
    tree = ast.parse(Path(lines.__file__).read_text(encoding="utf-8"))
    names = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    names |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert names <= {"__future__", "collections.abc", "dataclasses", "route_mix.readiness"}


def test_node_line_progress_separates_grammar_and_word_expression_lines():
    route = {
        "stages": [
            {
                "id": "st_kana",
                "title": "假名",
                "units": [{
                    "id": "u_kana",
                    "title": "五十音",
                    "sections": [{
                        "id": "s_kana",
                        "title": "清音",
                        "entries": [
                            {"id": "k1", "kind": "kana", "state": "completed"},
                            {"id": "r1", "kind": "reference", "state": "new"},
                        ],
                    }],
                }],
            },
            {
                "id": "st_main",
                "title": "基础",
                "units": [{
                    "id": "u_main",
                    "title": "寒暄与判断",
                    "sections": [
                        {
                            "id": "s_g",
                            "title": "语法",
                            "entries": [
                                grammar("g1", state="completed"),
                                grammar("g2", state="started"),
                                grammar("g3", state="added"),
                                grammar("g4", state="new"),
                            ],
                        },
                        {
                            "id": "s_w",
                            "title": "词与表达",
                            "entries": [
                                entry("w1", state="completed"),
                                {"id": "expr1", "content_id": "expr1", "kind": "learning", "family": "grammar",
                                 "domain": "expression", "state": "completed"},
                                {"id": "pron1", "content_id": "pron1", "kind": "learning", "family": "grammar",
                                 "domain": "pronunciation", "state": "added"},
                                entry("w2", state="new"),
                            ],
                        },
                    ],
                }],
            },
        ]
    }
    assert lines.node_line_progress(route["stages"][0]) == ()
    progress = lines.node_line_progress(route)
    assert progress == (
        lines.LineProgress(lines.GRAMMAR, total=4, added=3, started=1, completed=1),
        lines.LineProgress(lines.WORD, total=4, added=3, started=0, completed=2),
    )
    assert progress[0].title == "语法" and progress[0].percent == 25 and progress[0].new_count == 1
    assert progress[1].title == "词汇表达" and progress[1].percent == 50 and progress[1].new_count == 1
    assert lines.line_progress_text(progress[0]) == "语法：初学完成 1/4 项（25%） · 学习中 1 项 · 已加入 3/4 项"
    assert lines.line_progress_text(progress[1]) == "词汇表达：初学完成 2/4 项（50%） · 已加入 3/4 项"
    assert lines.line_progress_compact(progress[0]) == "语法 初学完成 1/4（25%） · 学习中 1 · 已加 3"
    assert lines.line_progress_compact(progress[1], include_added=False) == "词汇表达 初学完成 2/4（50%）"
    assert lines.line_progress_for(route["stages"][1]["units"][0]["sections"][0], lines.WORD) is None
    assert lines.line_progress_lines(route["stages"][1]) == (
        "语法：初学完成 1/4 项（25%） · 学习中 1 项 · 已加入 3/4 项",
        "词汇表达：初学完成 2/4 项（50%） · 已加入 3/4 项",
    )


def test_selection_entry_line_matches_study_lines_entry_line():
    from kanamemory.study_path_selection import _entry_line

    samples = [
        {"kind": "learning", "family": "word"},
        {"kind": "learning", "family": "word", "domain": "expression"},
        {"kind": "learning", "family": "grammar"},
        {"kind": "learning", "family": "grammar", "domain": "grammar"},
        {"kind": "learning", "family": "grammar", "domain": "expression"},
        {"kind": "learning", "family": "grammar", "domain": "pronunciation"},
        {"kind": "kana", "family": "kana"},
        {"kind": "reference"},
    ]
    for sample in samples:
        assert _entry_line(sample) == lines.entry_line(sample)


def test_grammar_taxonomy_has_unique_ids_and_builds_3_level_tree_with_fallback():
    from kanamemory import grammar_taxonomy as gt

    seen_cats: set[str] = set()
    seen_secs: set[str] = set()
    seen_items: list[str] = []
    for cat_id, cat_title, sections in gt.GRAMMAR_TAXONOMY:
        assert cat_id not in seen_cats and cat_title
        seen_cats.add(cat_id)
        for sec_id, sec_title, item_ids in sections:
            assert sec_id not in seen_secs and sec_title and item_ids
            seen_secs.add(sec_id)
            seen_items.extend(item_ids)
    assert len(seen_cats) == 15
    assert len(seen_secs) == 82
    assert len(seen_items) == 346 and len(set(seen_items)) == 346

    sample_overview = {
        "stages": [{
            "id": "st1",
            "units": [{
                "id": "u1",
                "sections": [{
                    "id": "s1",
                    "entries": [
                        {"id": "k1", "content_id": "k1", "kind": "kana", "title": "あ", "state": "completed"},
                        {"id": "w1", "content_id": "w1", "kind": "learning", "family": "word", "title": "猫", "state": "new"},
                        {"id": "expr1", "content_id": "expr1", "kind": "learning", "family": "grammar",
                         "domain": "expression", "title": "ありがとう", "state": "new"},
                        {"id": "grammar:topic:wa", "content_id": "grammar:topic:wa", "kind": "learning",
                         "family": "grammar", "title": "は：话题", "state": "completed"},
                        {"id": "grammar:copula:polite", "content_id": "grammar:copula:polite", "kind": "learning",
                         "family": "grammar", "title": "です：礼貌判断", "state": "started"},
                        {"id": "grammar:custom:extra1", "content_id": "grammar:custom:extra1", "kind": "learning",
                         "family": "grammar", "title": "〜がてら：顺便", "state": "new"},
                    ],
                }],
            }],
        }]
    }
    tree = gt.build_grammar_taxonomy_tree(sample_overview)
    assert [cat["id"] for cat in tree] == [
        "predication_reference",
        "case_particles_quantity",
        gt.CUSTOM_GRAMMAR_CATEGORY_ID,
    ]
    assert tree[0]["sections"][0]["id"] == "copula_and_ka"
    assert tree[0]["progress"] == {"total": 1, "added": 1, "started": 1, "completed": 0, "new": 0}
    assert tree[1]["sections"][0]["id"] == "topic_and_subject"
    assert tree[1]["progress"] == {"total": 1, "added": 1, "started": 0, "completed": 1, "new": 0}
    assert tree[2]["title"] == gt.CUSTOM_GRAMMAR_CATEGORY_TITLE
    assert tree[2]["sections"][0]["title"] == "〜がてら"
    nodes = list(gt.grammar_taxonomy_nodes(tree))
    assert [key for key, _, depth in nodes if depth == 2] == [
        ("entry", "grammar:copula:polite"),
        ("entry", "grammar:topic:wa"),
        ("entry", "grammar:custom:extra1"),
    ]
