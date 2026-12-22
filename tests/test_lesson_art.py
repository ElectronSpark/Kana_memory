"""Contract checks for optional, non-executable teaching illustrations."""
from copy import deepcopy
import json
import xml.etree.ElementTree as ET

import pytest

from kanamemory.lesson_art import Art, _PARTICLE_STYLE, validate_tokens
from kanamemory.lesson_diagram_scene import Scene, build_scene, estimated_width, svg_for_scene
from kanamemory.lesson_diagrams import accessible_description, validate_diagram
from kanamemory.native_answer_ui import _vector


def example():
    # Plain synthetic data: tests do not require an installed course pack.
    return {
        "kind": "flow", "label": "Grouping", "caption": "A < B & C",
        "nodes": [{"text": "first"}, {"text": "second"}],
        "illustration": {
            "template": "event-groups", "description": "Three equal groups",
            "fields": {
                "groups": ["A", "B", "C"], "count": 2, "total": "6",
                "quantity": ["2"],
                "sentence": [{"text": "箱", "ruby": "はこ"}, {"text": "を", "particle": True, "focus": True},
                             {"text": "分ける", "focus": True}, "。"],
            },
        },
    }


@pytest.mark.parametrize("width,scale", [(230, 1.5), (320, 1), (390, 1.5), (220, 3)])
def test_illustrated_scene_preserves_semantics_and_projects_native_geometry(width, scale):
    diagram = example()
    original = deepcopy(diagram)
    validate_diagram(diagram, strict_illustration=True)
    scene = build_scene(diagram, width, scale)
    assert diagram == original
    assert "Three equal groups" in scene["description"]
    assert diagram["caption"] in scene["description"]
    assert "Three equal groups" in accessible_description(diagram)
    assert scene["width"] == width
    assert scene["edges"] == []
    assert any(e["kind"] == "polygon" for e in scene["elements"])
    labels = {e["text"]: e for e in scene["elements"] if e["kind"] == "text"}
    assert labels["はこ"]["y"] < labels["箱"]["y"]
    assert labels["箱"]["x"] < labels["を"]["x"] or labels["箱"]["y"] < labels["を"]["y"]
    for t in labels.values():
        assert 0 <= t["x"] <= t["x"] + t["width"] <= width + .01
        assert 0 <= t["y"] <= t["y"] + t["size"] <= scene["height"] + .01
    from types import SimpleNamespace
    part = _vector(SimpleNamespace(_diagram_scene=scene))
    assert json.loads(json.dumps(part))["height"] == scene["height"]
    assert part["elements"] == scene["elements"]
    svg = ET.fromstring(svg_for_scene(scene))
    assert svg.find("{*}desc").text == scene["description"]
    assert svg.find("{*}polygon") is not None
    assert [n.text for n in svg.findall("{*}text")] == [
        e["text"] for e in scene["elements"] if e["kind"] == "text"]


@pytest.mark.parametrize("bad", [
    {"template": "unknown"}, {"fields": []}, {"fields": {}}, {"description": " "},
    {"extra": "bad"}, {"description": "x\x00y"}, {"template": "../bad"},
])
def test_bad_illustration_is_a_strict_error_but_legacy_lesson_still_opens(bad, monkeypatch):
    diagram = example()
    diagram["illustration"].update(bad)
    with pytest.raises(ValueError):
        validate_diagram(diagram, strict_illustration=True)
    legacy = {k: v for k, v in diagram.items() if k != "illustration"}
    actual = build_scene(diagram)
    monkeypatch.setattr("kanamemory.lesson_diagram_scene._standard_renderer", lambda kind: None)
    assert actual == build_scene(legacy)
    assert accessible_description(diagram) == accessible_description(legacy)


@pytest.mark.parametrize("tokens", [
    [], ["x"] * 65, [{"text": "で", "particle": 1}], [{"text": "字", "ruby": ""}],
    [{"text": "x", "extra": True}], ["x\ny"], ["x\x00y"], [None],
    [{"text": "本", "omitted_subject": 1}], [{"text": " ", "omitted_subject": True}],
    ["駅", {"text": "に", "omitted_subject": True}],
])
def test_invalid_sentence_tokens(tokens):
    with pytest.raises(ValueError):
        validate_tokens(tokens)


def test_badges_are_opt_in_and_ruby_is_not_a_particle():
    art = Art(Scene(320, 1))
    art.sentence(["この", {"text": "部屋", "ruby": "へや"}])
    assert all(e["kind"] == "text" for e in art.scene.elements)
    art.sentence([{"text": "へ", "particle": True}])
    assert all(e["kind"] == "text" for e in art.scene.elements)
    art.sentence([{"text": "へ", "particle": True, "focus": True}])
    assert any(e["kind"] != "text" for e in art.scene.elements)


