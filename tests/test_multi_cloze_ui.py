from copy import deepcopy
from types import SimpleNamespace

import pytest

from kanamemory import multi_cloze as cloze
from kanamemory.multi_cloze_ui import controls
from support.multi_cloze_support import question, ui, descendants


def setup(*, save=None, submit=None, width=360, scale=1):
    q = question()
    saved, submitted, active = [], [], [True]
    view = controls(SimpleNamespace(main_window=SimpleNamespace(size=SimpleNamespace(width=width))),
                    ui(scale), q, cloze.initial_draft(q),
                    save or (lambda draft: saved.append(deepcopy(draft))),
                    submit or (lambda answer: (submitted.append(answer), True)[1]), lambda: active[0])
    return q, view, view._multi_cloze_context, saved, submitted, active


def test_android_multigap_controls_do_not_move_into_the_previous_choice_position():
    q = question()
    q["multi_cloze"]["slots"][0]["choices"].append("にほかならないということは")
    widgets = ui()
    widgets.current_platform = "android"
    saved, submitted = [], []
    view = controls(SimpleNamespace(), widgets, q, cloze.initial_draft(q), saved.append,
                    lambda a: submitted.append(a) or True, lambda: True)
    ctx = view._multi_cloze_context
    actions = view.children[1]
    assert actions.children == [ctx["clear"], ctx["submit"]]
    assert ctx["submit"].text == "还差 2 空" and not ctx["submit"].enabled
    old = ctx["choices"][0]
    assert old in list(descendants(view.children[-1]))
    old.press()
    old.press()
    assert len(saved) == 1 and ctx["submit"].text == "还差 1 空" and not submitted
    ctx["choices"][0].press()
    assert ctx["submit"].text == "提交" and view.children[1] is actions
    ctx["clear"].press()
    assert ctx["submit"].text == "还差 1 空" and not ctx["submit"].enabled
    ctx["choices"][0].press()
    assert view.children[1] is actions
    ctx["submit"].press()
    ctx["submit"].press()
    assert submitted == [q["answer"]]


def test_android_small_large_font_gap_controls_keep_the_same_bank_for_local_edits(monkeypatch):
    q = question()
    widgets = ui(2)
    widgets.current_platform = "android"
    layouts = []
    described = {}
    widgets.describe_android = lambda button, name: described.update({button: name})
    for name in ("row", "col"):
        original = getattr(widgets, name)
        def build(*children, axis=name, factory=original, **kwargs):
            result = factory(*children, **kwargs)
            result.axis = axis
            return result
        setattr(widgets, name, build)
    size = SimpleNamespace(size=SimpleNamespace(width=320))
    q["multi_cloze"]["slots"][0]["choices"].append("どちらであってもかまいません")
    view = controls(SimpleNamespace(main_window=size), widgets, q, cloze.initial_draft(q),
                    layouts.append, lambda _: False, lambda: True)
    ctx = view._multi_cloze_context
    assert view.children[1].axis == "col"
    assert all(len(row.children) == 1 for row in view.children[-1].children)
    active = ctx["slots"]["slot1"]
    assert described[active] == "第 1 空，未填，当前空"
    first = ctx["choices"][0]
    first.press()
    assert described[active] == "第 1 空，已填"
    second = ctx["choices"][1]
    second.press()
    assert ctx["choices"][1] is second and len(layouts) == 2
    ctx["submit"].press()
    assert ctx["choices"][1] is second and second.enabled
    second.press()
    assert len(layouts) == 2 and described[ctx["slots"]["slot2"]] == "第 2 空，已填，当前空"


def test_multi_gap_never_marks_only_the_complete_half_of_the_bank(monkeypatch):
    from kanamemory import question_readings as qr
    from kanamemory.multi_cloze_ui import _bank_labels

    q = question()
    slots = q["multi_cloze"]["slots"]
    slots[0]["choices"] = ["学校", "駅"]
    slots[1]["choices"] = ["家", "本"]
    options = {"学校": [(0, 2, "がっこう", -1)], "駅": [(0, 1, "えき", -1)], "家": [(0, 1, "いえ", -1)]}
    monkeypatch.setattr(qr, "_active", lambda: True)
    monkeypatch.setattr(qr, "question_entry", lambda _: {"ids": (), "options": options})
    plain = _bank_labels(q, slots, set(), shorten=True)
    assert all(value == caption for labels in plain.values() for value, caption in labels)
    options["本"] = [(0, 1, "ほん", -1)]
    marked = _bank_labels(q, slots, set(), shorten=True)
    assert marked["slot1"][0] == ("学校", "学校（がっこう）")
    assert marked["slot2"][1] == ("本", "本（ほん）")
    assert _bank_labels(dict(q, tests_reading=True), slots, set(), shorten=True) == plain


