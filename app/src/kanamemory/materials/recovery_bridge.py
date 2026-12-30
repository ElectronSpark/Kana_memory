"""Optional owner-bound bridge for the existing private-pack preview action.

Install only from a trusted, lifecycle-aware host. Data files, candidate text
and pending drafts cannot supply the owner, current production task or registry.
"""
from threading import get_ident

from .candidate_provider import MaterialCandidateProvider, ProductionTask
from .candidate_recovery import CandidateDraftRecovery
from .private_host import PrivateMaterialHost
from .private_identity import PrivateIdentityRegistry


def bind_private_recovery(provider, registry, *, current_owner, enabled=False):
    """Return an uninstalled bridge or None. The caller owns the app slot.

    current_owner returns the independent (owner_id, stable_profile_id) of the
    current authenticated context. Unknown ownership must return None.
    """
    if (enabled is not True or type(provider) is not MaterialCandidateProvider
            or type(provider._host) is not PrivateMaterialHost
            or type(registry) is not PrivateIdentityRegistry or not callable(current_owner)):
        return None
    host = provider._host
    if (host._original_drafts is not None or host._recovery_payload is not None
            or host.lease is not None or host._panel is not None or host._candidate_required):
        return None
    try:
        bridge = PrivateRecoveryBridge(provider, registry, current_owner)
        if not bridge._verified() or host._original_drafts is not None or host.lease is not None:
            return None
    except Exception:
        return None
    host._original_drafts = bridge
    return bridge


