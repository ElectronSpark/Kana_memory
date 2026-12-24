from types import SimpleNamespace

import pytest
from toga import Selection
from toga.sources import ListSource

from kanamemory import multi_cloze, multi_cloze_ui
from kanamemory.native_answer_ui import answer_page, ruby_nodes
from kanamemory.spelling_input import TAP
from kanamemory.spelling_input_ui import ModeBar, TapPad
from kanamemory.ui_components import clear_native_editor_composition, mark_native_answer as mark
from support.multi_cloze_support import Node, question


class Box(Node):
    pass


class Label(Node):
    pass


class Button(Node):
    def on_press(self):
        return self.press()


class TextInput:
    enabled = True
    readonly = False
    placeholder = "填空"
    value = ""


class ImageView:
    style = SimpleNamespace(width=136)
    _native_image_description = "片假名字形示意"

    def __init__(self, bitmap):
        self.image = SimpleNamespace(_impl=SimpleNamespace(native=bitmap), path="example-private-path.png")


def test_fixed_draft_is_one_readonly_field_and_never_an_ime_or_inline_editor():
    field = mark(TextInput(), above_keys=True)
    source = answer_page(SimpleNamespace(), "learning_question", [field], answer_id="draft")
    field.readonly = True
    field.value = "わか"
    page = source()
    draft, = page.body
    assert draft["aboveKeys"] and draft["text"] == "わか" and draft["focus"] == "none"
    assert not page.edits and not page.dock
    field.value = ""
    field.readonly = False
    page = source()
    editor, = page.body
    assert "aboveKeys" not in editor and editor["id"] == draft["id"] and editor["id"] in page.edits
    field.readonly = True
    mark(field, inline=True)
    assert "aboveKeys" not in source().body[0]


def test_direct_choices_keep_distinct_answers_on_refresh_and_fallback():
    from kanamemory.native_answer_ui import choice_panel
    calls = []
    options = [(label, lambda widget=None, i=i: calls.append(i))
               for i, label in enumerate(("乙", "甲", "乙"))]
    panel = choice_panel(widgets(), options, "study")
    source = answer_page(SimpleNamespace(), "learning_question", [panel], answer_id="choice")
    mounted = []
    source.defer_choice_layout(lambda: mounted.append(len(panel.children)))
    frame = source()
    grid, = frame.dock
    assert grid["kind"] == "grid" and grid["columns"] == 1 and grid["choiceBank"]
    assert not panel.children and frame.card == "learning_question.choice" and frame.guard_ms == 100
    assert [node["text"] for node in grid["children"]] == ["乙", "甲", "乙"]
    assert all(node["size"] == 22 and node["height"] >= 56 for node in grid["children"])
    refreshed = source()
    assert refreshed.dock == frame.dock
    for node in grid["children"]:
        assert node["study"]
        refreshed.actions[node["id"]]()
    assert not mounted
    source.mount_compat()
    source.mount_compat()
    assert mounted == [3]
    for button in panel.children:
        button.press()
    assert calls == [0, 1, 2, 0, 1, 2]


def test_native_toolbar_updates_caption_and_description_without_compat_buttons():
    from kanamemory.native_answer_ui import DeferredButton, button_row
    ui = widgets()
    descriptions = []
    def build(*args, **kwargs):
        result = widgets().button(*args, **kwargs)
        result._impl = SimpleNamespace(native=SimpleNamespace(setContentDescription=descriptions.append))
        return result
    ui.button = build
    pressed = []
    def switch(control):
        control.text = "アイウ" if control.text == "あいう" else "あいう"
        control.describe("switch " + control.text)
    script = DeferredButton("あいう", switch, text_role="study")
    erase = mark(DeferredButton("⌫", lambda w: pressed.append(w.text)), repeatable=True)
    erase.describe("erase")
    bar = button_row(ui, script, erase)
    source = answer_page(SimpleNamespace(), "learning_question", [bar], answer_id="type")
    first = source()
    key = action(first, "あいう")
    first.actions[key]()
    frame = source()
    assert action(frame, "アイウ") == key
    assert bar.children == [] and descriptions == []
    left, right = frame.body[0]["children"]
    assert left["study"] and left["description"] == "switch アイウ"
    assert right["repeatable"] and right["description"] == "erase"
    frame.actions[action(frame, "⌫")]()
    source.mount_compat()
    source.mount_compat()
    assert len(bar.children) == 2 and descriptions == ["switch アイウ", "erase"]
    bar.children[0].press()
    bar.children[1].press()
    assert descriptions[-1] == "switch あいう" and bar.children[0].text == "あいう"
    assert pressed == ["⌫", "⌫"]


