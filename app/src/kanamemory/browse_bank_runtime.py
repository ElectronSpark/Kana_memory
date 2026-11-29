"""Shell runtime coordinator for read-only question bank & learning records browsing (Design 13 C4).

No Toga or ui_components imports: keeps all store reads and app state outside UI pages.
"""
from __future__ import annotations

from typing import Any

from .browse_bank.model import (
    ALL_FAMILIES,
    ALL_KINDS,
    COURSE_STATUS_CHOICES,
    HISTORY_SOURCE_CHOICES,
    KANA_STATUS_CHOICES,
    QuestionBankState,
    RecordsBrowseState,
)
from .browse_bank.service import QuestionBankService, ReadOnlyRecordsService


def bank_state(app: Any) -> QuestionBankState:
    current = getattr(app, "_question_bank_state", None)
    if current is None:
        current = QuestionBankState()
        app._question_bank_state = current
    return current


def records_state(app: Any) -> RecordsBrowseState:
    current = getattr(app, "_records_browse_state", None)
    if current is None:
        current = RecordsBrowseState()
        app._records_browse_state = current
    return current


def question_bank_service(app: Any) -> QuestionBankService:
    items_fn = getattr(app, "learning_items_available", None)
    if callable(items_fn):
        return QuestionBankService(items_provider=lambda: items_fn(views=True))
    return QuestionBankService()


def records_browse_service(app: Any) -> ReadOnlyRecordsService:
    return ReadOnlyRecordsService(
        getattr(app, "store", None),
        getattr(app, "learning_store", None),
        getattr(app, "repo", None),
        question_bank=question_bank_service(app),
    )


def show_question_bank_lessons(
    app: Any,
    *,
    family: str | None = None,
    query: str | None = None,
    selected_kind: str | None = None,
    offset: int | None = None,
) -> None:
    from .browse_bank.ui import pages

    st = bank_state(app)
    if family is not None:
        st.family = family
    if query is not None:
        st.query = query
    if selected_kind is not None:
        st.selected_kind = selected_kind
    if offset is not None:
        st.offset = max(0, offset)

    model = question_bank_service(app).list_lessons(
        family=st.family or ALL_FAMILIES,
        query=st.query,
        selected_kind=st.selected_kind or ALL_KINDS,
        offset=st.offset,
    )
    st.offset = model.offset
    open_lesson = getattr(app, "show_question_bank_item", None)
    handles = pages.build_question_bank_lessons_page(
        model,
        on_select_family=lambda fam: show_question_bank_lessons(app, family=fam, offset=0),
        on_filter=lambda q, kind: show_question_bank_lessons(app, query=q, selected_kind=kind, offset=0),
        on_open_lesson=(
            (lambda cid: open_lesson(cid, query="", selected_kind=ALL_KINDS, offset=0))
            if callable(open_lesson)
            else (lambda cid: show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0))
        ),
        on_page_move=lambda off: show_question_bank_lessons(app, offset=off),
    )
    app.screen("question_bank_lessons", "学习题库（只读）", *handles.children)


def show_question_bank_item(
    app: Any,
    content_id: str,
    *,
    query: str | None = None,
    selected_kind: str | None = None,
    offset: int | None = None,
) -> None:
    from .browse_bank.ui import pages

    st = bank_state(app)
    if st.item_id != content_id:
        st.item_id = content_id
        st.item_query = ""
        st.item_kind = ALL_KINDS
        st.item_offset = 0
    if query is not None:
        st.item_query = query
    if selected_kind is not None:
        st.item_kind = selected_kind
    if offset is not None:
        st.item_offset = max(0, offset)

    model, entries = question_bank_service(app).list_item_questions(
        content_id,
        query=st.item_query,
        selected_kind=st.item_kind or ALL_KINDS,
        offset=st.item_offset,
    )
    st.item_offset = model.offset
    st.item_entries = entries
    open_detail = getattr(app, "show_question_bank_detail", None)
    handles = pages.build_question_bank_item_page(
        model,
        on_filter=lambda q, kind: show_question_bank_item(app, content_id, query=q, selected_kind=kind, offset=0),
        on_open_question=(
            (lambda idx: open_detail(content_id, idx))
            if callable(open_detail)
            else (lambda idx: show_question_bank_detail(app, content_id, idx))
        ),
        on_page_move=lambda off: show_question_bank_item(app, content_id, offset=off),
    )
    app.screen("question_bank_item", f"题库 · {model.item_title}", *handles.children)


