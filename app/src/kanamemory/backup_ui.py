"""Exclusive, cancellable backup stages; SAF and confirmation stay on the UI."""
from __future__ import annotations

from datetime import datetime
from errno import EDQUOT, ENOSPC
from sqlite3 import SQLITE_FULL

from . import app_clock, speech_lifecycle
from . import backup_runtime as _rt
from . import progress_backup
from .backup import display as _display
from .backup.ui import manage_pages as _manage_pages
from .backup.ui import pages as _pages
from .backup_worker import BackupCancelled, BackupJob
from .domain import StudyStore

_other_app_work = _rt.other_app_work
_ready = _rt.check_ready
request_cancel = _rt.request_cancel
_restore_summary = _display.restore_summary


def _format_error(error) -> str:
    return str(error).strip() or type(error).__name__


def _backup_error_message(error) -> str:
    from .presentation import error_message

    cause, seen = error, set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if (getattr(cause, "errno", None) in (ENOSPC, EDQUOT)
                or getattr(cause, "winerror", None) in (39, 112)
                or getattr(cause, "sqlite_errorcode", None) == SQLITE_FULL):
            return "可用存储空间不足。请释放空间后重试。"
        cause = cause.__cause__ or cause.__context__
    return error_message(error)


def _native_export(app, model, handles, job):
    """Retain the active native surface and only mount the widget layer on fallback."""
    from .native_ui import Page, node

    def render():
        cancelling = _rt.state(app).cancel_requested
        actions = {} if cancelling else {"backup.cancel": lambda: request_cancel(app, expected_job=job)}
        return Page([
            node("text", text=model.cancelling_text if cancelling else model.title, style="title"),
            node("text", text=model.subtitle, style="muted"),
            node("button", "backup.cancel", text=model.cancel_label, enabled=not cancelling),
        ], actions=actions, layout="study", exclusive=True)

    def fallback():
        app.main_window.content = handles.root

    render.mount_compat = fallback
    return render


async def _stage(app, action, title, data=None, options=None):
    from .app import KanaMemory

    _ready(app)
    if app._checkpoint() is False:
        raise RuntimeError(_display.UNSAVED_CHECKPOINT_MESSAGE)
    old, data_dir, zone, lane = _rt.store_snapshot_params(app)
    previous = app.main_window.content
    job = BackupJob(action, data_dir, zone, data, options=options)
    stage_model = _display.stage_model(title)
    handles = _pages.build_busy_view(
        stage_model,
        on_cancel=lambda _w: request_cancel(app, expected_job=job),
    )

    def cancelled_notice():
        _pages.mark_cancelling(handles, stage_model.cancelling_text)
        if native is not None and bridge.source is native:
            bridge.request_refresh()

    KanaMemory._cancel_review_wait(app)
    bridge = getattr(app, "_native_ui", None)
    native = (_native_export(app, stage_model, handles, job)
              if action == "export" and getattr(bridge, "host", None) is not None else None)
    retained = _rt.begin_stage(app, job, cancelled_notice, handles.root, native=native)
    speech_lifecycle.detach(app)
    # Export only reads a committed snapshot. Keep an idle owner until its
    # replacement is ready: closing the last WAL connection on the UI thread
    # would synchronously checkpoint every pending frame just before export.
    # Restore, cleanup and any outstanding transaction retain exclusive close.
    keep_idle = action == "export" and native is not None and not old.in_transaction
    closed = False
    try:
        from .speaking.opt_in import retire_context
        retire_context(app)
        # This is a hard UI write barrier, in addition to the visible busy
        # layer and navigation/token guards. No connection crosses a thread.
        if not keep_idle:
            old.close()
            closed = True
        return await job.run()
    finally:
        # Release retained widget callbacks even when reopening fails. A stale
        # Cancel control also checks its job identity before touching a new job.
        committed = job.committed is not None
        _rt.record_stage_exit(app, committed=committed)
        if closed or keep_idle:
            try:
                reopened, learning = _rt.reopen_stores(
                    old,
                    data_dir,
                    zone,
                    lane,
                    study_store_cls=StudyStore,
                    imported=committed,
                )
            except Exception:
                if keep_idle:
                    old.close()
                failed_view = _pages.build_reopen_failed_view(
                    _display.reopen_failed_model(committed=committed, action=action),
                    on_exit=lambda _w: app.exit(),
                )
                _rt.fail_reopen(app, failed_view)
                raise
            if keep_idle:
                old.close()
            _rt.install_reopened_stores(app, reopened, learning)
        _rt.finish_stage(app, previous, retained, restored=committed and action == "restore")
        if closed or keep_idle:
            speech_lifecycle.resume(app)
        # Keep the exact retained view and unsaved controls on export, inspect,
        # cancellation and failure. Only a committed import clears old views.
        if getattr(app, "page", None) == "home":
            KanaMemory._arm_home_review_refresh(app)