def test_instruction_panel_defers_compat_and_keeps_expanded_help_and_hint():
    from kanamemory.native_answer_ui import InstructionUI
    from kanamemory.question_instruction_ui import instruction_layout, SHOW_HINT, HIDE_HINT

    controls = widgets()
    controls.INK = "#222"
    ui = InstructionUI(controls)
    opened, hints = [], []
    panel = ui.panel(*instruction_layout(
        ui, ("读音", "study", "提示内容", True), active=lambda: True, operation_help="操作说明",
        on_instruction=opened.append, on_hint=lambda: hints.append(True) or True))
    source = answer_page(SimpleNamespace(), "learning_question", [panel], answer_id="choice")
    frame = source()
    assert not panel.children and opened == [False]
    assert any(n.get("study") and n.get("text") == "读音" for n in read(frame.body))
    frame.actions[action(frame, "怎么答")]()
    frame.actions[action(frame, SHOW_HINT)]()
    assert opened == [False, True] and hints == [True]
    assert {"操作说明", "提示内容", HIDE_HINT} <= {n.get("text") for n in read(source().body)}
    source.mount_compat()
    source.mount_compat()
    assert len(panel.children) == 4
    assert panel.children[-1].children[0].text == "提示内容"
    panel.children[0].children[-1].press()
    assert not panel.children[1].children
    assert action(source(), "怎么答")


def test_short_gap_keeps_optional_translation_inline_and_records_only_a_successful_open():
    from kanamemory.native_answer_ui import InstructionUI
    from kanamemory.question_instruction_ui import instruction_layout, SHOW_HINT, HIDE_HINT

    controls = widgets()
    controls.INK = "#222"
    ui = InstructionUI(controls)
    attempts = []

    def record():
        attempts.append(True)
        return len(attempts) > 1

    panel = ui.panel(*instruction_layout(
        ui, ("补一处 · 假名", "ui", "不去。", True), active=lambda: True, operation_help="操作说明",
        typed_gap=True, on_hint=record))
    source = answer_page(SimpleNamespace(), "learning_question", [panel], answer_id="ending")
    frame = source()
    assert "不去。" not in {n.get("text") for n in read(frame.body)}
    assert any({"怎么答", SHOW_HINT} <= {c.get("text") for c in node.get("children", ())}
               for node in read(frame.body))
    frame.actions[action(frame, SHOW_HINT)]()
    frame = source()
    assert "不去。" not in {n.get("text") for n in read(frame.body)}
    frame.actions[action(frame, SHOW_HINT)]()
    frame = source()
    assert "不去。" in {n.get("text") for n in read(frame.body)}
    frame.actions[action(frame, HIDE_HINT)]()
    assert "不去。" not in {n.get("text") for n in read(source().body)}
    assert len(attempts) == 2


def test_native_submit_bar_preserves_pinned_order_and_actions_after_refresh():
    from kanamemory.native_answer_ui import DeferredButton, button_row
    pressed = []
    submit = mark(DeferredButton("提交", lambda w: pressed.append(1), primary=True), advance="submit", weight=4)
    more = mark(DeferredButton("更多", lambda w: pressed.append(2)), advance="more", style="quiet")
    panel = button_row(widgets(), submit, more)
    source = answer_page(SimpleNamespace(), "learning_question", [panel], answer_id="type")
    frame = source()
    assert frame.body == [] and len(frame.dock) == 1
    assert [n["text"] for n in frame.dock[0]["children"]] == ["更多", "提交"]
    assert frame.dock[0]["children"][1]["weight"] == 4
    frame.actions[action(frame, "提交")]()
    source().actions[action(frame, "更多")]()
    assert pressed == [1, 2]


