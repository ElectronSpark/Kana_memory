"""Explicit handoff from the device share inbox to independent editable drafts."""
from .native_widget_controls import form_args as native_form_args
from . import material_runtime as _mat_rt
from .materials.display import build_share_inbox_model, pending_share_count
from .materials.ui.pages import build_share_inbox_page, build_share_notice_button
from .navigation import page_view


class MaterialShareUIMixin:
    def shared_material_rows(self, *, sync=True):
        return _mat_rt.sync_shared_material_rows(self, sync=sync)

    def refresh_shared_material_notice(self):
        showing = getattr(self, "_study_home", None)
        slot = getattr(showing, "material_slot", None)
        if slot is None:
            return
        rows = self.shared_material_rows()
        count = pending_share_count(rows)
        if showing is not None and getattr(showing, "native_model", None) is not None:
            from .native_ui import request_refresh

            showing.shared_count = count
            if getattr(self, "page", None) == "home":
                request_refresh(self)
        slot.clear()
        if count:
            slot.add(build_share_notice_button(count, self.show_material_share_inbox))

    def activity_visibility(self, visible, at=None):
        self.diagnostic_visibility(visible, at)
        if visible and self.page == "home":
            self.refresh_shared_material_notice()

    @page_view()
    def show_material_share_inbox(self, widget=None, *, offset=0, **kwargs):
        rows = self.shared_material_rows()
        model = build_share_inbox_model(
            rows,
            offset=offset,
            sync_error=_mat_rt.share_sync_error(self),
        )
        widgets = build_share_inbox_page(
            model,
            on_open=lambda sid: self.show_ai_form("analyze", input_id=sid),
            on_discard=self.discard_material_share,
            on_page=lambda off: self.show_material_share_inbox(offset=off),
            on_refresh=self.show_material_share_inbox,
            on_back=self.show_ai_center,
        )
        self.screen("material_share_inbox", "分享文本", *widgets,
                    **native_form_args("material_share_inbox", widgets))

    def discard_material_share(self, identity):
        if self.page != "material_share_inbox":
            return
        _mat_rt.service(self).discard_shared_material(identity)
        self.show_material_share_inbox()
