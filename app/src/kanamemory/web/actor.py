"""Single-thread StoreActor and WebPlatform runtime for KanaMemory Web.

SQLite StudyStore connections are single-thread owned (with TEMP tables and
triggers). StoreActor runs all store/service calls sequentially on one
dedicated thread while HTTP handler threads enqueue work onto it.
"""
from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
import os
from pathlib import Path
import queue
import threading
from typing import Any

from ..card_management import CardManager
from ..content import ContentRepository
from ..content_library_service import ContentLibraryService
from ..content_pack import clear_cache as clear_content_cache
from ..content_pack import lexicon_path, validate_installed_pack
from ..domain import StudyStore
from ..feedback_store import FeedbackStore
from ..kana_links import KanaLinkIndex
from ..learning_store import LearningStore
from ..origin_images import OriginImageCatalog
from ..practice_preferences import clean_preferences
from ..voice_policy import VOICE_LABELS, chinese_language


@dataclass
class WebCapabilities:
    """Browser-reported capabilities mirrored onto WebPlatform."""

    tts_ready: bool = False
    tts_status: str = "unavailable"
    tts_voice: str | None = None
    tts_detail: str = "等待浏览器检测日语语音；若系统未安装日语语音包，听力题将自动降级。"
    tts_voices: list[dict[str, Any]] = field(default_factory=list)
    handwriting_ready: bool = False
    viewport_width: int = 440
    font_scale: float = 1.0
    simulate_no_tts: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "tts_ready": bool(self.tts_ready and not self.simulate_no_tts),
            "tts_status": "unavailable" if self.simulate_no_tts else self.tts_status,
            "tts_voice": None if self.simulate_no_tts else self.tts_voice,
            "tts_detail": (
                "已启用无日语语音模拟模式；听力题将按降级规则处理。"
                if self.simulate_no_tts
                else self.tts_detail
            ),
            "tts_voices": [] if self.simulate_no_tts else list(self.tts_voices),
            "handwriting_ready": bool(self.handwriting_ready),
            "viewport_width": int(self.viewport_width),
            "font_scale": float(self.font_scale),
            "simulate_no_tts": bool(self.simulate_no_tts),
        }


