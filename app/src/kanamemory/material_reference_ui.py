"""Secondary reference workspace; sources stay out of learning screens."""
from uuid import uuid4

from .native_widget_controls import form_args as native_form_args
from . import material_runtime as _mat_rt
from .materials.display import (
    build_claim_citations,
    build_reference_claim_draft_payload,
    build_reference_claim_form_model,
    build_reference_source_draft_payload,
    build_reference_source_form_model,
    build_references_page_model,
    build_senses_page_model,
)
from .materials.model import (
    REFERENCE_BUSY_STATUS,
    REFERENCE_COMMIT_BUSY_STATUS,
    REFERENCE_LABELS as LABELS,
    REFERENCE_PAGES,
    REFERENCE_STATES as STATES,
)
from .materials.service import classify_reference_commit_lock
from .materials.ui.pages import (
    build_reference_claim_page,
    build_reference_source_page,
    build_references_page,
    build_senses_page,
)
from .navigation import page_view


class MaterialReferenceUIMixin:
    def save_material_reference_draft(self):
        """Forced flush of AI-area page drafts; app.py calls it before navigation.

        Writes the current reference form (as before) and any debounced tutor
        answer/chat or reference draft. False when a write hit a lock timeout.
        """
        results = []
        tutor = getattr(self, "flush_tutor_drafts", None)
        if callable(tutor):
            results.append(tutor())
        results.append(MaterialReferenceUIMixin.flush_material_reference_draft(self))
        save = _mat_rt.reference_save(self)
        if getattr(self, "page", "") in REFERENCE_PAGES and callable(save):
            results.append(save())
        return False if any(result is False for result in results) else None

    def flush_material_reference_draft(self):
        """Synchronously persist a pending (debounced) reference form draft."""
        draft = _mat_rt.peek_reference_draft(self)
        pending = draft.flush_now() if draft is not None else None
        if pending is None:
            return None
        return MaterialReferenceUIMixin._persist_material_reference(self, *pending)

    def _type_material_reference(self, key, value):
        """on_change: keep typing in memory, write at most 0.25 s later."""
        draft = _mat_rt.ensure_reference_draft_debouncer(
            self,
            lambda: MaterialReferenceUIMixin.flush_material_reference_draft(self),
        )
        if draft is None:
            return MaterialReferenceUIMixin._persist_material_reference(self, key, value)
        draft.accept(key, value)

    def _save_material_reference_now(self, key, value):
        """Explicit save (button, Back, navigation): drop the superseded pending copy."""
        draft = _mat_rt.peek_reference_draft(self)
        if draft is not None and draft.pending is not None:
            if draft.pending[0] == key:
                draft.flush_now()
            else:
                MaterialReferenceUIMixin.flush_material_reference_draft(self)
        return MaterialReferenceUIMixin._persist_material_reference(self, key, value)

    def _persist_material_reference(self, key, value):
        owner, owner_key, note, saved_text = _mat_rt.reference_feedback(self) or (None,) * 4
        visible = (
            getattr(self, "page", "") in REFERENCE_PAGES
            and owner is not None
            and owner_key == key
            and _mat_rt.reference_owner(self) is owner
        )

        def busy():
            if visible:
                note.text = REFERENCE_BUSY_STATUS

        ok = _mat_rt.service(self).persist_reference_draft(
            key,
            value,
            debouncer=_mat_rt.peek_reference_draft(self),
            on_busy=busy,
        )
        if not ok:
            return False
        if visible and (saved_text or note.text == REFERENCE_BUSY_STATUS):
            note.text = saved_text or ""
        return True

    def _material_reference_locked(self, exc, note):
        """A commit hit a lock timeout: nothing was recorded; the press can be retried."""
        if not classify_reference_commit_lock(exc):
            return False
        note.text = REFERENCE_COMMIT_BUSY_STATUS
        return True

    @page_view(detail=True, refresh=True)
    def show_material_senses(self, identity):
        svc = _mat_rt.service(self)
        try:
            rows = svc.sense_options(identity)
        except ValueError as exc:
            self.alert(str(exc))
            return
        owner = _mat_rt.begin_senses_page(self)
        model = build_senses_page_model(rows)

        def choose(row_index, source_id):
            if self.page != "material_senses" or _mat_rt.sense_owner(self) is not owner:
                return
            try:
                svc.choose_sense(rows[row_index], source_id)
            except ValueError as exc:
                status.text = str(exc)
                return
            self.show_material_task(identity)

        widgets, status = build_senses_page(
            model,
            on_choose=choose,
            on_cancel=lambda: self.show_material_task(identity),
        )
        self.screen("material_senses", "选择对应词义", *widgets,
                    **native_form_args("material_senses", widgets))

    @page_view(detail=True, refresh=True)
    def show_material_references(self, identity, *, offset=0):
        job = self.material_workflow().get(identity)
        if not job or not job.get("proposal_id"):
            self.alert("材料暂不可用。")
            return
        overview = _mat_rt.service(self).references_overview(identity, job["proposal_id"])
        model = build_references_page_model(
            overview.proposal,
            overview.latest,
            overview.sources,
            overview.claim_rows,
            has_sense_options=overview.has_sense_options,
            offset=offset,
        )
        widgets = build_references_page(
            model,
            on_senses=lambda: self.show_material_senses(identity),
            on_add_source=lambda: self.show_material_reference_source(identity),
            on_open_claim=lambda cid: self.show_material_reference_claim(identity, cid),
            on_page=lambda off: self.show_material_references(identity, offset=off),
            on_back=lambda: self.show_material_task(identity),
        )
        self.screen("material_references", "参考核据", *widgets,
                    **native_form_args("material_references", widgets))

    @page_view(detail=True, refresh=True)
    def show_material_reference_source(self, identity):
        job = self.material_workflow().get(identity)
        if not job or not job.get("proposal_id"):
            self.alert("材料暂不可用。")
            return
        key, old = _mat_rt.service(self).load_reference_source_draft(job["proposal_id"])
        form_model = build_reference_source_form_model(old)

        def active():
            return self.page == "material_reference_source" and _mat_rt.reference_owner(self) is owner

        def form():
            return build_reference_source_draft_payload(
                controls.label.value or "",
                controls.locator.value or "",
                controls.body.value or "",
            )

        def save_draft(widget=None):
            if not active():
                return
            return MaterialReferenceUIMixin._save_material_reference_now(self, key, form())

        def typed(widget=None):
            if not active():
                return
            MaterialReferenceUIMixin._type_material_reference(self, key, form())

        def save():
            if not active():
                return
            # A pending debounced copy must not rewrite the draft after it is cleared.
            MaterialReferenceUIMixin.flush_material_reference_draft(self)
            try:
                _mat_rt.service(self).commit_reference_source(
                    job["proposal_id"],
                    key,
                    label=controls.label.value or "",
                    locator=controls.locator.value or "",
                    text=controls.body.value or "",
                )
            except ValueError as exc:
                controls.note.text = str(exc)
                return
            except Exception as exc:
                if MaterialReferenceUIMixin._material_reference_locked(self, exc, controls.note):
                    return
                raise
            _mat_rt.clear_reference_save(self)
            self.show_material_references(identity)

        def go_back_to_references():
            if save_draft() is not False:
                self.show_material_references(identity)

        widgets, controls = build_reference_source_page(
            form_model,
            on_change=typed,
            on_save=save,
            on_save_draft=save_draft,
            on_back=go_back_to_references,
        )
        owner = _mat_rt.begin_reference_form(
            self,
            key=key,
            note=controls.note,
            saved_text="草稿已保存。",
            save_draft=save_draft,
        )
        self.screen("material_reference_source", "添加参考", *widgets,
                    **native_form_args("material_reference_source", widgets))

    @page_view(detail=True, refresh=True)
    def show_material_reference_claim(self, identity, claim_id):
        job = self.material_workflow().get(identity)
        if not job or not job.get("proposal_id"):
            self.alert("材料暂不可用。")
            return
        report = self.material_verification().get(identity)
        loaded = _mat_rt.service(self).load_reference_claim_form(
            job["proposal_id"],
            claim_id,
            report=report,
        )
        form_model = build_reference_claim_form_model(
            expected=loaded.expected,
            claim=loaded.claim,
            sources=loaded.sources,
            old=loaded.old,
            draft=loaded.draft,
            check_items=loaded.check_items,
            model_note=loaded.model_note,
        )
        labels = list(form_model.source_labels)
        request_id = uuid4().hex

        def active():
            return self.page == "material_reference_claim" and _mat_rt.reference_owner(self) is owner

        def form():
            index = labels.index(controls.source.value) - 1
            return build_reference_claim_draft_payload(
                expected=loaded.expected,
                sources=loaded.sources,
                source_index=index,
                excerpt=controls.excerpt.value or "",
                state_label=controls.state.value,
                reason=controls.reason.value or "",
                comparison=controls.comparison.value or "",
                check_values={k: c.value or "" for k, c in controls.notes.items()},
            )

        def save_draft(widget=None):
            if not active():
                return
            return MaterialReferenceUIMixin._save_material_reference_now(self, loaded.draft_key, form())

        def typed(widget=None):
            if not active():
                return
            MaterialReferenceUIMixin._type_material_reference(self, loaded.draft_key, form())

        def save():
            if not active():
                return
            # A pending debounced copy must not rewrite the draft after it is cleared.
            MaterialReferenceUIMixin.flush_material_reference_draft(self)
            index = labels.index(controls.source.value) - 1
            citations = build_claim_citations(loaded.sources, index, controls.excerpt.value or "")
            svc = _mat_rt.service(self)
            try:
                svc.record_reference_claim(
                    loaded.expected,
                    citations=citations,
                    status=STATES[controls.state.value],
                    reason=controls.reason.value or "",
                    check_notes={k: c.value or "" for k, c in controls.notes.items()},
                    model_comparison=controls.comparison.value or "",
                    request_id=request_id,
                )
            except ValueError as exc:
                controls.note.text = str(exc)
                return
            except Exception as exc:
                if MaterialReferenceUIMixin._material_reference_locked(self, exc, controls.note):
                    return
                raise
            try:
                svc.clear_reference_draft(loaded.draft_key)
            except Exception as exc:
                if MaterialReferenceUIMixin._material_reference_locked(self, exc, controls.note):
                    return
                raise
            _mat_rt.clear_reference_save(self)
            self.show_material_references(identity)

        def go_back_to_references():
            if save_draft() is not False:
                self.show_material_references(identity)

        widgets, controls = build_reference_claim_page(
            form_model,
            on_change=typed,
            on_save=save,
            on_back=go_back_to_references,
        )
        owner = _mat_rt.begin_reference_form(
            self,
            key=loaded.draft_key,
            note=controls.note,
            saved_text=None,
            save_draft=save_draft,
        )
        self.screen("material_reference_claim", "逐项核对", *widgets,
                    **native_form_args("material_reference_claim", widgets))
