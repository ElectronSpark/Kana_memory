"""Owner-thread recovery for one pre-bound visit. See recovery_bridge for entry."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from math import isfinite
from threading import get_ident
from time import monotonic
from typing import Callable

from kanamemory import ui_components as u
from kanamemory.material_runtime import service as host_service
from kanamemory.materials.private_panel import mount_private_material_panel
from kanamemory.materials.private_session import validate_checkpoint
from kanamemory.materials.production import fingerprint, validate_job


@dataclass(frozen=True)
class OriginalBinding:
    owner_id: str
    profile_id: str
    library_epoch: str
    task_id: str
    original_round: str
    request_id: str
    job_sha256: str
    pack_sha256: str
    entry_ids: tuple[str, ...]

    @property
    def context(self):
        return self.owner_id, self.profile_id, self.library_epoch

    def preview(self):
        return dict(request_id=self.request_id, pack_sha256=self.pack_sha256,
                    entry_ids=self.entry_ids)


@dataclass(frozen=True, eq=False)
class OriginalRequest:
    """Non-serializable per-click identity; contains no draft or source text."""
    binding: OriginalBinding
    pending_serial: int


@dataclass(frozen=True)
class OriginalGrant:
    request: OriginalRequest
    binding: OriginalBinding
    authorization_round: str
    valid_until: float  # Same monotonic clock domain as the requesting host.
    current: Callable[[], bool]  # Captured grant/round, never latest permission.


class OriginalDraftRecovery:
    """One original visit's custody. Only the candidate manager issues grants."""
    def __init__(self, owner):
        from .candidate_recovery import CandidateDraftRecovery
        if type(owner) is not CandidateDraftRecovery:
            raise ValueError("原稿恢复缺少已绑定的来源。")
        self.manager = owner
        host, binding = owner.host, owner.binding
        self.host, self.binding = host, binding
        self.thread = get_ident()
        self.retained = self.ticket = self.gate = None
        self.notice = self.actions = None
        self.panel = host._panel
        visit = (host.lease, host._epoch, host._token, self.panel)
        if (not isinstance(binding, OriginalBinding)
                or any(not isinstance(x, str) or not x for x in binding.context +
                       (binding.task_id, binding.original_round, binding.request_id,
                        binding.job_sha256, binding.pack_sha256))
                or not isinstance(binding.entry_ids, tuple) or not 1 <= len(binding.entry_ids) <= 8
                or len(set(binding.entry_ids)) != len(binding.entry_ids)
                or binding.profile_id != host._identity[0]
                or not self._owner() or host._recovery_payload is not None or self.panel is None
                or not callable(host._candidate_active)
                or not host._active(host._epoch)):
            raise ValueError("须在原稿仍有明确来源授权时建立恢复绑定。")
        # A preview has an exact binding before its first explicit start. Never
        # open a session or read a checkpoint just to associate the source.
        preview = self.panel._preview_binding
        if (self.panel._session is not None or preview != binding.preview()
                or not self._matches(self.panel.offer, preview) or not self._owner()
                or visit != (host.lease, host._epoch, host._token, host._panel)
                or not host._active(host._epoch)):
            raise ValueError("原稿与原任务、学习包或选段不一致。")
        # Exit must use the visit verified at publication, never a later lease.
        self.panel_visit = visit[:3]

    def _owner(self):
        if get_ident() != self.thread:
            return False
        try:
            allowed = self.host._scope() and self.manager._owner()
            return allowed and self.host._scope()
        except Exception:
            return False

    def _matches(self, offer, checkpoint):
        b = self.binding
        return (isinstance(checkpoint, dict)
                and all(offer.get(k) == getattr(b, k) for k in ("pack_sha256", "request_id", "job_sha256"))
                and checkpoint.get("pack_sha256") == b.pack_sha256
                and tuple(checkpoint.get("entry_ids", ())) == b.entry_ids)

    def remember_detached(self, panel):
        """Called by the same host for both panel exit and external leave."""
        h = self.host
        if panel is None or panel is not self.panel or self.retained is not None:
            return
        payload = h._recovery_payload
        if payload is not None and self._matches(panel.offer, payload.get("checkpoint")):
            self.retained = (payload, h._pending_serial, deepcopy(payload))
        self.panel = None
        self.panel_visit = None

    def _has_retained_draft(self):
        if self.retained is None:
            return False
        payload, serial, snapshot = self.retained
        return (self.host._recovery_payload is payload and self.host._pending_serial == serial
                and payload == snapshot)

    def _gate_state(self):
        h = self.host
        return (self.gate is not None and self._has_retained_draft()
                and self.gate == (h.lease, h._epoch, h._token)
                and h._token is not None and h._app._page_token == h._token
                and h._app.page == "material_reader" and h._panel is None
                and not h._leaving and not h._handoff_preparing)

    def _gate_live(self):
        return self._gate_state() and self._owner() and self._gate_state()

    def gate_only(self):
        return self._has_retained_draft() and self._owner() and self.host._panel is None

    def show_gate(self):
        """Explicit recovery UI only. No source, checkpoint, or service access."""
        h = self.host
        if not self._has_retained_draft() or not self._owner() or h._panel is not None:
            return False
        # This guard authorizes ONLY the generic pending gate. Once pending or
        # the owner changes it fails; it can never authorize a material panel.
        if not h.show(import_preview=self.binding.preview(), candidate_active=self.gate_only,
                      recovery_owner=h._original_drafts):
            return False
        # Removed base-Q088 controls must not retain a valid cancel/restore
        # capability while these replacement controls are waiting for a grant.
        h._epoch += 1
        h._lease = object()
        self.ticket = None
        self.gate = (h.lease, h._epoch, h._token)
        self.notice = u.label("重新选择原学习包和片段后可继续。", size=14)
        h.widget.clear()
        gate = self.gate
        self.actions = u.col()
        h.widget.add(self.notice, u.button("恢复原稿", lambda w: self.request(gate)),
                     self.actions,
                     u.button("取消", lambda w: self.cancel(gate), compact=True))
        return True

    def cancel(self, gate):
        if gate != self.gate or not self._gate_live():
            return
        self.ticket = None
        self.host.leave(gate[0])
        if self._owner():
            self.host._on_exit()

    def request(self, gate):
        if gate != self.gate or self.ticket is not None or not self._gate_live():
            return
        ticket = OriginalRequest(self.binding, self.retained[1])
        self.ticket = ticket
        self.notice.text = "请选择原学习包。"
        try:
            self.manager._request_confirmation(ticket, lambda grant: self._deliver(ticket, grant))
        except Exception:
            self._reject(ticket)

    def _attempt(self, ticket):
        return self.ticket is ticket and self._gate_live() and self.ticket is ticket

    def _reject(self, ticket):
        if self._attempt(ticket):
            self.ticket = None
            self.notice.text = "尚未恢复，草稿仍保留。请重新点“恢复原稿”重试。"

    def _permit(self, ticket, grant):
        if (type(grant) is not OriginalGrant or grant is not self.manager._grant
                or grant.request is not ticket
                or grant.binding != self.binding or not grant.authorization_round
                or not isinstance(grant.authorization_round, str) or not callable(grant.current)
                or type(grant.valid_until) not in (int, float) or not isfinite(grant.valid_until)):
            return False
        try:
            if not self._owner() or monotonic() >= grant.valid_until:
                return False
            allowed = grant.current() is True
            return (allowed and self._owner() and monotonic() < grant.valid_until
                    and grant is self.manager._grant)
        except Exception:
            return False

    def _deliver(self, ticket, grant):
        if not self._attempt(ticket):
            return
        if not self._permit(ticket, grant) or not self._attempt(ticket):
            self._reject(ticket)
            return
        # Consume delivery while retaining its identity for all later guards.
        # Repeated delivery cannot recursively start another write/mount.
        if getattr(self, "_delivering", False):
            return
        self._delivering = True
        panel, probe = None, None
        h, b = self.host, self.binding
        phase = {"live": None}

        def guard():
            if phase["live"] is None:
                return self._attempt(ticket) and self._permit(ticket, grant) and self._attempt(ticket)
            lease, epoch, token = phase["live"]
            def same():
                return (h.lease is lease and h._epoch == epoch and h._token == token
                        and h._app._page_token == token and h._app.page == "material_reader")
            return same() and self._permit(ticket, grant) and same()

        def checked(callback, *args):
            if not guard():
                raise ValueError("原稿授权已失效。")
            result = callback(*args)
            if not guard():
                raise ValueError("原稿授权已失效。")
            return result

        def load(pack, ids):
            if pack != b.pack_sha256 or ids is None or set(ids) != set(b.entry_ids):
                raise ValueError("只允许读取原稿的明确选段。")
            return checked(h._files.load_checkpoint, pack, ids)

        def original_bytes():
            # A keep/review decision can change without changing exported bytes.
            # Probe and write guards must check the original task revision too.
            before = validate_job(checked(h._read_job))
            if fingerprint(before) != b.job_sha256:
                raise ValueError("原任务修订已变化。")
            data = checked(h._read_bytes)
            after = validate_job(checked(h._read_job))
            if fingerprint(after) != b.job_sha256:
                raise ValueError("原任务修订已变化。")
            return data

        def save(expected, proposed, inner_guard):
            if proposed["pack_sha256"] != b.pack_sha256 or tuple(proposed["entry_ids"]) != b.entry_ids:
                raise ValueError("不能保存到其他原稿。")
            def both():
                return guard() and inner_guard() is True and guard()
            return checked(h._files.save_checkpoint, expected, proposed, both)

        def exited(payload):
            live = phase["live"]
            if live is None or h.lease is not live[0]:
                return
            route = guard()
            h._panel_exited(live[0], payload, route)

        try:
            pending = deepcopy(self.retained[2])
            checkpoint = validate_checkpoint(pending["checkpoint"])
            extra = pending.get("uncommitted_input")
            if extra and checkpoint["answers"].get(extra["exercise_id"], {}).get("text") != extra["text"]:
                raise ValueError("未提交输入须先由原持有人处理。")
            service = checked(host_service, h._app)
            job, data = checked(h._read_job), original_bytes()
            offer = checked(lambda: service.private_material_offer(
                job, data, limit=8, max_new_targets=2, required_entry_ids=b.entry_ids))
            if not self._matches(offer, checkpoint):
                raise ValueError("原任务或包已变化。")
            probe = service.open_private_material_session(original_bytes, offer, b.entry_ids,
                                                         active=guard, checkpoint=checkpoint)
            checked(probe.view)  # Existing catalogue / Q037 / Q041 checks remain.
            def fresh():
                checked(probe.view)
                return guard()
            current = load(b.pack_sha256, b.entry_ids)
            if current != checkpoint:
                if current != pending.get("expected_checkpoint"):
                    raise ValueError("原槽位有其他改动。")
                save(current, checkpoint, fresh)
            if load(b.pack_sha256, b.entry_ids) != checkpoint:
                raise ValueError("原稿尚未回读确认。")

            def load_for_panel(pack, ids):
                current = load(pack, ids)
                # A missing slot must not initialize a new blank checkpoint
                # between the successful recovery CAS and panel publication.
                if phase["live"] is None and (
                        not self._has_retained_draft() or current != self.retained[2]["checkpoint"]):
                    raise ValueError("原稿槽位在重新打开时已变化。")
                return current

            panel = mount_private_material_panel(service,
                read_job=lambda: checked(h._read_job), read_bytes=original_bytes,
                active=guard, load_checkpoint=load_for_panel, save_checkpoint=save, on_exit=exited,
                enabled=True, import_preview=b.preview())
            # Use the real panel/session load path, with exact selection, never
            # the "latest checkpoint" slot. No fake successful persistence.
            panel._start_import()
            panel._render()
            if (not panel._saved_verified or panel._saved != checkpoint
                    or panel.checkpoint_for_recovery() != checkpoint
                    or load_for_panel(b.pack_sha256, b.entry_ids) != checkpoint):
                raise ValueError("恢复状态未确认。")
            # Replace controls within the CURRENT generic gate. Do not refill
            # any departed cached shell or call a shared router. Epoch + lease
            # invalidate its old buttons; all source callbacks retain grant.
            h._epoch += 1
            h._lease = object()
            phase["live"] = (h.lease, h._epoch, h._token)
            h._candidate_active = guard
            h._candidate_required = True
            h._panel = panel
            h.widget.clear()
            h.widget.add(panel.widget)
            if not guard() or not self._has_retained_draft():
                raise ValueError("恢复发布时授权或原稿已变化。")
            h._recovery_payload, h._pending_candidate = None, None
            h._pending_serial += 1
            self.retained, self.ticket, self.gate = None, None, None
            self.panel = panel
            self.panel_visit = phase["live"]
            panel = None  # Ownership transferred; never clean up a newer page.
        except Exception:
            # A successful CAS followed by failure is NOT rolled back. Retain
            # the same memory draft; a retry must read back the exact slot first.
            if phase["live"] is not None and h.lease is phase["live"][0]:
                h._panel = None
                h.leave(h.lease)
                if self._has_retained_draft() and self._owner():
                    self.manager._bridge.show_original(h._app)
            else:
                self._reject(ticket)
        finally:
            if probe is not None:
                probe.close()
            if panel is not None:
                panel.detach()  # No save, no host mutation, no global routing.
                panel.widget.clear()
            self._delivering = False
