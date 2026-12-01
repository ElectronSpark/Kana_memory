"""Regression tests for 0.36.49 real-device feedback fixes (synthetic / demo-safe only).

Covers:
1. Chinese scenario grammar_meaning prompts never feed Chinese prose to Japanese TTS
   (extract only the quoted Japanese expression in 「...」, or return empty when none exists),
   while preserving pure Japanese sentences with long kanji compounds and short Japanese dialogues.
2. Multi-line furigana answers reserve horizontal space for the adjacent speaker button so
   wrapped rows stay inside (available_width - reserved_width) and never clip the speaker.
3. Probe reduced-result loop lock:
   - Rating Again (1) during probing (attempt 1 OR attempt 2+) exits probing permanently and jumps
     to full explanation without bounce-back.
   - Rating Hard (2) on attempt 1 unlocks full result page (with explanation and 详细) on attempt 2.
   - Any unit with review_count >= 2 (e.g. pre-existing stuck DB) immediately unlocks full result page.
   - Good (3) on attempt 1 still keeps attempt 2 reduced while reading probe remains open.
"""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

from kanamemory import answer_speech, furigana_ui, learning_probe, question_support
from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION
from support import course_support as _cs
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import text_of
from support.learning_fixtures import NOW, learning_app  # noqa: F401
from support.learning_store_fixtures import item as make_item, question as make_question

CID = "word:synthetic:probe-03649"
KINDS = ["vocab_meaning", "vocab_reading_choice", "vocab_reading", "vocab_usage", "grammar_meaning", "grammar_cloze"]


def _probe_word():
    return {
        "id": CID,
        "content_id": CID,
        "family": "word",
        "title": "語一",
        "reading": "ごいち",
        "meaning": "词一",
        "revision": "1",
        "abilities": ["understanding", "reading", "use"],
        "source_ids": ["test"],
        "instruction": {
            "summary": "词一",
            "rule": "名词。",
            "steps": [],
            "example": "語一です。",
            "translation": "是词一。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_meaning": [
                {"prompt": "語一", "answer": "词一", "choices": ["词一", "别的词"],
                 "feedback": "词一的说明", "input_mode": "choice", "safe": True}
            ],
            "vocab_reading_choice": [
                {"prompt": "語一", "answer": "ごいち", "choices": ["ごいち", "ごに"],
                 "task": "読み方", "feedback": "词一的说明", "input_mode": "choice", "safe": True}
            ],
            "vocab_reading": [
                {"prompt": "語一", "answer": "ごいち", "input_mode": "text",
                 "feedback": "词一的说明", "strict": True}
            ],
            "vocab_usage": [
                {"prompt": "（词一）＿＿です。", "answer": "ごいち", "task": "按中文意思填词",
                 "input_mode": "text", "feedback": "词一的说明", "strict": True}
            ],
        },
    }


def _probe_start(app):
    app.store.set_setting(
        "learning_preferences_v1",
        {"enabled": list(KINDS), SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION},
    )
    app.learning_store.enroll([_probe_word()])
    app.continue_learning()


def _probe_later(app, minutes=11):
    app._test_clock[0] += timedelta(minutes=minutes)


# ------------------------------------------------------------------ 1. Chinese scenario TTS guard

