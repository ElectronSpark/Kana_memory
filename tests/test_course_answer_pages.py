"""The result of a course answer and its detail page without the app object (design 13, C4).

The wording, the values and actions of the result pages, and the two pages: each drawn from a hand-written
model into fake controls, with the full ordered list of children, every control's keyword arguments, where
the handed-in controls stand (including near_miss and reduced probe-first mode) and the action every button
hands on with the pressed control. The page module follows the shared page contract; the pure modules import
exactly their registered modules.
"""
import ast
import dataclasses
from pathlib import Path

import pytest

from kanamemory import ui_components as component_ui
from kanamemory.course_line import answer_display as display, answer_model as model
from kanamemory.course_line.answer_display import AnswerButton, DetailModel, FeedbackModel, detail_model
from kanamemory.course_line.answer_model import AnswerAction, AnswerActionKind as Kind
from kanamemory.course_line.ui import answer_pages
from support.fake_ui import View
from support.ui_module_contract import assert_page_module_holds_no_app_store_or_service


@pytest.fixture
def fake_ui(monkeypatch):
    def control(kind):
        def make(*children, **style):
            return View(*children, style=(kind, style))
        return make

    monkeypatch.setattr(component_ui, "label", lambda text, **style: View(text=text, style=("label", style)))
    monkeypatch.setattr(component_ui, "button",
                        lambda text, handler, **style: View(text=text, on_press=handler, style=("button", style)))
    monkeypatch.setattr(component_ui, "row", control("row"))
    monkeypatch.setattr(component_ui, "col", control("col"))
    monkeypatch.setattr(component_ui, "font_scale", lambda: 1.0)
    monkeypatch.setattr(answer_pages, "build_answer_feedback", lambda result, *, structure_error=None,
                                                                  distinguish_reveal=False, reference="",
                                                                  review_allowed=True: View(
        text="判定", style=("verdict", {"result": result, "structure_error": structure_error})))


def drawn(children):
    """Each control as (kind, text, keyword arguments), a box followed by what it holds; a handed-in control
    as itself."""
    flat = []
    for child in children:
        if child.style is None:
            flat.append(child)
            continue
        flat.append((child.style[0], child.text, child.style[1]))
        flat.extend(drawn(child.children))
    return flat


def recorder():
    pressed = []
    return pressed, lambda action, widget: pressed.append((action, widget))


def buttons(children):
    found = []
    for child in children:
        if child.style is not None and child.style[0] == "button":
            found.append(child)
        found.extend(buttons(child.children))
    return found


QUESTION = {"id": "q-1", "target_id": "grammar:synthetic:g", "kind": "grammar_meaning", "answer": "正在读书"}
RESULT = {"correct": True, "outcome": "correct"}
MUTED = component_ui.MUTED
TUTOR = AnswerButton("问 AI", AnswerAction(Kind.TUTOR, question_id="q-1"))
DETAIL = AnswerButton("详细", AnswerAction(Kind.DETAIL))
RATINGS = tuple(AnswerButton(caption, AnswerAction(Kind.RATE, rating=name, question_id="q-1"))
                for caption, name in (("再学一次", "again"), ("有些困难", "hard"), ("记住了", "good"), ("很轻松", "easy")))
SAVE = AnswerButton("保存并继续", AnswerAction(Kind.RATE, rating="again", question_id="q-1"))
HELP_ROW = [("row", "", {}), ("col", "", {"flex": 1}),
            ("button", "问 AI", {"compact": True, "width": 72, "font_size": 12}),
            ("button", "详细", {"compact": True, "width": 72, "font_size": 12})]
RATING_ROWS = [("row", "", {}), ("button", "再学一次", {"flex": 1, "multiline": True}),
               ("button", "有些困难", {"flex": 1, "multiline": True}),
               ("row", "", {}), ("button", "记住了", {"flex": 1, "multiline": True}),
               ("button", "很轻松", {"flex": 1, "multiline": True})]


def page_model(**fields):
    base = dict(page="learning_feedback", title="作答结果", question=QUESTION, result=RESULT, structure_error=None,
                answer_kind=display.ANSWER_LABEL, answer_text="正在读书", answer_role="ui", entered="正在读书",
                asked=None, asked_role=None, needs_teaching=None, entered_shown=None, diagnosis=None,
                known_wrong=None, explanation=None, option_notes=None, tutor=TUTOR, detail=DETAIL, unresolved=None,
                ratings=RATINGS, save=None, reduced=False)
    return FeedbackModel(**{**base, **fields})


# --- the wording, the vocabulary ----------------------------------------------------------------------------

def test_every_fixed_text_of_the_result_pages():
    assert (display.FEEDBACK_PAGE, display.FEEDBACK_TITLE) == ("learning_feedback", "作答结果")
    assert (display.DETAIL_PAGE, display.DETAIL_TITLE) == ("learning_feedback_detail", "详细")
    assert (display.NEED_AUDIO, display.NEED_ANSWER, display.NEED_COMPLETE) == (
        "请先成功播放题目。", "请先作答。", "请完成作答。")
    assert display.BUSY_SUBMIT == "数据库正忙，答案尚未提交，请稍后再点提交。"
    assert display.BUSY_RATING == "数据库正忙，评级尚未保存。请稍后再点一次。"
    assert display.NEEDS_TEACHING == "先补学这项内容，再安排独立练习。"
    assert display.PROBE_REDUCED_NOTE == "还有待测项，暂不展开讲解。"
    assert (display.STRUCTURE_WORD, display.STRUCTURE_OTHER) == (
        "把带句号「。」的词块放在最后。本次不调整单词复习。", "把带句号「。」的词块放在最后。本次不调整复习。")
    assert display.SPELLING_UNRESOLVED == "本次不调整读音复习。"
    assert (display.ASK_AI, display.DETAIL, display.SAVE_AND_CONTINUE, display.BACK_TO_RESULT) == (
        "问 AI", "详细", "保存并继续", "返回结果")
    assert display.RATINGS == (("再学一次", "again"), ("有些困难", "hard"), ("记住了", "good"), ("很轻松", "easy"))


def test_the_values_and_the_actions_of_the_result_pages():
    def fields(cls):
        return [(field.name, field.default) for field in dataclasses.fields(cls)]
    missing = dataclasses.MISSING
    assert fields(model.Refused) == [("message", missing)]
    assert fields(model.Graded) == [("result", missing), ("outcome", missing)]
    assert fields(model.Busy) == [] and fields(model.Recorded) == [("result", missing)]
    assert fields(model.Rated) == [("item", missing)]
    assert fields(AnswerAction) == [("kind", missing), ("rating", None), ("question_id", None), ("pause_retry", False)]
    assert [kind.name for kind in Kind] == ["RATE", "TUTOR", "DETAIL", "BACK", "RECHECK_READING"]
    assert all(cls.__dataclass_params__.frozen for cls in (
        model.Refused, model.Graded, model.Busy, model.Recorded, model.Rated, AnswerAction, AnswerButton,
        FeedbackModel, DetailModel))


