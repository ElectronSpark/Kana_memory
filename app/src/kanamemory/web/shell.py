""" WebShellController: navigation, chrome, BackStack, drafts, dialogs, and SSE pub/sub.

Mirrors the mobile app's screen/chrome/BackStack/page_token/leave-guard rules
without importing Toga or kanamemory.app.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import queue
import threading
from typing import Any

from ..build_info import BUILD_DATE, VERSION
from ..navigation import BackStack, PageState
from ..ui_theme import ENTRY_BACKGROUNDS, GREEN, INK, MUTED, NEUTRAL, PAPER, SELECTED_TINT, WHITE
from .actor import StoreActor, WebRuntime
from .download_cache import DownloadCache
from .serialize import to_jsonable

PRACTICE_PAGES = frozenset({
    "question", "word_question", "ink_question", "feedback",
    "session_done", "session_wait", "dependency_wait",
})
LEARNING_PAGES = frozenset({
    "learning_familiarity", "learning_intro", "learning_card", "learning_batch_quiz",
    "learning_guide", "learning_question", "learning_feedback", "learning_done",
    "learning_wait", "learning_prerequisite", "kana_intro_wait",
    "extra_intro", "practice_deck", "study_pause_chooser", "study_section_prompt",
})
AI_PRACTICE_PAGES = frozenset({"ai_question", "ai_feedback", "ai_practice_done"})
TUTOR_PAGES = frozenset({
    "tutor_center", "tutor_wait", "tutor_loading", "tutor_question",
    "tutor_feedback", "tutor_chat", "tutor_profile",
})
DIAGNOSTIC_PAGES = frozenset({
    "retention_center", "retention_question", "retention_feedback", "retention_done",
    "retention_wait", "diagnostic_scope", "diagnostic_question", "diagnostic_feedback",
    "diagnostic_wait", "diagnostic_done", "diagnostic_dialogue",
})
DIAGNOSTIC_RUNNING = frozenset({"diagnostic_question", "diagnostic_feedback", "diagnostic_dialogue"})
KANA_ASSEMBLY_PAGE = "kana_assembly_wait"

FOCUSED_PAGES = (
    PRACTICE_PAGES
    | {"practice_setup", "word_drill_setup", "free_ink", "kana_introduction", "kana_intro_wait", KANA_ASSEMBLY_PAGE}
    | LEARNING_PAGES
    | AI_PRACTICE_PAGES
    | TUTOR_PAGES
    | DIAGNOSTIC_PAGES
)
DETAIL_PAGES = frozenset({
    "kana_detail", "kana_readings", "word_detail", "word_references",
    "character_catalog", "character_readings", "source", "notices", "progress", "cards", "card_detail",
    "learning_detail", "learning_feedback_detail", "learning_sources", "learning_dependencies",
    "learning_settings", "study_orientation", "learning_data", "learning_records", "prompt_settings",
    "item_examples", "example_detail", "example_sources", "example_picker", "example_editor",
    "example_library", "example_exchange", "lexical_example_detail", "lexical_example_sources",
    "lexical_example_library", "study_path", "study_stage", "study_unit", "study_section",
    "study_reference", "study_path_notes", "question_bank_lessons", "question_bank_item",
    "question_bank_detail", "records_browse", "records_browse_item_detail", "records_browse_kana_detail",
    "ai_center", "ai_form", "ai_target_picker", "ai_inbox", "ai_proposal", "ai_question_preview",
    "ai_candidate", "ai_service", "material_budget_settings", "material_tasks", "material_task",
    "material_verification", "material_usage", "material_source_copies", "material_revision",
    "material_study", "material_enrollment", "material_senses", "material_references",
    "material_reference_source", "material_reference_claim", "material_selection",
    "material_share_inbox", "content_libraries", "content_library_precheck",
    "content_library_versions", "romaji_tool", "kana", "words", "settings",
})
REPORT_PAGES = frozenset({
    "report_editor", "report_list", "report_detail", "feedback_analysis", "feedback_batch",
})
NAV_TABS = ("home", "practice_hub", "learning_library", "settings_hub")
DEFAULT_SUBTITLE = "假名 · 字源 · 听写 · 间隔复习"
PAGE_SUBTITLES = {
    KANA_ASSEMBLY_PAGE: "",
    "content_libraries": "内容库与路线",
    "practice_deck": "",
    "extra_intro": "",
}
ACTIVE_CONFIRM_EXIT_PAGES = frozenset({
    "question", "word_question", "ink_question", "feedback",
    "learning_question", "learning_feedback", "learning_card", "learning_batch_quiz",
    "practice_deck", "retention_question", "retention_feedback",
    "diagnostic_question", "diagnostic_feedback", "diagnostic_dialogue",
    "tutor_question", "tutor_feedback", "ai_question", "ai_feedback",
})
THEME_TOKENS = {
    "green": GREEN,
    "ink": INK,
    "muted": MUTED,
    "paper": PAPER,
    "white": WHITE,
    "neutral": NEUTRAL,
    "selected_tint": SELECTED_TINT,
    "entry_backgrounds": list(ENTRY_BACKGROUNDS),
}


@dataclass
class WebPageSnapshot:
    """Complete semantic representation of the current Web screen."""

    page: str
    title: str
    subtitle: str
    page_token: int
    view_key: list[Any]
    chrome: dict[str, Any]
    payload: dict[str, Any] = field(default_factory=dict)
    swipe: dict[str, Any] | None = None
    dialog: dict[str, Any] | None = None
    unsaved_draft_notice: str | None = None
    effects: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return to_jsonable({
            "page": self.page,
            "title": self.title,
            "subtitle": self.subtitle,
            "page_token": self.page_token,
            "view_key": self.view_key,
            "chrome": self.chrome,
            "payload": self.payload,
            "swipe": self.swipe,
            "dialog": self.dialog,
            "unsaved_draft_notice": self.unsaved_draft_notice,
            "effects": self.effects,
        })


class WebShellController:
    """Stateful single-session Web shell orchestrated over StoreActor."""

    def __init__(self, actor: StoreActor) -> None:
        self.actor = actor
        self.back_stack = BackStack(limit=24)
        self.page = "home"
        self.title = "假名记忆"
        self.subtitle = DEFAULT_SUBTITLE
        self.page_token = 0
        self.view_key: tuple[Any, ...] = ("show_home", None)
        self.practice_context = False
        self.scroll = True
        self.payload: dict[str, Any] = {}
        self.swipe: dict[str, Any] | None = None
        self.dialog: dict[str, Any] | None = None
        self._dialog_callbacks: dict[str, Callable[[WebRuntime, str], None]] = {}
        self._effects: list[dict[str, Any]] = []
        self._drafts: dict[str, dict[str, Any]] = {}
        self._draft_flusher: Callable[[WebRuntime, str, dict[str, Any]], bool] | None = None
        self._unsaved_draft_notice: str | None = None
        self._content_generation = 0
        self._bindings: dict[str, Any] = {}
        self._feedback_events: list[dict[str, Any]] = []
        self._action_handlers: dict[str, Callable[[WebRuntime, dict[str, Any]], Any]] = {}
        self._page_rebuilders: dict[str, Callable[[WebRuntime, Any], None]] = {}
        self._leave_guards: dict[str, Callable[[WebRuntime, str, Callable[[], None]], bool]] = {}
        self._sse_lock = threading.Lock()
        self._sse_subscribers: set[queue.Queue[dict[str, Any]]] = set()
        self.downloads = DownloadCache()
        self._lock = threading.RLock()

        self._register_core_handlers()
        self.actor.call(self._bind_platform_and_boot)

    def _bind_platform_and_boot(self, runtime: WebRuntime) -> None:
        runtime.platform.bind_audio_sink(self.emit_effect)
        self._open_initial_home(runtime)

    def _register_core_handlers(self) -> None:
        self.register_action("nav.tab", self._handle_nav_tab)
        self.register_action("shell.back", self._handle_back)
        self.register_action("shell.dialog", self._handle_dialog_response)
        self.register_action("shell.swipe", self._handle_swipe)
        self.register_action("shell.open_feedback", self._handle_open_feedback)
        self.register_action("shell.audio_play", self._handle_audio_play)
        self.register_action("shell.audio_stop", self._handle_audio_stop)

    def register_action(self, name: str, handler: Callable[[WebRuntime, dict[str, Any]], Any]) -> None:
        self._action_handlers[name] = handler

    def register_rebuilder(self, view_name: str, rebuilder: Callable[[WebRuntime, Any], None]) -> None:
        self._page_rebuilders[view_name] = rebuilder

    def register_leave_guard(
        self,
        page: str,
        guard: Callable[[WebRuntime, str, Callable[[], None]], bool],
    ) -> None:
        self._leave_guards[page] = guard

    def set_draft_flusher(self, flusher: Callable[[WebRuntime, str, dict[str, Any]], bool] | None) -> None:
        self._draft_flusher = flusher

    def bump_content_generation(self) -> int:
        self._content_generation += 1
        return self._content_generation

    def emit_effect(self, effect: dict[str, Any]) -> None:
        with self._lock:
            self._effects.append(dict(effect))

    def toast(self, message: str) -> None:
        self.emit_effect({"type": "toast", "message": str(message)})

    def open_dialog(
        self,
        *,
        dialog_id: str,
        title: str,
        message: str,
        confirm_label: str = "确定",
        cancel_label: str | None = "取消",
        destructive: bool = False,
        extra: dict[str, Any] | None = None,
        on_response: Callable[[WebRuntime, str], None] | None = None,
    ) -> None:
        self.clear_dialog()
        self.dialog = {
            "id": dialog_id,
            "title": str(title),
            "message": str(message),
            "confirm_label": str(confirm_label),
            "cancel_label": str(cancel_label) if cancel_label is not None else None,
            "destructive": bool(destructive),
            "extra": to_jsonable(extra or {}),
        }
        if on_response is not None:
            self._dialog_callbacks[dialog_id] = on_response

    def clear_dialog(self) -> None:
        self.dialog = None
        self._dialog_callbacks.clear()

    def register_download(self, token: str, filename: str, content_type: str, data: bytes) -> str:
        self.downloads.register(token, filename, content_type, data)
        return f"/api/download/{token}"

    def _compute_chrome(self, runtime: WebRuntime | None = None) -> dict[str, Any]:
        focused = self.page in FOCUSED_PAGES
        detail = self.page in DETAIL_PAGES or self.page in REPORT_PAGES
        hide_nav = (
            focused
            or self.page in {"report_editor", "report_detail", "feedback_analysis", "feedback_batch"}
            or self.practice_context
        )
        word_drill = self.page == "word_drill_setup" or (
            self.page in PRACTICE_PAGES
            and runtime is not None
            and getattr(runtime.store, "practice_lane", "main") == "word_romaji"
        )
        font_scale = runtime.platform.capabilities.font_scale if runtime is not None else 1.0
        compact_header = bool(
            detail
            or self.page in (LEARNING_PAGES | AI_PRACTICE_PAGES | TUTOR_PAGES | DIAGNOSTIC_PAGES)
            or self.page in {"home", "practice_hub", "learning_library", "settings_hub", "feedback"}
            or word_drill
            or (self.page == "kana" and font_scale > 1.2)
        )
        active_tab = self.page if self.page in NAV_TABS else None
        return {
            "show_back": bool(focused or detail),
            "back_label": "返回首页" if focused else "返回上一页",
            "show_nav": not hide_nav,
            "active_tab": active_tab,
            "compact_header": compact_header,
            "show_feedback": self.page not in REPORT_PAGES,
            "scroll": bool(self.scroll),
            "focused": focused,
            "practice_context": bool(self.practice_context),
        }

    def snapshot(self, runtime: WebRuntime | None = None, *, consume_effects: bool = False) -> WebPageSnapshot:
        with self._lock:
            effects = list(self._effects) if consume_effects else []
            if consume_effects:
                self._effects.clear()
            return WebPageSnapshot(
                page=self.page,
                title=self.title,
                subtitle=self.subtitle,
                page_token=self.page_token,
                view_key=list(self.view_key),
                chrome=self._compute_chrome(runtime),
                payload=to_jsonable(self.payload),
                swipe=to_jsonable(self.swipe),
                dialog=to_jsonable(self.dialog),
                unsaved_draft_notice=self._unsaved_draft_notice,
                effects=effects,
            )

    def _capture_current(self) -> PageState | None:
        if self.page_token == 0:
            return None
        state_content = {
            "subtitle": self.subtitle,
            "payload": to_jsonable(self.payload),
            "swipe": to_jsonable(self.swipe),
            "scroll": self.scroll,
            "practice_context": self.practice_context,
        }
        return PageState(
            key=self.view_key,
            name=self.page,
            title=self.title,
            content=state_content,
            bindings=dict(self._bindings),
            scroll=None,
            position=(0, 0),
            content_generation=self._content_generation,
        )

    def flush_drafts(self, runtime: WebRuntime) -> bool:
        if not self._drafts:
            return True
        ok = True
        for kind, data in list(self._drafts.items()):
            if self._draft_flusher is not None:
                try:
                    saved = bool(self._draft_flusher(runtime, kind, data))
                except Exception:  # noqa: BLE001
                    saved = False
                if saved:
                    self._drafts.pop(kind, None)
                else:
                    ok = False
            else:
                self._drafts.pop(kind, None)
        self._unsaved_draft_notice = None if ok else "有未保存的输入草稿，请稍后重试。"
        return ok

    def navigate(
        self,
        runtime: WebRuntime,
        page: str,
        title: str,
        payload: dict[str, Any],
        *,
        view_key: tuple[Any, ...] | None = None,
        replace: bool = False,
        subtitle: str | None = None,
        scroll: bool = True,
        swipe: dict[str, Any] | None = None,
        bindings: dict[str, Any] | None = None,
        broadcast: bool = False,
    ) -> WebPageSnapshot:
        """Transition to a new screen with mobile-parity BackStack and token rules."""
        self.flush_drafts(runtime)
        previous = self._capture_current()
        next_key = view_key if view_key is not None else (page, None)
        runtime.platform.stop()
        self.clear_dialog()
        self.page = page
        self.title = str(title)
        self.subtitle = PAGE_SUBTITLES.get(page, DEFAULT_SUBTITLE) if subtitle is None else str(subtitle)
        self.scroll = bool(scroll)
        self.payload = dict(payload)
        self.swipe = dict(swipe) if swipe is not None else None
        self._bindings = dict(bindings) if bindings is not None else {}
        if page in FOCUSED_PAGES:
            self.practice_context = True
        elif page == "home":
            self.practice_context = False
        self.page_token += 1
        self.back_stack.remember(previous, next_key, replace=replace)
        self.view_key = next_key
        self._feedback_events.append({
            "event": "screen",
            "page": page,
            "title": str(title),
            "at": datetime.now().isoformat(),
        })
        del self._feedback_events[:-20]
        snap = self.snapshot(runtime, consume_effects=False)
        if broadcast:
            self.publish_event("screen_updated", {"page": page, "page_token": self.page_token})
        return snap

    def return_home(self, runtime: WebRuntime) -> None:
        self.back_stack.pages.clear()
        self.practice_context = False
        self._open_initial_home(runtime, replace=True)
        self.back_stack.pages.clear()

    def _open_initial_home(self, runtime: WebRuntime, *, replace: bool = True) -> None:
        rebuilder = self._page_rebuilders.get("show_home")
        if rebuilder is not None:
            rebuilder(runtime, None)
            return
        # Fallback before registration of the full HomeOverviewService handler
        counts = {
            "kana_total": len(runtime.repo.kana_list()),
            "words_total": runtime.repo.word_count() if hasattr(runtime.repo, "word_count") else 0,
            "profile": runtime.content_profile(),
        }
        self.navigate(
            runtime,
            "home",
            "假名记忆",
            {
                "stats_line": f"今日学习准备就绪（内容库：{counts['profile']}）",
                "primary": {
                    "title": "继续学习",
                    "detail": "点击开始今日课程与复习安排",
                    "action": "home.primary",
                    "params": {},
                },
                "secondary": [],
                "counts": counts,
            },
            view_key=("show_home", None),
            replace=replace,
        )

    def _open_placeholder_tab(self, runtime: WebRuntime, tab: str) -> None:
        titles = {
            "practice_hub": "练习",
            "learning_library": "学习库",
            "settings_hub": "设置",
        }
        rebuilder = self._page_rebuilders.get(f"show_{tab}")
        if rebuilder is not None:
            rebuilder(runtime, None)
            return
        self.navigate(
            runtime,
            tab,
            titles.get(tab, tab),
            {"placeholder": True, "tab": tab},
            view_key=(f"show_{tab}", None),
            replace=True,
        )

    def _handle_nav_tab(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        tab = str(params.get("tab") or "home")
        if tab not in NAV_TABS:
            raise ValueError(f"Unsupported nav tab: {tab}")
        force = bool(params.get("force", False))
        # The upload belongs to the confirmation page, even when leaving for
        # another tab. Study-path confirmation keeps its existing home policy.
        leave = self.page == "content_library_precheck" or (tab == "home" and not force)
        guard = self._leave_guards.get(self.page) if leave else None
        if guard is not None and guard(
            runtime,
            tab,
            lambda: self._handle_nav_tab(runtime, {**params, "force": True}),
        ):
            return
        self.back_stack.pages.clear()
        self.practice_context = False
        if tab == "home":
            self._open_initial_home(runtime, replace=True)
        else:
            self._open_placeholder_tab(runtime, tab)

    def _handle_back(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        force = bool(params.get("force", False))
        if self.page == "home":
            return
        guard = self._leave_guards.get(self.page) if not force else None
        if guard is not None:
            previous_peek = self.back_stack.pages[-1] if self.back_stack.pages else None
            destination = "home" if previous_peek is None or previous_peek.name == "home" else "back"
            if guard(
                runtime,
                destination,
                lambda: self._handle_back(runtime, {**params, "force": True}),
            ):
                return
        if self.page in ACTIVE_CONFIRM_EXIT_PAGES and not force:
            self.open_dialog(
                dialog_id="confirm_practice_exit",
                title="返回首页",
                message="当前练习进度会自动保存，确定返回首页吗？",
                confirm_label="返回首页",
                cancel_label="继续学习",
                on_response=self._on_practice_exit_dialog,
            )
            return
        if self.page in FOCUSED_PAGES:
            self.return_home(runtime)
            return
        previous = self.back_stack.pop()
        if previous is None:
            self.return_home(runtime)
            return
        view_name, identity = previous.key if isinstance(previous.key, tuple) and len(previous.key) == 2 else (previous.name, None)
        if previous.content_generation != self._content_generation:
            rebuilder = self._page_rebuilders.get(str(view_name))
            if rebuilder is not None:
                rebuilder(runtime, identity)
                return
        content = previous.content if isinstance(previous.content, dict) else {}
        self.flush_drafts(runtime)
        runtime.platform.stop()
        self.clear_dialog()
        self.page = previous.name
        self.title = previous.title
        self.subtitle = str(content.get("subtitle") or PAGE_SUBTITLES.get(previous.name, DEFAULT_SUBTITLE))
        self.payload = dict(content.get("payload") or {})
        self.swipe = dict(content["swipe"]) if isinstance(content.get("swipe"), dict) else None
        self.scroll = bool(content.get("scroll", True))
        self.practice_context = bool(content.get("practice_context", False))
        self._bindings = dict(previous.bindings)
        self.view_key = previous.key
        self.page_token += 1

    def _on_practice_exit_dialog(self, runtime: WebRuntime, choice: str) -> None:
        if choice == "confirm":
            self.return_home(runtime)

    def _handle_dialog_response(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        dialog_id = str(params.get("id") or "")
        choice = str(params.get("choice") or "cancel")
        if self.dialog is None or self.dialog.get("id") != dialog_id:
            return
        callback = self._dialog_callbacks.get(dialog_id)
        # Disarm before calling out: the callback may open another dialog.
        self.clear_dialog()
        if callback is not None:
            callback(runtime, choice)

    def _handle_swipe(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        direction = params.get("direction")
        if isinstance(direction, str) and direction in ("-1", "1"):
            direction = int(direction)
        if type(direction) is not int or direction not in (-1, 1) or not self.swipe:
            return
        target_id = self.swipe.get("prev_id") if direction == -1 else self.swipe.get("next_id")
        action = self.swipe.get("action")
        if not target_id or not action:
            return
        handler = self._action_handlers.get(str(action))
        if handler is not None:
            handler(runtime, {**dict(self.swipe.get("params") or {}), "id": target_id, "in_place": True})

    def _handle_open_feedback(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        handler = self._action_handlers.get("feedback.open_editor")
        if handler is not None:
            handler(runtime, params)
            return
        self.toast("问题反馈页面将在后续里程碑启用。")

    def _handle_audio_play(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        media_url = params.get("media_url")
        text = params.get("text")
        if media_url:
            runtime.platform.play_media(str(media_url), label=str(params.get("label") or ""))
        elif text:
            runtime.platform.speak(
                str(text),
                language=str(params.get("language") or "ja"),
                rate=float(params.get("rate") or 1.0),
            )

    def _handle_audio_stop(self, runtime: WebRuntime, params: dict[str, Any]) -> None:
        del params
        runtime.platform.stop()

    def bootstrap(self) -> dict[str, Any]:
        def _read(runtime: WebRuntime) -> dict[str, Any]:
            return {
                "version": VERSION,
                "build_date": BUILD_DATE,
                "profile": runtime.content_profile(),
                "theme": THEME_TOKENS,
                "capabilities": runtime.platform.capabilities.to_dict(),
                "screen": self.snapshot(runtime, consume_effects=True).to_dict(),
            }

        return self.actor.call(_read)

    def current_screen(self) -> dict[str, Any]:
        return self.actor.call(lambda runtime: self.snapshot(runtime, consume_effects=True).to_dict())

    def dispatch_action(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        client_token: int | None = None,
    ) -> dict[str, Any]:
        payload = dict(params or {})

        def _run(runtime: WebRuntime) -> dict[str, Any]:
            if client_token is not None and client_token != self.page_token and action not in {"nav.tab", "shell.audio_stop"}:
                return {
                    "ok": False,
                    "stale": True,
                    "error": "页面已更新，已同步最新状态。",
                    "screen": self.snapshot(runtime, consume_effects=True).to_dict(),
                }
            handler = self._action_handlers.get(action)
            if handler is None:
                return {
                    "ok": False,
                    "error": f"未知操作：{action}",
                    "screen": self.snapshot(runtime, consume_effects=True).to_dict(),
                }
            try:
                result = handler(runtime, payload)
            except Exception as exc:  # noqa: BLE001
                message = str(exc).splitlines()[0] if str(exc) else "操作未能完成，请重试。"
                self.toast(message[:180])
                return {
                    "ok": False,
                    "error": message[:180],
                    "screen": self.snapshot(runtime, consume_effects=True).to_dict(),
                }
            return {
                "ok": True,
                "result": to_jsonable(result) if result is not None else None,
                "screen": self.snapshot(runtime, consume_effects=True).to_dict(),
            }

        return self.actor.call(_run)

    def update_draft(self, *, client_token: int, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        def _save(runtime: WebRuntime) -> dict[str, Any]:
            if client_token != self.page_token:
                return {"ok": False, "stale": True}
            self._drafts[str(kind)] = dict(data)
            if self._draft_flusher is not None:
                ok = self.flush_drafts(runtime)
                return {"ok": ok}
            return {"ok": True}

        return self.actor.call(_save)

    def update_capabilities(self, patch: dict[str, Any]) -> dict[str, Any]:
        def _apply(runtime: WebRuntime) -> dict[str, Any]:
            changed = runtime.platform.update_capabilities(patch)
            if changed and self.page == "home":
                self._open_initial_home(runtime, replace=True)
            return {
                "ok": True,
                "changed": changed,
                "capabilities": runtime.platform.capabilities.to_dict(),
                "screen": self.snapshot(runtime, consume_effects=True).to_dict(),
            }

        return self.actor.call(_apply)

    def subscribe_sse(self) -> queue.Queue[dict[str, Any]]:
        sub: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=32)
        with self._sse_lock:
            self._sse_subscribers.add(sub)
        return sub

    def unsubscribe_sse(self, sub: queue.Queue[dict[str, Any]]) -> None:
        with self._sse_lock:
            self._sse_subscribers.discard(sub)

    def publish_event(self, event: str, data: dict[str, Any]) -> None:
        message = {"event": event, "data": to_jsonable(data)}
        with self._sse_lock:
            subscribers = list(self._sse_subscribers)
        for sub in subscribers:
            try:
                sub.put_nowait(message)
            except queue.Full:
                pass