def widgets():
    def sync(container, children):
        container.children[:] = children

    return SimpleNamespace(
        current_platform="android", GREEN="#065", WHITE="#fff", MUTED="#345", NEUTRAL="#eee",
        col=Box, row=lambda *parts, **kwargs: Box(*parts, direction="row", **kwargs),
        label=lambda text, **kwargs: Label(text=text, **kwargs),
        button=lambda text, handler, **kwargs: Button(text=text, handler=handler, **kwargs),
        sync_children=sync, font_scale=lambda: 1,
    )


def read(nodes):
    for node in nodes:
        yield node
        yield from read(node.get("children", ()))


def action(page, text):
    return next(node["id"] for node in read(page.body + page.dock)
                if node["kind"] == "button" and node["text"] == text)


@pytest.mark.parametrize("expected,entered,marked", [
    ("しつれいします", "ちつれいします", [(0, "し", "ち")]),
    ("がっこう", "がこう", [(1, "っ", " ")]),
    ("かな", "かんな", [(1, " ", "ん")]),
    ("きょう", "きよう", [(1, "ょ", "よ")]),
    ("かきく", "きかく", [(0, "か", "き"), (1, "き", "か")]),
    ("しつれいします", "ちつれいします", []),
])
def test_spelling_highlights_stay_with_their_partner_on_wrap(monkeypatch, expected, entered, marked):
    from kanamemory import spelling_display, text_layout, ui_components

    def group(direction):
        def make(*children, **kwargs):
            box = Box(*children)
            box.style = SimpleNamespace(direction=direction)
            return box
        return make

    monkeypatch.setattr(ui_components, "row", group("row"))
    monkeypatch.setattr(ui_components, "col", group("column"))
    monkeypatch.setattr(ui_components, "label", widgets().label)
    monkeypatch.setattr(text_layout, "font_scale", lambda: 1.5)
    app = SimpleNamespace(main_window=SimpleNamespace(size=SimpleNamespace(width=210)))
    comparison = spelling_display.build_spelling_comparison(app, expected, entered, assisted=not marked)
    page = answer_page(app, "learning_feedback", [comparison], answer_id="spelling")()
    flow, = page.body
    assert flow["kind"] == "flow"
    pairs = [cell["children"] for cell in flow["children"]]
    assert [(a["text"].strip(), b["text"].strip()) for a, b in pairs] == list(
        spelling_display.spelling_pairs(expected, entered))
    assert [(i, a["text"], b["text"]) for i, (a, b) in enumerate(pairs)
            if b["style"] == "spelling_error"] == marked
    assert [i for i, (a, b) in enumerate(pairs) if a["style"] == "spelling_target"] == [
        i for i, target, _ in marked if target.strip()]


def test_native_multigap_uses_current_bank_and_pins_existing_submit_callback():
    row = question()
    app = SimpleNamespace(page="learning_question")
    draft = multi_cloze.initial_draft(row)
    saved, submitted = [], []
    prompt = Box()
    # The real editor controls pass the sentence and each filled marker to
    # this retained presentation hook after a successful write.
    def redraw(updated):
        from kanamemory.cloze_presentation import draft_prompt_plan

        ranges = []
        exposed = {"prompt": row["prompt"], "segments": [{"surface": row["prompt"]}]}
        plan = draft_prompt_plan(row, updated, exposed, slot_ranges=ranges)
        prompt._inline_slots(plan["prompt"], ranges)

    prompt._render_cloze_draft = redraw
    valid = [False]

    def save(updated):
        if not valid[0]:
            return False
        saved.append(updated)
        return True

    controls = multi_cloze_ui.controls(app, widgets(), row, draft, save,
                                      lambda answer: not submitted.append(answer), lambda: True, prompt=prompt)
    source = answer_page(app, "learning_question", (prompt, controls), answer_id=row["id"])
    first = source()
    assert first.guard_ms == 100
    assert first.body[0]["kind"] == "flow"
    first.actions[action(first, "は")]()
    assert saved == []
    failed = source()
    assert failed.key == first.key and failed.card == first.card
    assert action(failed, "は") == action(first, "は")
    valid[0] = True
    first.actions[action(first, "は")]()
    next_gap = source()
    assert action(first, "は") not in next_gap.actions
    next_gap.actions[action(next_gap, "へ")]()
    complete = source()
    complete.actions[action(complete, "は")]()  # Tap the filled inline slot to edit it.
    choose_again = source()
    choose_again.actions[action(choose_again, "は")]()
    ready = source()
    ready.actions[action(ready, "提交")]()
    assert submitted == [row["answer"]]
    assert action(ready, "提交") not in source().actions