def test_the_detail_model_reads_words_and_expressions_in_the_study_face():
    word = detail_model({"title": "学校", "family": "word"})
    assert word == DetailModel(page="learning_feedback_detail", title="详细", item_title="学校", title_role="study",
                               back=AnswerButton("返回结果", AnswerAction(Kind.BACK)))
    assert detail_model({"title": "おはよう", "family": "grammar", "domain": "expression"}).title_role == "study"
    assert detail_model({"title": "〜ている", "family": "grammar"}).title_role == "ui"


# --- the result page -----------------------------------------------------------------------------------------

def test_a_right_answer_with_its_speaker_and_the_four_ratings(fake_ui):
    answer, speaker = View(text="正在读书"), View(text="🔊")
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page_model(), answer=answer, speaker=speaker, notes=[], on_action=on_action)
    assert drawn(children) == [("verdict", "判定", {"result": RESULT, "structure_error": None}),
                               ("row", "", {}), answer, speaker, *HELP_ROW, *RATING_ROWS]
    for control in buttons(children):
        control.on_press(control)
    assert pressed == [(TUTOR.action, buttons(children)[0]), (DETAIL.action, buttons(children)[1]),
                       *[(button.action, control) for button, control in zip(RATINGS, buttons(children)[2:])]]


def test_concrete_practice_hint_is_shown_as_text_and_keeps_the_same_actions(fake_ui):
    hint = "目标空已填对。对照示范，看看第 2 空在句中的用法。"
    page = page_model(practice_hint=hint, ratings=None, save=SAVE)
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page, answer=View(text="答案"), speaker=None,
                                          notes=[], on_action=on_action)
    assert ("label", hint, {"size": 13, "color": MUTED}) in drawn(children)
    controls = buttons(children)
    assert [control.text for control in controls] == ["问 AI", "详细", "保存并继续"]
    controls[-1].on_press(controls[-1])
    assert pressed == [(SAVE.action, controls[-1])]


def test_ungraded_recall_hides_the_whole_result_and_restores_the_original_action(fake_ui):
    page = page_model(result={"outcome": "incorrect", "correct": False}, ratings=None, save=SAVE,
                      recall_prompt=("只写动词", "店でパンを買う。"), practice_hint="词尾对照",
                      explanation="答案解析", entered_shown="買うます")
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page, answer=View(text="買います"), speaker=None,
                                           notes=[View(text="私人笔记")], on_action=on_action)
    def button(caption):
        return next(b for b in buttons(children) if b.text == caption)
    save = button("保存并继续")
    assert buttons(children)[-1] is save
    hide = button("遮住答案再想一次")
    hide.on_press(hide)
    from support.fake_ui import text_of
    content = text_of(children[0])
    assert "只写动词" in content and "店でパンを買う。" in content
    assert all(s not in content for s in ("買います", "答案解析", "買うます", "私人笔记", "词尾对照"))
    assert [b.text for b in buttons(children)] == ["核对并返回结果"]
    restore = button("核对并返回结果")
    restore.on_press(restore)
    hide.on_press(hide)
    assert save is button("保存并继续") and "私人笔记" in text_of(children[0])
    button("遮住答案再想一次").on_press(button("遮住答案再想一次"))
    restore.on_press(restore)
    assert [b.text for b in buttons(children)] == ["核对并返回结果"]
    button("核对并返回结果").on_press(button("核对并返回结果"))
    assert not pressed
    save.on_press(save)
    assert pressed == [(SAVE.action, save)]


def test_correct_alternate_order_precedes_the_example_with_its_speaker(fake_ui):
    from support.fake_ui import text_of

    _, on_action = recorder()
    children = answer_pages.feedback_page(page_model(accepted_order="毎朝、父は新聞を読みます。"),
                                          answer=View(text="父は毎朝新聞を読みます。"), speaker=View(text="播放"),
                                          notes=[], on_action=on_action)
    text = text_of(View(*children))
    parts = ["你的语序也正确", "毎朝、父は新聞を読みます。", "另一种语序", "父は毎朝新聞を読みます。", "播放"]
    assert [text.index(t) for t in parts] == sorted(text.index(t) for t in parts)


def test_reordered_expression_hides_answer_and_options_until_requested_and_restores_ratings(fake_ui):
    from support.fake_ui import text_of

    check = display.LocalChoice("选读音", "違います", "ちがいます", ("たがいます", "ちがいます"), "違います（ちがいます）")
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page_model(expression_reading=check, explanation="解析"),
                                          answer=View(text="いいえ、違います（ちがいます）。"),
                                          speaker=None, notes=[], on_action=on_action)
    panel, = children

    def press(text):
        control = next(b for b in buttons(children) if b.text == text)
        control.on_press(control)
        return control

    ratings = buttons(children)[-4:]
    press("再试读音")
    assert "違います" in text_of(panel) and all(t not in text_of(panel) for t in ("解析", *check.options))
    stale = press("看选项")
    press("返回结果")
    press("再试读音")
    stale.on_press(stale)
    assert "ちがいます" not in text_of(panel)
    press("看选项")
    press("たがいます")
    assert check.solution in text_of(panel) and "遮住答案" not in text_of(panel)
    press("返回结果")
    assert buttons(children)[-4:] == ratings and "解析" in text_of(panel) and not pressed
    assert press("记住了") is ratings[2] and pressed == [(RATINGS[2].action, ratings[2])]


def test_single_gap_recall_masks_choices_then_shows_the_complete_sentence(fake_ui):
    from support.fake_ui import text_of

    check = display.LocalChoice("选空缺部分", "学生です（　）。", "か", ("を", "か"),
                                "学生です【か】。", focus="空缺", context_hint="是学生吗？")
    pressed, on_action = recorder()
    page = page_model(meaning_recheck=check, explanation="解析", save=SAVE, ratings=None)
    children = answer_pages.feedback_page(page, answer=View(text="か"), speaker=None,
                                          notes=[View(text="笔记")], on_action=on_action)
    panel, = children

    def press(text):
        control = next(b for b in buttons(children) if b.text == text)
        control.on_press(control)
        return control

    save = buttons(children)[-1]
    press("遮住选项再填一次")
    assert "学生です（　）。" in text_of(panel)
    assert not any(text in text_of(panel) for text in ("是学生吗？", "か", "を", "解析", "笔记", "保存并继续"))
    press("看选项")
    assert "是学生吗？" in text_of(panel)
    old = press("を")
    assert "学生です【か】。" in text_of(panel)
    press("遮住空缺再想一次")
    old.on_press(old)
    assert "か" not in text_of(panel)
    press("核对空缺")
    assert "学生です【か】。" in text_of(panel)
    press("返回结果")
    assert not pressed and "笔记" in text_of(panel)
    assert press("保存并继续") is save and pressed == [(SAVE.action, save)]


