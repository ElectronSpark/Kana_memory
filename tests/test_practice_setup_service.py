"""Headless service & pure display tests for practice_setup (Design 13 S7.8a)."""
from __future__ import annotations

from pathlib import Path

from kanamemory.content import ContentRepository
from kanamemory.domain import Question, StudyStore
from kanamemory.practice_setup import display
from kanamemory.practice_setup.service import PracticeSetupService, WordDrillSetupService
from kanamemory.word_romaji_practice import WORD_DRILL_DIRECTIONS, WORD_ROMAJI_COLLECTIONS
from kanamemory.practice_preferences import WORD_DRILL_SCRIPTS, WORD_TABLES

RESOURCE = Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory" / "resources" / "content.sqlite3"


def test_word_drill_setup_service_preferences_and_pool(tmp_path):
    with ContentRepository(RESOURCE) as repo, StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        svc = WordDrillSetupService(store, repo)
        assert svc.load_preferences() == {}
        svc.save_preferences({"count": "15", "direction": "假名 → 选罗马音"})
        assert svc.load_preferences()["count"] == "15"
        counts = svc.pool_counts(
            script="hiragana",
            word_collection=next(iter(WORD_ROMAJI_COLLECTIONS.values())),
            word_direction=next(iter(WORD_DRILL_DIRECTIONS.values())),
        )
        assert counts["word_count"] >= 0
        assert counts["question_count"] >= 0


def test_word_drill_display_models():
    form = display.build_word_drill_form_model(
        {"count": "12", "direction": "假名 → 选罗马音"},
        directions=WORD_DRILL_DIRECTIONS,
        scripts=WORD_DRILL_SCRIPTS,
        collections=WORD_ROMAJI_COLLECTIONS,
        keyboards=WORD_TABLES,
    )
    assert form.count == "12"
    assert form.direction == "假名 → 选罗马音"

    refresh = display.build_word_drill_refresh_model(
        direction="假名 → 选罗马音",
        count_remaining=3,
        needs_update=False,
        limit=10,
        pool_counts={"word_count": 20, "question_count": 15},
        error_text=None,
        starting=False,
    )
    assert not refresh.show_keyboard
    assert refresh.show_resume
    assert refresh.resume_text == "继续单词拼写 · 剩 3 词"
    assert refresh.start_text == "追加一组单词"
    assert refresh.start_enabled


def test_practice_setup_service_initial_prefs_and_plan_summary(tmp_path):
    with ContentRepository(RESOURCE) as repo, StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        svc = PracticeSetupService(store, repo)
        prefs = svc.load_initial_preferences()
        assert "kind" in prefs
        assert svc.practice_lane() == "main"
        svc.set_practice_lane("word_romaji")
        assert svc.practice_lane() == "word_romaji"

        summary = svc.plan_summary(
            ("kana_choice", "hiragana", False, "partial", ("basic",), 10),
            kinds=("kana_choice",),
            rounds=1,
            schedule_mode="reinforce",
            handwriting_available=False,
            audio_available=False,
            word_collection=None,
            new_only=False,
        )
        expected = min(10, sum(1 for item in repo.kana_list() if item.get("category") == "basic"))
        assert expected > 0
        assert summary["total"] == expected
        assert summary["kind_counts"] == {"看假名选读音": expected}


def test_derive_due_and_new_batch_preferences():
    due = display.derive_due_practice_preferences({"research": True})
    assert due["kind"] == "综合自适应练习"
    assert due["schedule"] == "间隔复习"
    assert due["research"] is False

    q = Question(
        "k1",
        "kana_choice",
        "katakana",
        "ア",
        "a",
        metadata={"practice_config": {"requested_count": 15, "rounds": 2, "schedule_mode": "reinforce"}},
    )
    new_prefs = display.derive_new_batch_preferences({}, on_session_done=True, questions=[q])
    assert new_prefs["batch"] == "只学新内容"
    assert new_prefs["script"] == "片假名"
    assert new_prefs["custom_count"] == "15"
    assert new_prefs["rounds"] == "2"


def test_build_practice_refresh_model_blocks_empty_kinds():
    vm = display.build_practice_refresh_model(
        kind="adaptive_mixed",
        kinds=(),
        available_kinds=(),
        spaced=True,
        custom_count_visible=False,
        new_only=False,
        appending=False,
        research=False,
        categories=(),
        script_title="平假名",
        number_error=None,
        scope_inventory=None,
        audio_ready=False,
        approved_word_count=0,
        plan_counts=None,
        plan_error="请至少选择一种提问方式。",
        appending_remaining=0,
        missing_word_candidates=False,
        starting=False,
    )
    assert not vm.start_enabled
    assert "请至少选择一种提问方式。" in vm.service_messages_before_audio
    assert vm.count_summary.startswith("题量暂无法计算：")