@pytest.mark.parametrize("width,scale", [(340, 1), (230, 1.5), (220, 3)])
def test_focused_word_owns_the_background_not_the_nearby_particle(width, scale):
    art = Art(Scene(width, scale))
    art.sentence([{"text": "教室", "ruby": "きょうしつ"}, {"text": "は", "particle": True},
                  {"text": "こちら", "focus": True}, "です。"])
    texts = {e["text"]: e for e in art.scene.elements if e["kind"] == "text"}
    def behind(label):
        t = texts[label]
        x, y = t["x"] + t["width"] / 2, t["y"] + t["size"] / 2
        return any(e["kind"] == "rect" and e["x"] <= x <= e["x"] + e["w"]
                   and e["y"] <= y <= e["y"] + e["h"] for e in art.scene.elements)
    assert behind("こちら")
    assert not any(behind(t) for t in ("教室", "きょうしつ", "は", "です。"))
    assert texts["教室"]["baseline_y"] == texts["は"]["baseline_y"]


def test_unmarked_and_marked_japanese_share_a_baseline():
    art = Art(Scene(320, 1))
    art.sentence([{"text": "駅", "ruby": "えき"}, {"text": "へ", "particle": True}, "行く"])
    labels = {e["text"]: e for e in art.scene.elements if e["kind"] == "text"}
    assert len({round(labels[t]["y"] + labels[t]["size"], 4) for t in ("駅", "へ", "行く")}) == 1


@pytest.mark.parametrize("width,scale", [(340, 1), (230, 1.5), (220, 3)])
def test_omission_is_an_explicit_vector_on_the_first_line_only(width, scale):
    sentence = [{"text": "本", "ruby": "ほん"}, {"text": "を", "particle": True},
                {"text": "読んでいる", "focus": True}]
    art = Art(Scene(width, scale))
    art.sentence(sentence)
    assert not art.has_omitted_subject
    assert not any(e["kind"] == "ellipse" for e in art.scene.elements)
    sentence[0]["omitted_subject"] = True
    art = Art(Scene(width, scale))
    art.sentence(sentence)
    assert art.has_omitted_subject
    elements = art.scene.elements
    circle, = [e for e in elements if e["kind"] == "ellipse"]
    slash, = [e for e in elements if e["kind"] == "line"]
    assert slash["x1"] < circle["x"] < slash["x2"]
    assert slash["y2"] < circle["y"] < slash["y1"]
    words = [e for e in elements if e["kind"] == "text"]
    assert "".join(e["text"] for e in words) == "ほん本を読んでいる"
    ruby, first = words[:2]
    assert 0 < circle["x"] - circle["rx"] < circle["x"] + circle["rx"] < first["x"]
    assert ruby["baseline_y"] < first["y"] < circle["y"] < first["baseline_y"]


def test_omission_in_a_diagram_has_one_accessibility_note_and_no_spoken_symbol():
    diagram = example()
    before = accessible_description(diagram)
    diagram["illustration"]["fields"]["sentence"][0]["omitted_subject"] = True
    validate_diagram(diagram, strict_illustration=True)
    scene = build_scene(diagram)
    description = accessible_description(diagram)
    assert description == scene["description"] and before in description
    assert description.count("省略") == 1
    svg = ET.fromstring(svg_for_scene(scene))
    assert svg.find("{*}desc").text == description
    assert all("∅" not in node.text for node in svg.findall("{*}text"))
    assert any(node.get("stroke") for node in svg.findall("{*}ellipse"))


def test_only_the_transitive_example_marks_an_unspoken_actor():
    diagram = example()
    diagram["illustration"].update(template="event-change", fields={
        "shape": "door", "actor": True, "closed": "shut", "opened": "open",
        "views": [
            {"sentence": ["ドア", {"text": "が", "particle": True}, "開く。"], "label": "A"},
            {"sentence": [{"text": "ドア", "omitted_subject": True},
                          {"text": "を", "particle": True}, "開ける。"], "label": "B"},
        ],
    })
    validate_diagram(diagram, strict_illustration=True)
    scene = build_scene(diagram, 230, 1.5)
    assert accessible_description(diagram) == scene["description"]
    first, second = [e for e in scene["elements"] if e.get("text") == "ドア"]
    marker, = [e for e in scene["elements"] if e["kind"] == "ellipse" and e.get("stroke")]
    assert first["baseline_y"] < second["y"] < marker["y"] < second["baseline_y"]
    assert marker["x"] + marker["rx"] < second["x"]


def test_native_measurement_without_empty_line_support_does_not_trigger_fallback():
    def measure(text, size):
        if not text:
            raise ValueError("backend has no line to measure")
        return estimated_width(text, size)

    scene = build_scene(example(), measure=measure)
    assert scene["description"].startswith("Three equal groups")