def test_kana_meaning_recheck_hides_notes_delays_choices_and_keeps_the_same_save(fake_ui):
    from support.fake_ui import text_of

    check = display.LocalChoice("选本课词义 ·「くる」", "先生がくる。", "来", ("来", "去"), "くる · 来")
    pressed, on_action = recorder()
    page = page_model(meaning_recheck=check, explanation="解析", save=SAVE, ratings=None)
    children = answer_pages.feedback_page(page, answer=View(text="来"), speaker=None,
                                          notes=[View(text="笔记")], on_action=on_action)
    panel, = children

    def press(text):
        control = next(b for b in buttons(children) if b.text == text)
        control.on_press(control)
        return control

    save = buttons(children)[-1]
    press("再想词义")
    assert "先生がくる。" in text_of(panel) and "不计分" in text_of(panel)
    assert all(t not in text_of(panel) for t in ("来", "去", "解析", "笔记", "保存并继续"))
    press("看选项")
    stale = press("去")
    assert check.solution in text_of(panel) and "选对了" not in text_of(panel)
    hide = press("遮住词义再想一次")
    assert "先生がくる。" in text_of(panel)
    assert all(t not in text_of(panel) for t in ("来", "去", "解析", "笔记", "保存并继续"))
    reveal = press("核对词义")
    assert check.solution in text_of(panel) and "先生がくる。" in text_of(panel)
    press("返回结果")
    press("再想词义")
    press("看选项")
    hide.on_press(hide)
    reveal.on_press(reveal)
    stale.on_press(stale)
    press("来")
    assert "遮住词义再想一次" not in text_of(panel)
    assert "选对了" in text_of(panel)
    press("返回结果")
    assert not pressed and "笔记" in text_of(panel)
    assert press("保存并继续") is save and pressed == [(SAVE.action, save)]


def test_unlisted_form_can_hide_the_example_without_exposing_the_submission(fake_ui):
    from support.fake_ui import text_of
    page = page_model(question={"kind": "grammar_cloze"}, result=dict(correct=None, outcome="unresolved"),
                      entered_shown="のんできて", ratings=None, save=SAVE,
                      recall_prompt=("补一处 · 假名", "水を（　）ください。"))
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page, answer=View(text="のんで"), speaker=None,
                                          notes=[], on_action=on_action)
    panel, = children
    def press(label):
        button = next(b for b in buttons(children) if b.text == label)
        button.on_press(button)
    press("遮住示范再填一次")
    assert "水を（　）ください。" in text_of(panel) and "のんで" not in text_of(panel)
    press("核对并返回结果")
    assert "のんできて" in text_of(panel) and not pressed


def test_one_level_retry_hides_the_graph_without_a_second_submission(fake_ui):
    from support.fake_ui import text_of
    from support.pitch_practice_support import perform, question
    from kanamemory.course_line.gap_feedback import pitch_level_check
    q = question()
    result = dict(correct=False, outcome="incorrect", pitch_errors=["levels"],
                  answered_text=perform(q, ["L", "L", "L"])["answer"])
    page = page_model(question=q, result=result, ratings=None, save=SAVE,
                      substitution_checks=pitch_level_check(q, result))
    pressed, on_action = recorder()
    covered = []
    children = answer_pages.feedback_page(page, answer=View(text="原音高图"), speaker=None, notes=[],
                                          on_cover=covered.append, on_action=on_action)
    panel, = children

    def press(label):
        button = next(b for b in buttons(children) if b.text == label)
        button.on_press(button)
        return button
    press("只练这一拍")
    assert "原音高图" not in text_of(panel) and "【きょ ？】" in text_of(panel)
    old = press("低")
    assert "这一拍标高" in text_of(panel)
    press("返回结果")
    old.on_press(old)
    assert covered == [True, False] and "原音高图" in text_of(panel) and not pressed
    press("保存并继续")
    assert len(pressed) == 1


def test_multi_gap_retry_hides_upcoming_solutions_and_reuses_the_original_rating(fake_ui):
    from support.fake_ui import text_of
    from support.multi_cloze_support import question
    from kanamemory.course_line.gap_feedback import multi_gap_checks
    from kanamemory.multi_cloze import encode_answer, grade_answer
    q = question()
    text = encode_answer(["を", "で"])
    result = dict(grade_answer(q, text), answered_text=text, outcome="incorrect")
    checks = tuple(dataclasses.replace(c, context_hint="我去学校。") for c in multi_gap_checks(q, result))
    page = page_model(question=q, result=result, ratings=None, save=SAVE, substitution_checks=checks)
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page, answer=View(text="私は学校へ行きます。"), speaker=None,
                                          notes=[], on_action=on_action)
    panel, = children
    def press(label):
        button = next(b for b in buttons(children) if b.text == label)
        button.on_press(button)
        return button
    press("只练错空")
    assert "选第 1 空" in text_of(panel) and "へ" not in text_of(panel)
    assert "我去学校。" not in text_of(panel)
    hint = press("查看原题提示")
    assert "我去学校。" in text_of(panel)
    press("收起原题提示")
    old = press("を")
    assert "参考填法「は」" in text_of(panel) and "へ" not in text_of(panel)
    more = press("继续下一空")
    old.on_press(old)
    hint.on_press(hint)
    assert "我去学校。" not in text_of(panel)
    assert "选第 2 空" in text_of(panel) and "私は学校（　）行きます。" in text_of(panel)
    press("へ")
    more.on_press(more)
    assert "私は学校へ行きます。" in text_of(panel)
    press("返回结果")
    assert not pressed
    save = press("保存并继续")
    assert pressed == [(SAVE.action, save)]


def test_practice_only_the_missed_slots_returns_to_the_original_save(fake_ui):
    from support.fake_ui import text_of

    checks = (display.LocalChoice("选时间表达", "（　）読み…", "昨日", ("昨日に", "昨日"), "昨日読み…"),
              display.LocalChoice("选礼貌过去式", "昨日読み（　）。", "ました", ("ました", "ます"), "昨日読みました。"))
    page = page_model(result={"outcome": "incorrect", "correct": False}, ratings=None, save=SAVE,
                      recall_prompt=("整句", "朝に読みました。"), substitution_checks=checks, known_wrong="答后解析")
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page, answer=View(text="昨日読みました。"), speaker=None,
                                          notes=[], on_action=on_action)
    panel, = children

    def button(text):
        return next(b for b in buttons(children) if b.text == text)

    def press(text):
        control = button(text)
        control.on_press(control)
        return control

    save = button("保存并继续")
    press("只练错处")
    assert "不计分" in text_of(panel) and "答后解析" not in text_of(panel) and "ました" not in text_of(panel)
    stale = button("昨日に")
    press("返回结果")
    press("只练错处")
    stale.on_press(stale)
    old = press("昨日に")
    assert "这里用「昨日」" in text_of(panel)
    more = press("再练句尾")
    old.on_press(old)
    assert "2/2" in text_of(panel) and "昨日読み（　）。" in text_of(panel)
    press("ました")
    more.on_press(more)
    assert "选对了" in text_of(panel) and "昨日読みました。" in text_of(panel)
    press("遮住答案再想一次")
    assert "朝に読みました。" in text_of(panel)
    press("核对并返回结果")
    assert "答后解析" in text_of(panel) and button("保存并继续") is save and not pressed
    press("保存并继续")
    assert pressed == [(SAVE.action, save)]


