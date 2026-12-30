"""Request-scoped original selection through the app's existing file picker."""
import asyncio

from .. import material_runtime as rt, ui_components as u
from .candidate_provider import SelectedFileMismatch

_OPEN_FAILED = "暂不能打开原来源，请重试。"


class OriginalSourceHandoff:
    def __init__(self, manager, request):
        self.manager, self.request = manager, request
        self.widget = u.col()
        self._attempt = self._selection = self._worker = self._picker = None
        self._closed = False
        self._render()

    def _live(self):
        return (not self._closed and self.manager.pending_request() is self.request
                and not self._closed)

    def stop(self):
        self._closed = True
        self._attempt = self._selection = self._picker = None
        worker, self._worker = self._worker, None
        if (worker is not None and not worker.done()
                and worker is not asyncio.current_task(loop=worker.get_loop())):
            worker.cancel()
        self.widget.clear()

    def _render(self, notice=""):
        self.widget.clear()
        if not self._live():
            return
        if notice:
            self.widget.add(u.label(notice, size=14))
        self.widget.add(self._pick_button("选择原来源"))
        selection = self._selection
        if selection is not None:
            self.widget.add(u.button("确认恢复原稿", lambda w: self._confirm(selection), primary=True))

    def _pick_button(self, label, **style):
        token = self._picker = object()

        async def choose(widget, **kwargs):
            if self._picker is token:
                await self._choose(token)
        return u.button(label, choose, **style)

    async def _choose(self, token):
        if not self._live() or self._worker is not None:
            return
        app = self.manager.host._app
        runtime = rt.runtime(app)
        if runtime.file_busy or self._picker is not token:
            return
        attempt = self.manager.begin_original_selection(self.request)
        if attempt is None or self._picker is not token or not self._live():
            return
        self._picker = None
        resolve, picked = attempt
        self._attempt, self._selection = attempt, None
        self._worker = asyncio.current_task()
        runtime.file_busy = True
        try:
            # Starting again retires the previous selection, even on cancellation.
            self.manager.recovery.notice.text = "请选择原学习包。"
            self.widget.clear()
            data = await app.platform.import_material_pack()
            if not self._live() or self._attempt is not attempt or rt.runtime(app) is not runtime:
                return
            if data is None:
                picked()
                self._render()
                return
            notice = _OPEN_FAILED
            try:
                rows = resolve(data)
            except SelectedFileMismatch:
                rows = ()
                notice = "所选文件与当前来源不符，请重新选择。"
            if not self._live() or self._attempt is not attempt:
                return
            if not rows:
                picked()
                self._render(notice)
                return
            # Display neutral positions only. No draft, package title, text,
            # prechecked selection or derived-all fallback before confirmation.
            self.manager.recovery.notice.text = "请选择原稿对应的全部片段。"
            controls = [(entry, u.switch(f"片段 {index}", value=False)) for index, entry in rows]
            self.widget.add(*(control for _, control in controls))
            self.widget.add(u.button("使用所选片段", lambda w: self._selected(attempt, picked, data, controls)))
            self.widget.add(self._pick_button("重新选包", compact=True))
        except asyncio.CancelledError:
            if self._live() and self._attempt is attempt:
                picked()
                self._render()
            raise
        except Exception:
            if self._live() and self._attempt is attempt:
                picked()
                self._render(_OPEN_FAILED)
        finally:
            runtime.file_busy = False
            self._worker = None

    def _selected(self, attempt, picked, data, controls):
        if self._attempt is not attempt or not self._live():
            return
        ids = tuple(entry for entry, control in controls if control.value is True)
        if not ids or ids != self.request.binding.entry_ids:
            self.manager.recovery.notice.text = "请选择原稿对应的全部片段。"
            return
        self._picker = None
        self._attempt = None
        self._selection = picked(data, ids)
        if not self._live():
            return
        self.manager.recovery.notice.text = ("已核对原来源。" if self._selection is not None
                                             else "原来源已变化，请重新选择。")
        self._render()

    def _confirm(self, selection):
        if selection is not self._selection or not self._live():
            return
        self._selection = self._picker = None
        self.widget.clear()
        accepted = self.manager.confirm_original(self.request, selection)
        if not accepted and self._live():
            self._render("原来源已失效，请重新选择。")