def test_tap_keyboard_uses_repeated_mora_and_undo_returns_to_the_extra_group():
    app = SimpleNamespace(page="learning_question")
    answer = [""]

    def edit(text):
        answer[0] = text
        bar.refresh()

    bar = ModeBar(widgets(), TAP, active=lambda: True, occupied=lambda: answer[0],
                  select=lambda mode: None, clear=lambda: edit(""))
    deck = SimpleNamespace(panel=lambda text, more: ("びょ", "い", "う", "え", "お", "か") if more
                           else ("あ", "き", "く", "け", "こ", "さ"))
    pad = TapPad(widgets(), deck, active=lambda: True, value=lambda: answer[0], edit=edit)
    bar.reset_tools()
    bar.tap_tools(pad)
    submit = mark(Button(text="提交"), advance="submit")
    source = answer_page(app, "learning_question", (bar.row, pad.panel, submit), answer_id="word")
    initial = source()
    assert all(action(initial, key) not in initial.actions for key in ("退格", "清空"))
    a = action(initial, "あ")
    assert next(node for node in read(initial.dock) if node.get("id") == a)["repeatable"]
    initial.actions[a]()
    initial.actions[a]()
    assert answer == ["ああ"]
    initial.actions[action(initial, "换一组")]()
    initial.actions[a]()  # The earlier visible caption cannot select the new candidate.
    assert answer == ["ああ"]
    extra = source()
    extra.actions[action(extra, "びょ")]()
    assert answer == ["ああびょ"]
    settle = source()
    assert settle.dock[-1]["pin"]
    assert [item["text"] for item in settle.dock[-1]["children"]] == ["提交"]
    tools = [n for n in read(settle.dock[:1]) if n["kind"] == "button"]
    assert [n["text"] for n in tools] == ["点选拼写", "换一组", "清空", "退格"]
    assert tools[-1]["repeatable"]
    settle.actions[action(settle, "退格")]()
    assert answer == ["ああ"] and action(source(), "びょ")
    current = source()
    current.actions[action(current, "清空")]()
    assert answer == [""]


def test_editor_identity_and_utf16_selection_survive_same_question_redraw():
    app = SimpleNamespace(page="learning_question")
    field = mark(TextInput(), key="draft", inline=True)
    received = []
    field._native_answer_edit = received.append
    field._native_answer_confirm = lambda: None
    prompt = Box(Label(text="私"), field, Label(text="。"))
    prompt._gap_cells = [("私", 18, False), (None, 64, False), ("。", 18, True)]
    source = answer_page(app, "learning_question", (prompt,), answer_id="old-question")
    page = source()
    field_spec = page.body[0]["children"][1]
    edit = {"text": "𠮷k", "start": 3, "end": 3, "composing_start": 2, "composing_end": 3}
    page.edits[field_spec["id"]](edit)
    assert received == [edit]
    assert field._native_answer_composing
    clear_native_editor_composition(field)
    assert source().body[0]["children"][1]["forceText"]
    assert not source().body[0]["children"][1]["forceText"]
    assert field_spec["submit"] in page.actions
    assert page.body[0]["children"][2]["breakBefore"]
    assert source().body[0]["children"][1]["id"] == field_spec["id"]
    rebuilt = answer_page(app, "learning_question", (prompt,), answer_id="old-question")()
    assert rebuilt.key != page.key and rebuilt.card == page.card
    next_question = answer_page(app, "learning_question", (prompt,), answer_id="new-question")()
    assert next_question.card != page.card