def test_inline_cloze_failed_saves_preserve_visible_sentence_and_duplicate_slot_identity(monkeypatch):
    from kanamemory import question_support as support
    from kanamemory.multi_cloze_ui import prompt_view
    from support.multi_cloze_support import Node

    q = question()
    for slot in q["multi_cloze"]["slots"]:
        slot["choices"].append("東京")
    widgets = ui()
    widgets.current_platform, widgets.NEUTRAL = "android", "#ddd"
    monkeypatch.setattr(support, "render_prompt_plan", lambda *args, **kw: Node())
    app = SimpleNamespace(main_window=SimpleNamespace(size=SimpleNamespace(width=384)))
    prompt = prompt_view(app, widgets, q, {}, known_ids=set())
    ok = [True]
    bank = controls(app, widgets, q, {}, lambda d: ok[0], lambda a: False, lambda: True,
                    prompt=prompt, known_ids=set())
    ctx = bank._multi_cloze_context
    for _ in range(2):
        assert ctx["choices"][-1].text == "東京"
        ctx["choices"][-1].press()
    assert ctx["submit"].enabled and prompt._prompt_support["prompt"] == "私東京学校東京行きます。"
    ctx["submit"].press()
    assert ctx["submit"].enabled and not ctx["locked"]
    ok[0] = False
    ctx["slots"]["slot2"].press()
    ctx["reset"].press()
    assert ctx["submit"].enabled and ctx["slots"]["slot2"].text == "東京"
    ok[0] = True
    ctx["slots"]["slot2"].press()
    assert prompt._prompt_support["prompt"] == "私東京学校（②）行きます。"
    assert not ctx["submit"].enabled


def test_zero_length_connector_is_an_explicit_choice_with_an_unchanged_value():
    from kanamemory.multi_cloze_ui import _bank_labels

    q = question()
    slots = q["multi_cloze"]["slots"]
    slots[0]["choices"] = ["昨日ここで会った" + link + "学生さん" for link in ("", "の", "な")]
    before = deepcopy(q)
    assert _bank_labels(q, slots, None, shorten=True)["slot1"] == [
        ("昨日ここで会った学生さん", "不加字"), ("昨日ここで会ったの学生さん", "の"),
        ("昨日ここで会ったな学生さん", "な")]
    assert all(raw == label for raw, label in _bank_labels(q, slots, None, shorten=False)["slot1"])
    assert q == before


def test_numbered_sound_task_keeps_the_public_goal_and_shows_no_answer():
    from kanamemory.question_control_help import instruction_view, control_help

    q = dict(question(), kind="pronunciation_application", task="起音方式 · 拍", prompt="おと\n（1） · （2）",
             practice=dict(task_family="sound_multi_gap", schema_version=1, reviewed=True))
    for n, slot in enumerate(q["multi_cloze"]["slots"], 1):
        slot.update(quote=f"（{n}）")
    cue = instruction_view(q)[0]
    assert cue == "① 起音方式　② 总拍数" and "点编号" in control_help(q, cue)
    assert instruction_view(dict(q, answer="private"))[0] == cue
    for change in (dict(prompt_visible=False), dict(requires_audio=True), dict(practice={}),
                   dict(task="起音方式 · 拍。请说明理由。"), dict(guided=True)):
        assert instruction_view({**q, **change})[0] != cue
        assert not control_help({**q, **change}, cue)


def test_slot_choices_save_then_advance_and_submit_once():
    q, view, ctx, saved, submitted, active = setup()
    assert not ctx["submit"].enabled and not ctx["clear"].enabled
    assert ctx["slots"]["slot1"].style["font_weight"] == "bold"
    ctx["choices"][0].press()
    assert len(saved) == 1 and ctx["draft"]["cloze_state"]["active_slot"] == "slot2"
    assert ctx["slots"]["slot1"].text == "① 已填"
    assert ctx["slots"]["slot2"].text == "填 ②"
    assert ctx["clear"].text == "撤销 ①"
    assert ctx['clear'].enabled  # next gap is empty, but the previous choice can be undone
    ctx["choices"][0].press()
    assert ctx["submit"].enabled
    ctx["submit"].press()
    ctx["submit"].press()
    assert submitted == [q["answer"]]
    assert ctx["locked"]
    assert not any("cloze1:" in node.text for node in descendants(view))


@pytest.mark.parametrize("raises", [False, True])
def test_failed_save_preserves_draft_and_visible_selection(raises):
    def fail(draft):
        if raises:
            raise ValueError("synthetic failure")
        return False
    _, _, ctx, _, submitted, _ = setup(save=fail)
    before = deepcopy(ctx["draft"])
    ctx["choices"][0].press()
    assert ctx["draft"] == before
    assert ctx["slots"]["slot1"].text == "填 ①" and not submitted
    assert ctx["clear"].text == "撤销"
    assert "未保存" in ctx["status"].text


def test_raised_save_and_submit_failures_record_only_error_metadata(monkeypatch):
    from kanamemory import diagnostic_events as events
    monkeypatch.setattr(events, "_buffer", events.DiagnosticBuffer())
    def fail(value):
        raise ValueError("private draft answer")
    _, _, ctx, _, _, _ = setup(save=fail)
    ctx["choices"][0].press()
    _, _, ctx, _, _, _ = setup(submit=fail)
    ctx["choices"][0].press(); ctx["choices"][0].press(); ctx["submit"].press()
    assert not ctx["locked"] and "未提交" in ctx["status"].text
    rows = events.error_events()
    assert [(row["operation"], row["stage"], row["error_type"]) for row in rows] == [
        ("multi_cloze", "save", "ValueError"), ("multi_cloze", "commit", "ValueError")]
    assert "private" not in repr(rows)