def test_particle_styles_are_distinct_and_shared_by_labels_and_sentences():
    assert len(set(_PARTICLE_STYLE.values())) == len(_PARTICLE_STYLE) >= 72
    for text, (ink, fill, _) in _PARTICLE_STYLE.items():
        art = Art(Scene(320, 1))
        art.panel(60).badge(170, 30, text)
        art.sentence([{"text": text, "particle": True, "focus": True}])
        colors = {e.get("fill") for e in art.scene.elements}
        assert {ink, fill} <= colors
        assert [e["text"] for e in art.scene.elements if e["kind"] == "text"] == [text, text]


def test_narrow_wrap_keeps_the_particle_and_period_with_their_word():
    art = Art(Scene(230, 1.5))
    art.sentence(["あいうえお", {"text": "駅", "ruby": "えき"},
                  {"text": "へ", "particle": True}, "。"])
    labels = {e["text"]: e["baseline_y"] for e in art.scene.elements if e["kind"] == "text"}
    assert labels["あいうえお"] < labels["えき"] < labels["駅"] == labels["へ"] == labels["。"]


def test_clocks_and_arrow_share_the_bounded_interval():
    diagram = example()
    fields = {
        "guides": [{"at": at, "text": [label], "focus": False}
                   for at, label in ((.16, "A"), (.84, "B"))],
        "tracks": [{"tone": "green", "span": [.16, .84], "bounded": True,
                    "future": False, "events": [], "text": ["C"]}],
        "clocks": [{"hour": h, "minute": 0, "label": str(h)} for h in (9, 17)],
        "sentence": ["A to B"],
    }
    diagram["illustration"].update(template="time-tracks", fields=fields)
    validate_diagram(diagram, strict_illustration=True)
    scene = build_scene(diagram)
    start, end = [e["x"] + e["width"] / 2 for e in scene["elements"] if e.get("text") in ("9", "17")]
    arrow, = [e for e in scene["elements"] if e.get("arrow_tip")]
    assert start < end
    assert arrow["x1"] < arrow["x2"]
    assert (arrow["x1"], arrow["x2"]) == pytest.approx((start, end))
    fields["clocks"].reverse()
    with pytest.raises(ValueError):
        validate_diagram(diagram, strict_illustration=True)
    fields["clocks"].reverse()
    fields["guides"][0]["at"] = .25
    with pytest.raises(ValueError):
        validate_diagram(diagram, strict_illustration=True)


def test_lending_has_an_optional_deferred_reverse_arrow():
    diagram = example()
    fields = {
        "people": [
            dict(name=["A"], appearance="adult", role="owner", subject=False, particle="から"),
            dict(name=["B"], appearance="self", role="user", subject=True, particle=""),
        ],
        "object": dict(name=["C"], shape="book", role="item", particle="を"),
        "verb": ["借りる"], "direction": "loan", "sentence": ["A to B"],
    }
    diagram["illustration"].update(template="event-transfer", fields=fields)
    def arrows():
        validate_diagram(diagram, strict_illustration=True)
        return [(e["x2"] > e["x1"], e["dashed"]) for e in build_scene(diagram)["elements"]
                if e.get("arrow_tip")]

    assert arrows() == [(True, False)]
    fields["return_trip"] = {"text": [{"text": "返す", "ruby": "かえす"}], "label": "later"}
    assert arrows() == [(True, False), (False, True)]


def test_pack_illustrations_render_without_falling_back():
    from kanamemory.lesson_diagrams import catalogue

    for key, diagram in catalogue()[0].items():
        if "illustration" not in diagram:
            continue
        validate_diagram(diagram, strict_illustration=True)
        for width, scale in ((230, 1.5), (340, 1)):
            scene = build_scene(diagram, width, scale)
            assert scene["description"].startswith(diagram["illustration"]["description"]), key
            assert scene["description"] == accessible_description(diagram), key
            ET.fromstring(svg_for_scene(scene))


@pytest.mark.parametrize("stem,old,new", [
    ("行き", "ます", "ました"), ("先生", "です", "でした"),
    ("高", "い", "くない"), ("食べ", "る", "られる"), ("見", "る", "させる"),
])
def test_form_highlight_keeps_the_whole_ending(stem, old, new):
    from kanamemory.lesson_art_sequences import _changed_parts
    assert _changed_parts(stem + old, stem + new) == [
        [(stem, False), (ending, True)] for ending in (old, new)
    ]


def test_omitted_particle_has_clearance_before_the_first_word():
    from kanamemory.lesson_art import omitted_prefix_width
    art = Art(Scene(390, 1.5))
    size = 18
    width = omitted_prefix_width(size, "は")
    art._omission_mark(width / 2, 30, size, "は")
    mark = next(e for e in art.scene.elements if e["kind"] == "text")
    assert mark["x"] + mark["width"] < width - 1
