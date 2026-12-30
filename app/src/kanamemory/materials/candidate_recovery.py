"""Explicit original-draft confirmation from live local owner/source evidence.

No caller-supplied allow callback or new-preview grant is accepted here. The
identity registry must ALREADY have a verified open; this module never creates
its receipt. Default off. No source/identity is reconstructed from a draft.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from threading import get_ident
from time import monotonic

from .candidate_provider import MaterialCandidate, MaterialCandidateProvider
from .original_recovery import OriginalBinding, OriginalDraftRecovery, OriginalGrant
from .private_identity import PrivateIdentityRegistry

GRANT_SECONDS = 300.0


@dataclass(frozen=True, eq=False)
class _SourceSelection:
    """Internal one-request receipt; an ordinary candidate cannot stand in."""
    request: object
    candidate: MaterialCandidate
    epoch: object


class CandidateDraftRecovery:
    """In-process custody + an explicit, separately confirmed original request.

    Restore first issues a request. Its source-picker action then creates a
    fresh candidate through the actual provider. A separate confirmation
    consumes only that action's internal receipt, never a preview candidate.
    """
    def __init__(self, host, candidate, registry):
        if (type(candidate) is not MaterialCandidate
                or type(candidate._provider) is not MaterialCandidateProvider
                or type(registry) is not PrivateIdentityRegistry):
            raise ValueError("需要实际候选提供方和已核实的私有库登记。")
        callback = host._candidate_active
        if (candidate._provider._host is not host
                or getattr(callback, "__self__", None) is not candidate
                or getattr(callback, "__func__", None) is not MaterialCandidate.active
                or host._panel is None or not candidate.active()):
            raise ValueError("只能从原访问的确切活动候选建立恢复关联。")
        self.host, self.provider, self.registry = host, candidate._provider, registry
        self.thread = get_ident()
        self.binding = OriginalBinding(**candidate.original_binding_fields())
        self._request = self._deliver = self._issued = self._grant = None
        self._source_attempt = self._selection = None
        self._bridge = host._original_drafts
        self._visit_candidate = candidate
        self._source_controls = None
        self._confirming = False
        self._closed = False
        if not self._owner() or not candidate.active():
            raise ValueError("原持有人、库代次或来源暂不能核实。")
        self.recovery = OriginalDraftRecovery(self)

    def _owner(self):
        # The bridge owns one exact verified registry opening and store pair.
        # current_identity re-reads and compares the complete granted ledger.
        return (not self._closed and self._bridge is not None
                and self._bridge.provider is self.provider and self._bridge.registry is self.registry
                and self._bridge.owns(self.binding.context) and not self._closed)

    def _request_confirmation(self, request, deliver):
        # Called ONLY by the original recovery gate's explicit restore action.
        if (not self._owner() or self.recovery.ticket is not request
                or request.binding != self.binding or not self.recovery._gate_live()):
            deliver(None)
            return
        self._request, self._deliver = request, deliver
        self._issued = self._grant = None
        self._source_attempt = self._selection = None
        from .original_source_handoff import OriginalSourceHandoff
        self._source_controls = OriginalSourceHandoff(self, request)
        self.recovery.actions.clear()
        self.recovery.actions.add(self._source_controls.widget)

    def pending_request(self):
        """Opaque request identity for an ORIGINAL-source confirmation control.

        Contains no private draft/source text; its binding identifies the
        original task/pack/selection. Returning it creates no permission.
        """
        request = self._request
        return request if (request is not None and self._owner()
                           and self.recovery.ticket is request and self.recovery._gate_live()) else None

    def _matches_original(self, candidate):
        if (type(candidate) is not MaterialCandidate or candidate._provider is not self.provider
                or self.provider._candidate is not candidate):
            return False
        # This call already performs the full live candidate read (including
        # job, source, review, and generation). No second parse per guard.
        try:
            actual = candidate.original_binding_fields()
        except Exception:
            return False
        original = asdict(self.binding)
        # A new explicit source confirmation has a new production round. Every
        # other original field, including task/job/pack/ordered selection, must
        # agree. Equal bytes alone, another producer, or another task is not enough.
        actual.pop("original_round")
        original.pop("original_round")
        return actual == original and self.provider._candidate is candidate

    def begin_original_selection(self, request):
        """Called by this request's source-selection action, never by preview.

        Return a one-shot delivery function for raw explicitly picked bytes and
        IDs, not for a caller-constructed candidate/grant. Merely starting this
        handoff does not select, confirm, read a draft or create permission.
        """
        if self._confirming or request is None or request is not self.pending_request():
            return None
        attempt = object()
        previous_attempt = self._source_attempt
        try:
            task, epoch, previous = self.provider._current_task(), self.provider._epoch, self.provider._candidate
            if (request is not self.pending_request() or self.provider._current_task() is not task
                    or self.provider._epoch is not epoch or self.provider._candidate is not previous
                    or self._source_attempt is not previous_attempt
                    or self._request is not request or self.recovery.ticket is not request):
                return None
        except Exception:
            return None
        self.retire_choice()
        epoch, previous = self.provider._epoch, self.provider._candidate
        self._source_attempt = attempt
        resolved = None

        def live():
            try:
                return (self._source_attempt is attempt and request is self.pending_request()
                        and self.provider._current_task() is task and self._source_attempt is attempt)
            except Exception:
                return False

        def picked(picked_bytes=None, entry_ids=None):
            nonlocal resolved
            if (not live() or self.provider._epoch is not epoch
                    or self.provider._candidate is not previous):
                return None
            # Consume before any provider/source callback. A duplicated or
            # reentrant picker result cannot create another candidate.
            consuming = object()
            self._source_attempt = consuming
            data, resolved = resolved, None
            candidate = None
            def owned():
                try:
                    return (self._source_attempt is consuming and request is self.pending_request()
                            and self.provider._current_task() is task
                            and self._source_attempt is consuming and self.recovery.ticket is request)
                except Exception:
                    return False
            try:
                if (type(picked_bytes) is not bytes or data is not picked_bytes
                        or not isinstance(entry_ids, (list, tuple)) or tuple(entry_ids) != self.binding.entry_ids
                        or not owned()):
                    return None
                candidate = self.provider.confirm(task, picked_bytes, entry_ids)
                created_epoch = self.provider._epoch
                if (not owned() or created_epoch is epoch or self.provider._candidate is not candidate
                        or not self._matches_original(candidate) or not owned()
                        or self.provider._epoch is not created_epoch or self.provider._candidate is not candidate):
                    raise ValueError("原稿来源选择已失效。")
                receipt = _SourceSelection(request, candidate, created_epoch)
                self._selection = receipt
                self._visit_candidate = candidate
                return receipt
            except (ValueError, OSError, RuntimeError):
                if candidate is not None:
                    self.provider.revoke(candidate)  # Exact candidate only; preserve a newer binding.
                return None
            finally:
                if self._source_attempt is consuming:
                    self._source_attempt = None
        def resolve(data):
            nonlocal resolved
            # Never display text or derive a selection from the pending draft.
            # Recheck task, issuer, bytes and review before listing positions.
            def valid():
                return live() and self.provider._scope(task, epoch, previous) and live()
            if resolved is not None or not valid() or type(data) is not bytes:
                return ()
            from .production import MAX_BYTES
            if len(data) > MAX_BYTES:
                return ()
            _, _, pack = self.provider._read_exact(task, data, valid)
            b = self.binding
            if ((task.task_id, task.request_id, task.job_sha256, task.pack_sha256)
                    != (b.task_id, b.request_id, b.job_sha256, b.pack_sha256) or not valid()):
                return ()
            rows = tuple((i, row["id"]) for i, row in enumerate(pack["payload"]["entries"], 1)
                         if row["id"] in b.entry_ids)
            if tuple(entry for _, entry in rows) != b.entry_ids:
                return ()
            resolved = data
            return rows
        return resolve, picked

    def confirm_original(self, request, selection):
        """Consume only a receipt created by THIS request's source-pick action.

        A pre-held/ordinary preview MaterialCandidate is never accepted, even
        if selected later than the request. No timestamp or caller claim is used.
        """
        if (self._confirming or request is None or request is not self.pending_request()
                or type(selection) is not _SourceSelection or selection is not self._selection
                or selection.request is not request or self.provider._epoch is not selection.epoch):
            return False
        candidate = selection.candidate
        self._selection = self._source_attempt = None
        self._confirming = True
        try:
            if not self._matches_original(candidate) or request is not self.pending_request():
                return False
            epoch, nonce = self.provider._epoch, object()
            self._issued = nonce
            deadline, revoked = monotonic() + GRANT_SECONDS, [False]

            def current():
                if revoked[0]:
                    return False
                try:
                    okay = (self._issued is nonce and self._owner() and monotonic() < deadline
                            and self.provider._epoch is epoch and self.provider._candidate is candidate
                            and self._matches_original(candidate) and self._owner()
                            and self._issued is nonce and self.provider._epoch is epoch
                            and self.provider._candidate is candidate)
                except Exception:
                    okay = False
                if not okay:
                    revoked[0] = True  # Failed grant never revives after A -> B -> A.
                return okay

            grant = OriginalGrant(request, self.binding, candidate.task.production_round, deadline, current)
            deliver = self._deliver
            if not current() or request is not self.pending_request():
                return False
            self._grant = grant
            deliver(grant)
            return (self.recovery.retained is None and self.host._panel is not None
                    and self.host._panel is self.recovery.panel and current())
        except (ValueError, OSError, RuntimeError):
            return False
        finally:
            self._confirming = False
            if self.recovery.ticket is not request and self.recovery.retained is not None:
                self.reset_request()
            elif self.recovery.ticket is None:
                self._request = self._deliver = self._source_controls = None

    def retire_choice(self):
        candidate = self._visit_candidate
        self._visit_candidate = self._source_attempt = self._selection = None
        if candidate is not None:
            self.provider.revoke(candidate)

    def reset_request(self):
        controls, self._source_controls = self._source_controls, None
        self._request = self._deliver = self._issued = self._grant = None
        self.recovery.ticket = None
        self.retire_choice()
        if controls is not None:
            controls.stop()

    def detached(self, panel):
        self.recovery.remember_detached(panel)
        self.recovery.gate = None
        self.reset_request()
        self.recovery.notice = self.recovery.actions = None

    def show_gate(self):
        return self._owner() and self.recovery.show_gate()

    def close(self):
        """Revoke this confirmation adapter; custody remains in the original host.

        Host lifecycle owner still must leave/scrub before detaching the store.
        """
        if get_ident() != self.thread:
            raise RuntimeError("原稿确认须由创建它的宿主线程撤销。")
        self._closed = True
        self.reset_request()