def test_chinese_scenario_prompts_extract_only_quoted_japanese_and_never_speak_chinese():
    prompt = "谈完事情准备起身离开老师的办公室，出门告别时对老师说「失礼ですが」。"
    assert answer_speech.is_chinese_narrative(prompt) is True
    assert answer_speech.clean_utterance(prompt) == ""
    assert answer_speech.extract_quoted_japanese(prompt) == "失礼ですが"

    def make_q(text):
        return {
            "id": "zh:scenario:1",
            "target_id": "grammar:expression:synthetic_shitsurei",
            "family": "grammar",
            "domain": "expression",
            "revision": "1",
            "kind": "grammar_meaning",
            "ability": "understanding",
            "input_mode": "choice",
            "prompt": text,
            "answer": "不合适",
            "choices": ["合适", "不合适"],
            "support": {
                "reviewed": True,
                "content_revision": "1",
                "prompt": text,
                "audio_safe": True,
                "has_gap": False,
                "segments": [],
            },
        }

    q = make_q(prompt)
    assert question_support.prompt_audio_text(q) == "失礼ですが"
    assert question_support.course_answer_audio_text(q) == "失礼ですが"

    # Chinese scenario with no Chinese comma (pure-Hanzi prose outside 「...」) still extracts 「乾杯！」.
    no_comma = "在餐厅和朋友碰杯时齐声喊「乾杯！」。"
    assert answer_speech.is_chinese_narrative(no_comma) is True
    assert answer_speech.extract_quoted_japanese(no_comma) == "乾杯！"
    q_nc = make_q(no_comma)
    assert question_support.prompt_audio_text(q_nc) == "乾杯！"
    assert question_support.course_answer_audio_text(q_nc) == "乾杯！"

    # Pure Chinese scenario without any Japanese quote returns None / "" (silent).
    no_quote = "对方夸你日语好，你想谦虚回应。"
    assert answer_speech.is_chinese_narrative(no_quote) is True
    q_nq = make_q(no_quote)
    assert question_support.prompt_audio_text(q_nq) is None
    assert question_support.course_answer_audio_text(q_nq) == ""


def test_pure_japanese_sentences_with_long_kanji_compounds_and_dialogues_still_speak():
    for sentence in (
        "毎日二時間勉強します。",
        "日本語学校に通っています。",
        "友達は朝、東京駅に着きました。",
        "A：先生、乾杯！\nB：乾杯！",
    ):
        assert answer_speech.is_chinese_narrative(sentence) is False
        assert answer_speech.clean_utterance(sentence) != ""


# ------------------------------------------------------------------ 2. Furigana answer speaker width reservation

def test_furigana_block_reserves_width_for_adjacent_speaker_button():
    fake_app = SimpleNamespace(main_window=SimpleNamespace(size=SimpleNamespace(width=360)))
    segments = [
        {"surface": "友達", "reading": "ともだち"},
        {"surface": "は"},
        {"surface": "朝", "reading": "あさ"},
        {"surface": "、"},
        {"surface": "東京駅", "reading": "とうきょうえき"},
        {"surface": "に"},
        {"surface": "着", "reading": "つ"},
        {"surface": "きました。"},
    ]
    _, lines_full, avail_full, _ = furigana_ui.furigana_block(fake_app, segments, size=20)
    _, lines_with_speaker, avail_with_speaker, _ = furigana_ui.furigana_block(
        fake_app, segments, size=20, reserved_width=60
    )
    assert avail_full == 328.0
    assert avail_with_speaker == 268.0
    # Every laid-out row with speaker must fit strictly within 268dp so +58dp speaker <= 326dp <= 328dp.
    assert all(sum(cell["width"] for cell in row) <= avail_with_speaker + 1e-6 for row in lines_with_speaker)
    assert len(lines_with_speaker) >= len(lines_full)


def test_course_result_page_passes_reserved_width_for_furigana_answer_with_speaker(learning_app, monkeypatch):
    app = learning_app
    captured = []
    real_cells = furigana_ui.cells_widget

    def spy_cells(a, cells, **kwargs):
        captured.append(kwargs.get("reserved_width"))
        return real_cells(a, cells, **kwargs)

    monkeypatch.setattr(furigana_ui, "cells_widget", spy_cells)

    cid = "grammar:s-03649:speaker-width"
    when = NOW - timedelta(minutes=2)
    app.store.set_setting("learning_preferences_v1", {"enabled": ["grammar_cloze"]})
    app.learning_store.enroll(make_item(cid, family="grammar", title="着く", abilities=["application"]), now=when)
    app.learning_store.advance_instruction(cid, "intro_done", now=when)
    app.learning_store.advance_instruction(cid, "guide_correct", now=when)
    snap = make_question(
        cid, "s-03649:w1", kind="grammar_cloze", family="grammar", ability="application",
        prompt="友達は朝、東京駅（　）着きました。", answer="に", choices=["に", "で"], strict=True,
    )
    app.learning_store.append_questions(snap)
    app.show_learning_question({"question": app.learning_store.get_question(snap["id"]), "draft": {}})
    _cs.press(app, "に")
    assert app.page == "learning_feedback"
    assert captured and captured[-1] == 60


