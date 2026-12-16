from types import SimpleNamespace

from kanamemory import multi_cloze, multi_cloze_ui
from kanamemory.native_answer_ui import answer_page, ruby_nodes
from kanamemory.spelling_input_ui import TapPad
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
    deck = SimpleNamespace(panel=lambda text, more: ("びょ", "い", "う", "え", "お", "か") if more
                           else ("あ", "き", "く", "け", "こ", "さ"))
    pad = TapPad(widgets(), deck, active=lambda: True, value=lambda: answer[0],
                 edit=lambda text: answer.__setitem__(0, text))
    submit = mark(Button(text="提交"), advance="submit")
    source = answer_page(app, "learning_question", (pad.tools, pad.panel, submit), answer_id="word")
    initial = source()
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
    assert [item["text"] for item in settle.dock[-1]["children"]] == ["提交", "退格"]
    settle.actions[action(settle, "退格")]()
    assert answer == ["ああ"] and action(source(), "びょ")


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


def test_ruby_wraps_only_public_segments_and_preserves_utf16_target_emphasis():
    parts = ruby_nodes(({"surface": "𠮷野", "reading": "よしの"}, {"surface": "\nだ。"}),
                       highlights=({"start": 0, "end": 1},))
    assert parts[0]["text"] == "𠮷野" and parts[0]["reading"] == "よしの"
    assert parts[0]["highlight"] == [[0, 2]]
    assert parts[1]["text"] == "だ" and parts[1]["breakBefore"]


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
    assert dock["kind"] == "grid" and dock["columns"] == 2
    assert [item["text"] for item in dock["children"]] == ["乙", "甲", "丙", "丁"]
    assert dock["children"][0]["id"] not in page.actions
    page.actions[dock["children"][1]["id"]]()
    assert presses == ["甲"]
    assert legacy_panel.children[1:] == choices
