"""Shell runtime coordinator for question bank & learning records browsing (Design 13 C4).

No Toga or ui_components imports: keeps all store reads and app state outside UI pages.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event
from typing import Any

from .native_widget_controls import form_args as native_form_args
from . import question_delta
from .navigation import page_view
from .browse_bank.edits import QuestionEdits
from . import swipe_runtime as _swipe_rt
from .browse_bank.model import (
    ALL_FAMILIES,
    ALL_KINDS,
    COURSE_STATUS_CHOICES,
    HISTORY_SOURCE_CHOICES,
    KANA_STATUS_CHOICES,
    SENTENCE_CHECK,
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
        include_course_responses=True,
    )


class _BankPage:
    """Only the mounted controls may navigate. Back remounts the same scroll container."""

    def __init__(self, app):
        self.app = app
        self.name = self.scroll = self.token = None

    def show(self, name, title, *children):
        app = self.app
        before = getattr(app, "_page_token", None)
        app.screen(name, title, *children, **native_form_args(name, children))
        self.token = getattr(app, "_page_token", None)
        if before is not None and before == self.token:
            return False
        self.scroll = getattr(app, "_page_scroll", None)
        self.name = name
        return True

    def guard(self, action):
        if action is None:
            return None

        def invoke(*args, **kwargs):
            if self.name is None or self.app.page != self.name:
                return False
            if self.scroll is not None:
                if self.app._page_scroll is not self.scroll:
                    return False
            elif getattr(self.app, "_page_token", None) != self.token:
                return False
            return action(*args, **kwargs)

        return invoke


@dataclass
class _BankFilter:
    options: dict
    page_token: int
    status: Any
    previous_text: str
    set_cancel: Callable | None
    cancelled: Event = field(default_factory=Event)


def _stop_bank_filter(app):
    request = getattr(app, "_question_bank_request", None)
    if request is not None:
        request.cancelled.set()
        app._question_bank_request = None
        request.status.text = request.previous_text
        if request.set_cancel:
            request.set_cancel(None)
    return request


def _bank_revision(app):
    store = getattr(app, "store", None)
    read = getattr(store, "read_revision", None)
    return (id(question_bank_service(app)), QuestionBankService.catalogue_generation(),
            id(store), read() if callable(read) else None)


def show_question_bank_lessons(
    app: Any,
    *,
    family: str | None = None,
    query: str | None = None,
    selected_kind: str | None = None,
    offset: int | None = None,
) -> None:
    st = bank_state(app)
    _stop_bank_filter(app)
    model = question_bank_service(app).list_lessons(
        family=(st.family if family is None else family) or ALL_FAMILIES,
        query=st.query if query is None else query,
        selected_kind=(st.selected_kind if selected_kind is None else selected_kind) or ALL_KINDS,
        offset=st.offset if offset is None else max(0, offset),
    )
    _render_question_bank_lessons(app, model)


def _filter_question_bank_lessons(app, status, *, set_cancel=None, **changes):
    from .draft_debounce import create_task_awake

    loop = getattr(app, "loop", None)
    if not getattr(app, "_background_assembly", False) or loop is None:
        show_question_bank_lessons(app, **changes)
        return
    st = bank_state(app)
    page_token = app._page_token
    current = _stop_bank_filter(app)
    if current and current.page_token != page_token:
        current = None
    options = (current.options if current else {
        "family": st.family, "query": st.query, "selected_kind": st.selected_kind, "offset": st.offset,
    }) | changes
    token = _BankFilter(options, page_token, status, status.text, set_cancel)
    app._question_bank_request = token
    worker_lock = getattr(app, "_question_bank_worker_lock", None)
    if worker_lock is None:
        worker_lock = app._question_bank_worker_lock = asyncio.Lock()
    status.text = "正在筛选题库，可随时切换条件。"

    def still_showing():
        return (app._question_bank_request is token and app.page == "question_bank_lessons"
                and app._page_token == page_token)

    def cancel():
        if still_showing():
            _stop_bank_filter(app)
            status.text = "已停止筛选，仍显示上次结果。"

    if set_cancel:
        set_cancel(cancel)

    async def run():
        try:
            async with worker_lock:
                for _ in range(2):
                    if not still_showing():
                        return
                    before = _bank_revision(app)
                    service = question_bank_service(app)
                    items = service.snapshot_items()  # The provider can read the learner database.
                    model = await asyncio.to_thread(
                        service.list_lessons, items=items, cancelled=token.cancelled.is_set, **options)
                    if not still_showing():
                        return
                    if before == _bank_revision(app):
                        _render_question_bank_lessons(app, model)
                        return
                status.text = "题库已变化，请重新筛选。"
        except Exception as exc:  # noqa: BLE001 - keep the previous results available for retry
            if token.cancelled.is_set():
                return
            from .diagnostic_events import record_error
            record_error("question_bank", "filter", exc)
            if still_showing():
                status.text = "筛选未完成，请重试。"
        finally:
            if app._question_bank_request is token:
                app._question_bank_request = None
                if set_cancel:
                    set_cancel(None)
                if app._page_token != page_token:
                    status.text = token.previous_text

    create_task_awake(loop, run())


def _render_question_bank_lessons(app, model):
    from .browse_bank.ui import pages

    st = bank_state(app)
    page = _BankPage(app)
    open_lesson = getattr(app, "show_question_bank_item", None)

    @page.guard
    def update(**changes):
        _filter_question_bank_lessons(app, handles.status_control, set_cancel=handles.set_cancel, **changes)

    handles = pages.build_question_bank_lessons_page(
        model,
        on_manage=page.guard(lambda: show_question_changes(app)),
        on_select_family=lambda fam: update(family=fam, offset=0),
        on_filter=lambda q, kind: update(query=q, selected_kind=kind, offset=0),
        on_open_lesson=page.guard(
            (lambda cid: open_lesson(cid, query="", selected_kind=ALL_KINDS, offset=0))
            if callable(open_lesson)
            else (lambda cid: show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0))
        ),
        on_page_move=lambda off: update(offset=off),
    )
    if page.show("question_bank_lessons", "学习题库", *handles.children):
        st.family, st.query, st.selected_kind = model.family, model.query, model.selected_kind
        st.offset, st.lesson_ids = model.offset, model.matched_ids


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
    same = st.item_id == content_id
    page = _BankPage(app)
    svc = question_bank_service(app)
    lesson_ids = st.lesson_ids if content_id in st.lesson_ids else svc.all_lesson_ids()
    try:
        model, entries = svc.list_item_questions(
            content_id,
            query=st.item_query if same and query is None else (query or ""),
            selected_kind=st.item_kind if same and selected_kind is None else (selected_kind or ALL_KINDS),
            offset=st.item_offset if same and offset is None else max(0, offset or 0),
            lesson_ids=lesson_ids,
            deltas=question_delta.for_store(getattr(app, "store", None)).get(content_id),
        )
    except QuestionBankLessonUnavailable:
        _show_bank_after_lesson_unavailable(app)
        return
    open_detail = getattr(app, "show_question_bank_detail", None)

    def move_lesson(cid: str) -> None:
        show_question_bank_item(app, cid, query="", selected_kind=ALL_KINDS, offset=0)

    handles = pages.build_question_bank_item_page(
        model,
        on_filter=page.guard(lambda q, kind: show_question_bank_item(
            app, content_id, query=q, selected_kind=kind, offset=0)),
        on_open_question=page.guard(
            (lambda idx: open_detail(content_id, idx))
            if callable(open_detail)
            else (lambda idx: show_question_bank_detail(app, content_id, idx))
        ),
        on_page_move=page.guard(lambda off: show_question_bank_item(app, content_id, offset=off)),
        on_move_lesson=page.guard(move_lesson),
    )
    if not page.show("question_bank_item", f"题库 · {model.item_title}", *handles.children):
        return
    _stop_bank_filter(app)
    st.item_id, st.item_query, st.item_kind = content_id, model.query, model.selected_kind
    st.item_offset, st.item_entries = model.offset, entries
    _swipe_rt.sync_inplace_view_key(app, "show_question_bank_item", content_id)
    _swipe_rt.bind(app, page.guard(_make_id_stepper(model.previous_content_id, model.next_content_id, move_lesson)))


def _return_to_bank_list(app, content_id=None):
    """Rebuild from the current library and consume the superseded retained page."""
    if content_id is None:
        show_question_bank_lessons(app)
        if app.page != "question_bank_lessons":
            return
        _swipe_rt.sync_inplace_view_key(app, "show_question_bank", None)
    else:
        show_question_bank_item(app, content_id)
        if app.page != "question_bank_item":
            return
    history = getattr(app, "back_stack", None)
    if history is None:
        return
    if content_id is None and history.pages and history.pages[-1].name == "question_bank_item":
        history.pop()  # The lesson disappeared while its detail page was open.
    if history.pages and history.pages[-1].key == getattr(app, "_view_key", None):
        history.pop()
    sync_back = getattr(app, "_sync_back_handler", None)
    if callable(sync_back):
        sync_back()


def _show_bank_after_lesson_unavailable(app):
    from .browse_bank.ui import pages

    st = bank_state(app)
    page = _BankPage(app)

    children = pages.build_question_bank_unavailable_page(
        "这门课已不在当前题库。", "返回课程列表", page.guard(lambda: _return_to_bank_list(app)))
    if page.show("question_bank_item", "课程暂不可查看", *children):
        _stop_bank_filter(app)
        st.item_id, st.item_entries = None, ()
        _swipe_rt.bind(app, None)


def show_question_bank_detail(app: Any, content_id: str, index: int) -> None:
    from .browse_bank.ui import pages

    st = bank_state(app)
    svc = question_bank_service(app)
    page = _BankPage(app)
    entries = st.item_entries
    try:
        if st.item_id != content_id or not entries:
            _, entries = svc.list_item_questions(content_id)
        target = max(0, min(index, max(0, len(entries) - 1)))
        model = svc.question_detail(content_id, entries, target,
                                    deltas=question_delta.for_store(getattr(app, "store", None)).get(content_id))
    except QuestionBankLessonUnavailable:
        _show_bank_after_lesson_unavailable(app)
        return
    except QuestionBankQuestionUnavailable as error:
        children = pages.build_question_bank_unavailable_page(
            str(error), "刷新题目列表", page.guard(lambda: _return_to_bank_list(app, content_id)))
        if page.show("question_bank_detail", "题目暂不可查看", *children):
            _swipe_rt.bind(app, None)
        return
    speak = getattr(app, "speak_text", None)
    children = pages.build_question_bank_detail_page(
        model,
        on_move_question=page.guard(lambda idx: show_question_bank_detail(app, content_id, idx)),
        on_back_to_list=page.guard(lambda: _return_to_bank_list(app, content_id)),
        on_edit=page.guard(lambda: show_question_editor(app, content_id, entries[target])),
        on_speak=page.guard(speak) if callable(speak) else None,
    )
    if not page.show("question_bank_detail", "题目详情", *children):
        return
    if st.item_id != content_id:
        st.item_query, st.item_kind, st.item_offset = "", ALL_KINDS, 0
    st.item_id, st.item_entries, st.detail_index = content_id, entries, target
    if model.has_previous or model.has_next:
        def on_step(direction: int) -> bool:
            if direction == SWIPE_NEXT and model.has_next:
                show_question_bank_detail(app, content_id, model.next_index)
                return True
            if direction == SWIPE_PREVIOUS and model.has_previous:
                show_question_bank_detail(app, content_id, model.previous_index)
                return True
            return False

        _swipe_rt.bind(app, page.guard(on_step))
    else:
        _swipe_rt.bind(app, None)


def _record_listening_player(app):
    """Report completion for this card only. Do not touch the formal answer session or its draft."""
    from .course_answer_runtime import advance_audio_serial
    from .answer_autoplay import schedule_manual_audio, stop_playback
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
                stop_playback(app)

        def failed():
            if current():
                completed(False)

        schedule_manual_audio(app, play(), failed=failed)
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
        on_listen=_record_listening_player(app) if model.status_filter in {"听词待确认", "短答后选择", SENTENCE_CHECK} else None,
        on_replay=(getattr(app, "speak_reviewed_parts", None)
                   if getattr(getattr(app, "platform", None), "tts_ready", False) else None),
        active=lambda: mounted is not None and mounted(),
        on_select_tab=lambda tab: show_records_browse(app, active_tab=tab, offset=0),
        on_filter=lambda q, flt: show_records_browse(app, query=q, status_filter=flt, offset=0),
        on_open_course_detail=open_course if callable(open_course) else (lambda cid: show_records_browse_item_detail(app, cid)),
        on_open_kana_detail=open_kana if callable(open_kana) else (lambda cid: show_records_browse_kana_detail(app, cid)),
        on_page_move=lambda off: show_records_browse(app, offset=off),
    )
    body = app.screen("records_browse", "学习记录浏览（只读）", *handles.children,
                **native_form_args("records_browse", handles.children))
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
        mounted=lambda: bool(mounted and mounted()),
    )
    body = app.screen("records_browse_item_detail", "课程记录详情（只读）", *children,
                **native_form_args("records_browse_item_detail", children))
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
    body = app.screen("records_browse_kana_detail", "假名记录详情（只读）", *children,
                **native_form_args("records_browse_kana_detail", children))
    mounted = practice_page_guard(app, "records_browse_kana_detail", body)
    _swipe_rt.sync_inplace_view_key(app, "show_records_browse_kana_detail", content_id)
    _swipe_rt.bind(app, _make_id_stepper(model.previous_content_id, model.next_content_id, move_kana))


@page_view()
def show_question_changes(app, category=0, offset=0):
    from .browse_bank.ui import edits
    from .learning_questions import KIND_LABELS

    service = QuestionEdits(question_bank_service(app), app.learning_store)
    page = _BankPage(app)
    rows = sorted((r for group in question_delta.for_store(app.store).values() for r in group.values()),
                  key=question_delta.slot)
    filtered = [r for r in rows if category == 0 or (r["changes"] if category == 1 else r["disabled"])]
    limit = 12
    offset = min(max(0, offset), max(0, (len(filtered) - 1) // limit * limit))
    visible = []
    for editor in service.page(filtered[offset:offset+limit]):
        row = editor.saved
        status = "待核对" if editor.stale else "已停用" if row["disabled"] else "已修改"
        visible.append((editor, status, KIND_LABELS.get(row["kind"], row["kind"])))

    async def export():
        try:
            data = question_delta.export_delta(app.store)
            if await app.platform.export_backup(data, "KanaMemory-question-delta-v1.json"):
                app.alert("题目增量已导出。")
        except (OSError, ValueError, RuntimeError) as error:
            app.alert(f"导出失败，修改已保留。{error}")
        finally:
            app._question_exporting = False

    @page.guard
    def start_export():
        if not getattr(app, "_question_exporting", False):
            app._question_exporting = True
            app.loop.create_task(export())

    children = edits.changes(visible, len(filtered), offset, limit, category,
        page.guard(lambda i: show_question_changes(app, i)),
        page.guard(lambda off: show_question_changes(app, category, off)),
        page.guard(lambda row: show_question_editor(app, row["target_id"], saved=row)),
        start_export if rows else None)
    if page.show("question_changes", f"我的修改 · {len(rows)}", *children):
        app._bank_filter = (category, offset)
        _swipe_rt.bind(app, None)


@page_view()
def show_question_editor(app, cid, entry=None, *, saved=None):
    from .browse_bank.ui import edits
    service = QuestionEdits(question_bank_service(app), app.learning_store)
    page = _BankPage(app)
    try:
        editor = service.existing(saved) if saved else service.open(cid, entry)
    except (KeyError, ValueError) as exc:
        app.alert(str(exc))
        return

    @page.guard
    def commit(values=None, disabled=False):
        try:
            message = (service.restore(editor) if values is None
                       else service.save(editor, values, disabled=disabled))
        except (ValueError, KeyError, RuntimeError) as exc:
            app.alert(str(exc))
            return
        for retained in app.back_stack.pages:
            if retained.name in {"question_bank_item", "question_bank_detail", "question_changes"}:
                retained.bindings["_bank_refresh"] = True
        app.go_back()
        app.alert(message)

    async def confirm():
        if await app.main_window.dialog(edits.restore_dialog()):
            commit()

    children = edits.editor_form(editor, commit, page.guard(lambda: app.loop.create_task(confirm())))
    if page.show("question_editor", "修改本题", *children):
        _swipe_rt.bind(app, None)


def refresh_bank_return(app, previous):
    from .page_restore import rebuild_return
    state = bank_state(app)
    if previous.name == "question_changes":
        callback = lambda: show_question_changes(app, *app._bank_filter)
    elif previous.name == "question_bank_detail":
        callback = lambda: show_question_bank_detail(app, state.item_id, state.detail_index)
    elif previous.name == "question_bank_item":
        callback = lambda: show_question_bank_item(app, previous.key[1])
    else:
        return False
    rebuild_return(app, previous, callback)
    return True