@pytest.mark.parametrize("new_notice", [None, "数据库正忙，请重试。"])
def test_native_commit_clears_only_a_current_composition_notice(new_notice):
    from kanamemory.ui_components import INCOMPLETE_IME, defer_composing_submission

    field, status = TextInput(), Label(text="作答说明")
    notices = []
    field.refusal_note = notices.append
    source = answer_page(SimpleNamespace(page="learning_question"), "learning_question", (field, status))
    page = source()
    edit = page.edits[page.body[0]["id"]]
    edit({"text": "あ", "composing_start": 0})
    assert defer_composing_submission(field, status)
    assert defer_composing_submission(field, status)
    assert status.text == INCOMPLETE_IME
    if new_notice is not None:
        status.text = new_notice
    edit({"text": "あ", "composing_start": -1})
    assert status.text == (new_notice or "作答说明")
    assert notices == [INCOMPLETE_IME, INCOMPLETE_IME] + ([""] if new_notice is None else [])


def test_ruby_wraps_only_public_segments_and_preserves_utf16_target_emphasis():
    parts = ruby_nodes(({"surface": "𠮷野", "reading": "よしの"}, {"surface": "\nだ。"}),
                       highlights=({"start": 0, "end": 1},))
    assert parts[0]["text"] == "𠮷野" and parts[0]["reading"] == "よしの"
    assert parts[0]["highlight"] == [[0, 2]]
    assert parts[1]["text"] == "だ" and parts[1]["breakBefore"]


@pytest.mark.parametrize("state,symbol,detail,expected", [
    ("incorrect", "×", "读音不符", "回答错误 · 读音不符"),
    ("correct", "✓", "", "回答正确"),
    ("assisted", "↪", "已显示答案", "已显示答案"),
    ("ungraded", "…", "未评分", "未评分"),
])
def test_projected_result_keeps_state_and_spoken_verdict(state, symbol, detail, expected):
    signal = mark(Box(), verdict=(state, symbol, detail, expected))
    page = answer_page(SimpleNamespace(), "ai_feedback", (signal,))()
    item, = page.body
    assert item["style"] == "result_" + state
    assert item["text"] == f"{symbol}  {expected}"
    assert item["description"] == expected and item["live"] == "polite"
    assert item["size"] == (19 if state == "incorrect" else 16)


def test_annotated_example_is_one_flow_instead_of_centered_columns():
    def label(text, size):
        item = Label(text=text)
        item.style = SimpleNamespace(font_size=size)
        return item

    base, ruby = label("学校", 20), label("がっこう", 11)
    base._example_highlights = [{"start": 0, "end": 2, "quote": "学校"}]
    sentence = mark(Box(), annotation_cells=((base, ruby, False), (label("へ", 20), None, False),
                                            (label("行く", 20), None, True)))
    page = answer_page(SimpleNamespace(), "ai_feedback", (sentence,))()
    flow, = page.body
    assert flow["kind"] == "flow"
    first, second, last = flow["children"]
    assert first["reading"] == "がっこう" and first["readingSize"] == 11
    assert first["highlight"] == [[0, 2]] and first["size"] == second["size"] == 20
    assert not second["breakBefore"] and last["breakBefore"]


def test_answer_reference_shares_existing_bitmap_outside_serialized_nodes():
    from json import dumps

    app = SimpleNamespace(page="kana_detail")
    bitmap = object()
    source = answer_page(app, "kana_detail", (ImageView(bitmap), Label(text="字形与示意来源")))
    page = source()
    image = page.body[0]
    assert image["kind"] == "answer_image" and image["width"] == 136
    assert page.images[image["id"]] is bitmap
    assert "example-private-path" not in dumps(page.body)


def test_live_status_keeps_the_same_native_node_from_empty_to_error():
    app = SimpleNamespace(page="learning_question")
    status = Label()
    status._impl = SimpleNamespace(native=SimpleNamespace(getAccessibilityLiveRegion=lambda: 1))
    heading = Label(text="作答结果")
    heading._impl = SimpleNamespace(native=SimpleNamespace(getAccessibilityLiveRegion=lambda: 2,
                                                            isAccessibilityHeading=lambda: True))
    source = answer_page(app, "learning_question", (heading, status), answer_id="live-status")
    first = source().body
    assert first[0]["live"] == "assertive" and first[0]["heading"]
    assert first[1]["live"] == "polite" and first[1]["text"] == ""
    status.text = "输入未保存，请重试。"
    current = source().body[1]
    assert current["id"] == first[1]["id"] and current["text"] == status.text


