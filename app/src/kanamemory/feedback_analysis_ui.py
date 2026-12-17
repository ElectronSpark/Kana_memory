"""Explicit small outbound manifests; reports remain opt-in during practice."""
import asyncio  # noqa: F401 - kept for test monkeypatch seam

from .native_widget_controls import form_args as native_form_args
from .native_ui import request_refresh
from . import feedback_runtime as _rt
from .feedback import display as _display
from .feedback.model import FIELD_LABELS, KINDS
from .feedback.ui import pages as _pages
from .feedback_analysis import FeedbackAnalysisStore, feedback_version, generate
from .feedback_bindings import candidates
from .material_workflow import digest
from .navigation import page_view

__all__ = [
    "FIELD_LABELS",
    "FeedbackAnalysisStore",
    "FeedbackAnalysisUIMixin",
    "KINDS",
    "asyncio",
    "candidates",
    "digest",
    "feedback_version",
    "generate",
]


class FeedbackAnalysisUIMixin:
    @page_view(replace=True)
    def show_feedback_batch(self, widget=None, *, identity=None):
        from .feedback_batch_ui import show

        show(self, identity)

    def feedback_analysis(self):
        return _rt.analysis_store(self)

    def open_feedback_analysis_detail(self):
        state = _rt.detail(self)
        if self._feedback_dirty(state, detail=True):
            state["message"].text = "先保存修改，再检查这条反馈。"
            return
        self.show_feedback_analysis(state["id"])

    @page_view(replace=True)
    def show_feedback_analysis(self, identity):
        record = self.feedback_store().get(identity)
        if record is None:
            return self.show_feedback_manager()
        pool = candidates(record["context"])
        jobs = self.feedback_analysis().reports(identity)
        from .feedback_batch import members

        latest = next((j for j in jobs if self.feedback_analysis().feedbacks_current(j["request"])), None)
        member = next((r for r in members(latest["request"]) if r["feedback"]["id"] == identity), None) if latest else None
        selected = {b["id"] for b in member["bindings"]} if member else set()
        view: dict = {"record": record, "pool": pool, "selected": selected, "opened": False}
        handles = _pages.build_analysis_page(
            record["note"],
            on_reveal=lambda _w: self.reveal_feedback_fragments(view),
            on_run=lambda _w: self.run_feedback_analysis(view),
            on_back=lambda _w: self.show_feedback_detail(identity),
        )
        view["status"] = handles.status
        view["items"] = handles.items
        view["reports"] = handles.reports
        _rt.bind_analysis_view(self, view)
        self._render_feedback_fragments(view)
        self._render_feedback_reports(view)
        try:
            _rt.sync_personal_notes(self)
        except Exception:
            view["status"].text = "个人注释已保存，反馈回执待同步。"
        try:
            _rt.sync_compensation(self)
        except Exception:
            view["status"].text = "内容修订已保存，反馈回执待同步。"
        self.screen("feedback_analysis", "AI 检查反馈", *handles.children,
                    **native_form_args("feedback_analysis", handles.children))

    def _feedback_analysis_exposure(self, record, bindings):
        """Opening a report is explicit help, never a new answer or score."""
        from .feedback_exposure import expose

        expose(self, record, bindings)

    def _feedback_report_exposure(self, request):
        from .feedback_batch import members

        records = [(self.feedback_store().get(m["feedback"]["id"]), m) for m in members(request)]
        if any(r is None or r["context_sha256"] != m["feedback"]["context_sha256"] for r, m in records):
            raise ValueError("原反馈上下文已不可用，报告仍隐藏。")
        # Per-member original bindings are required even when a shared field
        # has a different representative ID in the grouped model request.
        for record, member in records:
            self._feedback_analysis_exposure(record, member["bindings"])

    def reveal_feedback_fragments(self, view):
        if self.page != "feedback_analysis" or _rt.analysis_view(self) is not view:
            return
        try:
            self._feedback_analysis_exposure(view["record"], view["pool"])
        except ValueError as exc:
            view["status"].text = str(exc)
            return
        except Exception:
            view["status"].text = "片段显示记录暂未保存，内容仍隐藏。"
            return
        view["opened"] = True
        self._render_feedback_fragments(view)

    def _render_feedback_fragments(self, view):
        items = _display.build_fragment_items(view["pool"], view["selected"], opened=bool(view["opened"]))

        def toggle(key, selected):
            if self.page != "feedback_analysis" or _rt.analysis_view(self) is not view:
                return
            if selected:
                view["selected"].add(key)
            else:
                view["selected"].discard(key)

        _pages.render_analysis_fragments(view["items"], items, on_toggle=toggle)

    def _render_feedback_reports(self, view):
        analysis = self.feedback_analysis()
        jobs = analysis.reports(view["record"]["id"])
        current_flags = [analysis.feedbacks_current(job["request"]) for job in jobs]
        rows = _display.build_analysis_job_rows(jobs, current_flags=current_flags)

        def mount_panels(saved, box, kit):
            from .feedback_impact_ui import render_impact
            from .feedback_review_ui import render_review
            from .feedback_sources_ui import render_sources

            render_sources(self, kit, saved, box)
            render_review(self, kit, saved, box)
            render_impact(self, kit, "analysis", saved, box)

        def open_report(report, box):
            if self.page != "feedback_analysis" or _rt.analysis_view(self) is not view:
                return
            try:
                self._feedback_report_exposure(report.job["request"])
            except ValueError as exc:
                view["status"].text = str(exc)
                return
            except Exception:
                view["status"].text = "显示记录暂未保存，报告仍隐藏。"
                return
            _pages.populate_opened_report(box, report, on_mount_panels=mount_panels)

        _pages.render_analysis_reports(view["reports"], rows, on_open_report=open_report)

    def run_feedback_analysis(self, view):
        if self.page != "feedback_analysis" or _rt.analysis_view(self) is not view or view.get("busy"):
            return
        if not self.ai_connection_status().get("ready"):
            view["status"].text = "请先配置 AI 服务。"
            return
        try:
            service = self.feedback_analysis()
            job = service.create_report(view["record"]["id"], sorted(view["selected"]))
            if job["status"] != "prepared":
                self._render_feedback_reports(view)
                return
            provider = self.tutor_client()
            config = getattr(provider, "config", {})
            consent = digest(
                [
                    "feedback_text_and_selected_content_v1",
                    config.get("protocol", ""),
                    config.get("base_url", ""),
                    provider.model,
                    job["id"] if "group_members" in job["request"] else "single",
                ]
            )
        except Exception as exc:
            view["status"].text = str(exc) if isinstance(exc, ValueError) else "暂时无法准备核查，请检查 AI 服务设置。"
            return
        view["busy"] = True

        async def run():
            from .diagnostic_events import record_error
            from .request_outcome import finish_request

            failure = ""
            try:
                if consent not in _rt.analysis_consents(self):
                    from .feedback_batch import members

                    confirmed = await self.main_window.dialog(
                        _pages.build_confirm_dialog(
                            "发送给当前 AI 服务？",
                            _display.analysis_consent_body(
                                len(members(job["request"])),
                                base_url=config.get("base_url", ""),
                                model_name=provider.model,
                            ),
                        )
                    )
                    if not confirmed:
                        return
                    if self.page != "feedback_analysis" or _rt.analysis_view(self) is not view:
                        return
                    _rt.add_analysis_consent(self, consent)
                token = service.begin(job["id"], provider.model)
                view["status"].text = "正在检查；可以返回继续学习。"
                result = await finish_request("feedback_analysis", generate, provider, job, token, service.finish)
                if not result or result["status"] != "completed":
                    failure = "核查未完成，请重新打开已保存报告检查；不会自动重发。"
            except Exception as exc:
                record_error("feedback_analysis", "save", exc)
                failure = "核查准备或保存未完成，请重新打开报告检查；不会自动重发。"
            finally:
                view["busy"] = False
                current = _rt.analysis_view(self)
                if self.page == "feedback_analysis" and current and current["record"]["id"] == view["record"]["id"]:
                    try:
                        self._render_feedback_reports(current)
                    except Exception as exc:
                        record_error("feedback_analysis", "refresh", exc)
                        failure = failure or "报告显示未完成，请重新打开已保存报告。"
                    current["status"].text = failure
                    request_refresh(self)

        self.loop.create_task(run())
