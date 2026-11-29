"""Headless service & pure display tests for app_views (Design 13 S7.8b)."""
from __future__ import annotations

from pathlib import Path

from kanamemory.app_views import display
from kanamemory.app_views.service import (
    BrowseService,
    CardsViewService,
    PitchSettingsService,
    ProgressResetService,
)
from kanamemory.content import ContentRepository
from kanamemory.domain import StudyStore

RESOURCE = Path(__file__).resolve().parents[1] / "app" / "src" / "kanamemory" / "resources" / "content.sqlite3"


def test_browse_and_cards_services(tmp_path):
    with ContentRepository(RESOURCE) as repo, StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        browse = BrowseService(repo)
        basic_items = browse.kana_items("基础假名（含浊音、半浊音）")
        assert basic_items
        assert all(item["category"] in {"basic", "dakuten", "handakuten"} for item in basic_items)

        words = browse.word_page(query="", collection_label="全部词汇", offset=0)
        assert "words" in words and "has_next" in words

        cards = CardsViewService(store, repo)
        listed = cards.list_items(query="", status_label="全部状态", offset=0)
        assert listed["total"] >= 1
        first_id = listed["items"][0]["content_id"]
        detail = cards.detail(first_id)
        assert detail is not None
        cards.set_status(first_id, "suspend")
        assert cards.detail(first_id)["suspended"] is True


def test_pitch_settings_and_progress_reset_services(tmp_path):
    with ContentRepository(RESOURCE) as repo, StudyStore(tmp_path / "learner", time_zone="UTC") as store:
        pitch = PitchSettingsService(store)
        saved = pitch.set_pitch_display(contour=False, number=True)
        assert saved == {"contour": False, "number": True}
        assert pitch.preferences() == {"contour": False, "number": True}

        prog = ProgressResetService(store, repo)
        assert prog.stats()["total_reviews"] == 0
        assert prog.recent_kana_events() == []
        prog.clear_learning_data()
        assert prog.stats()["total_reviews"] == 0


def test_model_controls_and_notices_display_models():
    compact = display.build_model_controls_model("ready", "", compact=True)
    assert compact.compact_ready is True
    assert not compact.show_download

    not_dl = display.build_model_controls_model("not_downloaded", "", compact=False)
    assert not not_dl.compact_ready
    assert not_dl.show_download and not_dl.download_enabled
    assert "首次联网下载" in not_dl.message

    notices = display.build_notices_page_model("A" * 6000, 0)
    assert notices.page_label == "第 1 / 2 页"
    assert not notices.has_prev and notices.has_next
