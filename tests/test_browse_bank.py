"""Tests for read-only Learning Question Bank & Learning Records browsing (browse_bank)."""
from __future__ import annotations

from datetime import timedelta
from types import MethodType

from kanamemory import learning_content, learning_questions
from kanamemory import ui_components as u
from kanamemory.app import KanaMemory
from kanamemory.browse_bank.model import ALL_FAMILIES, ALL_KINDS
from kanamemory.browse_bank.service import QuestionBankService, ReadOnlyRecordsService
from kanamemory.content import ContentRepository
from kanamemory.practice_archive import archive_previous_rounds
from support.app_fixtures import question_app, setup_app  # noqa: F401
from support.fake_ui import descendants, text_of
from support.learning_fixtures import learning_app  # noqa: F401
from support.paths import ROOT

CONTENT = ROOT / "app/src/kanamemory/resources/content.sqlite3"


def _buttons(node):
    return [w for w in descendants(node) if callable(getattr(w, "on_press", None))]


def _button_by_text(node, needle: str):
    for w in _buttons(node):
        if needle in str(getattr(w, "text", "")):
            return w
    return None


def _first_lesson_with_questions(family: str | None = None):
    from kanamemory.browse_bank.service import _active_templates_for_item

    for item in learning_content.learning_items():
        if family is not None and item.get("family") != family:
            continue
        active = [(k, i) for k, i, _ in _active_templates_for_item(item)]
        if active:
            return item, active
    raise AssertionError("No lesson with active questions found")


# ------------------------------------------------------------------ Service tests


def test_question_bank_service_lists_filters_and_inspects_detail():
    svc = QuestionBankService()
    lessons = svc.list_lessons(family=ALL_FAMILIES, query="", selected_kind=ALL_KINDS, offset=0)
    assert lessons.rows
    assert "只读" in lessons.notice

    item, active = _first_lesson_with_questions()
    by_query = svc.list_lessons(family=ALL_FAMILIES, query=item["title"], selected_kind=ALL_KINDS)
    assert any(r.content_id == item["id"] for r in by_query.rows)

    item_model, entries = svc.list_item_questions(item["id"])
    assert len(entries) == len(active)
    assert item_model.rows

    first_kind = entries[0]["kind"]
    kind_label = learning_questions.KIND_LABELS.get(first_kind, first_kind)
    filtered_model, filtered_entries = svc.list_item_questions(item["id"], selected_kind=kind_label)
    assert filtered_entries and all(e["kind"] == first_kind for e in filtered_entries)
    assert filtered_model.selected_kind == kind_label

    detail = svc.question_detail(item["id"], entries, 0)
    assert detail.content_id == item["id"]
    assert detail.position_line.startswith("第 1 /")
    assert detail.prompt_text
    assert detail.answer_text or detail.feedback_text