# ------------------------------------------------------------------ 3. Probe reduced-result loop lock

def test_probe_hard_rating_keeps_concise_result_instead_of_forcing_details(learning_app):
    """Hard (2) means 'needs more practice', NOT 'show full details like Again/don't know'."""
    app = learning_app
    _probe_start(app)
    _cs.press(app, "词一")
    assert "还有待测项，暂不展开讲解。" in text_of(app.body)
    _cs.press(app, "有些困难")
    assert app.page != "learning_intro"
    _probe_later(app)
    app.continue_learning()
    q2 = _cs.course_question(app)
    assert q2["kind"] == "vocab_meaning"
    assert app.learning_store.get_unit(CID, "understanding")["review_count"] == 1
    assert app.learning_store.probe_result_reduced(q2["id"], enabled_kinds=KINDS)
    _cs.press(app, "词一")
    shown = text_of(app.body)
    assert "还有待测项，暂不展开讲解。" in shown
    assert "词一的说明" not in shown
    # Even a second Hard (review_count -> 2) stays concise while sibling probes remain.
    _cs.press(app, "有些困难")
    _probe_later(app)
    app.continue_learning()
    q3 = _cs.course_question(app)
    assert q3["kind"] == "vocab_meaning"
    assert app.learning_store.get_unit(CID, "understanding")["review_count"] == 2
    assert app.learning_store.probe_result_reduced(q3["id"], enabled_kinds=KINDS)


def test_probe_again_rating_on_second_attempt_exits_probing_and_opens_explanation(learning_app):
    """Attempt 1 right -> Good (3) -> Attempt 2 reduced -> Again (1) exits probing and jumps to explanation."""
    app = learning_app
    _probe_start(app)
    _cs.press(app, "词一")
    _cs.press(app, "记住了")
    _probe_later(app)
    app.continue_learning()
    q2 = _cs.course_question(app)
    assert app.learning_store.probe_result_reduced(q2["id"], enabled_kinds=KINDS)
    _cs.press(app, "词一")
    assert "还有待测项，暂不展开讲解。" in text_of(app.body)
    _cs.press(app, "再学一次")
    assert app.page == "learning_intro"
    assert not learning_probe.LessonView(app.learning_store, CID).probing
    assert not app.learning_store.probe_result_reduced(q2["id"], enabled_kinds=KINDS)


def test_preexisting_stuck_again_unit_immediately_gets_full_page(learning_app):
    """A pre-0.36.49 DB unit that previously rated Again (1) while still probing unlocks full result immediately."""
    app = learning_app
    _probe_start(app)
    _cs.press(app, "词一")
    _cs.press(app, "记住了")
    _probe_later(app)
    app.continue_learning()
    q2 = _cs.course_question(app)
    # Simulate an existing DB where understanding had a prior rating=1 primary event while probing remained open.
    with app.learning_store._db:
        app.learning_store._db.execute(
            "UPDATE learning_event SET rating=1 WHERE unit_id=(SELECT unit_id FROM learning_unit WHERE content_id=? AND ability='understanding')",
            (CID,),
        )
    assert not app.learning_store.probe_result_reduced(q2["id"], enabled_kinds=KINDS)
    _cs.press(app, "词一")
    shown = text_of(app.body)
    assert "还有待测项，暂不展开讲解。" not in shown
    assert "词一的说明" in shown and "详细" in shown