def test_choice_bank_respects_flat_legacy_targets_without_exposing_disabled_actions():
    app = SimpleNamespace(page="learning_question")
    bank = object()
    presses = []
    choices = [mark(Button(text=label, handler=lambda button: presses.append(button.text)), bank=bank)
               for label in ("乙", "甲", "丙", "丁")]
    choices[0].enabled = False
    legacy_panel = Box(Label(text="播放成功后可作答。"), *choices)
    source = answer_page(app, "learning_question", (legacy_panel,), answer_id="audio")
    page = source()
    dock, = page.dock
    assert dock["kind"] == "grid" and dock["columns"] == 1 and dock["choiceBank"]
    assert [item["text"] for item in dock["children"]] == ["乙", "甲", "丙", "丁"]
    assert dock["children"][0]["id"] not in page.actions
    page.actions[dock["children"][1]["id"]]()
    assert presses == ["甲"]
    assert legacy_panel.children[1:] == choices


@pytest.mark.parametrize("accessor", [None, "label"])
def test_answer_selection_displays_toga_titles_and_assigns_the_setter_value(accessor):
    # Use Toga's actual row model, renderer title, getter and setter with a small
    # implementation that supplies the selected index without creating a window.
    widget = object.__new__(Selection)
    widget._accessor = accessor
    values = ["自选\n附注", "系统"]
    widget._items = ListSource(accessors=[accessor or "value"], data=values)
    selected = 1

    def select_item(*, index, item):
        nonlocal selected
        assert item is widget.items[index]
        selected = index

    widget._impl = SimpleNamespace(get_selected_index=lambda: selected, get_enabled=lambda: True,
                                   select_item=select_item)
    source = answer_page(SimpleNamespace(page="learning_question"), "learning_question", (widget,))
    page = source()
    options = page.body[0]["children"]
    assert [(option["text"], option["selected"]) for option in options] == [("自选", False), ("系统", True)]
    page.actions[options[0]["id"]]()
    if accessor is None:
        assert widget.value == values[0]
    else:
        assert widget.value is widget.items[0]
    assert [option["selected"] for option in source().body[0]["children"]] == [True, False]


@pytest.mark.parametrize("count,dual,columns", [(2, True, 1), (3, True, 1), (4, False, 1), (4, True, 2), (5, True, 1)])
def test_choice_preference_is_stable_for_live_card(count, dual, columns):
    from kanamemory.native_answer_ui import choice_panel
    app = SimpleNamespace(_native_ui=SimpleNamespace(dual_choices=dual))
    panel = choice_panel(widgets(), [(str(i), lambda: None) for i in range(count)], "study")
    source = answer_page(app, "learning_question", [panel], answer_id="fixed")
    first = source().dock[0]
    app._native_ui.dual_choices = not dual
    assert source().dock[0] == first
    assert first["columns"] == columns
    assert [item["text"] for item in first["children"]] == list(map(str, range(count)))


def test_drill_progress_distinguishes_reveal_and_skip():
    from kanamemory.answer_feedback import drill_progress
    assert drill_progress(["correct", "unknown", "skip", "wrong", "stem", "other"]) == "crsxxup"


@pytest.mark.parametrize("initial", [True, False])
def test_reopening_same_choice_draft_respects_explicit_layout_change(initial):
    from kanamemory.native_answer_ui import choice_panel

    app = SimpleNamespace(_native_ui=SimpleNamespace(dual_choices=initial))
    selected = []
    options = ("し", "ち", "し", "つ")

    def open_card():
        panel = choice_panel(widgets(), [(text, lambda i=i: selected.append(i))
                                         for i, text in enumerate(options)], "study")
        return answer_page(app, "learning_question", [panel], answer_id="pending")

    original = open_card()
    first = original()
    app._native_ui.dual_choices = not initial
    reopened = open_card()()
    assert original().dock == first.dock
    assert first.card == reopened.card
    assert first.dock[0]["columns"] == (2 if initial else 1)
    assert reopened.dock[0]["columns"] == (1 if initial else 2)
    assert not selected
    for frame in (first, reopened):
        buttons = frame.dock[0]["children"]
        assert [item["text"] for item in buttons] == list(options)
        assert all(item["height"] >= 56 for item in buttons)
        frame.actions[buttons[2]["id"]]()
    assert selected == [2, 2]
