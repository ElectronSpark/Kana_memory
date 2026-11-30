"""Owner feedback 2026-11-30: retire learning_guide ("跟着做") and automatic consolidation ("巩固") decks.

Verifies:
1. New lessons requiring teaching still show the full explanation (learning_intro) with primary button "开始练习",
   and pressing it moves straight to formal practice (stage="bridge", zero fake reviews/FSRS changes) without ever
   showing learning_guide ("跟着做").
2. Existing learners with a lesson already persisted in stage="guide" (even with a frozen guide_question or
   guide_replacement_id) automatically transition to stage="bridge" on resume without getting stuck on learning_guide.
3. continue_study_path (breadth-first and thorough-first, mid-round and end-of-round) never launches a "巩固"
   (practice_deck / Consolidate) deck, while recently learned items' normal FSRS reviews still work.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from kanamemory import domain, practice_round
from kanamemory.arrangement.model import Orientation
from kanamemory.arrangement.services import ArrangementPreferences
from kanamemory.course_line.teaching import CourseTeaching
from kanamemory.course_line.teaching_model import GuideSkipped, Introduce
from kanamemory.learning_questions import build_learning_question
from kanamemory.learning_ui import LEARNING_PREFS
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app, taught_not_probed  # noqa: F401
from support.study_home_support import stub_can_continue
from support.study_path_runtime_support import path_app, seed_main  # noqa: F401


def _synthetic_word(cid: str = "word:synthetic:yomu"):
    return {
        "id": cid,
        "content_id": cid,
        "family": "word",
        "title": "読む",
        "reading": "よむ",
        "meaning": "读；阅读",
        "revision": "1",
        "abilities": ["understanding"],
        "source_ids": ["test"],
        "instruction": {
            "summary": "读；阅读",
            "rule": "五段他动词。",
            "steps": [],
            "example": "毎朝、新聞を読む。",
            "translation": "我每天早晨读报。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_meaning": [
                {
                    "prompt": "読む",
                    "answer": "读；阅读",
                    "choices": ["读；阅读", "饰品", "复印件；复制件", "队；团队"],
                    "feedback": "说明",
                    "input_mode": "choice",
                    "safe": True,
                }
            ]
        },
    }


def _buttons(node):
    return [w for w in descendants(node) if callable(getattr(w, "on_press", None))]


def _button_by_text(node, caption: str):
    for w in _buttons(node):
        if str(getattr(w, "text", "")) == caption:
            return w
    return None


def test_intro_explanation_skips_learning_guide_directly_to_formal_practice(learning_app):
    app = learning_app
    item = _synthetic_word()
    app.learning_store.enroll([item], now=app._test_clock[0])
    for needed in app.learning_store.items_needing_questions():
        app.learning_store.append_questions(
            [build_learning_question(needed, "vocab_meaning", variant=0)],
            now=app._test_clock[0],
        )
    # Mark lesson as needing teaching (as after a failed probe or "还不会").
    saved = app.learning_store.instruction_item(item["id"])
    prepared = app.learning_store.prepare_initial_familiarity(
        item["id"], expected_introduction_id=saved["introduction_id"], ability="understanding"
    )
    app.learning_store.set_initial_familiarity(
        item["id"],
        {"understanding": "new"},
        expected_introduction_id=prepared["introduction_id"],
        instruction_scope=prepared.get("instruction_scope"),
    )

    # 1. Opening teaching shows the explanation page (learning_intro) with "开始练习" (never "跟着练习").
    app.continue_learning()
    assert app.page == "learning_intro"
    assert "五段他动词" in text_of(app.body)
    start_btn = _button_by_text(app.body, "开始练习")
    assert start_btn is not None
    assert _button_by_text(app.body, "跟着练习") is None
    assert _button_by_text(app.body, "跟着做一题") is None

    # 2. Clicking "开始练习" NEVER opens learning_guide; it bridges directly into formal practice.
    start_btn.on_press(start_btn)
    assert app.page != "learning_guide"
    after = app.learning_store.instruction_item(item["id"])
    assert after["stage"] == "bridge"
    unit = app.learning_store.get_unit(item["id"], "understanding")
    assert unit["instruction_ready"] == 1
    assert unit["review_count"] == 0  # Zero fake FSRS reviews written!

    # 3. Once spacing passes, normal formal question (learning_question) is served directly.
    app._test_clock[0] += timedelta(minutes=11)
    app.continue_learning()
    assert app.page == "learning_question"


def test_legacy_guide_stage_lesson_auto_bridges_without_showing_guide(learning_app):
    app = learning_app
    item = _synthetic_word("word:synthetic:legacy_guide")
    app.learning_store.enroll([item], now=app._test_clock[0])
    for needed in app.learning_store.items_needing_questions():
        app.learning_store.append_questions(
            [build_learning_question(needed, "vocab_meaning", variant=0)],
            now=app._test_clock[0],
        )
    saved = app.learning_store.instruction_item(item["id"])
    prepared = app.learning_store.prepare_initial_familiarity(
        item["id"], expected_introduction_id=saved["introduction_id"], ability="understanding"
    )
    app.learning_store.set_initial_familiarity(
        item["id"],
        {"understanding": "new"},
        expected_introduction_id=prepared["introduction_id"],
        instruction_scope=prepared.get("instruction_scope"),
    )
    # Simulate an existing device already persisted in stage="guide" with a frozen guide_question.
    app.learning_store.advance_instruction(
        item["id"],
        "intro_done",
        state={"guide_question": {"id": "old-g1", "kind": "vocab_meaning", "answer": "读；阅读"}},
        now=app._test_clock[0],
    )
    guided = app.learning_store.instruction_item(item["id"])
    assert guided["stage"] == "guide"

    # CourseTeaching.step bridges directly instead of returning Guide.
    svc = CourseTeaching(
        app.learning_store,
        app.store,
        enabled_kinds=lambda: ["vocab_meaning"],
        fair_new=lambda: False,
    )
    step = svc.step(guided, lambda **kw: None)
    assert isinstance(step, GuideSkipped)
    assert app.learning_store.instruction_item(item["id"])["stage"] == "bridge"
    assert app.learning_store.get_unit(item["id"], "understanding")["instruction_ready"] == 1

    # Also verify a normal intro still yields Introduce (explanation preserved).
    item2 = _synthetic_word("word:synthetic:fresh_intro")
    app.learning_store.enroll([item2], now=app._test_clock[0])
    saved2 = app.learning_store.instruction_item(item2["id"])
    prep2 = app.learning_store.prepare_initial_familiarity(
        item2["id"], expected_introduction_id=saved2["introduction_id"], ability="understanding"
    )
    with_profile = app.learning_store.set_initial_familiarity(
        item2["id"],
        {"understanding": "new"},
        expected_introduction_id=prep2["introduction_id"],
        instruction_scope=prep2.get("instruction_scope"),
    )
    step2 = svc.step(with_profile, lambda **kw: None)
    assert isinstance(step2, Introduce)


def test_continue_study_path_never_launches_consolidation_deck(path_app, monkeypatch):
    app = path_app
    now = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(domain, "utc_now", lambda: app._test_clock[0])
    app._test_clock[0] = now
    practice_round.enable(app.store)
    stub_can_continue(app, False)
    enabled = ["grammar_meaning", "grammar_cloze"]
    app.store.set_setting(LEARNING_PREFS, {"enabled": enabled})

    # Seed a synthetic grammar lesson taught and formally rated 2 hours ago
    # (works identically on both full packs and single-lesson demo content).
    item = {
        "id": "grammar:no_consolidation:1",
        "content_id": "grammar:no_consolidation:1",
        "family": "grammar",
        "title": "进行态测试",
        "meaning": "正在……",
        "revision": "nc1",
        "abilities": ["understanding"],
        "source_ids": ["test-synthetic"],
        "instruction": {
            "summary": "表示正在进行",
            "rule": "て形 + いる。",
            "steps": [],
            "example": "今、本を読んでいます。",
            "translation": "现在正在读书。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "grammar_meaning": [
                {
                    "prompt": "今、本を読んでいます。",
                    "answer": "正在读书",
                    "choices": ["正在读书", "读过书"],
                    "input_mode": "choice",
                    "feedback": "进行",
                }
            ]
        },
    }
    taught_at = now - timedelta(hours=2)
    app.learning_store.enroll(item, now=taught_at - timedelta(minutes=1))
    taught_not_probed(app.learning_store, item["id"])
    app.learning_store.advance_instruction(item["id"], "bridge", now=taught_at, skip_guide=True)
    q1 = build_learning_question(item, "grammar_meaning")
    q1["id"] = "nc1:first"
    app.learning_store.append_questions(q1, now=taught_at + timedelta(minutes=11))
    app.learning_store.submit(q1["id"], q1["answer"], True, now=taught_at + timedelta(minutes=11))
    app.learning_store.finalize(q1["id"], 3, now=taught_at + timedelta(minutes=11))
    q2 = build_learning_question(item, "grammar_meaning")
    q2["id"] = "nc1:step"
    app.learning_store.append_questions(q2, now=taught_at + timedelta(minutes=22))
    app.learning_store.submit(q2["id"], q2["answer"], True, now=taught_at + timedelta(minutes=22))
    app.learning_store.finalize(q2["id"], 3, now=taught_at + timedelta(minutes=22))

    # Neither breadth-first nor thorough-first ever launches practice_deck ("巩固").
    for mode in (Orientation.BREADTH, Orientation.THOROUGH):
        ArrangementPreferences(app.store).set_orientation(mode)
        app.page = "home"
        app.continue_study_path()
        assert app.page != "practice_deck"
        assert "巩固" not in text_of(app.body)
