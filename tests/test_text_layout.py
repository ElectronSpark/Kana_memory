"""Layout constraints must follow the actual allocation, including nested rows."""
import math
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from toga.style import Pack
from travertino.node import Node
from travertino.size import at_least

from kanamemory import text_layout


from support.text_layout_support import leaf


@pytest.fixture
def phone(monkeypatch):
    from kanamemory import ui_components as ui

    def box(*, children, style):
        node = Node(style, children=list(children))
        node.style._assigned_applicator = SimpleNamespace(node=node)
        node.intrinsic.width = at_least(0)
        node.intrinsic.height = at_least(0)
        return node

    monkeypatch.setattr(ui, "current_platform", "android")
    monkeypatch.setattr(ui.toga, "Box", box)
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: True)
    return ui


@pytest.mark.parametrize("width,height,header", [(384, 778, 64), (412, 896, 60), (360, 640, 60)])
def test_right_thumb_ratings_follow_the_visible_pane_and_survive_resize(phone, width, height, header):
    scroll = phone.col(flex=1)
    buttons = [phone.col(flex=1, height=48, margin_bottom=6) for _ in range(4)]
    rows = phone.rating_rows(*buttons)
    _, hard, good, _ = buttons
    assert [[b._native_answer["style"] for b in row.children] for row in rows] == [
        ["easy", "good"], ["again", "hard"]]
    dock = phone.answer_dock(*rows)
    frame = phone.answer_frame(scroll, dock)
    footer = frame.children[-1]
    pane = height - header
    for available in (pane, 320, pane):
        frame.style._layout_node(width, available, True, True)
        top = footer.layout.content_top
        assert top == scroll.layout.content_height >= available * .59
        if available == 320:
            assert top + footer.layout.content_height + 8 == available
            continue
        # Reference portrait. All four centres in blue, bottom right in red.
        for row in rows:
            for button in row.children:
                x = footer.layout.content_left + button.layout.content_left + button.layout.content_width / 2
                y = header + top + row.layout.content_top + button.layout.content_height / 2
                assert .20 < x / width < .84 and .64 < y / height < .82
                if button is good:
                    assert .70 < x / width < .76 and .64 < y / height < .75
                elif button is hard:
                    assert .70 < x / width < .76 and .75 < y / height < .80


@pytest.mark.parametrize("row_count", [1, 2])
def test_secondary_tools_use_the_gap_below_the_same_rating_position(phone, row_count):
    def position(with_tools):
        scroll = phone.col(flex=1)
        rows = [phone.col(height=48, margin_bottom=6) for _ in range(row_count)]
        tools = phone.col(height=54, margin_top=10) if with_tools else None
        dock = phone.answer_dock(*rows, tools=tools)
        frame = phone.answer_frame(scroll, dock)
        frame.style._layout_node(384, 714, True, True)
        top = frame.children[-1].layout.content_top
        if tools:
            assert tools.layout.content_top > rows[-1].layout.content_top + 48
            assert top + tools.layout.content_top + tools.layout.content_height < 714
        return top + rows[-1].layout.content_top + 24

    assert position(True) == position(False)


def test_recall_moves_down_to_meet_ratings_and_long_notes_remain_scrollable(phone):
    for note_height in (0, 520):
        spacer, = phone.answer_space()
        recall = phone.col(height=48, margin_bottom=6)
        panel = phone.col(phone.col(height=170), spacer, phone.col(height=54),
                          phone.col(height=note_height), recall, flex=1)
        body = phone.col(panel, margin=(16, 16, 6, 16))
        body.style._layout_node(384, 458, True, True)
        assert recall.layout.content_top == 170 + spacer.layout.content_height + 54 + note_height
        if note_height:
            assert spacer.layout.content_height == 0 and body.layout.content_height > 458
        else:
            assert recall.layout.content_top + 54 == 458 - 16 - 6


def test_save_or_submit_stays_at_thumb_height_and_empty_dock_reserves_no_gap(phone):
    for count in (1, 2, 0):
        scroll = phone.col(flex=1)
        rows = [phone.col(height=48, margin_bottom=6) for _ in range(count)]
        dock = phone.answer_dock(*rows)
        frame = phone.answer_frame(scroll, dock)
        frame.style._layout_node(384, 714, True, True)
        top = frame.children[-1].layout.content_top
        if count:
            assert top + rows[-1].layout.content_top + 24 == pytest.approx(714 * .75, abs=1)
        else:
            assert scroll.layout.content_height == 714 - 8


@pytest.mark.parametrize("rows", [4, 6])
def test_nested_reading_actions_leave_room_for_return_and_collapse_for_long_text(phone, rows):
    from kanamemory.materials.ui.pages import _reading_panel
    for text_height in (45, 680):
        reader = _reading_panel()
        spacer, = phone.answer_space(tail=True)
        controls = [phone.col(height=54) for _ in range(rows)]
        for child in (phone.col(height=text_height), spacer, *controls):
            reader.add(child)
        back = phone.col(height=54)
        guide = phone.answer_body(reader, back, flex=1)
        body = phone.col(guide, margin=16)
        body.style._layout_node(410, 760, True, True)
        bottom = controls[-1].layout.content_top + 54
        assert bottom <= back.layout.content_top
        if text_height == 45:
            assert 0.60 < (controls[0].layout.content_top + bottom) / 2 / 760 < 0.78
            assert back.layout.content_top + 54 <= 760
        else:
            assert spacer.layout.content_height == 0
            assert controls[0].layout.content_top == text_height
            assert body.layout.content_height > 760


