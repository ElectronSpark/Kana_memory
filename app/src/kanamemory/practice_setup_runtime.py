"""Shell runtime coordinator for practice_setup and word_drill_setup.

Imports neither Toga nor ui_components nor app; page modules are imported at
call time. Read-only peek_* helpers never lazily attach attributes onto bare
mock/SimpleNamespace objects.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

from . import kana_practice_runtime as _kana_rt
from .practice_preferences import (
    ALL_MIXED_KINDS,
    DEFAULT_MIXED_KINDS,
    HANDWRITING_PRACTICE_KINDS,
    LISTENING_PRACTICE_KINDS,
    MIXED_PRACTICE_KINDS,
    PRACTICE_BATCHES,
    PRACTICE_COUNTS,
    PRACTICE_KINDS,
    PRACTICE_SCOPES,
    PRACTICE_SCHEDULES,
    PRACTICE_SCRIPTS,
    PRACTICE_WORD_COLLECTIONS,
    WORD_DRILL_SCRIPTS,
    WORD_PRACTICE_KINDS,
    WORD_TABLES,
    practice_number,
)
from .practice_setup import display as _display
from .practice_setup.model import (
    PracticeSetupPageBinding,
    PracticeSetupRuntimeState,
    WordDrillPageBinding,
)
from .practice_setup.service import PracticeSetupService, WordDrillSetupService
from .word_romaji_practice import WORD_DRILL_DIRECTIONS, WORD_ROMAJI_COLLECTIONS


def _error_message(exc: Exception) -> str:
    text = str(exc).strip()
    return text or exc.__class__.__name__


def peek_state(app: Any) -> PracticeSetupRuntimeState | None:
    return getattr(app, "_practice_setup_runtime", None)


def state(app: Any) -> PracticeSetupRuntimeState:
    current = peek_state(app)
    if current is None:
        current = PracticeSetupRuntimeState()
        app._practice_setup_runtime = current
    return current


def peek_word_drill_page(app: Any) -> WordDrillPageBinding | None:
    binding = getattr(app, "_word_drill_page", None)
    return binding if isinstance(binding, WordDrillPageBinding) else None


def bind_word_drill_page(app: Any, binding: WordDrillPageBinding) -> None:
    app._word_drill_page = binding


def peek_practice_setup_page(app: Any) -> PracticeSetupPageBinding | None:
    binding = getattr(app, "_practice_setup_page", None)
    return binding if isinstance(binding, PracticeSetupPageBinding) else None


def bind_practice_setup_page(app: Any, binding: PracticeSetupPageBinding) -> None:
    app._practice_setup_page = binding


def is_starting(app: Any) -> bool:
    rt = peek_state(app)
    if rt is not None and rt.starting:
        return True
    return bool(getattr(app, "_starting_practice", False))


def start_token(app: Any) -> Any:
    rt = peek_state(app)
    if rt is not None and rt.start_token is not None:
        return rt.start_token
    return getattr(app, "_practice_start_token", None)


def start_task(app: Any) -> Any:
    rt = peek_state(app)
    if rt is not None and rt.start_task is not None:
        return rt.start_task
    return getattr(app, "_practice_start_task", None)


def set_starting(app: Any, value: bool) -> None:
    state(app).starting = bool(value)


def cancel_practice_start(app: Any) -> None:
    rt = peek_state(app)
    task = None
    if rt is not None:
        rt.start_token = None
        rt.starting = False
        task = rt.start_task
        rt.start_task = None
    if hasattr(app, "_practice_start_token"):
        app._practice_start_token = None
    if hasattr(app, "_starting_practice"):
        app._starting_practice = False
    legacy_task = getattr(app, "_practice_start_task", None)
    if hasattr(app, "_practice_start_task"):
        app._practice_start_task = None
    for candidate in (task, legacy_task):
        if candidate and not candidate.done():
            candidate.cancel()


def clear_scope_inventory_cache(app: Any) -> None:
    rt = peek_state(app)
    if rt is not None:
        rt.scope_inventory_cache = {}


def clear_replace_slot(app: Any) -> None:
    binding = peek_practice_setup_page(app)
    if binding is not None:
        binding.practice_replace_slot.clear()
        return
    slot = getattr(app, "practice_replace_slot", None)
    if slot is not None:
        slot.clear()


def word_drill_summary_label(app: Any) -> Any:
    binding = peek_word_drill_page(app)
    if binding is not None:
        return binding.summary
    return getattr(app, "word_drill_summary", None)


def practice_count_summary_label(app: Any) -> Any:
    binding = peek_practice_setup_page(app)
    if binding is not None:
        return binding.practice_count_summary
    return getattr(app, "practice_count_summary", None)


def word_drill_service(app: Any) -> WordDrillSetupService:
    return WordDrillSetupService(app.store, getattr(app, "repo", None))


def practice_service(app: Any) -> PracticeSetupService:
    return PracticeSetupService(app.store, getattr(app, "repo", None))


def load_initial_preferences(app: Any) -> dict[str, Any]:
    return practice_service(app).load_initial_preferences()


def activate_practice_lane(app: Any, lane: str) -> bool:
    svc = practice_service(app)
    if svc.practice_lane() == lane:
        return True
    if app._checkpoint() is False:
        return False
    svc.set_practice_lane(lane)
    return True


def set_practice_lane(app: Any, lane: str) -> None:
    practice_service(app).set_practice_lane(lane)


def open_home_word_drill(
    app: Any,
    *,
    remaining_fn: Any,
    needs_update_fn: Any,
) -> None:
    if app.page != "home":
        return
    pending = word_drill_service(app).load_progress(lane="word_romaji")
    if remaining_fn(pending) or needs_update_fn(pending):
        app.resume_word_drill()
    else:
        app.show_word_drill_setup()


# --- Word Drill Setup ---


def word_drill_config(app: Any) -> dict[str, Any]:
    binding = peek_word_drill_page(app)
    if binding is not None:
        count_val = binding.count_input.value
        script_val = binding.script_picker.value
        collection_val = binding.collection_picker.value
        keyboard_val = binding.keyboard_picker.value
        direction_val = binding.direction_picker.value
    else:
        count_val = app.word_drill_count_input.value
        script_val = app.word_drill_script_picker.value
        collection_val = app.word_drill_collection_picker.value
        keyboard_val = app.word_drill_keyboard_picker.value
        direction_val = app.word_drill_direction_picker.value
    return dict(
        limit=practice_number(count_val, "单词数"),
        script=WORD_DRILL_SCRIPTS[script_val],
        word_collection=WORD_ROMAJI_COLLECTIONS[collection_val],
        word_table=WORD_TABLES[keyboard_val],
        word_direction=WORD_DRILL_DIRECTIONS[direction_val],
    )


def build_word_drill_page(app: Any, *, is_android: bool, on_start: Any, on_resume: Any) -> Any:
    from .practice_setup.ui import word_drill_pages

    prefs = word_drill_service(app).load_preferences()
    model = _display.build_word_drill_form_model(
        prefs,
        directions=WORD_DRILL_DIRECTIONS,
        scripts=WORD_DRILL_SCRIPTS,
        collections=WORD_ROMAJI_COLLECTIONS,
        keyboards=WORD_TABLES,
        is_android=is_android,
    )
    handles = word_drill_pages.build_word_drill_setup_page(
        model,
        note_builder=app.note,
        on_start=on_start,
        on_resume=on_resume,
    )
    bind_word_drill_page(app, handles.binding)
    return handles


def refresh_word_drill_setup(
    app: Any,
    *,
    remaining_fn: Any,
    needs_update_fn: Any,
    config_fn: Any,
) -> None:
    if app.page != "word_drill_setup":
        return
    binding = peek_word_drill_page(app)
    if binding is None:
        return
    svc = word_drill_service(app)
    svc.save_preferences(
        dict(
            count=binding.count_input.value,
            script=binding.script_picker.value,
            collection=binding.collection_picker.value,
            keyboard=binding.keyboard_picker.value,
            direction=binding.direction_picker.value,
        )
    )
    pending = svc.load_progress(lane="word_romaji")
    count = remaining_fn(pending)
    needs_update = needs_update_fn(pending)
    limit = None
    pool_counts = None
    error_text = None
    try:
        config = config_fn()
        limit = config["limit"]
        key = (config["script"], config["word_collection"], config["word_direction"])
        cache = state(app).word_drill_pool_cache
        pool_counts = svc.preview_pool(cache, key, pending)
    except (ValueError, TypeError, KeyError) as exc:
        error_text = str(exc)

    from .practice_setup.ui import word_drill_pages

    model = _display.build_word_drill_refresh_model(
        direction=binding.direction_picker.value,
        count_remaining=count,
        needs_update=needs_update,
        limit=limit,
        pool_counts=pool_counts,
        error_text=error_text,
        starting=is_starting(app),
    )
    word_drill_pages.apply_word_drill_refresh(binding, model)


async def start_word_drill(
    app: Any,
    *,
    config_fn: Any,
    activate_lane_fn: Any,
    reconcile_fn: Any,
    build_word_romaji_drill_fn: Any,
    build_in_background_fn: Any,
    study_revision_fn: Any,
    randbits_fn: Any,
    practice_pages: set[str],
) -> None:
    if is_starting(app) or app.page != "word_drill_setup":
        return
    try:
        config = config_fn()
    except (ValueError, TypeError, KeyError) as exc:
        app.alert(str(exc))
        return
    binding = peek_word_drill_page(app)
    rt = state(app)
    rt.starting = True
    token, start_tok = app._page_token, object()
    rt.start_token = start_tok
    rt.start_task = asyncio.current_task()
    if binding is not None:
        binding.start_button.enabled = False
        binding.start_button.text = "正在准备…"
    try:
        if activate_lane_fn("word_romaji") is False:
            return
        if reconcile_fn() is False:
            return
        svc = word_drill_service(app)
        pending = svc.load_progress()
        session_id = pending["session_id"] if pending else None
        append_token = svc.session_append_token(session_id) if session_id else None
        seed = randbits_fn(32)
        options = dict(config, seed=seed)
        prepared = None
        if svc.can_build_in_background():
            revision = svc.study_revision(study_revision_fn)
            questions, prepared = await svc.build_in_background(
                build_word_romaji_drill_fn,
                options,
                build_in_background_fn=build_in_background_fn,
            )
            if (
                app.page != "word_drill_setup"
                or app._page_token != token
                or getattr(app, "_leave_confirmation_active", False)
                or config_fn() != config
                or revision != svc.study_revision(study_revision_fn)
            ):
                return
        else:
            questions = svc.build_sync(build_word_romaji_drill_fn, options)
        if not questions:
            app.alert("当前范围的拼写已在本组中。可继续原练习，或调整词汇范围。")
            return
        new_sid = svc.commit_session(
            session_id=session_id,
            append_token=append_token,
            questions=questions,
            prepared=prepared,
            seed=seed,
        )
        if session_id:
            app.back_stack.discard(practice_pages)
            app.resume_practice(preserve_audio=True)
        else:
            _kana_rt.start_new_session(
                app,
                session_id=new_sid,
                questions=questions,
                script=questions[0].script,
                research_enabled=True,
                use_full_keyboard=config["word_table"] == "full",
            )
            app.back_stack.discard(practice_pages)
            app.show_question()
    except Exception as exc:
        if app.page == "word_drill_setup" and app._page_token == token:
            app.alert("无法准备单词拼写：" + _error_message(exc))
    finally:
        if rt.start_token is start_tok:
            rt.starting = False
            rt.start_task = None
            if app.page == "word_drill_setup":
                app.refresh_word_drill_setup()


# --- Practice Setup ---


def build_practice_setup_page(
    app: Any,
    *,
    temporary_preferences: dict[str, Any] | None,
    is_android: bool,
    kana_depth_button: str,
    on_start: Any,
    on_orientation: Any,
) -> Any:
    from .practice_setup.ui import practice_pages

    preferences = (
        temporary_preferences
        if temporary_preferences is not None
        else getattr(
            app,
            "_practice_preferences",
            {
                "kind": "综合自适应练习",
                "script": "平假名与片假名（逐题分开）",
                "word_table": "部分假名（较容易）",
                "research": False,
            },
        )
    )
    temporary = temporary_preferences is not None
    state(app).scope_inventory_cache = {}
    model = _display.build_practice_setup_form_model(
        preferences,
        temporary=temporary,
        is_android=is_android,
        kana_depth_button=kana_depth_button,
    )
    handles = practice_pages.build_practice_setup_page(
        model,
        preferences=dict(preferences),
        note_builder=app.note,
        entry_card_builder=app.entry_card,
        on_start=on_start,
        on_orientation=on_orientation,
    )
    bind_practice_setup_page(app, handles.binding)
    return handles


def practice_setup_preferences(app: Any) -> dict[str, Any]:
    binding = peek_practice_setup_page(app)
    if binding is not None:
        return binding.preferences
    return getattr(app, "_practice_setup_preferences", getattr(app, "_practice_preferences", {}))


def practice_setup_temporary(app: Any) -> bool:
    binding = peek_practice_setup_page(app)
    if binding is not None:
        return binding.temporary
    return bool(getattr(app, "_practice_setup_temporary", False))


def practice_kinds(app: Any) -> tuple[str, ...]:
    binding = peek_practice_setup_page(app)
    if binding is not None:
        kind = PRACTICE_KINDS[binding.kind_picker.value]
        switches = binding.mixed_kind_switches
    else:
        kind = PRACTICE_KINDS[app.kind_picker.value]
        switches = app.mixed_kind_switches
    return (
        tuple(item for item in MIXED_PRACTICE_KINDS[kind] if switches[item].value)
        if kind in MIXED_PRACTICE_KINDS
        else (kind,)
    )


def practice_config(app: Any) -> tuple[Any, ...]:
    binding = peek_practice_setup_page(app)
    kinds = app._practice_kinds()
    has_words = any(item in WORD_PRACTICE_KINDS for item in kinds)
    has_kana = any(item not in WORD_PRACTICE_KINDS for item in kinds)
    if binding is not None:
        kind = PRACTICE_KINDS[binding.kind_picker.value]
        script = PRACTICE_SCRIPTS[binding.script_picker.value]
        research_val = binding.research_switch.value
        word_table_val = binding.word_table_picker.value
        scope_switches = binding.scope_switches
        count_val = binding.count_picker.value
        custom_val = binding.custom_count_input.value
    else:
        kind = PRACTICE_KINDS[app.kind_picker.value]
        script = PRACTICE_SCRIPTS[app.script_picker.value]
        research_val = app.research_switch.value
        word_table_val = app.word_table_picker.value
        scope_switches = app.scope_switches
        count_val = app.count_picker.value
        custom_val = app.custom_count_input.value
    return (
        kind,
        script,
        has_words and research_val,
        WORD_TABLES[word_table_val] if has_words else "partial",
        None
        if not has_kana
        else tuple(
            category
            for title, categories in PRACTICE_SCOPES.items()
            if scope_switches[title].value
            for category in categories
        ),
        practice_number(custom_val, "本批记忆个数") if count_val == "自定义" else PRACTICE_COUNTS[count_val],
    )


def practice_new_only(app: Any) -> bool:
    binding = peek_practice_setup_page(app)
    batch_val = binding.batch_picker.value if binding is not None else app.batch_picker.value
    return PRACTICE_BATCHES[batch_val]


def practice_schedule_mode(app: Any) -> str:
    binding = peek_practice_setup_page(app)
    picker = binding.schedule_picker if binding is not None else getattr(app, "schedule_picker", None)
    return PRACTICE_SCHEDULES.get(picker.value, "reinforce") if picker is not None else "reinforce"


def practice_rounds(app: Any) -> int:
    if app._practice_schedule_mode() == "spaced":
        return 1
    binding = peek_practice_setup_page(app)
    val = binding.rounds_input.value if binding is not None else app.rounds_input.value
    return practice_number(val, "每种题型重复轮数")


def practice_word_collection(app: Any) -> str | None:
    if not any(kind in WORD_PRACTICE_KINDS for kind in app._practice_kinds()):
        return None
    binding = peek_practice_setup_page(app)
    val = (
        binding.practice_word_collection_picker.value
        if binding is not None
        else app.practice_word_collection_picker.value
    )
    return PRACTICE_WORD_COLLECTIONS[val]


def practice_available_kinds(app: Any, kinds: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        kind
        for kind in kinds
        if (kind not in HANDWRITING_PRACTICE_KINDS or app.model_state == "ready")
        and (kind not in LISTENING_PRACTICE_KINDS or app.platform.tts_ready)
    )


def practice_plan_summary(app: Any, config: tuple[Any, ...], *, plan_counts_fn: Any) -> dict[str, Any]:
    return practice_service(app).plan_summary(
        config,
        kinds=app._practice_kinds(),
        rounds=app._practice_rounds(),
        schedule_mode=app._practice_schedule_mode(),
        handwriting_available=app.model_state == "ready",
        audio_available=bool(app.platform.tts_ready),
        word_collection=app._practice_word_collection(),
        new_only=app._practice_new_only(),
        plan_counts_fn=plan_counts_fn,
    )


def enable_mixed_practice(app: Any) -> None:
    if app.page != "practice_setup":
        return
    binding = peek_practice_setup_page(app)
    if binding is None:
        return
    binding.kind_picker.value = "综合自适应练习"
    for kind, control in binding.mixed_kind_switches.items():
        control.value = kind in DEFAULT_MIXED_KINDS
    app.refresh_practice_setup(binding.kind_picker)


def _prepare_setup_queue(app: Any, *, notify: bool = False, recheck: bool = False) -> bool:
    """An interrupted exit from extra practice may leave a marked main batch."""
    if getattr(app.store, "practice_lane", "main") != "main":
        return True
    from .extra_practice_runtime import end_left_early_batch

    try:
        ended = end_left_early_batch(app, recheck=notify or recheck)
    except Exception:
        message = "暂时无法核对上次加练的题目，请稍后重试。"
        clear_replace_slot(app)
        binding = peek_practice_setup_page(app)
        if binding is not None:
            binding.practice_start_button.text = "重试"
            binding.practice_start_button.enabled = not is_starting(app)
            binding.practice_count_summary.text = message
            binding.batch_hint.text = message
        if notify:
            app.alert(message)
        return False
    if ended is not None:
        clear_replace_slot(app)
        clear_scope_inventory_cache(app)
    return True


def refresh_practice_setup(
    app: Any,
    widget: Any = None,
    *,
    kana_scope_inventory_fn: Any,
    available_kinds_fn: Any,
    on_enable_mixed: Any,
) -> None:
    if app.page != "practice_setup":
        return
    binding = peek_practice_setup_page(app)
    if binding is None:
        return
    all_controls = (
        binding.kind_picker,
        binding.script_picker,
        binding.word_table_picker,
        binding.practice_word_collection_picker,
        binding.research_switch,
        binding.count_picker,
        binding.custom_count_input,
        binding.batch_picker,
        binding.rounds_input,
        binding.schedule_picker,
        *binding.mixed_kind_switches.values(),
        *binding.scope_switches.values(),
    )
    if widget is not None and widget not in all_controls:
        return
    if widget is not None:
        binding.practice_replace_slot.clear()

    previous_preferences = binding.preferences
    old_custom_count = previous_preferences.get("custom_count", "10")
    try:
        custom_count = str(practice_number(binding.custom_count_input.value, "本批记忆个数"))
    except ValueError:
        custom_count = old_custom_count
    try:
        rounds = str(practice_number(binding.rounds_input.value, "每种题型重复轮数"))
    except ValueError:
        rounds = previous_preferences.get("rounds", "1")

    preferences = {
        "kind": binding.kind_picker.value,
        "script": binding.script_picker.value,
        "word_table": binding.word_table_picker.value,
        "research": binding.research_switch.value,
        "scopes": tuple(title for title, control in binding.scope_switches.items() if control.value),
        "count": binding.count_picker.value,
        "custom_count": custom_count,
        "word_collection": binding.practice_word_collection_picker.value,
        "batch": binding.batch_picker.value,
        "rounds": rounds,
        "mixed_kinds": [kind for kind in ALL_MIXED_KINDS if binding.mixed_kind_switches[kind].value],
        "schedule": binding.schedule_picker.value,
        "question_plan_version": 2,
        "listening_handwriting_opt_in_version": 1,
    }
    binding = replace(binding, preferences=preferences)
    bind_practice_setup_page(app, binding)
    temporary = binding.temporary
    if not temporary:
        app._practice_preferences = preferences

    if not _prepare_setup_queue(app, recheck=widget is not None or app._practice_new_only()):
        return
    svc = practice_service(app)
    svc.save_kind_switches(
        preferences,
        regular_preferences=getattr(app, "_practice_preferences", {}),
        persist=not temporary,
        update_queue=widget is binding.kind_picker
        or any(widget is control for control in binding.mixed_kind_switches.values()),
    )

    spaced = app._practice_schedule_mode() == "spaced"
    custom = binding.count_picker.value == "自定义"
    number_error = None
    try:
        app._practice_config()
        app._practice_rounds()
    except (ValueError, TypeError) as exc:
        number_error = str(exc)

    kind = PRACTICE_KINDS[binding.kind_picker.value]
    kinds = app._practice_kinds()
    available_kinds = available_kinds_fn(kinds)
    new_only = app._practice_new_only()
    pending = svc.load_progress() if new_only else None
    appending = isinstance(pending, dict)
    research = binding.research_switch.value
    categories = tuple(
        category
        for title, values in PRACTICE_SCOPES.items()
        if binding.scope_switches[title].value
        for category in values
    )
    show_words = any(item in WORD_PRACTICE_KINDS for item in kinds)
    show_kana = any(item not in WORD_PRACTICE_KINDS for item in kinds)

    scope_inv = None
    if show_kana:
        script = PRACTICE_SCRIPTS[binding.script_picker.value]
        cache = state(app).scope_inventory_cache
        if script not in cache:
            cache[script] = svc.scope_inventory(script, inventory_fn=kana_scope_inventory_fn)
        scope_inv = cache[script]

    approved_count = svc.approved_word_count() if (show_words and not research) else 1

    plan_counts = None
    plan_error = None
    appending_remaining = 0
    missing_word_candidates = False
    try:
        if number_error or not kinds:
            raise ValueError(number_error or "请至少选择一种提问方式。")
        plan_counts = app.practice_plan_summary(app._practice_config())
        if appending:
            from .kana_question_policy import question_allowed

            appending_remaining = sum(
                question.kind in kinds and question_allowed(question)
                for question in pending["questions"][pending["question_index"] :]
            )
        if not plan_counts["total"]:
            collection = app._practice_word_collection() if show_words else None
            if show_words and not research and collection and not svc.has_practice_word_candidates(collection):
                missing_word_candidates = True
    except Exception as exc:
        plan_error = _error_message(exc)

    from .practice_setup.ui import practice_pages

    view_model = _display.build_practice_refresh_model(
        kind=kind,
        kinds=kinds,
        available_kinds=available_kinds,
        spaced=spaced,
        custom_count_visible=custom,
        new_only=new_only,
        appending=appending,
        research=research,
        categories=categories,
        script_title=binding.script_picker.value,
        number_error=number_error,
        scope_inventory=scope_inv,
        audio_ready=bool(app.platform.tts_ready),
        approved_word_count=approved_count,
        plan_counts=plan_counts,
        plan_error=plan_error,
        appending_remaining=appending_remaining,
        missing_word_candidates=missing_word_candidates,
        starting=is_starting(app),
    )
    practice_pages.apply_practice_refresh(
        binding,
        view_model,
        on_enable_mixed=on_enable_mixed,
        on_open_settings=app.show_settings,
        model_controls_builder=app.model_controls,
    )


async def start_practice(
    app: Any,
    *,
    replace_session_id: str | None = None,
    flush_text_input_fn: Any,
) -> None:
    if is_starting(app) or app.page != "practice_setup":
        return
    binding = peek_practice_setup_page(app)
    if flush_text_input_fn():
        control = binding.custom_count_input if binding is not None else getattr(app, "custom_count_input", None)
        app.refresh_practice_setup(control)
    rt = state(app)
    rt.starting = True
    start_tok = object()
    rt.start_token = start_tok
    rt.start_task = asyncio.current_task()
    if binding is not None:
        binding.practice_start_button.enabled = False
    try:
        await app._start_practice(app._page_token, replace_session_id=replace_session_id)
    finally:
        if rt.start_token is start_tok:
            rt.starting = False
            rt.start_task = None
            if app.page == "practice_setup":
                app.refresh_practice_setup()


async def run_start_practice(
    app: Any,
    page_token: int,
    *,
    replace_session_id: str | None = None,
    available_kinds_fn: Any,
    set_queue_kind_policy_fn: Any,
    reconcile_fn: Any,
    build_questions_fn: Any,
    build_practice_batch_fn: Any,
    build_in_background_fn: Any,
    study_revision_fn: Any,
    randbits_fn: Any,
    practice_pages: set[str],
) -> None:
    try:
        config = app._practice_config()
        rounds = app._practice_rounds()
    except (ValueError, TypeError) as exc:
        app.alert(str(exc))
        return
    word_collection = app._practice_word_collection()
    new_only = app._practice_new_only()
    kind, script, research, word_table, categories, count = config
    kinds = app._practice_kinds()
    schedule_mode = app._practice_schedule_mode()
    mixed = kind in MIXED_PRACTICE_KINDS
    has_words = any(item in WORD_PRACTICE_KINDS for item in kinds)
    has_kana = any(item not in WORD_PRACTICE_KINDS for item in kinds)
    svc = practice_service(app)
    if not kinds:
        app.alert("请至少选择一种提问方式。")
        return
    if has_kana and not categories:
        app.alert("请至少选择一种假名范围。")
        return
    if has_words and not has_kana and not research and not svc.approved_word_count():
        app.alert("词汇尚待审核。请先开启“使用待审核词汇”，或选择假名练习。")
        return
    if not mixed and any(item in LISTENING_PRACTICE_KINDS for item in kinds) and not app.platform.tts_ready:
        app.alert("日语声音尚未就绪。请先在设置页准备声音，再开始听力练习。")
        return
    if any(item in HANDWRITING_PRACTICE_KINDS for item in kinds) and (not mixed or app.model_state == "ready"):
        try:
            app.model_state = await app.platform.model_status()
        except Exception as exc:
            if not mixed:
                app.alert(str(exc))
                return
            app.model_state, app.model_message = "error", _error_message(exc)
        try:
            unchanged = (
                config == app._practice_config()
                and word_collection == app._practice_word_collection()
                and new_only == app._practice_new_only()
                and kinds == app._practice_kinds()
                and rounds == app._practice_rounds()
                and schedule_mode == app._practice_schedule_mode()
            )
        except (ValueError, TypeError):
            unchanged = False
        if page_token != app._page_token or not unchanged:
            return
        if not mixed and app.model_state != "ready":
            app.alert("请点击本页的“下载日语手写模型”，完成后再开始。")
            return
    if not available_kinds_fn(kinds):
        app.alert("所选题型需要的声音或手写模型尚未就绪。可准备服务，或勾选不依赖这些服务的题型。")
        return

    if not _prepare_setup_queue(app, notify=True):
        return
    pending = svc.load_progress()
    if isinstance(pending, dict):
        set_queue_kind_policy_fn(pending["session_id"], kinds)
        pending = reconcile_fn(pending)
        if pending is False:
            return
        if isinstance(pending, dict) and pending.get("completed"):
            pending = None
    append_session_id = pending["session_id"] if new_only and isinstance(pending, dict) else None
    if isinstance(pending, dict) and not new_only and pending["session_id"] != replace_session_id:
        preferences = dict(practice_setup_preferences(app))

        async def replace_pending(widget=None, **kwargs):
            current_preferences = practice_setup_preferences(app)
            if app.page == "practice_setup" and app._page_token == page_token and current_preferences == preferences:
                await app.start_practice(widget, replace_session_id=pending["session_id"])

        def resume_pending(widget=None, **kwargs):
            if (app.page != "practice_setup" or app._page_token != page_token
                    or practice_setup_preferences(app) != preferences or is_starting(app)
                    or svc.practice_lane() != "main"):
                return
            if not _prepare_setup_queue(app, notify=True):
                return
            try:
                current = svc.load_progress()
            except Exception:
                app.alert("无法读取原练习，请稍后重试。")
                return
            if not isinstance(current, dict) or current["session_id"] != pending["session_id"]:
                clear_replace_slot(app)
                app.refresh_practice_setup()
                return
            app.resume_practice()

        from .practice_setup.ui import practice_pages as _pp

        card = _pp.build_practice_replace_card(
            _display.build_practice_replace_card_model(),
            note_builder=app.note,
            entry_card_builder=app.entry_card,
            on_resume=resume_pending,
            on_replace=replace_pending,
        )
        binding = peek_practice_setup_page(app)
        slot = binding.practice_replace_slot if binding is not None else app.practice_replace_slot
        slot.clear()
        slot.add(card)
        return

    seed = randbits_fn(32)
    try:
        append_token = svc.session_append_token(append_session_id) if append_session_id else None
        prepared = None
        builder = (
            build_practice_batch_fn
            if schedule_mode == "spaced" or mixed or rounds > 1 or script == "both"
            else build_questions_fn
        )
        modes: dict[str, Any] = {"kinds": kinds, "rounds": rounds} if builder is build_practice_batch_fn else {"kind": kind}
        if builder is build_practice_batch_fn:
            modes.update(
                schedule_mode=schedule_mode,
                adaptive=mixed or script == "both",
                handwriting_available=app.model_state == "ready",
                audio_available=bool(app.platform.tts_ready),
            )
        options = dict(
            **modes,
            script=script,
            limit=count,
            seed=seed,
            include_research=research,
            word_table=word_table,
            kana_categories=categories,
            word_collection=word_collection,
            new_only=new_only,
        )
        if practice_setup_temporary(app):
            original_builder = builder

            def builder(content, progress, _orig=original_builder, **arguments):
                questions = _orig(content, progress, **arguments)
                for question in questions:
                    question.metadata.setdefault("practice_config", {})["temporary_due_shortcut"] = True
                return questions

        if hasattr(app, "learning_store"):
            underlying_builder = builder

            def builder(content, progress, _underlying=underlying_builder, **arguments):
                generated = _underlying(content, progress, **arguments)
                for question in generated:
                    if question.kind not in WORD_PRACTICE_KINDS:
                        question.metadata.update(kana_intro_v1=True, kana_familiarity_v1=True)
                return generated

        binding = peek_practice_setup_page(app)
        if svc.can_build_in_background():
            revision = svc.study_revision(study_revision_fn)
            if binding is not None:
                binding.practice_count_summary.text = (
                    "正在准备追加内容…原队列中仍启用的题目和作答已保留，可以返回首页取消。"
                    if append_session_id
                    else "正在准备练习…数量较多时需要一些时间，可以返回首页取消。"
                )
                binding.practice_start_button.text = "正在准备…"
            questions, prepared = await svc.build_in_background(
                builder,
                options,
                build_in_background_fn=build_in_background_fn,
            )
            try:
                unchanged = (
                    config == app._practice_config()
                    and word_collection == app._practice_word_collection()
                    and new_only == app._practice_new_only()
                    and kinds == app._practice_kinds()
                    and rounds == app._practice_rounds()
                    and schedule_mode == app._practice_schedule_mode()
                )
            except (ValueError, TypeError):
                unchanged = False
            if (
                app.page != "practice_setup"
                or page_token != app._page_token
                or not unchanged
                or getattr(app, "_leave_confirmation_active", False)
                or revision != svc.study_revision(study_revision_fn)
            ):
                return
        else:
            questions = svc.build_sync(builder, options)
        if not questions:
            app.alert(
                "当前题型与字形下没有剩余新内容，可调整范围或切换为到期优先。"
                if new_only
                else "所选范围内没有可练习的到期或新题目。可调整范围，或继续浏览假名与词库。"
            )
            return
        session_id = svc.commit_session(
            append_session_id=append_session_id,
            append_token=append_token,
            questions=questions,
            prepared=prepared,
            seed=seed,
        )
    except Exception as exc:
        if app.page == "practice_setup" and page_token == app._page_token:
            app.alert(f"无法生成练习：{exc}")
        return

    set_queue_kind_policy_fn(append_session_id or session_id, kinds)
    svc.restart_round()
    if append_session_id:
        app.back_stack.discard(practice_pages)
        app.resume_practice(preserve_audio=True)
        return
    _kana_rt.start_new_session(
        app,
        session_id=session_id,
        questions=questions,
        script=script,
        research_enabled=research,
        use_full_keyboard=word_table == "full",
    )
    app.back_stack.discard(practice_pages)
    app.show_question()


def show_due_practice(app: Any) -> None:
    preferences = _display.derive_due_practice_preferences(getattr(app, "_practice_preferences", {}))
    app.show_practice_setup(temporary_preferences=preferences)


def show_new_batch(app: Any) -> None:
    qs = _kana_rt.kana_session(app).questions
    app._practice_preferences = _display.derive_new_batch_preferences(
        getattr(app, "_practice_preferences", {}),
        on_session_done=app.page == "session_done",
        questions=qs,
    )
    app.show_practice_setup()