def test_order_rehearsal_is_local_and_preserves_the_save_button_and_fixed_prefix(fake_ui):
    from support.fake_ui import text_of

    check = display.OrderRecall("私は", ("読みます。", "本を", "よく"), ("私はよく本を読みます。", "私は本をよく読みます。"))
    model = page_model(result={"outcome": "incorrect", "correct": False}, ratings=None, save=SAVE,
                       order_recall=check, known_wrong="原解析")
    pressed, on_action = recorder()
    covered = []
    children = answer_pages.feedback_page(model, answer=View(text=check.examples[0]), speaker=None,
                                          notes=[], on_action=on_action, on_cover=covered.append)
    panel, = children

    def button(text):
        return next(b for b in buttons(children) if b.text == text)

    def press(text):
        control = button(text)
        control.on_press(control)
        return control

    save = button("保存并继续")
    press("遮住答案再排一次")
    assert "私は" in text_of(panel) and "句首已给出" in text_of(panel)
    assert not any(s in text_of(panel) for s in ("原解析", "保存并继续", check.examples[0]))
    old = press("読みます。")
    press("撤回一块")
    old.on_press(old)
    for text in ("本を", "よく", "読みます。"):
        press(text)
    assert "和参考语序一致" in text_of(panel) and check.examples[1] in text_of(panel)
    for text in ("从头再排", "読みます。", "よく", "本を"):
        press(text)
    assert "对照一种参考语序" in text_of(panel) and check.examples[0] in text_of(panel)
    press("返回结果")
    old.on_press(old)
    assert save is button("保存并继续") and not pressed and covered == [True, False]


@pytest.mark.parametrize("correct", [True, False])
def test_free_start_preserves_repeated_chips_and_the_original_result(fake_ui, correct):
    from support.fake_ui import text_of

    check = display.OrderRecall("私は", ("朝", "も", "夜", "も", "読む。"), ("私は朝も夜も読む。",),
                                ("朝も夜も私は読む。",), ("も", "私は", "読む。", "夜", "朝", "も"))
    model = page_model(result={"outcome": "correct" if correct else "incorrect", "correct": correct},
                       ratings=RATINGS if correct else None, save=None if correct else SAVE, order_recall=check)
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(model, answer=View(text=check.examples[0]), speaker=None,
                                          notes=[], on_action=on_action)
    panel, = children

    def press(label):
        control = next(b for b in buttons(children) if b.text == label)
        control.on_press(control)
        return control

    original_buttons = list(buttons(children))
    if not correct:
        for label in ("遮住答案再排一次", *check.pieces):
            press(label)
    press("换个开头再排")
    assert "这次句首也能移动" in text_of(panel) and check.examples[0] not in text_of(panel)
    assert not any(b in original_buttons for b in buttons(children))
    press("朝")
    stale = press("も")
    stale.on_press(stale)
    assert sum(b.text == "も" for b in buttons(children)) == 1
    for label in ("私は", "撤回一块", "夜", "も", "私は", "読む。"):
        press(label)
    assert "这个开头也可以" in text_of(panel) and check.other_starts[0] in text_of(panel)
    for label in ("从头再排", "私は", *check.pieces):
        press(label)
    assert "这是原题的开头" in text_of(panel) and check.other_starts[0] in text_of(panel)
    press("返回结果")
    assert not pressed and check.examples[0] in text_of(panel)
    assert all(b in buttons(children) for b in original_buttons if b.text not in ("换个开头再排", "遮住答案再排一次"))


def test_sentence_recall_hides_the_reviewed_note_with_the_answer(fake_ui):
    from support.fake_ui import text_of

    page = page_model(result={"outcome": "incorrect", "correct": False}, ratings=None, save=SAVE,
                      recall_prompt=("整句 · 把「朝」换成「昨日」", "朝に読みました。"),
                      known_wrong="这里不用「に」。", entered_shown="昨日に読みました。")
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(page, answer=View(text="昨日読みました。"), speaker=None,
                                          notes=[], on_action=on_action)
    panel, = children
    text = text_of(panel)
    assert text.index("这里不用") < text.index("遮住答案")
    hide = next(b for b in buttons(children) if b.text == "遮住答案再想一次")
    hide.on_press(hide)
    assert "整句" in text_of(panel) and "朝に読みました。" in text_of(panel)
    assert all(s not in text_of(panel) for s in ("这里不用", "昨日読みました", "昨日に読みました"))
    back, = buttons(children)
    back.on_press(back)
    assert text_of(panel) == text and not pressed


def test_reading_short_check_uses_plain_word_and_reveals_feedback_only_after_choice(fake_ui):
    from dataclasses import replace
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    action = AnswerAction(Kind.RECHECK_READING, question_id="q-1")
    main = page_model(reading_recheck=AnswerButton("短练读音", action), ratings=None, save=SAVE)
    pressed, on_action = recorder()
    main_children = answer_pages.feedback_page(main, answer=View(text="答案"), speaker=None,
                                               notes=[], on_action=on_action)
    control = buttons(main_children)[0]
    assert control.text == "短练读音"
    control.on_press(control)
    assert pressed == [(action, control)]

    check = ReadingRecheck("q-1", "e1", "刚才查看了答案。",
                           {"prompt": "鼻血", "answer": "はなぢ", "input_mode": "choice",
                            "choices": ["はなぢ", "はなち"]})
    choices = []

    def submit(_question, option):
        choices.append(option)
        return replace(check, answered=option, correct=False)

    children = answer_pages.reading_recheck_page(check, compose=None, on_submit=submit, on_recognition=lambda: None,
                                               on_return=lambda _w: None, active=lambda: True)
    assert ("label", "鼻血", {"size": 30, "bold": True, "text_role": "study"}) in drawn(children)
    assert not any(row[0] == "label" and row[1] == "はなぢ" for row in drawn(children))
    pick = next(button for button in buttons(children) if button.text == "はなち")
    pick.on_press(pick)
    assert choices == ["はなち"]
    assert ("label", "本题读音", {"size": 13, "color": MUTED}) in drawn(children)
    assert ("label", "はなぢ", {"size": 22, "text_role": "study"}) in drawn(children)
    assert [button.text for button in buttons(children)] == ["返回答题结果"]


