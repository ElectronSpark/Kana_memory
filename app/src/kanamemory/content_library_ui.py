"""Settings → 内容库: list, add (precheck then confirm), enable/disable, remove.

The page reads and writes only through ContentLibraryService; no SQL here.
Presentation models and pure widget builders live in ``content_library/``;
mutable shell state lives in ``content_library_runtime.py`` (Design 13 S7.6b).
"""
from __future__ import annotations

import asyncio

from .native_widget_controls import form_args as native_form_args
from . import backup_runtime as _backup_rt
from . import content_library_rules as rules
from . import content_library_runtime as _rt
from . import library_activity
from . import library_file_open
from .content_availability import LIBRARY_CHANGE_NOTE
from .content_library import display as _display
from .content_library.model import (
    BUNDLED_REPLACED_NOTE,
    CONTENT_LIBRARY_PAGES,
    FAMILY_TITLES,
    LISTED,
    NO_AUTO_RESTART,
    PENDING_NOTE,
    REGISTRY_SIGNATURE_TEXT,
    RESTART_HOW,
    RESTART_NOW,
    RESTART_NOW_HINT,
    SOURCE_WARNINGS,
)
from .content_library.ui import pages as _pages
from .content_library_service import PendingRegistryMirrorError
from .navigation import page_view

__all__ = [
    "BUNDLED_REPLACED_NOTE",
    "CONTENT_LIBRARY_PAGES",
    "ContentLibraryUIMixin",
    "FAMILY_TITLES",
    "LISTED",
    "NO_AUTO_RESTART",
    "PENDING_NOTE",
    "REGISTRY_SIGNATURE_TEXT",
    "RESTART_HOW",
    "RESTART_NOW",
    "RESTART_NOW_HINT",
    "SOURCE_WARNINGS",
]

_message = _display.message_text
_short_sha = _display.short_sha
_time_text = _display.time_text
_family_line = _display.family_line


