"""Shell runtime coordinator for learning settings, kana intro, pitch binding & wait timer."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from . import app_clock
from .learning.model import LearningLibraryPageBinding, LearningPitchBinding, LearningViewState, NativeLibraryVisit
from .learning.service import LearningViewService


def peek_state(app: Any) -> LearningViewState | None:
    return getattr(app, "_learning_view_state", None)


def state(app: Any) -> LearningViewState:
    current = peek_state(app)
    if current is None:
        current = LearningViewState()
        app._learning_view_state = current
    return current


def service(app: Any) -> LearningViewService:
    return LearningViewService(
        app.store,
        getattr(app, "learning_store", None),
        repo=getattr(app, "repo", None),
    )


def feedback_related_items(app: Any, question: Any, item: Any, *, get_catalogue_item: Any) -> tuple[tuple, tuple]:
    """Resolve read-only related knowledge points when the app carries both stores."""
    if getattr(app, "store", None) is None or getattr(app, "learning_store", None) is None:
        return (), ()
    return service(app).feedback_related_items(question, item, get_catalogue_item=get_catalogue_item)


# --- Pitch editor context binding (PageState-backed via _learning_pitch_binding) ---


def pitch_context(app: Any) -> dict[str, Any] | None:
    binding = getattr(app, "_learning_pitch_binding", None)
    if isinstance(binding, LearningPitchBinding) and binding.context is not None:
        return binding.context
    return getattr(app, "_learning_pitch_context", None)


def set_pitch_context(app: Any, context: dict[str, Any] | None) -> None:
    app._learning_pitch_binding = LearningPitchBinding(context=context)


# --- Kana intro & wait timer ---


def kana_intro_question(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.kana_intro_question is not None:
        return current.kana_intro_question
    return getattr(app, "_kana_intro_question", None)


def set_kana_intro_question(app: Any, question: Any) -> None:
    state(app).kana_intro_question = question


def arm_learning_wait(app: Any, due: Any) -> None:
    """Resume a visible wait at its real deadline, without polling the DB."""
    app._learning_wait_due = due
    loop = getattr(app, "loop", None)
    if not due or not callable(getattr(loop, "call_soon", None)):
        return
    handle = getattr(app, "_review_wait_handle", None)
    if handle is not None:
        handle.cancel()
    app._review_wait_handle = loop.call_soon(app.tick_learning_wait, app._page_token, due)


def tick_learning_wait(app: Any, token: int, due: Any) -> None:
    if app.page not in {"learning_wait", "kana_intro_wait"} or app._page_token != token:
        return
    app._review_wait_handle = None
    instant = datetime.fromisoformat(due) if isinstance(due, str) else due
    delay = (instant - app_clock.utc_now()).total_seconds()
    if delay <= 0 and not getattr(app, "_leave_confirmation_active", False):
        app.check_learning_wait()
    else:
        from .draft_debounce import call_later_awake

        # Armed from native-callback chains too: wake Toga Android's loop.
        app._review_wait_handle = call_later_awake(
            app.loop,
            max(1, min(60, delay)),
            app.tick_learning_wait,
            token,
            due,
        )


# --- Learning settings & prompt settings widget handles ---


def settings_guard(app: Any):
    """An old switch must not write into a restored store or another drawing."""
    store = app.store

    def active(handles):
        return (handles is not None and app.page == "learning_settings" and app.store is store
                and system_input(app) is handles.system_input)

    return active


def bind_settings_controls(
    app: Any,
    *,
    group_switches: dict[str, Any],
    system_input: Any,
    word_size_picker: Any,
    grammar_size_picker: Any,
    learning_steps_picker: Any = None,
) -> None:
    st = state(app)
    st.group_switches = dict(group_switches)
    st.system_input = system_input
    st.word_size_picker = word_size_picker
    st.grammar_size_picker = grammar_size_picker
    st.learning_steps_picker = learning_steps_picker


def group_switches(app: Any) -> dict[str, Any]:
    current = peek_state(app)
    if current is not None and current.group_switches:
        return current.group_switches
    return getattr(app, "learning_group_switches", {}) or {}


def system_input(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.system_input is not None:
        return current.system_input
    return getattr(app, "learning_system_input", None)


def word_size_picker(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.word_size_picker is not None:
        return current.word_size_picker
    return getattr(app, "intro_batch_word_size", None)


def grammar_size_picker(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.grammar_size_picker is not None:
        return current.grammar_size_picker
    return getattr(app, "intro_batch_grammar_size", None)


def learning_steps_picker(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.learning_steps_picker is not None:
        return current.learning_steps_picker
    return None


def bind_prompt_controls(app: Any, *, kana_switch: Any, number_switch: Any) -> None:
    st = state(app)
    st.prompt_kana_switch = kana_switch
    st.prompt_number_switch = number_switch


def prompt_kana_switch(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.prompt_kana_switch is not None:
        return current.prompt_kana_switch
    return getattr(app, "prompt_kana_switch", None)


def prompt_number_switch(app: Any) -> Any:
    current = peek_state(app)
    if current is not None and current.prompt_number_switch is not None:
        return current.prompt_number_switch
    return getattr(app, "prompt_number_switch", None)


# --- Learning library page binding & detail item ---


def peek_library_page(app: Any) -> LearningLibraryPageBinding | None:
    binding = getattr(app, "_learning_library_page", None)
    return binding if isinstance(binding, LearningLibraryPageBinding) else None


def bind_library_page(
    app: Any,
    *,
    family: str,
    query_control: Any,
    category_control: Any,
    owner_control: Any,
) -> None:
    app._learning_library_page = LearningLibraryPageBinding(
        family=family,
        query_control=query_control,
        category_control=category_control,
        owner_control=owner_control,
    )


def native_library_visit(app: Any) -> NativeLibraryVisit | None:
    current = peek_state(app)
    return current.native_library if current is not None and current.native_library_store is app.store else None


def remember_native_library_visit(app: Any, visit: NativeLibraryVisit) -> None:
    current = state(app)
    current.native_library_store = app.store
    current.native_library = visit


def library_family(app: Any) -> str | None:
    binding = peek_library_page(app)
    if binding is not None:
        return binding.family
    return getattr(app, "_library_family", None)


def library_query_control(app: Any) -> Any:
    binding = peek_library_page(app)
    if binding is not None:
        return binding.query_control
    return getattr(app, "learning_library_query", None)


def library_category_control(app: Any) -> Any:
    binding = peek_library_page(app)
    if binding is not None:
        return binding.category_control
    return getattr(app, "learning_library_category", None)


def library_owner_control(app: Any) -> Any:
    binding = peek_library_page(app)
    if binding is not None:
        return binding.owner_control
    return getattr(app, "learning_library_owner", None)


def detail_item(app: Any) -> dict[str, Any] | None:
    current = peek_state(app)
    if current is not None and current.detail_item is not None:
        return current.detail_item
    return getattr(app, "_learning_detail_item", None)


def set_detail_item(app: Any, item: dict[str, Any] | None) -> None:
    state(app).detail_item = item


def detail_browse_ids(app: Any) -> tuple[str, ...]:
    current = peek_state(app)
    return current.detail_browse_ids if current is not None else ()


def set_detail_browse_ids(app: Any, ids: Any) -> None:
    state(app).detail_browse_ids = tuple(str(cid) for cid in (ids or ()) if cid)


# --- Course queue, context support & exit lifecycle ---


def queue_service(app: Any):
    from .course_line.queue import CourseQueueService

    return CourseQueueService(app.store, app.learning_store)


def context_support_data(app: Any, question: Any, *, known: Any = None, probe: bool = False,
                         prompt_plan: Any = None):
    from .course_line.context_support import build_context_support_data

    return build_context_support_data(app.store, app.learning_store, question,
                                      known=known, probe=probe, prompt_plan=prompt_plan)


def study_visibility(app, visible, at):
    """Exclude Android background time, without changing any answer or due date."""
    from time import monotonic
    from . import course_answer_runtime as course, kana_practice_runtime as kana
    from .practice_round import operation_sample

    previous = getattr(app, "_study_hidden", None)
    token = getattr(app, "_page_token", None)
    if not visible:
        if previous is None:
            app._study_hidden = (token, at if at is not None else monotonic())
        sample = operation_sample(getattr(app, "store", None))
        if sample is not None:
            sample.interrupt()
        return
    app._study_hidden = None
    if not previous or previous[0] != token:
        return
    away = max(0, (at if at is not None else monotonic()) - previous[1])
    if app.page == "learning_question":
        start = course.answer_session(app).started_at
        if start is not None and start <= previous[1]:
            course.assign(app, started_at=start + away)
    elif app.page in {"question", "word_question", "ink_question"}:
        evidence = kana.kana_evidence(app)
        if evidence.question_started is not None and evidence.question_started <= previous[1]:
            kana.set_evidence(app, evidence.shift_started(away))


def leave_learning(app: Any) -> None:
    from .practice_round import interrupt_operations
    interrupt_operations(app.store, keep_pending=True)
    app.platform.stop()
    app.back_stack.pages.clear()
    app._practice_context = False
    app._returning_home = True
    try:
        app.show_home()
    finally:
        app._returning_home = False
    app.back_stack.pages.clear()


def request_learning_exit(app: Any, *, dialog_builder: Any) -> None:
    if app.page in {"learning_wait", "learning_done"}:
        app.leave_learning()
        return
    if getattr(app, "_leave_confirmation_active", False):
        return
    app._leave_confirmation_active = True
    token = app._page_token
    from . import practice_round
    store = app.store
    departing_round = practice_round.round_id(store)

    async def confirm():
        try:
            confirmed = await app.main_window.dialog(dialog_builder())
            if confirmed and token == app._page_token:
                app.leave_learning()
                if app.store is store:
                    practice_round.confirmed_exit(store, departing_round)
        finally:
            app._leave_confirmation_active = False

    app.loop.create_task(confirm())


def confirm_study_orientation(app: Any, orientation: Any, depth: Any, then: Any, *, focus: Any = None) -> None:
    """Confirm depth, focus, and orientation on 学习方式, refreshing retained practice_setup if needed."""
    if app.page != "study_orientation":
        return
    from .study_path_runtime import StudyPathRuntimeMixin

    from . import practice_round

    token = getattr(app, "_page_token", None)
    if token is not None and getattr(app, "_orientation_confirmed", None) == token:
        return
    saved = []
    field = "学习方式"
    try:
        arrangement = StudyPathRuntimeMixin.study_arrangement(app)
        preferences = arrangement.preferences
        if depth is not None:
            field = "假名深度"
            # This idempotent preset also repairs a pending queue if a previous
            # attempt committed the switches but stopped before updating it.
            app._practice_preferences = preferences.apply_kana_depth(depth)
            saved.append(field)
        if focus is not None:
            field = "学习重点"
            pending = getattr(app, "_orientation_restart", None)
            if pending and pending[0] is app.store and pending[1] == focus and preferences.focus() == focus:
                # FocusService skips an unchanged value. Finish its failed
                # post-commit step without changing the stored scope again.
                practice_round.restart(app.store, lane="main")
            else:
                app._orientation_restart = (app.store, focus)
                arrangement.focus.change(focus)
            app._orientation_restart = None
            saved.append(field)
        if orientation is not None:
            field = "学习方向"
            preferences.set_orientation(orientation)
    except Exception:
        prefix = "、".join(saved) + "已保存。" if saved else ""
        note = f"无法确认{field}是否已保存。"
        try:
            if field == "假名深度":
                actual = preferences.depth.preferences()
                app._practice_preferences = actual
                note = ("假名深度已保存，练习队列可能尚未更新。" if preferences.depth.level(actual) == depth
                        else "假名深度未保存。")
            elif field == "学习重点":
                if preferences.focus() == focus:
                    note = "学习重点已保存，练习安排可能尚未刷新。"
                else:
                    app._orientation_restart = None
                    note = "学习重点未保存。"
            elif field == "学习方向":
                note = ("学习方向已保存，确认尚未完成。" if preferences.chosen_orientation() == orientation
                        else "学习方向未保存。")
        except Exception:
            pass  # A failed read-back cannot tell us which write committed.
        app.alert(prefix + note + "请再点「确定」重试。")
        return
    if token is not None:
        app._orientation_confirmed = token
    if then is not None:
        then()
        return
    retained = app.back_stack.pages[-1] if app.back_stack.pages else None
    if retained is not None and retained.name == "practice_setup":
        app.back_stack.pop()
        app._view_key = None
        app.show_practice_setup()
        return
    app.go_back()