def test_original_length_check_preserves_a_correct_recheck_and_never_resubmits(fake_ui):
    from kanamemory.course_line.reading_recheck import ReadingContrast, ReadingRecheck

    contrast = ReadingContrast("い（　）と", ("も", "もう"), "もう", segment=True)
    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading_choice", "input_mode": "choice",
                           "prompt": "妹", "answer": "いもうと"}, answered="いもうと", correct=True,
                           original_contrast=contrast)
    children = answer_pages.reading_recheck_page(
        check, compose=None, on_submit=lambda *_: pytest.fail("second submit"), on_recognition=lambda: None,
        on_return=lambda _w: None, active=lambda: True)
    assert any(row[1] == "这次辨认正确。" for row in drawn(children))
    start = next(b for b in buttons(children) if b.text == "再练原题的这一段")
    start.on_press(start)
    assert not any(row[1] == "いもうと" for row in drawn(children))
    option = next(b for b in buttons(children) if b.text == "もう")
    option.on_press(option)
    assert any(row[1] == "这一段选对了。" for row in drawn(children))
    assert check.correct and check.answered == "いもうと"


def test_choice_miss_comparison_stops_when_local_contrast_hides_the_options(fake_ui):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading_choice", "input_mode": "choice",
                           "family": "word", "ability": "reading", "prompt": "手紙",
                           "answer": "てがみ", "choices": ["てがみ", "てかみ"]}, answered="てかみ", correct=False)
    plays, comparisons = [], []
    children = answer_pages.reading_recheck_page(
        check, compose=None, on_submit=lambda *_: pytest.fail("second submit"), on_recognition=lambda: None,
        on_play=lambda c, entered: plays.append(c.entered_audio if entered else c.standard_audio),
        on_compare=lambda c, visible: comparisons.append(visible),
        on_return=lambda _w: None, active=lambda: True)
    first = {b.text: b for b in buttons(children)}
    for label in ("听所选读音", "听标准读音", "连听所选和标准", "只练这一拍"):
        first[label].on_press(first[label])
    assert plays == ["てかみ", "てがみ"] and len(comparisons) == 1 and not comparisons[0]()
    assert not any("听" in b.text for b in buttons(children))
    right = next(b for b in buttons(children) if b.text == "が")
    right.on_press(right)
    first["听所选读音"].on_press(first["听所选读音"])
    first["连听所选和标准"].on_press(first["连听所选和标准"])
    assert plays == ["てかみ", "てがみ"] and len(comparisons) == 1 and not comparisons[0]()
    assert any(b.text == "连听所选和标准" for b in buttons(children))


def test_whole_word_hint_hides_audio_and_reveals_one_mora_at_a_time(fake_ui):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading_choice", "input_mode": "choice",
                           "family": "word", "ability": "reading", "prompt": "教室",
                           "answer": "きょうしつ", "choices": ["きょうしつ", "ともだち"]},
                           answered="ともだち", correct=False)
    stops, plays = [], []
    children = answer_pages.reading_recheck_page(
        check, compose=None, on_submit=lambda *_: pytest.fail("second submit"), on_recognition=lambda: None,
        on_play=lambda *_: plays.append(True), on_hide_audio=lambda: stops.append(True),
        on_return=lambda _w: None, active=lambda: True)

    def press(label):
        button = next(b for b in buttons(children) if b.text == label)
        button.on_press(button)
        return button

    audio = press("听标准读音")
    start = press("按拍回想整个词")
    audio.on_press(audio)
    assert plays == [True] and stops == [True]
    assert not any(row[1] in ("きょうしつ", "ともだち") for row in drawn(children))
    assert any(row[1] == "○ ○ ○ ○" for row in drawn(children))
    first = press("提示下一拍")
    first.on_press(first)
    assert any(row[1] == "きょ ○ ○ ○" for row in drawn(children))
    press("提示下一拍")
    assert any(row[1] == "きょ う ○ ○" for row in drawn(children))
    press("提示下一拍")
    assert not any(b.text == "提示下一拍" for b in buttons(children))
    press("重新遮住")
    assert any(row[1] == "○ ○ ○ ○" for row in drawn(children))
    press("核对整个词")
    start.on_press(start)
    assert any(row[1] == "きょうしつ" for row in drawn(children))
    press("听标准读音")
    assert plays == [True, True]


def test_adjacent_mora_retry_hides_both_readings_until_the_choice(fake_ui):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading_choice", "input_mode": "choice",
                           "prompt": "友達", "answer": "ともだち", "choices": ["ともだち", "ともかし"]},
                           answered="ともかし", correct=False)
    children = answer_pages.reading_recheck_page(
        check, compose=None, on_submit=lambda *_: pytest.fail("second submit"), on_recognition=lambda: None,
        on_return=lambda _w: None, active=lambda: True)
    start = next(b for b in buttons(children) if b.text == "只练这一段")
    start.on_press(start)
    assert not any(row[1] in ("ともだち", "ともかし") for row in drawn(children))
    assert any(row[1] == "とも（　）" for row in drawn(children))
    options = {b.text: b for b in buttons(children)}
    options["かし"].on_press(options["かし"])
    options["だち"].on_press(options["だち"])
    assert any(row[1] == "这一段是「だち」。" for row in drawn(children))
    assert check.answered == "ともかし" and not check.correct


@pytest.mark.parametrize("picked", ["きっ", "き"])
def test_length_retry_offers_readable_segments_and_restores_only_after_choice(fake_ui, picked):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "", {"kind": "vocab_reading", "input_mode": "text",
                           "prompt": "切手", "answer": "きって"}, answered="きて", correct=False,
                           error_category="reading")
    children = answer_pages.reading_recheck_page(
        check, compose=None, on_submit=lambda *_: pytest.fail("second submit"), on_recognition=lambda: None,
        on_return=lambda _w: None, active=lambda: True)
    start = next(b for b in buttons(children) if b.text == "只练这一段")
    start.on_press(start)
    assert not any(row[1] in ("きて", "きって") for row in drawn(children))
    options = {b.text: b for b in buttons(children)}
    assert set(options) == {"き", "きっ", "返回答题结果"}
    options[picked].on_press(options[picked])
    message = "这一段选对了。" if picked == "きっ" else "这一段是「きっ」。"
    assert ("label", message, {"size": 15}) in drawn(children)
    assert ("label", "きって", {"size": 22, "text_role": "study"}) in drawn(children)


@pytest.mark.parametrize(("picked", "message"), [("が", "这一拍选对了。"), ("か", "这一拍是「が」。")])
def test_single_mora_retry_hides_the_answer_and_never_submits_again(fake_ui, picked, message):
    from kanamemory.course_line.reading_recheck import ReadingRecheck

    check = ReadingRecheck("s", "e", "刚才查看了答案。",
                           {"kind": "vocab_reading", "input_mode": "text", "prompt": "手紙", "answer": "てがみ"},
                           answered="てかみ", correct=False, error_category="reading")
    children = answer_pages.reading_recheck_page(
        check, compose=None, on_submit=lambda *_: pytest.fail("second submit"), on_recognition=lambda: None,
        on_return=lambda _w: None, active=lambda: True)
    start = next(b for b in buttons(children) if b.text == "只练这一拍")
    start.on_press(start)
    assert ("label", "て（　）み", {"size": 22, "text_role": "study"}) in drawn(children)
    assert not any(row[1] in ("てかみ", "てがみ") for row in drawn(children))
    options = {b.text: b for b in buttons(children)}
    assert set(options) == {"が", "か", "返回答题结果"}
    options[picked].on_press(options[picked])
    after = drawn(children)
    assert ("label", message, {"size": 15}) in after
    assert ("label", "てがみ", {"size": 22, "text_role": "study"}) in after
    assert any(b.text == "按拍回想整个词" for b in buttons(children)) == (picked != "が")
    for button in (start, options["か"], options["が"]):
        button.on_press(button)
    assert drawn(children) == after