def test_read_only_records_service_course_kana_and_history(learning_app):
    app = learning_app
    with ContentRepository(CONTENT) as repo:
        app.repo = repo
        t0 = app._test_clock[0] - timedelta(hours=2)
        item, active = _first_lesson_with_questions("grammar")
        app.learning_store.enroll(item, now=t0)
        app.learning_store.advance_instruction(item["id"], "intro_done", now=t0)
        app.learning_store.advance_instruction(item["id"], "guide_correct", now=t0)
        first_ab = item["abilities"][0]

        # Queue one real course question, submit it unrated, and archive it to exercise archived_attempts + history!
        kind, variant = next(((k, v) for k, v in active if learning_questions.KIND_ABILITIES.get(k) == first_ab), active[0])
        q = learning_questions.build_learning_question(item, kind, variant=variant)
        q["id"] = "q-ro-hist-1"
        app.learning_store.append_questions(q, now=t0 + timedelta(minutes=1))
        app.learning_store.submit(q["id"], q["answer"], True, outcome="correct", now=t0 + timedelta(minutes=2))
        archive_previous_rounds(app.store, now=t0 + timedelta(minutes=5))

        # Also complete one rated course event.
        q2 = learning_questions.build_learning_question(item, kind, variant=variant)
        q2["id"] = "q-ro-hist-2"
        app.learning_store.append_questions(q2, now=t0 + timedelta(minutes=6))
        app.learning_store.submit(q2["id"], q2["answer"], True, outcome="correct", now=t0 + timedelta(minutes=7))
        app.learning_store.finalize(q2["id"], 3, now=t0 + timedelta(minutes=8))

        app.learning_store.set_suspended(item["id"], first_ab, True)

        # Seed one kana review.
        kana_item = app.repo.kana_list()[0]
        app.store.record_review(kana_item["id"], "kana_romaji", "hiragana", 3, now=t0)

        svc = ReadOnlyRecordsService(app.store, app.learning_store, app.repo)
        course_page = svc.load_page(active_tab="course", now=app._test_clock[0])
        assert any(r.content_id == item["id"] for r in course_page.course_rows)
        paused_page = svc.load_page(active_tab="course", status_filter="有暂停", now=app._test_clock[0])
        assert any(r.content_id == item["id"] for r in paused_page.course_rows)

        course_detail = svc.course_item_detail(item["id"], now=app._test_clock[0])
        assert course_detail.content_id == item["id"]
        assert any("已暂停" in ab.title_line for ab in course_detail.abilities)
        assert any(ab.latest_rating_line and "记住了" in ab.latest_rating_line for ab in course_detail.abilities)

        kana_page = svc.load_page(active_tab="kana", query=kana_item["romaji"])
        assert any(r.content_id == kana_item["id"] for r in kana_page.kana_rows)
        kana_detail = svc.kana_detail(kana_item["id"])
        assert kana_detail.content_id == kana_item["id"]
        assert kana_detail.cards

        history_page = svc.load_page(active_tab="history")
        sources = {row.source_label for row in history_page.history_rows}
        assert "课程评分" in sources
        assert "假名评分" in sources
        assert "未评级作答" in sources

        arch_only = svc.load_page(active_tab="history", status_filter="未评级作答")
        assert arch_only.history_rows and all(r.source_label == "未评级作答" for r in arch_only.history_rows)


# ------------------------------------------------------------------ UI & strict read-only invariant tests