class PrivateRecoveryBridge:
    """One host and one verified library opening. Never rebind to a new store."""
    def __init__(self, provider, registry, current_owner):
        self.host, self.provider = provider._host, provider
        self.registry, self._current_owner = registry, current_owner
        self._thread = get_ident()
        self._identity = registry.current_identity()
        self._registry_epoch = registry._epoch
        self._owner = current_owner()
        if type(self._owner) is not tuple or len(self._owner) != 2:
            raise ValueError("缺少可确认的原持有人与档案。")
        self._platform = self.host._app.platform
        self._stores = self.host._owner_scope.captured_stores()
        self._manager = self._blocked_task = self._original = None
        self._gate_task = None
        self._preview = None
        self._closed = self._departing = False

    def attached(self):
        h = self.host
        def current():
            return (not self._closed and get_ident() == self._thread and h._original_drafts is self
                    and getattr(h._app, "_private_material_preview_bridge", None) is self
                    and getattr(h._app, "platform", None) is self._platform)
        return current() and self._verified() and current()

    def owns(self, context):
        return self.attached() and context == (*self._owner, self._identity[0])

    def _verified(self):
        try:
            h, identity = self.host, self._identity
            if (self._closed or get_ident() != self._thread or not self.provider.enabled
                    or self.registry._epoch != self._registry_epoch or identity is None
                    or identity[1] != h._files._root or not h._scope()
                    or not callable(getattr(self._platform, "import_material_pack", None))):
                return False
            task = self.provider._current_task()
            if (type(task) is not ProductionTask or task is self._blocked_task
                    or self._gate_task is not None and task is not self._gate_task
                    or (task.owner_id, task.profile_id) != self._owner
                    or task.profile_id != h._identity[0] or task.library_epoch != identity[0]
                    or self._current_owner() != self._owner or self.registry.current_identity() != identity):
                return False
            if self._manager is not None:
                original = self._manager.binding
                if ((task.task_id, task.request_id, task.job_sha256, task.pack_sha256)
                        != (original.task_id, original.request_id, original.job_sha256, original.pack_sha256)):
                    return False
            study, learning = h._owner_scope.captured_stores()
            # A closed connection must fail even if its registry has not yet
            # been revoked. Only read revision metadata, never learner rows.
            if study.read_revision() is None:
                return False
            return (study is self._stores[0] and learning is self._stores[1]
                    and self.provider._current_task() is task and h._scope()
                    and self.registry._epoch == self._registry_epoch
                    and not study.in_transaction and not self._closed)
        except Exception:
            return False

    @property
    def enabled(self):
        return self.attached()

    @property
    def has_draft(self):
        return self.enabled and self.host._recovery_payload is not None

    @property
    def available(self):
        """Offer only a bound draft or a selection from the current task."""
        h = self.host
        if not self.enabled or self._departing or h.lease is not None:
            return False
        if h._recovery_payload is not None:
            return self._manager is not None and self._manager.recovery._has_retained_draft()
        candidate = self.provider._candidate
        try:
            return (candidate is not None and candidate.task is self.provider._current_task()
                    and candidate is self.provider._candidate and not self._closed)
        except Exception:
            return False

    def resolve(self, data):
        if not self.enabled or self.host._recovery_payload is not None or self.host.lease is not None:
            return None
        resolved = self.provider.resolve(data)
        return resolved if self.enabled else None

    def begin_preview(self):
        """Freeze the existing ordinary selection before opening the system UI."""
        if not self.enabled or self._preview is not None or self.host.lease is not None or self.has_draft:
            return None
        current = self.provider._candidate
        if current is None or not current.active() or current is not self.provider._candidate:
            return None
        self._preview = (current, self.provider._epoch)
        return self._preview

    def preview_current(self, opening):
        return (opening is not None and self._preview is opening and self.enabled
                and self.provider._candidate is opening[0] and self.provider._epoch is opening[1]
                and self._preview is opening)

    def end_preview(self, opening):
        if opening is self._preview:
            self._preview = None

    def admits(self, preview, active):
        if not self.enabled or not isinstance(preview, dict):
            return False
        if self.host._recovery_payload is not None:
            manager = self._manager
            return (self._gate_task is not None and manager is not None and active == manager.recovery.gate_only
                    and preview == manager.binding.preview())
        candidate = self._original
        return (candidate is not None and self._manager is None
                and candidate is self.provider._candidate and active == candidate.active
                and preview.get("pack_sha256") == candidate.task.pack_sha256
                and preview.get("request_id") == candidate.task.request_id
                and tuple(preview.get("entry_ids") or ()) == candidate.entry_ids)

    def mount_preview(self, app, preview, active, entry_guard):
        """Use the real candidate method inside the already guarded UI route."""
        h = self.host
        candidate = self.provider._candidate
        if (app is not h._app or not self.enabled or self._departing or candidate is None
                or self._original is not None
                or h._recovery_payload is not None or h.lease is not None or self._manager is not None
                or not self.preview_current(self._preview)
                or active != candidate.active or not entry_guard() or not self.enabled
                or self.provider._candidate is not candidate):
            return False
        self._original = candidate
        try:
            mounted = h.show(import_preview=preview, candidate_active=candidate.active, recovery_owner=self)
        except Exception:
            mounted = False
        if not mounted:
            if self._original is candidate:
                if h.lease is not None and h._panel is None:
                    h.leave(h.lease)
                self.provider.revoke(candidate)
                self._original = None
            return False
        lease = h.lease
        try:
            manager = CandidateDraftRecovery(h, candidate, self.registry)
            if (h.lease is not lease or not self.enabled or not entry_guard()
                    or h.lease is not lease or self._original is not candidate):
                raise ValueError("原访问已变化。")
            self._manager = manager
            return True
        except Exception:
            h.leave(lease)
            return False

    def show_original(self, app):
        h = self.host
        if (app is not h._app or not self.has_draft or self._departing
                or h.lease is not None or self._manager is None or self._gate_task is not None):
            return False
        try:
            task = self.provider._current_task()
            if type(task) is not ProductionTask or task is not self.provider._current_task():
                return False
            self._gate_task = task
            if self._manager.show_gate():
                return True
        except Exception:
            pass
        if h.lease is not None and h._panel is None:
            h.leave(h.lease)
        self._gate_task = None
        return False

    def detached(self, panel):
        """Internal host hook after salvage, before dropping controls/lease."""
        self._gate_task = None
        manager = self._manager
        if manager is not None:
            manager.detached(panel)
            if self.host._recovery_payload is None:
                manager.close()
                self._manager = None
        original, self._original = self._original, None
        if original is not None:
            self.provider.revoke(original)

    def discarded(self):
        if self._manager is not None:
            self._manager.close()
            self._manager = None

    def leave(self, lease):
        """Normal departure, save while still authorized. False blocks close."""
        if self._departing or get_ident() != self._thread or lease is None or lease is not self.host.lease:
            return False
        self._departing = True
        try:
            return self.host.leave(lease)
        finally:
            self._departing = False

    def withdraw(self, lease):
        """Invalidate the captured visit first. No save through withdrawn rights."""
        if (get_ident() != self._thread or self._closed or lease is None
                or self.host.lease is not lease or self.host._original_drafts is not self):
            return False
        manager = self._manager
        owned = manager._visit_candidate if manager is not None else self._original
        self._blocked_task = owned.task if owned is not None else self._gate_task
        if manager is not None:
            manager.reset_request()
        if self._original is not None:
            self.provider.revoke(self._original)
        if self.host.lease is lease:
            self.host.leave(lease)
        return self.host.lease is None

    def before_store_change(self, lease):
        """Normal pre-switch/pre-close barrier. Never close a store here."""
        h = self.host
        if (get_ident() != self._thread or self._closed or self._departing or h._leaving
                or h._mounting or h._handoff_preparing or lease is not h.lease
                or h._original_drafts is not self):
            return False
        if lease is not None and not self.leave(lease):
            return False
        from ..material_runtime import file_busy
        if file_busy(h._app) or self._preview is not None:
            return False  # Picker cleanup must settle before a normal close.
        if (not self.enabled or h._recovery_payload is not None or h.lease is not None
                or h._panel is not None or self._preview is not None or file_busy(h._app)):
            return False
        self._closed = True
        self._preview = None
        self.provider.close()
        self.registry.revoke()
        return True

    def invalidate(self):
        """Emergency owner/registry/connection loss. Never grant store close.

        This instance and its unsaved custody remain bound to the previous
        owner. Restore through a fresh verified opening is outside this API.
        """
        if get_ident() != self._thread or self._closed:
            return
        self._closed = True
        self._preview = None
        h = self.host
        if self._manager is not None:
            self._manager.close()
        self.provider.close()
        if self.registry._epoch == self._registry_epoch:
            self.registry.revoke()
        if h._original_drafts is self and h.lease is not None:
            h.leave(h.lease)