def test_specific_correction_takes_precedence_over_generic_practice_advice(fake_ui):
    hint = "对照示范核对这个词在本题里的读音。"
    correction = "浊音·半浊音：「か」应为「が」"
    _, on_action = recorder()
    for block, note in ((View(text=correction), None), (None, correction)):
        page = page_model(practice_hint=hint, known_wrong=note)
        children = answer_pages.feedback_page(page, answer=View(text="手紙"), speaker=None,
                                              near_miss=block, notes=[], on_action=on_action)
        assert ("label", hint, {"size": 13, "color": MUTED}) not in drawn(children)
        assert (block if block is not None else ("label", correction, {})) in drawn(children)


def test_a_reduced_probe_result_draws_verdict_answer_note_and_ratings(fake_ui):
    pressed, on_action = recorder()
    children = answer_pages.feedback_page(
        page_model(reduced=True, answer_text="正在读书", reduced_note=display.PROBE_REDUCED_NOTE,
                   explanation="隐藏说明", option_notes="隐藏选项", practice_hint="隐藏补练建议"),
        answer=None, speaker=None, near_miss=None, notes=[View(text="隐藏笔记")],
        on_action=on_action)
    assert drawn(children) == [
        ("verdict", "判定", {"result": RESULT, "structure_error": None}),
        ("label", "正在读书", {"size": 22, "bold": True, "text_role": "ui"}),
        ("label", display.PROBE_REDUCED_NOTE, {"size": 13, "color": MUTED}),
        *RATING_ROWS]
    for control in buttons(children):
        control.on_press(control)
    assert pressed == [(button.action, control) for button, control in zip(RATINGS, buttons(children))]


def test_an_answer_without_a_speaker_stands_alone(fake_ui):
    answer = View(text="正在读书")
    children = answer_pages.feedback_page(page_model(), answer=answer, speaker=None, notes=[],
                                          on_action=lambda action, widget: None)
    assert drawn(children)[:2] == [("verdict", "判定", {"result": RESULT, "structure_error": None}), answer]
    assert children[1] is answer


def test_every_optional_line_in_its_place_and_save_alone_without_ratings(fake_ui):
    answer, notes = View(text="答案"), [View(text="我的笔记"), View(text="笔记内容")]
    result = {"correct": None, "outcome": "unresolved"}
    pressed, on_action = recorder()
    page = page_model(result=result, structure_error="sentence_end", asked="今、本を読んでいます。",
                      asked_role="study", needs_teaching="先补学这项内容，再安排独立练习。", entered_shown="已经结束",
                      diagnosis="音高核位置不对", known_wrong="这是常见误选。", explanation="合成结果说明",
                      option_notes="「已经结束」（所选）：对应完成态。", unresolved="本次不调整复习。",
                      ratings=None, save=SAVE)
    children = answer_pages.feedback_page(page, answer=answer, speaker=None, notes=notes, on_action=on_action)
    assert drawn(children) == [
        ("verdict", "判定", {"result": result, "structure_error": "sentence_end"}),
        answer,
        ("label", "今、本を読んでいます。", {"size": 15, "color": MUTED, "text_role": "study"}),
        ("label", "先补学这项内容，再安排独立练习。", {"size": 14, "color": MUTED}),
        ("row", "", {}), ("label", "我的回答：", {"size": 12, "color": MUTED, "width": 84.0}),
        ("label", "已经结束", {"size": 12, "color": MUTED, "flex": 1, "text_role": "ui"}),
        ("label", "音高核位置不对", {"size": 13, "color": MUTED}),
        ("label", "这是常见误选。", {}),
        ("label", "合成结果说明", {}),
        ("label", "「已经结束」（所选）：对应完成态。", {"size": 14, "color": MUTED}),
        *notes,
        *HELP_ROW,
        ("label", "本次不调整复习。", {"size": 13, "color": MUTED}),
        ("button", "保存并继续", {"primary": True})]
    last = buttons(children)[-1]
    last.on_press(last)
    assert pressed == [(SAVE.action, last)]


def test_near_miss_replaces_entered_answer_row_and_precedes_explanation(fake_ui):
    answer, near = View(text="答案"), View(text="近误对比")
    page = page_model(entered_shown="てかみ", known_wrong="常见误写", explanation="合成结果说明",
                      ratings=None, save=SAVE)
    children = answer_pages.feedback_page(page, answer=answer, speaker=None, near_miss=near, notes=[],
                                          on_action=lambda action, widget: None)
    assert drawn(children) == [
        ("verdict", "判定", {"result": RESULT, "structure_error": None}),
        answer,
        ("label", "常见误写", {}),
        near,
        ("label", "合成结果说明", {}),
        *HELP_ROW,
        ("button", "保存并继续", {"primary": True})]


@pytest.mark.parametrize("pinned", [True, False])
def test_android_feedback_keeps_the_advance_action_separate_and_restores_it_after_recall(fake_ui, monkeypatch, pinned):
    from kanamemory import text_layout
    from support.fake_ui import descendants, text_of

    monkeypatch.setattr(component_ui, "current_platform", "android")
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: pinned)
    pressed, action = recorder()
    response = {"outcome": "incorrect", "correct": False}
    explanation = "私は学生です。" * 12
    spans = ({"start": 2, "end": 4, "quote": "学生"},)
    model = page_model(result=response, explanation=explanation, explanation_highlights=spans,
                       known_wrong="注意这里的助词。", ratings=None, save=SAVE, option_notes="所选与正解的区别",
                       extra_option_notes="另一项", recall_prompt=("补一处", "私（　）学生です。"))
    children = answer_pages.feedback_page(model, answer=View(text="は"), speaker=View(text="朗读"),
                                          notes=[View(text="笔记")], on_action=action,
                                          replays=(lambda w: None,), entered_speaker=View(text="连听"))
    panel, *gap, dock = children
    if pinned:
        assert not gap and panel.style == ("col", {"flex": 1, "_pack": text_layout.AnswerColumnPack})
    else:
        assert gap[0].style == ("col", {"flex": 1})
    assert dock._answer_dock is pinned

    def find(caption):
        return next(b for b in buttons(children) if b.text == caption)

    def press(caption):
        trigger = find(caption)
        trigger.on_press(trigger)

    advance = find("保存并继续")
    original = list(dock.children)
    if pinned:
        assert dock._answer_anchor is advance and original[0] is advance
        assert [w.text for w in original[-1].children] == ["问 AI", "详细", "朗读"]
    else:
        assert original == [advance]
    recall = find("遮住答案再想一次")
    top = list(panel.children[:panel.children.index(recall)])
    assert "注意这里的助词。" in text_of(View(*top))
    assert "详细" not in text_of(View(*top)) and "遮住答案再想一次" not in text_of(View(*top))
    assert all((t in text_of(View(*top))) == pinned for t in ("笔记", "听第 1 段", "连听"))
    assert explanation not in text_of(panel)
    press("展开讲解")
    assert "所选与正解的区别" in text_of(panel)
    assert next(w for w in descendants(panel) if w.text == explanation)._example_highlights == spans
    press("遮住答案再想一次")
    assert not dock.children
    assert explanation not in text_of(panel) and "保存并继续" not in text_of(View(*children))
    press("核对并返回结果")
    assert explanation in text_of(panel) and dock.children == original
    assert panel.children[:len(top)] == top and find("保存并继续") is advance
    press("收起讲解")
    assert explanation not in text_of(panel) and not pressed
    press("保存并继续")
    assert pressed == [(SAVE.action, advance)]


