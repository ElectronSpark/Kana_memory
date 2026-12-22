"""Project actual Toga widget trees used by static example and word pages."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import toga

from kanamemory import native_widget_controls as projection, ui_components as ui
from kanamemory import sentence_annotation_ui, text_layout
from kanamemory import app as app_module
from kanamemory.lesson_diagram_scene import build_scene
from kanamemory.native_study_pages import StudyPage
from kanamemory.pitch_display import build_pitch_block


def find(item, kind):
    if item["kind"] == kind:
        yield item
    for child in item.get("children", ()):
        yield from find(child, kind)


def test_detail_diagram_passes_scene_dimensions_and_caption_to_android():
    canvas = toga.Canvas()
    diagram = dict(kind="scale", label="年龄", nodes=[dict(text="妹妹"), dict(text="自己")],
                   axis=["年幼", "年长"], caption="比较年龄")
    for width in (320, 480):
        scene = canvas._diagram_scene = build_scene(diagram, width=width)
        spec = projection.widget_part(StudyPage(), canvas, "learning_detail")
        assert spec["kind"] == "answer_vector"
        assert spec["width"] == width and spec["height"] == scene["height"] > 0
        words = [element["text"] for element in spec["elements"] if element["kind"] == "text"]
        assert {"妹妹", "自己", "比较年龄"} <= set(words)


def linked_label(widget, spans, callback):
    def utf16(position):
        return len(widget.text[:position].encode("utf-16-le")) // 2

    widget._kana_link_state = {
        "text": widget.text, "callback": callback,
        "offsets": tuple((utf16(span["start"]), utf16(span["end"]), span["kana_id"]) for span in spans),
    }


def test_example_widget_keeps_measured_word_cells_annotation_links_and_compact_speaker(monkeypatch):
    text = "𠮷野で新しい機械。\nまた。"
    parts = [(0, 2, "よしの", 1), (3, 6, "あたらしい", 4), (6, 8, "きかい", 2)]
    monkeypatch.setattr(sentence_annotation_ui, "_annotation_plan", lambda _: {
        "text": text,
        "segments": [dict(start=a, end=b, surface=text[a:b], reading=r, accent_number=n) for a, b, r, n in parts],
    })
    monkeypatch.setattr(text_layout, "font_scale", lambda: 1)
    app = SimpleNamespace(platform=SimpleNamespace(link_kana_label=linked_label))
    selected, played = [], []
    sentence = sentence_annotation_ui.build_sentence_block(
        app, text, available_width=180, size=20,
        highlight_spans=({"start": 1, "end": 2, "quote": "野"},),
        links=({"start": 0, "end": 2, "reference_ids": ["word", "place"]},),
        on_select=selected.append,
        preferences={"furigana": True, "number": True},
    )
    speaker = ui.speaker_button(lambda _: played.append(text))
    ui.mark_native_answer(speaker, repeatable=True)
    row = ui.row(ui.col(sentence, flex=1), speaker)
    assert isinstance(row, toga.Box) and isinstance(speaker, toga.Button)

    page = StudyPage()
    projected = projection.widget_part(page, row, "example")
    body, play = projected["children"]
    assert projected["kind"] == "row" and projected["align"] == "top"
    assert body["weight"] == 1
    assert play["compact"] and play["repeatable"] and "weight" not in play
    cells = next(find(body, "flow"))["children"]
    assert "".join(cell["text"] for cell in cells) == text.replace("\n", "")
    assert [(c["text"], c["reading"]) for c in cells if c["reading"]] == [
        ("𠮷野", "よしの①"), ("新しい", "あたらしい④"), ("機械", "きかい②"),
    ]
    assert [c["text"] for c in cells if c["breakBefore"]] == ["また。"]
    assert cells[0]["highlight"] == [[2, 3]] and cells[0]["teachingHighlight"]
    fragment = cells[0]["links"][0]
    assert (fragment["start"], fragment["end"]) == (0, 3)
    page.actions[fragment["id"]]()
    page.actions[play["id"]]()
    assert selected == [["word", "place"]] and played == [text]


@pytest.mark.parametrize("masked", [False, True])
def test_pitch_mora_grid_projects_as_flow_and_keeps_detail_natural_width(monkeypatch, masked):
    monkeypatch.setattr(text_layout, "font_scale", lambda: 2)
    app = SimpleNamespace(main_window=SimpleNamespace(size=SimpleNamespace(width=215)))
    details = Mock()
    # Multiple source rows at narrow width and large type; native Flow can
    # regroup them without discarding the mora and its pitch mark pairing.
    record = {"reading": "ティッシュ", "pitch_accent": [
        {"reading": "ティッシュ", "raw": "1", "source_form": "ティッシュ", "source_ids": ["dictionary"]},
    ]}
    pitch = build_pitch_block(app, record, masked=masked)
    assert isinstance(pitch, toga.Box)
    assert len(pitch.children[0].children) > 2
    detail = ui.button("词条", lambda _: details(), width=68)
    row = ui.row(ui.col(pitch, flex=1), detail)
    page = StudyPage()
    projected = projection.widget_part(page, row, "word")
    body, button = projected["children"]
    assert body["weight"] == 1 and button["compact"] and "weight" not in button
    assert any(c["text"] == "调号 [1]" for c in find(body, "text"))
    cells = next(find(body, "flow"))["children"]
    if masked:
        assert [c["text"] for c in cells] == ["-", "_", "_"]
        assert all(c["style"] == "pitch_mark" and not c["reading"] for c in cells)
    else:
        assert [(c["text"], c["reading"], c["pitchMark"]) for c in cells] == [
            ("ティ", "-", True), ("ッ", "_", True), ("シュ", "_", True),
        ]
    page.actions[button["id"]]()
    details.assert_called_once()


def test_parenthetical_text_uses_only_resolved_compatibility_readings(monkeypatch):
    text = "電車（でんしゃ）の切符（きっぷ） · 注（保留）"
    label = ui.label(text, wrap=False)
    ranges = [[0, 8, "電車", "でんしゃ"]]
    bridge = Mock()
    bridge.exportReadings.return_value = "[[0,8,\"電車\",\"でんしゃ\"]]"
    monkeypatch.setattr(projection, "current_platform", "android")
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=lambda _: bridge))
    result = projection.widget_part(StudyPage(), label, "word")
    assert result["text"] == text
    assert result["resolvedReadings"] == ranges
    bridge.exportReadings.assert_called_once_with(label._impl.native, text)

    from kanamemory.native_answer_ui import answer_page
    monkeypatch.setattr(toga.platform, "current_platform", "android")
    for route in ("ai_feedback", "learning_feedback_detail"):
        projected = answer_page(SimpleNamespace(), route, [label])()
        assert projected.body[0]["resolvedReadings"] == ranges
    prompt = answer_page(SimpleNamespace(), "learning_question", [label], answer_id="test")()
    assert "resolvedReadings" not in prompt.body[0]


@pytest.mark.parametrize("base, kana, reading", [
    ("末", "に", False), ("場合", "は", False), ("絶対", "に", False), ("十分", "に", False),
    ("歯", "は", True), ("二", "に", True), ("撮", "と", True), ("末", "すえ", True),
])
def test_feedback_parentheses_preserve_optional_grammar(monkeypatch, base, kana, reading):
    import json
    from kanamemory.native_answer_ui import answer_page
    from kanamemory.structured_lesson_ui import lesson_label

    text = f"{base}（{kana}）"
    spans = [[0, len(text), base, kana]]
    bridge = Mock()
    bridge.exportReadings.return_value = json.dumps(spans)
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=lambda _: bridge))
    monkeypatch.setattr(toga.platform, "current_platform", "android")
    monkeypatch.setattr(projection, "current_platform", "android")
    plain = ui.label(text, wrap=False)
    for route, view in (("learning_feedback", plain), ("learning_feedback_detail", plain),
                        ("learning_intro", lesson_label(ui, text)), ("learning_detail", plain)):
        spec = (projection.widget_part(StudyPage(), view, route) if route == "learning_detail"
                else answer_page(SimpleNamespace(), route, [view])().body[0])
        assert spec["text"] == text
        assert spec.get("resolvedReadings", []) == (spans if reading else [])


@pytest.mark.parametrize("mode", ["visible", "known", "question"])
def test_lesson_readings_follow_the_visible_quote_only(monkeypatch, mode):
    from kanamemory import card_quote_readings as cards, question_readings
    from kanamemory.native_answer_ui import answer_page
    from kanamemory.structured_lesson_ui import block_widget, unbroken_groups

    data = {"滑って": [[0, 1, "すべ", "course", ["滑る", "すべる"]]]}
    monkeypatch.setattr(cards, "quotes_for", lambda *_: data)
    monkeypatch.setattr(question_readings, "course_words", lambda: {("滑る", "すべる"): {"slide"}})
    monkeypatch.setattr(question_readings, "_lesson_forms", lambda _: ({"滑"}, {"すべる"}))
    monkeypatch.setattr(toga.platform, "current_platform", "android")
    monkeypatch.setattr(projection, "current_platform", "android")
    question = dict(kind="vocab_reading", target_id="slide", family="word", answer="すべる")
    readings = cards.CardReadings("test", question if mode == "question" else None,
                                  known_ids={"slide"}, furigana=mode != "known")
    source = "「滑って」　「場合（は）」　注（中文）"
    block = dict(kind="pattern", label="用法", text=source)
    view = block_widget(ui, block, readings=readings)
    expected = source.replace("滑", "滑（すべ）") if mode == "visible" else unbroken_groups(source)
    resolved = [[1, 6, "滑", "すべ"]] if mode == "visible" else []
    # The Android compatibility label has also picked up an optional particle.
    start = expected.index("場合")
    bridge = Mock()
    import json
    bridge.exportReadings.return_value = json.dumps(resolved + [[start, start + 5, "場合", "は"]])
    monkeypatch.setitem(sys.modules, "java", SimpleNamespace(jclass=lambda _: bridge))
    for route in ("learning_intro", "learning_card", "learning_guide", "learning_question",
                  "learning_prerequisite", "learning_detail"):
        page = (projection.widget_part(StudyPage(), view, route) if route == "learning_detail"
                else answer_page(SimpleNamespace(), route, [view])().body[0])
        label = page["children"][1]
        assert label["text"] == expected
        assert label.get("resolvedReadings", []) == resolved and "cueRuby" not in label
    assert view._feedback_fragment["block"]["text"] == source


def test_human_recording_uses_compact_action_without_changing_source_callback(monkeypatch):
    monkeypatch.setattr(app_module, "audio_file_available", lambda _: True)
    app = SimpleNamespace(play_recording=Mock(), open_url=Mock())
    audio = {"author": "作者", "license": "CC BY 4.0", "source_url": "https://example.com/audio",
             "text": "電車"}
    recording, source = app_module.KanaMemory.recording_controls(app, {"recordings": [audio]})
    page = StudyPage()
    row, attribution = projection.widget_parts(page, (recording, source), "recording")
    caption, play = row["children"]
    assert caption["weight"] == 1 and "真人录音" in caption["text"]
    assert play["compact"] and "weight" not in play
    page.actions[play["id"]]()
    page.actions[attribution["id"]]()
    app.play_recording.assert_called_once_with(audio)
    app.open_url.assert_called_once_with(audio["source_url"], title="录音出处", summary="電車")


def test_long_pattern_wraps_between_examples_without_splitting_ruby():
    from kanamemory.structured_lesson_ui import unbroken_groups
    text = "「海（うみ）で泳（およ）ぐ」　／　「川（かわ）を泳（およ）ぐ」　→　「泳（およ）ぎます・泳（およ）がない」"
    lines = unbroken_groups(text).splitlines()
    assert len(lines) > 1 and "　".join(lines) == text
    assert all(not line.endswith(("／", "→")) for line in lines)
