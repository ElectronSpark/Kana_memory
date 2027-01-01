"""Web handlers for Backup/Restore, Content Libraries, Feedback Reports, and Handwriting Canvas.

Directly reuses progress_backup, ContentLibraryService, FeedbackStore, and preserves
full stroke interoperability ((x, y, t_ms) strokes + canvas dimensions) without
ever fabricating handwriting recognition candidates.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import secrets
from typing import Any

from ..build_info import VERSION
from ..content_library.service import ContentLibraryAppService
from ..content_library_service import PendingRegistryMirrorError
from ..feedback_store import CATEGORIES, STATUSES, FeedbackStore
from ..progress_backup import export_backup, import_backup, inspect_backup
from .actor import WebRuntime
from .serialize import to_jsonable
from .shell import WebShellController


_FEEDBACK_PAGE_SIZE = 50


@dataclass
class _SystemState:
    staged_backup_bytes: bytes | None = None
    staged_backup_summary: dict[str, Any] | None = None
    staged_library_inspection: Any = None
    library_upload_id: str | None = None
    feedback_capture_context: dict[str, Any] = field(default_factory=dict)
    free_ink_strokes: list[list[list[float]]] = field(default_factory=list)
    free_ink_kana_id: str | None = None


def register_system_handlers(shell: WebShellController) -> None:
    state = _SystemState()

    # --- Backup Export / Inspect / Restore ---

    def open_backup(runtime: WebRuntime, params: dict[str, Any]) -> None:
        stats = runtime.store.stats()
        shell.navigate(
            runtime,
            "backup",
            "备份与恢复",
            {
                "stats": to_jsonable(stats),
                "staged_summary": to_jsonable(state.staged_backup_summary),
            },
            view_key=("backup", None),
            replace=bool(params.get("in_place", False)),
        )

    def do_export_backup(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        data = export_backup(runtime.store)
        token = secrets.token_urlsafe(16)
        filename = f"KanaMemory-learning-{VERSION}.zip"
        url = shell.register_download(token, filename, "application/zip", data)
        shell.emit_effect({"type": "download", "url": url, "filename": filename})
        shell.toast("备份（ZIP）已生成并开始下载。")

    def stage_backup_bytes(runtime: WebRuntime, data: bytes) -> dict[str, Any]:
        summary = inspect_backup(runtime.store, data)
        state.staged_backup_bytes = data
        state.staged_backup_summary = summary
        open_backup(runtime, {"in_place": True})
        return summary

    def confirm_restore_backup(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        if not state.staged_backup_bytes:
            shell.toast("请先选择并校验一个备份文件。")
            return
        summary = state.staged_backup_summary or {}
        shell.open_dialog(
            dialog_id="confirm_restore_backup",
            title="确认恢复学习记录",
            message=(
                f"将用该备份替换当前学习记录（卡片 {summary.get('cards', 0)} 张，"
                f"复习记录 {summary.get('reviews', 0)} 条，课程条目 {summary.get('learning_content', 0)} 项）。"
                "系统会先自动留存恢复前回滚副本。确定继续吗？"
            ),
            confirm_label="确定恢复",
            cancel_label="取消",
            destructive=True,
            on_response=_execute_restore_backup,
        )

    def _execute_restore_backup(runtime: WebRuntime, choice: str) -> None:
        if choice != "confirm" or not state.staged_backup_bytes:
            return
        result = import_backup(runtime.store, state.staged_backup_bytes)
        state.staged_backup_bytes = None
        state.staged_backup_summary = None
        try:
            runtime.study_arrangement().reconcile_scopes()
        except Exception as error:  # noqa: BLE001
            from ..diagnostic_events import record_error

            record_error("arrangement_scopes", "reconcile", error)
        shell.bump_content_generation()
        shell.toast(f"恢复成功（已恢复 {result.get('cards', 0)} 张卡片与 {result.get('learning_content', 0)} 项课程）。")
        open_backup(runtime, {"in_place": True})

    def discard_staged_backup(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        state.staged_backup_bytes = None
        state.staged_backup_summary = None
        open_backup(runtime, {"in_place": True})

    # --- Content Libraries ---

    def open_libraries(runtime: WebRuntime, params: dict[str, Any]) -> None:
        svc = runtime.content_library_service()
        reg = svc.registry()
        shell.navigate(
            runtime,
            "content_libraries",
            "内容库管理",
            {
                "registry": to_jsonable(reg),
                "libraries": to_jsonable((reg or {}).get("libraries", [])),
                "profile": runtime.content_profile(),
                "has_staged": state.staged_library_inspection is not None,
            },
            view_key=("content_libraries", None),
            replace=bool(params.get("in_place", False)),
        )

    def toggle_library_enabled(runtime: WebRuntime, params: dict[str, Any]) -> None:
        enabled = params.get("enabled")
        if not isinstance(enabled, bool) or not params.get("library_id"):
            shell.toast("内容库编号或开关状态无效，请重新选择。")
            return
        lid = str(params["library_id"])
        svc = runtime.content_library_service()
        if hasattr(svc, "set_enabled"):
            svc.set_enabled(lid, enabled)
            shell.toast("已更新内容库状态，重启服务后完全生效。")
        open_libraries(runtime, {"in_place": True})

    def begin_library_upload(runtime: WebRuntime, filename: str):
        svc = runtime.content_library_service()
        registry = svc.registry()
        if state.staged_library_inspection is not None:
            svc.discard(state.staged_library_inspection)
            state.staged_library_inspection = None
            state.library_upload_id = None
            # Retire the old confirmation before receiving its replacement. A
            # broken connection may never reach finish_library_upload.
            if shell.page == "content_library_precheck":
                open_libraries(runtime, {"in_place": True})
        staging = svc.open_staging(filename)
        upload_id = secrets.token_urlsafe(16)
        state.library_upload_id = upload_id
        return upload_id, shell.page_token, staging, registry, svc.stage_file

    def finish_library_upload(runtime: WebRuntime, upload_id: str, page_token: int, staged):
        svc = runtime.content_library_service()
        if state.library_upload_id != upload_id or shell.page_token != page_token:
            raise ValueError("已离开上传页面或选择了其他内容库文件，请重新上传。")
        inspection = svc.precheck_staged(staged)
        diffs = ContentLibraryAppService(svc).compute_differences(inspection)
        manifest = to_jsonable(inspection.manifest)
        precheck = inspection.precheck
        screen = shell.navigate(
            runtime,
            "content_library_precheck",
            "内容库导入预检",
            {
                "filename": inspection.source_name,
                "upload_id": upload_id,
                "manifest": manifest,
                "precheck": to_jsonable(precheck),
                "blocking_reasons": list(precheck.blocking_reasons()),
                "differences": to_jsonable(diffs),
            },
            view_key=("content_library_precheck", upload_id),
            replace=shell.page == "content_library_precheck",
        )
        state.staged_library_inspection = inspection
        return {"filename": inspection.source_name, "manifest": manifest, "upload_id": upload_id}, screen.to_dict()

    def require_staged_library(params: dict[str, Any]):
        if (state.staged_library_inspection is None or params.get("upload_id") != state.library_upload_id
                or shell.page != "content_library_precheck"
                or shell.payload.get("upload_id") != state.library_upload_id):
            raise ValueError("此内容库预检已失效，请重新上传文件。")
        return state.staged_library_inspection

    def install_staged_library(runtime: WebRuntime, params: dict[str, Any]) -> None:
        inspection = require_staged_library(params)
        accept_missing = params.get("accept_missing_references") is True
        accept_overrides = params.get("accept_overrides") is True
        confirm_duplicate = params.get("confirm_duplicate") is True
        precheck = inspection.precheck
        if precheck.blocking_reasons() and (precheck.refusals() or not accept_missing):
            raise ValueError("；".join(precheck.blocking_reasons()))
        if precheck.needs_duplicate_confirmation and not confirm_duplicate:
            raise ValueError("检测到相同版本的内容库，需要确认后才能重复导入。")
        svc = runtime.content_library_service()
        state.staged_library_inspection = None
        state.library_upload_id = None
        try:
            svc.install(inspection, accept_missing_references=accept_missing, accept_overrides=accept_overrides,
                        confirm_duplicate=confirm_duplicate)
        except PendingRegistryMirrorError as error:
            shell.toast(str(error))
        except Exception:
            # The installer has discarded this upload. Do not leave a dead confirmation page.
            open_libraries(runtime, {"in_place": True})
            raise
        else:
            shell.toast("内容库已安装，重启后生效。")
        open_libraries(runtime, {"in_place": True})

    def discard_library_upload(runtime: WebRuntime, params: dict[str, Any]) -> None:
        inspection = require_staged_library(params)
        runtime.content_library_service().discard(inspection)
        state.staged_library_inspection = None
        state.library_upload_id = None
        open_libraries(runtime, {"in_place": True})

    def leave_library_precheck(runtime: WebRuntime, _destination: str, _proceed) -> bool:
        if state.staged_library_inspection is not None:
            runtime.content_library_service().discard(state.staged_library_inspection)
            state.staged_library_inspection = None
        state.library_upload_id = None
        return False

    # --- Feedback Reports ---

    def open_feedback_editor(runtime: WebRuntime, _params: dict[str, Any]) -> None:
        state.feedback_capture_context = {
            "app_version": VERSION,
            "platform": "web",
            "page": {"name": shell.page, "title": shell.title},
            "recent_events": list(shell._feedback_events),
            "payload_keys": sorted(shell.payload.keys()),
        }
        shell.navigate(
            runtime,
            "report_editor",
            "反馈当前页面",
            {
                "captured_page": shell.page,
                "captured_title": shell.title,
                "categories": list(CATEGORIES),
            },
            view_key=("report_editor", shell.page),
        )

    def submit_feedback(runtime: WebRuntime, params: dict[str, Any]) -> None:
        note = str(params.get("note") or "").strip()
        category = str(params.get("category") or "other")
        if category not in CATEGORIES:
            category = "other"
        if not note:
            shell.toast("请填写反馈说明。")
            return
        fb: FeedbackStore = runtime.feedback_store()
        fb.create(note, state.feedback_capture_context or {"page": {"name": shell.page, "title": shell.title}}, category=category)
        shell.toast("反馈已保存在本地。")
        open_feedback_list(runtime, {})

    def feedback_filters(params: dict[str, Any], *, from_list: bool):
        status = params.get("status", shell.payload.get("status") if from_list else None)
        if status not in STATUSES:
            status = None
        query = str(params.get("query", shell.payload.get("query") if from_list else "") or "")
        return status, query

    def open_feedback_list(runtime: WebRuntime, params: dict[str, Any]) -> None:
        status, query = feedback_filters(params, from_list=shell.page == "report_list")
        offset = params.get("offset", 0)
        if type(offset) is not int or not 0 <= offset <= 10**9:
            raise ValueError("反馈分页范围不正确。")
        fb = runtime.feedback_store()
        total = fb.count_records(status=status, query=query)
        if offset and offset >= total:
            offset = max(0, (total - 1) // _FEEDBACK_PAGE_SIZE * _FEEDBACK_PAGE_SIZE)
        rows = fb.list_records(status=status, query=query, limit=_FEEDBACK_PAGE_SIZE, offset=offset)
        shell.navigate(
            runtime,
            "report_list",
            "本地问题反馈",
            {
                "status": status or "all",
                "statuses": list(STATUSES),
                "query": query,
                "items": to_jsonable(rows),
                "offset": offset,
                "page_size": _FEEDBACK_PAGE_SIZE,
                "total": total,
                "has_previous": offset > 0,
                "has_next": offset + len(rows) < total,
            },
            view_key=("report_list", (status or "all", query, offset)),
            replace=shell.page == "report_list" or bool(params.get("in_place", False)),
        )

    def open_feedback_detail(runtime: WebRuntime, params: dict[str, Any]) -> None:
        rid = str(params["id"])
        rec = runtime.feedback_store().get(rid)
        if not rec:
            shell.toast("未找到该反馈记录。")
            return
        shell.navigate(
            runtime,
            "report_detail",
            "反馈详情",
            {"record": to_jsonable(rec), "statuses": list(STATUSES)},
            view_key=("report_detail", rid),
            replace=bool(params.get("in_place", False)),
        )

    def update_feedback_status(runtime: WebRuntime, params: dict[str, Any]) -> None:
        rid = str(params["id"])
        status = str(params["status"])
        fb = runtime.feedback_store()
        if hasattr(fb, "update"):
            fb.update(rid, status=status)
            shell.bump_content_generation()
            shell.toast("反馈状态已更新。")
        open_feedback_detail(runtime, {"id": rid, "in_place": True})

    def export_feedback_zip(runtime: WebRuntime, params: dict[str, Any]) -> None:
        fb = runtime.feedback_store()
        scope = params.get("scope", "filtered")
        if scope not in {"all", "filtered"}:
            raise ValueError("请选择反馈导出范围。")
        status, query = (feedback_filters(params, from_list=shell.page == "report_list")
                         if scope == "filtered" else (None, ""))
        ids = fb.matching_ids(status=status, query=query)
        if not ids:
            shell.toast("当前没有可导出的反馈记录。")
            return
        prepared = fb.prepare_export(ids, format="zip")
        token = secrets.token_urlsafe(16)
        filename = f"KanaMemory-feedback-{VERSION}.zip"
        url = shell.register_download(token, filename, "application/zip", prepared.payload)
        shell.emit_effect({"type": "download", "url": url, "filename": filename})
        shell.toast(f"已导出 {prepared.record_count} 条反馈。")

    # --- Free Handwriting Canvas (stroke capture + persistence, zero fake recognition) ---

    def open_free_ink(runtime: WebRuntime, params: dict[str, Any]) -> None:
        kana_id = params.get("kana_id")
        kana = runtime.repo.get_kana(str(kana_id)) if kana_id else None
        if kana_id:
            state.free_ink_kana_id = str(kana_id)
        saved = runtime.store.get_setting("web_free_ink_draft_v1", {})
        if isinstance(saved, dict) and isinstance(saved.get("strokes"), list) and not state.free_ink_strokes:
            state.free_ink_strokes = saved["strokes"]
        shell.navigate(
            runtime,
            "free_ink",
            "自由手写板",
            {
                "kana": to_jsonable(kana),
                "strokes": state.free_ink_strokes,
                "handwriting_ready": False,
                "notice": "支持触屏与鼠标描摹练习，笔画草稿自动保存；Web 端不虚构手写识别结果。",
            },
            view_key=("free_ink", state.free_ink_kana_id),
            scroll=False,
            replace=bool(params.get("in_place", False)),
        )

    def save_free_ink_strokes(runtime: WebRuntime, params: dict[str, Any]) -> None:
        strokes = params.get("strokes")
        if isinstance(strokes, list):
            state.free_ink_strokes = strokes[:200]
            runtime.store.set_setting(
                "web_free_ink_draft_v1",
                {
                    "strokes": state.free_ink_strokes,
                    "ink_width": int(params.get("ink_width") or 360),
                    "ink_height": int(params.get("ink_height") or 240),
                },
            )
            shell.payload["strokes"] = state.free_ink_strokes

    # Attach helper upload hooks onto shell so server.py can invoke them on actor thread
    shell._stage_backup_bytes = stage_backup_bytes  # type: ignore[attr-defined]
    shell._begin_library_upload = begin_library_upload  # type: ignore[attr-defined]
    shell._finish_library_upload = finish_library_upload  # type: ignore[attr-defined]

    shell.register_action("backup.open", open_backup)
    shell.register_action("backup.export", do_export_backup)
    shell.register_action("backup.confirm_restore", confirm_restore_backup)
    shell.register_action("backup.discard_staged", discard_staged_backup)
    shell.register_action("libraries.open", open_libraries)
    shell.register_action("libraries.toggle_enabled", toggle_library_enabled)
    shell.register_action("libraries.install_staged", install_staged_library)
    shell.register_action("libraries.discard_staged", discard_library_upload)
    shell.register_leave_guard("content_library_precheck", leave_library_precheck)
    shell.register_action("feedback.open_editor", open_feedback_editor)
    shell.register_action("feedback.submit", submit_feedback)
    def rebuild_feedback_list(runtime: WebRuntime, identity: tuple[str, str, int]) -> None:
        status, query, offset = identity
        open_feedback_list(runtime, {"status": status, "query": query, "offset": offset, "in_place": True})

    shell.register_rebuilder("report_list", rebuild_feedback_list)
    shell.register_action("feedback.open_list", open_feedback_list)
    shell.register_action("feedback.open_detail", open_feedback_detail)
    shell.register_action("feedback.update_status", update_feedback_status)
    shell.register_action("feedback.export_zip", export_feedback_zip)
    shell.register_action("ink.open_free", open_free_ink)
    shell.register_action("ink.save_strokes", save_free_ink_strokes)