class ContentLibraryUIMixin:
    def content_library_service(self):
        return _rt.service(self)

    # ------------------------------------------------------------ restart (process_restart)

    def _can_restart(self):
        return getattr(getattr(self, "platform", None), "can_restart", False) is True

    def _restart_hint(self):
        """What an alert adds after 重启应用后生效: the page's 立即重启, or how to restart by hand."""
        return _display.restart_hint(can_restart=self._can_restart())

    def _close_for_restart(self):
        """The App's normal close (KanaMemory.on_exit): True when everything is saved and closed."""
        close = getattr(type(self), "on_exit", None)
        return callable(close) and close(self) is True

    def _restart_process(self):
        """The platform's restart; returns only when it did not happen. Tried at most once per process."""
        from . import process_restart

        process_restart.mark_attempt()
        try:
            return bool(self.platform.restart_app())
        except Exception as error:  # noqa: BLE001 - a refused restart leaves the app running
            from .diagnostic_events import record_error

            record_error("content_library", "restart", error)
            return False

    async def restart_for_library_change(self, widget=None, **kwargs):
        """立即重启: close as on a normal exit, then a new process loads the saved libraries."""
        outcome, reason = await self._restart_through_close()
        if outcome == "blocked":
            self.alert(reason)
        elif outcome == "unsupported":
            self.alert(RESTART_HOW)
        # "refused": the close said why (an unsaved draft, a running backup, ...); nothing was closed

    async def _restart_through_close(self):
        """The one restart path (立即重启 and the automatic restart): the App's normal close, then the
        platform's restart. Returns (why it did not restart, the blocking reason): "blocked" (backup,
        restore or a practice page shown), "unsupported" (no restart on this platform), "refused" (the close
        refused; nothing was closed). A platform that refuses after the close ends the app as before."""
        reason = self._content_library_blocked()
        if reason:
            return "blocked", reason
        if not self._can_restart():
            return "unsupported", None
        if not self._close_for_restart():
            return "refused", None
        if self._restart_process():
            return "restarted", None  # a real restart never returns
        # The platform refused: the stores are closed, so the app ends here.
        try:
            await self.main_window.dialog(_pages.build_info_dialog("未能重启", "未能自动重启。" + RESTART_HOW))
        finally:
            self.exit()
        return "ended", None

    # ------------------------------------------------------------ automatic restart (library_activity)

    def _begin_library_restart(self):
        """After a saved change that needs a restart, on the libraries page just built for it: the one place
        that decides. True: restart now (the caller then runs _automatic_library_restart; the notice, or a
        status block, says RESTARTING). False: the page's note says why the app will not restart by itself
        and the caller says what it said before."""
        state = library_activity.of(self)
        state.note = None
        if self.page not in {"content_libraries", "content_library_versions"}:
            return False  # the page was not built (a backup holds the screen)
        if not self._can_restart():
            state.note = NO_AUTO_RESTART["unsupported"]
            if state.slot is not None:
                self._render_restart_notice(state.slot)
            return False
        if state.working:
            state.advance(library_activity.RESTARTING)
        elif state.slot is not None:
            state.slot.clear()
            state.slot.add(self.note(library_activity.RESTARTING))
        else:
            return False  # nothing pending (a library removed before it was ever loaded): no restart
        return True

    async def _automatic_library_restart(self):
        """立即重启's path at once; when it does not restart, the page keeps today's note and 立即重启 and says why."""
        await asyncio.sleep(library_activity.PAINT_PAUSE)  # the notice is drawn before the app closes
        try:
            outcome, _ = await self._restart_through_close()
        except Exception as error:  # noqa: BLE001 - the page keeps today's note and button
            from .diagnostic_events import record_error

            record_error("content_library", "restart", error)
            outcome = "failed"
        state = library_activity.of(self)
        if outcome not in NO_AUTO_RESTART:
            # A real restart never returns; a platform that returns before its process ends ("restarted"), or
            # an app that ends, keeps the status: until then no page offers 添加内容库 or any other action.
            return
        state.note = NO_AUTO_RESTART[outcome]
        if _backup_rt.is_closing(self):
            return
        if state.end() and self.page == "content_libraries":
            self.show_content_libraries()  # the status block goes; the notice says why
        elif self.page == "content_library_versions":
            self.show_content_library_versions()
        elif state.slot is not None:
            self._render_restart_notice(state.slot)

    def _render_restart_notice(self, slot):
        """The pending-change note: 立即重启 where the platform can restart, else how to restart by hand, with
        the sentence on why the app did not restart by itself."""
        state = library_activity.of(self)
        model = _display.build_restart_notice_model(state.note, can_restart=self._can_restart())
        _pages.render_restart_notice(
            slot,
            model,
            note_builder=self.note,
            on_restart=lambda _w: self.loop.create_task(self.restart_for_library_change()),
        )

    def restart_for_pending_library_change(self):
        """At start-up, before any page: the App started again in this process (Android re-created
        its window) while a library change is pending, so this process still serves the old content.
        Restart once; when that returns, go on as before (the libraries page notes the change)."""
        from . import process_restart

        started_before = process_restart.note_start()
        if not started_before:
            return False
        try:
            pending = self.content_library_service().pending_restart()
        except Exception:  # noqa: BLE001 - no registry: nothing is pending
            pending = False
        action = process_restart.decide(
            started_before=started_before,
            change_pending=pending,
            can_restart=self._can_restart(),
            already_attempted=process_restart.attempted(),
        )
        if action != process_restart.RESTART:
            return False
        # Nothing to save yet: this start has written only committed rows (registry sync, round archive).
        return self._restart_process()

    def _content_library_blocked(self):
        # A sealed round the learner has left does not block (design 08 section 5.3): only a practice page
        # does; the restart's ordinary exit and start archive that round.
        return rules.change_blocked_reason(
            backup_busy=_backup_rt.is_busy(self),
            focused=getattr(self, "_practice_context", False),
        )

    def _discard_content_library_inspection(self):
        inspection = _rt.clear_inspection(self)
        if inspection is not None:
            self.content_library_service().discard(inspection)

    def content_library_installed_revisions(self, content_ids):
        """Revisions of installed core catalogue items (conflict rule c); read-only."""
        return _rt.app_service(self).installed_revisions(content_ids)

    def content_library_differences(self, inspection):
        """Phase 3/4 differences for the precheck page, from service reads only."""
        return _rt.app_service(self).compute_differences(
            inspection,
            installed_revisions_fn=self.content_library_installed_revisions,
        )

    @page_view()
    def show_content_libraries(self, widget=None, **kwargs):
        # The sentence on why the app did not restart by itself stays while this page is rebuilt; coming
        # here from any other page drops it. While a library file is read, checked or installed the page
        # shows the status block at its top and offers no action that starts another library operation.
        state = library_activity.of(self)
        rebuilt = getattr(self, "page", None) == "content_libraries"
        if not rebuilt:
            state.note = None
        state.slot = None
        working = state.working
        self._discard_content_library_inspection()
        try:
            overview = _rt.app_service(self).load_overview()
        except Exception as error:
            error_model = _display.build_libraries_page_model(
                (),
                working=working,
                status_phase=state.phase,
                status_file_name=state.file_name,
                wait_note=library_activity.WAIT_NOTE,
                pending=False,
                restart_note=state.note,
                can_restart=self._can_restart(),
                mismatch=False,
                replaced=None,
                error_text=_message(error),
            )
            handles = _pages.build_libraries_page(
                error_model,
                note_builder=self.note,
                entry_card_builder=self.entry_card,
                focus_widgets_by_row=(),
                on_back=self.go_back,
                on_restart=lambda _w: self.loop.create_task(self.restart_for_library_change()),
                on_add=self.add_content_library,
                on_toggle=self.toggle_content_library,
                on_remove=lambda lid: self.loop.create_task(self.remove_content_library(lid)),
            )
            if working:
                state.label = handles.status_label
                state.name_label = handles.status_name_label
            self.screen("content_libraries", "内容库", *handles.children,
                        **native_form_args("content_libraries", handles.children))
            return

        rows = overview["rows"]
        # Design 12 UI6: 设为重点 per library (none for one that is disabled or unusable, unless it is the focus).
        from .arrangement.model import FocusScope
        from .study_path_ui import focus_controls, focus_models

        focus_buttons = () if working else focus_models(self, *(FocusScope("library", row["library_id"]) for row in rows))
        focus_widgets_by_row = (
            ()
            if working
            else tuple(focus_controls(self, model, self.show_content_libraries) for model in focus_buttons)
        )
        page_model = _display.build_libraries_page_model(
            rows,
            working=working,
            status_phase=state.phase,
            status_file_name=state.file_name,
            wait_note=library_activity.WAIT_NOTE,
            pending=overview["pending"],
            restart_note=state.note,
            can_restart=self._can_restart(),
            mismatch=overview["mismatch"],
            replaced=overview["replaced"],
        )
        handles = _pages.build_libraries_page(
            page_model,
            note_builder=self.note,
            entry_card_builder=self.entry_card,
            focus_widgets_by_row=focus_widgets_by_row,
            on_back=self.go_back,
            on_restart=lambda _w: self.loop.create_task(self.restart_for_library_change()),
            on_add=self.add_content_library,
            on_toggle=self.toggle_content_library,
            on_remove=lambda lid: self.loop.create_task(self.remove_content_library(lid)),
            on_manage_versions=lambda lid: self.show_content_library_versions(lid),
            on_select_bundled=lambda _w: self.loop.create_task(self.select_bundled_core_library()),
        )
        if working:
            state.label = handles.status_label
            state.name_label = handles.status_name_label
        _rt.set_switches(self, handles.switches)
        self.screen("content_libraries", "内容库", *handles.children,
                    **native_form_args("content_libraries", handles.children))
        if self.page == "content_libraries":
            state.slot = handles.restart_slot

    def _library_work_current(self, token):
        """Whether the libraries page that shows the status (page token ``token``) is still the one shown."""
        return (
            self.page == "content_libraries"
            and self._page_token == token
            and not _backup_rt.is_closing(self)
        )

    async def _library_status_shown(self):
        """Let the event loop turn so the window draws the status block before the work starts."""
        await asyncio.sleep(library_activity.PAINT_PAUSE)

    async def add_content_library(self, widget=None, **kwargs):
        if _rt.request_active(self) or library_activity.of(self).working:
            return
        reason = self._content_library_blocked()
        if reason:
            self.alert(reason)
            return
        await self._precheck_content_library_file(self.platform.import_library_pack, "导入文件")

    # ------------------------------------------------------------ a library file opened from outside (library_file_open)
    def watch_library_file_requests(self):
        """At the end of start-up: the platform reports the files the app is asked to open (the launching
        intent now, later ones as they arrive); each is handled once the app runs, never earlier."""
        watch = getattr(getattr(self, "platform", None), "watch_library_file_requests", None)
        if not callable(watch):
            return False
        requests = library_file_open.of(self)
        try:
            watch(requests.deliver)
        except Exception as error:  # noqa: BLE001 - the app runs on without opening files
            from .diagnostic_events import record_error

            record_error("library_file_open", "request", error)
            return False
        # Started: the first page is shown and the record is open; the loop runs the handler after start-up.
        self.loop.call_soon(requests.start, self._schedule_library_file_open)
        return True

    def _schedule_library_file_open(self, request):
        self.loop.create_task(self.open_content_library_file(request))

    def _library_file_open_busy(self):
        navigation, root = getattr(self, "navigation", None), getattr(self, "root", None)
        flush = getattr(self, "flush_drafts", None)
        return library_file_open.busy(
            blocked_reason=self._content_library_blocked(),
            choosing=_rt.request_active(self),
            working=library_activity.of(self).working,
            confirming=getattr(self, "_leave_confirmation_active", False),
            navigation_hidden=navigation is not None and root is not None and navigation not in root.children,
            unsaved=callable(flush) and flush() is False,
        )

    async def open_content_library_file(self, request):
        """A library file the app was asked to open: the content library page with that file's precheck,
        the state after picking it with 添加内容库 (same inspection, texts and 安装 button). Never installs.
        While the app cannot leave what it is doing: one notice, and the request is dropped."""
        if _backup_rt.is_closing(self):
            return
        if self._library_file_open_busy():
            self.alert(library_file_open.BUSY_NOTICE)
            return
        shown = await self._precheck_content_library_file(
            lambda sink: self.platform.read_library_file(request, sink=sink),
            request.name,
            file_name=request.name,
        )
        if not shown:
            self.alert(library_file_open.BUSY_NOTICE)

    async def _precheck_content_library_file(self, read, source_name, *, file_name=None):
        """Read one pack file, stage and precheck it, show the precheck; the libraries page shows the status
        block meanwhile."""
        state = library_activity.of(self)
        _rt.set_request_active(self, True)
        state.begin(library_activity.READING, file_name)
        failure, staging = None, None
        try:
            self.show_content_libraries()
            if self.page != "content_libraries":
                return False
            token = self._page_token
            await self._library_status_shown()
            service = self.content_library_service()
            staging = service.open_staging(file_name or source_name)
            received = await read(staging)
            if received is None or not self._library_work_current(token):
                return True
            if isinstance(received, (bytes, bytearray)):
                await asyncio.to_thread(staging.write_all, received)  # a platform that hands over the bytes
            elif isinstance(received, str) and received.strip() and not file_name:
                file_name = library_file_open.display_name(received, None)
                staging.named(file_name)
                state.named(file_name)
            state.advance(library_activity.CHECKING)
            await self._library_status_shown()
            registry = service.registry()
            staged = await asyncio.to_thread(service.stage_file, staging, registry=registry)
            staging = None  # staged: discarded below with the inspection
            if not self._library_work_current(token) or self._content_library_blocked():
                service.discard(staged)
                return True
            inspection = await asyncio.to_thread(service.snapshot(staged.manifest).precheck_staged, staged)
            if not self._library_work_current(token) or self._content_library_blocked():
                service.discard(inspection)
                return True
            try:
                differences = self.content_library_differences(inspection)
            except Exception:
                service.discard(inspection)
                raise
            state.end()
            _rt.set_inspection(self, inspection, differences)
            self.show_content_library_precheck()
            return True
        except Exception as error:  # noqa: BLE001 - the learner reads one sentence; the detail is recorded
            failure = error
            return True
        finally:
            if staging is not None:
                staging.discard()  # cancelled, refused while copying, or failed before staging
            _rt.set_request_active(self, False)
            if state.end() and self.page == "content_libraries" and not _backup_rt.is_closing(self):
                self.show_content_libraries()  # the status block goes
            if failure is not None:
                self.alert(self._library_file_error(failure, file_name))

    def _library_file_error(self, error, file_name=None, *, prefix="无法读取内容库："):
        """One sentence for an error about a library file (content_library_rules.learner_error), after the
        file's name when known; anything else keeps its own message after ``prefix``."""
        sentence = rules.learner_error(error)
        if sentence is not None:
            from .diagnostic_events import record_error

            record_error("content_library", "read", error)
        return _display.format_library_file_error(
            error,
            sentence=sentence,
            is_version_refusal=rules.is_version_refusal(error),
            file_name=file_name,
            prefix=prefix,
        )

    @page_view()
    def show_content_library_precheck(self, widget=None, **kwargs):
        inspection = _rt.inspection(self)
        if inspection is None:
            self.show_content_libraries()
            return
        manifest, check = inspection.manifest, inspection.precheck
        differences = _rt.differences(self) or {}
        signature = differences.get("signature") or rules.pack_signature(inspection.report)
        can_trust = getattr(self.content_library_service(), "trust_signing_key", None) is not None
        model = _display.build_precheck_page_model(
            manifest,
            check,
            source_name=inspection.source_name,
            source_sha256=inspection.source_sha256,
            signature=signature,
            differences=differences,
            can_trust=can_trust,
        )
        children = _pages.build_precheck_page(
            model,
            heading_builder=self.heading,
            note_builder=self.note,
            on_cancel=lambda _w: self.show_content_libraries(),
            on_install=lambda accept_missing: self.loop.create_task(
                self.install_content_library(accept_missing_references=accept_missing)
            ),
            on_install_overrides=lambda _w: self.loop.create_task(
                self.install_content_library(accept_overrides=True)
            ),
            on_trust_key=lambda _w: self.trust_content_library_key(),
        )
        self.screen("content_library_precheck", "添加内容库", *children,
                    **native_form_args("content_library_precheck", children))

    @staticmethod
    def _content_library_replaceable(check, differences):
        """Conflicting ids the pack declares in overrides (section 6.3 b); core packs never need it."""
        return _display.replaceable_ids(check, differences)

    def trust_content_library_key(self):
        """TOFU confirmation: the service writes trusted_keys, then the precheck is redrawn."""
        inspection = _rt.inspection(self)
        differences = _rt.differences(self) or {}
        signature = differences.get("signature")
        if (
            inspection is None
            or self.page != "content_library_precheck"
            or signature is None
            or signature.trust is None
            or not signature.trust.can_confirm
        ):
            return
        try:
            updated = _rt.app_service(self).trust_signing_key(inspection, signature, differences)
        except Exception as error:
            self.alert("未能信任此公钥：" + _message(error))
            return
        _rt.set_differences(self, updated)
        self.show_content_library_precheck()

    async def install_content_library(self, *, accept_missing_references=False, accept_overrides=False):
        inspection = _rt.inspection(self)
        if inspection is None or self.page != "content_library_precheck":
            return
        differences = _rt.differences(self) or {}
        refusal = rules.install_refusal(inspection.report)
        if refusal:
            self.alert(refusal)
            return
        if differences.get("revision_errors"):
            self.alert("这个内容库文件有包错误（同 ID、同修订号但内容不同），不能安装。")
            return
        reason = self._content_library_blocked()
        if reason:
            self.alert(reason)
            return
        confirm_duplicate = False
        if inspection.precheck.needs_duplicate_confirmation:
            token = self._page_token
            confirmed = await self.main_window.dialog(
                _pages.build_confirm_dialog(
                    "确认重复导入",
                    inspection.precheck.duplicate_warning + "。\n\n确定仍要导入并保留一份副本吗？",
                )
            )
            if (not confirmed or self.page != "content_library_precheck"
                    or self._page_token != token or _rt.inspection(self) is not inspection
                    or self._content_library_blocked()):
                return
            confirm_duplicate = True
        service = self.content_library_service()
        _rt.clear_inspection(self)
        state = library_activity.of(self)
        _rt.set_request_active(self, True)
        state.begin(library_activity.INSTALLING, None if inspection.source_name == "导入文件" else inspection.source_name)
        # Threads: the re-check and the copy into the library folder run on a worker (prepare_install on a
        # snapshot, which reads the store here first); the registry write (commit_install) stays on this thread.
        try:
            self.show_content_libraries()  # the status block, from the 安装 tap until the restart
            await self._library_status_shown()
            snapshot = service.snapshot(inspection.manifest)
            prepared = await asyncio.to_thread(
                snapshot.prepare_install,
                inspection,
                accept_missing_references=accept_missing_references,
                accept_overrides=accept_overrides,
                confirm_duplicate=confirm_duplicate,
            )
            reason = self._content_library_blocked()
            if reason or _backup_rt.is_closing(self):
                service.abandon_install(prepared)
                raise ValueError(reason or "应用正在关闭。")
            entry = service.commit_install(prepared)
        except PendingRegistryMirrorError as error:
            _rt.set_request_active(self, False)
            state.end()
            if not _backup_rt.is_closing(self):
                self.show_content_libraries()
                self.alert(str(error))
            return
        except Exception as error:  # noqa: BLE001 - nothing was registered; the page says why
            _rt.set_request_active(self, False)
            state.end()
            if not _backup_rt.is_closing(self):
                self.show_content_libraries()
                self.alert(self._library_file_error(error, prefix="未能安装内容库："))
            return
        _rt.set_request_active(self, False)
        title = entry["summary"].get("title", entry["library_id"])
        on_page = self.page == "content_libraries"
        if entry["enabled"] and on_page and self._begin_library_restart():
            await self._automatic_library_restart()  # the status block says RESTARTING until the app closes
            return
        if state.end() and self.page == "content_libraries":
            self.show_content_libraries()
        if not entry["enabled"]:  # nothing to restart for: it stays off until enabled
            self.alert(f"已安装 {title}；这个内容库仍保持停用，启用并重启应用后才会载入。")
        else:
            self.alert(f"已安装 {title}，重启应用后生效。" + self._restart_hint())

    def toggle_content_library(self, library_id, control):
        if _rt.reverting(self):
            return
        reason = self._content_library_blocked()
        try:
            if reason:
                raise ValueError(reason)
            self.content_library_service().set_enabled(library_id, bool(control.value))
        except Exception as error:
            _rt.set_reverting(self, True)
            try:
                control.value = not control.value
            finally:
                _rt.set_reverting(self, False)
            self.alert(_message(error))
            return
        enabled = bool(control.value)
        self.show_content_libraries()
        if self._begin_library_restart():
            self.loop.create_task(self._automatic_library_restart())
        else:
            self.alert(
                "已启用，重启应用后载入。" + self._restart_hint()
                if enabled
                else "已停用：" + LIBRARY_CHANGE_NOTE + "。"
            )

    async def remove_content_library(self, library_id):
        reason = self._content_library_blocked()
        if reason:
            self.alert(reason)
            return
        token, origin = self._page_token, self.page
        service = self.content_library_service()
        try:
            notice = service.removal_notice(library_id)
            confirmed = await self.main_window.dialog(_pages.build_confirm_dialog("移除内容库", notice))
            if not confirmed or self.page != origin or self._page_token != token or self._content_library_blocked():
                return
            service.remove(library_id)
        except PendingRegistryMirrorError as error:
            self.show_content_libraries()
            self.alert(str(error))
            return
        except Exception as error:
            self.alert("未能移除内容库：" + _message(error))
            return
        self.show_content_libraries()
        if self._begin_library_restart():
            await self._automatic_library_restart()
        else:
            self.alert("已移除，重启应用后生效。进度记录已保留。" + self._restart_hint())

    # ------------------------------------------------------------ multi-version management & batch delete

    @page_view(detail=True)
    def show_content_library_versions(self, library_id=None, **kwargs):
        state = library_activity.of(self)
        if getattr(self, "page", None) != "content_library_versions":
            state.note = None
        state.slot = None
        target_id, sort_mode, descending, batch_mode, selected = _rt.version_view(self, library_id)
        if not target_id:
            self.show_content_libraries()
            return
        try:
            loaded = _rt.app_service(self).load_versions(target_id)
        except Exception as error:
            self.alert("无法读取版本列表：" + _message(error))
            self.show_content_libraries()
            return
        data = loaded["data"]
        deletable_keys = {item["version_key"] for item in data["versions"] if item["removable"]}
        inactive_keys = {item["version_key"] for item in data["versions"] if item["removable"] and not item["is_active"]}
        selected = selected & deletable_keys
        if selected != _rt.version_view(self)[4]:
            _rt.set_version_selected(self, selected)
        model = _display.build_versions_page_model(
            data,
            sort_mode=sort_mode,
            descending=descending,
            batch_mode=batch_mode,
            selected_keys=selected,
            pending=loaded["pending"],
            restart_note=state.note,
            can_restart=self._can_restart(),
            working=state.working,
        )

        def change_sort(mode):
            _rt.set_version_sort(self, mode)
            self.show_content_library_versions(target_id)

        def toggle_dir(_w=None):
            _rt.toggle_version_direction(self)
            self.show_content_library_versions(target_id)

        def toggle_batch(_w=None):
            _rt.toggle_version_batch(self)
            self.show_content_library_versions(target_id)

        def select_all(_w=None):
            _rt.set_version_selected(self, deletable_keys)
            self.show_content_library_versions(target_id)

        def select_inactive(_w=None):
            _rt.set_version_selected(self, inactive_keys)
            self.show_content_library_versions(target_id)

        def clear_selection(_w=None):
            _rt.set_version_selected(self, set())
            self.show_content_library_versions(target_id)

        def toggle_item(version_key):
            _rt.toggle_version_selected(self, version_key)
            self.show_content_library_versions(target_id)

        children, restart_slot = _pages.build_versions_page(
            model,
            heading_builder=self.heading,
            note_builder=self.note,
            entry_card_builder=self.entry_card,
            on_back=lambda _w: self.show_content_libraries(),
            on_restart=lambda _w: self.loop.create_task(self.restart_for_library_change()),
            on_select_bundled=lambda _w: self.loop.create_task(self.select_bundled_core_library()),
            on_change_sort=change_sort,
            on_toggle_direction=toggle_dir,
            on_toggle_batch=toggle_batch,
            on_select_all=select_all,
            on_select_inactive=select_inactive,
            on_clear_selection=clear_selection,
            on_toggle_item=toggle_item,
            on_select_version=lambda key: self.loop.create_task(self.select_content_library_version(target_id, key)),
            on_delete_single=lambda key: self.loop.create_task(self.delete_content_library_versions(target_id, (key,))),
            on_delete_batch=lambda _w: self.loop.create_task(
                self.delete_content_library_versions(target_id, tuple(sorted(_rt.version_view(self)[4])))
            ),
        )
        self.screen("content_library_versions", model.title, *children,
                    **native_form_args("content_library_versions", children))
        if self.page == "content_library_versions":
            state.slot = restart_slot

    async def select_bundled_core_library(self, widget=None, **kwargs):
        reason = self._content_library_blocked()
        if reason:
            self.alert(reason)
            return
        origin = getattr(self, "page", "content_libraries")
        try:
            result = _rt.app_service(self).select_bundled_core()
        except Exception as error:
            self.alert("未能切换至内建核心库：" + _message(error))
            return
        if not result["changed"]:
            self.alert("当前已使用内建核心库。")
            return
        if origin == "content_library_versions":
            self.show_content_library_versions(rules.CORE_LIBRARY_ID)
        else:
            self.show_content_libraries()
        if result["needs_restart"] and self._begin_library_restart():
            await self._automatic_library_restart()
        elif result["needs_restart"]:
            self.alert("已切换为内建核心库（原有导入版本均保留），重启应用后生效。" + self._restart_hint())
        else:
            self.alert("已切回当前已载入的内建核心库。")

    async def select_content_library_version(self, library_id, version_key):
        reason = self._content_library_blocked()
        if reason:
            self.alert(reason)
            return
        try:
            result = _rt.app_service(self).select_version(library_id, version_key)
        except Exception as error:
            self.alert("未能切换版本：" + _message(error))
            return
        if not result["changed"]:
            self.alert("该版本已是当前选中版本。")
            return
        self.show_content_library_versions(library_id)
        if result["needs_restart"] and self._begin_library_restart():
            await self._automatic_library_restart()
        elif result["needs_restart"]:
            self.alert("已切换内容库版本，重启应用后生效。" + self._restart_hint())
        else:
            self.alert("已切回本次启动已载入的版本，无需重启。")

    async def delete_content_library_versions(self, library_id, version_keys):
        reason = self._content_library_blocked()
        if reason:
            self.alert(reason)
            return
        keys = tuple(dict.fromkeys(version_keys))
        if not keys:
            self.alert("请先选择要删除的版本。")
            return
        token, origin = self._page_token, self.page
        app_svc = _rt.app_service(self)
        try:
            notice = app_svc.deletion_notice(library_id, keys)
            title = "批量删除版本" if len(keys) > 1 else "删除版本"
            confirmed = await self.main_window.dialog(_pages.build_confirm_dialog(title, notice))
            if not confirmed or self.page != origin or self._page_token != token or self._content_library_blocked():
                return
            result = app_svc.delete_versions(library_id, keys)
        except PendingRegistryMirrorError as error:
            _rt.clear_version_batch(self)
            self.show_content_libraries()
            self.alert(str(error))
            return
        except Exception as error:
            self.alert("未能删除版本：" + _message(error))
            return
        _rt.clear_version_batch(self)
        if result["library_removed"]:
            self.show_content_libraries()
        else:
            self.show_content_library_versions(library_id)
        if result["needs_restart"] and self._begin_library_restart():
            await self._automatic_library_restart()
        elif result["needs_restart"]:
            self.alert("已删除所选版本，重启应用后生效。进度记录已保留。" + self._restart_hint())
        elif result.get("cleanup_pending_paths"):
            self.alert("已移除所选版本记录，剩余文件会在下次启动时重试清理。")
        else:
            self.alert(f"已删除 {len(result['deleted_paths'])} 个非当前版本并释放存储空间，无需重启。")