def test_question_bank_and_records_ui_flows_never_mutate_progress(learning_app):
    app = learning_app
    with ContentRepository(CONTENT) as repo:
        app.repo = repo
        app.show_progress = MethodType(KanaMemory.show_progress.__wrapped__, app)
        app.show_cards = lambda *args, **kwargs: None
        app.heading = lambda text: u.label(text)
        app.note = lambda text: u.label(text)
        app.mixed_label = lambda *args, **kwargs: u.label(" ".join(str(a) for a in args))
        t0 = app._test_clock[0] - timedelta(hours=1)
        # Works identically on both full packs (word + grammar) and demo (single grammar lesson).
        enrolled_item, _ = _first_lesson_with_questions()
        unenrolled_item = next(
            (
                it for it in learning_content.learning_items()
                if it["id"] != enrolled_item["id"] and learning_questions.practice_templates(it)
            ),
            enrolled_item,
        )

        # 0. Open an UNENROLLED lesson's question bank BEFORE enrolling it, verifying zero DB writes!
        rev_before_unenrolled = app.store.read_revision()
        app.show_question_bank_item(unenrolled_item["id"])
        assert app.page == "question_bank_item"
        assert app.store.read_revision() == rev_before_unenrolled
        assert app.learning_store.get_item(unenrolled_item["id"]) is None

        app.learning_store.enroll(enrolled_item, now=t0)
        kana_item = app.repo.kana_list()[0]
        app.store.record_review(kana_item["id"], "kana_romaji", "hiragana", 3, now=t0)

        # Snapshot DB state before any read-only browsing.
        course_ids_before = app.store.queries.course_ids()
        stats_before = dict(app.store.stats())
        units_before = [
            (u["ability"], u["suspended"], u["review_count"], u["due_at_utc"])
            for u in app.learning_store.get_item(enrolled_item["id"])["units"]
        ]

        # 1. Enter read-only Question Bank from 学习库.
        app.show_learning_library()
        bank_btn = _button_by_text(app.body, "学习题库（只读）")
        assert bank_btn is not None
        records_btn = _button_by_text(app.body, "学习记录浏览（只读）")
        assert records_btn is not None

        # Snapshot DB revision right before entering read-only Question Bank pages.
        rev_before_bank = app.store.read_revision()

        bank_btn.on_press(bank_btn)
        assert app.page == "question_bank_lessons"
        assert "只读浏览" in text_of(app.body)

        # Open an UNENROLLED lesson's question bank directly and toggle answer visibility.
        app.show_question_bank_item(unenrolled_item["id"])
        assert app.page == "question_bank_item"
        first_q_btn = _button_by_text(app.body, "#1 ·")
        assert first_q_btn is not None
        first_q_btn.on_press(first_q_btn)
        assert app.page == "question_bank_detail"
        assert "标准答案" in text_of(app.body)

        toggle_btn = _button_by_text(app.body, "收起答案与解析")
        assert toggle_btn is not None
        toggle_btn.on_press(toggle_btn)
        assert "标准答案" not in text_of(app.body)
        assert toggle_btn.text == "展开答案与解析"
        toggle_btn.on_press(toggle_btn)
        assert "标准答案" in text_of(app.body)

        # Verify zero DB writes occurred inside any read-only question bank page!
        assert app.store.read_revision() == rev_before_bank

        # Verify zero progress-mutating controls on question bank detail.
        forbidden = ("加入学习", "学习本课", "暂停此内容", "今天暂缓", "删除学习数据", "再学一次", "记住了")
        detail_btn_texts = [str(getattr(b, "text", "")) for b in _buttons(app.body)]
        assert not any(f in txt for txt in detail_btn_texts for f in forbidden)

        # 2. Enter read-only Learning Records from show_progress.
        app.show_progress()
        ro_rec_btn = _button_by_text(app.body, "学习记录浏览（只读）")
        assert ro_rec_btn is not None

        # Snapshot DB revision right before entering read-only Learning Records pages.
        rev_before_records = app.store.read_revision()
        ro_rec_btn.on_press(ro_rec_btn)
        assert app.page == "records_browse"

        # Course detail (read-only: no 暂停/恢复 buttons!)
        course_row_btn = _button_by_text(app.body, enrolled_item["title"])
        assert course_row_btn is not None
        course_row_btn.on_press(course_row_btn)
        assert app.page == "records_browse_item_detail"
        course_detail_btns = [str(getattr(b, "text", "")) for b in _buttons(app.body)]
        assert not any(bad in txt for txt in course_detail_btns for bad in ("暂停", "恢复", "删除", "重置"))

        # Kana tab + Kana detail (read-only: no 暂停/今天暂缓 buttons!)
        app.show_records_browse(active_tab="kana")
        assert app.page == "records_browse"
        app.show_records_browse_kana_detail(kana_item["id"])
        assert app.page == "records_browse_kana_detail"
        kana_detail_btns = [str(getattr(b, "text", "")) for b in _buttons(app.body)]
        assert not any(bad in txt for txt in kana_detail_btns for bad in ("暂停", "恢复", "暂缓", "删除"))

        # History tab
        app.show_records_browse(active_tab="history")
        assert app.page == "records_browse"
        assert "假名评分" in text_of(app.body)

        # 3. Hard invariant check: ZERO DB / progress / revision changes from ANY read-only browse page!
        assert app.store.read_revision() == rev_before_records
        assert app.store.queries.course_ids() == course_ids_before
        assert dict(app.store.stats()) == stats_before
        units_after = [
            (u["ability"], u["suspended"], u["review_count"], u["due_at_utc"])
            for u in app.learning_store.get_item(enrolled_item["id"])["units"]
        ]
        assert units_after == units_before
