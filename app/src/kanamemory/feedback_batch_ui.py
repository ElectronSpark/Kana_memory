"""Explicit batch selection, one in-flight diagnosis, durable opt-in continuation."""
import asyncio  # noqa: F401 - kept for test monkeypatch seam

from .native_widget_controls import form_args as native_form_args
from .native_ui import request_refresh
from . import feedback_runtime as _rt
from .feedback import display as _display
from .feedback.model import BATCH_STATES as STATES
from .feedback.ui import pages as _pages
from .feedback_analysis import generate
from .feedback_batch import FeedbackBatchStore, members
from .feedback_bindings import candidates
from .material_workflow import digest

__all__ = ["STATES", "asyncio", "generate", "render_jobs", "run", "show"]


def show(app, identity=None):
    service = FeedbackBatchStore(app.feedback_analysis())
    try:
        saved = service.get(identity) if identity else None
        ids = saved["feedback_ids"] if saved else sorted(_rt.peek_selected_ids(app))
        if not 1 <= len(ids) <= 10:
            raise ValueError("请先选择1至10条反馈。")
        records = [app.feedback_store().get(i) for i in ids]
        if any(r is None for r in records) and not saved:
            raise ValueError("部分反馈已删除，请重新选择。")
    except ValueError as exc:
        app.alert(str(exc))
        return

    view: dict = {"id": saved["id"] if saved else None, "records": records, "selected": {}}

    def active():
        return app.page == "feedback_batch" and _rt.batch_view(app) is view

    def refresh(widget=None):
        if active():
            render_jobs(app, view)

    def pause(widget=None):
        if active() and view["id"]:
            service.configure(view["id"], paused=True)
            view["status"].text = "已停止后续请求；当前已发送请求会保留结果。"

    handles = _pages.build_batch_page(
        archive_default=bool(saved["archive_after"]) if saved else False,
        on_run=lambda _w: run(app, view),
        on_pause=pause,
        on_refresh=refresh,
        on_back=lambda _w: app.show_feedback_manager(),
    )
    view["status"] = handles.status
    view["selection"] = handles.selection
    view["jobs"] = handles.jobs
    view["archive"] = handles.archive
    _rt.bind_batch_view(app, view)

    def mount():
        app.screen("feedback_batch", "批量 AI 检查", *handles.children,
                   **native_form_args("feedback_batch", handles.children))

    if saved:
        render_jobs(app, view)
        mount()
        return

    pools = [candidates(record["context"]) for record in records]
    records_by_id = {}
    pools_by_id = {}
    for record, pool in zip(records, pools):
        rid = record["id"]
        records_by_id[rid] = record
        pools_by_id[rid] = pool
        view["selected"][rid] = {b["id"] for b in pool}

    batch_models = _display.build_batch_records(records, pools)

    def on_toggle(record_id, binding_id, selected):
        if not active() or view["id"]:
            return
        chosen = view["selected"][record_id]
        if selected:
            chosen.add(binding_id)
        else:
            chosen.discard(binding_id)

    def on_reveal(record_id, box):
        if not active():
            return
        selection = view["selected"][record_id]
        picked = [b for b in pools_by_id[record_id] if b["id"] in selection]
        try:
            app._feedback_analysis_exposure(records_by_id[record_id], picked)
        except Exception:
            view["status"].text = "显示记录暂未保存，片段仍隐藏。"
            return
        _pages.render_batch_preview_values(box, [b["value"] for b in picked])

    _pages.render_batch_selection(view["selection"], batch_models, on_toggle=on_toggle, on_reveal=on_reveal)
    mount()


def render_jobs(app, view):
    if not view["id"]:
        return
    analysis = app.feedback_analysis()
    service = FeedbackBatchStore(analysis)
    jobs = service.jobs(view["id"])
    member_counts = []
    current_flags = []
    present_ids = []
    store = app.feedback_store()
    for job in jobs:
        ms = members(job["request"])
        member_counts.append(len(ms))
        current_flags.append(analysis.feedbacks_current(job["request"]))
        # No model summary or content names before the ordinary exposure gate.
        present_ids.append(next((m["feedback"]["id"] for m in ms if store.get(m["feedback"]["id"])), None))
    rows = _display.build_batch_job_rows(
        jobs,
        member_counts=member_counts,
        current_flags=current_flags,
        present_ids=present_ids,
    )
    _pages.render_batch_jobs(view["jobs"], rows, on_open_group=app.show_feedback_analysis)