def test_selecting_old_slot_does_not_change_which_choice_was_last():
    _, _, ctx, saved, _, _ = setup()
    ctx["choices"][0].press()
    ctx["choices"][0].press()
    ctx["slots"]["slot1"].press()
    assert ctx["slots"]["slot1"].text == "换 ①"
    assert ctx["clear"].text == "撤销 ②"
    ctx["clear"].press()
    assert ctx["clear"].text == "撤销 ①"
    assert ctx["draft"]["cloze_state"]["values"] == {"slot1": "は"}
    assert ctx["draft"]["answer"] == "" and not ctx["submit"].enabled
    assert len(saved) == 4


def test_stale_choice_and_offscreen_handlers_cannot_edit_or_submit():
    _, _, ctx, saved, submitted, active = setup()
    stale_choice = ctx["choices"][1]
    ctx["choices"][0].press()
    stale_choice.press()
    assert len(saved) == 1
    active[0] = False
    ctx["choices"][0].press()
    ctx["slots"]["slot1"].press()
    ctx["submit"].handler()
    assert len(saved) == 1 and not submitted


def test_restored_complete_draft_keeps_choices_and_allows_local_revision():
    q = question()
    draft = cloze.edit_slot(q, cloze.edit_slot(q, cloze.initial_draft(q), value="は"), value="に")
    prior = deepcopy(draft)
    view = controls(SimpleNamespace(), ui(), q, draft, lambda state: None, lambda answer: None, lambda: True)
    ctx = view._multi_cloze_context
    assert draft == prior and ctx["draft"] == prior and ctx["submit"].enabled
    assert ctx["slots"]["slot2"].text == "换 ②"


def test_detached_choices_cannot_overwrite_a_reselected_gap():
    _, _, ctx, saved, _, _ = setup()
    old = ctx["choices"][1]
    ctx["choices"][0].press()
    ctx["slots"]["slot1"].press()
    old.press()
    assert len(saved) == 2
    assert ctx["draft"]["cloze_state"]["values"] == {"slot1": "は"}
    ctx["choices"][1].press()
    assert ctx["draft"]["cloze_state"]["values"] == {"slot1": "を"}
    assert ctx["slots"]["slot1"].text == "① 已填"


def test_legacy_gap_draft_labels_the_actual_undo_target_in_sentence_order():
    q = question()
    draft = cloze.edit_slot(q, cloze.edit_slot(q, cloze.initial_draft(q), slot_id="slot2", value="に"),
                            slot_id="slot1", value="は")
    del draft["cloze_state"]["selection_order"]
    view = controls(SimpleNamespace(), ui(), q, draft, lambda state: None, lambda answer: None, lambda: True)
    ctx = view._multi_cloze_context
    assert ctx["clear"].text == "撤销 ②"
    ctx["clear"].press()
    assert ctx["draft"]["cloze_state"]["values"] == {"slot1": "は"}


def test_submit_failure_unlocks_same_draft_for_retry():
    calls = []
    def submit(answer):
        calls.append(answer)
        return len(calls) > 1
    q, _, ctx, _, _, _ = setup(submit=submit)
    ctx["choices"][0].press()
    ctx["choices"][0].press()
    ctx["submit"].press()
    assert not ctx["locked"] and ctx["draft"]["answer"] == q["answer"]
    ctx["submit"].press()
    assert ctx["locked"] and calls == [q["answer"], q["answer"]]


def test_nonterminal_guide_submission_remains_editable_without_failure_message():
    calls = []
    q, _, ctx, _, _, _ = setup(submit=lambda answer: calls.append(answer))
    ctx["choices"][0].press()
    ctx["choices"][0].press()
    ctx["submit"].press()
    assert calls == [q["answer"]] and not ctx["locked"]
    assert ctx["status"].text == "" and ctx["submit"].enabled
    ctx["slots"]["slot1"].press()
    ctx["choices"][1].press()
    assert ctx["draft"]["cloze_state"]["values"]["slot1"] == "を"


@pytest.mark.parametrize("width,scale", [(208, 1.3), (360, 2), (360, 1)])
def test_long_choices_use_one_column_without_fixed_text_height(width, scale):
    q = question()
    q["multi_cloze"]["slots"][0]["choices"].append("にほかならないということは")
    view = controls(SimpleNamespace(main_window=SimpleNamespace(size=SimpleNamespace(width=width))),
                    ui(scale), q, cloze.initial_draft(q), lambda state: None, lambda answer: None, lambda: True)
    option_rows = view.children[1].children
    assert all(len(row.children) == 1 for row in option_rows)
    assert all(len(row.children) <= 3 for row in view.children[0].children)
    assert all("height" not in button.style and button.style["multiline"]
               for button in view._multi_cloze_context["choices"])
