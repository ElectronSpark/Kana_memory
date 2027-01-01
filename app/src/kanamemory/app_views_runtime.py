"""Shell runtime coordinator for browse, cards, progress/reset & settings.

Imports neither Toga nor ui_components nor app; page modules are imported at
call time. Read-only peek_* helpers never lazily attach attributes onto bare
mock/SimpleNamespace objects.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime
from typing import Any

from . import app_clock
from . import backup_activity
from . import home_counts
from . import ink_runtime as _ink_rt
from . import kana_practice_runtime as _kana_rt
from . import kanji_profiles as _kp
from .swipe_navigation import adjacent_ids
from .app_views import display as _display
from .app_views.model import (
    AppViewsRuntimeState,
    CardFilterUndo,
    CardsPageBinding,
    KanaPageBinding,
    SettingsPageBinding,
    WordsPageBinding,
)
from .app_views.service import (
    BrowseService,
    CardsViewService,
    PitchSettingsService,
    ProgressResetService,
)


def _error_message(exc: Exception) -> str:
    text = str(exc).strip()
    return text or exc.__class__.__name__


def peek_state(app: Any) -> AppViewsRuntimeState | None:
    return getattr(app, "_app_views_runtime", None)


def state(app: Any) -> AppViewsRuntimeState:
    current = peek_state(app)
    if current is None:
        current = AppViewsRuntimeState(
            model_message=getattr(app, "model_message", ""),
            model_request=getattr(app, "_model_request", 0),
            model_checking=bool(getattr(app, "_model_checking", False)),
            model_downloading=bool(getattr(app, "_model_downloading", False)),
            service_message=getattr(app, "service_message", "正在检查语音与手写服务…"),
            deleting_learning_data=bool(getattr(app, "_deleting_learning_data", False)),
        )
        app._app_views_runtime = current
    return current


def init_startup_state(app: Any) -> None:
    app._app_views_runtime = AppViewsRuntimeState()


def peek_kana_page(app: Any) -> KanaPageBinding | None:
    binding = getattr(app, "_kana_page", None)
    return binding if isinstance(binding, KanaPageBinding) else None


def bind_kana_page(app: Any, binding: KanaPageBinding) -> None:
    app._kana_page = binding


def peek_words_page(app: Any) -> WordsPageBinding | None:
    binding = getattr(app, "_words_page", None)
    return binding if isinstance(binding, WordsPageBinding) else None


def bind_words_page(app: Any, binding: WordsPageBinding) -> None:
    app._words_page = binding


def peek_cards_page(app: Any) -> CardsPageBinding | None:
    binding = getattr(app, "_cards_page", None)
    return binding if isinstance(binding, CardsPageBinding) else None


def bind_cards_page(app: Any, binding: CardsPageBinding) -> None:
    app._cards_page = binding


def peek_settings_page(app: Any) -> SettingsPageBinding | None:
    binding = getattr(app, "_settings_page", None)
    return binding if isinstance(binding, SettingsPageBinding) else None


def bind_settings_page(app: Any, binding: SettingsPageBinding) -> None:
    app._settings_page = binding


# --- Model / Service / Reset / Pitch Runtime Accessors ---


def model_message(app: Any) -> str:
    rt = peek_state(app)
    if rt is not None:
        return rt.model_message
    return getattr(app, "model_message", "")


def set_model_message(app: Any, value: str) -> None:
    state(app).model_message = value


def model_request(app: Any) -> int:
    rt = peek_state(app)
    if rt is not None:
        return rt.model_request
    return getattr(app, "_model_request", 0)


def model_checking(app: Any) -> bool:
    rt = peek_state(app)
    if rt is not None:
        return rt.model_checking
    return bool(getattr(app, "_model_checking", False))


def model_downloading(app: Any) -> bool:
    rt = peek_state(app)
    if rt is not None:
        return rt.model_downloading
    return bool(getattr(app, "_model_downloading", False))


def is_model_busy(app: Any) -> bool:
    return model_checking(app) or model_downloading(app)


def service_message(app: Any) -> str:
    rt = peek_state(app)
    if rt is not None:
        return rt.service_message
    return getattr(app, "service_message", "正在检查语音与手写服务…")


def set_service_message(app: Any, value: str) -> None:
    state(app).service_message = value


def is_deleting_learning_data(app: Any) -> bool:
    rt = peek_state(app)
    if rt is not None:
        return rt.deleting_learning_data
    return bool(getattr(app, "_deleting_learning_data", False))


def set_deleting_learning_data(app: Any, value: bool) -> None:
    state(app).deleting_learning_data = bool(value)


def register_pitch_view(app: Any, slot_ref: Any) -> None:
    rt = state(app)
    rt.pitch_views = [ref for ref in rt.pitch_views if ref() is not None]
    rt.pitch_views.append(slot_ref)


def pitch_preferences(app: Any) -> dict[str, bool]:
    return PitchSettingsService(getattr(app, "store", None)).preferences()


def change_pitch_display(app: Any, widget: Any = None) -> None:
    binding = peek_settings_page(app)
    contour_sw = binding.pitch_contour_switch if binding is not None else getattr(app, "pitch_contour_switch", None)
    number_sw = binding.pitch_number_switch if binding is not None else getattr(app, "pitch_number_switch", None)
    if app.page != "settings" or widget not in (contour_sw, number_sw):
        return
    PitchSettingsService(app.store).set_pitch_display(contour=bool(contour_sw.value), number=bool(number_sw.value))
    rt = peek_state(app)
    refs = tuple(rt.pitch_views) if rt is not None else tuple(getattr(app, "_pitch_views", ()))
    for reference in refs:
        view = reference()
        if view is not None:
            view._render_pitch()


def _sync_course_speech_status(app: Any) -> None:
    if getattr(app, "page", None) != "settings" or getattr(backup_activity.peek_state(app), "closing", False):
        return
    binding = peek_settings_page(app)
    if binding is None or binding.course_speech_status is None:
        return
    from . import speech_host
    from .app_views.ui.settings_pages import course_speech_status

    label = binding.course_speech_status
    text = course_speech_status(speech_host.installed(app))
    if label.text != text:
        # During backup the retained controls are hidden. Update them before
        # they are shown again, without redrawing the temporary busy page.
        label.text = text
        bridge = getattr(app, "_native_ui", None)
        if bridge is not None and not backup_activity.is_busy(app):
            bridge.request_refresh()


def sync_settings_message(app: Any) -> None:
    binding = peek_settings_page(app)
    label = binding.settings_message if binding is not None else getattr(app, "settings_message", None)
    if label is not None:
        label.text = service_message(app)
    if binding is not None and binding.course_speech_status is not None:
        from . import speech_host
        speech_host.notify_status(app)


def refresh_model_ui(app: Any, *, ink_pages: set[str], refresh_ink_action_fn: Any) -> None:
    if app.page == "settings":
        binding = peek_settings_page(app)
        panel = binding.model_panel if binding is not None else getattr(app, "model_panel", None)
        if panel is not None:
            panel.clear()
            panel.add(app.model_controls())
    elif app.page in ink_pages:
        panel = _ink_rt.model_panel(app)
        if panel is not None:
            panel.clear()
            panel.add(app.model_controls(compact=True))
        refresh_ink_action_fn()
    elif app.page == "practice_setup":
        app.refresh_practice_setup()


def build_model_controls(app: Any, *, compact: bool = False) -> Any:
    from .app_views.ui import settings_pages

    model = _display.build_model_controls_model(app.model_state, model_message(app), compact=compact)
    return settings_pages.build_model_controls(
        model,
        on_download=app.download_model,
        on_check=app.check_model,
    )


async def check_model(app: Any) -> None:
    rt = state(app)
    if rt.model_downloading or rt.model_checking:
        return
    rt.model_checking = True
    rt.model_request += 1
    request = rt.model_request
    app.model_state = "checking"
    rt.model_message = ""
    app.refresh_model_ui()
    try:
        status = await app.platform.model_status()
        if request == rt.model_request:
            app.model_state = status
    except asyncio.CancelledError:
        if request == rt.model_request:
            app.model_state = "error"
            rt.model_message = "检查已中断，请重新检查模型。"
        raise
    except Exception as exc:
        if request == rt.model_request:
            app.model_state = "error"
            rt.model_message = _error_message(exc)
    finally:
        rt.model_checking = False
        app.refresh_model_ui()


async def download_model(app: Any) -> None:
    rt = state(app)
    if rt.model_downloading or app.model_state in {"ready", "unavailable"}:
        return
    rt.model_downloading = True
    rt.model_request += 1
    app.model_state = "downloading"
    rt.model_message = ""
    app.refresh_model_ui()
    try:
        await app.platform.download_model()
        rt.model_message = "下载已完成，正在核验模型…"
        app.refresh_model_ui()
        app.model_state = await app.platform.model_status()
        if app.model_state != "ready":
            app.model_state = "error"
            rt.model_message = "模型尚未确认就绪，请重新检查；仍未就绪可重试下载。"
        else:
            rt.model_message = ""
    except asyncio.CancelledError:
        app.model_state = "error"
        rt.model_message = "等待已中断，下载可能仍在继续；请重新检查模型。"
        raise
    except Exception as exc:
        app.model_state = "error"
        rt.model_message = _error_message(exc)
    finally:
        rt.model_downloading = False
        app.refresh_model_ui()


async def refresh_services(app: Any, *, ink_pages: set[str]) -> None:
    set_service_message(app, "正在检查…")
    sync_settings_message(app)
    try:
        await app.platform.prepare_tts()
        set_service_message(app, app.platform.tts_detail)
    except Exception as exc:
        set_service_message(app, "声音检查失败：" + str(exc))
    if app.page == "settings":
        app.show_settings()
    elif app.page == "practice_setup":
        app.refresh_practice_setup()
    elif app.page in ink_pages:
        app.refresh_model_ui()


def build_settings_page(
    app: Any,
    *,
    pitch: dict[str, bool],
    version: str,
    build_date: str,
    sample_label_widget: Any,
    on_pitch_change: Any,
) -> Any:
    from .app_views.ui import settings_pages
    from . import speech_host

    binding = None
    pref = speech_host.preference(getattr(app, "store", None))

    def save_speech(enabled, teaching):
        if binding is None or peek_settings_page(app) is not binding or app.page != "settings":
            return False
        try:
            speech_host.save_preference(
                app, speech_host.SpeechPreference(enabled, "teaching" if teaching else "normal"))
        except Exception:
            app.alert("未能保存课程语音设置，请稍后重试。")
            return False
        return True

    chinese_voices = tuple(
        (language, title, app.platform.chinese_voice_status(language)["detail"])
        for language, title in (("cmn", "普通话"), ("yue", "香港粤语"))
    )
    model = _display.build_settings_page_model(
        service_message=service_message(app),
        pitch=pitch,
        chinese_voices=chinese_voices,
        version=version,
        build_date=build_date,
    )
    handles = settings_pages.build_settings_page(
        model,
        model_controls_widget=app.model_controls(),
        heading_builder=app.heading,
        note_builder=app.note,
        entry_card_builder=app.entry_card,
        sample_label_widget=sample_label_widget,
        on_pitch_change=on_pitch_change,
        on_free_ink=app.show_free_ink,
        on_install_tts=app.install_tts_data,
        on_refresh_services=app.refresh_services,
        on_open_tts_settings=app.open_tts_settings,
        on_speak_japanese=lambda w, **kw: app.speak_text("こんにちは"),
        on_speak_chinese=lambda lang: app.speak_chinese("你好", lang),
        on_export_backup=app.export_learning_backup,
        on_import_backup=app.import_learning_backup,
        on_convert_legacy=app.convert_legacy_learning_records,
        on_export_previous=app.export_previous_backup,
        on_delete_data=app.delete_learning_data,
        on_notices=app.show_notices,
        on_manage_records=getattr(app, "show_record_manager", None),
        prompt_controls=settings_pages.course_speech_controls(
            enabled=pref.enabled, teaching=pref.rate == "teaching",
            available=speech_host.installed(app), save=save_speech),
    )
    binding = handles.binding
    bind_settings_page(app, binding)
    # Resolve the current binding on each event. Never capture an old page.
    app._course_speech_status_changed = _sync_course_speech_status
    return handles


async def delete_learning_data(
    app: Any,
    *,
    dialog_builder: Any,
    cancel_practice_start_fn: Any,
) -> None:
    origin = app.page
    if origin not in {"settings", "learning_data"} or is_deleting_learning_data(app) or backup_activity.is_busy(app):
        return
    rt = state(app)
    rt.deleting_learning_data = True
    token = app._page_token
    try:
        confirmed = await app.main_window.dialog(dialog_builder())
        if not confirmed or app.page != origin or app._page_token != token or backup_activity.is_busy(app):
            return
        ProgressResetService(app.store, getattr(app, "repo", None)).clear_learning_data()
    except Exception as exc:
        app.alert("未能删除学习数据：" + _error_message(exc))
        return
    finally:
        rt.deleting_learning_data = False
    cancel_practice_start_fn()
    _ink_rt.bump_revision(app)
    app._audio_serial += 1
    app.platform.stop()
    _kana_rt.clear_session(app)
    _ink_rt.reset_strokes(app)
    app._preview_pending = None
    app._practice_context = False
    app.back_stack.pages.clear()
    if origin == "learning_data":
        app.show_learning_data()
    else:
        app.show_settings()
    app.back_stack.pages.clear()
    app.alert("学习数据已删除，可以重新开始学习。练习设置和已安装资源已保留。")


# --- Kana Browse ---


def cancel_kana_render_tasks(app: Any) -> None:
    rt = peek_state(app)
    tasks = list(rt.kana_render_tasks) if rt is not None else list(getattr(app, "_kana_render_tasks", ()))
    for task in tasks:
        task.cancel()


def build_kana_page(app: Any, *, large_table: bool) -> Any:
    from .app_views.ui import browse_pages

    model = _display.build_kana_browse_model(large_table=large_table)
    handles = browse_pages.build_kana_page(
        model,
        on_filter_change=app.refresh_kana,
        on_open_catalog=app.open_character_catalog,
    )
    bind_kana_page(app, handles.binding)
    return handles


def refresh_kana(
    app: Any,
    *,
    is_android: bool,
    table_rows_fn: Any,
    status_label_fn: Any,
) -> None:
    binding = peek_kana_page(app)
    grid = binding.kana_grid if binding is not None else getattr(app, "kana_grid", None)
    kana_filter = binding.kana_filter if binding is not None else getattr(app, "kana_filter", None)
    if grid is None or kana_filter is None:
        return
    items = BrowseService(app.repo).kana_items(kana_filter.value)
    grid.clear()
    task = getattr(grid, "_kana_render_task", None)
    if task:
        task.cancel()
    rows = table_rows_fn(items)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if not is_android or loop is None:
        grid.add(*rows)
        return
    grid.add(status_label_fn())

    async def render():
        children = []
        await asyncio.sleep(0.02)
        try:
            for child in rows:
                children.append(child)
                await asyncio.sleep(0)
            grid.clear()
            grid.add(*children)
            from .native_ui import request_refresh
            if peek_kana_page(app) is binding:
                request_refresh(app)
        except asyncio.CancelledError:
            return

    task = loop.create_task(render())
    grid._kana_render_task = task
    tasks = state(app).kana_render_tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)


# --- Words Browse ---


def build_words_page(app: Any) -> Any:
    from .app_views.ui import browse_pages

    model = _display.build_words_browse_model()
    handles = browse_pages.build_words_page(
        model,
        on_open_word_drill=app.show_word_drill_setup,
        on_search=app.reset_words,
        on_toggle_help=app.toggle_word_help,
        on_prev=lambda w, **kw: app.page_words(-1),
        on_next=lambda w, **kw: app.page_words(1),
        on_open_kanji_catalog=getattr(app, "show_character_catalog", None),
    )
    bind_words_page(app, handles.binding)
    return handles


def toggle_word_help(app: Any) -> None:
    binding = peek_words_page(app)
    word_help = binding.word_help if binding is not None else getattr(app, "word_help", None)
    if word_help is None:
        return
    if word_help.children:
        word_help.clear()
    else:
        word_help.add(app.note(_display.WORDS_HELP_NOTE))


def reset_words(app: Any) -> None:
    binding = peek_words_page(app)
    if binding is not None:
        bind_words_page(app, replace(binding, word_offset=0))
        app.refresh_words()
        return
    if not hasattr(app, "word_results"):
        return
    app.word_offset = 0
    app.refresh_words()


def page_words(app: Any, direction: int) -> None:
    binding = peek_words_page(app)
    page = binding if binding is not None else app
    drawn = getattr(page, "word_filter", None)
    if drawn is not None and drawn != (page.word_query.value or "", page.word_collection.value):
        reset_words(app)
        return
    if binding is not None:
        if direction > 0 and not binding.word_has_next:
            return
        bind_words_page(app, replace(binding, word_offset=max(0, binding.word_offset + 30 * direction)))
        app.refresh_words()
        return
    if direction > 0 and not app.word_has_next:
        return
    app.word_offset = max(0, app.word_offset + 30 * direction)
    app.refresh_words()


def refresh_words(app: Any, *, card_builder: Any, empty_label_fn: Any) -> None:
    binding = peek_words_page(app)
    if binding is not None:
        collection_val = binding.word_collection.value
        query_val = binding.word_query.value or ""
        offset = binding.word_offset
        prev_btn = binding.word_previous_button
        next_btn = binding.word_next_button
        results_box = binding.word_results
        page_label = binding.word_page_label
    else:
        collection_val = app.word_collection.value
        query_val = app.word_query.value or ""
        offset = app.word_offset
        prev_btn = app.word_previous_button
        next_btn = app.word_next_button
        results_box = app.word_results
        page_label = app.word_page_label

    result = BrowseService(app.repo).word_page(query=query_val, collection_label=collection_val, offset=offset)
    current_words, has_next = result["words"], result["has_next"]
    if binding is not None:
        bind_words_page(app, replace(binding, current_words=current_words, word_has_next=has_next,
                                     word_filter=(query_val, collection_val)))
    else:
        app.current_words, app.word_has_next = current_words, has_next
        app.word_filter = (query_val, collection_val)
    prev_btn.enabled = offset > 0
    next_btn.enabled = has_next
    cards = [card_builder(word) for word in current_words]
    if not cards:
        cards = [empty_label_fn()]
    results_box.clear()
    page_label.text = f"第 {offset // 30 + 1} 页 · 本页 {len(current_words)} 词"
    results_box.add(*cards)


# --- Cards & Progress & Notices ---


def build_cards_page(app: Any) -> Any:
    from .app_views.ui import cards_pages

    model = _display.build_cards_browse_model()
    handles = cards_pages.build_cards_page(
        model,
        note_builder=app.note,
        on_prev=lambda w, **kw: app.page_cards(-1),
        on_next=lambda w, **kw: app.page_cards(1),
    )
    bind_cards_page(app, handles.binding)
    handles.binding.weak_picker.on_change = lambda widget, **kw: app.refresh_cards(widget)
    u = cards_pages.u
    page = u.toga.TextInput(placeholder="页码", style=u.Pack(flex=1))

    def jump(*, last=False):
        from unicodedata import normalize
        from .card_management import CardManager
        current = peek_cards_page(app)
        if app.page != "cards" or current is None or current.card_query is not handles.binding.card_query:
            return
        number = normalize("NFKC", page.value or "").strip()
        if not last and not (number.isascii() and number.isdecimal() and len(number) <= 8):
            page.placeholder = "请输入数字页码"
            page.value = ""
            return
        refresh_cards(app, reset=False, card_manager_cls=CardManager,
                      destination="last" if last else max(1, int(number)))
        page.value = ""

    tools = u.row(page, u.button("跳转", lambda *_a, **_kw: jump()),
                  u.button("末页", lambda *_a, **_kw: jump(last=True)))
    return replace(handles, children=(*handles.children, tools))


def page_cards(app: Any, direction: int) -> None:
    if app.page != "cards":
        return
    binding = peek_cards_page(app)
    if binding is not None:
        bind_cards_page(app, replace(binding, card_offset=max(0, binding.card_offset + direction * 20)))
    else:
        app.card_offset = max(0, app.card_offset + direction * 20)
    app.refresh_cards(reset=False)


def refresh_cards(app: Any, widget: Any = None, *, reset: bool = True, card_manager_cls: Any, destination=None) -> None:
    if app.page != "cards":
        return
    binding = peek_cards_page(app)
    if binding is None:
        return
    from .card_management import WEAK_SOURCES
    controls = (binding.card_query, binding.card_state_picker, binding.weak_picker)
    if widget is not None and widget not in controls:
        return
    page_token = getattr(app, "_page_token", None)

    def filter_values():
        return tuple(getattr(control, "value", None) for control in controls)

    values = filter_values()
    undo = binding.filter_undo
    if undo and (undo.page_token != page_token or undo.expected != values):
        undo = None
    offset = 0 if reset else binding.card_offset
    if reset or undo is not binding.filter_undo:
        binding = replace(binding, card_offset=offset, filter_undo=undo)
        bind_cards_page(app, binding)
    service = CardsViewService(app.store, app.repo, card_manager_cls=card_manager_cls)
    filters = dict(
        query=binding.card_query.value or "",
        status_label=binding.card_state_picker.value,
        weakness=WEAK_SOURCES.get(getattr(binding.weak_picker, "value", None), "all"),
    )
    result = service.list_items(**filters, offset=offset, limit=20)
    last_offset = max(0, (result["total"] - 1) // 20 * 20)
    requested = (last_offset if destination == "last" else
                 (destination - 1) * 20 if destination is not None else offset)
    target = min(requested, last_offset)
    if target != offset:
        offset = target
        result = service.list_items(**filters, offset=offset, limit=20)
        binding = replace(binding, card_offset=offset)
        bind_cards_page(app, binding)
    from .app_views.ui import cards_pages

    entries = _display.build_card_list_entries(result["items"])

    def current_filters():
        return (app.page == "cards" and peek_cards_page(app) is binding
                and getattr(app, "_page_token", None) == page_token and filter_values() == values)

    def reset_filters(widget, **kw):
        if not current_filters():
            return
        bind_cards_page(app, replace(binding, filter_undo=None))
        binding.card_query.value = ""
        for picker in (binding.card_state_picker, binding.weak_picker):
            if picker is not None:
                picker.value = picker.items[0]
        refresh_cards(app, reset=True, card_manager_cls=card_manager_cls)

    def change_filter(index, value, next_undo):
        # Publish before assignment: pickers can refresh synchronously, text edits later.
        pending = replace(binding, filter_undo=next_undo)
        bind_cards_page(app, pending)
        controls[index].value = value
        if app.page == "cards" and peek_cards_page(app) is pending:
            app.refresh_cards(reset=True)

    def relax_filter(key):
        if not current_filters():
            return
        index = ("query", "status", "weakness").index(key)
        default = "" if index == 0 else controls[index].items[0]
        expected = values[:index] + (default,) + values[index + 1:]
        change_filter(index, default, CardFilterUndo(page_token, index, values[index], expected))

    def undo_filter(widget=None, **kw):
        if undo and current_filters():
            change_filter(undo.index, undo.previous, None)

    cards_pages.apply_cards_refresh(
        binding,
        entries,
        total=result["total"],
        offset=offset,
        has_next=result["has_next"],
        entry_card_builder=app.entry_card,
        on_open_detail=app.show_card_detail,
        on_reset=reset_filters,
        on_relax=relax_filter,
        on_undo=undo_filter if undo else None,
    )


def format_local_due(value: str | None) -> str:
    return app_clock.localize(datetime.fromisoformat(value)).strftime("%m-%d %H:%M") if value else "尚未安排"


def build_card_detail_page(app: Any, content_id: str, *, card_manager_cls: Any) -> tuple[Any, ...] | None:
    item = CardsViewService(app.store, app.repo, card_manager_cls=card_manager_cls).detail(content_id)
    if not item:
        app.alert("未找到这条记忆内容。")
        return None
    from .app_views.ui import cards_pages

    model = _display.build_card_detail_model(item, format_due=format_local_due, content_id=content_id)
    return cards_pages.build_card_detail_page(
        model,
        note_builder=app.note,
        heading_builder=app.heading,
        entry_card_builder=app.entry_card,
        on_change_status=lambda action: app.change_card_status(content_id, action),
        on_open_content=lambda: (
            app.show_kana_detail(content_id) if model.kind == "kana" else app.show_word_detail(content_id)
        ),
    )


def change_card_status(app: Any, content_id: str, action: str, *, card_manager_cls: Any, render_detail_fn: Any) -> None:
    if app.page != "card_detail":
        return
    CardsViewService(app.store, app.repo, card_manager_cls=card_manager_cls).set_status(content_id, action)
    render_detail_fn(content_id)


def build_progress_page(app: Any, *, progress_rows: list[Any], event_row_builder: Any, current,
                        native_parts=None) -> tuple[Any, ...]:
    svc = ProgressResetService(app.store, app.repo)
    stats = svc.stats()
    events = svc.recent_kana_events(limit=20)
    h = home_counts
    model = _display.build_progress_page_model(
        has_course_store=getattr(app, "learning_store", None) is not None,
        course_heading=h.RECORDS_COURSE_HEADING,
        course_button_text=h.RECORDS_COURSE_BUTTON,
        kana_heading=h.RECORDS_KANA_HEADING,
        kana_lines=h.kana_record_lines(stats),
        recent_heading=h.RECORDS_KANA_RECENT_HEADING,
        events=events,
        empty_text=h.RECORDS_KANA_EMPTY,
    )
    from .app_views.ui import cards_pages

    browse = getattr(app, "show_records_browse", None)
    shortcuts = ()
    records = None

    def reading_week():
        return records.reading_week_detail() if records is not None and current() else None

    def integrity_check():
        if not current():
            return None
        from sqlite3 import DatabaseError
        from .diagnostic_events import error_events
        try:
            repeated, checkpoints, course = app.store.queries.learning_integrity_counts()
        except DatabaseError:
            return ("暂时无法读取记录，请关闭检查后再试。",)
        blocked = sum(row["count"] for row in error_events() if row["operation"] == "paused_answer_blocked")
        lines = [f"同一题位重复计分 {repeated} 处 · 练习进度位置异常 {checkpoints} 处 · 课程结算引用异常 {course} 处。",
                 f"自打开应用以来，已阻止提交暂停中的课程题 {blocked} 次。"]
        if repeated or checkpoints or course:
            lines.append("请先关闭正在试用的练习选项，再通过反馈说明出现问题的页面和操作顺序。")
        return tuple(lines)

    if model.has_course_store and callable(browse):
        from .browse_bank_runtime import records_browse_service
        records = records_browse_service(app)
        shortcuts = records.check_shortcuts()

    def open_check(name):
        if current():
            browse(active_tab="course", query="", status_filter=name, offset=0)

    return cards_pages.build_progress_page(
        model,
        progress_rows=progress_rows,
        heading_builder=app.heading,
        note_builder=app.note,
        event_row_builder=event_row_builder,
        on_open_course_records=app.show_learning_records,
        on_open_cards=app.show_cards,
        on_open_records_browse=browse,
        course_checks=shortcuts,
        on_reading_week=reading_week if records is not None else None,
        on_integrity_check=integrity_check,
        on_open_check=open_check,
        on_manage_records=getattr(app, "show_record_manager", None),
        native_parts=native_parts,
    )


def build_notices_page(app: Any, text: str, page: int) -> tuple[Any, ...]:
    from .app_views.ui import browse_pages

    model = _display.build_notices_page_model(text, page)
    pages = max(1, (len(text) + 4999) // 5000)
    clamped = max(0, min(page, pages - 1))
    return browse_pages.build_notices_page(
        model,
        on_prev=lambda w, **kw: app.show_notices(page=clamped - 1),
        on_next=lambda w, **kw: app.show_notices(page=clamped + 1),
    )


# --- Kanji Catalog, Kanji Detail & Word Script Supplement ---


def kanji_browse_characters(app: Any) -> tuple[str, ...]:
    rt = peek_state(app)
    return rt.kanji_browse_characters if rt is not None else ()


def set_kanji_browse_characters(app: Any, characters: Any) -> None:
    state(app).kanji_browse_characters = tuple(str(ch) for ch in (characters or ()) if ch)


def kanji_catalog_state(app: Any) -> dict[str, Any]:
    rt = peek_state(app)
    return dict(rt.kanji_catalog_state) if rt is not None else {}


def set_kanji_catalog_state(app: Any, *, scope: str, category: str, query: str, offset: int,
                            include_notes: bool = False) -> None:
    state(app).kanji_catalog_state = {
        "scope": scope,
        "category": category,
        "query": query,
        "offset": offset,
        "include_notes": include_notes,
    }


def build_word_script_supplement_widgets(app: Any, written_form: str | None) -> tuple[Any, ...]:
    """Return dual-script replacement card + per-kanji jump buttons for a kanji word, or ``()``."""
    model = _display.build_word_script_supplement_model(written_form)
    if model is None:
        return ()
    from .app_views.ui import kanji_pages

    def open_kanji(character: str) -> None:
        set_kanji_browse_characters(app, model.kanji_characters)
        app.show_character_readings(character)

    return kanji_pages.build_word_script_supplement_card(model, on_open_kanji=open_kanji)


def build_kanji_catalog_page(
    app: Any,
    *,
    scope: str | None = None,
    category: str | None = None,
    query: str | None = None,
    offset: int = 0,
    include_notes: bool | None = None,
) -> tuple[Any, Any]:
    """Build the unified Kanji catalog page and return ``(model, handles)``."""
    from .app_views.ui import kanji_pages

    saved = kanji_catalog_state(app)
    active_scope = scope if scope is not None else str(saved.get("scope") or _kp.SCOPE_COURSE)
    active_category = category if category is not None else str(saved.get("category") or _kp.CATEGORY_ALL)
    active_query = query if query is not None else str(saved.get("query") or "")
    has_filter = scope is not None or category is not None or query is not None or include_notes is not None
    active_offset = int(offset) if has_filter or offset else int(saved.get("offset") or 0)
    active_notes = saved.get("include_notes") is True if include_notes is None else include_notes

    repo = getattr(app, "repo", None)
    hist_fn = getattr(repo, "historical_character_ids", None) or getattr(repo, "historical_characters", None)
    historical_chars = tuple(hist_fn()) if callable(hist_fn) else ()

    model = _display.build_kanji_catalog_model(
        scope=active_scope,
        category=active_category,
        query=active_query,
        offset=active_offset,
        historical_chars=historical_chars,
        include_notes=active_notes,
    )
    set_kanji_catalog_state(
        app,
        scope=model.scope,
        category=model.category,
        query=model.query,
        offset=model.offset,
        include_notes=model.include_notes,
    )
    set_kanji_browse_characters(app, model.matched_characters)

    def select_scope(new_scope: str) -> None:
        app.show_character_catalog(scope=new_scope, category=_kp.CATEGORY_ALL, query=model.query, offset=0)

    def apply_filter(new_query: str, new_category: str) -> None:
        app.show_character_catalog(scope=model.scope, category=new_category, query=new_query, offset=0,
                                   include_notes=model.include_notes and new_query.strip() == model.query)

    def open_kanji(character: str) -> None:
        set_kanji_browse_characters(app, model.matched_characters)
        app.show_character_readings(character)

    def move_page(new_offset: int) -> None:
        app.show_character_catalog(scope=model.scope, category=model.category, query=model.query, offset=new_offset)

    def toggle_notes(show_notes: bool) -> None:
        app.show_character_catalog(scope=model.scope, category=model.category, query=model.query,
                                   offset=0, include_notes=show_notes)

    handles = kanji_pages.build_kanji_catalog_page(
        model,
        on_select_scope=select_scope,
        on_filter=apply_filter,
        on_open_kanji=open_kanji,
        on_page_move=move_page,
        on_toggle_notes=toggle_notes,
    )
    return model, handles


def build_kanji_detail_sections(
    app: Any,
    character: str,
    *,
    on_move_character: Any | None = None,
) -> tuple[Any, tuple[Any, ...], tuple[Any, ...]]:
    """Build top & bottom sections for the unified kanji detail screen; returns ``(model, top, bottom)``."""
    from .app_views.ui import kanji_pages

    sequence = kanji_browse_characters(app)
    idx, total, prev_ch, next_ch = adjacent_ids(sequence, character)
    pos_line = f"第 {idx + 1} / {total} 字 · 可左右滑动切换" if idx >= 0 and total > 1 else None
    model = _display.build_kanji_detail_model(
        character,
        position_line=pos_line,
        previous_character=prev_ch,
        next_character=next_ch,
    )
    top, bottom = kanji_pages.build_kanji_detail_sections(
        model,
        on_open_course_word=lambda cid: app.show_learning_detail(cid),
        on_open_lexicon_word=lambda wid: app.show_word_detail(wid),
        on_move_character=on_move_character if (prev_ch is not None or next_ch is not None) else None,
    )
    return model, top, bottom
