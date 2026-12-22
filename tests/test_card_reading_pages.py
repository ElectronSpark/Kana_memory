"""Teaching-card quotation readings on the course pages follow the 日文假名注音 switch (design 02, teaching cards),
and a bracket that only repeats the kana before it is not drawn on a card or a result page's explanation.

Made-up content only: the card readings side file is the test's own, and the course word lookup and the
learner's known lessons are replaced at their source modules.
"""
import json
from datetime import timedelta

import pytest

from kanamemory import card_quote_readings as cards
from kanamemory import content_caches, content_pack, course_planning, question_readings, semantic_errors
from kanamemory import ui_components as component_ui
from kanamemory.answer_policy import source
from kanamemory.learning_questions import build_learning_question
from kanamemory.question_support import PROMPT_DISPLAY_SETTING
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import LEARNING_PREFS, NOW, learning_app  # noqa: F401

ITEM = {"id": "word:test:card-page", "revision": "synthetic-v1", "family": "word", "domain": "vocabulary",
        "title": "森生", "reading": "もりせい", "meaning": "（造的词）", "abilities": ["use"], "depends_on": [],
        "instruction": {"summary": "「学校へ行く」表示去学校。", "rule": "合成说明。", "example": "森生に行きます。"}}
SPANS = {"学校へ行く": [[0, 2, "がっこう", "course", ["学校", "がっこう"]], [3, 4, "い", "course", ["行く", "いく"]]]}
BOTH = "「学校（がっこう）へ行（い）く」表示去学校。"
UNLEARNED_ONLY = "「学校へ行（い）く」表示去学校。"


@pytest.fixture
def card_app(learning_app, tmp_path, monkeypatch):  # noqa: F811
    path = tmp_path / cards.FILE
    path.write_text(json.dumps({"format": cards.FORMAT, "version": cards.VERSION,
                                "items": {ITEM["id"]: {"focus": SPANS}}}, ensure_ascii=False), "utf-8")
    real = content_pack.side_file_path
    monkeypatch.setattr(content_pack, "side_file_path", lambda name: path if name == cards.FILE else real(name))
    # 学校 is a course word the learner knows; 行く is one the learner has not learned yet.
    monkeypatch.setattr(question_readings, "course_words", lambda: {
        ("学校", "がっこう"): frozenset({"word:test:gakkou"}), ("行く", "いく"): frozenset({"word:test:iku"})})
    monkeypatch.setattr(course_planning, "known_ids", lambda queries: frozenset({"word:test:gakkou"}))
    cards._items.cache_clear()
    yield learning_app
    cards._items.cache_clear()


def _switch(app, on):
    app.store.set_setting(PROMPT_DISPLAY_SETTING, {"furigana": on, "number": True})


def _texts(app):
    return [str(node.text) for node in descendants(app.body) if isinstance(getattr(node, "text", None), str)]


@pytest.mark.parametrize("on", [False, True])
def test_the_first_teaching_page_follows_the_switch(card_app, on):
    app = card_app
    _switch(app, on)
    app.show_learning_instruction(dict(ITEM))
    assert app.page == "learning_intro"
    assert (BOTH if on else UNLEARNED_ONLY) in _texts(app)