def test_inline_options_borrow_only_empty_space_and_keep_order_for_long_questions(phone):
    choices = [phone.col(height=48, margin_bottom=6) for _ in range(4)]
    for prompt_height in (90, 650):
        prompt = phone.col(height=prompt_height)
        help_row = phone.col(height=54)
        spacer, = phone.answer_space(*choices)
        body = phone.answer_body(prompt, spacer, *choices, help_row, margin=16)
        body.style._layout_node(384, 714, True, True)
        tops = [c.layout.content_top for c in choices]
        assert tops == [tops[0] + 54 * i for i in range(4)]
        assert tops[0] == prompt_height + spacer.layout.content_height
        assert help_row.layout.content_top == tops[-1] + 54
        if prompt_height == 90:
            assert all(.60 < (64 + 16 + y + 24) / 778 < .85 for y in tops)
        else:
            assert tops[0] == 650 and body.layout.content_height > 714


@pytest.mark.parametrize("mode", ["text", "typing", "free_text"])
@pytest.mark.parametrize("width,prompt_height", [(384, 100), (320, 164), (412, 230)])
def test_reading_editor_stays_with_prompt_during_keyboard_resize(phone, mode, width, prompt_height):
    from kanamemory.question_instruction_ui import question_answer_space

    prompt, field, submit, keys = (phone.col(height=h) for h in (prompt_height, 54, 52, 110))
    question = dict(kind="vocab_reading", input_mode=mode, prompt="友達のお母さんは先生です。")
    body = phone.answer_body(prompt, *question_answer_space(phone, question, submit), field, submit, keys)
    for height in (750, 570, 410, 320, 410, 750):
        body.style._layout_node(width, height, True, True)
        assert prompt.layout.content_top == 0
        assert field.layout.content_top == prompt_height
        assert submit.layout.content_top == prompt_height + 54
        assert keys.layout.content_top == prompt_height + 106
        assert body.layout.content_height >= prompt_height + 216


def test_submit_and_field_move_together_and_give_space_back_to_keyboard(phone):
    prompt, field, submit = (phone.col(height=h) for h in (100, 60, 48))
    spacer, = phone.answer_space(submit)
    body = phone.answer_body(prompt, spacer, field, submit)
    for height in (714, 320, 714):
        body.style._layout_node(384, height, True, True)
        assert submit.layout.content_top == field.layout.content_top + 60
        if height == 320:
            assert submit.layout.content_top + 48 == height
        else:
            assert submit.layout.content_top + 24 == pytest.approx(height * .75, abs=1)


@pytest.mark.parametrize('scale', [1, 1.3, 2])
def test_width_constraint_controls_height_without_expanding_card(scale):
    node, widths = leaf(text_layout.TextPack(margin_left=12, margin_right=12), font_scale=scale)
    node.style._layout_node(260, 0, True, False)
    first_height = node.layout.content_height
    assert widths[-1] == 236
    assert node.layout.content_width == 236
    assert first_height > 18
    node.style._layout_node(160, 0, True, False)
    assert widths[-1] == 136
    assert node.layout.content_width == 136
    assert node.layout.content_height > first_height


def test_style_copy_keeps_all_pack_properties_and_measurement_behavior():
    original = text_layout.TextPack(font_size=17, color='#185C50', width=80, margin=3, flex=1)
    copied = original.copy()
    assert dict(copied) == dict(original)
    node, widths = leaf(copied)
    node.style._layout_node(320, 0, True, False)
    assert widths == [80]
    assert node.layout.content_width == 80


def test_nested_flexible_label_respects_space_reserved_for_speaker():
    root = Node(Pack(direction='row'), children=[])
    root.style._assigned_applicator = SimpleNamespace(node=root)
    text, widths = leaf(text_layout.TextPack(flex=1, margin_right=6), font_scale=2)
    speaker = Node(Pack(width=52, height=52))
    speaker.style._assigned_applicator = SimpleNamespace(node=speaker)
    root.add(text)
    root.add(speaker)
    root.style._layout_node(260, 0, True, False)
    assert widths[-1] == 202
    assert root.layout.content_width == 260
    assert text.layout.content_height > 52
    assert root.layout.content_height >= text.layout.content_height


