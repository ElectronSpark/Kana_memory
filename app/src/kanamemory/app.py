"""Native Python UI for kana browsing, handwriting and spaced-repetition practice."""
from __future__ import annotations

import asyncio
from datetime import datetime
from math import ceil
from pathlib import Path
import secrets
import sys
import time
import weakref
from unicodedata import normalize
from urllib.parse import urlsplit

import toga
from toga.platform import current_platform
from toga.style import Pack

from .native_widget_controls import form_args as native_form_args
from . import app_clock, speech_lifecycle
from . import ui_components as ui
from .ui_components import col, row, wrapped, switch, selection, label, button, speaker_button
from .ui_theme import GREEN, INK, MUTED, PAPER, WHITE, ENTRY_BACKGROUNDS
from .content import ContentRepository
from .card_management import CardManager
from .domain import StudyStore, build_questions, build_practice_batch, practice_plan_counts, word_romaji_unit_plan
from .kana_links import ContentText, KanaLinkIndex
from .kana_table import VOWELS, build_kana_table
from .kana_voicing import merge_voicing_sections, voicing_family
from .kana_audio import kana_audio_plan
from .audio_overview import kana_audio_choices
from .lesson_diagram_ui import lesson_canvas
from .navigation import BackStack, PageState, page_view
from .presentation import CATEGORY_LABELS, error_message, origin_source_ids, payload, short
from .text_layout import configure_text, font_scale, text_style
from .typography import font_family, configure_text_role, configure_study_ranges
from .detail_content import dialect_entry, is_kana_combination, sense_entries
from .detail_enrichment import REFERENCE_PAGE_NOTE, history_entries, japanese_entries, reference_entries, source_cards
from .pronunciation_samples import pronunciation_samples
from .origin_images import OriginImageCatalog
from .practice_worker import build_in_background, study_revision
from .draft_debounce import DraftDebouncer, call_later_awake, is_database_locked, loop_scheduler
from .draft_notice_runtime import bind_banner, notices, record_other_failure
from .practice_availability import summarize_queue_availability
from .practice_inventory import kana_scope_inventory
from .word_romaji_units import compose_romaji_parts
from .spelling_display import build_spelling_comparison
from .answer_autoplay import autoplay_answer, autoplay_prompt, interrupt_listening, schedule_manual_audio, stop_playback
from .word_romaji_practice import (build_word_romaji_drill, word_romaji_pool_counts,
    WORD_ROMAJI_COLLECTIONS, WORD_DRILL_DIRECTIONS, WORD_DIRECTION_KINDS)
from .word_keyboard import normalize_word_keyboard_options
from .pitch_display import build_pitch_block, clean_pitch_preferences, PITCH_DISPLAY_SETTING
from .reading_audio import MIDDLE_CHINESE, MODERN, matched_reading_audio
from .previews import compact_kana_origin, compact_kana_preview, compact_word_preview, kana_preview, source_preview, word_preview, word_answer_context
from .romanization import kana_learning_romaji, romanize_kana
from .build_info import VERSION, BUILD_DATE
from .enrichment_presentation import recording_path
from .learning_ui import LearningUIMixin, LEARNING_PAGES, LEARNING_ACTIVE
from .feedback_ui import FeedbackUIMixin
from .feedback_lifecycle import FeedbackLifecycleMixin, REPORT_BINDINGS
from .ai_ui import AI_PRACTICE_PAGES
from .tutor_ui import TUTOR_PAGES
from .retention_session_ui import DIAGNOSTIC_PAGES, RUNNING_PAGES as DIAGNOSTIC_RUNNING
from .learning_store import LearningStore
from .study_path_runtime import StudyPathRuntimeMixin, current_route_next
from . import home_counts
from . import kana_practice_runtime as _kana_rt
from . import retention_runtime as _ret_rt
from . import example_runtime as _example_rt
from . import ai_assistant_runtime as _ai_rt
from . import material_runtime as _mat_rt
from . import tutor_runtime as _tutor_rt
from . import backup_runtime as _backup_rt
from . import feedback_runtime as _feedback_rt
from . import practice_setup_runtime as _setup_rt
from . import app_views_runtime as _views_rt
from . import ink_runtime as _ink_rt
from . import swipe_runtime as _swipe_rt
from .native_ui import flush_editor, request_refresh as request_native_refresh
from . import kanji_profiles as _kanji_profiles
from .swipe_navigation import SWIPE_NEXT, SWIPE_PREVIOUS
from .kana_practice.model import KanaStepKind
from .home_counts import practice_header
from .kana_learning_intro import should_introduce

if current_platform == "android":
    from .platform_android import create_platform
else:
    from .platform_desktop import create_platform

from .interaction_policy import (
    DETAIL_PAGES, PRACTICE_PAGES, QUESTION_PAGES, QUESTIONS, REPORT_PAGES, RESULTS, ROOT_ROUTES, VERB_PAGES, hide_tabs,
)

FOCUSED_PAGES = PRACTICE_PAGES | {"practice_setup", "word_drill_setup", "free_ink", "kana_introduction", "kana_intro_wait"} | LEARNING_PAGES | AI_PRACTICE_PAGES | TUTOR_PAGES | DIAGNOSTIC_PAGES
# short wait page while a worker assembles the kana queue.
from .next_step.display import KANA_ASSEMBLY_PAGE
# Header subtitle per page; "" hides it.
DEFAULT_SUBTITLE = "假名 · 字源 · 听写 · 间隔复习"
PAGE_SUBTITLES = {KANA_ASSEMBLY_PAGE: "", "content_libraries": "内容库与路线", "practice_deck": "", "extra_intro": ""}
# Practice setup's way to the orientation screen's "假名练到哪一步".
KANA_DEPTH_BUTTON = "假名练到哪一步"
FOCUSED_PAGES = FOCUSED_PAGES | {KANA_ASSEMBLY_PAGE}
from .practice_preferences import (
    PRACTICE_KINDS, MIXED_PRACTICE_KINDS, ALL_MIXED_KINDS, DEFAULT_MIXED_KINDS, KANA_WORD_PRACTICE_KINDS, WORD_PRACTICE_KINDS, WORD_SETUP_KINDS, LISTENING_PRACTICE_KINDS, HANDWRITING_PRACTICE_KINDS, PRACTICE_SCRIPTS, WORD_DRILL_SCRIPTS, WORD_TABLES, PRACTICE_WORD_COLLECTIONS, PRACTICE_SCOPES, DEFAULT_PRACTICE_SCOPES, PRACTICE_COUNTS, PRACTICE_BATCHES, PRACTICE_SCHEDULES,
    practice_number, clean_preferences, enabled_preference_kinds,
)
from .practice_kind_policy import save_kind_switches, set_queue_kind_policy
INK_PAGES = {"free_ink", "ink_question"}
INK_BINDINGS = ["_ink_page"]
PRACTICE_BINDINGS = ["_kana_session", "_kana_question_page", "practice_preview_slot"]
PAGE_BINDINGS = {
    "learning_familiarity": ["_course_teaching"],
    "learning_intro": ["_course_teaching"],
    "learning_card": "_course_teaching _intro_batch_page".split(),
    "learning_batch_quiz": "_course_teaching _intro_batch_page".split(),
    "learning_guide": "_course_teaching _learning_guide_result _learning_pitch_binding".split(),
    "learning_question": ("_course_answer _learning_input _learning_composition _learning_status "
                          "_learning_pitch_binding _learning_blocks_context _learning_listening_options").split(),
    "learning_feedback": ["_course_answer"],
    "learning_feedback_detail": ["_course_answer"],
    "ai_service": ["_ai_settings_page"],
    "material_budget_settings": ["_ai_settings_page"],
    "tutor_question": ["_tutor_page", "_learning_pitch_binding"],
    "tutor_feedback": ["_tutor_page"],
    "tutor_chat": ["_tutor_page"],
    "tutor_loading": ["_tutor_page"],
    "ai_form": ["_ai_page"],
    "material_selection": ["_material_page"],
    "material_reader": ["_material_page"],
    "material_local": ["_material_page"],
    "ai_target_picker": ["_ai_page"],
    "ai_proposal": ["_ai_page"],
    "material_task": ["_ai_page"],
    "material_study": ["_material_page"],
    "material_enrollment": ["_material_page"],
    "material_reference_source": ["_material_page"],
    "material_reference_claim": ["_material_page"],
    "material_senses": ["_material_page"],
    "ai_question_preview": ["_ai_page"],
    "ai_question": ["_ai_page"],
    "ai_feedback": ["_ai_page"],
    "study_unit": ["_study_path_page"],
    "study_section": ["_study_path_page"],
    "study_reference": ["_study_path_page"],
    "session_wait": ["_kana_session", "_review_wait_page"],
    "study_path": ("_study_add",),
    "example_detail": ["_example_page"],
    "item_examples": ["_example_page"],
    "example_editor": ["_example_page"],
    "example_picker": ["_example_page"],
    "example_library": ["_example_page"],
    "lexical_example_library": ["_example_page"],
    "example_exchange": ["_example_page"],
    "learning_library": ["_learning_library_page"],
    "home": ("_study_home",),
    "progress": ("_progress_loading",),
    "kana": ["_kana_page"],
    "words": ["_words_page"],
    "settings": ["_settings_page", "_speaking_controls"],
    "practice_setup": ["_practice_setup_page"],
    "word_drill_setup": ["_word_drill_page"],
    "cards": ["_cards_page"],
    "word_question": ["_kana_session", "_kana_question_page", "_word_converter"],
    "romaji_tool": ["_romaji_tool_context"],
    "diagnostic_scope": ["_retention_page"],
    "diagnostic_question": ["_retention_page"],
    "diagnostic_feedback": ["_retention_page"],
    "diagnostic_dialogue": ["_retention_page"],
    "question": ["_kana_session", "_kana_question_page", "_word_romaji_page"],
}


_HEAP_FROZEN = False


def freeze_startup_heap():
    """Move process-lifetime imports and catalogue objects out of GC scans.

    Freeze before constructing the app: views, callbacks, stores and session
    state must remain collectible when a window or activity is discarded.
    """
    global _HEAP_FROZEN
    if _HEAP_FROZEN:
        return False
    _HEAP_FROZEN = True
    import gc
    gc.freeze()
    if current_platform == "android":
        # The large lesson graph is live for the session. Avoid repeated
        # old-generation scans during a burst of card construction, while
        # keeping automatic cyclic collection enabled in all generations.
        young, middle, old = gc.get_threshold()
        if young:
            gc.set_threshold(max(young, 6400), max(middle, 16), max(old, 64))
        # SQLite releases the GIL per statement. Keep the cost of taking it
        # back from a CPU-bound catalogue builder low during a page change.
        import sys
        sys.setswitchinterval(min(sys.getswitchinterval(), 0.0001))
    return True


def _review_remaining(due, now):
    # Compare real instants across both DST transitions. Preserve support
    # for paired naive times in offline callers.
    from datetime import timezone
    if due.utcoffset() is not None and now.utcoffset() is not None:
        due = due.astimezone(timezone.utc)
        now = now.astimezone(timezone.utc)
    return max(0, ceil((due - now).total_seconds()))


def review_wait_status(due, now=None, checked=False):
    """Keep sub-minute waits visible instead of rounding an ETA down to a minute."""
    now = now or app_clock.local_now(due.tzinfo)
    remaining = _review_remaining(due, now)
    if not remaining:
        return "已到期，可以继续复习。"
    minutes, seconds = divmod(remaining, 60)
    hours, minutes = divmod(minutes, 60)
    duration = ((f"{hours} 小时 " if hours else "")
                + (f"{minutes} 分 " if hours or minutes else "") + f"{seconds} 秒")
    return ("已检查：尚未到期，还需 " if checked else "距离下一题还有 ") + duration + "。"





def answer_hint(app):
    question = _kana_rt.kana_session(app).question
    return ui.row(ui.col(flex=1), ui.button("显示答案", lambda w, **kw:
        app.reveal_answer() if _kana_rt.kana_session(app).question is question and app.page in QUESTION_PAGES else None,
        compact=True, font_size=12, height=40, flex=1, color=MUTED, background_color=PAPER))


def audio_file_available(audio):
    try:
        return recording_path(Path(__file__).parent / "resources", audio).is_file()
    except (OSError, ValueError):
        return False