@pytest.mark.parametrize("narrow", [True, False])
def test_android_recall_above_ratings_and_tools_below_survive_cover(fake_ui, monkeypatch, narrow):
    from kanamemory import text_layout
    from support.fake_ui import text_of

    monkeypatch.setattr(component_ui, "current_platform", "android")
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: True)
    monkeypatch.setattr(component_ui, "narrow_controls", lambda: narrow)
    pressed, action = recorder()
    check = display.LocalChoice("选本课词义", "先生がくる。", "来", ("来", "去"), "くる · 来")
    model = page_model(question=dict(QUESTION, kind="vocab_meaning", family="word", answer="来"),
                       meaning_recheck=check, explanation="选项讲解" * 20, extra_option_notes="甲\n乙")
    play = []
    speaker = View(text="朗读", on_press=play.append)
    panel, dock = answer_pages.feedback_page(model, answer=View(text="来"), speaker=speaker,
                                            notes=[], on_action=action, listen_recall=lambda visible: None)
    original = list(dock.children)
    first, second, tools = original
    assert second is dock._answer_anchor
    assert [b.text for b in first.children + second.children] == ["很轻松", "记住了", "再学一次", "有些困难"]
    assert [b.text for b in tools.children] == ["问 AI", "详细", "朗读"]
    assert "朗读" not in text_of(panel)
    recall = panel.children[-1]
    assert [b.text for b in recall.children] == ["再想词义", "听音回想"]
    toggles = buttons(panel.children[:-1])
    assert [b.text for b in toggles] == ["展开讲解", "其他选项说明（2 项） ▸"]
    if not narrow:
        assert panel.children[-2].children[0].children == toggles
    for toggle in toggles:
        toggle.on_press(toggle)
    assert model.explanation in text_of(panel) and model.extra_option_notes in text_of(panel)
    recall.children[1].on_press(recall.children[1])
    assert not dock.children and "问 AI" not in text_of(panel)
    assert any(getattr(w, "_answer_tail", False) for w in panel.children)
    back = next(b for b in buttons([panel]) if b.text == "返回结果")
    back.on_press(back)
    assert dock.children == original and model.explanation in text_of(panel)
    for button in tools.children:
        button.on_press(button)
    assert pressed == [(TUTOR.action, tools.children[0]), (DETAIL.action, tools.children[1])]
    assert play == [speaker]


def test_android_short_choice_feedback_and_ungraded_explanation_are_visible_before_save(fake_ui, monkeypatch):
    from support.fake_ui import text_of

    monkeypatch.setattr(component_ui, "current_platform", "android")
    for notice in ("", "未能确认写法，本题不计分。"):
        model = page_model(explanation="较长的讲解" * 20, option_notes="两个选项的不同", ratings=None,
                           save=SAVE, unresolved=notice or None)
        children = answer_pages.feedback_page(model, answer=View(text="答案"), speaker=None,
                                              notes=[], on_action=lambda *_: None)
        body = text_of(View(*children[:-1]))
        first, rest = body.split("展开讲解")
        assert (notice or "两个选项的不同") in first
        assert "保存并继续" not in body
        assert [b.text for b in buttons(children[-1:])] == ["保存并继续"]
        assert "较长的讲解" not in first + rest
        if notice:
            assert "两个选项的不同" not in first


@pytest.mark.parametrize("pinned", [True, False])
def test_android_reveal_keeps_primary_notes_and_annotated_example_above_clips(fake_ui, monkeypatch, pinned):
    from support.fake_ui import descendants, text_of

    monkeypatch.setattr(component_ui, "current_platform", "android")
    monkeypatch.setattr(component_ui, "has_answer_dock", lambda: pinned)
    explanation = "今（いま）、本（ほん）を読（よ）んでいます。\n正在读书。\n动作还在进行。"
    spans = (dict(start=0, end=1, quote="今"),)
    model = page_model(result=dict(outcome="revealed", assisted=True, correct=False), entered="",
                       explanation=explanation, explanation_highlights=spans, option_notes="正解说明",
                       extra_option_notes="其他说明", ratings=None, save=SAVE)
    rows = answer_pages.feedback_page(model, answer=View(text="正在读书"), speaker=None, notes=[],
                                      on_action=lambda *_: None, replays=(lambda _: None,) * 2)
    page = View(*rows)
    visible = text_of(page)
    assert visible.index("参考答案") < visible.index("正解说明") < visible.index(explanation) < visible.index("听第 1 段")
    assert "其他说明" not in visible and "我的回答" not in visible and "保存并继续" in visible
    assert next(w for w in descendants(page) if w.text == explanation)._example_highlights == spans
    other = next(b for b in buttons(rows) if b.text.startswith("其他选项说明"))
    other.on_press(other)
    assert "其他说明" in text_of(page) and text_of(page).count(explanation) == 1


def test_android_action_prompt_requires_an_independent_wrong_answer(fake_ui, monkeypatch):
    from support.fake_ui import text_of

    monkeypatch.setattr(component_ui, "current_platform", "android")
    result = dict(correct=False, outcome="incorrect")
    for change in ({}, dict(assisted=True), dict(revealed=True), dict(correct=None, outcome="unresolved")):
        model = page_model(question=dict(QUESTION, audio_text="音"), result={**result, **change},
                           explanation="答案解释" * 20, ratings=None, save=SAVE)
        rows = answer_pages.feedback_page(model, answer=View(text="答案"), speaker=None, notes=[],
                                          on_action=lambda *_: None)
        assert ("回想刚才听到的内容" in text_of(View(*rows))) == (not change)
        assert (model.explanation in text_of(View(*rows))) == bool(change.get("revealed"))


