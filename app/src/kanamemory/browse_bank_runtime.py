"""Shell runtime coordinator for read-only question bank & learning records browsing (Design 13 C4).

No Toga or ui_components imports: keeps all store reads and app state outside UI pages.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from . import swipe_runtime as _swipe_rt
from .browse_bank.model import (
    ALL_FAMILIES,
    ALL_KINDS,
    COURSE_STATUS_CHOICES,
    HISTORY_SOURCE_CHOICES,
    KANA_STATUS_CHOICES,
    QuestionBankState,
    RecordsBrowseState,
)
from .browse_bank.service import (QuestionBankLessonUnavailable, QuestionBankQuestionUnavailable, QuestionBankService,
                                  ReadOnlyRecordsService)
from .swipe_navigation import SWIPE_NEXT, SWIPE_PREVIOUS


def _make_id_stepper(
    previous_id: str | None,
    next_id: str | None,
    navigate: Callable[[str], Any],
) -> Callable[[int], bool] | None:
    if previous_id is None and next_id is None:
        return None

    def on_step(direction: int) -> bool:
        target = next_id if direction == SWIPE_NEXT else (previous_id if direction == SWIPE_PREVIOUS else None)
        if target is None:
            return False
        navigate(target)
        return True

    return on_step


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
    service = getattr(app, "_question_bank_service", None)
    if service is not None:
        return service
    items_fn = getattr(app, "learning_items_available", None)
    if callable(items_fn):
        service = QuestionBankService(items_provider=lambda: items_fn(views=True))
    else:
        service = QuestionBankService()
    app._question_bank_service = service
    return service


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
    st = bank_state(app)
    app._question_bank_request = None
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
    _render_question_bank_lessons(app, model)


def _filter_question_bank_lessons(app, status, **changes):
    from .draft_debounce import create_task_awake

    loop = getattr(app, "loop", None)
    if not getattr(app, "_background_assembly", False) or loop is None:
        show_question_bank_lessons(app, **changes)
        return
    st = bank_state(app)
    current = getattr(app, "_question_bank_request", None)
    options = (current[1] if current else {
        "family": st.family, "query": st.query, "selected_kind": st.selected_kind, "offset": st.offset,
    }) | changes
    token = (object(), options)
    app._question_bank_request = token
    page_token = app._page_token
    worker_lock = getattr(app, "_question_bank_worker_lock", None)
    if worker_lock is None:
        worker_lock = app._question_bank_worker_lock = asyncio.Lock()
    status.text = "正在筛选题库…"

    def still_showing():
        return (app._question_bank_request is token and app.page == "question_bank_lessons"
                and app._page_token == page_token)

    async def run():
        try:
            async with worker_lock:
                if not still_showing():
                    return
                service = question_bank_service(app)
                items = service.snapshot_items()  # The provider can read the learner database.
                model = await asyncio.to_thread(service.list_lessons, items=items, **options)
            if still_showing():
                st.family, st.query, st.selected_kind = model.family, model.query, model.selected_kind
                _render_question_bank_lessons(app, model)
        except Exception as exc:  # noqa: BLE001 - keep the previous results available for retry
            from .diagnostic_events import record_error
            record_error("question_bank", "filter", exc)
            if still_showing():
                status.text = "筛选未完成，请重试。"
        finally:
            if app._question_bank_request is token:
                app._question_bank_request = None

    create_task_awake(loop, run())


def _render_question_bank_lessons(app, model):
    from .browse_bank.ui import pages

    st = bank_state(app)
    st.offset = model.offset
    st.lesson_ids = model.matched_ids
    open_lesson = getattr(app, "show_question_bank_item", None)

    def update(**changes):
        _filter_question_bank_lessons(app, handles.status_control, **changes)

    handles = pages.build_question_bank_lessons_page(
        model,
        on_select_family=lambda fam: update(family=fam, offset=0),
        on_filter=lambda q, kind: update(query=q, selected_kind=kind, offset=0),
        on_open_lesson=(
            (lambda cid: open_lesson(cid, query="", selected_kind=ALL_KINDS, offset=0))
            if callable(open_lesson)
            else (lambda cid: show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0))
        ),
        on_page_move=lambda off: update(offset=off),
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

    svc = question_bank_service(app)
    lesson_ids = st.lesson_ids if content_id in st.lesson_ids else svc.all_lesson_ids()
    try:
        model, entries = svc.list_item_questions(
            content_id,
            query=st.item_query,
            selected_kind=st.item_kind or ALL_KINDS,
            offset=st.item_offset,
            lesson_ids=lesson_ids,
        )
    except QuestionBankLessonUnavailable:
        _show_bank_after_lesson_unavailable(app)
        return
    st.item_offset = model.offset
    st.item_entries = entries
    open_detail = getattr(app, "show_question_bank_detail", None)

    def move_lesson(cid: str) -> None:
        show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0)

    handles = pages.build_question_bank_item_page(
        model,
        on_filter=lambda q, kind: show_question_bank_item(app, content_id, query=q, selected_kind=kind, offset=0),
        on_open_question=(
            (lambda idx: open_detail(content_id, idx))
            if callable(open_detail)
            else (lambda idx: show_question_bank_detail(app, content_id, idx))
        ),
        on_page_move=lambda off: show_question_bank_item(app, content_id, offset=off),
        on_move_lesson=move_lesson,
    )
    app.screen("question_bank_item", f"题库 · {model.item_title}", *handles.children)
    _swipe_rt.sync_inplace_view_key(app, "show_question_bank_item", content_id)
    _swipe_rt.bind(app, _make_id_stepper(model.previous_content_id, model.next_content_id, move_lesson))


def _show_bank_after_lesson_unavailable(app):
    from .browse_bank.ui import pages

    st = bank_state(app)
    st.item_id, st.item_entries = None, ()

    def return_to_lessons():
        show_question_bank_lessons(app)
        _swipe_rt.sync_inplace_view_key(app, "show_question_bank", None)

    children = pages.build_question_bank_unavailable_page(
        "这门课已不在当前题库。", "返回课程列表", return_to_lessons)
    app.screen("question_bank_item", "课程暂不可查看", *children)
    _swipe_rt.bind(app, None)


def show_question_bank_detail(app: Any, content_id: str, index: int) -> None:
    from .browse_bank.ui import pages

    st = bank_state(app)
    svc = question_bank_service(app)
    try:
        if st.item_id != content_id or not st.item_entries:
            _, entries = svc.list_item_questions(content_id)
            st.item_id = content_id
            st.item_entries = entries
        st.detail_index = max(0, min(index, max(0, len(st.item_entries) - 1)))
        model = svc.question_detail(content_id, st.item_entries, st.detail_index)
    except QuestionBankLessonUnavailable:
        _show_bank_after_lesson_unavailable(app)
        return
    except QuestionBankQuestionUnavailable as error:
        children = pages.build_question_bank_unavailable_page(
            str(error), "刷新题目列表", lambda: show_question_bank_item(app, content_id))
        app.screen("question_bank_detail", "题目暂不可查看", *children)
        _swipe_rt.bind(app, None)
        return
    speak = getattr(app, "speak_text", None)
    children = pages.build_question_bank_detail_page(
        model,
        on_move_question=lambda idx: show_question_bank_detail(app, content_id, idx),
        on_back_to_list=lambda: show_question_bank_item(app, content_id),
        on_speak=speak if callable(speak) else None,
    )
    app.screen("question_bank_detail", "题目详情（只读）", *children)
    if model.has_previous or model.has_next:
        def on_step(direction: int) -> bool:
            if direction == SWIPE_NEXT and model.has_next:
                show_question_bank_detail(app, content_id, model.next_index)
                return True
            if direction == SWIPE_PREVIOUS and model.has_previous:
                show_question_bank_detail(app, content_id, model.previous_index)
                return True
            return False

        _swipe_rt.bind(app, on_step)
    else:
        _swipe_rt.bind(app, None)


def _record_listening_player(app):
    """Report completion for this card only. Do not touch the formal answer session or its draft."""
    from .course_answer_runtime import advance_audio_serial
    from .draft_debounce import create_task_awake
    platform = getattr(app, "platform", None)
    if not getattr(platform, "tts_ready", False) or not callable(getattr(platform, "play", None)):
        return None

    def start(text, current, completed):
        serial = advance_audio_serial(app)

        def active():
            return current() and app._audio_serial == serial

        async def play():
            if not current():
                return
            if not active():
                completed(False)
                return
            try:
                await platform.play(text)
            except asyncio.CancelledError:
                if current():
                    completed(False)
                raise
            except Exception:
                if current():
                    completed(False)
            else:
                if current():
                    completed(active())

        def cancel():
            if active():
                advance_audio_serial(app)
                platform.stop()

        create_task_awake(app.loop, play())
        return cancel

    return start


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
    if model.active_tab == "course":
        st.course_ids = model.matched_course_ids
    elif model.active_tab == "kana":
        st.kana_ids = model.matched_kana_ids
    open_course = getattr(app, "show_records_browse_item_detail", None)
    open_kana = getattr(app, "show_records_browse_kana_detail", None)
    from .extra_practice_runtime import practice_page_guard
    mounted = None

    handles = pages.build_records_browse_page(
        model,
        on_listen=_record_listening_player(app) if model.status_filter == "听词待确认" else None,
        on_replay=(getattr(app, "speak_reviewed_parts", None)
                   if getattr(getattr(app, "platform", None), "tts_ready", False) else None),
        active=lambda: mounted is not None and mounted(),
        on_select_tab=lambda tab: show_records_browse(app, active_tab=tab, offset=0),
        on_filter=lambda q, flt: show_records_browse(app, query=q, status_filter=flt, offset=0),
        on_open_course_detail=open_course if callable(open_course) else (lambda cid: show_records_browse_item_detail(app, cid)),
        on_open_kana_detail=open_kana if callable(open_kana) else (lambda cid: show_records_browse_kana_detail(app, cid)),
        on_page_move=lambda off: show_records_browse(app, offset=off),
    )
    body = app.screen("records_browse", "学习记录浏览（只读）", *handles.children)
    mounted = practice_page_guard(app, "records_browse", body)


def show_records_browse_item_detail(app: Any, content_id: str) -> None:
    from .browse_bank.ui import pages

    st = records_state(app)
    svc = records_browse_service(app)
    course_ids = st.course_ids if content_id in st.course_ids else svc.all_course_ids()
    selected = st.status_filter if st.active_tab == "course" and content_id in st.course_ids else ""
    model = svc.course_item_detail(content_id, browse_ids=course_ids, status_filter=selected)
    open_bank = getattr(app, "show_question_bank_item", None)
    from .extra_practice_runtime import practice_page_guard
    mounted = None

    def move_item(cid: str) -> None:
        if mounted and mounted():
            show_records_browse_item_detail(app, cid)

    def open_item(cid: str) -> None:
        if not mounted or not mounted():
            return
        if callable(open_bank):
            open_bank(cid, query="", selected_kind=ALL_KINDS, offset=0)
        else:
            show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0)

    children = pages.build_records_browse_item_detail_page(
        model,
        on_open_question_bank=open_item,
        on_move_item=move_item,
    )
    body = app.screen("records_browse_item_detail", "课程记录详情（只读）", *children)
    mounted = practice_page_guard(app, "records_browse_item_detail", body)
    _swipe_rt.sync_inplace_view_key(app, "show_records_browse_item_detail", content_id)
    _swipe_rt.bind(app, _make_id_stepper(model.previous_content_id, model.next_content_id, move_item))


def show_records_browse_kana_detail(app: Any, content_id: str) -> None:
    from .browse_bank.ui import pages

    st = records_state(app)
    svc = records_browse_service(app)
    kana_ids = st.kana_ids if content_id in st.kana_ids else svc.all_kana_ids()
    model = svc.kana_detail(content_id, browse_ids=kana_ids)
    from .extra_practice_runtime import practice_page_guard
    mounted = None

    def move_kana(cid: str) -> None:
        if mounted and mounted():
            show_records_browse_kana_detail(app, cid)

    children = pages.build_records_browse_kana_detail_page(model, on_move_kana=move_kana)
    body = app.screen("records_browse_kana_detail", "假名记录详情（只读）", *children)
    mounted = practice_page_guard(app, "records_browse_kana_detail", body)
    _swipe_rt.sync_inplace_view_key(app, "show_records_browse_kana_detail", content_id)
    _swipe_rt.bind(app, _make_id_stepper(model.previous_content_id, model.next_content_id, move_kana))
