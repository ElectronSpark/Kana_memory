"""Regression tests for home-consistent remaining progress in the practice header subtitle."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kanamemory import course_answer_runtime
from kanamemory.app import KanaMemory
from kanamemory.home_counts import HomeCounts, practice_progress_text
from kanamemory.home_runtime import home_inputs, home_service, practice_progress_subtitle
from kanamemory.learning_questions import PREFERENCE_VERSION, SOUND_PREFERENCE_VERSION
from kanamemory.navigation import PageState
from kanamemory.page_restore import restore_header
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.detail_header_support import chrome  # noqa: F401
from support.fake_ui import View
from support.learning_fixtures import learning_app  # noqa: F401


def _synthetic_word(cid: str, title: str, reading: str):
    return {
        "id": cid,
        "content_id": cid,
        "family": "word",
        "title": title,
        "reading": reading,
        "meaning": f"{title}的意思",
        "revision": "1",
        "abilities": ["reading"],
        "source_ids": ["test"],
        "instruction": {
            "summary": f"{title}的意思",
            "rule": "基础词汇。",
            "steps": [],
            "example": f"{title}です。",
            "translation": f"这是{title}。",
            "prerequisite": "",
            "contrast": "",
        },
        "question_templates": {
            "vocab_reading": [
                {
                    "prompt": title,
                    "answer": reading,
                    "task": "用平假名写出这个词的读法。",
                    "input_mode": "text",
                    "feedback": f"{title}读作{reading}。",
                    "strict": True,
                }
            ]
        },
    }


@pytest.mark.parametrize(
    "summary,expected",
    [
        (HomeCounts(ready_total=24, instruction=3, waiting=10), "可答剩 24 题 · 可初学 3 项"),
        (HomeCounts(ready_total=7, instruction=0, waiting=5), "可答剩 7 题"),
        (HomeCounts(ready_total=0, instruction=4, waiting=5), "可初学 4 项"),
        (HomeCounts(ready_total=0, instruction=0, waiting=12), "待到期 12 题"),
        (HomeCounts(ready_total=0, instruction=0, waiting=0), ""),
    ],
)
def test_practice_progress_text_formats_home_consistent_remaining_counts(summary, expected):
    assert practice_progress_text(summary) == expected


def test_compact_header_shows_explicit_progress_subtitle_and_restores_on_back(chrome):
    # Compact pages without an explicit subtitle stay single-line (existing contract).
    chrome.screen("learning_question", "接续与填空", View(text="题目"))
    assert chrome.header_title_box.children == [chrome.title_label]
    assert chrome.header.style.padding == (4, 8)
    assert chrome.title_label.style.font_size == 18

    # Passing an explicit progress subtitle displays it cleanly inside the compact header.
    chrome._view_key = ("show_learning_feedback", "q1")
    chrome.screen("learning_feedback", "作答结果", View(text="结果"), subtitle="可答剩 5 题 · 可初学 2 项")
    assert chrome.header_title_box.children == [chrome.title_label, chrome.subtitle_label]
    assert chrome.subtitle_label.text == "可答剩 5 题 · 可初学 2 项"
    assert chrome.header.style.padding == (4, 8)
    assert chrome.title_label.style.font_size == 18

    chrome._page_scroll.position = (0, 0)
    captured = KanaMemory._capture_page(chrome)
    assert captured.subtitle == "可答剩 5 题 · 可初学 2 项"
    assert captured.explicit_subtitle is True

    # Opening a detail page without an explicit subtitle hides the subtitle again.
    chrome.screen("learning_feedback_detail", "详细", View(text="详细说明"))
    assert chrome.header_title_box.children == [chrome.title_label]

    # Restoring the captured practice page brings back the exact progress subtitle.
    chrome.page = captured.name
    restore_header(chrome, captured)
    KanaMemory._update_chrome(chrome)
    assert chrome.header_title_box.children == [chrome.title_label, chrome.subtitle_label]
    assert chrome.subtitle_label.text == "可答剩 5 题 · 可初学 2 项"


def test_restore_header_handles_legacy_pagestate_without_subtitle():
    app = SimpleNamespace(subtitle_label=View(text="旧副标题"))
    legacy = PageState(("home", None), "home", "首页", View())
    restore_header(app, legacy)
    assert app.subtitle_label.text == "旧副标题"


def test_learning_question_and_feedback_show_and_decrement_remaining_progress(learning_app):
    app = learning_app
    app.store.set_setting(
        "learning_preferences_v1",
        {"enabled": ["vocab_reading"], SOUND_PREFERENCE_VERSION: PREFERENCE_VERSION},
    )
    items = [
        _synthetic_word("word:synthetic:prog-1", "山", "やま"),
        _synthetic_word("word:synthetic:prog-2", "川", "かわ"),
        _synthetic_word("word:synthetic:prog-3", "海", "うみ"),
    ]
    t0 = app._test_clock[0] - timedelta(days=2)
    app.learning_store.enroll(items, now=t0)
    # Mark first two as ready-to-answer (done teaching), leave third as intro (可初学 1 项).
    for item in items[:2]:
        app.learning_store.advance_instruction(item["id"], "intro_done", now=t0)
        app.learning_store.advance_instruction(item["id"], "guide_correct", now=t0)
        app._queue_learning_questions(item)
    app._queue_learning_questions(items[2])

    subtitles = []
    orig_screen = app.screen

    def record_screen(name, title, *children, **kwargs):
        subtitles.append((name, title, kwargs.get("subtitle")))
        return orig_screen(name, title, *children, **kwargs)

    app.screen = record_screen

    # 1. First question shows both remaining ready questions and untaught items.
    app.continue_learning()
    assert app.page == "learning_question"
    assert subtitles[-1][0] == "learning_question"
    assert subtitles[-1][2] == "可答剩 2 题 · 可初学 1 项"

    # 2. Submitting moves to learning_feedback; count stays 2 until rated (same rule as Home).
    q1 = course_answer_runtime.answer_session(app).question
    app.submit_learning_answer(q1["answer"], question_id=q1["id"])
    assert app.page == "learning_feedback"
    assert subtitles[-1][0] == "learning_feedback"
    assert subtitles[-1][2] == "可答剩 2 题 · 可初学 1 项"

    # 3. Rating 'good' finalizes q1 and decrements remaining count on the next question.
    app.finish_learning_question("good")
    assert app.page == "learning_question"
    assert subtitles[-1][2] == "可答剩 1 题 · 可初学 1 项"


def test_main_lane_only_skips_independent_word_drill():
    app = SimpleNamespace(store=SimpleNamespace(practice_lane="word_romaji"))
    assert practice_progress_subtitle(app, main_lane_only=True) is None


def test_practice_counts_matches_home_overview_and_skips_unqueued_kana_in_sealed_round(monkeypatch):
    from kanamemory import practice_round

    store = SimpleNamespace(
        practice_lane="main",
        load_session_progress=lambda **kw: None,
    )
    learning = SimpleNamespace(
        action_read=lambda: None,
        read_operation=lambda: _NullRead(),
        counts=lambda kinds, projection=None: {"ready": 4, "waiting": 2, "instruction": 1, "next_due_at_utc": None},
    )
    svc = home_service.__wrapped__ if hasattr(home_service, "__wrapped__") else None
    del svc

    from kanamemory.home.service import HomeOverviewService

    service = HomeOverviewService(
        store,
        learning,
        repository=lambda: None,
        paths=lambda: None,
        presenter=lambda: None,
        costs=lambda: None,
        course_kinds=lambda: ["vocab_reading"],
        queue_kinds=lambda pending: (),
        word_count=lambda pending: 0,
        arrangement=None,
    )
    monkeypatch.setattr(
        "kanamemory.home.service.summarize_queue_availability",
        lambda s, p, allowed_kinds=None: SimpleNamespace(ready_count=3, waiting_count=1, next_due_utc=None),
    )
    monkeypatch.setattr(
        service,
        "_course_preview",
        lambda projection=None, round_limited=True: (
            {"ready": 0, "waiting": 0, "next_due": None},
            {"queued": {("word:1", None)}, "unqueued": {"word:2"}},
        ),
    )
    unqueued_spy = Mock(return_value={"ready": 0, "waiting": 5, "next_due": None})
    monkeypatch.setattr(service, "unqueued_reviews", unqueued_spy)
    monkeypatch.setattr(practice_round, "planned_round_running", lambda s, lane="main": True)

    inputs = home_inputs(SimpleNamespace())
    summary = service.practice_counts(inputs)
    assert summary.ready_total == 7
    assert summary.instruction == 2
    assert practice_progress_text(summary) == "可答剩 7 题 · 可初学 2 项"
    # Fast path: during a sealed round with ready/instruction > 0, unqueued kana is skipped.
    unqueued_spy.assert_not_called()

    # When nothing is ready or teachable (e.g., extra practice), unqueued kana IS read for waiting count.
    monkeypatch.setattr(
        "kanamemory.home.service.summarize_queue_availability",
        lambda s, p, allowed_kinds=None: SimpleNamespace(ready_count=0, waiting_count=1, next_due_utc=None),
    )
    learning.counts = lambda kinds, projection=None: {"ready": 0, "waiting": 2, "instruction": 0, "next_due_at_utc": None}
    monkeypatch.setattr(
        service,
        "_course_preview",
        lambda projection=None, round_limited=True: (
            {"ready": 0, "waiting": 0, "next_due": None},
            {"queued": set(), "unqueued": set()},
        ),
    )
    waiting_summary = service.practice_counts(inputs)
    assert waiting_summary.ready_total == 0
    assert waiting_summary.instruction == 0
    assert waiting_summary.waiting == 8  # 1 + 2 + 5
    assert practice_progress_text(waiting_summary) == "待到期 8 题"
    unqueued_spy.assert_called_once()


def test_deferred_header_uses_home_filter_after_dispatch(monkeypatch):
    from types import SimpleNamespace
    from kanamemory.home_runtime import _header_filter
    from kanamemory.arrangement.services.review_filter import serving
    from kanamemory.study_path_runtime import StudyPathRuntimeMixin

    paused, override = object(), object()
    app = SimpleNamespace(store=SimpleNamespace())
    arrangement = SimpleNamespace(review_filter=SimpleNamespace(current=lambda now: paused))
    monkeypatch.setattr(StudyPathRuntimeMixin, "study_arrangement", lambda app: arrangement)
    with serving(app.store, override):
        assert _header_filter(app) is override
    assert _header_filter(app) is paused


class _NullRead:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_feedback_keeps_course_count_until_rating_without_another_scan(monkeypatch):
    from types import SimpleNamespace
    from kanamemory import home_runtime

    app = SimpleNamespace(page="learning_question", subtitle_label=SimpleNamespace(_explicit=True, text="可答剩 2 题"))
    calls = []
    monkeypatch.setattr(home_runtime, "practice_progress_subtitle", lambda app: calls.append(app) or "new")
    question = {"kind": "vocab_reading", "id": "q"}
    assert home_runtime.feedback_progress_subtitle(app, question) == "可答剩 2 题"
    assert not calls
    app.page = "learning_wait"
    assert home_runtime.feedback_progress_subtitle(app, question) == "new"
    app.page = "learning_question"
    app.subtitle_label._explicit = False
    assert home_runtime.feedback_progress_subtitle(app, question) == "new"
    assert calls == [app, app]


def test_android_rating_stays_outside_feedback_scroll_and_reopens_with_page(chrome, monkeypatch):
    from kanamemory import text_layout, ui_components as ui
    from kanamemory.extra_practice_runtime import practice_page_guard

    monkeypatch.setattr(text_layout, "has_dock_space", lambda: True)
    chrome.store = Mock()
    dock = ui.answer_dock(View(text="记住了"), View(text="很轻松"))
    details = View(text="讲解")
    body = chrome.screen("learning_feedback", "作答结果", details, dock)
    assert chrome.content_slot.children == [body]
    assert body.children[0] is chrome._page_scroll
    assert body.children[1].children == [dock]
    assert chrome._page_scroll.children[0].children == [details]
    active = practice_page_guard(chrome, "learning_feedback", body)
    assert active()
    chrome.screen("learning_question", "下一题", View(text="新题面"))
    assert not active()
    monkeypatch.setattr(text_layout, "has_dock_space", lambda: False)
    inline = ui.answer_dock(View(text="记住了"))
    small = chrome.screen("learning_feedback", "作答结果", View(text="反馈"), inline)
    assert small.children[-1] is inline and chrome.content_slot.children == [chrome._page_scroll]