class WebPlatform:
    """Toga-free platform adapter matching the surface services read."""

    name = "web"
    tts_engine = "web-speech"

    def __init__(self, capabilities: WebCapabilities | None = None) -> None:
        self.capabilities = capabilities or WebCapabilities()
        self._closed = False
        self._back_enabled = False
        self._swipe_enabled = False
        self._audio_sink: Callable[[dict[str, Any]], None] | None = None

    @property
    def tts_ready(self) -> bool:
        return bool(self.capabilities.tts_ready and not self.capabilities.simulate_no_tts)

    @property
    def tts_status(self) -> str:
        return "unavailable" if self.capabilities.simulate_no_tts else self.capabilities.tts_status

    @property
    def tts_voice(self) -> str | None:
        return None if self.capabilities.simulate_no_tts else self.capabilities.tts_voice

    @property
    def tts_detail(self) -> str:
        return self.capabilities.to_dict()["tts_detail"]

    @property
    def tts_voice_inventory(self) -> list[dict[str, Any]]:
        return [] if self.capabilities.simulate_no_tts else list(self.capabilities.tts_voices)

    def bind_audio_sink(self, sink: Callable[[dict[str, Any]], None] | None) -> None:
        self._audio_sink = sink

    def update_capabilities(self, patch: dict[str, Any]) -> bool:
        """Apply capability updates from the browser; returns True if readiness changed."""
        before = (self.tts_ready, self.capabilities.handwriting_ready)
        if "tts_ready" in patch:
            self.capabilities.tts_ready = bool(patch["tts_ready"])
        if "tts_status" in patch and isinstance(patch["tts_status"], str):
            self.capabilities.tts_status = patch["tts_status"]
        elif "tts_ready" in patch:
            self.capabilities.tts_status = "ready" if self.capabilities.tts_ready else "unavailable"
        if "tts_voice" in patch:
            voice = patch["tts_voice"]
            self.capabilities.tts_voice = str(voice) if voice else None
        if "tts_detail" in patch and isinstance(patch["tts_detail"], str):
            self.capabilities.tts_detail = patch["tts_detail"]
        elif "tts_ready" in patch:
            self.capabilities.tts_detail = (
                f"浏览器日语语音可用（{self.capabilities.tts_voice or '默认日语语音'}）。"
                if self.capabilities.tts_ready
                else "当前浏览器未检测到日语语音；朗读与听力题将自动降级或使用内置录音。"
            )
        if "tts_voices" in patch and isinstance(patch["tts_voices"], list):
            self.capabilities.tts_voices = [
                {
                    "name": str(v.get("name") or ""),
                    "lang": str(v.get("lang") or ""),
                    "local": bool(v.get("local", False)),
                }
                for v in patch["tts_voices"][:64]
                if isinstance(v, dict)
            ]
        if "viewport_width" in patch:
            try:
                self.capabilities.viewport_width = max(280, min(1920, int(patch["viewport_width"])))
            except (TypeError, ValueError):
                pass
        if "font_scale" in patch:
            try:
                self.capabilities.font_scale = max(0.75, min(2.5, float(patch["font_scale"])))
            except (TypeError, ValueError):
                pass
        if "simulate_no_tts" in patch:
            self.capabilities.simulate_no_tts = bool(patch["simulate_no_tts"])
        # Handwriting recognition is never fabricated on Web (matching DesktopPlatform).
        self.capabilities.handwriting_ready = False
        after = (self.tts_ready, self.capabilities.handwriting_ready)
        return before != after

    def emit_audio(self, command: dict[str, Any]) -> None:
        if not self._closed and self._audio_sink is not None:
            self._audio_sink(command)

    def speak(self, text: str, *, language: str = "ja", rate: float = 1.0) -> None:
        lang = chinese_language() if language == "zh" else "ja-JP"
        self.emit_audio({
            "type": "speak_tts",
            "text": str(text or ""),
            "lang": lang,
            "voice": self.tts_voice if language == "ja" else None,
            "rate": float(rate),
        })

    def play_media(self, media_url: str, *, label: str = "") -> None:
        self.emit_audio({"type": "play_audio", "url": media_url, "label": label})

    def stop(self) -> None:
        self.emit_audio({"type": "stop_audio"})

    def set_back_enabled(self, enabled: bool) -> None:
        self._back_enabled = bool(enabled)

    def set_swipe_enabled(self, enabled: bool) -> None:
        self._swipe_enabled = bool(enabled)

    def voice_label(self, language: str = "ja") -> str:
        return VOICE_LABELS.get(language, language)

    def close(self) -> None:
        self._closed = True


