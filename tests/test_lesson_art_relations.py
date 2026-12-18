"""Exercise the relation artwork without an installed content pack."""

from copy import deepcopy
import unittest

from kanamemory.lesson_art import Art
from kanamemory.lesson_art_places import MINT
from kanamemory.lesson_art_relations import render
from kanamemory.lesson_diagram_scene import Scene


def _diagram(kind, label, nodes, edges=(), **fields):
    return {
        "kind": kind, "label": label, "nodes": [{"text": node} for node in nodes],
        "edges": [{"from": source, "to": target, "text": text} for source, target, text in edges],
        **fields,
    }


def _render(diagram, width=320, scale=1):
    a = Art(Scene(width, scale))
    assert render(a, diagram)
    return a


def _printed(art):
    return [element for element in art.scene.elements if element["kind"] == "text"]


def _check_dialogue(width, scale):
    diagram = _diagram("roles", "把疑问提出给对方", ["提问者", "先生"], [(0, 1, "先生に質問する")])
    original = deepcopy(diagram)
    art = _render(diagram, width, scale)
    assert diagram == original
    assert art.has_omitted_subject
    text = _printed(art)
    assert sum(element["text"] == "に" for element in text) == 1
    utterance = next(element for element in text if element["text"] == "質問する")
    center_x = utterance["x"] + utterance["width"] / 2
    center_y = utterance["y"] + utterance["size"] / 2
    assert any(
        box["kind"] == "rect" and box["fill"] == MINT
        and box["x"] < center_x < box["x"] + box["w"]
        and box["y"] < center_y < box["y"] + box["h"]
        for box in art.scene.elements
    )
    for element in text:
        assert 0 <= element["x"] <= element["x"] + element["width"] <= width + .01
        assert 0 <= element["y"] <= element["baseline_y"] <= art.y


def _check_borrowing():
    art = _render(_diagram("roles", "去图书馆借书", ["図書館", "看书的人"],
                           [(0, 1, "借书"), (1, 0, "図書館に行く")]), 220, 1.5)
    printed = {element["text"]: element for element in _printed(art)}
    assert printed["借书"]["baseline_y"] < printed["図書館に行く"]["y"]
    arrows = [element for element in art.scene.elements if element.get("arrow_tip")]
    assert [edge["x2"] > edge["x1"] for edge in arrows] == [True, False]


def _check_branch_labels():
    art = _render(_diagram("branch", "先确认类别，再选变形路径", ["动词", "五段", "一段", "不规则"],
                           [(0, 1, "五段"), (0, 2, "一段"), (0, 3, "另记")]))
    words = [element["text"] for element in _printed(art)]
    assert words.count("五段") == words.count("一段") == 1
    assert "另记" in words and "不规则" in words


def _check_passing_a_station():
    art = _render(_diagram("route", "经过而不停留", ["前一站", "駅", "更远处"],
                           [(0, 1, ""), (1, 2, "駅を過ぎる")]), 220, 1.5)
    arrows = [element for element in art.scene.elements if element.get("arrow_tip")]
    assert len(arrows) == 2
    assert arrows[0]["x1"] < arrows[0]["x2"] < arrows[1]["x1"] < arrows[1]["x2"]
    assert not art.has_omitted_subject


class RelationArtworkTests(unittest.TestCase):
    def test_dialogue_keeps_explicit_particles_and_the_omission_inside_the_speech_bubble(self):
        for width, scale in [(220, 1.5), (320, 1), (390, 1.5)]:
            with self.subTest(width=width, scale=scale):
                _check_dialogue(width, scale)

    def test_borrowing_and_return_direction_labels_stay_on_separate_rows(self):
        _check_borrowing()

    def test_branch_label_matching_its_outcome_is_shown_once(self):
        _check_branch_labels()

    def test_passing_a_station_keeps_two_forward_route_segments(self):
        _check_passing_a_station()

    def test_dialogue_wraps_at_the_particle_and_keeps_the_verb_whole(self):
        diagram = _diagram("roles", "询问与答复", ["自己", "駅"],
                           [(0, 1, "時間を問い合わせる"), (1, 0, "答复")])
        text = {element["text"]: element for element in _printed(_render(diagram, 220, 1.5))}
        assert "る" not in text
        assert text["時間"]["baseline_y"] < text["問い合わせる"]["baseline_y"]
