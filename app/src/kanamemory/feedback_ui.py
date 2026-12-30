"""Local feedback editing and batch management, separate from learning state."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime

from .native_ui import request_refresh
from .native_widget_controls import form_args as native_form_args
from . import feedback_runtime as _rt
from .feedback import display as _display
from .feedback.model import (
    CATEGORIES,
    EXPORT_DIAGNOSTIC_STAGES,
    EXPORT_FORMATS,
    FILTERS,
    PAGE_SIZE,
    STATUSES,
)
from .feedback.ui import pages as _pages
from .feedback_analysis_ui import FeedbackAnalysisUIMixin
from .navigation import page_view

__all__ = [
    "CATEGORIES",
    "EXPORT_DIAGNOSTIC_STAGES",
    "EXPORT_FORMATS",
    "FILTERS",
    "FeedbackUIMixin",
    "PAGE_SIZE",
    "STATUSES",
    "feedback_preview",
    "local_feedback_time",
]

_caption = _display.caption
local_feedback_time = _display.local_feedback_time
_page_title = _display.page_title
_visible_tree = _display.visible_tree
feedback_preview = _display.feedback_preview


class FeedbackUIMixin(FeedbackAnalysisUIMixin):
    def _feedback_context_panel(self, context, has_screenshot=False):
        return _pages.build_context_panel(_display.preview_json_text(context), has_screenshot=bool(has_screenshot))

    def render_feedback_editor(self, context, screenshot=None):
        from .native_study_pages import StudyPage, caption, native_args, node, section
        from .native_widget_controls import set_value
        from .native_ui import request_refresh
        from functools import partial

        context = deepcopy(context)
        model = _display.build_editor_model(context, has_screenshot=bool(screenshot))
        handles = _pages.build_editor_page(
            model,
            on_save=self.save_page_feedback,
            on_save_analyze=lambda _w: self.save_page_feedback(analyze=True),
            on_cancel=self.request_report_back,
        )
        state = {
            "context": context,
            "screenshot": screenshot,
            "saved_id": None,
            "initial_note": "",
            "initial_category": "other",
            "confirming": False,
            "note": handles.note,
            "category": handles.category,
            "message": handles.message,
        }
        _rt.bind_editor(self, state)
        expanded = False
        stack = getattr(self, "_feedback_return_stack", ())
        backdrop = stack[-1].get("native_backdrop") if stack else None

        def toggle_context():
            nonlocal expanded
            expanded = not expanded
            request_refresh(self)

        def native():
            p = StudyPage()
            p.actions["feedback.cancel"] = self.request_report_back
            body = [
                p.button("feedback.capture", "收起捕获信息" if expanded else "查看捕获信息",
                         toggle_context, style="quiet"),
            ]
            if expanded:
                body.append(section(model.page_title, caption(model.preview_json, "body")))
            body.append(p.field("feedback.note", str(handles.note.value or ""), partial(set_value, handles.note),
                                hint="哪里有问题，或者哪里没看懂？", multiline=True))
            if model.incomplete_warning:
                body.append(caption("页面信息未能完整捕获。"))
            body.append(node("grid", columns=2, children=[
                p.button("feedback.category." + code, label, partial(set_value, handles.category, label),
                         selected=handles.category.value == label)
                for label, code in CATEGORIES.items()]))
            if handles.message.text:
                body.append(caption(handles.message.text))
            page = p.page(body, dock=[
                p.button("feedback.save", "保存并返回", self.save_page_feedback, style="primary"),
                p.button("feedback.analyze", "保存并让 AI 检查", partial(self.save_page_feedback, analyze=True)),
            ])
            page.backdrop = backdrop
            page.backdrop_close = "feedback.cancel" if backdrop is not None else ""
            return page

        self.screen("report_editor", "记录反馈", *handles.children, **native_args(native))

    def save_page_feedback(self, widget=None, *, analyze=False, **kwargs):
        if self.page != "report_editor":
            return
        state = _rt.editor(self)
        if state["saved_id"] is not None:
            if analyze:
                self.show_feedback_analysis(state["saved_id"])
            else:
                self.return_from_feedback()
            return
        note = str(state["note"].value or "").strip()
        if not note:
            state["message"].text = "请先写下问题或不清楚的地方。"
            return
        try:
            record = self.feedback_store().create(
                note,
                state["context"],
                category=CATEGORIES[state["category"].value],
                screenshot=state["screenshot"],
            )
        except Exception as exc:
            state["message"].text = "未能保存，内容仍保留：" + str(exc)
            return
        state["saved_id"] = record["id"]
        if analyze:
            self.show_feedback_analysis(record["id"])
        else:
            self.return_from_feedback()

    def _feedback_dirty(self, state, *, detail=False):
        dirty = (
            str(state["note"].value or "") != state["initial_note"]
            or CATEGORIES.get(state["category"].value) != state["initial_category"]
        )
        return dirty or bool(detail and STATUSES.get(state["status"].value) != state["initial_status"])

    def _return_feedback_list(self):
        restore = getattr(self, "return_from_feedback_detail", None)
        if restore is not None:
            restore()
        else:
            self._render_feedback_manager(**(_rt.manager_state(self) or {}))

    def request_report_back(self, widget=None, **kwargs):
        if self.page not in {"report_editor", "report_detail"}:
            return False
        detail = self.page == "report_detail"
        state = _rt.detail(self) if detail else _rt.editor(self)
        leave = self._return_feedback_list if detail else self.return_from_feedback
        if state.get("saved_id") or not self._feedback_dirty(state, detail=detail):
            leave()
            return True
        if state.get("confirming"):
            return True
        state["confirming"] = True
        token = self._page_token

        def current_editor():
            active_state = _rt.detail(self) if detail else _rt.editor(self)
            return (
                active_state is state
                and self.page == ("report_detail" if detail else "report_editor")
                and self._page_token == token
            )

        async def confirm():
            try:
                if not current_editor():
                    return
                accepted = await self.main_window.dialog(
                    _pages.build_confirm_dialog("放弃未保存的修改？", "尚未保存的反馈文字和分类修改将不会保留。")
                )
                if accepted and current_editor():
                    leave()
            except Exception as exc:
                state["message"].text = "暂时无法确认退出，未保存的内容仍保留：" + str(exc)
            finally:
                state["confirming"] = False
                from .native_ui import request_refresh
                if current_editor():
                    request_refresh(self)

        self.loop.create_task(confirm())
        return True

    @page_view()
    def show_feedback_manager(self, widget=None, *, status="open", query="", offset=0):
        self._render_feedback_manager(status=status, query=query, offset=offset)

    def _render_feedback_manager(self, *, status="open", query="", offset=0):
        try:
            service = self.feedback_store()
            total = service.count_records(status=status, query=query)
            offset = max(0, min(offset, ((total - 1) // PAGE_SIZE) * PAGE_SIZE)) if total else 0
            records = service.list_records(status=status, query=query, limit=PAGE_SIZE, offset=offset)
        except Exception as exc:
            self.alert("未能读取反馈记录，当前页面已保留：" + str(exc))
            return
        selected = _rt.selected_ids(self)
        state = {"status": status, "query": query, "offset": offset}
        latest_batch_id = None
        try:
            from .feedback_batch import FeedbackBatchStore

            batch = FeedbackBatchStore(self.feedback_analysis()).latest()
            if batch:
                latest_batch_id = batch["id"]
        except (AttributeError, ValueError):
            pass

        model = _display.build_manager_model(
            records,
            total=total,
            status=status,
            query=query,
            offset=offset,
            selected=selected,
            export_defaults=_rt.export_defaults(self),
            latest_batch_id=latest_batch_id,
        )

        def apply_filter(status_caption, search_query):
            if self.page == "report_list" and _rt.manager_state(self) is state:
                self._render_feedback_manager(status=FILTERS[status_caption], query=search_query)

        def on_export_changed(controls):
            if _rt.export_controls(self) is controls:
                _rt.set_export_defaults(self, self._feedback_export_settings())

        handles = _pages.build_manager_page(
            model,
            on_apply_filter=apply_filter,
            on_select_page=self.select_feedback_page,
            on_clear_selection=self.clear_feedback_selection,
            on_export_selected=lambda _w: self.export_feedback_records(selected=True),
            on_export_filtered=lambda _w: self.export_feedback_records(filtered=True),
            on_export_all=lambda _w: self.export_feedback_records(selected=False),
            on_open_batch=lambda _w: self.show_feedback_batch(),
            on_resume_batch=lambda bid: self.show_feedback_batch(identity=bid),
            on_bulk_status=self.change_feedback_batch,
            on_bulk_delete=self.delete_feedback_batch,
            on_export_options_changed=on_export_changed,
            on_toggle_record=self.select_feedback,
            on_view_record=self.show_feedback_detail,
            on_record_action=lambda key, action: self.change_feedback_record(key, action, state),
            on_page_move=lambda new_offset: self._render_feedback_manager(status=status, query=query, offset=new_offset),
        )
        _rt.bind_manager(
            self,
            state=state,
            selected=selected,
            manager_controls=handles.manager_controls,
            selection_label=handles.selection_label,
            bulk_buttons=handles.bulk_buttons,
            page_switches=handles.page_switches,
            export_controls=handles.export_controls,
            export_status=handles.export_status,
            export_actions=handles.export_actions,
        )
        self._refresh_feedback_selection()
        self.screen("report_list", "反馈记录", *handles.children,
                    **native_form_args("report_list", handles.children))

    def _refresh_feedback_selection(self):
        selected = _rt.selected_ids(self)
        switches = _rt.page_switches(self)
        hidden = len(selected - {identity for identity, _ in switches})
        label = _rt.selection_label(self)
        if label is not None:
            label.text = _display.selection_summary_text(len(selected), hidden)
        for button in _rt.bulk_buttons(self):
            button.enabled = bool(selected)

    def select_feedback(self, identity, selected):
        chosen = _rt.selected_ids(self)
        if selected:
            chosen.add(identity)
        else:
            chosen.discard(identity)
        self._refresh_feedback_selection()

    def select_feedback_page(self, widget=None, **kwargs):
        chosen = _rt.selected_ids(self)
        for identity, control in _rt.page_switches(self):
            chosen.add(identity)
            control.value = True
        self._refresh_feedback_selection()

    def clear_feedback_selection(self, widget=None, **kwargs):
        _rt.selected_ids(self).clear()
        for _, control in _rt.page_switches(self):
            control.value = False
        self._refresh_feedback_selection()

    def change_feedback_batch(self, status):
        if self.page != "report_list":
            return
        identities = sorted(_rt.selected_ids(self))
        if not identities:
            return
        try:
            self.feedback_store().update_many(identities, status=status)
        except Exception as exc:
            self.alert("未能更新反馈：" + str(exc))
            return
        self.clear_feedback_selection()
        self._render_feedback_manager(**(_rt.manager_state(self) or {}))

    def change_feedback_record(self, identity, action, state, *, detail=False):
        """Direct single-record actions never reuse the bulk selection."""
        if action not in {"archived", "open", "delete"}:
            raise ValueError("Unknown feedback action")
        page = "report_detail" if detail else "report_list"
        token = self._page_token

        def current():
            active_state = _rt.detail(self) if detail else _rt.manager_state(self)
            return (
                self.page == page
                and self._page_token == token
                and active_state is state
                and (not detail or state["id"] == identity)
            )

        if not current() or _rt.delete_pending(self):
            return

        def commit():
            if action == "delete":
                self.feedback_store().delete_many([identity])
            elif detail:
                self.feedback_store().update(
                    identity,
                    status=action,
                    note=str(state["note"].value or "").strip(),
                    category=CATEGORIES[state["category"].value],
                )
            else:
                self.feedback_store().update_many([identity], status=action)
            _rt.peek_selected_ids(self).discard(identity)

        def refresh():
            if detail:
                self._return_feedback_list()
            else:
                self._render_feedback_manager(**state)

        if action != "delete":
            committed = False
            try:
                commit()
                committed = True
                refresh()
            except Exception as exc:
                self.alert(("反馈已更新，请重新打开列表：" if committed else "未能更新反馈，修改仍保留：") + str(exc))
            return
        _rt.set_delete_pending(self, True)

        async def confirm():
            committed = False
            try:
                if not current():
                    return
                body = "将删除此反馈及其页面快照，无法撤销。" + (
                    "未保存的修改也会丢弃。" if detail and self._feedback_dirty(state, detail=True) else ""
                )
                accepted = await self.main_window.dialog(_pages.build_confirm_dialog("删除这条反馈？", body))
                if not accepted or not current():
                    return
                commit()
                committed = True
                refresh()
            except Exception as exc:
                self.alert(("反馈已删除，请重新打开列表：" if committed else "未能删除反馈：") + str(exc))
            finally:
                _rt.set_delete_pending(self, False)

        self.loop.create_task(confirm())

    def delete_feedback_batch(self, widget=None, **kwargs):
        if self.page != "report_list":
            return
        selected = _rt.selected_ids(self)
        identities = sorted(selected)
        if not identities or _rt.delete_pending(self):
            return
        _rt.set_delete_pending(self, True)
        state, token = _rt.manager_state(self), self._page_token

        def current_selection():
            return (
                self.page == "report_list"
                and self._page_token == token
                and _rt.manager_state(self) is state
                and _rt.peek_selected_ids(self) is selected
                and sorted(selected) == identities
            )

        async def confirm():
            deleted = False
            try:
                if not current_selection():
                    return
                accepted = await self.main_window.dialog(
                    _pages.build_confirm_dialog(
                        "删除这些反馈？",
                        f"将删除所选 {len(identities)} 条反馈及其页面快照。此操作无法撤销。",
                    )
                )
                if not accepted or not current_selection():
                    return
                self.feedback_store().delete_many(identities)
                deleted = True
                self.clear_feedback_selection()
                self._render_feedback_manager(**(_rt.manager_state(self) or {}))
            except Exception as exc:
                from .diagnostic_events import record_error

                record_error("feedback_delete", "refresh" if deleted else "commit", exc)
                self.alert("反馈已删除，但列表未刷新。请重新打开反馈页。" if deleted else "未能删除反馈：" + str(exc))
            finally:
                _rt.set_delete_pending(self, False)

        self.loop.create_task(confirm())

    def _feedback_export_settings(self):
        controls = _rt.export_controls(self)
        if controls is None:
            return _rt.export_defaults(self)
        return {
            "format": EXPORT_FORMATS[controls["format"].value],
            "archive": bool(controls["archive"].value),
        }

    def _feedback_export_refresh(self, page, token, state, *, archived_ids):
        # A completed file picker must not replace a newly opened screen or edit.
        if self.page != page or self._page_token != token:
            return
        if page == "report_list" and _rt.manager_state(self) is state:
            draft = {key: control.value for key, control in _rt.manager_controls(self).items()}
            selected = _rt.peek_selected_ids(self)
            selected.difference_update(archived_ids)
            for identity, control in _rt.page_switches(self):
                control.value = identity in selected
            self._refresh_feedback_selection()
            self._render_feedback_manager(**state)
            controls = _rt.manager_controls(self)
            for key, value in draft.items():
                controls[key].value = value
        elif (
            page == "report_detail"
            and _rt.detail(self) is state
            and not self._feedback_dirty(state, detail=True)
        ):
            _rt.peek_selected_ids(self).difference_update(archived_ids)
            self._render_feedback_detail(state["id"])

    def export_feedback_records(self, widget=None, *, selected=False, identities=None, filtered=False, format=None):
        if _rt.export_pending(self):
            return
        if filtered:
            state = _rt.manager_state(self)
            try:
                identities = self.feedback_store().matching_ids(status=state["status"], query=state["query"])
            except Exception as exc:
                self.alert("未能读取筛选结果：" + str(exc))
                return
        identities = (
            list(identities)
            if identities is not None
            else sorted(_rt.selected_ids(self))
            if selected
            else None
        )
        if identities == []:
            self.alert("请先选择需要导出的反馈。")
            return
        options = self._feedback_export_settings()
        if format is not None:
            options["format"] = format
            controls = _rt.export_controls(self)
            if controls is not None:
                controls["format"].value = _caption(EXPORT_FORMATS, format, "ZIP 文件（含截图）")
        _rt.set_export_defaults(self, options)
        page, token = self.page, self._page_token
        state = _rt.manager_state(self) if page == "report_list" else _rt.detail(self)
        _rt.set_export_pending(self, True)
        from .feedback_export_worker import FeedbackExportCancelled
        from .feedback_store import FeedbackTextTooLarge

        job = _rt.create_export_job(self, identities, options["format"])
        _rt.set_export_job(self, job)
        export_state = {"stage": "preparing", "timings_ms": {}}
        _rt.set_export_state(self, export_state)
        status = _rt.export_status(self)
        actions = _rt.export_actions(self)
        if status is not None:
            status.text = "正在准备导出…"
        if actions is not None:
            _pages.add_cancel_prepare_button(actions, on_cancel=lambda _w: cancel_prepare())

        def current_page():
            return self.page == page and self._page_token == token

        def show_result(message):
            if current_page():
                if status is not None:
                    status.text = message
                self.alert(message)

        def cancel_prepare():
            if current_page() and _rt.export_job(self) is job and export_state["stage"] == "preparing":
                job.cancel()

        async def export():
            nonlocal token, status, actions
            try:
                result = await job.run()
                if not current_page() or _rt.export_job(self) is not job:
                    return
                prepared = result.prepared
                export_state.update(stage="delivery", timings_ms=result.timings_ms)
                if actions is not None:
                    actions.clear()
                if status is not None:
                    status.text = f"已准备 {prepared.record_count} 条，等待保存。"
                request_refresh(self)
                if not prepared.record_count:
                    self.alert("没有可导出的反馈。")
                    return
                if options["format"] == "text":
                    succeeded = await self.platform.copy_text(prepared.payload)
                    message = f"已复制 {prepared.record_count} 条反馈及完整文字上下文（不含截图）。"
                else:
                    succeeded = await self.platform.export_feedback(
                        prepared.payload,
                        f"KanaMemory-feedback-v1-{datetime.now():%Y%m%d-%H%M%S}.zip",
                    )
                    message = (
                        f"已导出 {prepared.record_count} 条反馈及完整上下文。"
                        f"{prepared.screenshot_count} 条附有截图，"
                        f"{prepared.record_count - prepared.screenshot_count} 条未附截图。"
                    )
                if not succeeded:
                    if current_page() and status is not None:
                        status.text = "未导出，反馈仍保留。"
                    return
                if options["archive"]:
                    try:
                        export_state["stage"] = "archiving"
                        outcome = await job.archive(prepared.receipt, result.content_stamp)
                        if outcome is None:
                            show_result(message + " 导出期间内容修订有变化，未自动归档。请核对最新内容。")
                            return
                    except Exception as exc:
                        show_result(message + " 自动归档未完成，原反馈仍保留。无需重复导出。原因：" + str(exc))
                        return
                    if outcome["archived"]:
                        message += f" 已归档 {outcome['archived']} 条。"
                    if outcome["changed"]:
                        message += f" {outcome['changed']} 条在导出期间被修改，保留原状态。"
                    if outcome["missing"]:
                        message += f" {outcome['missing']} 条已被删除。"
                    try:
                        own_refresh = current_page()
                        self._feedback_export_refresh(page, token, state, archived_ids=outcome["archived_ids"])
                        if own_refresh:
                            token = self._page_token
                            status = _rt.export_status(self)
                            actions = _rt.export_actions(self)
                    except Exception as exc:
                        from .diagnostic_events import record_error

                        record_error("feedback_export", "refresh", exc)
                        message += " 列表暂未刷新，可重新打开查看。"
                show_result(message)
            except FeedbackExportCancelled:
                if current_page() and status is not None:
                    status.text = "已取消准备，反馈仍保留。"
            except FeedbackTextTooLarge:
                if current_page():
                    message = "完整文字超过剪贴板容量。可改用 ZIP，保留全部内容。"
                    if status is not None:
                        status.text = message
                    if actions is not None:
                        _pages.add_fallback_zip_button(
                            actions,
                            on_zip=lambda _w: self.export_feedback_records(identities=identities, format="zip"),
                        )
                    else:
                        self.alert(message)
            except Exception as exc:
                stage = EXPORT_DIAGNOSTIC_STAGES.get(export_state["stage"])
                if stage is not None:
                    from .diagnostic_events import record_error

                    record_error("feedback_export", stage, exc)
                show_result("未能导出反馈：" + str(exc))
            finally:
                _rt.set_export_pending(self, False)
                export_state["stage"] = "idle"
                if current_page():
                    if status is not None and status.text.startswith("正在准备"):
                        status.text = "准备已结束。"
                    if actions is not None:
                        for control in list(actions.children):
                            if getattr(control, "text", "") == "取消准备":
                                actions.remove(control)
                    request_refresh(self)

        self.loop.create_task(export())

    @page_view(detail=True)
    def show_feedback_detail(self, identity):
        self._render_feedback_detail(identity)

    def _render_feedback_detail(self, identity):
        try:
            record = self.feedback_store().get(identity)
        except Exception as exc:
            self.alert("未能读取这条反馈，当前页面已保留：" + str(exc))
            return
        if record is None:
            self.alert("这条反馈已不存在。")
            return
        model = _display.build_detail_model(record, export_defaults=_rt.export_defaults(self))
        state: dict = {
            "id": identity,
            "record": record,
            "initial_note": record["note"],
            "initial_category": record["category"],
            "initial_status": record["status"],
            "confirming": False,
        }

        def on_export_changed(controls):
            if _rt.export_controls(self) is controls:
                _rt.set_export_defaults(self, self._feedback_export_settings())

        handles = _pages.build_detail_page(
            model,
            on_record_action=lambda action: self.change_feedback_record(identity, action, state, detail=True),
            on_save=self.save_feedback_changes,
            on_open_analysis=lambda _w: self.open_feedback_analysis_detail(),
            on_export_options_changed=on_export_changed,
            on_export_detail=self.export_feedback_detail,
            on_back=self.request_report_back,
        )
        state["note"] = handles.note
        state["category"] = handles.category
        state["status"] = handles.status
        state["message"] = handles.message
        _rt.bind_detail(
            self,
            state,
            export_controls=handles.export_controls,
            export_status=handles.export_status,
            export_actions=handles.export_actions,
        )
        self.screen("report_detail", "反馈详情", *handles.children,
                    **native_form_args("report_detail", handles.children))

    def export_feedback_detail(self, widget=None, **kwargs):
        if self.page != "report_detail":
            return
        state = _rt.detail(self)
        if self._feedback_dirty(state, detail=True):
            state["message"].text = "请先保存修改，再导出这条反馈。"
            return
        self.export_feedback_records(identities=[state["id"]])

    def save_feedback_changes(self, widget=None, **kwargs):
        if self.page != "report_detail":
            return
        state = _rt.detail(self)
        note = str(state["note"].value or "").strip()
        if not note:
            state["message"].text = "反馈内容不能为空。"
            return
        try:
            record = self.feedback_store().update(
                state["id"],
                note=note,
                category=CATEGORIES[state["category"].value],
                status=STATUSES[state["status"].value],
            )
        except Exception as exc:
            state["message"].text = "未能保存，修改仍保留：" + str(exc)
            return
        state.update(
            record=record,
            initial_note=record["note"],
            initial_category=record["category"],
            initial_status=record["status"],
        )
        state["note"].value = record["note"]
        state["message"].text = "修改已保存。"