async def export(app, *, previous=False):
    if not _rt.try_begin_request(app):
        return
    try:
        result = await _stage(app, "previous" if previous else "export", "正在准备学习备份…")
        if result.value is None:
            app.alert("还没有恢复前的自动备份。")
            return
        filename = _display.export_filename(f"{datetime.now():%Y%m%d-%H%M%S}", previous=previous)
        if await app.platform.export_backup(result.value, filename):
            kind = "恢复前的自动备份" if previous else "当前学习备份"
            app.alert(f"{kind}已导出。\n建议文件名：{filename}\n实际文件名和位置以保存时的选择为准。")
        else:
            app.alert("学习备份未保存。可重新导出。")
    except BackupCancelled:
        app.alert("已取消备份，学习记录和当前输入已保留。")
    except Exception as error:
        app.alert("无法导出备份：" + _backup_error_message(error))
    finally:
        _rt.end_request(app)


def _current_backup_notice(summary):
    def quantity(key, unit):
        amount = summary.get(key)
        return f"{amount} {unit}" if type(amount) is int and amount >= 0 else "未知"

    flag = summary.get("has_unfinished_session")
    pending = ("有" if flag else "无") if isinstance(flag, bool) else "未知"
    stamp = summary.get("created_at_utc") or "未知"
    return (
        "这个文件已是当前记录格式，无需转换。\\n"
        f"创建时间（UTC）：{stamp}\\n"
        f"记忆卡：{quantity('cards', '张')} · 课程内容：{quantity('learning_content', '项')}\\n"
        f"未完成练习：{pending}\\n未恢复或替换当前记录。"
    )


async def convert_legacy(app):
    """Save a converted copy; never restore or replace the active learner data."""
    if not _rt.try_begin_request(app):
        return
    try:
        _ready(app)
        data = await app.platform.import_backup()
        if data is None:
            return
        if not progress_backup.is_legacy_backup(data):
            # An arbitrary unrecognized file must not be labelled current.
            summary = (await _stage(app, "inspect", "正在检查学习记录…", data)).value
            app.alert(_current_backup_notice(summary))
            return
        converted = (await _stage(app, "convert", "正在转换旧版学习记录…", data)).value
        summary = (await _stage(app, "inspect", "正在核验转换结果…", converted)).value
        filename = _display.converted_filename(f"{datetime.now():%Y%m%d-%H%M%S}")
        if await app.platform.export_backup(converted, filename):
            app.alert(_display.convert_success_notice(summary))
        else:
            app.alert("转换后的副本未保存。可重新转换并导出。")
    except BackupCancelled:
        app.alert("已取消转换，当前学习记录和原文件未改动。")
    except Exception as error:
        app.alert("未能转换学习记录：" + _backup_error_message(error))
    finally:
        _rt.end_request(app)