def show_question_bank_detail(app: Any, content_id: str, index: int) -> None:
    from .browse_bank.ui import pages

    st = bank_state(app)
    if st.item_id != content_id or not st.item_entries:
        _, entries = question_bank_service(app).list_item_questions(content_id)
        st.item_id = content_id
        st.item_entries = entries
    st.detail_index = max(0, min(index, max(0, len(st.item_entries) - 1)))
    model = question_bank_service(app).question_detail(content_id, st.item_entries, st.detail_index)
    speak = getattr(app, "speak_text", None)
    children = pages.build_question_bank_detail_page(
        model,
        on_move_question=lambda idx: show_question_bank_detail(app, content_id, idx),
        on_back_to_list=lambda: show_question_bank_item(app, content_id),
        on_speak=speak if callable(speak) else None,
    )
    app.screen("question_bank_detail", "题目详情（只读）", *children)


def show_records_browse(
    app: Any,
    *,
    active_tab: str | None = None,
    query: str | None = None,
    status_filter: str | None = None,
    offset: int | None = None,
) -> None:
    from .browse_bank.ui import pages

    st = records_state(app)
    if active_tab is not None and active_tab != st.active_tab:
        st.active_tab = active_tab
        st.query = ""
        st.offset = 0
        st.status_filter = {
            "course": COURSE_STATUS_CHOICES[0],
            "kana": KANA_STATUS_CHOICES[0],
            "history": HISTORY_SOURCE_CHOICES[0],
        }.get(active_tab, COURSE_STATUS_CHOICES[0])
    if query is not None:
        st.query = query
    if status_filter is not None:
        st.status_filter = status_filter
    if offset is not None:
        st.offset = max(0, offset)

    model = records_browse_service(app).load_page(
        active_tab=st.active_tab,
        query=st.query,
        status_filter=st.status_filter,
        offset=st.offset,
    )
    st.offset = model.offset
    st.status_filter = model.status_filter
    open_course = getattr(app, "show_records_browse_item_detail", None)
    open_kana = getattr(app, "show_records_browse_kana_detail", None)
    handles = pages.build_records_browse_page(
        model,
        on_select_tab=lambda tab: show_records_browse(app, active_tab=tab, offset=0),
        on_filter=lambda q, flt: show_records_browse(app, query=q, status_filter=flt, offset=0),
        on_open_course_detail=open_course if callable(open_course) else (lambda cid: show_records_browse_item_detail(app, cid)),
        on_open_kana_detail=open_kana if callable(open_kana) else (lambda cid: show_records_browse_kana_detail(app, cid)),
        on_page_move=lambda off: show_records_browse(app, offset=off),
    )
    app.screen("records_browse", "学习记录浏览（只读）", *handles.children)


def show_records_browse_item_detail(app: Any, content_id: str) -> None:
    from .browse_bank.ui import pages

    model = records_browse_service(app).course_item_detail(content_id)
    open_bank = getattr(app, "show_question_bank_item", None)
    children = pages.build_records_browse_item_detail_page(
        model,
        on_open_question_bank=(
            (lambda cid: open_bank(cid, query="", selected_kind=ALL_KINDS, offset=0))
            if callable(open_bank)
            else (lambda cid: show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0))
        ),
    )
    app.screen("records_browse_item_detail", "课程记录详情（只读）", *children)


def show_records_browse_kana_detail(app: Any, content_id: str) -> None:
    from .browse_bank.ui import pages

    model = records_browse_service(app).kana_detail(content_id)
    children = pages.build_records_browse_kana_detail_page(model)
    app.screen("records_browse_kana_detail", "假名记录详情（只读）", *children)