def test_native_measurement_keeps_text_spans_and_updates_after_text_change(monkeypatch):
    class Specs:
        UNSPECIFIED = 0
        EXACTLY = 1

        @staticmethod
        def makeMeasureSpec(width, mode):
            return width, mode

    monkeypatch.setitem(sys.modules, 'android.view', SimpleNamespace(View=SimpleNamespace(MeasureSpec=Specs)))
    monkeypatch.setattr(text_layout, 'current_platform', 'android')
    # An opaque styled CharSequence: measuring must never replace its text.
    styled = object()
    native = SimpleNamespace(setSingleLine=Mock(), setHorizontallyScrolling=Mock(),
        setMaxLines=Mock(), setEllipsize=Mock(), text=styled, height=36)
    native.measure = Mock()
    native.getMeasuredHeight = lambda: native.height
    impl = SimpleNamespace(native=native, interface=SimpleNamespace(intrinsic=SimpleNamespace()),
        scale_in=lambda n: n * 2, scale_out=lambda n, rounding: n // 2,
        set_text=lambda value: setattr(native, 'text', value))
    widget = SimpleNamespace(_impl=impl, refresh=Mock())
    text_layout.configure_text(widget, minimum_height=46)
    impl._measure_text_width(200)
    native.measure.assert_called_with((400, Specs.EXACTLY), Specs.UNSPECIFIED)
    assert impl.interface.intrinsic.width == at_least(0)
    assert impl.interface.intrinsic.height == 46
    native.height = 180
    impl.rehint()
    assert impl.interface.intrinsic.height == 90
    assert native.text is styled
    native.setHorizontallyScrolling.assert_called_once_with(False)
    impl.set_text('未下载模型 → 识别笔迹')
    assert native.text == '未下载模型 → 识别笔迹'


def test_static_readings_are_applied_only_to_annotated_android_labels(monkeypatch):
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    span = Mock()
    native = object()
    java = SimpleNamespace(jclass=Mock(return_value=span))
    monkeypatch.setitem(sys.modules, "java", java)
    monkeypatch.setattr(text_layout, "current_platform", "android")
    text_layout.apply_static_readings(native, "図書館")
    java.jclass.assert_not_called()
    text_layout.apply_static_readings(native, "「図書館（としょかん）」")
    java.jclass.assert_called_once_with("org.example.kanamemory.KanaRubySpan")
    span.apply.assert_called_once_with(native)
    text_layout.apply_static_readings(native, "「職員(しょくいん)」")
    assert span.apply.call_count == 2
    monkeypatch.setattr(text_layout, "current_platform", "windows")
    text_layout.apply_static_readings(native, "図書館（としょかん）")
    assert span.apply.call_count == 2


def test_desktop_style_remains_standard_pack(monkeypatch):
    monkeypatch.setattr(text_layout, 'current_platform', 'windows')
    assert type(text_layout.text_style(font_size=14)) is Pack
    assert text_layout.font_scale() == 1


@pytest.mark.parametrize("width", [177, 288, 380])
def test_inline_gap_moves_the_editor_as_one_cell_in_the_same_parent(phone, width):
    from kanamemory.inline_gap_ui import GapPack

    cells = [("友達", 80, False), (None, 0, False), ("名前", 72, False),
             ("は", 29, False), ("、", 29, False), ("田中", 72, False), ("。", 29, False)]
    widgets = [phone.col(height=48 if i == 1 else 40) for i in range(len(cells))]
    editor = widgets[1]
    editor.intrinsic.width = at_least(100)
    sentence = phone.col(*widgets, _pack=GapPack)
    sentence._gap_cells = cells
    positions = []
    for requested in (64, 155, 800, 64):
        sentence._gap_width = requested
        sentence.style._layout_node(width, 0, True, False)
        positions.append((editor.layout.content_left, editor.layout.content_top, editor.layout.content_width))
        assert editor.parent is sentence and editor.layout.content_width == min(width, requested)
        for index, w in enumerate(widgets):
            assert 0 <= w.layout.content_left <= width - w.layout.content_width
            assert 0 <= w.layout.content_top <= sentence.layout.content_height - w.layout.content_height
            if index:
                prev = widgets[index - 1].layout
                assert (prev.content_left + prev.content_width <= w.layout.content_left or
                        prev.content_top + prev.content_height <= w.layout.content_top)
        assert widgets[-1].layout.content_top == widgets[-2].layout.content_top
    assert positions[0] == positions[-1] and positions[2][0] == 0 and positions[2][1] > 0


def test_inline_gap_respects_dialogue_and_keeps_the_period_with_a_long_edit():
    from kanamemory.inline_gap_ui import _cells, _lines

    parts = ("A：駅ですか。\nB：", "（　）", "。")
    spans = [{"surface": "A：駅ですか。\nB：（"}, {"surface": "　）。"}]
    units = [s for s, _ in _cells(parts, {"segments": spans})]
    assert units == ["A：", "駅", "ですか", "。", "\n", "B：", None, "。"]
    assert list(_cells(("友達", "（　）", "名前は、田中です。"), {}))[-2:] == [("です", ""), ("。", "")]
    cells = [("A", 30, False), ("B", 30, True), (None, 0, False), ("。", 28, False)]
    assert list(_lines(cells, 200, 90)) == [[(0, 30)], [(1, 30), (2, 90), (3, 28)]]
    assert list(_lines(cells, 200, 900))[-1] == [(2, 172), (3, 28)]