class WebRuntime:
    """All stores, repositories, and lazy service accessors owned by StoreActor."""

    def __init__(
        self,
        *,
        data_dir: Path,
        content_root: Path | None = None,
        simulate_no_tts: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.content_root = Path(content_root).resolve() if content_root is not None else None
        self.resources_dir = self.content_root or (Path(__file__).resolve().parents[1] / "resources")
        self.platform = WebPlatform(WebCapabilities(simulate_no_tts=simulate_no_tts))
        self.model_state = "unavailable"
        self._study_path_service = None
        self._study_arrangement = None
        self._study_admission = None
        self._content_library_service = None
        self._example_service = None
        self._feedback_store = None
        self._closed = False
        self._suspended = False

        self._configure_content_env()
        self._open_stores()

    def _configure_content_env(self) -> None:
        # Isolate content library root under this Web instance's data_dir so the
        # owner's personal desktop AppData libraries are never touched.
        lib_root = self.data_dir / "content_libraries"
        lib_root.mkdir(parents=True, exist_ok=True)
        os.environ["KANAMEMORY_LIBRARY_ROOT"] = str(lib_root)
        if self.content_root is not None:
            teaching = self.content_root / "teaching_content.sqlite3"
            if teaching.is_file():
                os.environ["KANAMEMORY_TEACHING_PACK"] = str(teaching)
        clear_content_cache()

    def _open_stores(self) -> None:
        validate_installed_pack()
        lex_path = (
            self.content_root / "content.sqlite3"
            if self.content_root is not None and (self.content_root / "content.sqlite3").is_file()
            else lexicon_path()
        )
        self.repo = ContentRepository(lex_path)
        self.store = StudyStore(self.data_dir, time_zone=None, upgrade_defaults=True)
        from ..material_qualification import bind_resources

        bind_resources(self.store, repo=self.repo)
        self.learning_store = LearningStore(self.store)
        try:
            self.content_library_service().startup_sync()
        except Exception as error:  # noqa: BLE001
            from ..diagnostic_events import record_error

            record_error("content_library", "sync", error)
        from ..practice_archive import archive_previous_rounds
        from ..practice_round import enable
        from ..retention_schedule import visit as retention_visit

        archive_previous_rounds(self.store)
        enable(self.store)
        retention_visit(self.store)
        self.kana_links = KanaLinkIndex(self.repo.kana_list())
        self.source_map = {s["id"]: s for s in self.repo.sources()}
        self.origin_images = OriginImageCatalog(self.resources_dir / "glyph_origins")
        self.card_manager = CardManager(self.store, self.repo)
        self.practice_preferences = clean_preferences(self.store.get_setting("practice_preferences", {}))
        self._suspended = False
        try:
            self.study_arrangement().reconcile_scopes()
        except Exception as error:  # noqa: BLE001
            from ..diagnostic_events import record_error

            record_error("arrangement_scopes", "reconcile", error)

    def content_profile(self) -> str:
        try:
            meta = self.repo.metadata() if hasattr(self.repo, "metadata") else {}
            if isinstance(meta, dict) and meta.get("content_profile"):
                return str(meta["content_profile"])
        except Exception:  # noqa: BLE001
            pass
        return "demo" if (self.resources_dir / "public-content-manifest.json").is_file() else "personal"

    def content_library_service(self) -> ContentLibraryService:
        if self._content_library_service is None:
            self._content_library_service = ContentLibraryService(
                self.store,
                root=self.data_dir / "content_libraries",
            )
        return self._content_library_service

    def study_path_service(self):
        if self._study_path_service is None:
            from ..study_path import StudyPathService

            self._study_path_service = StudyPathService(self.repo, self.store, self.learning_store)
        return self._study_path_service

    def study_arrangement(self):
        if self._study_arrangement is None:
            from ..answer_input import system_japanese_enabled
            from ..arrangement.assembly import StoreArrangement

            self._study_arrangement = StoreArrangement.for_store(
                self.store,
                routes=self.study_path_service,
                repository=lambda: self.repo,
                kana_kinds=lambda: self.queue_kinds(self.store.load_session_progress(lane="main", lazy_questions=True)),
                course_kinds=lambda: self.learning_preferences()["enabled"],
                japanese_input=lambda: bool(system_japanese_enabled(self.store)),
            )
        return self._study_arrangement

    def study_admission(self):
        if self._study_admission is None:
            from ..admission.assembly import StoreAdmission
            from ..admission.model import AddInputs

            def _inputs(pending):
                from ..practice_preferences import enabled_preference_kinds

                course_kinds = tuple(self.learning_preferences()["enabled"])
                kana_kinds = tuple(
                    self.queue_kinds(pending) if pending else enabled_preference_kinds(self.practice_preferences)
                )
                return AddInputs(
                    course_kinds,
                    kana_kinds,
                    speech_ready=bool(self.platform.tts_ready),
                    handwriting_ready=self.model_state == "ready",
                )

            self._study_admission = StoreAdmission.for_store(
                self.store,
                self.learning_store,
                paths=self.study_path_service,
                repository=lambda: self.repo,
                inputs=_inputs,
                arrangement=self.study_arrangement,
            )
        return self._study_admission

    def feedback_store(self) -> FeedbackStore:
        if self._feedback_store is None:
            self._feedback_store = FeedbackStore(self.data_dir / "feedback.sqlite3")
        return self._feedback_store

    def learning_preferences(self) -> dict[str, Any]:
        from ..learning_questions import AUDIO_WORD_KIND, OPT_IN_LISTENING_KINDS, stored_enabled_kinds

        saved = list(stored_enabled_kinds(self.store.get_setting("learning_preferences_v1", {})))
        if self.platform.tts_ready:
            enabled = saved
        else:
            audio_only = set(OPT_IN_LISTENING_KINDS) | {AUDIO_WORD_KIND, "vocab_audio_meaning"}
            enabled = [kind for kind in saved if kind not in audio_only]
        return {"enabled": enabled, "saved": saved}

    def queue_kinds(self, pending: dict[str, Any] | None) -> list[str]:
        from ..kana_practice.session import KanaPracticeSession
        from ..practice_preferences import enabled_preference_kinds

        regular = list(enabled_preference_kinds(self.practice_preferences))
        if not pending:
            return regular
        return KanaPracticeSession(self.store, self.repo).queue_kinds(pending, regular_kinds=regular)

    def word_drill_remaining(self, pending: dict[str, Any] | None) -> int:
        if not isinstance(pending, dict):
            return 0
        questions = pending.get("questions") or []
        idx = int(pending.get("question_index") or 0)
        return max(0, len(questions) - idx)

    def suspend_store_for_backup(self) -> None:
        """Close the learner SQLite connection cleanly before an exclusive backup/restore job."""
        if self._suspended or self._closed:
            return
        self._study_path_service = None
        self._study_arrangement = None
        self._study_admission = None
        self._content_library_service = None
        self._example_service = None
        self.store.close()
        self._suspended = True

    def resume_store_after_backup(self) -> None:
        """Reopen the learner SQLite connection after a backup/restore job finishes."""
        if not self._suspended or self._closed:
            return
        self.store = StudyStore(self.data_dir, time_zone=None)
        from ..material_qualification import bind_resources
        from ..practice_archive import archive_previous_rounds
        from ..practice_round import enable

        bind_resources(self.store, repo=self.repo)
        self.learning_store = LearningStore(self.store)
        archive_previous_rounds(self.store)
        enable(self.store)
        self.card_manager = CardManager(self.store, self.repo)
        self.practice_preferences = clean_preferences(self.store.get_setting("practice_preferences", {}))
        self._suspended = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.platform.close()
        if not self._suspended:
            try:
                from ..practice_archive import archive_previous_rounds

                archive_previous_rounds(self.store)
            except Exception:  # noqa: BLE001
                pass
            try:
                self.store.close()
            except Exception:  # noqa: BLE001
                pass
        if self._feedback_store is not None:
            try:
                self._feedback_store.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.repo.close()
        except Exception:  # noqa: BLE001
            pass


class StoreActor:
    """Dedicated single thread owning WebRuntime and executing callbacks sequentially."""

    def __init__(
        self,
        *,
        data_dir: Path,
        content_root: Path | None = None,
        simulate_no_tts: bool = False,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._content_root = Path(content_root) if content_root is not None else None
        self._simulate_no_tts = bool(simulate_no_tts)
        self._queue: queue.Queue[tuple[Callable[[WebRuntime], Any], Future[Any]] | None] = queue.Queue()
        self._ready: Future[None] = Future()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="km-store-actor", daemon=True)
        self._thread.start()
        self._ready.result()

    @property
    def thread_ident(self) -> int | None:
        return self._thread.ident

    def _run(self) -> None:
        runtime: WebRuntime | None = None
        try:
            runtime = WebRuntime(
                data_dir=self._data_dir,
                content_root=self._content_root,
                simulate_no_tts=self._simulate_no_tts,
            )
            self._ready.set_result(None)
        except Exception as exc:  # noqa: BLE001
            self._ready.set_exception(exc)
            return
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                fn, future = item
                if future.set_running_or_notify_cancel():
                    try:
                        result = fn(runtime)
                    except BaseException as exc:  # noqa: BLE001
                        future.set_exception(exc)
                    else:
                        future.set_result(result)
        finally:
            if runtime is not None:
                runtime.close()

    def call(self, fn: Callable[[WebRuntime], Any]) -> Any:
        """Execute ``fn(runtime)`` on the actor thread and return its result."""
        if self._closed:
            raise RuntimeError("StoreActor is closed")
        future: Future[Any] = Future()
        self._queue.put((fn, future))
        return future.result()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._thread.join(timeout=10.0)