def test_native_intro_recall_hides_all_clues_until_requested_and_never_rates(card_app, monkeypatch):
    app = card_app
    monkeypatch.setattr(component_ui, "current_platform", "android")
    monkeypatch.setattr(component_ui, "speaker_button",
                        lambda handler, description="播放读音": component_ui.button(description, handler))
    speech = []
    app.speak_text = speech.append
    app.show_learning_instruction(dict(ITEM, reading="きょうしつ"))

    def control(text):
        return next(v for v in descendants(app.body) if v.text == text)

    def press(text):
        button = control(text)
        button.on_press(button)
        return button

    begin = control("开始练习")
    press("遮住读音试试")
    begin.on_press(begin)
    assert "森生" in _texts(app) and "きょ" not in text_of(app.body) and "学校" not in text_of(app.body)
    old = press("提示第一拍")
    assert "きょ・＿・＿・＿" in _texts(app)
    press("提示下一拍")
    old.on_press(old)
    assert "きょ・う・＿・＿" in _texts(app)
    press("核对完整读音")
    assert "きょうしつ" in _texts(app)
    audio = press("听完整读音")
    press("再遮一次")
    audio.on_press(audio)
    assert speech == ["きょうしつ"] and "きょうしつ" not in text_of(app.body)
    press("回到词卡")
    assert control("开始练习") is begin and "学校" in text_of(app.body)
    assert not app.learning_store.history()

    for reading, beats in (("パン", "パ・ン"), ("ぱん", "ぱ・ん")):
        app.show_learning_instruction(dict(ITEM, title="パン", reading=reading, meaning="面包"))
        press("遮住读音试试")
        assert "面包" in _texts(app) and "パン" not in text_of(app.body) and reading not in text_of(app.body)
        press("核对完整读音")
        shown = _texts(app)
        assert shown.count(reading) == shown.count("パン") == 1 and beats in shown
        previous = press("听完整读音")
        assert speech[-1] == reading
    for changes in (dict(personal_reading={"pending": True}), dict(reading="もり／せい"),
                    dict(title="パン", reading="パン", meaning="パン")):
        app.show_learning_instruction(dict(ITEM, **changes))
        assert "遮住读音试试" not in _texts(app)
    previous.on_press(previous)
    assert speech == ["きょうしつ", "パン", "ぱん"] and not app.learning_store.history()


@pytest.mark.parametrize("on", [False, True])
def test_the_lesson_detail_page_follows_the_switch(card_app, on):
    app = card_app
    _switch(app, on)
    app.show_learning_detail(dict(ITEM))
    assert app.page == "learning_detail"
    assert (BOTH if on else UNLEARNED_ONLY) in _texts(app)


@pytest.mark.parametrize("on", [False, True])
def test_a_detail_page_with_a_verdict_shows_every_reading(card_app, monkeypatch, on):
    app = card_app
    _switch(app, on)
    monkeypatch.setattr(semantic_errors, "feedback_nodes", lambda u, question, result: [u.label("答错了")])
    app.show_learning_detail(dict(ITEM), answer_context=({"target_id": ITEM["id"]}, {"correct": False}))
    texts = _texts(app)
    assert "答错了" in texts and BOTH in texts


# ---------------------------------------------------------------- a result page's explanation line (drop_kana_echo)

RECALL = {"prompt": "（造的词）", "task": "写出本课学的单词。", "answer": "森生",
          "accepted_answers": ["森生", "もりせい"], "input_mode": "text", "strict": False,
          "feedback": "ああ（ああ）：那样\n森生（もりせい）"}


def test_a_result_page_explanation_line_drops_a_bracket_that_repeats_its_kana(learning_app, monkeypatch):  # noqa: F811
    app = learning_app
    item = {**ITEM, "question_templates": {"vocab_recall": [RECALL]}}
    monkeypatch.setattr(source, "question_row", lambda question: None)
    content_caches.clear_all()
    try:
        app.store.set_setting(LEARNING_PREFS, {"enabled": ["vocab_recall"]})
        app.learning_store.enroll(item, now=NOW - timedelta(minutes=2))
        app.learning_store.advance_instruction(item["id"], "intro_done", now=NOW - timedelta(minutes=2))
        app.learning_store.advance_instruction(item["id"], "guide_correct", now=NOW - timedelta(minutes=2))
        question = build_learning_question(item, "vocab_recall")
        app.learning_store.append_questions(question)
        app.continue_learning()
        assert app.page == "learning_question"
        app.submit_learning_answer("もりせ")
        text = text_of(app.body)
        assert "ああ：那样" in text and "ああ（ああ）" not in text
        stored = app.learning_store.get_question(question["id"])
        assert "ああ（ああ）：那样" in stored["feedback"]  # the stored text never changes
    finally:
        content_caches.clear_all()
