"""Opt-in host lifecycle binding, with no shared navigation or profile registry.

The host must call leave BEFORE navigation/store replacement, retain only the
scrubbed page, and call show instead of reviving a cached native snapshot.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import re
from threading import get_ident

from .. import ui_components as u
from ..material_runtime import service as host_service
from .checkpoint_store import PrivateCheckpointStore
from .private_panel import mount_private_material_panel
from .private_host_scope import PrivateHostScope


def _closed_page(page):
    return replace(page, key=("private_material_closed", None), name="material_reader",
        title="私用材料", content=u.col(), bindings={}, scroll=None, position=(0, 0),
        subtitle=None, explicit_subtitle=False, native_state=None)


def bind_private_material_host(app, *, profile_id, private_root, current_identity,
                               read_job, read_bytes, on_exit, enabled=False):
    """No callbacks, controls or file access unless enabled is exactly True.

    current_identity() returns the host's current (stable_profile_id, root).
    Neither the display name, app data path nor store object is a durable ID.
    """
    if enabled is not True:
        return None
    return PrivateMaterialHost(app, profile_id=profile_id, private_root=private_root,
        current_identity=current_identity, read_job=read_job, read_bytes=read_bytes, on_exit=on_exit)


class PrivateMaterialHost:
    def __init__(self, app, *, profile_id, private_root, current_identity, read_job, read_bytes, on_exit):
        self._app = app
        self._owner_scope = PrivateHostScope(app)
        self._store, self._learning = self._owner_scope.captured_stores()
        self._files = PrivateCheckpointStore(private_root, profile_id)
        self._identity = (profile_id, Path(private_root))
        self._current_identity = current_identity
        self._read_job, self._read_bytes, self._on_exit = read_job, read_bytes, on_exit
        self._thread = get_ident()
        self._panel, self._recovery_payload, self._token = None, None, None
        self._pending_serial = 0
        self._epoch, self._leaving, self._mounting = 0, False, False
        self._handoff_preparing = False
        self._retry_preview = None
        self._lease = None
        self._candidate_active = None
        self._candidate_required = False
        self._pending_candidate = None
        self._original_drafts = None
        self.widget = u.col()

    def _scope(self):
        if get_ident() != self._thread:
            return False
        try:
            identity, root = self._current_identity()
            return (identity == self._identity[0] and Path(root) == self._identity[1]
                    and self._owner_scope.is_current())
        except (ValueError, TypeError, OSError, AttributeError):
            return False

    def _active(self, epoch):
        # Per-visit capability, never look up a later candidate's permission.
        candidate = self._candidate_active
        def mounted():
            return (self._scope() and self._recovery_allowed() and epoch == self._epoch and self._token is not None
                    and self._app.page == "material_reader" and self._app._page_token == self._token
                    and self._candidate_active is candidate)
        if not mounted():
            return False
        try:
            return (candidate is None or candidate() is True) and mounted()
        except Exception:
            return False

    def _scrub(self):
        self._epoch += 1
        self._token = None
        self._retry_preview = None
        self._candidate_active = None
        if self._panel is not None:
            self._panel.widget.clear()
        self.widget.clear()

    def _keep(self, payload):
        if payload.get("persisted"):
            self._recovery_payload = None
            self._pending_candidate = None
            self._pending_serial += 1
        elif payload.get("checkpoint") is not None or payload.get("uncommitted_input"):
            self._recovery_payload = deepcopy(payload)
            # Keep the refusal marker without retaining a candidate, its
            # source bytes or a restored panel's closures after departure.
            self._pending_candidate = (object() if self._original_drafts is not None
                                       else self._candidate_active)
            self._pending_serial += 1

    def _recovery_allowed(self):
        return self._original_drafts is None or self._original_drafts.enabled

    def _finish_visit(self):
        """Keep the exact detached panel available for custody until scrub."""
        try:
            if self._original_drafts is not None:
                self._original_drafts.detached(self._panel)
        finally:
            self._scrub()
            self._panel = self._lease = None

    def _panel_exited(self, lease, payload, route):
        if lease is None or lease is not self._lease or self._leaving:
            return
        self._leaving = True
        try:
            self._keep(payload)
            self._finish_visit()
        finally:
            self._leaving = False
        if route and self._scope() and self._recovery_allowed():
            self._on_exit()

    @property
    def lease(self):
        """Capture this handle when installing callbacks, never look it up late."""
        return self._lease

    def leave(self, lease):
        """Always hide A's controls; return no A content, count or title to B.

        Save failures retain an A-bound memory copy. Without a successful file
        write it cannot survive a process kill; the host must not claim otherwise.
        """
        if get_ident() != self._thread:
            raise RuntimeError("材料生命周期必须在界面线程运行。")
        if lease is None or lease is not self._lease:
            return False
        if self._leaving:
            if self._original_drafts is None:
                self._scrub()
            return False
        self._leaving = True
        try:
            if self._panel is not None:
                self._keep(self._panel.suspend())
        finally:
            try:
                self._finish_visit()
            finally:
                self._leaving = False
        return self._recovery_payload is None and self._scope() and self._recovery_allowed()

    def recovery_copy(self):
        """Explicit same-owner recovery only; never expose A's copy in B."""
        return deepcopy(self._recovery_payload) if self._scope() and self._recovery_allowed() else None

    def discard_recovery(self, expected):
        """Explicit owner decision only; never overwrite the saved file."""
        if (not self._scope() or not self._recovery_allowed() or self._recovery_payload != expected
                or self._original_drafts is not None and (self._lease is not None or expected is None)):
            raise ValueError("恢复副本或当前档案已变化。")
        self._recovery_payload = None
        self._pending_candidate = None
        self._pending_serial += 1
        if self._original_drafts is not None:
            self._original_drafts.discarded()

    def retained_page(self, page, lease):
        """Scrub a captured PageState, including bindings and native snapshots.

        Store this return value, never the original private PageState. The empty
        shell is safe to mount; re-entry must call show to build fresh controls.
        """
        self.leave(lease)
        return _closed_page(page)

    def prepare_handoff(self, page, lease, *, registry, expected, kind,
                        post_to_owner, guard, enabled=False):
        """Opt-in save/scrub barrier before the restart service; never closes a store or launches.

        Disabled returns None. Otherwise replace the cached PageState with the
        returned clean page, even when handoff is None. A failed save keeps the
        original identity and owner recovery copy. Retry needs a fresh visit.
        guard is the independent operation guard, not an old-page/active-ID test.
        """
        if enabled is not True:
            return None
        if get_ident() != self._thread:
            raise RuntimeError("材料交接必须在界面线程运行。")
        clean = _closed_page(page)
        if self._handoff_preparing or self._mounting or self._leaving:
            return clean, None
        self._handoff_preparing = True
        preparing = True
        try:
            if lease is None or lease is not self._lease or self._panel is None:
                return clean, None
            epoch = self._epoch
            page_token = self._token
            was_active = self._active(epoch)
            saved = self.leave(lease)  # Exactly once, before any revoke or caller's operation guard.

            def departed():
                return (self._epoch == epoch + 1 and self._lease is None and self._panel is None
                        and self._recovery_payload is None and self._owner_scope.is_current()
                        and self._app._page_token == page_token and self._app.page == "material_reader")

            if not was_active or not saved or not departed():
                return clean, None

            def owned():
                identity = registry.current_identity()
                return (self._scope() and identity is not None and identity[0] == self._identity[0]
                        and Path(identity[1]).resolve() == self._files._root and registry.snapshot() == expected)

            if not owned() or not callable(guard) or guard() is not True or not departed() or not owned():
                return clean, None

            def operation_guard():
                # During preparation still reject callback-induced remounts or
                # store swaps. After the restart service owns the pending operation its guard
                # must survive the intended store close/reopen and UI departure.
                if preparing and not departed():
                    return False
                allowed = guard() is True
                return allowed and (not preparing or departed())

            from .private_handoff import prepare_private_handoff
            handoff = prepare_private_handoff(registry, expected, kind, post_to_owner=post_to_owner,
                                             guard=operation_guard, enabled=True)
            return clean, handoff
        except (ValueError, OSError, KeyError, TypeError, RuntimeError):
            # Caller must still replace the captured cache, and must not close
            # or launch without a handoff. A failed prepare_private_handoff call may itself
            # have left a blocked/pending ledger; never infer permission here.
            return clean, None
        finally:
            preparing = False
            self._handoff_preparing = False

    def _restore_pending(self, service, epoch):
        if self._recovery_payload is None:
            return
        if self._pending_candidate is not None:
            # A new preview capability cannot authorize this old draft. The
            # dedicated recovery flow is the only entry for a bound draft.
            raise ValueError("原稿需要单独重新确认来源，恢复副本仍保留。")
        pending = deepcopy(self._recovery_payload)
        checkpoint = pending.get("checkpoint")
        extra = pending.get("uncommitted_input")
        if checkpoint is None or extra and checkpoint["answers"].get(extra["exercise_id"], {}).get("text") != extra["text"]:
            raise ValueError("恢复副本中的输入需要先处理，未覆盖已有记录。")
        offer = service.private_material_offer(self._read_job(), self._read_bytes(), limit=8, max_new_targets=2)
        session = service.open_private_material_session(self._read_bytes, offer, checkpoint["entry_ids"],
            active=lambda: self._active(epoch), checkpoint=checkpoint)
        try:
            def guard():
                session.view()  # Fresh current pack/catalogue/Q037/Q041, not old cached readiness.
                return self._active(epoch)
            self._files.save_checkpoint(pending.get("expected_checkpoint"), checkpoint, guard)
            if (not guard() or self._files.load_checkpoint(checkpoint["pack_sha256"], checkpoint["entry_ids"]) != checkpoint
                    or not guard() or self._recovery_payload != pending):
                raise ValueError("恢复副本尚未确认保存。")
            self._recovery_payload = None
            self._pending_serial += 1
        finally:
            session.close()

    def show(self, *, import_preview=None, candidate_active=None, recovery_owner=None):
        """Explicit host entry/cache return. No public menu or global hook added."""
        if get_ident() != self._thread:
            raise RuntimeError("材料生命周期必须在界面线程运行。")
        if self._mounting or self._leaving or self._handoff_preparing:
            return False
        if not self._scope():
            self.leave(self._lease)  # Scrub even if the preview is malformed.
            return False
        if self._original_drafts is not None and (
                recovery_owner is not self._original_drafts or self._lease is not None
                or not self._original_drafts.admits(import_preview, candidate_active)):
            return False
        if self._candidate_required and not callable(candidate_active):
            return False  # Cache return must not downgrade a candidate-bound host.
        if import_preview is not None:
            if not callable(candidate_active):
                return False
            # Only source identities enter the gate's callbacks, never private
            # text or a copy of the recovery payload. Freeze before host calls.
            if not isinstance(import_preview, dict):
                raise ValueError("请重新打开当前材料预览。")
            identities = [import_preview.get(k) for k in ("pack_sha256", "request_id")]
            ids = import_preview.get("entry_ids")
            if (not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= 8
                    or any(not isinstance(x, str) or re.fullmatch("[a-f0-9]{64}", x) is None for x in (*identities, *ids))
                    or len(set(ids)) != len(ids)):
                raise ValueError("请重新打开当前材料预览。")
            import_preview = dict(zip(("pack_sha256", "request_id"), identities), entry_ids=tuple(ids))
            if self._panel is not None:
                # Opening a new preview must not implicitly save/close a live draft.
                return False
        if candidate_active is not None:
            try:
                if candidate_active() is not True or not self._scope():
                    return False
            except Exception:
                return False
        if candidate_active is not None:
            self._candidate_required = True
        self._mounting = True
        try:
            return self._show(import_preview, candidate_active)
        finally:
            self._mounting = False

    def _pending_preview_gate(self, epoch, lease, binding):
        candidate = self._candidate_active
        serial, identity = self._pending_serial, id(self._recovery_payload)
        notice = u.label("", size=14)

        def same_gate():
            return (lease is self._lease and epoch == self._epoch and self._pending_serial == serial
                    and self._recovery_payload is not None and id(self._recovery_payload) == identity
                    and not self._mounting and not self._leaving and not self._handoff_preparing)

        def act(resume):
            if not same_gate() or not self._active(epoch) or not same_gate():
                return
            # Check the existing draft's admission BEFORE consuming its page.
            # The new preview's grant cannot authorize generic show/recovery.
            if resume and (self._pending_candidate is not None or self._candidate_required):
                notice.text = "原稿需要单独重新确认来源，恢复副本仍保留；可取消预览后处理。"
                return
            # Consume the old controls only for an eligible recovery or cancel.
            self.leave(lease)  # No panel on the gate: scrub only, keep pending.
            if not self._scope():
                return
            if resume:
                opened = self.show()
                retry = self._retry_preview
                if (not opened and retry is not None and self._scope()
                        and retry == (self._lease, self._epoch, self._app._page_token)
                        and self._app.page == "material_reader" and self._pending_serial == serial
                        and self._recovery_payload is not None and id(self._recovery_payload) == identity):
                    self.show(import_preview=binding, candidate_active=candidate)  # Same original grant only.
            else:
                self._on_exit()

        self.widget.add(u.label("先处理未保存的草稿", size=20),
            u.label("原稿仍保留。恢复后回到原稿，新材料需重新打开。", size=14), notice,
            u.button("恢复原稿", lambda w: act(True)),
            u.button("取消预览", lambda w: act(False), compact=True))

    def _show(self, import_preview=None, candidate_active=None):
        if not self._scope():
            self.leave(self._lease)
            return False
        if self._panel is not None:
            self.leave(self._lease)
        self._scrub()
        self._candidate_active = candidate_active
        # Cached shells are never refilled, including after A -> B -> A.
        self.widget = u.col()
        epoch = self._epoch
        lease = self._lease = object()
        # screen creates the page token; bind only AFTER this synchronous call.
        previous_token = self._app._page_token
        self._app.screen("material_reader", "私用材料", self.widget, native=None)
        self._token = self._app._page_token
        if self._token == previous_token or not self._active(epoch):
            self._scrub()
            return False
        if import_preview is not None and self._recovery_payload is not None:
            self._pending_preview_gate(epoch, lease, import_preview)
            return True
        service = host_service(self._app)

        def exited(payload):
            if lease is not self._lease:
                return
            route = self._active(epoch)
            self._panel_exited(lease, payload, route)

        try:
            if import_preview is None:
                self._restore_pending(service, epoch)
            panel = mount_private_material_panel(service, read_job=self._read_job, read_bytes=self._read_bytes,
                active=lambda: self._active(epoch), load_checkpoint=self._files.load_checkpoint,
                save_checkpoint=self._files.save_checkpoint, on_exit=exited, enabled=True, import_preview=import_preview)
            if not self._active(epoch):
                self._keep(panel.suspend())
                return False
            self._panel = panel
            self.widget.add(panel.widget)
            return True
        except (ValueError, OSError, KeyError):
            retry_allowed = self._active(epoch)
            self._scrub()
            if retry_allowed:
                self._retry_preview = (lease, self._epoch, self._app._page_token)
            if self._scope():
                self.widget.add(u.label("材料暂不能恢复，原记录仍保留。", size=14))
            return False