def run(app, view):
    if app.page != "feedback_batch" or _rt.batch_view(app) is not view:
        return
    if _rt.batch_running(app):
        view["status"].text = "已有批次正在处理，可以返回继续学习。"
        return
    if not app.ai_connection_status().get("ready"):
        view["status"].text = "请先配置 AI 服务。"
        return
    service = FeedbackBatchStore(app.feedback_analysis())
    try:
        batch = service.get(view["id"]) if view["id"] else service.prepare({i: sorted(v) for i, v in view["selected"].items()})
        view["id"] = batch["id"]
        view["selection"].clear()
        jobs = service.jobs(batch["id"])
        render_jobs(app, view)
        pending = [j for j in jobs if j["status"] == "prepared"]
        if not pending:
            service.configure(batch["id"], archive_after=bool(view["archive"].value))
            archived = service.archive_completed(batch["id"])
            view["status"].text = (
                f"已归档 {len(archived)} 条已完成且未变更的反馈。"
                if archived
                else "没有尚未发送的检查；现有报告可继续审阅。"
            )
            return
        provider = app.tutor_client()
        config = getattr(provider, "config", {})
        consent = digest(
            ["feedback_batch_v1", batch["id"], config.get("protocol", ""), config.get("base_url", ""), provider.model]
        )
    except Exception as exc:
        view["status"].text = str(exc) if isinstance(exc, ValueError) else "暂时无法准备批量检查。"
        return
    _rt.set_batch_running(app, True)

    async def work():
        from .diagnostic_events import record_error
        from .request_outcome import finish_request

        failure = ""
        try:
            if consent not in _rt.batch_consents(app):
                ok = await app.main_window.dialog(
                    _pages.build_confirm_dialog(
                        "批量发送给当前 AI 服务？",
                        _display.batch_consent_body(
                            len(batch["feedback_ids"]),
                            len(pending),
                            base_url=config.get("base_url", ""),
                            model_name=provider.model,
                        ),
                    )
                )
                if not ok or app.page != "feedback_batch" or _rt.batch_view(app) is not view:
                    return
                _rt.add_batch_consent(app, consent)
            service.configure(batch["id"], paused=False, archive_after=bool(view["archive"].value))
            service.archive_completed(batch["id"])  # complete a prior result->archive interruption
            for job in service.jobs(batch["id"]):
                if service.get(batch["id"])["paused"]:
                    break
                if job["status"] != "prepared":
                    continue
                if service.analysis.current_request(job["request"]) != job["request"]:
                    service.analysis.cancel(job["id"])
                    continue
                token = service.analysis.begin(job["id"], provider.model)
                result = await finish_request("feedback_batch", generate, provider, job, token, service.analysis.finish)
                if result is None:
                    raise RuntimeError("Feedback result persistence unavailable")
                service.archive_completed(batch["id"])
                current = _rt.batch_view(app) or {}
                if app.page == "feedback_batch" and current.get("id") == batch["id"]:
                    render_jobs(app, current)
                    request_refresh(app)
        except Exception as exc:
            record_error("feedback_batch", "save", exc)
            failure = "已暂停后续请求。原任务保留，可稍后继续检查。"
            try:
                service.configure(batch["id"], paused=True)
            except Exception as failure_error:
                record_error("feedback_batch", "record_failure", failure_error)
                failure = "后续请求已停止，但暂停状态未保存；请重新打开检查。"
        finally:
            _rt.set_batch_running(app, False)
            current = _rt.batch_view(app) or {}
            if app.page == "feedback_batch" and current.get("id") == batch["id"]:
                try:
                    render_jobs(app, current)
                except Exception as exc:
                    record_error("feedback_batch", "refresh", exc)
                    failure = failure or "任务列表未刷新，请重新打开检查已保存的结果。"
                if failure:
                    current["status"].text = failure
                request_refresh(app)

    app.loop.create_task(work())