async def restore(app):
    # This flag describes this request, including failures before a worker
    # starts. A previous successful restore must not label a picker error as
    # another committed replacement.
    if not _rt.try_begin_request(app, reset_committed=True):
        return
    committed = False
    try:
        _ready(app)
        data = await app.platform.import_backup()
        if data is None:
            return
        converted = progress_backup.is_legacy_backup(data)
        if converted:
            data = (await _stage(app, "convert", "正在转换旧版学习记录…", data)).value
        summary = (await _stage(app, "inspect", "正在检查学习备份…", data)).value
        try:
            current = app.store.record_management_overview()
        except Exception:
            # An unavailable overview is not an empty database.
            current = None
        confirmed = await app.main_window.dialog(
            _pages.build_restore_confirm_dialog(
                _display.restore_confirm_model(summary, converted=converted, current=current)
            )
        )
        if not confirmed:
            return
        previous = app.main_window.content
        result = await _stage(app, "restore", "正在恢复学习记录…", data)
        committed = result.committed
        if not committed:
            raise RuntimeError("学习记录未替换。")
        _rt.refresh_restored_app(app, previous)
        app.alert(_display.restore_success_notice(summary))
    except Exception as error:
        # Reopening can fail after commit, before _stage returns its result.
        if committed or _rt.restore_committed(app):
            app.alert(_display.REOPEN_FAILED_COMMITTED_MESSAGE)
        elif isinstance(error, BackupCancelled):
            app.alert("已取消恢复，原学习记录和当前输入已保留。")
        else:
            app.alert("未能恢复备份：" + _backup_error_message(error))
    finally:
        _rt.end_request(app)


def _scoped_export_error(error):
    """Return fixed UI copy without formatting storage or provider exceptions."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if (getattr(error, "errno", None) in (ENOSPC, EDQUOT)
                or getattr(error, "winerror", None) in (39, 112)
                or getattr(error, "sqlite_errorcode", None) == SQLITE_FULL):
            return "可用存储空间不足。请释放空间后重试。"
        error = error.__cause__ or error.__context__
    return "请检查保存位置是否可用，再重新导出。"


async def export_scoped(app, options):
    if not _rt.try_begin_request(app):
        return
    try:
        result = await _stage(app, "export_scoped", "正在准备导出的学习记录…", options=options)
        payload = result.value
        stamp = f"{app_clock.local_now():%Y%m%d-%H%M%S}"
        if payload.get("restorable"):
            filename = _display.export_filename(stamp, previous=False)
        else:
            filename = _display.scoped_export_filename(stamp, payload.get("scope_tag", "range"))
        if await app.platform.export_backup(payload["data"], filename):
            app.alert(_display.scoped_export_notice(payload))
        else:
            app.alert("本次导出的学习记录未保存。可重新导出。")
    except BackupCancelled:
        app.alert("已取消导出，学习记录未改动。")
    except Exception as error:
        app.alert("无法导出学习记录：" + _scoped_export_error(error))
    finally:
        _rt.end_request(app)


async def clean_history(app, options):
    if not _rt.try_begin_request(app, reset_committed=True):
        return
    try:
        _ready(app)
        from dataclasses import replace
        options = replace(options, preview_at=app_clock.utc_now())
        preview = app.store.preview_record_cleanup(options)
        if int(preview.get("total_items", 0)) <= 0:
            app.alert("当前所选范围内没有可清理的历史记录。")
            return
        confirmed = await app.main_window.dialog(
            _manage_pages.build_cleanup_confirm_dialog(_display.cleanup_confirm_model(preview))
        )
        if not confirmed:
            return
        result = await _stage(app, "clean_history", "正在备份并清理历史记录…", options=options)
        if result.committed and getattr(app, "page", None) == "record_manager":
            refresh = getattr(app, "show_record_manager", None)
            if callable(refresh):
                refresh()
        app.alert(_display.cleanup_result_notice(result.value))
    except BackupCancelled:
        app.alert("已取消清理，原学习记录未改动。")
    except Exception as error:
        prefix = "历史记录已清理，请重新打开应用：" if _rt.restore_committed(app) else "未能清理历史记录："
        app.alert(prefix + _format_error(error))
    finally:
        _rt.end_request(app)