class KanaMemory(FeedbackLifecycleMixin, FeedbackUIMixin, StudyPathRuntimeMixin, LearningUIMixin, toga.App):
    def startup(self):
        # First: a CPU-bound worker thread must not starve the UI thread's SQLite calls (thread_switching).
        from .thread_switching import shorten_switch_interval
        shorten_switch_interval()
        # Refuse missing/mismatched teaching data before opening learner state.
        from .content_pack import validate_installed_pack, lexicon_path
        validate_installed_pack()
        self.repo = ContentRepository(lexicon_path())
        self.store = StudyStore(self.paths.data, time_zone=None, upgrade_defaults=True)
        from .material_qualification import bind_resources
        bind_resources(self.store, repo=self.repo)
        self.learning_store = LearningStore(self.store)
        # Registry of content libraries: first start writes the core-only
        # default; later starts reconcile pending/damaged states.
        speech_lifecycle.startup(self)
        from .continue_runtime import begin_course_session
        begin_course_session(self)
        # Only the real app assembles the kana queue on a worker connection;
        # fixtures and tools keep the inline path (_plan_kana_queue_in_background).
        self._background_assembly = True
        if current_platform == "android":
            from .learning_conditions import configure_index_cache
            configure_index_cache(getattr(self.paths, "cache", None))
        from .retention_schedule import visit as retention_visit
        retention_visit(self.store)
        self._practice_preferences = _setup_rt.load_initial_preferences(self)
        self.platform = create_platform()
        # Android re-created the window in a process that still serves the old content while a library
        # change is pending: restart the process before any page is built (process_restart; once).
        KanaMemory.restart_for_pending_library_change(self)
        try:
            self.study_arrangement().reconcile_scopes()
        except Exception as error:
            from .diagnostic_events import record_error
            record_error("arrangement_scopes", "reconcile", error)
        self.kana_links = KanaLinkIndex(self.repo.kana_list())
        self.source_map = {s["id"]: s for s in self.repo.sources()}
        self.origin_images = OriginImageCatalog(Path(__file__).parent / "resources" / "glyph_origins")
        self._origin_image_views = weakref.WeakSet()
        self.model_state = "checking"
        _views_rt.init_startup_state(self)
        # Session snapshot, attempt facts and runtime state live in kana_practice_runtime / ink_runtime.
        _kana_rt.init_startup_state(self)
        _ink_rt.init_startup_state(self)
        self._page_token = 0
        self._review_wait_handle = None
        self._audio_serial = 0
        self.back_stack = BackStack()
        self._navigating = False
        self._view_key = None
        self._render_key = None
        self._preview_pending = None
        self._practice_context = False
        self._leave_confirmation_active = False
        self._returning_home = False
        self._page_scroll = None
        self.main_window = toga.MainWindow(title="假名记忆", size=(440, 820), on_resize=self.resize_origin_images)
        self.install_feedback()
        self.title_label = ui.label("假名记忆", size=24, color=WHITE, bold=True, wrap=False, margin_bottom=2)
        self.subtitle_label = ui.label("每天一点，听懂也写得出", color="#D7ECE1", size=12, margin_bottom=0)
        self.header_back_slot = ui.col()
        self.header_back_button = ui.button("‹", self.go_back, compact=True, width=44, font_size=18,
                                         color=WHITE, background_color=GREEN, margin_right=0, margin_bottom=0)
        if current_platform == "android":
            self.header_back_button._impl.native.setContentDescription("返回首页")
        self.header_title_box = ui.col(self.title_label, self.subtitle_label, flex=1, margin_left=8)
        self.header_feedback_button = ui.button("反馈", self.begin_page_feedback, compact=True,
            width=max(56, round(40 * ui.font_scale())), font_size=12, color=WHITE, background_color=GREEN, margin_left=4, margin_bottom=0)
        if current_platform == "android":
            self.header_feedback_button._impl.native.setContentDescription("反馈当前页面")
        self.header = ui.row(self.header_back_slot, self.header_title_box, self.header_feedback_button,
                          background_color=GREEN, margin=0, padding=16, align_items="center")
        self.content_slot = ui.col(flex=1)
        self.navigation = ui.row(*[
            ui.button(title, handler, flex=1, margin=2, height=46, compact=True)
            for title, handler in [("今日", self.show_home), ("练习", self.show_practice_hub), ("学习库", self.show_learning_library), ("设置", self.show_settings_hub)]
        ], padding=6, background_color=WHITE)
        self.root = ui.col(self.header, self.content_slot, self.navigation, background_color=PAPER, flex=1)
        self.main_window.content = self.root
        if current_platform == "android":
            from .native_ui import install
            install(self)
        from .home_runtime import defer_initial_course_overview
        self.show_home(_defer_course_overview=defer_initial_course_overview(self))
        self.main_window.show()
        self.platform.fit_content_above_keyboard()
        self.platform.register_back_handler(self.go_back)
        _swipe_rt.register(self)
        register_visibility = getattr(self.platform, 'register_activity_visibility', None)
        if callable(register_visibility):
            register_visibility(lambda visible, at: self.loop.call_soon_threadsafe(
                KanaMemory._visibility_changed, self, visible, at))
        self._sync_back_handler()
        # A library file the app was asked to open (Android): its precheck once the app runs.
        self.watch_library_file_requests()

    async def on_running(self):
        speech_lifecycle.resume(self)
        showing = getattr(self, "_study_home", None)
        if getattr(showing, "loading_course_overview", False):
            from .home_runtime import schedule_home_course_overview
            task = schedule_home_course_overview(self, showing)
            _, (result,) = await asyncio.gather(
                KanaMemory._startup_services(self),
                asyncio.gather(task, return_exceptions=True),
            )
            if isinstance(result, Exception):
                raise result
            preview = getattr(getattr(self, "_continue_state", None), "warm", None)
            if self.page == "home" and preview is not None:
                # Do not make the first course queue compete with a second
                # CPU-heavy warm-up. Navigation can discard this preview.
                await asyncio.wait({preview.task})
            if self.page == "home" and not _backup_rt.is_closing(self):
                await KanaMemory._warm_content(self)
            return
        await asyncio.gather(KanaMemory._startup_services(self), KanaMemory._warm_content(self))

    async def _startup_services(self):
        """Voice and handwriting checks, then one home refresh if they changed what home counts.

        startup() renders home before either check has run, so its numbers
        leave out work that needs the Japanese voice or the handwriting model
        (heard-word teaching, listening and handwriting kana) until the page
        is rebuilt. No refresh when neither became ready.
        """
        def ready():
            return bool(getattr(self.platform, "tts_ready", False)), self.model_state == "ready"
        before = ready()
        async def check_handwriting():
            if getattr(self, "_native_ui", None) is not None:
                # Let Android render between binding the voice service and
                # loading ML Kit, even when the course worker is already busy.
                await asyncio.sleep(0.035)
                if _backup_rt.is_closing(self):
                    return
            await self.check_model()

        await asyncio.gather(check_handwriting(), self.refresh_services())
        # on_exit closes the store while these checks may still be running.
        if self.page == "home" and not _backup_rt.is_closing(self) and ready() != before:
            self.refresh_home_actions()

    async def _warm_content(self):
        # First the cheap read the add page and the section note show (the line readiness of the current
        # route), then one CPU-heavy worker at a time (each holds the GIL in long Python
        # stretches): the example service (the first example card can show a
        # placeholder while it runs), then the compact reviewed-example index.
        await KanaMemory.prepare_line_readiness(self)
        if _backup_rt.is_closing(self):
            return
        # Large Android rounds already build the course forecast, planned
        # questions and route mix. Leave the supplementary example catalogue
        # to its existing page-owned loader to avoid retaining both at once.
        defer_examples = (getattr(self, "_native_ui", None) is not None
                          and getattr(self, "_background_assembly", False)
                          and getattr(getattr(self, "_continue_state", None), "warm", None) is not None)
        if not defer_examples:
            await KanaMemory.prewarm_examples(self)
        if _backup_rt.is_closing(self):
            return
        from .learning_conditions import warm_reviewed_index
        if not defer_examples:
            await asyncio.to_thread(warm_reviewed_index)
        # Last: the main route's words-and-grammar plan.
        await KanaMemory.prepare_main_route_mix(self)

    def on_exit(self):
        if _backup_rt.is_busy(self) and not _backup_rt.reopen_failed(self):
            from .backup_ui import request_cancel
            request_cancel(self)
            return False
        if not KanaMemory.diagnostic_leaving(self):
            return False
        flush_editor(self)
        if KanaMemory.flush_drafts(self) is False:
            # Like an unsaved kana checkpoint: stay open; the draft stays queued.
            self.alert(KanaMemory._unsaved_notice(self, exiting=True))
            return False
        from .materials.exit_guard import prepare_private_exit
        finish_private_exit = prepare_private_exit(self)
        if finish_private_exit is None:
            self.alert("私用材料尚未确认保存，请先处理草稿再退出。")
            return False
        _backup_rt.set_closing(self, True)
        from .home_runtime import cancel_home_course_overview, cancel_progress_forecast, stop_course_overview_worker
        cancel_home_course_overview(self)
        cancel_progress_forecast(self)
        from .continue_runtime import drop_queue_preview
        drop_queue_preview(self)
        stop_course_overview_worker(self)
        KanaMemory.clear_ai_secret_input(self)
        KanaMemory._discard_content_library_inspection(self)
        KanaMemory.cancel_ai_generation(self, shutdown=True)
        KanaMemory.cancel_tutor_request(self, navigate=False)
        KanaMemory._cancel_review_wait(self)
        KanaMemory._cancel_practice_start(self)
        KanaMemory.cancel_main_route_mix(self)
        _views_rt.cancel_kana_render_tasks(self)
        if not _backup_rt.reopen_failed(self):
            if self._checkpoint() is False:
                _backup_rt.set_closing(self, False)
                return False
            try:
                from .practice_archive import archive_previous_rounds
                archive_previous_rounds(self.store, keep_course_progress=True)
            except Exception as exc:
                _backup_rt.set_closing(self, False)
                self.alert("本轮记录尚未归档，请重试退出：" + error_message(exc))
                return False
        if not finish_private_exit():
            _backup_rt.set_closing(self, False)
            self.alert("私用材料状态已变化，请先检查草稿再退出。")
            return False
        speech_lifecycle.detach(self)
        self._preview_pending = None
        self._page_token += 1
        _ink_rt.cancel_paint(self)
        if getattr(self, "_speaking_access", None) is not None:
            from .speaking.opt_in import disable
            disable(self)
        retry = getattr(self, "_draft_retry_handle", None)
        if retry is not None:
            retry.cancel()
            self._draft_retry_handle = None
        _ret_rt.cancel_visit_retry(self)
        native_ui = getattr(self, "_native_ui", None)
        if native_ui is not None:
            native_ui.close()
        self.platform.close()
        if getattr(self, "_feedback_store", None) is not None:
            self._feedback_store.close()
        self.repo.close()
        self.store.close()
        return True

    def _leave_screen(self, name):
        """Retire the outgoing page only after draft and diagnostic guards have run."""
        self._draft_unsaved_back = False
        if getattr(self, "page", None) == "ai_service" and name != "ai_service":
            KanaMemory.clear_ai_secret_input(self)
        if getattr(self, "page", None) == "content_library_precheck" and name != "content_library_precheck":
            KanaMemory._discard_content_library_inspection(self)
        if name != getattr(self, "page", None):
            from .next_step.display import KANA_ASSEMBLY_PAGE
            if name == "learning_data":
                from .home_runtime import stop_course_overview_worker
                stop_course_overview_worker(self)
            if name not in ("home", KANA_ASSEMBLY_PAGE):
                from .continue_runtime import drop_queue_preview
                drop_queue_preview(self)
            if getattr(self, "page", None) == "home":
                from .home_runtime import cancel_home_course_overview
                cancel_home_course_overview(self)
            if getattr(self, "page", None) == "progress":
                from .home_runtime import cancel_progress_forecast
                cancel_progress_forecast(self)
            KanaMemory.cancel_ai_generation(self, navigation=True)
            if getattr(self, "page", None) == "tutor_loading" and _tutor_rt.busy(self):
                KanaMemory.cancel_tutor_request(self, navigate=False)
        KanaMemory._cancel_review_wait(self)
        self.platform.stop()
        _ink_rt.cancel_paint(self)

    def screen(self, name, title, *children, scroll=True, subtitle=None, answer_id=None, native=None):
        if _backup_rt.is_busy(self):
            return
        # The old page is still current: persist its debounced draft first.
        flush_editor(self)
        unsaved = KanaMemory.flush_drafts(self) is False
        if getattr(self, 'page', None) in DIAGNOSTIC_RUNNING and not self.diagnostic_leaving(name):
            return
        KanaMemory._leave_screen(self, name)
        self.page = name
        if name in {"learning_wait", "kana_intro_wait"}:
            self._learning_wait_due = None
        if hasattr(self, "_feedback_events"):
            self._feedback_events.append({"event": "screen", "page": name, "title": str(title),
                                          "at": datetime.now().isoformat()})
            del self._feedback_events[:-20]
        if name in FOCUSED_PAGES:
            self._practice_context = True
        elif name == "home":
            self._practice_context = False
        caption = PAGE_SUBTITLES.get(name, DEFAULT_SUBTITLE) if subtitle is None else subtitle
        if self.subtitle_label.text != caption:
            self.subtitle_label.text = caption
        self.subtitle_label._explicit = subtitle is not None
        KanaMemory._update_chrome(self)
        self._page_token += 1
        _ink_rt.clear_active_stroke(self)
        if self.title_label.text != title:
            self.title_label.text = title
        # Keep the old page intact while building the next question off screen.
        batch = scroll and ui.current_platform == "android" and name in QUESTIONS | RESULTS
        if not batch:
            self.content_slot.clear()
        if name in PRACTICE_PAGES:
            self.practice_preview_slot = ui.col()
            position = 2 if name == "feedback" else 0
            children = (*children[:position], self.practice_preview_slot, *children[position:])
        banner = None
        if unsaved and name == "learning_question":
            draft = getattr(self, "_learning_draft", None)
            if draft is not None and draft.pending_count:
                LearningUIMixin._course_draft_notice(self, busy=True)
        if unsaved and (name != "learning_question" or notices(self).other_failed):
            banner = ui.label(KanaMemory._unsaved_notice(self), size=13, color=INK, bold=True)
            children = (banner, *children)
        bind_banner(self, banner)
        native_ui = getattr(self, "_native_ui", None)
        if native_ui is not None and native is None:
            native = next((source for child in children if
                           (source := getattr(child, "_kana_native_page", None)) is not None), None)
            if native is None:
                from .native_answer_ui import answer_page
                native = answer_page(self, name, (child for child in children if child is not banner),
                                     answer_id=answer_id)
        dock = next((w for w in children if getattr(w, "_answer_dock", False) is True), None) if batch else None
        if dock is not None:
            children = tuple(w for w in children if w is not dock)
        column = ui.answer_body if batch and dock is None else ui.col
        inset = (16, 16, 6, 16) if getattr(dock, "_answer_anchor", None) is not None else 16

        def compat_layout():
            body = column(*children, padding=inset, background_color=PAPER, **({} if scroll else {"flex": 1}))
            pane = toga.ScrollContainer(content=body, horizontal=False, style=Pack(flex=1)) if scroll else body
            self._page_scroll = pane if scroll else None
            return body, ui.answer_frame(pane, dock) if dock is not None else pane

        if (batch and banner is None and callable(getattr(native, "defer_choice_layout", None))
                and (name == "learning_feedback" or (name == "learning_question" and
                     any(getattr(child, "_native_choices", None) for child in children)))):
            # The native host owns scroll and focus. Keep a distinct root for
            # Back and attach its legacy scroll tree only on actual fallback.
            self._page_scroll = None
            body = container = ui.col(flex=1, background_color=PAPER)
            native.defer_choice_layout(lambda: container.add(compat_layout()[1]))
        else:
            body, container = compat_layout()
        if batch:
            ui.sync_children(self.content_slot, [container])
        else:
            self.content_slot.add(container)
        self._checkpoint()
        if native_ui is not None:
            native_ui.show(native)
        native_visible = native_ui is not None and native_ui.is_current(native_ui.display_token)
        _swipe_rt.sync(self, answer_card=(name, answer_id) if answer_id is not None and not native_visible else None)
        return container if dock is not None else body

    def _capture_page(self):
        # Before any builder reads the store or rebinds this page's widgets.
        flush_editor(self)
        KanaMemory.flush_drafts(self)
        if self._view_key is None:
            return None
        names = list(PAGE_BINDINGS.get(self.page, [])) + list(REPORT_BINDINGS.get(self.page, []))
        if self.page in PRACTICE_PAGES:
            names += PRACTICE_BINDINGS
        if self.page in INK_PAGES:
            names += INK_BINDINGS
        bindings = {name: getattr(self, name) for name in names if hasattr(self, name)}
        bindings["_practice_context"] = getattr(self, "_practice_context", False)
        bindings["_draft_notice_label"] = getattr(self, "_draft_notice_label", None)
        if self.page in {"learning_wait", "kana_intro_wait"}:
            bindings["_learning_wait_due"] = getattr(self, "_learning_wait_due", None)
        from .personal_content_refresh import generation
        native_ui = getattr(self, "_native_ui", None)
        return PageState(
            self._view_key, self.page, self.title_label.text,
            self.content_slot.children[0], bindings, self._page_scroll,
            tuple(self._page_scroll.position) if self._page_scroll else (0, 0), generation(self),
            subtitle=self.subtitle_label.text if hasattr(self, "subtitle_label") else None,
            explicit_subtitle=bool(getattr(getattr(self, "subtitle_label", None), "_explicit", False)),
            native_state=native_ui.capture() if native_ui is not None else None,
        )

    def _sync_back_handler(self):
        # Back stays inside the app even at its root; Android Home still works.
        self.platform.set_back_enabled(True)

    def _update_chrome(self):
        if not hasattr(self, "navigation"):
            return
        focused = self.page in FOCUSED_PAGES
        detail = self.page in DETAIL_PAGES | REPORT_PAGES
        hide_navigation = hide_tabs(self.page, focused=focused, practice_context=getattr(self, "_practice_context", False))
        attached = self.navigation in self.root.children
        if hide_navigation and attached:
            self.root.remove(self.navigation)
        elif not hide_navigation and not attached:
            self.root.add(self.navigation)
        back_visible = self.header_back_button in self.header_back_slot.children
        if self.page not in ROOT_ROUTES:
            if not back_visible:
                self.header_back_slot.add(self.header_back_button)
            if current_platform == "android":
                self.header_back_button._impl.native.setContentDescription("返回")
        elif back_visible:
            self.header_back_slot.clear()
        if hasattr(self, "header"):
            word_drill = (self.page == "word_drill_setup" or
                          self.page in PRACTICE_PAGES and getattr(getattr(self, "store", None), "practice_lane", "main") == "word_romaji")
            compact_header = detail or self.page in LEARNING_PAGES | AI_PRACTICE_PAGES | TUTOR_PAGES | DIAGNOSTIC_PAGES or self.page in {"home", "practice_hub", "learning_library", "settings_hub", "feedback"} or word_drill or (self.page == "kana" and ui.font_scale() > 1.2)
            # Reapplying the same Pack properties relays out the active Android tree.
            if getattr(self.header, "_compact_header", None) is not compact_header:
                self.header.style.padding = (4, 8) if compact_header else 16
                self.title_label.style.font_size = 18 if compact_header else 24
                self.title_label.style.margin_bottom = 0 if compact_header else 2
                self.header._compact_header = compact_header
            show_subtitle = bool(self.subtitle_label.text) and (
                not compact_header or bool(getattr(self.subtitle_label, "_explicit", False))
            )
            subtitle_attached = self.subtitle_label in self.header_title_box.children
            if not show_subtitle and subtitle_attached:
                self.header_title_box.remove(self.subtitle_label)
            elif show_subtitle and not subtitle_attached:
                self.header_title_box.add(self.subtitle_label)

    def _return_home_from_practice(self):
        if self._checkpoint() is False:
            return
        KanaMemory._cancel_review_wait(self)
        KanaMemory._cancel_practice_start(self)
        self.platform.stop()
        _ink_rt.bump_revision(self)
        self._audio_serial += 1
        self.back_stack.pages.clear()
        self._view_key = None
        self._returning_home = True
        try:
            self.show_home()
        finally:
            self._returning_home = False
        self.back_stack.pages.clear()

    def request_practice_exit(self, widget=None, **kwargs):
        if self.page in TUTOR_PAGES:
            return KanaMemory.tutor_back(self)
        if self.page in AI_PRACTICE_PAGES:
            return KanaMemory.request_ai_practice_exit(self)
        if self.page in LEARNING_PAGES:
            self.request_learning_exit()
            return
        if getattr(self, "_leave_confirmation_active", False):
            return
        if self.page in {"session_wait", "session_done", "kana_intro_wait", "dependency_wait"}:
            KanaMemory._return_home_from_practice(self)
            return
        self._leave_confirmation_active = True
        token = self._page_token
        message = ("返回后会清空这次自由试写的笔迹。" if self.page == "free_ink" else
                   "练习设置会保留。" if self.page in {"practice_setup", "word_drill_setup"} else
                   "已作答的题与草稿都会保留。也可从词库继续单词拼写。" if _kana_rt.practice_lane(self) == "word_romaji" else
                   "已作答的题与草稿都会保留。")

        async def confirm():
            try:
                confirmed = await self.main_window.dialog(toga.ConfirmDialog("返回今日？", message))
                if confirmed and token == self._page_token:
                    KanaMemory._return_home_from_practice(self)
            finally:
                self._leave_confirmation_active = False
        self.loop.create_task(confirm())

    def go_back(self, widget=None, **kwargs):
        if _backup_rt.is_busy(self):
            from .backup_ui import request_cancel
            request_cancel(self)
            return True
        flush_editor(self)
        native_ui = getattr(self, "_native_ui", None)
        if native_ui is not None and native_ui.dismiss_overlay():
            return True
        if getattr(self, "page", None) == "progress":
            from .home_runtime import cancel_progress_forecast
            cancel_progress_forecast(self)
        unsaved = KanaMemory.flush_drafts(self) is False
        if not unsaved:
            return KanaMemory._go_back_navigate(self)
        if self.page in PRACTICE_PAGES or self.page in LEARNING_PAGES:
            # The queued checkpoint belongs to this question and page.
            self.alert("草稿暂未保存，已留在当前页。请稍后再按返回重试。")
            return True
        # Other pages still navigate. A screen() on the way retries the requeued
        # draft (and shows its notice if that fails too); a restored page,
        # which builds nothing, gets the notice here instead.
        self._draft_unsaved_back = True
        token = self._page_token
        try:
            return KanaMemory._go_back_navigate(self)
        finally:
            if getattr(self, "_draft_unsaved_back", False):
                self._draft_unsaved_back = False
                if self._page_token != token:
                    self.alert(KanaMemory._unsaved_notice(self))

    def _go_back_navigate(self):
        if self.page in VERB_PAGES and self.page != "verb_setup":
            drill = self._verb_drill
            (getattr(drill, "on_back", None) or drill.back)()
            return True
        if self.page in DIAGNOSTIC_PAGES:
            return self.diagnostic_back()
        if self.page == "ai_service":
            KanaMemory.clear_ai_secret_input(self)
        if self.page == "content_library_precheck":
            KanaMemory._discard_content_library_inspection(self)
        if self.page in TUTOR_PAGES:
            return KanaMemory.tutor_back(self)
        if self.page in AI_PRACTICE_PAGES:
            return KanaMemory.request_ai_practice_exit(self)
        if self.page == "practice_deck":
            # A practice deck page (巩固, 加练, the batch's deck): back = its leave button, the same handler.
            content = self.content_slot.children[0] if self.content_slot.children else None
            back = getattr(getattr(content, "content", content), "_back_action", None)
            if back is not None:
                back()
                return True
        KanaMemory.cancel_ai_generation(self, navigation=True)
        if self.page == 'feedback_batch':
            self.show_feedback_manager()
            return True
        if self.page == 'feedback_analysis':
            self.show_feedback_detail(_feedback_rt.analysis_view(self)['record']['id'])
            return True
        if self.page in {"report_editor", "report_detail"}:
            return self.request_report_back()
        if self.page in LEARNING_PAGES:
            self.request_learning_exit()
            return True
        if self.page in FOCUSED_PAGES:
            KanaMemory.request_practice_exit(self)
            return True
        if self.page == "study_path" and KanaMemory._has_pending_study_removals(self):
            retained = self.back_stack.pages[-1] if self.back_stack.pages else None
            destination = "home" if retained is None or retained.name == "home" else "back"
            proceed = (
                (lambda: KanaMemory._go_back_navigate(self))
                if retained is not None
                else (lambda: self.show_home())
            )
            KanaMemory._apply_study_path_removals_and_leave(self, destination=destination, proceed=proceed)
            return True
        retained = self.back_stack.pages[-1] if self.back_stack.pages else None
        if retained is not None and retained.name in PRACTICE_PAGES:
            revised = KanaMemory._reconcile_practice_kinds(self)
            if revised is False:
                return True
            if isinstance(revised, dict) and revised.get("changed"):
                if revised.get("completed"):
                    self.show_question()
                else:
                    self.resume_practice()
                return True
        previous = self.back_stack.pop()
        if previous is None:
            return True
        self._sync_back_handler()
        KanaMemory._cancel_review_wait(self)
        saw_feedback = self.page == "feedback"
        feedback_question = _kana_rt.kana_session(self).question
        self.platform.stop()
        _ink_rt.cancel_paint(self)
        self._page_token += 1
        _ink_rt.bump_revision(self)
        self._audio_serial += 1
        _ink_rt.clear_active_stroke(self)
        self.page, self._view_key = previous.name, previous.key
        from .page_restore import restore_bindings, restore_header, mount_retained_content, schedule_scroll_restore
        bank_refresh = previous.bindings.pop("_bank_refresh", False)
        restore_bindings(self, previous.bindings)
        KanaMemory._refresh_draft_notice(self, getattr(self, "_draft_unsaved_back", False))
        if self.page == "learning_question":
            draft = getattr(self, "_learning_draft", None)
            LearningUIMixin._course_draft_notice(self, busy=bool(draft and draft.pending_count))
        if bank_refresh:
            from .browse_bank_runtime import refresh_bank_return
            if refresh_bank_return(self, previous):
                return True
        from .personal_content_refresh import refresh_return
        if refresh_return(self, previous): return True
        if self.page == "ai_center":
            from .page_restore import rebuild_return
            rebuild_return(self, previous, self.show_ai_center)
            return True
        if self.page in DIAGNOSTIC_RUNNING:
            _ret_rt.restore_running_page(self)
            return True
        restore_header(self, previous)
        KanaMemory._update_chrome(self)
        self.title_label.text = previous.title
        mount_retained_content(self, previous)
        self._page_scroll = previous.scroll
        _swipe_rt.sync(self)
        cur_question = _kana_rt.kana_session(self).question
        if (self.page in QUESTION_PAGES | {"feedback"} and cur_question is not None
                and not _kana_rt.is_content_available(self, cur_question.content_id)):
            self.back_stack.discard(PRACTICE_PAGES)
            self._navigating = True
            try:
                self.show_question()
                self._view_key = ("show_question", None)
            finally:
                self._navigating = False
            self._sync_back_handler()
            return True
        if saw_feedback and self.page in {"question", "word_question", "ink_question"} and cur_question is feedback_question:
            # Returning after seeing the answer must not count as fresh recall.
            _kana_rt.return_from_feedback(self, self._attempt_key())
        if self.page in QUESTION_PAGES:
            if _kana_rt.sync_revealed(self, self._attempt_key()):
                _kana_rt.set_question_notice_text(self, "已查看答案或学习提示，本题不计入无提示回忆。"
                    if cur_question.kind in WORD_PRACTICE_KINDS else "已查看答案或学习提示，本题仅安排再学一次。")
            # Shown again by navigation: a must-hear prompt not yet heard starts once.
            KanaMemory._autoplay_question_prompt(self)
        if self.page == "home":
            _setup_rt.set_practice_lane(self, "main")
            self.refresh_model_ui()
            from .home_runtime import home_drawing_current
            if home_drawing_current(self, getattr(self, "_study_home", None)):
                KanaMemory._arm_home_review_refresh(self)
            else:
                self.refresh_home_actions()
            self.refresh_shared_material_notice()
        elif self.page == "progress" and getattr(self, "_progress_loading", False):
            self.show_progress()
        elif self.page == "ai_service":
            self.show_ai_service_settings()
        elif self.page == "ai_form":
            _ai_rt.restore_ai_form_on_back(self)
        elif self.page == "material_task":
            _ai_rt.restore_material_task_on_back(self)
        elif self.page == "material_tasks":
            self.show_material_tasks()
        elif self.page == "material_study":
            _mat_rt.restore_material_study(self)
        elif self.page == "settings":
            from .speaking.opt_in import restore_settings_controls
            restore_settings_controls(self)
            _views_rt.sync_settings_message(self)
            self.refresh_model_ui()
        elif self.page == "ai_proposal":
            _ai_rt.restore_ai_proposal_on_back(self)
        elif self.page == "example_detail":
            _example_rt.restore_example_detail(self)
        elif self.page == "study_path":
            self._rebase_study_selection()
        elif self.page in {"learning_wait", "kana_intro_wait"}:
            self.arm_learning_wait(getattr(self, "_learning_wait_due", None))
        elif self.page == "session_wait":
            self._review_wait_handle = self.loop.call_soon(KanaMemory._tick_review_wait, self, self._page_token)
        elif self.page == "word_drill_setup":
            _setup_rt.set_practice_lane(self, "word_romaji")
            self.refresh_word_drill_setup()
        elif self.page == "practice_setup":
            _setup_rt.set_practice_lane(self, "main")
            _setup_rt.clear_scope_inventory_cache(self)
            _setup_rt.clear_replace_slot(self)
            self.refresh_practice_setup()
        elif self.page == "cards":
            self.refresh_cards(reset=False)
        elif self.page in INK_PAGES:
            self.refresh_model_ui()
            self._schedule_ink_draw()
        schedule_scroll_restore(self, previous, only_if_changed=True)
        self._checkpoint()
        return True

    def _pitch_preferences(self):
        store = getattr(self, "store", None)
        return clean_pitch_preferences(store.get_setting(PITCH_DISPLAY_SETTING, {}) if store else {})

    def _pitch_slot(self, word, *, reading=None, size=20, masked=False,
                    plain=False, link_kana=False, compact=False, show_missing=False):
        """Refresh displayed annotations without touching saved questions or answers."""
        slot = ui.col()
        slot_ref = weakref.ref(slot)
        def render():
            current = slot_ref()
            if current is None:
                return
            preferences = KanaMemory._pitch_preferences(self)
            block = build_pitch_block(self, word, reading=reading, size=size,
                masked=masked, compact=compact, show_missing=show_missing,
                link_kana=link_kana, **preferences)
            current.clear()
            # Number-only/unknown views still need their ordinary kana reading.
            if plain and (not preferences["contour"] or block is None or
                          not getattr(block, "_pitch_has_contour", False)):
                reading_label = self.content_label if link_kana else ui.label
                current.add(reading_label(reading, size=size, bold=True, text_role="study"))
            if block is not None:
                current.add(block)
        slot._render_pitch = render
        _views_rt.register_pitch_view(self, slot_ref)
        render()
        return slot

    def change_pitch_display(self, widget=None, **kwargs):
        _views_rt.change_pitch_display(self, widget)

    def note(self, text):
        return ui.col(ui.label(text, size=12, color=MUTED, margin_bottom=0), padding=12, margin_bottom=12, background_color="#E5EEE8")

    def heading(self, text):
        return ui.label(text, size=18, bold=True, margin_top=12)

    def entry_card(self, *children, index=0):
        return ui.col(*children, padding=12, margin_bottom=10,
                   background_color=ENTRY_BACKGROUNDS[index % len(ENTRY_BACKGROUNDS)])

    def detail_entry(self, entry, index=0):
        children = [ui.label(entry.label, size=12, color=MUTED, bold=True)] if entry.label else []
        styles = {"lead": {"size": 20, "bold": True, "color": GREEN},
                  "body": {"size": 15}, "meta": {"size": 12, "color": MUTED},
                  "note": {"size": 12, "color": MUTED}}
        audio = [item for item in entry.audio if audio_file_available(item.audio)]
        anchor = next((i for i, line in enumerate(entry.lines) if line.role == "lead"), 0)
        for i, line in enumerate(entry.lines):
            if audio and i == anchor:
                children.append(ui.row(
                    self.mixed_label(*line.parts, **styles.get(line.role, styles["body"]), flex=1, columns=24),
                    *[ui.speaker_button(lambda w, a=item.audio, **kw: self.play_recording(a),
                                     f"{item.play_label}：{item.character} · {item.reading}") for item in audio]))
            else:
                children.append(self.mixed_label(*line.parts, **styles.get(line.role, styles["body"])))
        for item in audio:
            recording = item.audio
            children.append(ui.label(item.recording_label, size=12, color=MUTED))
            if recording.get("ipa") and recording["ipa"] != item.reading:
                children.append(ui.label("录音 IPA：" + recording["ipa"], size=12, color=MUTED))
            if recording.get("source_locality_label") and recording["source_locality_label"] != item.place_or_system:
                children.append(ui.label("来源地点说明：" + recording["source_locality_label"], size=12, color=MUTED))
            if recording.get("recording_scope"):
                children.append(ui.label("音频范围：" + recording["recording_scope"], size=12, color=MUTED))
            if item.kind == MIDDLE_CHINESE:
                children.append(ui.label("记音：" + item.notation_label + ("；" + item.tone_label if item.tone_label else ""), size=12, color=MUTED))
                children.append(ui.label("按所列重建体系演示，不是古代实录。", size=12, color=MUTED))
            children.extend([
                ui.label("署名：" + recording["author"] + " · " + recording["license"], size=12, color=MUTED),
                ui.button("音频出处", lambda w, a=recording, **kw: self.open_url(a["source_url"], title="音频出处",
                       summary=a["character"] + " · " + a["reading"])),
            ])
        return self.entry_card(*children, index=index)

    def detail_entries(self, entries):
        entries = tuple(entries)
        if len(entries) <= 6:
            return [self.detail_entry(entry, index) for index, entry in enumerate(entries)]
        # Android measures every native label even below the visible viewport.
        # Keep long reference lists small at first; retained views keep their
        # expansion state when the user opens an index and returns with Back.
        visible = 4
        cards = ui.col(*(self.detail_entry(entry, index) for index, entry in enumerate(entries[:visible])))
        more = ui.button(f"显示更多（还有 {len(entries) - visible} 条）", None)

        def expand(widget=None, **kwargs):
            nonlocal visible
            end = min(len(entries), visible + 6)
            # Construct this batch before attaching it to the live layout.
            batch = [self.detail_entry(entries[index], index) for index in range(visible, end)]
            cards.add(*batch)
            visible = end
            if visible == len(entries):
                section.remove(more)
            else:
                more.text = f"显示更多（还有 {len(entries) - visible} 条）"

        more.on_press = expand
        section = ui.col(cards, more)
        return [section]

    def _content_action(self, callback):
        identity = KanaMemory._content_page_key(self)

        def active(widget=None, **kwargs):
            if KanaMemory._content_page_key(self) == identity:
                return callback(widget, **kwargs)

        return active

    def disclosure(self, title, builder):
        """Keep optional information in place and retain it across Back."""
        identity = KanaMemory._content_page_key(self)
        slot = ui.col()
        toggle = ui.button(title + " ▸", None)
        opened = False

        def expand(widget=None, **kwargs):
            nonlocal opened
            if KanaMemory._content_page_key(self) != identity:
                return
            slot.clear()
            if not opened:
                slot.add(*builder())
            opened = not opened
            toggle.text = title + (" ▾" if opened else " ▸")

        toggle.on_press = expand
        return ui.col(toggle, slot)

    def pronunciation_sample_card(self, sample, index=0):
        identity = KanaMemory._content_page_key(self)
        slot = ui.col()
        toggle = ui.button("详细", None, compact=True, width=68, font_size=12, margin_left=4, margin_bottom=0)
        opened = False

        def expand(widget=None, **kwargs):
            nonlocal opened
            if KanaMemory._content_page_key(self) != identity:
                return
            slot.clear()
            if not opened:
                # Evidence only: the sample model strips duplicate readings
                # and speakers from its expandable detail entries.
                slot.add(*(self.detail_entry(entry, i) for i, entry in enumerate(sample.details)))
                slot.add(*self.source_buttons(sample.source_ids))
                urls = dict.fromkeys(audio.get("source_url") for audio in sample.audio if audio.get("source_url"))
                for url in urls:
                    slot.add(ui.button("音频出处", KanaMemory._content_action(self, lambda w, target=url, **kw:
                        self.open_url(target, title="音频出处", summary=sample.title))))
            opened = not opened
            toggle.text = "收起" if opened else "详细"

        toggle.on_press = expand
        controls = []
        for audio in sample.audio:
            controls.append(ui.speaker_button(KanaMemory._content_action(self, lambda w, a=audio, **kw: self.play_recording(a)),
                "播放" + sample.title + "：" + sample.reading))
        if sample.tts_language:
            controls.append(ui.speaker_button(KanaMemory._content_action(self, lambda w, c=sample.character, lang=sample.tts_language, **kw:
                self.speak_chinese(c, lang)), "播放" + sample.title))
        lines = [ui.label(sample.title, size=12, color=MUTED, margin_bottom=3),
            self.content_label(sample.reading, size=19, bold=True, color=GREEN, margin_bottom=3)]
        if sample.notation != "未标注":
            lines.append(ui.label(sample.notation, size=11, color=MUTED, margin_bottom=0))
        summary = ui.col(*lines, flex=1)
        return self.entry_card(ui.row(summary, ui.col(*controls), toggle), slot, index=index)

    def pronunciation_panel(self, *, dialects=(), historical=(), characters=(), context=None):
        characters = tuple(dict.fromkeys(characters))
        demonstrations = [audio for character in characters
                          for audio in self.repo.character_synthesis_for_hanzi(character)]
        samples = pronunciation_samples(dialects=dialects, historical=historical,
            demonstrations=demonstrations, system_characters=characters, context=context)
        if not samples:
            return []
        playable = [sample for sample in samples if sample.playable]
        written = [sample for sample in samples if not sample.playable]
        children = [self.heading("古汉语与方言发音")]
        children.extend(self.pronunciation_sample_card(sample, index) for index, sample in enumerate(playable))
        if written:
            children.append(self.disclosure(f"更多读音资料（仅注音 · {len(written)}）",
                lambda: [self.pronunciation_sample_card(sample, index) for index, sample in enumerate(written)]))
        related = [character for character in characters
                   if ("show_character_readings", character) != KanaMemory._content_page_key(self)]
        if related:
            children.append(self.disclosure("字源字参照", lambda: [
                ui.button("字音与异体参照 · " + character, KanaMemory._content_action(self,
                    lambda w, c=character, **kw: self.open_character_readings(c))) for character in related]))
        return children

    def kana_pronunciation_card(self, item):
        rows, recordings = [], []
        for member in voicing_family(item, self.repo.kana_list()):
            member = item if member["id"] == item["id"] else self.repo.get_kana(member["id"])
            forms = "　".join(form for form in (member.get("hiragana"), member.get("katakana")) if form)
            marked = any(mark in normalize("NFD", forms) for mark in ("\u3099", "\u309a", "゛", "゜"))
            available = [audio for audio in payload(member).get("recordings", []) if audio_file_available(audio)]
            plan = kana_audio_plan(member)
            # Prefer one consistent installed Japanese voice. Retain recordings
            # as an offline fallback and as explicitly selectable source audio.
            def play(w, p=plan, clips=tuple(available), **kw):
                if p.playable and (getattr(getattr(self, "platform", None), "tts_ready", False) or not clips):
                    self.speak_text(p.text)
                elif clips:
                    self.play_recording(clips[0])
            recordings.extend((forms, audio) for audio in available)
            controls = [ui.label(forms, size=17 if marked else 28, bold=not marked, text_role="study",
                color=GREEN, margin_bottom=0, flex=1),
                ui.label(kana_learning_romaji(member) or "依语境读音", size=17, flex=0.5, margin_right=12, margin_bottom=0)]
            if plan.playable or available:
                description = "播放日语：" + forms + (" · " + plan.label if plan.label else "")
                controls.append(ui.speaker_button(KanaMemory._content_action(self, play), description))
            rows.append(ui.row(*controls, margin_bottom=6))
            if plan.label:
                rows.append(ui.label(plan.label, size=12, color=MUTED))
        if item.get("hiragana") == "を" or item.get("katakana") == "ヲ":
            rows.append(ui.label("wo 用于区分字形；现代读音通常为 o。", size=12, color=MUTED))
        if recordings:
            def attribution():
                result = []
                for forms, audio in recordings:
                    result.extend([ui.row(ui.label(forms + " · 原录音 · " + audio["author"] + " · " + audio["license"], size=12, color=MUTED, flex=1),
                        ui.speaker_button(KanaMemory._content_action(self, lambda w, a=audio, **kw: self.play_recording(a)), "播放原录音：" + forms)),
                        ui.button("音频出处", KanaMemory._content_action(self, lambda w, a=audio, **kw:
                            self.open_url(a["source_url"], title="音频出处", summary=a.get("text", ""))))])
                return result
            rows.append(self.disclosure("音频资料", attribution))
        return self.entry_card(*rows)

    def kana_audio_overview(self, item):
        """Keep every playable version in one compact, immediately usable grid."""
        data = payload(item)
        characters = () if is_kana_combination(item) else tuple(dict.fromkeys(data.get("enrichment", {}).get("source_hanzi", [])))
        samples = ()
        if not is_kana_combination(item):
            samples = pronunciation_samples(dialects=item.get("dialects", []),
                historical=data.get("historical_reading_references") or data.get("component_historical_reading_references") or [],
                demonstrations=[audio for char in characters for audio in self.repo.character_synthesis_for_hanzi(char)],
                system_characters=characters, context=item)
        family = [item if member["id"] == item["id"] else self.repo.get_kana(member["id"])
                  for member in voicing_family(item, self.repo.kana_list())]
        choices = kana_audio_choices(item, family, samples, available=audio_file_available)
        selected = ui.col()

        def describe(choice, source=None):
            selected.clear()
            lines = [ui.label(choice.full_title, size=12, bold=True, color=GREEN, margin_bottom=3)]
            if source:
                lines.append(ui.label(source, size=12, color=MUTED, margin_bottom=3))
            if choice.reading:
                lines.append(ui.label(choice.reading, size=15, margin_bottom=3))
            if choice.notation and choice.notation != "未标注":
                lines.append(ui.label(choice.notation, size=11, color=MUTED, margin_bottom=3))
            if choice.plan and choice.plan.label and choice.plan.label not in choice.full_title:
                lines.append(ui.label(choice.plan.label, size=12, color=MUTED, margin_bottom=3))
            if choice.kana and (choice.kana.get("hiragana") == "を" or choice.kana.get("katakana") == "ヲ"):
                lines.append(ui.label("wo 用于区分字形；现代读音通常为 o。", size=12, color=MUTED))

            def evidence():
                if choice.sample:
                    children = [self.detail_entry(entry, i) for i, entry in enumerate(choice.sample.details)]
                    children.extend(self.source_buttons(choice.sample.source_ids))
                    clips = choice.sample.audio
                else:
                    children = []
                    clips = (choice.recording,) if choice.recording else choice.fallback_recordings
                    for clip in clips:
                        children.append(ui.label(clip.get("author", "") + " · " + clip.get("license", ""), size=12, color=MUTED))
                for url in dict.fromkeys(clip.get("source_url") for clip in clips if clip.get("source_url")):
                    children.append(ui.button("音频出处", KanaMemory._content_action(self,
                        lambda w, target=url, **kw: self.open_url(target, title="音频出处", summary=choice.full_title))))
                return children

            if choice.sample or choice.recording or choice.fallback_recordings:
                lines.append(self.disclosure("读音资料", evidence))
            selected.add(*lines)

        def play(choice):
            if choice.kind == "japanese":
                if choice.plan.playable and (getattr(self.platform, "tts_ready", False) or not choice.fallback_recordings):
                    describe(choice, "系统日语朗读")
                    self.speak_text(choice.plan.text)
                elif choice.fallback_recordings:
                    describe(choice, "播放原录音")
                    self.play_recording(choice.fallback_recordings[0])
                else:
                    describe(choice, "暂无可用的日语声音或原录音")
            elif choice.kind in {"recording", "sample_audio"}:
                describe(choice, "播放录音")
                self.play_recording(choice.recording)
            else:
                describe(choice, "系统朗读")
                self.speak_chinese(choice.sample.character, choice.sample.tts_language)

        controls = []
        for choice in choices:
            control = ui.button(choice.title + " 🔊", KanaMemory._content_action(self,
                lambda w, c=choice, **kw: play(c)), compact=True, multiline=True,
                font_size=12, height=48, flex=1, margin=2)
            if current_platform == "android":
                control._impl.native.setContentDescription("播放版本：" + choice.key + " · " + choice.full_title)
            controls.append(control)
        grid = []
        for start in range(0, len(controls), 3):
            cells = controls[start:start + 3]
            cells += [ui.col(flex=1, margin=2) for _ in range(3 - len(cells))]
            grid.append(ui.row(*cells))
        if choices:
            describe(next((choice for choice in choices if choice.kind == "japanese" and choice.kana["id"] == item["id"]), choices[0]))
        else:
            forms = "　".join(dict.fromkeys(form for form in (item.get("hiragana"), item.get("katakana")) if form))
            selected.add(ui.label(forms, size=22, bold=True, color=GREEN, text_role="study"), ui.label(kana_audio_plan(item).label, size=12, color=MUTED))
        current_forms = "／".join(dict.fromkeys(form for form in (item.get("hiragana"), item.get("katakana")) if form))
        children = [ui.label(current_forms + " · 读音对照", size=14, bold=True, color=GREEN, margin_bottom=4), *grid, selected]
        written = [sample for sample in samples if not sample.playable]
        if written:
            children.append(self.disclosure(f"更多读音资料（仅注音 · {len(written)}）",
                lambda: [self.pronunciation_sample_card(sample, i) for i, sample in enumerate(written)]))
        if characters:
            children.append(self.disclosure("字源字参照", lambda: [
                ui.button("字音与异体参照 · " + char, KanaMemory._content_action(self,
                    lambda w, c=char, **kw: self.open_character_readings(c))) for char in characters]))
        return ui.col(*children, margin_bottom=10)

    def resize_origin_images(self, window=None, **kwargs):
        window = window or self.main_window
        # Screen padding (16 each side), then the card's padding (12 each side).
        for view in tuple(self._origin_image_views):
            columns = getattr(view, "_origin_columns", 1)
            width = max(1, int((int(window.size.width) - 32 - 8 * (columns - 1)) / columns) - 24)
            if view.style.width != width:
                view.style.width = width
                view.refresh()

    def origin_image_cards(self, item, *, compact=False, references=False):
        cards, source_ids = [], []
        columns = 2 if compact else 1
        width = max(1, int((int(self.main_window.size.width) - 32 - 8 * (columns - 1)) / columns) - 24)
        for image in self.origin_images.for_kana(item):
            if references:
                image = image.teaching_reference()
                if image is None:
                    continue
            try:
                # Only width is set so every backend preserves the aspect ratio.
                # Each widget owns its image; Windows can dispose its native bitmap.
                view = toga.ImageView(image=image.path, style=Pack(width=width, margin_bottom=0))
            except (OSError, ValueError):
                continue
            self._origin_image_views.add(view)
            view._origin_columns = columns
            view._native_image_description = image.label
            card = self.entry_card(ui.label(image.label, size=12, color=MUTED, bold=True, margin_bottom=2),
                                   view, index=len(cards))
            if compact:
                card.style.flex = 1
                card.style.margin_right = 4
            cards.append(card)
            source_ids.extend(image.source_ids)
        if compact:
            cards = [ui.row(*cards[start:start + 2]) for start in range(0, len(cards), 2)]
            for row in cards:
                row._origin_pair = len(row.children) == 2
        return cards, list(dict.fromkeys(source_ids))

    def origin_review_cards(self, item):
        notes = list(dict.fromkeys(image.review_note for image in self.origin_images.for_kana(item)
                                  if image.review_note))
        children = [ui.label(note, size=13, color=MUTED) for note in notes]
        cards, _ = self.origin_image_cards(item, references=True)
        if cards and not notes:
            children.append(ui.label("以下为现代作者的教学示意，尚不能作为历史中间字形或年代顺序的证据。",
                                  size=12, color=MUTED))
        children.extend(cards)
        return children

    def chinese_tts_cards(self, characters):
        characters = list(dict.fromkeys(c for c in characters if isinstance(c, str) and len(c) == 1))
        if not characters:
            return []
        cards = [self.heading("现代汉字 · 系统合成"),
                 self.note("系统按字自动选音，多音字可能与词典所列读法不同。首次需在设置中下载普通话或粤语音包；不代替地方字音和中古拟音。")]
        for index, character in enumerate(characters):
            cards.append(self.entry_card(ui.label(character, size=23, bold=True, color=GREEN),
                ui.row(ui.label("普通话 · 自动选音", flex=1), ui.speaker_button(lambda w, c=character, **kw: self.speak_chinese(c, "cmn"), f"普通话系统示范：{character}")),
                ui.row(ui.label("香港粤语 · 自动选音", flex=1), ui.speaker_button(lambda w, c=character, **kw: self.speak_chinese(c, "yue"), f"香港粤语系统示范：{character}")), index=index))
        return cards

    def character_synthesis_cards(self, characters):
        cards, sources = [], []
        for character in dict.fromkeys(characters):
            for audio in self.repo.character_synthesis_for_hanzi(character):
                try:
                    if not recording_path(Path(__file__).parent / "resources", audio).is_file():
                        continue
                except (OSError, ValueError):
                    continue
                if not cards:
                    cards += [self.heading("方言 · 合成示范"),
                              self.note("模型按字形自动选音，尚未经过母语者审听；不表示与各条词典注音一致。")]
                cards.append(self.entry_card(
                    ui.label(audio["locality_label"], size=12, color=MUTED, bold=True),
                    ui.row(ui.label(character, size=23, bold=True, color=GREEN, flex=1),
                        ui.speaker_button(lambda w, a=audio, **kw: self.play_recording(a), f"播放{audio['locality_label']}示范：{character}")),
                    ui.label("合成示范 · 待审听", size=13),
                    ui.label("模型：" + audio["model_id"] + " · " + audio["model_variant"], size=12, color=MUTED),
                    ui.label(short(audio.get("limitations_zh", ""), 150), size=12, color=MUTED),
                    ui.label("署名：" + audio["author"] + " · " + audio["license"], size=12, color=MUTED),
                    ui.button("合成音出处", lambda w, a=audio, **kw: self.open_url(a["source_url"], title="合成音出处",
                        summary=a["character"] + " · " + a["locality_label"] + "\n" + a.get("method_zh", ""))), index=len(cards) - 2))
                sources.extend([*audio["source_ids"], *audio.get("prompt_source_ids", [])])
        return cards, list(dict.fromkeys(sources))

    def mixed_label(self, *parts, size=14, color=INK, bold=False, wrap=True, columns=None, study_content=False, **style):
        """Only ContentText is linkable; ordinary strings remain UI copy."""
        text, spans = self.kana_links.render(parts, columns=(columns or max(12, round(40 * 14 / max(14, size)))) if wrap and current_platform != "android" else None)
        current_key = self._content_page_key()
        if current_key and current_key[0] == "show_kana_detail":
            spans = [span for span in spans if span["kana_id"] != current_key[1]]
        widget = ui.label(text, size=size, color=color, bold=bold, wrap=False, **style)
        linked = not spans or self.platform.link_kana_label(widget, spans, self.open_content_kana)
        if study_content and current_platform == "android":
            # Caller identifies the Japanese fields; ContentText by itself only
            # grants link eligibility and also occurs in Chinese/English prose.
            offset, ranges = 0, []
            for part in parts:
                value = part.text if isinstance(part, ContentText) else part
                if isinstance(part, ContentText) and value:
                    ranges.append((offset, offset + len(value)))
                offset += len(value)
            configure_study_ranges(widget, ranges)
        if linked:
            return widget
        # Desktop preview fallback: native Android uses inline text links.
        targets = {span["kana_id"]: span["text"] for span in spans}
        actions = [ui.button(text, lambda w, kid=kid, **kw: self.open_content_kana(kid), compact=True, flex=1, margin=2, text_role="study")
                   for kid, text in targets.items()]
        return ui.col(widget, *[ui.row(*actions[i:i + 5]) for i in range(0, len(actions), 5)])

    def content_label(self, text, **style):
        return self.mixed_label(ContentText(str(text)), **style)

    def _attempt_key(self):
        return _kana_rt.attempt_key(self)

    def _content_page_key(self):
        # Page builders create labels before screen() commits the new identity.
        key = getattr(self, "_render_key", None) or self._view_key
        return ("show_kana_detail", key[1]) if key and key[0] == "show_kana_readings" else key

    def _mark_lookup_assisted(self):
        key = self._attempt_key()
        session = _kana_rt.kana_session(self)
        pending_question = self.page in QUESTION_PAGES or any(
            page.name in QUESTION_PAGES and _kana_rt.binding_attempt_key(page.bindings) == key
            for page in self.back_stack.pages
        )
        if session.session_id is not None and pending_question and _kana_rt.mark_lookup_assisted(self, key):
            self._checkpoint()
            if self.page in QUESTION_PAGES:
                _kana_rt.set_question_notice_text(self, "已查看学习提示，本题不计入无提示回忆。"
                    if session.question.kind in WORD_PRACTICE_KINDS else "已查看学习提示，本题仅安排再学一次。")

    def _preview_link(self, key, title, message, open_detail, *, assisted=False, action="查看详情"):
        """Show a terminal text preview; only its explicit action may navigate."""
        if key == self._content_page_key() or self._preview_pending is not None:
            return
        if self.page in PRACTICE_PAGES:
            if assisted:
                self._mark_lookup_assisted()
            self._show_practice_preview(key, title, message, open_detail,
                                        action="详细" if action == "查看详情" else action)
            return
        pending = self._preview_pending = object()
        page_token, origin_key = self._page_token, self._view_key

        async def show():
            try:
                if self._preview_pending is not pending or self._page_token != page_token:
                    return
                if assisted:
                    self._mark_lookup_assisted()
                pitch = None
                if key[0] == "show_word_detail":
                    preferences = KanaMemory._pitch_preferences(self)
                    word = self.repo.get_word(key[1])
                    if isinstance(word, dict) and any(preferences.values()):
                        pitch = {"record": word, "preferences": preferences}
                accepted = await self.platform.preview_index(title, message, action=action,
                    **({"pitch": pitch} if pitch else {}))
                if (accepted and self._preview_pending is pending and self._page_token == page_token
                        and self._view_key == origin_key and key != self._content_page_key()):
                    open_detail()
            except Exception as exc:
                if self._preview_pending is pending and self._page_token == page_token:
                    self.alert(str(exc))
            finally:
                if self._preview_pending is pending:
                    self._preview_pending = None
        self.loop.create_task(show())

    def _show_practice_preview(self, key, title, message, open_detail=None, *, action="详细"):
        """Keep practice explanations in the page, with one explicit detail action."""
        slot = self.practice_preview_slot
        origin_page, attempt = self.page, self._attempt_key()
        card = None

        def active():
            return (self.page == origin_page and self._attempt_key() == attempt
                    and self.practice_preview_slot is slot and card in slot.children)

        def open_selected(widget=None, **kwargs):
            if active() and key != self._content_page_key():
                open_detail()

        def collapse(widget=None, **kwargs):
            if active():
                slot.clear()

        actions = [ui.button(action, open_selected, width=52 if action == "详细" else 76,
                          compact=True, font_size=13, margin_left=4, margin_bottom=0)] if open_detail else []
        actions.append(ui.button("收起", collapse, width=48, compact=True, font_size=13,
                              margin_left=4, margin_bottom=0))
        summary = ui.col(ui.label(title, size=11, color=MUTED, margin_bottom=2),
                      ui.label(message, size=13, margin_bottom=0), flex=1)
        content = ui.col(ui.row(summary, *actions), padding=8, margin_bottom=8,
                      background_color=ENTRY_BACKGROUNDS[1])
        if key and key[0] == "show_word_detail":
            word = self.repo.get_word(key[1])
            if isinstance(word, dict):
                content.add(KanaMemory._pitch_slot(self, word, size=15, compact=True))
        # These pages reserve the remaining height for a keyboard or ink canvas.
        card = (toga.ScrollContainer(content=content, horizontal=False, style=Pack(height=120))
                if self.page in {"word_question", "ink_question"} else content)
        slot.clear()
        slot.add(card)

    def open_content_kana(self, kana_id):
        key = ("show_kana_detail", kana_id)
        if key == self._content_page_key():
            return
        item = self.repo.get_kana(kana_id)
        if item:
            preview = compact_kana_preview(item) if self.page in PRACTICE_PAGES else kana_preview(item)
            self._preview_link(key, "假名速览", preview, lambda: self.show_kana_detail(kana_id), assisted=True)

    def open_table_kana(self, kana_id):
        """The kana table is the one direct-navigation index."""
        if ("show_kana_detail", kana_id) == self._content_page_key():
            return
        if self.repo.get_kana(kana_id):
            self._mark_lookup_assisted()
            self.show_kana_detail(kana_id)

    def open_content_word(self, word_id):
        key = ("show_word_detail", word_id)
        if key == self._content_page_key():
            return
        word = self.repo.get_word(word_id)
        if word:
            preview = compact_word_preview(word) if self.page in PRACTICE_PAGES else word_preview(word)
            self._preview_link(key, "词条速览", preview, lambda: self.show_word_detail(word_id), assisted=True)

    def open_content_source(self, source):
        key = ("show_source", source.get("id", source.get("title")))
        self._preview_link(key, "来源速览", source_preview(source), lambda: self.show_source(source), assisted=True)

    def word_link(self, word, reading=None):
        reading = reading or word["reading"]
        reading_view = KanaMemory._pitch_slot(self, word, reading=reading, size=18,
            plain=True, compact=True, link_kana=True)
        description = ui.col(flex=1, margin_right=6)
        if word["form"] != reading:
            description.add(self.content_label(word["form"], size=18, bold=True, text_role="study"))
        description.add(reading_view, ui.label(romanize_kana(reading), size=14, color=GREEN))
        children = [description]
        if ("show_word_detail", word["id"]) != self._content_page_key():
            children.append(ui.button("词条", lambda w, wid=word["id"], **kw: self.open_content_word(wid), width=68))
        return ui.col(ui.row(*children), margin_bottom=4)

    @page_view(replace=True)
    def show_home(self, widget=None, *, _defer_course_overview=None, **kwargs):
        if (getattr(self, "page", None) in FOCUSED_PAGES and
                not getattr(self, "_returning_home", False)):
            KanaMemory.request_practice_exit(self)
            return
        from .study_goal import disarm
        disarm(self)
        if (getattr(self, "page", None) == "study_path"
                and not getattr(self, "_returning_home", False)
                and KanaMemory._has_pending_study_removals(self)):
            def _proceed_home():
                self._returning_home = True
                try:
                    self.show_home()
                finally:
                    self._returning_home = False

            KanaMemory._apply_study_path_removals_and_leave(self, destination="home", proceed=_proceed_home)
            return
        if KanaMemory._activate_practice_lane(self, "main") is False:
            return
        # the home page ends extra practice.
        from .extra_practice_runtime import end_extra_practice
        end_extra_practice(self)
        # One showing of the page: its four widgets; the study-path home fills them in.
        from .home_runtime import (HomeShowing, course_overview_needs_worker, home_drawing_current,
                                   saved_home, schedule_home_course_overview)
        previous = getattr(self, "_study_home", None)
        warm_navigation = _defer_course_overview is None
        saved = saved_home(self)
        reuse = warm_navigation and home_drawing_current(self, saved)
        if warm_navigation:
            from .home_runtime import defer_initial_course_overview
            # A cached count can still require a complete redraw of the routes
            # and teaching offers. Yield between these parts on a native return.
            native = getattr(getattr(self, "_native_ui", None), "host", None) is not None
            _defer_course_overview = not reuse and (
                (native and defer_initial_course_overview(self)) or course_overview_needs_worker(self, scoped=True))
        showing = self._study_home = HomeShowing(
            stats_label=ui.label("", size=14, margin_bottom=0),
            action_slot=ui.col(padding=16, margin_bottom=12, background_color=WHITE),
            secondary_slot=ui.col(margin_bottom=8), material_slot=ui.col(margin_bottom=8),
            loading_course_overview=_defer_course_overview)
        try:
            if _defer_course_overview:
                showing.action_slot.add(ui.button("继续学习", self.continue_initial_home))
                from .home_runtime import keep_visible
                keep_visible(self, showing)
            elif reuse:
                self.refresh_study_home(reuse=saved)
            else:
                self.refresh_home_actions()
        except BaseException:
            # A read failed before anything was shown: the app keeps the showing it
            # had, its widgets and its next change moment, and the error goes on.
            if previous is None:
                del self._study_home
            else:
                self._study_home = previous
            raise
        self.refresh_shared_material_notice()
        from .native_study_pages import home_page, native_args
        def source():
            return home_page(self, showing)
        source.mount_compat = showing.mount_compat
        self.screen("home", "今日学习",
            showing.action_slot, showing.secondary_slot, showing.material_slot,
            self.entry_card(ui.label("学习概况", size=14, color=MUTED, bold=True),
                            showing.stats_label),
            ui.button("针对性练习 · 问 AI", self.show_tutor_center, multiline=True),
            ui.button("继续掌握检查" if _ret_rt.has_active_diagnostic(self) else "检查掌握情况", self.show_retention_check_center, multiline=True),
            ui.button("学习记录", self.show_progress, multiline=True),
            **native_args(source),
        )
        if warm_navigation and _defer_course_overview and self.page == "home":
            schedule_home_course_overview(self, showing)
        KanaMemory._arm_home_review_refresh(self)

    def refresh_home_actions(self, *, _synchronous=False):
        showing = getattr(self, "_study_home", None)
        if getattr(showing, "loading_course_overview", False):
            return
        if not _synchronous and getattr(self, "page", None) == "home":
            from .home_runtime import (course_overview_needs_worker, defer_initial_course_overview,
                                       home_drawing_current, keep_visible, schedule_home_course_overview)
            native = getattr(getattr(self, "_native_ui", None), "host", None) is not None
            if native and home_drawing_current(self, showing):
                KanaMemory._arm_home_review_refresh(self)
                return
            if ((native and showing is not None and defer_initial_course_overview(self))
                    or course_overview_needs_worker(self, scoped=True)):
                showing.loading_course_overview = True
                keep_visible(self, showing)
                schedule_home_course_overview(self, showing)
                native_ui = getattr(self, "_native_ui", None)
                if native_ui is not None:
                    native_ui.request_refresh()
                return
        self.refresh_study_home()

    def continue_initial_home(self, widget=None):
        from .home_runtime import cancel_home_course_overview, stop_course_overview_worker

        showing = getattr(self, "_study_home", None)
        if getattr(showing, "starting", False):
            return
        if getattr(showing, "preparing_path", False):
            if not showing.continue_after_path:
                showing.continue_after_path = True
                self._native_ui.request_refresh()
            return
        if showing is not None:
            showing.starting = True
        try:
            cancel_home_course_overview(self)
            stop_course_overview_worker(self)
            presenter = self.study_arrangement().presenter
            if presenter.orientation_due():
                presenter.showed_orientation()
                return self.show_study_orientation(then=lambda: self.continue_study_path(widget))
            return self.continue_study_path(widget)
        finally:
            if showing is not None and getattr(self, "page", None) == "home":
                showing.starting = False

    def open_home_word_drill(self, widget=None, **kwargs):
        _setup_rt.open_home_word_drill(
            self,
            remaining_fn=lambda pending: KanaMemory._word_drill_remaining(self, pending),
            needs_update_fn=lambda pending: KanaMemory._word_drill_needs_update(self, pending),
        )

    def _arm_home_review_refresh(self):
        if getattr(self, "page", None) != "home" or not hasattr(self, "loop"):
            return
        KanaMemory._cancel_review_wait(self)
        from .home_runtime import home_refresh_due
        if home_refresh_due(getattr(self, "_study_home", None)):
            # Start on the next event-loop turn, as on the waiting page.
            self._review_wait_handle = self.loop.call_soon(
                KanaMemory._tick_home_review, self, self._page_token)

    def _tick_home_review(self, token):
        if self.page != "home" or self._page_token != token:
            return
        self._review_wait_handle = None
        from .home_runtime import HOME_CHECK_SECONDS, home_refresh_due, home_refresh_held
        due = home_refresh_due(self._study_home)  # the next change or the end of the study day
        delay = (due - app_clock.local_now(due.tzinfo)).total_seconds() if due else 0
        if delay <= 0 and not home_refresh_held(self):
            self.refresh_home_actions()
        else:
            # Recheck infrequently for clock changes (a suspended process included), without saving progress.
            # Armed from a native-callback chain: wake Toga Android's loop.
            self._review_wait_handle = call_later_awake(self.loop, min(HOME_CHECK_SECONDS, delay)
                if delay > 0 else HOME_CHECK_SECONDS, KanaMemory._tick_home_review, self, token)

    def show_due_practice(self, group):
        _setup_rt.show_due_practice(self)

    def show_new_batch(self, widget=None, **kwargs):
        _setup_rt.show_new_batch(self)

    @staticmethod
    def _clean_preferences(value):
        return clean_preferences(value)

    @staticmethod
    def _enabled_preference_kinds(preferences):
        return enabled_preference_kinds(preferences)

    def _set_queue_kind_policy(self, session_id, kinds):
        set_queue_kind_policy(self.store, session_id, kinds, getattr(self, "_practice_preferences", {}))

    def _queue_kinds(self, pending):
        """Resolve the same effective policy for display and actual resumption."""
        return _kana_rt.queue_kinds(self, pending)

    def _lazy_practice_questions(self):
        return _kana_rt.lazy_questions(self)

    def _prepared_pending(self, prepared):
        return _kana_rt.prepared_pending(self, prepared, lazy=KanaMemory._lazy_practice_questions(self))

    def _reconcile_practice_kinds(self, pending=None):
        return _kana_rt.reconcile_practice_kinds(
            self, pending, lazy=KanaMemory._lazy_practice_questions(self), error_message_fn=error_message,
        )

    def _checkpoint_mark(self, signature):
        return _kana_rt.checkpoint_mark(self, signature)

    def _checkpoint(self):
        if _backup_rt.is_busy(self):
            return False
        KanaMemory.save_material_reference_draft(self)
        if getattr(self, "page", "").startswith("ai_"):
            return
        if getattr(self, "page", "") in REPORT_PAGES:
            return
        if getattr(self, "page", None) in LEARNING_PAGES | VERB_PAGES | {"learning_feedback_detail"}:
            return
        result = _kana_rt.save_checkpoint(self, lazy=KanaMemory._lazy_practice_questions(self))
        if not result.ok:
            return KanaMemory._checkpoint_failed(self, result.error)
        if result.wrote:
            KanaMemory._clear_busy_notice(self)

    BUSY_SAVE_NOTICE = "草稿暂未保存（数据库正忙），继续操作时会自动重试。"
    DRAFT_UNSAVED_EXIT = "草稿未保存，请稍后再试。"
    DRAFT_UNSAVED_NOTICE = "草稿暂未保存（数据库正忙），继续操作时会自动重试。"
    DRAFT_RETRY_DELAY = 2.0

    def _unsaved_notice(self, *, exiting=False):
        from .course_answer_runtime import pending_course_scope
        scope = pending_course_scope(self)
        if scope:
            action = "请稍后再退出。" if exiting else "继续操作时会重试，请先别关闭应用。"
            other = "其他更改也未保存。" if notices(self).other_failed else ""
            return f"有 {scope}的输入暂未保存。{other}{action}"
        return KanaMemory.DRAFT_UNSAVED_EXIT if exiting else KanaMemory.DRAFT_UNSAVED_NOTICE

    def _refresh_draft_notice(self, unsaved):
        label = getattr(self, "_draft_notice_label", None)
        if label is not None:
            text = KanaMemory._unsaved_notice(self) if unsaved else ""
            if label.text != text:
                label.text = text
                request_native_refresh(self)

    def _refresh_course_banner(self):
        draft = getattr(self, "_learning_draft", None)
        KanaMemory._refresh_draft_notice(self, notices(self).other_failed or bool(draft and draft.pending_count))

    def _checkpoint_failed(self, exc):
        """A lock timeout is a quiet, retryable status; other errors still alert.

        Either way the caller sees False (navigation that needs a save stops).
        The next keystroke, page change or submit retries; nothing loops here.
        """
        if is_database_locked(exc):
            from .diagnostic_events import record_error
            record_error("practice_draft", "save", exc)
            notice = _kana_rt.question_notice(self)
            if getattr(self, "page", None) in PRACTICE_PAGES and notice is not None:
                text = getattr(notice, "text", "") or ""
                if KanaMemory.BUSY_SAVE_NOTICE not in text:
                    notice.text = (text + "\n" if text else "") + KanaMemory.BUSY_SAVE_NOTICE
                return False
            self.alert("数据库正忙，未完成练习暂未保存，请稍后重试。")
            return False
        self.alert("未完成练习暂未保存：" + error_message(exc))
        return False

    def _clear_busy_notice(self):
        notice = _kana_rt.question_notice(self)
        text = getattr(notice, "text", None)
        if isinstance(text, str) and KanaMemory.BUSY_SAVE_NOTICE in text:
            notice.text = text.replace("\n" + KanaMemory.BUSY_SAVE_NOTICE, "").replace(KanaMemory.BUSY_SAVE_NOTICE, "")

    def _kana_draft(self):
        runtime = _kana_rt.kana_runtime(self)
        draft = runtime.kana_draft_state
        if draft is None:
            loop = getattr(self, "loop", None)
            if loop is None or not callable(getattr(loop, "call_later", None)):
                return None
            draft = runtime.kana_draft_state = DraftDebouncer(loop_scheduler(loop),
                lambda: KanaMemory.flush_kana_draft(self))
        return draft

    def _kana_draft_key(self):
        session = _kana_rt.kana_session(self)
        return (session.session_id, session.question_index, getattr(self, "page", None), session.question)

    def _keystroke_checkpoint(self):
        """Keystrokes change memory/screen at once; the checkpoint follows ≤0.25 s later.

        The same _checkpoint runs (same state, same dedup mark), only later.
        flush_kana_draft forces it before submit, navigation and backgrounding.
        """
        draft = KanaMemory._kana_draft(self)
        if draft is None:
            return self._checkpoint()
        draft.accept(KanaMemory._kana_draft_key(self))

    def flush_kana_draft(self):
        """Synchronously save a pending keystroke checkpoint; None if none pending."""
        runtime = _kana_rt.peek_runtime(self)
        draft = runtime.kana_draft_state if runtime is not None else None
        pending = draft.flush_now() if draft is not None else None
        if pending is None:
            return None
        key = pending[0]
        if key[:3] != KanaMemory._kana_draft_key(self)[:3] or key[3] is not _kana_rt.kana_session(self).question:
            # Every page/question change flushes first; a stale timer has nothing left to save.
            return None
        saved = self._checkpoint()
        if saved is False:
            draft.requeue(*pending)  # The next forced flush must try again.
        return saved

    def flush_drafts(self):
        """Forced flush of every debounced draft and pending settings input.

        Called before submit, page changes, back, exit and backgrounding, while
        the page that owns the draft is still current. False when a write hit
        a lock timeout; that draft stays queued for the next forced flush.
        """
        result = KanaMemory.flush_kana_draft(self)
        learning = getattr(self, "flush_learning_draft", None)
        course_failed = callable(learning) and learning() is False
        pages = KanaMemory.save_material_reference_draft(self)
        if pages is False:
            result = False
        for name in ("flush_ai_drafts", "flush_diagnostic_dialogue_draft", "flush_diagnostic_scope_draft"):
            flush = getattr(self, name, None)
            if callable(flush) and flush() is False:
                result = False
        if KanaMemory._apply_text_input(self, leaving=True) is False:
            result = False
        record_other_failure(self, result is False)
        if course_failed:
            result = False
        KanaMemory._refresh_draft_notice(self, result is False)
        return result

    def _visibility_changed(self, visible, at=None):
        from .home_runtime import home_drawing_current
        from .learning_runtime import study_visibility
        study_visibility(self, visible, at)
        if not visible:
            interrupt_listening(self)
            # Android may kill a backgrounded process without further callbacks.
            flush_editor(self)
            if KanaMemory.flush_drafts(self) is False:
                KanaMemory._retry_drafts_later(self)
            draft = getattr(self, "_learning_draft", None)
            notices(self).retry_courses_on_resume = bool(draft and draft.pending_count)
        elif notices(self).retry_courses_on_resume:
            notices(self).retry_courses_on_resume = False
            draft = getattr(self, "_learning_draft", None)
            if draft is not None and draft.pending_count:
                # The background timer can be suspended. Retry only the outstanding course inputs.
                self.flush_learning_draft()
        self.activity_visibility(visible, at)
        if (visible and getattr(self, "page", None) == "home" and getattr(self, "_study_home", None)
                and not home_drawing_current(self, self._study_home)):
            self.refresh_home_actions()

    def _retry_drafts_later(self):
        """One delayed forced flush after a backgrounding flush hit a lock timeout."""
        loop = getattr(self, "loop", None)
        if getattr(self, "_draft_retry_handle", None) is not None or not callable(getattr(loop, "call_later", None)):
            return
        def retry():
            self._draft_retry_handle = None
            KanaMemory.flush_drafts(self)  # Once only; the next action or flush retries again.
        self._draft_retry_handle = call_later_awake(loop, KanaMemory.DRAFT_RETRY_DELAY, retry)

    def resume_practice(self, widget=None, *, preserve_audio=False, **kwargs):
        lazy = KanaMemory._lazy_practice_questions(self)
        pending, prepared, aborted = _kana_rt.begin_resume(
            self, prepared=kwargs.get("_prepared"), lazy=lazy, error_message_fn=error_message,
        )
        if aborted:
            return
        if not pending:
            self.show_home()
            return
        session = _kana_rt.kana_session(self)
        if session.question_index >= len(session.questions):
            self.back_stack.discard(PRACTICE_PAGES)
            self.show_question(**({} if prepared is None else {"_prepared": prepared}))
            return
        state = pending["state"]
        self.back_stack.discard(PRACTICE_PAGES)
        runtime = _kana_rt.kana_runtime(self)
        runtime.restoring_practice = True
        try:
            original_question = session.questions[session.question_index]
            original_index = session.question_index
            runtime.resume_draft = None
            if not state.get("feedback_pending") and (state.get("word_answer") or state.get("word_conversion_source")):
                from .session_content import fingerprint
                runtime.resume_draft = (session.attempt_key, fingerprint(original_question))
            if kwargs.get("_first_teaching"):
                self.show_question(_first_teaching=True,
                    _first_teaching_targets=kwargs.get("_first_teaching_targets"))
            else:
                self.show_question(**({} if prepared is None else {"_prepared": prepared}))
            if self.page not in QUESTION_PAGES:
                runtime.restoring_practice = False
                self._checkpoint()
                return
            state = _kana_rt.resolve_restored_state(self, original_index, original_question, state, lazy=lazy)
            if preserve_audio and state.get("question_audio_ok"):
                # Appending keeps the current attempt alive. A normal reopen
                # still asks for fresh playback before an unsubmitted answer.
                _kana_rt.mark_audio_played(self, True)
            question = _kana_rt.kana_session(self).question
            if question.kind in KANA_WORD_PRACTICE_KINDS | {"romaji_kana_full"}:
                word_ans = state.get("word_answer", "")
                _kana_rt.replace_session(self, word_answer=word_ans)
                _kana_rt.set_word_answer_text(self, ui.wrapped(word_ans or "＿", columns=18))
                if question.kind in WORD_PRACTICE_KINDS:
                    from .romaji_input_ui import restore_word_converter
                    restore_word_converter(self, state)
                    label = _kana_rt.word_answer_label(self)
                    if callable(getattr(label, "restore_spelling", None)):
                        label.restore_spelling(state)
            elif question.kind == "word_romaji":
                if "word_romaji_parts" in state:
                    plan = word_romaji_unit_plan(question, state["word_romaji_plan"])
                    _kana_rt.set_word_romaji_units(self, plan, state["word_romaji_parts"], unit_mode=True)
                    KanaMemory._refresh_word_romaji_units(self)
                elif state.get("feedback_pending"):
                    # Preserve already selected legacy whole-word feedback.
                    _kana_rt.replace_session(self, word_romaji_unit_mode=False)
            elif question.kind == "kana_romaji":
                romaji_ans = state.get("romaji_answer", "")
                _kana_rt.replace_session(self, romaji_answer=romaji_ans)
                _kana_rt.romaji_input(self).value = romaji_ans
            elif question.kind in {"kana_handwriting", "romaji_handwriting"}:
                _ink_rt.restore_strokes(
                    self,
                    state.get("strokes", []),
                    ink_width=state.get("ink_width", 360),
                    ink_height=state.get("ink_height", 210),
                )
                self._redraw_ink()
            if _kana_rt.kana_evidence(self).answer_revealed:
                _kana_rt.set_question_notice_text(self, "已查看答案或学习提示，本题不计入无提示回忆。"
                    if question.kind in WORD_PRACTICE_KINDS else "已查看答案或学习提示，本题仅安排再学一次。")
            if state.get("feedback_pending"):
                _kana_rt.restore_feedback_evidence(
                    self,
                    audio_ok=(question.kind not in LISTENING_PRACTICE_KINDS or state.get("question_audio_ok", False)),
                    submitted_at=state.get("submitted_at_utc"),
                    duration_ms=state.get("answer_duration_ms", 0),
                )
                self.check_answer(state.get("answered_text", ""))
        finally:
            runtime.resume_draft = None
            runtime.restoring_practice = False
        self._checkpoint()
        from .native_answer_ui import refresh
        refresh(self)

    async def export_learning_backup(self, widget=None, **kwargs):
        from .backup_ui import export
        await export(self)

    async def export_previous_backup(self, widget=None, **kwargs):
        from .backup_ui import export
        await export(self, previous=True)

    async def import_learning_backup(self, widget=None, **kwargs):
        from .backup_ui import restore
        await restore(self)

    async def convert_legacy_learning_records(self, widget=None, **kwargs):
        from .backup_ui import convert_legacy
        await convert_legacy(self)

    async def export_scoped_learning_records(self, options):
        from .backup_ui import export_scoped
        await export_scoped(self, options)

    async def clean_learning_history_records(self, options):
        from .backup_ui import clean_history
        await clean_history(self, options)

    async def delete_learning_data(self, widget=None, **kwargs):
        await _views_rt.delete_learning_data(
            self,
            dialog_builder=lambda: toga.ConfirmDialog(
                "删除学习数据？",
                "将清空学习进度、答题记录、复习计划、未完成练习及暂停／暂缓标记。\n"
                "练习设置、词库、语音与手写模型、备份文件会保留。\n"
                "此操作无法撤销；需要保留记录，请先取消并导出学习备份。",
            ),
            cancel_practice_start_fn=lambda: KanaMemory._cancel_practice_start(self),
        )

    def model_label(self):
        from .app_views import display as _views_display
        return _views_display.model_label(self.model_state)

    def _services_summary(self):
        from .app_views import display as _views_display
        return _views_display.services_summary(self.model_state, bool(self.platform.tts_ready))

    def model_controls(self, compact=False):
        return _views_rt.build_model_controls(self, compact=compact)

    def refresh_model_ui(self):
        _views_rt.refresh_model_ui(
            self,
            ink_pages=INK_PAGES,
            refresh_ink_action_fn=lambda: KanaMemory._refresh_ink_action(self),
        )

    async def check_model(self, widget=None, **kwargs):
        await _views_rt.check_model(self)

    @page_view()
    def show_kana(self, widget=None, *, library_tab=None, library_return=None,
                  library_restore_scroll=False, **kwargs):
        from .native_study_pages import kana_library, native_args

        handles = _views_rt.build_kana_page(self, large_table=ui.font_scale() > 1.2)
        filter_control = handles.binding.kana_filter
        if library_return is not None and library_return.kana_filter in tuple(filter_control.items):
            filter_control.value = library_return.kana_filter

        def native():
            if library_return is not None:
                from dataclasses import replace
                from .learning_runtime import remember_native_library_visit
                remember_native_library_visit(self, replace(library_return, kana_filter=str(filter_control.value)))
            page = kana_library(handles.children, library_tab)
            if page is not None:
                page.restore_root_scroll = library_restore_scroll
            return page

        self.screen("kana", "假名表", *handles.children, scroll=handles.scroll,
                    **native_args(native))
        self.refresh_kana()

    def refresh_kana(self, widget=None, **kwargs):
        _views_rt.refresh_kana(
            self,
            is_android=current_platform == "android",
            table_rows_fn=lambda items: KanaMemory._kana_table_rows(self, items),
            status_label_fn=lambda: ui.label("正在展开全部假名…", size=12, color=MUTED),
        )

    def _kana_table_rows(self, items):
        # Reserve a narrow row-name gutter and five equal vowel columns. Compact
        # native buttons have no horizontal padding, so combinations fit phones.
        longest_form = max((len(item.get(script) or "") for item in items
                            for script in ("hiragana", "katakana")), default=1)
        cell_width = max(round((longest_form * 17 * 96 / 72 + 4) * ui.font_scale()) if ui.font_scale() > 1.2 else 42,
                         int((self.main_window.size.width - 86) / 5))
        gutter_width = round(30 * ui.font_scale())

        def cell(entries, background):
            children = []
            for item in entries:
                forms = list(dict.fromkeys(f for f in (item.get("hiragana"), item.get("katakana")) if f))
                children.append(ui.button("\n".join(forms), lambda w, kid=item["id"], **kw: self.open_table_kana(kid),
                                       width=cell_width, height=74 if len(forms) > 1 else 46,
                                       font_size=17, margin_bottom=0, multiline=True, text_role="study",
                                       background_color=background, compact=True))
                children[-1]._feedback_fragment = {"kind": "kana_table_cell", "target_id": item["id"],
                    "forms": list(forms), "category": item["category"], "romaji": item.get("romaji")}
                children.append(ui.label(kana_learning_romaji(item) or "—", size=12, wrap=False,
                                      text_align="center", color=MUTED, margin_bottom=6))
            return ui.col(*children, width=cell_width, margin=2, background_color=background)

        history_heading = False
        def table_row(*children):
            widget = ui.row(*children)
            widget._kana_browse_row = True
            return widget

        for section in merge_voicing_sections(build_kana_table(items)):
            if section.historical and not history_heading:
                yield self.heading("历史字形 · 现代通常不用")
                yield ui.label("单独保留历史资料；不混入上方现代假名。", size=12, color=MUTED)
                history_heading = True
            yield self.heading(section.title)
            if section.rows:
                yield table_row(ui.label("行", width=gutter_width, size=12, wrap=False, color=MUTED),
                    *[ui.label(vowel, width=cell_width, margin=2, size=15, bold=True,
                            wrap=False, text_align="center", color=GREEN) for vowel in VOWELS])
                for index, spec in enumerate(section.rows):
                    background = ENTRY_BACKGROUNDS[index % len(ENTRY_BACKGROUNDS)]
                    yield table_row(ui.label(spec.label, width=gutter_width, size=12,
                                              wrap=False, color=GREEN, bold=True, margin_top=14),
                                        *[cell(entries, background) for entries in spec.cells])
            if section.extras:
                if section.key == "basic":
                    yield ui.label("拨音（不归入五个元音列）", size=12, color=MUTED)
                for start in range(0, len(section.extras), 5):
                    entries = section.extras[start:start + 5]
                    cells = [cell((item,), ENTRY_BACKGROUNDS[(start // 5) % len(ENTRY_BACKGROUNDS)]) for item in entries]
                    cells.extend(ui.col(width=cell_width, margin=2) for _ in range(5 - len(cells)))
                    yield table_row(ui.col(width=gutter_width), *cells)

    def source_buttons(self, source_ids):
        result = []
        for sid in dict.fromkeys(source_ids):
            if ("show_source", sid) == self._content_page_key():
                continue
            source = self.source_map.get(sid) or self.repo.source(sid)
            if source:
                result.append(ui.button("来源 · " + short(source.get("title", sid), 22), lambda w, s=source, **kw: self.open_content_source(s),
                                     background_color=ENTRY_BACKGROUNDS[len(result) % len(ENTRY_BACKGROUNDS)]))
        return result

    def recording_controls(self, data):
        children = []
        for audio in data.get("recordings", []):
            if not audio_file_available(audio):
                continue
            children.extend([
                ui.row(ui.label(ui.wrapped(f"真人录音 · {audio['author']} · {audio['license']}", columns=32), size=12, color=MUTED, flex=1, wrap=False),
                    ui.speaker_button(lambda w, a=audio, **kw: self.play_recording(a), "播放真人录音：" + audio.get("text", ""))),
                ui.button("录音出处", lambda w, a=audio, **kw: self.open_url(a["source_url"], title="录音出处", summary=a.get("text", ""))),
            ])
        return children

    def japanese_reading(self, text, *, size=23, romanized=True, word=None):
        # Reserve horizontal room for the speaker before laying out long content.
        lines = ([KanaMemory._pitch_slot(self, word, reading=text, size=size, plain=True,
                    link_kana=True, show_missing=True)] if word is not None else
                 [self.content_label(text, size=size, bold=True, columns=20, text_role="study")])
        if romanized:
            lines.append(ui.label(ui.wrapped(romanize_kana(text), columns=26), size=16, color=GREEN, wrap=False))
        return ui.row(ui.col(*lines, flex=1), ui.speaker_button(lambda w, t=text, **kw: self.speak_text(t),
                                                     "播放日语：" + text))

    @page_view(detail=True)
    def show_kana_detail(self, kana_id):
        item = self.repo.get_kana(kana_id)
        data = payload(item)
        origins = item.get("origins", [])
        combination = is_kana_combination(item)
        children = []
        source_ids = list(data.get("source_ids", []))
        if not combination:
            cards, image_sources = self.origin_image_cards(item, compact=True)
            children.extend(cards)
            source_ids.extend(image_sources)
            for origin in origins:
                source_ids.extend(origin_source_ids(origin))
        overview = self.kana_audio_overview(item)
        height = getattr(getattr(getattr(self, "main_window", None), "size", None), "height", 1000)
        if ui.font_scale() > 1.2 and height < 1000:
            # The taller two-panel comparison and wrapped labels otherwise push
            # a dense fifth sound row behind navigation at 200% on phone screens.
            children.insert(0, overview)
        else:
            children.append(overview)
        from .kana_diagrams import kana_diagram
        from .lesson_diagram_ui import diagram_widget
        for script in ('hiragana', 'katakana'):
            diagram = kana_diagram(item, script)
            if diagram:
                children.append(diagram_widget(ui, diagram))
        if data.get("special_context"):
            children.append(self.entry_card(ui.label("用法提示", size=12, color=MUTED, bold=True),
                                           self.content_label("；".join(str(s) for s in data["special_context"]), size=15)))
        if combination:
            children.append(self.heading("组合方式"))
            components = data.get("components", [])
            children.append(ui.label("点按组成部分可先查看假名速览。" if components else "该项的单独字源尚未采集。", size=12, color=MUTED))
            for component_id in dict.fromkeys(components):
                if component_id == kana_id:
                    continue
                component = self.repo.get_kana(component_id)
                if component:
                    children.append(ui.button(f"组成：{component.get('hiragana') or ''} {component.get('katakana') or ''}", lambda w, cid=component_id, **kw: self.open_content_kana(cid)))
        children.append(self.heading("例词索引"))
        words = item.get("words") or self.repo.kana_words(kana_id, limit=10)
        if any(word.get("kana_match_kind") == "component_of_combination" for word in words[:10]):
            children.append(ui.label("标有“组合相关”的词仅含组合／变体中的字形。", size=12, color=MUTED))
        for index, word in enumerate(words[:10]):
            reading = word.get("matched_reading") or word["reading"]
            entry = [self.word_link(word, reading)]
            if word.get("kana_match_kind") == "component_of_combination":
                entry.append(ui.label("组合相关", size=12, color=MUTED))
            children.append(self.entry_card(*entry, index=index))
        if not words:
            children.append(ui.label("该项的合适例词仍待整理。", color=MUTED))
        children.append(ui.button("生成例句", lambda w: self.show_ai_form("examples", target_id=kana_id), compact=True))
        children.append(ui.button("共享例句", lambda w: self.show_item_examples(kana_id), compact=True))
        if not combination and any(image.review_note for image in self.origin_images.for_kana(item)):
            children.append(self.disclosure("字形核查与待核示意", lambda: self.origin_review_cards(item)))
        if source_ids:
            children.append(self.disclosure("字形与词例来源", lambda: self.source_buttons(source_ids)))
        self.screen("kana_detail", "假名详情", *children,
                    **native_form_args("kana_detail", children))

    @page_view(detail=True)
    def show_kana_readings(self, kana_id):
        item = self.repo.get_kana(kana_id)
        if not item or is_kana_combination(item):
            return
        self.screen("kana_readings", "读音对照", self.kana_audio_overview(item))

    @page_view()
    def show_words(self, widget=None, **kwargs):
        handles = _views_rt.build_words_page(self)
        self.screen("words", "词库与例句", *handles.children,
                    **native_form_args("words", handles.children))
        self.refresh_words()

    def toggle_word_help(self, widget=None, **kwargs):
        _views_rt.toggle_word_help(self)

    def reset_words(self, widget=None, **kwargs):
        _views_rt.reset_words(self)

    def page_words(self, direction):
        _views_rt.page_words(self, direction)

    def refresh_words(self):
        _views_rt.refresh_words(
            self,
            card_builder=lambda word: ui.col(
                self.word_link(word),
                self.content_label(short(word.get("gloss", ""), 120), size=12, color=MUTED),
                margin_bottom=6,
            ),
            empty_label_fn=lambda: ui.label("没有找到对应词条。可试试其他写法、假名、罗马音或释义。"),
        )
        from .native_ui import request_refresh
        request_refresh(self)

    @page_view(detail=True)
    def show_word_detail(self, word_id):
        word = self.repo.get_word(word_id)
        data = payload(word)
        forms = "・".join(k["text"] for k in data.get("kanji", []))
        form_entries, primary_reading_notes = [], []
        if forms:
            form_entries.append(self.entry_card(ui.label("收录字形", size=12, color=MUTED), self.content_label(forms, size=15, text_role="study")))
        for index, reading in enumerate(data.get("readings", [])):
            lines = [ui.label("读法", size=12, color=MUTED), self.japanese_reading(reading["text"], size=20, word=word)]
            if reading.get("no_kanji"):
                lines.append(ui.label("假名表记；词典未关联上述汉字字形。", size=12, color=MUTED))
            if reading.get("applies_to_kanji"):
                lines.append(self.mixed_label("仅对应：", ContentText("・".join(reading["applies_to_kanji"])), size=12, color=MUTED, study_content=True))
            if reading.get("info"):
                lines.append(self.content_label("、".join(reading["info"]), size=12, color=MUTED))
            if reading["text"] == word["reading"]:
                # The primary pronunciation already has a card at the top.
                # Keep its spelling/use restrictions there instead of repeating it.
                primary_reading_notes.extend(lines[2:])
            else:
                form_entries.append(self.entry_card(*lines, index=index + 1))
        kanji_supplement = _views_rt.build_word_script_supplement_widgets(self, word.get("form"))
        children = [self.content_label(word["form"], size=34, color=GREEN, bold=True, text_role="study"),
                    self.entry_card(self.japanese_reading(word["reading"], word=word), *primary_reading_notes, *self.recording_controls(data)),
                    self.note(("基础词主要读音与简明词义经 AI 辅助核对，可用于听词练习；其他资料保留原审核状态。" if data.get("practice_approved") is True else "研究候选，尚待教学审核；中文释义含 AI 辅助译文。") + "罗马音按假名离线转换，不标音调。"),
                    self.heading("日语词义与词性"), *self.detail_entries(sense_entries(word)),
                    self.heading("字形与读法"), *form_entries,
                    self.mixed_label("长音符 → ā / ī / ū / ē / ō；", ContentText("おう"), "、", ContentText("えい"), "保留 ou、ei。", size=12, color=MUTED),
                    *kanji_supplement,
                    self.heading("词源与来源词")]
        if hasattr(self, "learning_store"):
            children.insert(2, ui.button("加入词汇学习", lambda w: self.open_word_learning(word), primary=True))
        english_candidates = data.get("english_review_candidates") or []
        from .learning_content import learning_item_view
        # Reviewed course entries (a lesson written and read as this word) first, then the lexicon's candidate.
        cards = source_cards(word, lesson_view=learning_item_view)
        for caption, text, note in cards:
            children.append(self.entry_card(ui.label(caption, size=12, color=MUTED), self.content_label(text, size=20, bold=True, color=GREEN),
                                            *([ui.label(note, size=12, color=MUTED)] if note else [])))
        if not cards:
            children.append(ui.label("语源仍待核实。包含汉字不等于借自汉语。", color=MUTED))
        entries = japanese_entries(data, include_pitch=False)
        if entries:
            children.append(self.heading("发音与语源资料"))
            children.extend(self.detail_entries(entries))
        if data.get("english_enrichment") or data.get("japanese_enrichment", {}).get("same_spelling_chinese_reference"):
            children.append(ui.button("英语原词与汉语参照", lambda w, wid=word_id, **kw: self.open_word_references(wid)))
        characters = list(dict.fromkeys(c for c in forms if '\u3400' <= c <= '\u9fff'))
        available = [(c, self.repo.dialects_for_hanzi(c)) for c in characters]
        available = [(c, readings) for c, readings in available if readings]
        if available:
            children += [self.heading("汉字的方言对照"), self.note("可展开各字的现代单字音；不是整词读音，不能据此拼出吴语连读变调，也不证明日语词源。")]
            for character, readings in available:
                children.append(ui.button("字音参照 · " + character, lambda w, c=character, **kw: self.open_character_readings(c)))
        children.append(self.heading("日语例句"))
        examples = word.get("examples") or self.repo.word_examples(word_id)
        if any(not example.get("review") and payload(example).get("content_origin") == "ai_generated" for example in examples):
            children.append(self.note("AI 例句及中文译文待人工校订；所标义项为编写目标，尚未获教学审核。"))
        if any(not example.get("review") and payload(example).get("content_origin") != "ai_generated" for example in examples):
            children.append(self.note("未标义项的来源例句尚未对齐词义；检索候选的句中读法、义项待核。"))
        for index, example in enumerate(examples):
            if example.get("review"):
                children.append(self.lexical_example_card(example, word_id, index))
                continue
            info = payload(example)
            generated = info.get("content_origin") == "ai_generated"
            badge = "AI 例句" if generated else "来源例句"
            sense_id = example.get("matched_sense_id") or info.get("target_sense_id")
            if sense_id:
                badge += (" · 目标义项 " if generated else " · 义项 ") + str(sense_id).rsplit(":", 1)[-1]
            elif info.get("curation_status") == "long_exact_surface_word_candidate_not_editor_approved":
                badge += " · 检索候选"
            sentence = example.get("text") or info.get("text", "")
            sentence_view = self.annotated_sentence(sentence, size=19)
            sentence_view.style.flex = 1
            sentence_row = (ui.row(sentence_view, ui.speaker_button(
                lambda w, text=sentence, **kw: self.speak_text(text), "播放例句：" + sentence))
                if sentence else sentence_view)
            entry = [ui.label(badge, size=12, color=MUTED, bold=True), sentence_row]
            if generated:
                entry.append(self.mixed_label("目标词：", ContentText(info["target_form"]), " · ", ContentText(info["target_reading"]), size=13, color=GREEN, study_content=True))
                if info.get("usage_note_zh"):
                    entry.append(self.mixed_label("用法：", ContentText(info["usage_note_zh"]), size=13))
            elif info.get("attribution"):
                credit = info["attribution"]
                if info.get("license") and info["license"] not in credit:
                    credit += " · " + info["license"]
                entry.append(ui.label(credit, size=12, color=MUTED))
            for translation in info.get("translations", []):
                prefix = "中文：" if translation.get("language") in ("zh", "cmn") else "英文："
                if translation.get("language") in ("zh", "cmn"):
                    entry.append(self.natural_translation_label(sentence, translation["text"], prefix=prefix, size=15))
                else:
                    entry.append(self.mixed_label(prefix, ContentText(translation["text"]), size=15))
                attribution = translation.get("attribution") or translation.get("license", "")
                if translation.get("license") and translation["license"] not in attribution:
                    attribution += " · " + translation["license"]
                if attribution and not generated:
                    entry.append(ui.label(attribution, size=12, color=MUTED))
                if translation.get("attribution_url"):
                    entry.append(ui.button("译句出处", lambda w, t=translation, **kw: self.open_url(t["attribution_url"], title="译句出处", summary=t["text"])))
            chinese = next((translation['text'] for translation in info.get('translations', [])
                            if translation.get('language') in ('zh', 'cmn')), '')
            entry.extend(self.order_translation_rows(sentence, chinese,
                explicit=info.get('order_translation', example.get('order_translation'))))
            if info.get("attribution_url"):
                entry.append(ui.button("查看例句出处", lambda w, url=info["attribution_url"], text=example.get("text") or info.get("text", ""), **kw: self.open_url(url, title="例句出处", summary=text)))
            children.append(self.entry_card(*entry, index=index))
        if not examples:
            children.append(ui.label("该词的可用例句仍待收集。", color=MUTED))
        children.extend([self.heading("词典与证据"), *self.source_buttons(data.get("source_ids", []))])
        if data.get("source_url"):
            children.append(ui.button("打开原词典条目", lambda w, **kw: self.open_url(data["source_url"], title="原词典条目", summary=word["form"] + " · " + word["reading"])))
        for candidate in english_candidates:
            evidence = candidate.get("etymology_evidence", {})
            if evidence.get("permalink"):
                children.append(ui.button("英语词源证据 · " + short(candidate.get("english_source_expression", ""), 18), lambda w, url=evidence["permalink"], text=candidate.get("english_source_expression", ""), **kw: self.open_url(url, title="英语词源证据", summary=text)))
        self.screen("word_detail", "词条详情", *children, **native_form_args("word_detail", children))

    def open_word_references(self, word_id):
        word = self.repo.get_word(word_id)
        summary = word["form"] + " · " + word["reading"] + "\n独立英语词义、发音及汉语对应资料。英语与日语义项尚未逐项对齐；同形汉语词不证明日语词源。"
        key = ("show_word_references", (word_id, 0))
        self._preview_link(key, "词源参照速览", summary, lambda: self.show_word_references((word_id, 0)), assisted=True)

    @page_view(detail=True)
    def show_word_references(self, identity):
        word_id, page = identity
        word = self.repo.get_word(word_id)
        blocks = reference_entries(payload(word))
        pages = max(1, (len(blocks) + 7) // 8)
        page = max(0, min(page, pages - 1))
        children = [self.content_label(word["form"], size=26, text_role="study"),
                    self.note(REFERENCE_PAGE_NOTE), ui.label(f"第 {page+1} / {pages} 页", size=12, color=MUTED)]
        children.extend(self.detail_entries(blocks[page*8:(page+1)*8]))
        if page:
            children.append(ui.button("上一页资料", lambda w, **kw: self.show_word_references((word_id, page-1))))
        if page + 1 < pages:
            children.append(ui.button("下一页资料", lambda w, **kw: self.show_word_references((word_id, page+1))))
        children += [self.heading("来源与许可"), *self.source_buttons(payload(word).get("source_ids", []))]
        self.screen("word_references", "英语与汉语参照", *children,
                    **native_form_args("word_references", children))

    def open_character_readings(self, character):
        key = ("show_character_readings", character)
        profile = _kanji_profiles.get_kanji_profile(character)
        readings = self.repo.dialects_for_hanzi(character)
        if profile is not None:
            summary = (
                f"{character} · {_kanji_profiles.simplification_detail_line(profile)}\n"
                f"大陆简体：{_kanji_profiles.mainland_simplified_line(profile)}"
            )
            if readings:
                summary += f"\n另含 {len(readings)} 条现代方言单字音资料。"
            self._preview_link(key, "汉字详解速览", summary, lambda: self.show_character_readings(character), assisted=True)
            return
        summary = character + " · " + str(len(readings)) + " 条单字音资料\n按地点和来源分别展示；不是整词或连续语流的读音。"
        self._preview_link(key, "汉字读音速览", summary, lambda: self.show_character_readings(character), assisted=True)

    def open_character_catalog(self, widget=None, **kwargs):
        if _kanji_profiles.has_kanji_profiles():
            meta = _kanji_profiles.kanji_profiles_metadata()
            self._preview_link(
                ("show_character_catalog", None),
                "汉字详解目录速览",
                f"收录学习包核心汉字 {meta['course_characters']} 字（全词典 {meta['total_characters']} 字），支持按简化前旧字体、大陆简体、读音和分类检索，并整合历史方言字音资料。",
                self.show_character_catalog,
                assisted=True,
            )
            return
        self._preview_link(("show_character_catalog", None), "历史资料速览", "按汉字查看有来源的中古音、上代日语音符和异体字资料。历史比较记录不等于假名首次出现时的唯一实音。",
                           self.show_character_catalog, assisted=True)

    @page_view()
    def show_character_catalog(self, widget=None, *, scope=None, category=None, query=None, offset=0,
                               include_notes=None, **kwargs):
        if _kanji_profiles.has_kanji_profiles():
            _, handles = _views_rt.build_kanji_catalog_page(
                self,
                scope=scope,
                category=category,
                query=query,
                offset=offset,
                include_notes=include_notes,
            )
            self.screen("character_catalog", "汉字详解目录", *handles.children,
                        **native_form_args("character_catalog", handles.children))
            return
        children = [self.note("收录字源字与异体比较字的历史资料，按字分别查看。ゐ、ゑ等直接以假名讨论的音系证据见各假名详情。")]
        characters = self.repo.historical_characters()

        def make_button(character):
            return ui.button(character, lambda w, c=character, **kw: self.open_character_readings(c))

        if len(characters) <= 20:
            children.extend(make_button(character) for character in characters)
        else:
            visible = 20
            entries = ui.col(*(make_button(character) for character in characters[:visible]))
            more = ui.button(f"显示更多汉字（还有 {len(characters) - visible} 字）", None)

            def expand(widget=None, **kwargs):
                nonlocal visible
                if visible >= len(characters):
                    return
                end = min(len(characters), visible + 20)
                batch = [make_button(character) for character in characters[visible:end]]
                entries.add(*batch)
                visible = end
                if visible == len(characters):
                    section.remove(more)
                else:
                    more.text = f"显示更多汉字（还有 {len(characters) - visible} 字）"

            more.on_press = expand
            section = ui.col(entries, more)
            children.append(section)
        self.screen("character_catalog", "历史字音目录", *children,
                    **native_form_args("character_catalog", children))

    @page_view(detail=True)
    def show_character_readings(self, character):
        self._render_character_readings(character)

    def _render_character_readings(self, character):
        def move_char(target: str) -> None:
            self._render_character_readings(target)

        model, top_sections, bottom_sections = _views_rt.build_kanji_detail_sections(
            self,
            character,
            on_move_character=move_char,
        )
        children = list(top_sections) if model.has_profile else [self.content_label(character, size=42)]
        source_ids = []
        dialects = self.repo.dialects_for_hanzi(character)
        historical = self.repo.historical_for_hanzi(character)
        if model.has_profile and (dialects or historical):
            children.append(self.heading("方言与历史字音参照"))
        if not model.has_profile or dialects or historical:
            children.extend(self.pronunciation_panel(dialects=dialects, historical=historical, characters=[character]))
        related = set()
        for relation in self.repo.variants_for_hanzi(character):
            related.update([relation["character"], relation["related_character"]])
            source_ids.extend(relation.get("source_ids", []))
        related.discard(character)
        if related:
            children += [self.heading("异体与相关字形"), self.note("资料库中的字形关系不等于各词义、时代和方言读音可以互换；每个字的资料单独显示。")]
            for other in sorted(related):
                children.append(ui.button("相关字形 · " + other, lambda w, c=other, **kw: self.open_character_readings(c)))
        if source_ids:
            children.append(self.disclosure("字形关系来源", lambda: self.source_buttons(source_ids)))
        children.extend(bottom_sections)
        self.screen("character_readings", "汉字详情" if model.has_profile else "汉字读音参照", *children,
                    **native_form_args("character_readings", children))
        _swipe_rt.sync_inplace_view_key(self, "show_character_readings", character)
        if model.previous_character is not None or model.next_character is not None:
            def on_step(direction: int) -> bool:
                target = (
                    model.next_character
                    if direction == SWIPE_NEXT
                    else (model.previous_character if direction == SWIPE_PREVIOUS else None)
                )
                if target is None:
                    return False
                self._render_character_readings(target)
                return True

            _swipe_rt.bind(self, on_step)
        else:
            _swipe_rt.bind(self, None)

    @page_view(detail=True)
    def show_source(self, source):
        info = payload(source)
        children = [ui.label(source["title"], size=24, bold=True, color=GREEN),
                    self.entry_card(ui.label("许可", size=12, color=MUTED, bold=True),
                                    ui.label(str(source.get("license") or "逐项核查"), size=18, bold=True),
                                    ui.label(info.get("license_url", ""), size=12, color=MUTED)),
                    self.entry_card(ui.label("署名", size=12, color=MUTED, bold=True),
                                    ui.label(str(info.get("attribution") or info.get("author") or info.get("publisher") or "见原始来源"), size=15), index=1),
                    self.entry_card(ui.label("使用说明", size=12, color=MUTED, bold=True),
                                    ui.label(info.get("usage_note") or info.get("attribution_requirement") or info.get("changes") or "保留来源及版本。个人可阅读不自动等于可再分发。", size=14), index=2)]
        if source.get("url"):
            children += [ui.label(source["url"], size=11, color=MUTED), ui.button("在浏览器查看来源", lambda w, **kw: self.open_url(source["url"], title="资料来源", summary=source["title"]))]
        self.screen("source", "资料出处", *children,
                    **native_form_args("source", children))

    @page_view()
    def show_settings(self, widget=None, **kwargs):
        pitch = KanaMemory._pitch_preferences(self)
        handles = _views_rt.build_settings_page(
            self,
            pitch=pitch,
            version=VERSION,
            build_date=BUILD_DATE,
            sample_label_widget=self.mixed_label("试播内容：", ContentText("こんにちは")),
            on_pitch_change=lambda w, **kw: KanaMemory.change_pitch_display(self, w),
        )
        from .speaking.opt_in import trial_controls
        children = (*handles.children, *trial_controls(self, ui))
        self.screen("settings", "模型、语音与资料", *children,
                    **native_form_args("settings", children))

    async def refresh_services(self, widget=None, **kwargs):
        await _views_rt.refresh_services(self, ink_pages=INK_PAGES)

    async def download_model(self, widget=None, **kwargs):
        await _views_rt.download_model(self)

    def install_tts_data(self, widget=None, **kwargs):
        try:
            self.platform.open_tts_installation()
        except Exception as exc:
            self.alert(str(exc))

    def open_tts_settings(self, widget=None, **kwargs):
        try:
            self.platform.open_tts_settings()
        except Exception as exc:
            self.alert(str(exc))

    @page_view()
    def show_notices(self, widget=None, page=0, **kwargs):
        notice_path = Path(__file__).parent / "resources" / "NOTICE.txt"
        raw = notice_path.read_text(encoding="utf-8") if notice_path.exists() else "来源和许可逐条保留在内容数据库中。"
        children = _views_rt.build_notices_page(self, raw, page)
        self.screen("notices", "来源与内容说明", *children,
                    **native_form_args("notices", children))

    @page_view()
    def show_progress(self, widget=None, *, _forecast_prepared=False, **kwargs):
        """学习记录: 时间与进度 and the course records button (with a course store), then the
        kana figures, then the recent kana reviews; texts from home_counts."""
        from .home_runtime import (cancel_home_course_overview, course_overview_needs_worker,
                                   defer_progress_forecast, progress_forecast_mounted)
        from .native_study_pages import ProgressPage, StudyPage, caption, native_args
        cancel_home_course_overview(self)
        if not _forecast_prepared and course_overview_needs_worker(self, scoped=False):
            def native():
                page = StudyPage()
                return page.page([caption("正在读取学习记录…"),
                                  page.button("records.browse", "浏览记录", self.show_records_browse),
                                  page.button("records.cards", "管理记忆卡片", self.show_cards)])

            defer_progress_forecast(self, lambda: self.screen(
                "progress", home_counts.RECORDS_TITLE, self.note("正在读取学习记录…"), **native_args(native),
            ))
            return
        progress_forecast_mounted(self)
        progress_model = (StudyPathRuntimeMixin.read_progress_model(self)
                          if getattr(self, "learning_store", None) is not None else None)
        groups = {}
        from .extra_practice_runtime import practice_page_guard
        mounted = None
        deferred = getattr(self, "_native_ui", None) is not None

        def build_children():
            rows = list(StudyPathRuntimeMixin.progress_rows(self, progress_model)) if progress_model is not None else []
            return _views_rt.build_progress_page(
                self, current=lambda: mounted is not None and mounted(), progress_rows=rows,
                event_row_builder=lambda title, meta: self.mixed_label(ContentText(title), meta, size=14),
                native_parts=groups,
            )

        if deferred:
            container = ui.col()

            def load_groups():
                if not groups:
                    container.add(*build_children())

            children = (container,)
        else:
            children = build_children()
            load_groups = None
        body = self.screen("progress", home_counts.RECORDS_TITLE, *children,
                           **native_args(ProgressPage(self, progress_model, groups, load_groups=load_groups).page))
        mounted = practice_page_guard(self, "progress", body)

    def _activate_practice_lane(self, lane):
        return _setup_rt.activate_practice_lane(self, lane)

    def _word_drill_kinds(self):
        return _kana_rt.word_drill_kinds(self)

    def _word_drill_remaining(self, pending):
        from .kana_question_policy import question_allowed
        from .session_content import retired
        if not isinstance(pending, dict):
            return 0
        kinds = KanaMemory._word_drill_kinds(self)
        return sum(q.kind in kinds and question_allowed(q) and not retired(q)
                   for q in pending["questions"][pending["question_index"]:])

    def _word_drill_needs_update(self, pending):
        from .session_content import retired
        return bool(pending and any(retired(q) for q in pending['questions'][pending['question_index']:]))

    @page_view()
    def show_word_drill_setup(self, widget=None, **kwargs):
        if KanaMemory._activate_practice_lane(self, "word_romaji") is False:
            return
        handles = _setup_rt.build_word_drill_page(
            self,
            is_android=current_platform == "android",
            on_start=self.start_word_drill,
            on_resume=self.resume_word_drill,
        )
        binding = handles.binding
        self.screen("word_drill_setup", "单词拼写", *handles.children,
                    **native_form_args("word_drill_setup", handles.children))
        for control in (
            binding.direction_picker,
            binding.script_picker,
            binding.collection_picker,
            binding.keyboard_picker,
        ):
            control.on_change = self.refresh_word_drill_setup
        # Typing the count saves preferences once per pause, not per keystroke.
        KanaMemory._debounce_text_input(
            self,
            binding.count_input,
            "word_drill_setup",
            self.refresh_word_drill_setup,
            status=lambda: _setup_rt.word_drill_summary_label(self),
        )
        self.refresh_word_drill_setup()

    def _word_drill_config(self):
        return _setup_rt.word_drill_config(self)

    def refresh_word_drill_setup(self, widget=None, **kwargs):
        _setup_rt.refresh_word_drill_setup(
            self,
            remaining_fn=lambda pending: KanaMemory._word_drill_remaining(self, pending),
            needs_update_fn=lambda pending: KanaMemory._word_drill_needs_update(self, pending),
            config_fn=lambda: KanaMemory._word_drill_config(self),
        )
        from .native_ui import request_refresh
        request_refresh(self)

    def resume_word_drill(self, widget=None, **kwargs):
        if KanaMemory._activate_practice_lane(self, "word_romaji") is not False:
            self.resume_practice()

    def replace_content_question(self, session_id, receipt_id):
        if self.page != 'session_wait' or _kana_rt.kana_session(self).session_id != session_id: return
        try:
            _kana_rt.replace_content_question(self, session_id, receipt_id)
        except ValueError as exc:
            self.alert(str(exc))
            return
        self.resume_practice()

    async def start_word_drill(self, widget=None, **kwargs):
        await _setup_rt.start_word_drill(
            self,
            config_fn=lambda: KanaMemory._word_drill_config(self),
            activate_lane_fn=lambda lane: KanaMemory._activate_practice_lane(self, lane),
            reconcile_fn=lambda: KanaMemory._reconcile_practice_kinds(self),
            build_word_romaji_drill_fn=build_word_romaji_drill,
            build_in_background_fn=build_in_background,
            study_revision_fn=study_revision,
            randbits_fn=secrets.randbits,
            practice_pages=PRACTICE_PAGES,
        )

    @page_view()
    def show_practice_setup(self, widget=None, *, temporary_preferences=None, **kwargs):
        if KanaMemory._activate_practice_lane(self, "main") is False:
            return
        handles = _setup_rt.build_practice_setup_page(
            self,
            temporary_preferences=temporary_preferences,
            is_android=current_platform == "android",
            kana_depth_button=KANA_DEPTH_BUTTON,
            on_start=self.start_practice,
            on_orientation=lambda w: self.show_study_orientation(w),
        )
        binding = handles.binding
        self.screen("practice_setup", "选择练习", *handles.children,
                    **native_form_args("practice_setup", handles.children))
        for control in (
            binding.kind_picker,
            binding.script_picker,
            binding.word_table_picker,
            binding.practice_word_collection_picker,
            binding.research_switch,
            binding.count_picker,
            binding.batch_picker,
            binding.schedule_picker,
            *binding.mixed_kind_switches.values(),
            *binding.scope_switches.values(),
        ):
            control.on_change = self.refresh_practice_setup
        for control in (binding.custom_count_input, binding.rounds_input):
            KanaMemory._debounce_text_input(
                self,
                control,
                "practice_setup",
                self.refresh_practice_setup,
                status=lambda: _setup_rt.practice_count_summary_label(self),
            )
        self.refresh_practice_setup()

    TEXT_INPUT_DELAY = 0.3

    def _debounce_text_input(self, control, page, refresh, *, status=None):
        """Run refresh once typing pauses for TEXT_INPUT_DELAY, or at once on confirm.

        Each keystroke otherwise saved preferences and re-ran the batch planner
        (practice setup) or re-queried and rebuilt the card list. One shared
        DraftDebouncer (Android loop wakeup included) holds the pending edit;
        the edit is dropped if the page changed meanwhile. A settings field
        (`status` names its page label) is applied by flush_drafts before
        the page changes; a pending card search is simply dropped there.
        """
        def flush(widget=None, **kwargs):
            draft = _kana_rt.peek_text_input_draft(self)
            if draft is not None:
                draft.flush_now()
            if self.page == page:
                refresh(control)
                ui.dismiss_keyboard(control)

        def changed(widget=None, **kwargs):
            draft = KanaMemory._text_input_debouncer(self)
            if draft is None:
                if self.page == page:
                    refresh(control)  # No event loop: apply at once.
                return
            draft.accept((page, self._page_token, control, refresh, status))

        control.on_change = changed
        control.on_confirm = flush
        ui.use_done_key(control)
        return flush

    def _text_input_debouncer(self):
        draft = _kana_rt.peek_text_input_draft(self)
        if draft is None:
            loop = getattr(self, "loop", None)
            if loop is None or not callable(getattr(loop, "call_later", None)):
                return None
            draft = DraftDebouncer(loop_scheduler(loop),
                lambda: KanaMemory._apply_text_input(self), delay=KanaMemory.TEXT_INPUT_DELAY, trailing=True)
            _kana_rt.set_text_input_draft(self, draft)
        return draft

    def _apply_text_input(self, *, leaving=False):
        """Apply the pending typed field edit; False if its save hit a lock timeout.

        leaving: a forced flush before navigation; only settings fields apply.
        """
        draft = _kana_rt.peek_text_input_draft(self)
        pending = draft.flush_now() if draft is not None else None
        if pending is None:
            return None
        key = pending[0]
        page, token, control, refresh, status = key
        if self.page != page or self._page_token != token or leaving and status is None:
            return None
        from .draft_debounce import persist_with_lock_notice
        from .diagnostic_events import record_error

        def busy():
            draft.requeue(key)  # Applied again by the next forced flush or keystroke.
            label = status() if callable(status) else (getattr(self, status, None) if status else None)
            if label is not None:
                label.text = "数据库正忙，设置暂未保存；继续操作时会自动重试。"
        # No mark_saved: a repeated edit of the same field must apply again.
        return persist_with_lock_notice(lambda: refresh(control),
            record=lambda exc: record_error("practice_setup_draft", "save", exc), notice=busy)

    def _flush_text_input(self):
        """Drop a pending typed edit; True if there was one (the caller applies it)."""
        draft = _kana_rt.peek_text_input_draft(self)
        return draft is not None and draft.flush_now() is not None

    def enable_mixed_practice(self, widget=None, **kwargs):
        _setup_rt.enable_mixed_practice(self)

    @page_view()
    def show_cards(self, widget=None, **kwargs):
        handles = _views_rt.build_cards_page(self)
        binding = handles.binding
        self.screen("cards", "管理记忆卡片", *handles.children,
                    **native_form_args("cards", handles.children))
        binding.card_state_picker.on_change = self.refresh_cards
        KanaMemory._debounce_text_input(self, binding.card_query, "cards", self.refresh_cards)
        self.refresh_cards()

    def page_cards(self, direction):
        _views_rt.page_cards(self, direction)

    def refresh_cards(self, widget=None, *, reset=True, **kwargs):
        _views_rt.refresh_cards(self, widget, reset=reset, card_manager_cls=CardManager)
        from .native_ui import request_refresh
        request_refresh(self)

    @staticmethod
    def _local_due(value):
        return _views_rt.format_local_due(value)

    @page_view(detail=True)
    def show_card_detail(self, content_id):
        children = _views_rt.build_card_detail_page(self, content_id, card_manager_cls=CardManager)
        if children is not None:
            self.screen("card_detail", "记忆卡片", *children,
                        **native_form_args("card_detail", children))

    def change_card_status(self, content_id, action):
        _views_rt.change_card_status(
            self,
            content_id,
            action,
            card_manager_cls=CardManager,
            render_detail_fn=lambda ident: KanaMemory.show_card_detail.__wrapped__(self, ident),
        )

    def _practice_config(self):
        return _setup_rt.practice_config(self)

    def _practice_new_only(self):
        return _setup_rt.practice_new_only(self)

    def _practice_kinds(self):
        return _setup_rt.practice_kinds(self)

    def _practice_rounds(self):
        return _setup_rt.practice_rounds(self)

    def _practice_schedule_mode(self):
        return _setup_rt.practice_schedule_mode(self)

    def _practice_word_collection(self):
        return _setup_rt.practice_word_collection(self)

    def _practice_available_kinds(self, kinds):
        return _setup_rt.practice_available_kinds(self, kinds)

    def practice_plan_summary(self, config):
        return _setup_rt.practice_plan_summary(self, config, plan_counts_fn=practice_plan_counts)

    def refresh_practice_setup(self, widget=None, **kwargs):
        _setup_rt.refresh_practice_setup(
            self,
            widget,
            kana_scope_inventory_fn=kana_scope_inventory,
            available_kinds_fn=lambda kinds: KanaMemory._practice_available_kinds(self, kinds),
            on_enable_mixed=lambda w, **kw: KanaMemory.enable_mixed_practice(self),
        )
        from .native_ui import request_refresh
        request_refresh(self)

    async def start_practice(self, widget=None, *, replace_session_id=None, **kwargs):
        await _setup_rt.start_practice(
            self,
            replace_session_id=replace_session_id,
            flush_text_input_fn=lambda: KanaMemory._flush_text_input(self),
        )

    def _cancel_practice_start(self):
        _setup_rt.cancel_practice_start(self)

    async def _start_practice(self, page_token, *, replace_session_id=None):
        await _setup_rt.run_start_practice(
            self,
            page_token,
            replace_session_id=replace_session_id,
            available_kinds_fn=lambda kinds: KanaMemory._practice_available_kinds(self, kinds),
            set_queue_kind_policy_fn=lambda sid, kinds: KanaMemory._set_queue_kind_policy(self, sid, kinds),
            reconcile_fn=lambda pending: KanaMemory._reconcile_practice_kinds(self, pending),
            build_questions_fn=build_questions,
            build_practice_batch_fn=build_practice_batch,
            build_in_background_fn=build_in_background,
            study_revision_fn=study_revision,
            randbits_fn=secrets.randbits,
            practice_pages=PRACTICE_PAGES,
        )

    def _join_collecting_round(self, lazy):
        return _kana_rt.join_collecting_round(self, lazy)

    @page_view(replace=True)
    def show_question(self, *, _first_teaching=False, _first_teaching_targets=None, _prepared=None):
        from .new_dispatch import study_path_available
        lazy = KanaMemory._lazy_practice_questions(self)
        step = _kana_rt.prepare_open(
            self,
            first_teaching=_first_teaching,
            first_teaching_targets=_first_teaching_targets,
            prepared=_prepared,
            lazy=lazy,
            study_path_available=study_path_available(self),
            should_introduce_fn=lambda q: should_introduce(self, q),
            error_message_fn=error_message,
        )
        if step.kind is KanaStepKind.ABORTED:
            return
        if step.kind is KanaStepKind.REDIRECT_STUDY_PATH:
            self.continue_study_path(_checkpoint_saved=True)
            return
        if step.kind is KanaStepKind.SESSION_DONE:
            if KanaMemory._open_practice_deck(self):
                return
            from .kana_practice.display import session_done_model
            from .kana_practice.ui import status_pages
            summary = _kana_rt.session_done_summary(self)
            practised_text = ""
            if summary.practised:
                from .arrangement.services.deck_presenter import practised_line
                practised_text = practised_line(summary.practised)
            model = session_done_model(summary, practised_text=practised_text)
            if summary.lane == "word_romaji":
                self.screen("session_done", model.title, *status_pages.session_done_page(
                    model, on_primary=self.show_word_drill_setup, on_home=self.show_home))
                return
            from .extra_practice_runtime import extra_button_rows, take_over
            if take_over(self):
                return
            next_controls = (self._path_next_controls(*current_route_next(self.study_path_service()))
                             if study_path_available(self) else [])
            self.screen("session_done", model.title, *status_pages.session_done_page(
                model, next_controls=next_controls, extra_rows=extra_button_rows(self),
                on_progress=self.show_progress, on_home=self.show_home))
            return
        if step.kind is KanaStepKind.CONTENT_BLOCKED:
            from .kana_practice.display import content_blocked_model
            from .kana_practice.ui import status_pages
            model = content_blocked_model(step.lane)
            settings_fn = self.show_word_drill_setup if step.lane == "word_romaji" else self.show_practice_setup
            self.screen("session_wait", model.title, *status_pages.session_wait_page(
                model,
                on_primary=lambda sid=step.session_id, rid=step.receipt_id: self.replace_content_question(sid, rid),
                on_settings=settings_fn,
                on_home=self.show_home,
            ))
            return
        if step.kind is KanaStepKind.SETTINGS_BLOCKED:
            from .kana_practice.display import settings_blocked_model
            from .kana_practice.ui import status_pages
            model = settings_blocked_model(step.lane, step.question)
            settings_fn = self.show_word_drill_setup if step.lane == "word_romaji" else self.show_practice_setup
            self.screen("session_wait", model.title, *status_pages.session_wait_page(
                model, on_settings=settings_fn, on_home=self.show_home,
            ))
            return
        if step.kind is KanaStepKind.DEPENDENCY_BLOCKED:
            from .kana_practice.display import dependency_wait_model
            from .kana_practice.ui import status_pages
            symbols, rules, details = [], [], []
            reasons = dict(step.dependency_reasons)
            for identity in step.blocked_prerequisites:
                if identity.startswith("pronunciation:"):
                    from .learning_content import get_learning_item
                    rule = get_learning_item(identity)
                    if rule:
                        rules.append(rule)
                        details.append(rule["title"] + " · 需先学习规则，时间未知")
                    else:
                        details.append("前置规则 · 原因及时间未知")
                    continue
                content_id, script = identity.removeprefix("kana:").rsplit(":", 1)
                item = self.repo.get_kana(content_id)
                if item and item.get(script):
                    symbols.append(item[script])
                label = (item or {}).get(script) or "前置假名"
                details.append(label + " · " + reasons.get(identity, "原因及时间未知"))
            model = dependency_wait_model(tuple(symbols), tuple(rule["title"] for rule in rules), details=details)
            self.screen("dependency_wait", model.title, *status_pages.dependency_wait_page(
                model,
                symbols_widget=self.content_label(model.symbols_text, size=26, color=GREEN, text_role="study"),
                on_enroll_rule=lambda idx, items=rules: self.enroll_learning(items[idx]),
                on_resume=self.resume_practice,
                on_settings=self.show_practice_hub,
                on_home=self.show_home,
            ))
            return
        if step.kind is KanaStepKind.KANA_INTRO:
            self.show_kana_introduction(step.question)
            return
        if step.kind is KanaStepKind.KANA_INTRO_WAIT:
            self.show_kana_intro_wait(step.due)
            return
        if step.kind is KanaStepKind.REVIEW_WAIT:
            from .extra_practice_runtime import extra_button_rows
            from .kana_practice.display import review_wait_model
            from .kana_practice.ui import status_pages
            wait_until = step.due
            model = review_wait_model(
                wait_until,
                local_today=app_clock.local_now().date(),
                waiting_count=step.waiting_count,
                status_text=review_wait_status(wait_until),
            )
            next_controls = (self._path_next_controls(*current_route_next(self.study_path_service()), compact=True)
                             if study_path_available(self) else ())
            views = status_pages.review_wait_page(
                model,
                next_controls=next_controls,
                extra_rows=extra_button_rows(self),
                on_continue=self.continue_spaced_practice,
                on_home=self.show_home,
            )
            _kana_rt.bind_review_wait_page(self, views.status_label, views.wait_button)
            self.screen("session_wait", model.title, *views.children)
            # Start from ready work: a timer scheduled directly in an Android
            # touch callback does not wake Toga's idle Python event loop.
            self._review_wait_handle = self.loop.call_soon(KanaMemory._tick_review_wait, self, self._page_token)
            return
        if step.kind is KanaStepKind.RESUME_PARKED_WORD:
            self.resume_practice(preserve_audio=True)
            return
        question = step.question
        _kana_rt.begin_question_evidence(
            self, self._attempt_key(),
            audio_ok=question.kind not in LISTENING_PRACTICE_KINDS,
            started_at=time.monotonic(),
        )
        notice = ui.label("", size=12, color=MUTED, margin_bottom=2)
        _kana_rt.bind_question_page(self, question_notice=notice)
        from .extra_practice_runtime import kana_header
        # A question of an early batch of extra practice says 加练 in its header; a due check keeps the round's.
        title = (f"拼写 · 剩 {step.ready_count} 词" if step.is_word_romaji_drill else
                 kana_header(question, practice_header(step.ready_count, step.question_index, step.total_count)))
        if question.kind in {"kana_handwriting", "romaji_handwriting"}:
            self.show_ink_page(free=False, title=title)
            return
        if question.kind == "word_romaji":
            KanaMemory.show_reverse_word_question(self, title)
            return
        if question.kind in KANA_WORD_PRACTICE_KINDS | {"romaji_kana_full"}:
            self.show_word_question(title)
            return
        if question.kind == "kana_romaji":
            _kana_rt.replace_session(self, romaji_answer="")
            romaji_field = toga.TextInput(placeholder="输入罗马音", value="", style=Pack(font_size=24, margin_bottom=12))
            _kana_rt.set_romaji_input(self, romaji_field)
            if current_platform == "android":
                romaji_field._impl.native.setInputType(1 | 0x80000)
            romaji_field.on_change = self.change_romaji_answer
            ui.announce_changes(notice)

            def active():
                return (self.page == "question" and _kana_rt.kana_session(self).question is question
                        and _kana_rt.romaji_input(self) is romaji_field)

            def submit_romaji(widget=None):
                if active() and not ui.defer_composing_submission(romaji_field, notice):
                    self.check_answer(_kana_rt.kana_session(self).romaji_answer)

            ui.bind_enter_submit(romaji_field, submit_romaji, active=active)
            from .home_runtime import practice_progress_subtitle
            submit = ui.button("提交答案", submit_romaji, primary=True)
            self.screen("question", title, notice,
                        self.content_label(question.metadata["kana_symbol"], size=52, color=GREEN, bold=True, wrap=False, text_role="study"),
                        answer_hint(self), *ui.answer_space(submit), romaji_field, submit, answer_id=question,
                        subtitle=practice_progress_subtitle(self, main_lane_only=True))
            ui.focus_answer(romaji_field, active)
            return
        reverse = question.kind == "romaji_kana"
        prompt = ui.label(question.metadata["romaji"], size=44, color=GREEN, bold=True, wrap=False) if reverse else self.content_label(question.metadata["kana_symbol"], size=52, color=GREEN, bold=True, wrap=False, text_role="study")
        choices = []
        for option in question.options:
            choices.append(ui.button(option, lambda w, answer=option, question=question, **kw: self.choose_practice_answer(answer, question), height=54, font_size=22, text_role="study" if reverse else "ui"))
        from .home_runtime import practice_progress_subtitle
        ui.choice_bank(choices)
        self.screen("question", title, notice, prompt, answer_hint(self), *ui.answer_space(*choices), *choices, answer_id=question,
                    subtitle=practice_progress_subtitle(self, main_lane_only=True))

    def _cancel_review_wait(self):
        # Shared outgoing-page cleanup for screen(), retained Back, Home and exit.
        speaking = getattr(self, "_speaking_entry", None)
        if speaking is not None:
            speaking.close()
        handle = getattr(self, "_review_wait_handle", None)
        if handle is not None:
            handle.cancel()
            self._review_wait_handle = None

    def _tick_review_wait(self, token):
        if self.page != "session_wait" or self._page_token != token:
            return
        self._review_wait_handle = None
        session = _kana_rt.kana_session(self)
        wait_until = session.review_wait_until
        now = app_clock.local_now(wait_until.tzinfo)
        _kana_rt.review_wait_status_label(self).text = review_wait_status(wait_until, now, session.review_wait_checked)
        ready = not _review_remaining(wait_until, now)
        _kana_rt.review_wait_button(self).text = "继续复习" if ready else "检查并继续复习"
        from .native_answer_ui import refresh
        refresh(self)
        # Re-dispatch once at the deadline. Waiting ticks never save progress
        # or navigate over a confirmation/another page.
        if self.page != "session_wait" or self._page_token != token:
            return
        if ready and not getattr(self, "_leave_confirmation_active", False):
            deadline = (token, wait_until.isoformat())
            if getattr(self, "_review_dispatched", None) == deadline:
                return
            self._review_dispatched = deadline
            self.continue_spaced_practice()
        else:
            self._review_wait_handle = call_later_awake(self.loop, 1, KanaMemory._tick_review_wait, self, token)

    def continue_spaced_practice(self, widget=None, **kwargs):
        if self.page == "session_wait" and not getattr(self, "_leave_confirmation_active", False):
            from .new_dispatch import study_path_available
            if study_path_available(self) and _kana_rt.practice_lane(self) == "main":
                self.continue_study_path()
            else:
                self.show_question()
            if self.page == "session_wait":
                _kana_rt.replace_session(self, review_wait_checked=True)
                _kana_rt.review_wait_status_label(self).text = review_wait_status(_kana_rt.kana_session(self).review_wait_until, checked=True)

    def choose_practice_answer(self, answer, question):
        """Commit the answer before showing study material about the option."""
        if _kana_rt.kana_session(self).question is not question or self._preview_pending is not None:
            return
        handwriting = question.kind in {"kana_handwriting", "romaji_handwriting"}
        expected_page = "ink_question" if handwriting else "question"
        if self.page != expected_page or question.kind not in {"kana_choice", "romaji_kana", "kana_handwriting", "romaji_handwriting"}:
            return
        if not handwriting and answer not in question.options:
            return
        self.check_answer(answer)

    def preview_practice_answer(self, answer, question):
        """Keep unique answer context and one detail action after every outcome."""
        if self.page != "feedback" or _kana_rt.kana_session(self).question is not question:
            return
        slot, attempt = self.practice_preview_slot, self._attempt_key()
        slot.clear()
        context, symbol, meaning = "", "", ""
        if question.kind in WORD_PRACTICE_KINDS:
            item = self.repo.get_word(question.content_id)
            open_detail = lambda: self.show_word_detail(question.content_id)
            if item:
                context, meaning = word_answer_context(item, question.answer)
        else:
            item = self.repo.get_kana(question.content_id)
            open_detail = lambda: self.show_kana_detail(question.content_id)
            if item:
                data = {**payload(item), **item}
                base_ids = data.get("enrichment", {}).get("origin_base_kana_ids", [])
                bases = [self.repo.get_kana(base_ids[0])] if len(base_ids) == 1 else []
                origin = compact_kana_origin(item, script=question.script, base_records=bases)
                # A reading answer still needs its one-script target context.
                # Kana answers already display that symbol in the answer block.
                if question.kind in {"kana_choice", "kana_romaji"}:
                    symbol = question.metadata.get("kana_symbol") or item.get(question.script, "")
                roman = kana_learning_romaji(data)
                reading = roman if roman != question.answer else ""
                category = CATEGORY_LABELS.get(data.get("category"), "假名")
                context = " · ".join(part for part in (symbol, reading, category, origin) if part)
        if not item:
            slot.add(ui.label("本题词条资料尚未收录。" if question.kind in WORD_PRACTICE_KINDS else
                           "本题假名资料尚未收录。", size=12, color=MUTED))
            return

        def open_target(widget=None, **kwargs):
            if (self.page == "feedback" and _kana_rt.kana_session(self).question is question and self._attempt_key() == attempt
                    and self.practice_preview_slot is slot and card in slot.children):
                open_detail()

        info = ui.label(context, size=13, color=MUTED, flex=1, margin_bottom=0,
                     text_role="study" if question.kind in WORD_PRACTICE_KINDS else "ui") if context else ui.col(flex=1)
        if symbol:
            configure_study_ranges(info, [(0, len(symbol))])
        summary = ui.col(info, flex=1)
        if meaning:
            summary.add(ui.label(meaning, size=13, margin_bottom=0))
        card = ui.col(ui.row(summary, ui.button("详细", open_target, compact=True, width=72, font_size=13,
                               margin_left=6, margin_bottom=0), align_items="center"), margin_bottom=8)
        if question.kind in WORD_PRACTICE_KINDS:
            # Pitch belongs to the word introduction, not the submitted answer.
            # Its kana are needed to align the marks by mora; do not also print
            # that reading in the summary. Without a contour, show it only if
            # the canonical answer does not already supply it.
            data = {**payload(item), **item}
            reading = data.get("reading") or data.get("display_reading") or ""
            card.add(KanaMemory._pitch_slot(self, item, reading=reading, size=15,
                compact=True, plain=bool(reading and reading != question.answer)))
        card._feedback_fragment = {"kind": "practice_answer_detail", "target_id": question.content_id,
                                   "script": question.script, "context": context, "meaning": meaning}
        slot.add(card)

    def practice_answer_heading(self, heading):
        """One answer-only speaker; it never changes scoring or audio readiness."""
        from .kana_practice.ui import feedback_pages
        question, attempt = _kana_rt.kana_session(self).question, self._attempt_key()
        text, caption = _kana_rt.feedback_audio(self, question)

        def play():
            if self.page == "feedback" and _kana_rt.kana_session(self).question is question and self._attempt_key() == attempt:
                self.speak_text(text)

        return feedback_pages.answer_heading(heading, audio_text=text, audio_caption=caption, on_speak=play)

    def change_romaji_answer(self, widget, **kwargs):
        if self.page != "question" or _kana_rt.kana_session(self).question.kind != "kana_romaji" or widget is not _kana_rt.romaji_input(self):
            return
        _kana_rt.replace_session(self, romaji_answer=widget.value)
        KanaMemory._keystroke_checkpoint(self)

    def show_reverse_word_question(self, title):
        question = _kana_rt.kana_session(self).question
        _kana_rt.set_word_romaji_units(self, word_romaji_unit_plan(question), (), unit_mode=True)
        binding = _kana_rt.bind_word_romaji_page(
            self,
            choices=ui.col(),
            position=ui.label("", size=14, color=MUTED),
            current=ui.label("", size=22, bold=True, color=GREEN),
            parts_label=ui.label("", size=13, color=MUTED),
            answer_label=ui.label("＿", size=26, bold=True, color=GREEN),
            delete_button=ui.button("删除末项",
                lambda w, question=question, **kw: self.delete_word_romaji_unit() if _kana_rt.kana_session(self).question is question else None,
                flex=1, margin_right=6, multiline=True),
            submit_button=ui.button("提交答案",
                lambda w, question=question, **kw: self.submit_word_romaji() if _kana_rt.kana_session(self).question is question else None,
                primary=True, flex=1, multiline=True),
        )
        prompts = [_kana_rt.question_notice(self),
            self.content_label(question.metadata["kana_answer"], size=30, bold=True, color=GREEN, text_role="study"),
            ui.label("罗马音", size=13, color=MUTED),
            self.mixed_label("词义：", ContentText(short(question.metadata.get("meaning_hint"), 160)), size=15)]
        word = self.repo.get_word(question.content_id)
        if isinstance(word, dict):
            prompts.append(KanaMemory._pitch_slot(self, word, reading=question.metadata["kana_answer"],
                size=16, masked=True, compact=True))
        actions = ui.row(binding.delete_button, binding.submit_button)
        prompts.extend([answer_hint(self), binding.parts_label, binding.answer_label,
            binding.position, binding.current, *ui.answer_space(actions), binding.choices, actions])
        from .home_runtime import practice_progress_subtitle
        KanaMemory._refresh_word_romaji_units(self)
        self.screen("question", title, *prompts, answer_id=question, subtitle=practice_progress_subtitle(self, main_lane_only=True))

    def _refresh_word_romaji_units(self):
        session = _kana_rt.kana_session(self)
        binding = _kana_rt.peek_word_romaji_page(self)
        parts, plan = session.word_romaji_parts, session.word_romaji_plan
        units, index = plan["units"], len(parts)
        binding.parts_label.text = " · ".join(parts)
        binding.answer_label.text = compose_romaji_parts(plan, list(parts)) or "＿"
        binding.delete_button.enabled = bool(index)
        binding.submit_button.enabled = bool(index)
        if index >= len(units):
            binding.choices.clear()
            binding.position.text = f"{len(units)} / {len(units)}"
            binding.current.text = ""
            return
        unit = units[index]
        binding.position.text = f"{index + 1} / {len(units)}"
        binding.current.text = unit["kana"] + (" · 延长音" if unit["operation"] == "length" else "")
        configure_study_ranges(binding.current, [(0, len(unit["kana"]))])
        choices = [ui.button(option,
            lambda w, answer=option, question=session.question, step=index, **kw:
                self.choose_word_romaji_unit(answer, question, step),
            flex=1, margin_right=6 if position % 2 == 0 else 0, font_size=20, multiline=True)
            for position, option in enumerate(unit["options"])]
        rows = [ui.row(*choices[start:start + 2]) for start in range(0, len(choices), 2)]
        ui.sync_children(binding.choices, rows)

    def choose_word_romaji_unit(self, answer, question, unit_index):
        session = _kana_rt.kana_session(self)
        if (self.page != "question" or session.question is not question or question.kind != "word_romaji"
                or self._preview_pending is not None or unit_index != len(session.word_romaji_parts)):
            return
        units = session.word_romaji_plan["units"]
        if not 0 <= unit_index < len(units) or answer not in units[unit_index]["options"]:
            return
        _kana_rt.append_word_romaji_part(self, answer)
        KanaMemory._refresh_word_romaji_units(self)
        self._checkpoint()

    def delete_word_romaji_unit(self, widget=None, **kwargs):
        session = _kana_rt.kana_session(self)
        if self.page != "question" or session.question.kind != "word_romaji" or not session.word_romaji_parts:
            return
        _kana_rt.pop_word_romaji_part(self)
        KanaMemory._refresh_word_romaji_units(self)
        self._checkpoint()

    def submit_word_romaji(self, widget=None, **kwargs):
        session = _kana_rt.kana_session(self)
        if self.page != "question" or session.question.kind != "word_romaji":
            return
        self.check_answer(compose_romaji_parts(session.word_romaji_plan, list(session.word_romaji_parts)))

    def _word_romaji_submission(self, answer):
        return _kana_rt.word_romaji_submission(self, answer)

    def show_word_question(self, title):
        from .text_layout import font_scale

        session = _kana_rt.kana_session(self)
        question = session.question
        scale = font_scale()
        window_size = self.main_window.size
        # Keep the whole keyboard and answer controls reachable after layout changes.
        scroll_page = (question.kind in WORD_PRACTICE_KINDS or scale > 1.2
                       or getattr(window_size, "height", 820) < 740)
        _kana_rt.replace_session(self, word_answer="", word_input_mode="")
        answer_label = ui.label("＿", size=28, bold=True, color=GREEN, text_role="study")
        _kana_rt.set_word_answer_label(self, answer_label)
        keys = (normalize_word_keyboard_options(question.answer, question.options,
                    question.script, word_table=question.metadata.get("word_table", "partial"))
                if question.kind in WORD_PRACTICE_KINDS else list(dict.fromkeys(question.options)))
        available_width = max(1, window_size.width - 32)
        from .kana_keyboard_ui import candidate_keys, key_table
        from . import ui_components as ui_module
        full_table = (question.kind == "romaji_kana_full"
                      or question.metadata.get("word_table", "partial") == "full")
        keyboard_layout = key_table if full_table else candidate_keys
        def choose_key(value):
            current = _kana_rt.kana_session(self)
            if (current.question is question and self.page == "word_question"
                    and _kana_rt.word_answer_label(self) is answer_label and current.word_input_mode in ("", "table")):
                self.append_word_key(value)
                if callable(getattr(answer_label, "refresh_spelling", None)):
                    answer_label.refresh_spelling()

        keyboard, table_height, table_width = keyboard_layout(ui_module, keys, choose_key,
                                                             width=available_width, scale=scale)
        if scroll_page and table_width > available_width:
            keyboard = toga.ScrollContainer(content=keyboard, horizontal=True, vertical=False,
                                             style=Pack(height=table_height, margin_bottom=6))
        from .romaji_input_ui import word_converter
        conversion = word_converter(self, ui_module, question)
        meaning_mode = question.kind == "word_meaning_kana"
        prompts = [ui.label("片假名" if session.script == "katakana" else "平假名", size=13, color=MUTED),
                   *([self.note("含待审核词汇")] if session.research_enabled else []),
                   self.mixed_label("词义：" if meaning_mode else "词义提示：", ContentText(short(question.metadata.get("meaning_hint"), 160)) if question.metadata.get("meaning_hint") else "暂无", size=16 if meaning_mode else 12)]
        if question.metadata.get("word_romaji_drill"):
            prompts = [ui.label(question.metadata["romaji"], size=30, bold=True, color=GREEN),
                       ui.label("片假名" if session.script == "katakana" else "平假名", size=13, color=MUTED),
                       self.mixed_label("词义：", ContentText(short(question.metadata.get("meaning_hint"), 160)), size=15)]
        elif question.kind == "romaji_kana_full":
            prompts = [ui.label(question.metadata["romaji"], size=36, bold=True, color=GREEN),
                       ui.label("片假名" if session.script == "katakana" else "平假名", size=13, color=MUTED)]
        elif meaning_mode:
            prompts.append(ui.label(question.metadata["romaji"], size=24, bold=True, color=GREEN))
        else:
            prompts.append(ui.button("播放词语", self.play_question_audio, primary=True))
        # A masked contour still gives away the number of morae. Never register
        # a pitch slot on a kana spelling prompt, even when rebuilding a draft.
        # Once submitted, preview_practice_answer owns the feedback annotation.
        from .home_runtime import practice_progress_subtitle
        if current_platform == "android" and question.kind in WORD_PRACTICE_KINDS:
            from .word_input_ui import word_pad
            controls = word_pad(self, ui_module, question, answer_label, keyboard, conversion)
        else:
            controls = [
                answer_label, *conversion,
                ui.row(ui.button("删除末字", lambda w: self.delete_word_key()
                                 if _kana_rt.kana_session(self).question is question and self.page == "word_question"
                                 else None, flex=1, margin_right=6),
                       ui.button("提交答案", lambda w: self.check_answer(_kana_rt.kana_session(self).word_answer)
                                 if _kana_rt.kana_session(self).question is question and self.page == "word_question"
                                 else None, flex=1)),
                keyboard if scroll_page else toga.ScrollContainer(content=keyboard, horizontal=True,
                                                                 style=Pack(flex=1, margin_bottom=6)),
            ]
        self.screen("word_question", title, _kana_rt.question_notice(self), *prompts, answer_hint(self), *controls,
                    scroll=scroll_page, answer_id=question, subtitle=practice_progress_subtitle(self, main_lane_only=True))
        if callable(getattr(answer_label, "focus_spelling", None)) and not _kana_rt.kana_runtime(self).restoring_practice:
            answer_label.focus_spelling()
        KanaMemory._autoplay_question_prompt(self)

    def append_word_key(self, text):
        ans = _kana_rt.kana_session(self).word_answer + text
        _kana_rt.replace_session(self, word_answer=ans)
        _kana_rt.set_word_answer_text(self, ui.wrapped(ans, columns=18))
        KanaMemory._keystroke_checkpoint(self)

    def delete_word_key(self, widget=None, **kwargs):
        ans = _kana_rt.kana_session(self).word_answer[:-1]
        _kana_rt.replace_session(self, word_answer=ans)
        _kana_rt.set_word_answer_text(self, ui.wrapped(ans or "＿", columns=18))
        KanaMemory._keystroke_checkpoint(self)

    @page_view()
    def show_free_ink(self, widget=None, **kwargs):
        self.show_ink_page(free=True, title="自由试写识别")

    def show_ink_page(self, free, title):
        from .text_layout import font_scale

        window_size = getattr(getattr(self, "main_window", None), "size", None)
        scroll_page = (font_scale() > 1.2 or getattr(window_size, "height", 820) < 740
                       or self.model_state != "ready")
        session = _kana_rt.kana_session(self)
        visual = not free and session.question.kind == "romaji_handwriting"
        handles = _ink_rt.show_ink_page(
            self,
            free=free,
            title=title,
            script=session.script,
            visual_prompt=session.question.metadata["romaji"] if visual else None,
            scroll_page=scroll_page,
            is_android=current_platform == "android",
            question_notice=_kana_rt.question_notice(self),
            answer_hint_widget=None if free else answer_hint(self),
        )
        from .home_runtime import practice_progress_subtitle
        subtitle = None if free else practice_progress_subtitle(self, main_lane_only=True)
        self.screen("free_ink" if free else "ink_question", title, *handles.children,
                    scroll=handles.scroll, subtitle=subtitle, answer_id=None if free else session.question)
        self._redraw_ink()
        if not free:
            KanaMemory._autoplay_question_prompt(self)

    def _refresh_ink_action(self):
        _ink_rt.refresh_ink_action(self)

    def ink_resize(self, widget, width, height, **kwargs):
        _ink_rt.ink_resize(self, widget, width, height)

    def _ink_transform(self):
        return _ink_rt.ink_transform(self)

    def _ink_point(self, x, y):
        return _ink_rt.ink_point(self, x, y)

    def ink_touch_batch(self, widget, phase, points):
        """Keep every Android history sample, with one paint per event batch."""
        _ink_rt.ink_touch_batch(self, widget, phase, points)

    def ink_press(self, widget, x, y, **kwargs):
        _ink_rt.ink_press(self, widget, x, y)

    def ink_drag(self, widget, x, y, **kwargs):
        _ink_rt.ink_drag(self, widget, x, y)

    def ink_release(self, widget, x, y, **kwargs):
        _ink_rt.ink_release(self, widget, x, y)

    def _schedule_ink_draw(self):
        _ink_rt.schedule_ink_draw(self)

    def _redraw_ink(self):
        _ink_rt.redraw_ink(self)

    def clear_ink(self, widget=None, **kwargs):
        _ink_rt.clear_ink(self)

    def undo_ink(self, widget=None, **kwargs):
        _ink_rt.undo_ink(self)

    async def recognize_ink(self, widget=None, **kwargs):
        await _ink_rt.recognize_ink(
            self,
            cur_question=_kana_rt.kana_session(self).question,
            refresh_action_fn=lambda: KanaMemory._refresh_ink_action(self),
            wrapped_fn=ui.wrapped,
        )

    def confirm_ink(self, text, question=None):
        _ink_rt.confirm_ink(self, text, question)

    async def play_question_audio(self, widget=None, *, automatic=False, **kwargs):
        """The prompt button's play path; automatic=True is its quiet start when shown."""
        question, token = _kana_rt.kana_session(self).question, self._page_token
        if automatic:
            self._audio_serial += 1
        else:
            stop_playback(self)
        serial = self._audio_serial
        try:
            text = question.audio_text
            # Old saved questions keep their answers, draft and schedule. Resolve
            # only their sound at playback, using the same policy as the detail.
            if question.kind not in WORD_PRACTICE_KINDS:
                catalog = self.repo.kana_list()
                record = next((r for r in catalog if r["id"] == question.content_id), None) if isinstance(catalog, (list, tuple)) else None
                if record is not None:
                    plan = kana_audio_plan(record)
                    if not plan.isolated:
                        raise ValueError("此符号需在词语中示范，不能作为独立听音题。")
                    text = plan.text
            await self.platform.play(text)
            if token == self._page_token and question is _kana_rt.kana_session(self).question and serial == self._audio_serial:
                _kana_rt.mark_audio_played(self, True)
                self._checkpoint()
        except Exception as exc:
            if automatic:
                # No dialog on each question for a missing voice; the visible
                # button still reports the usual error when it is tapped.
                from .diagnostic_events import record_error
                record_error("prompt_autoplay", "play", exc)
            elif token == self._page_token and serial == self._audio_serial:
                self.alert(str(exc))

    def _autoplay_question_prompt(self):
        """Start a must-hear practice prompt once when shown; its button stays for replays.

        Must hear: the pages that show the sound as the prompt (听音手写假名 on the
        ink page, 听词选假名 on the word page). Other kinds show the symbol, romaji
        or meaning and stay silent. Success records what the button records.
        """
        session = _kana_rt.kana_session(self)
        question = session.question
        must_hear = {"kana_handwriting": "ink_question", "word_kana": "word_question"}
        if (question is None or self.page != must_hear.get(question.kind)
                or getattr(question, "metadata", {}).get("word_romaji_drill")):
            return False
        runtime = _kana_rt.kana_runtime(self)
        if question.kind == "word_kana" and runtime.restoring_practice:
            from .session_content import fingerprint
            if getattr(runtime, "resume_draft", None) == (session.attempt_key, fingerprint(question)):
                return False
        key = ("practice", session.session_id, session.question_index, question.kind)
        return autoplay_prompt(self, key, lambda: KanaMemory.play_question_audio(self, automatic=True),
                               heard=lambda: bool(_kana_rt.kana_evidence(self).question_audio_ok)
                               or _kana_rt.kana_session(self).question is not question)

    def speak_text(self, text):
        token = self._page_token
        stop_playback(self)
        serial = self._audio_serial
        async def play():
            try:
                if token != self._page_token or serial != self._audio_serial:
                    return
                await self.platform.play(text)
            except Exception as exc:
                if token == self._page_token and serial == self._audio_serial:
                    self.alert(str(exc))
        schedule_manual_audio(self, play())

    def speak_reviewed_parts(self, parts, pauses, *, current):
        from .reviewed_audio import play_parts
        if not current():
            return
        token = self._page_token
        stop_playback(self)
        serial = self._audio_serial

        def active():
            return token == self._page_token and serial == self._audio_serial and current()

        async def play():
            try:
                await play_parts(parts, pauses, play=self.platform.play, active=active)
            except Exception as exc:
                if active():
                    self.alert(str(exc))

        schedule_manual_audio(self, play())

    def speak_chinese(self, text, language):
        token = self._page_token
        self._audio_serial += 1
        serial = self._audio_serial
        async def play():
            try:
                if token != self._page_token or serial != self._audio_serial:
                    return
                await self.platform.play_chinese(text, language)
            except Exception as exc:
                if token == self._page_token and serial == self._audio_serial:
                    self.alert(error_message(exc))
        self.loop.create_task(play())

    def play_recording(self, audio):
        token = self._page_token
        stop_playback(self)
        serial = self._audio_serial
        async def play():
            try:
                if token != self._page_token or serial != self._audio_serial:
                    return
                path = recording_path(Path(__file__).parent / "resources", audio)
                await self.platform.play_recording(path)
            except Exception as exc:
                if token == self._page_token and serial == self._audio_serial:
                    self.alert(error_message(exc))
        self.loop.create_task(play())

    def open_url(self, url, *, title="外部资料", summary=""):
        if not url or urlsplit(url).scheme not in {"http", "https"}:
            self.alert("该资料尚无可打开的网页地址。")
            return
        message = f"{short(summary, 140)}\n来源网站：{urlsplit(url).hostname}\n将在系统浏览器查看原始资料。".strip()
        self._preview_link(("external_url", url), title, message, lambda: self._open_external_url(url), assisted=True, action="查看原文")

    def _open_external_url(self, url):
        try:
            self.platform.open_url(url)
        except Exception as exc:
            self.alert(str(exc))

    def reveal_answer(self, widget=None, **kwargs):
        if not _kana_rt.kana_evidence(self).question_audio_ok:
            self.alert("请先完整播放声音。语音失败不会计入复习。")
            return
        _kana_rt.mark_revealed(self, True)
        self.check_answer("")

    def _word_spelling_plan(self, answer):
        return _kana_rt.word_spelling_plan(self, answer)

    @page_view(replace=True)
    def check_answer(self, answer):
        if self.page not in {"question", "word_question", "ink_question"}:
            return
        # Save the typed draft as a question-page checkpoint before grading.
        KanaMemory.flush_drafts(self)
        session = _kana_rt.kana_session(self)
        question = session.question
        if question.kind in WORD_PRACTICE_KINDS and session.word_used_conversion:
            if self._checkpoint() is False:
                return
        from .kana_practice.answering import GradeRefused
        from .kana_practice.ui import feedback_pages
        outcome = _kana_rt.grade_answer(self, answer, monotonic_fn=time.monotonic)
        if isinstance(outcome, GradeRefused):
            self.alert(outcome.message)
            return
        if question.kind == "kana_romaji" and current_platform == "android":
            field = _kana_rt.romaji_input(self)
            if field is not None:
                ui.dismiss_keyboard(field)
        model = outcome.model
        attempt = self._attempt_key()
        comparison = build_spelling_comparison(
            self, model.expected_answer, model.answered_text,
            correct=model.correct, assisted=model.assisted,
            **({} if model.word_practice else {"text_role": model.comparison_text_role, "size": model.comparison_size}),
        )
        rule_widgets = ()
        if model.rule_ids:
            from .kana_rule_ui import rule_help_widgets
            rule_widgets = rule_help_widgets(self, model.rule_ids)
        practice_rows = KanaMemory._practice_only_rows(self)

        def on_speak():
            if self.page == "feedback" and _kana_rt.kana_session(self).question is question and self._attempt_key() == attempt:
                self.speak_text(model.audio_text)

        def on_rate(r):
            if _kana_rt.kana_session(self).question is question:
                self.save_rating(r)

        children = feedback_pages.feedback_page(
            model,
            comparison=comparison,
            rule_widgets=rule_widgets,
            practice_rows=practice_rows,
            on_speak=on_speak,
            on_rate=on_rate,
        )
        from .home_runtime import practice_progress_subtitle
        self.screen("feedback", model.title, *children, subtitle=practice_progress_subtitle(self, main_lane_only=True))
        self._checkpoint()
        # Every outcome has the same compact details entry, including revealed
        # answers and restored feedback. Grading remains independent of lookup.
        self.preview_practice_answer(answer, question)
        from .native_answer_ui import refresh
        refresh(self)
        autoplay_answer(self, model.audio_text, ("practice", self._attempt_key()))

    def save_rating(self, rating):
        if self.page != "feedback":
            return
        from .kana_practice.answering import RateBusy, RateError, RateRefused
        outcome = _kana_rt.commit_rating(
            self,
            rating,
            lazy=KanaMemory._lazy_practice_questions(self),
            existing_practice=KanaMemory._queue_practice(self, existing=True),
        )
        if isinstance(outcome, (RateRefused, RateBusy, RateError)):
            self.alert(outcome.message)
            return
        KanaMemory._dispatch_after_answer(self)

    def _dispatch_after_answer(self):
        """The next question after a durable answer (a rating, or a practice-only answer moved past)."""
        # Retire all earlier question/feedback views after the durable write.
        # Advancing is a replacement, never a route back to a submitted rating.
        self.back_stack.discard(PRACTICE_PAGES)
        self._navigating = True
        try:
            from .new_dispatch import study_path_available
            if study_path_available(self) and _kana_rt.practice_lane(self) == "main":
                # in extra practice, arranged work that has come due goes before the next question.
                from .extra_practice_runtime import before_next_question
                before_next_question(self)
                # record_review has already advanced the durable checkpoint.
                # Capturing this old feedback page would attach its answer to
                # the next question, so dispatch without another checkpoint.
                self.continue_study_path(_checkpoint_saved=True)
                self._view_key = ("continue_study_path", None)
            else:
                self.show_question()
                self._view_key = ("show_question", None)
            self._sync_back_handler()
        finally:
            self._navigating = False

    def _queue_practice(self, *, existing=False):
        """The kana queue's practice side (QueuePractice); ``existing``: only if this store's arrangement exists."""
        return _kana_rt.queue_practice(self, existing=existing)

    def _session_assisted(self):
        return _kana_rt.session_assisted(self)

    def _practice_only_rows(self):
        """A kana answer that is practice only: its result rows instead of ratings."""
        question = _kana_rt.kana_session(self).question
        effect = _kana_rt.practice_only_effect(self, lambda: KanaMemory._queue_practice(self))
        if effect is None:
            return []
        from .arrangement.services.deck_presenter import practice_result
        from .arrangement.ui.practice_deck_page import practice_result_rows
        return practice_result_rows(
            practice_result(bool(_kana_rt.kana_evidence(self).answer_correct), effect, practice_only_note=True),
            on_continue=lambda: self.save_rating(None) if _kana_rt.kana_session(self).question is question else None,
        )

    def _go_on_after_practice(self):
        """继续 after a practice-only kana answer: nothing is rated; its exposure row, then the next question."""
        from .kana_practice.answering import RateBusy, RateError
        outcome = _kana_rt.go_on_after_practice(self, existing_practice=KanaMemory._queue_practice(self, existing=True))
        if outcome is None:
            return False
        if isinstance(outcome, (RateBusy, RateError)):
            self.alert(outcome.message)
            return True
        KanaMemory._dispatch_after_answer(self)
        return True

    def show_practice_deck(self, deck, *, presenter=None, **flow):
        """The practice deck at the end of a batch: its flow is arrangement/ui DeckFlow.

        Memory only: 结束练习, back or any other page ends it, and nothing
        resumes it. Its end, like leaving it, returns to the finished batch.
        False: its first card could not be read (a busy database) and nothing
        was shown; the caller goes on to the batch's end page. ``presenter``
        and ``flow`` (leave, finish, before_next): extra practice's own
        (extra_practice_runtime).
        """
        from .answer_autoplay import autoplay_answer, autoplay_prompt, play_deck_listening
        from .arrangement.services import DeckPresenter
        from .arrangement.ui.practice_deck_flow import DeckFlow
        from .domain import utc_now
        from .native_answer_ui import refresh as refresh_answer

        def show(header, widgets, back):
            body = self.screen("practice_deck", header, *widgets, answer_id=id(widgets))
            if body is not None:   # the back key acts through the page's own leave button (_go_back_navigate)
                body._back_action = back
            token = self._page_token

            def current_body():
                slot = getattr(self, "content_slot", None)
                children = getattr(slot, "children", None)
                content = children[0] if children else None
                return getattr(content, "content", content) if content is not None else None

            if body is not None and current_body() is body:
                # Feedback capture/restore increments _page_token while remounting the same retained body;
                # checking the mounted body keeps deck controls active after returning from feedback while
                # still ignoring stale buttons from any replaced or left deck page.
                return lambda: self.page == "practice_deck" and current_body() is body
            return lambda: self.page == "practice_deck" and self._page_token == token

        def failed(exc):
            self.alert(("数据库正忙，" if is_database_locked(exc) else "") + f"练习记录尚未保存：{exc}")

        def unreadable(exc):
            from .diagnostic_events import record_error
            record_error("practice_rating", "read", exc)

        def deck_autoplay_prompt(text, key):
            platform = getattr(self, "platform", None)
            player = getattr(platform, "play", None)
            if not callable(player):
                return False
            token = self._page_token

            async def play():
                if token != self._page_token or self.page != "practice_deck":
                    return
                await player(text)

            return autoplay_prompt(self, key, play, heard=lambda: False)

        def deck_autoplay_answer(text, key):
            if not callable(getattr(getattr(self, "platform", None), "play", None)):
                return False
            return autoplay_answer(self, text, key)

        def deck_play_listening(text, key, done):
            def complete(success):
                done(success)
                refresh_answer(self)

            return play_deck_listening(self, text, key, complete)

        flow.setdefault("leave", lambda: self.show_question())
        flow.setdefault("autoplay_prompt", deck_autoplay_prompt)
        flow.setdefault("play_listening", deck_play_listening)
        flow.setdefault("autoplay_answer", deck_autoplay_answer)
        return DeckFlow(deck, presenter or DeckPresenter(), show=show, failed=failed, unreadable=unreadable,
                        speak=self.speak_text, now=utc_now, **flow).start()

    def _open_practice_deck(self):
        """At the end of a batch: the deck of the misses its practice-only answers still hold, if any."""
        practice = KanaMemory._queue_practice(self, existing=True)
        sid = _kana_rt.kana_session(self).session_id
        deck = practice.take_deck(sid) if practice is not None and sid else None
        if deck is None:
            return False
        return KanaMemory.show_practice_deck(self, deck)

    def alert(self, text):
        async def show():
            await self.main_window.dialog(toga.InfoDialog("提示", error_message(text)))
        dialog = show()
        try:
            self.loop.create_task(dialog)
        except RuntimeError as exc:
            # A loop shutting down can reject both a manual play and its alert.
            # There is nowhere to show a second dialog. Keep only error metadata.
            from .diagnostic_events import record_error
            dialog.close()
            record_error("dialog", "schedule", exc)


def main():
    freeze_startup_heap()
    return KanaMemory()