def test_android_ratings_do_not_move_when_changing_supplementary_material(fake_ui, monkeypatch):
    monkeypatch.setattr(component_ui, "current_platform", "android")
    expected = []
    for kind, text, style in [RATING_ROWS[3], RATING_ROWS[5], RATING_ROWS[4], *RATING_ROWS[:3]]:
        if kind == "button":
            rating = next(r.action.rating for r in RATINGS if r.caption == text)
            style = dict(style, background_color=component_ui.RATING_COLORS[rating], color="#FFFFFF", font_weight="bold")
        expected.append((kind, text, style))
    for extra in ({}, dict(reduced=True),
                  dict(explanation="更多" * 50, extra_option_notes="其他选项", reply_example=("问题", "回答"))):
        pressed, action = recorder()
        children = answer_pages.feedback_page(page_model(**extra), answer=View(text="答案"), speaker=None,
                                              notes=[View(text="个人笔记")], on_action=action)
        dock = children[-1]
        assert drawn(dock.children) == expected
        ratings = buttons([dock])
        assert [b.text for b in ratings] == ["很轻松", "记住了", "再学一次", "有些困难"]
        assert {b.text for b in buttons(children[:-1])}.isdisjoint(r.caption for r in RATINGS)
        if "explanation" in extra:
            toggle = next(b for b in buttons(children) if b.text == "展开讲解")
            toggle.on_press(toggle)
            assert buttons([dock]) == ratings and drawn(dock.children) == expected
        for button in ratings:
            button.on_press(button)
        assert [(a.rating, b.text) for a, b in pressed] == [
            ("easy", "很轻松"), ("good", "记住了"), ("again", "再学一次"), ("hard", "有些困难")]


def test_android_rating_palette_uses_one_neutral_high_contrast_fill(monkeypatch):
    monkeypatch.setattr(component_ui, "current_platform", "android")
    colors = set()
    for i, key in enumerate(("again", "hard", "good", "easy"), 1):
        style = component_ui.rating_style(key)
        assert component_ui.rating_style(i) == style
        color = style["background_color"]
        colors.add(color)
        assert style["color"] == "#FFFFFF"
        rgb = [int(color[j:j+2], 16) / 255 for j in (1, 3, 5)]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
        luminance = sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
        assert 1.05 / (.05 + luminance) >= 4.5
    assert colors == {component_ui.INK}


def test_android_save_stays_on_last_row_even_when_pause_is_available(fake_ui, monkeypatch):
    monkeypatch.setattr(component_ui, "current_platform", "android")
    pause = AnswerButton("暂缓重试", AnswerAction(Kind.RATE, rating="again", question_id="q-1", pause_retry=True))
    pressed, action = recorder()
    page = page_model(ratings=None, save=SAVE, pause_retry=pause)
    dock = answer_pages.feedback_page(page, answer=View(text="答案"), speaker=None,
                                      notes=[], on_action=action)[-1]
    secondary, advance = dock.children
    assert (secondary.text, advance.text) == (pause.caption, SAVE.caption)
    advance.on_press(advance)
    secondary.on_press(secondary)
    assert pressed == [(SAVE.action, advance), (pause.action, secondary)]


def test_an_empty_asked_line_is_not_drawn(fake_ui):
    children = answer_pages.feedback_page(page_model(asked="", asked_role=None), answer=View(text="答案"),
                                          speaker=None, notes=[], on_action=lambda action, widget: None)
    assert [entry for entry in drawn(children) if isinstance(entry, tuple) and entry[0] == "label"] == []


# --- the detail page -----------------------------------------------------------------------------------------

def test_the_detail_page(fake_ui):
    rows = [View(text="错误详情"), View(text="讲解")]
    pressed, on_action = recorder()
    children = answer_pages.feedback_detail_page(detail_model({"title": "学校", "family": "word"}), rows=rows,
                                                 on_action=on_action)
    assert drawn(children) == [("label", "学校", {"size": 22, "text_role": "study"}), *rows,
                               ("button", "返回结果", {"primary": True})]
    children[-1].on_press(children[-1])
    assert pressed == [(AnswerAction(Kind.BACK), children[-1])]


def test_the_page_functions_take_only_a_model_handed_in_controls_and_one_callback():
    tree = ast.parse(Path(answer_pages.__file__).read_text("utf-8"))
    signatures = {node.name: ast.unparse(node.args) for node in tree.body
                  if isinstance(node, ast.FunctionDef) and not node.name.startswith("_")}
    assert signatures == {
        "reading_instead_page": "check, *, active, on_record, on_continue",
        "feedback_page": ("model: FeedbackModel, *, answer, speaker, notes: Sequence, on_action: OnAction, "
                          "near_miss=None, entered_speaker=None, replays=(), chunks=None, listen_recall=None, "
                          "on_cover=None, on_recheck=None, sentence=None"),
        "feedback_detail_page": "model: DetailModel, *, rows: Sequence, on_action: OnAction",
        "reading_recheck_page": "check, *, compose, on_submit, on_recognition, on_return, active, "
                                "system_japanese=False, on_play=None, on_compare=None, on_hide_audio=None, on_draft=None"}


# --- the contract and the imports ----------------------------------------------------------------------

UI_DIR = Path(answer_pages.__file__).parent
PACKAGE_DIR = UI_DIR.parent


def _imports(path, package):
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package.split(".")[:len(package.split(".")) - node.level + 1] if node.level else []
            names.add(".".join([*base, node.module] if node.module else base))
    return names


def test_the_answer_page_module_holds_no_app_store_or_service():
    assert_page_module_holds_no_app_store_or_service(UI_DIR / "answer_pages.py")


def test_asked_and_explanation_highlights_apply_without_mutating_text(fake_ui):
    asked_span = ({"start": 2, "end": 4, "quote": "学生"},)
    exp_span = ({"start": 4, "end": 6, "quote": "です"},)
    children_asked = answer_pages.feedback_page(
        page_model(asked="私は学生です。", asked_role="study", asked_highlights=asked_span),
        answer=View(text="学生"), speaker=None, notes=[], on_action=lambda action, widget: None)
    asked_widget = next(w for w in children_asked if getattr(w, "text", None) == "私は学生です。")
    assert asked_widget._example_highlights == asked_span

    children_exp = answer_pages.feedback_page(
        page_model(explanation="私は学生です。\n我是学生。", explanation_highlights=exp_span),
        answer=View(text="礼貌肯定"), speaker=None, notes=[], on_action=lambda action, widget: None)
    exp_widget = next(w for w in children_exp if getattr(w, "text", None) == "私は学生です。\n我是学生。")
    assert exp_widget._example_highlights == exp_span


def test_the_pure_modules_and_the_page_module_import_exactly_their_registered_modules():
    assert _imports(PACKAGE_DIR / "answer_model.py", "kanamemory.course_line") == {"__future__", "dataclasses", "enum"}
    assert _imports(PACKAGE_DIR / "answer_display.py", "kanamemory.course_line") == {
        "__future__", "dataclasses", "kanamemory.course_line.answer_model"}
    assert _imports(UI_DIR / "answer_pages.py", "kanamemory.course_line.ui") == {
        "__future__", "collections.abc", "kanamemory.ui_components", "kanamemory.answer_feedback",
        "kanamemory.answer_result_ui", "kanamemory.example_highlight", "kanamemory.course_line.answer_display",
        "kanamemory.course_line.answer_model"}
