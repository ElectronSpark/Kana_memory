"""Explicit local production selection; no navigation, admission or recovery grant.

The trusted producer must replace its ProductionTask on *every* task/decision/
library transition, including A -> B -> A. It must never publish an old object
again. Callbacks are synchronous, bounded and local. No source file can enable
this provider or supply callbacks. Shared lifecycle wiring remains opt-in.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from threading import get_ident

from .local_pack import build_pack, decode_local, validate_pack
from .production import MAX_BYTES, fingerprint, text, validate_job


class SelectedFileMismatch(ValueError):
    """The selected bytes differ from the current source in the same live task."""


@dataclass(frozen=True, eq=False)
class ProductionTask:
    """Host-issued live task identity, not reconstructed from a package/draft."""
    owner_id: str
    profile_id: str
    library_epoch: str
    task_id: str
    production_round: str
    request_id: str
    job_sha256: str
    pack_sha256: str

    def __post_init__(self):
        for value in (self.owner_id, self.profile_id, self.library_epoch,
                      self.task_id, self.production_round):
            text(value, 256)
        for value in (self.request_id, self.job_sha256, self.pack_sha256):
            if not isinstance(value, str) or re.fullmatch("[a-f0-9]{64}", value) is None:
                raise ValueError("当前生产任务缺少精确修订绑定。")


@dataclass(frozen=True, eq=False)
class MaterialCandidate:
    """One explicit confirmation. Object identity is its in-process generation."""
    _provider: MaterialCandidateProvider = field(repr=False)
    task: ProductionTask
    entry_ids: tuple[str, ...]  # Source order, matching existing checkpoints.
    _data: bytes = field(repr=False)

    def active(self):
        return self._provider._active(self)

    def read_job(self):
        return self._provider._read_candidate(self)[0]

    def read_bytes(self):
        return self._provider._read_candidate(self)[1]

    def original_binding_fields(self):
        """For Q088 OriginalBinding at the ORIGINAL authorized panel only.

        These fields are custody metadata, never an OriginalGrant. Do not use
        a newly selected candidate to attribute an existing pending draft.
        """
        self._provider._read_candidate(self)
        t = self.task
        return dict(owner_id=t.owner_id, profile_id=t.profile_id,
                    library_epoch=t.library_epoch, task_id=t.task_id,
                    original_round=t.production_round, request_id=t.request_id,
                    job_sha256=t.job_sha256, pack_sha256=t.pack_sha256,
                    entry_ids=self.entry_ids)


class MaterialCandidateProvider:
    """Bind one existing private host, never replace its pending draft or offer.

    current_task returns the trusted live ProductionTask, or None for unknown,
    pending, blocked, cancelled or withdrawn. Its identity must cover the owner,
    confirmed library epoch and production round, not just byte equality.
    Lifecycle hooks must be installed before the caller enables this instance.
    This class does not install them or register itself with any app.
    """
    def __init__(self, host, *, current_task, enabled=False):
        if not callable(current_task):
            raise ValueError("需要宿主明确提供当前生产任务。")
        self._host, self._current_task = host, current_task
        self._enabled = enabled is True
        self._thread = get_ident()
        self._candidate = None
        self._epoch = object()
        self._reading = False
        # Capture source functions once. Rebinding a host cannot borrow this
        # provider's old selection, scope or source identity.
        self._read_job = getattr(host, "_read_job", None)
        self._read_bytes = getattr(host, "_read_bytes", None)

    @property
    def enabled(self):
        return self._enabled

    def _scope(self, task, epoch, previous):
        def own():
            return (get_ident() == self._thread and self._enabled
                    and self._epoch is epoch and self._candidate is previous
                    and isinstance(task, ProductionTask)
                    and self._host._identity[0] == task.profile_id
                    and self._host._read_job is self._read_job
                    and self._host._read_bytes is self._read_bytes)
        try:
            return (own() and self._host._scope() is True and own()
                    and self._current_task() is task and own()
                    and self._host._scope() is True and own())
        except Exception:
            return False

    def _read_exact(self, task, data, guard):
        def require():
            if not guard():
                raise ValueError("生产任务、候选代次或私有档案已变化。")
        require()
        job = validate_job(self._read_job())
        require()
        current = self._read_bytes()
        require()
        if (type(current) is not bytes or not current or len(current) > MAX_BYTES
                or job["request_id"] != task.request_id
                or fingerprint(job) != task.job_sha256):
            raise ValueError("任务、取舍或所选文件已变化，请重新确认。")
        if current != data:
            raise SelectedFileMismatch("所选文件与当前来源不符。")
        pack = decode_local(current, validator=validate_pack)
        if (pack["sha256"] != task.pack_sha256
                or build_pack(job, title=pack["payload"]["title"]) != pack):
            raise ValueError("私用包与当前审校任务不一致。")
        require()
        return job, current, pack

    def confirm(self, task, picked_bytes, entry_ids):
        """Call only for an explicit selection; no default/all/recommended IDs.

        Stage before publishing. Failed/late callbacks cannot retire a newer
        successful candidate. Reconfirming identical bytes creates a new round.
        An active panel must leave/save through its owner before another choice.
        """
        if (not isinstance(task, ProductionTask) or type(picked_bytes) is not bytes
                or len(picked_bytes) > MAX_BYTES or not isinstance(entry_ids, (list, tuple))):
            raise ValueError("请明确选择当前任务的私用包和片段。")
        selected = tuple(entry_ids)  # Freeze before the first host callback.
        if (not 1 <= len(selected) <= 8
                or any(not isinstance(e, str) or re.fullmatch("[a-f0-9]{64}", e) is None for e in selected)
                or len(set(selected)) != len(selected)):
            raise ValueError("请选择一至八个不同的片段。")
        previous, epoch = self._candidate, self._epoch

        def ready():
            return (self._scope(task, epoch, previous)
                    and getattr(self._host, "_panel", None) is None)

        _, _, pack = self._read_exact(task, picked_bytes, ready)
        chosen = set(selected)
        ordered = tuple(e["id"] for e in pack["payload"]["entries"] if e["id"] in chosen)
        if len(ordered) != len(selected):
            raise ValueError("片段不属于当前已审校且保留的私用包。")
        candidate = MaterialCandidate(self, task, ordered, picked_bytes)
        if not ready():
            raise ValueError("本次选择已失效，其他会话未被覆盖。")
        # No callbacks from final ownership check to publication.
        self._epoch = object()
        self._candidate = candidate
        return candidate

    def _read_candidate(self, candidate):
        epoch = self._epoch
        if get_ident() != self._thread or candidate is not self._candidate or self._reading:
            raise ValueError("候选已失效或正在读取，请重新确认。")
        self._reading = True
        try:
            return self._read_exact(candidate.task, candidate._data,
                lambda: self._scope(candidate.task, epoch, candidate))
        except Exception:
            # Latch failure for this round only; never revive it after A/B/A or
            # clobber a newer confirmation made by a reentrant callback.
            self.revoke(candidate)
            raise
        finally:
            self._reading = False

    def _active(self, candidate):
        try:
            self._read_candidate(candidate)
            return True
        except Exception:
            return False

    def resolve(self, picked_bytes):
        """nav01 compatible result, without installing its shared navigation."""
        candidate = self._candidate
        if (candidate is None or type(picked_bytes) is not bytes
                or picked_bytes != candidate._data or not candidate.active()):
            return None
        return {"host": self._host, "entry_ids": candidate.entry_ids,
                "active": candidate.active, "read_job": candidate.read_job,
                "read_bytes": candidate.read_bytes}

    def revoke(self, candidate):
        """Exact-generation cancellation, after normal leave/save and scrub.

        For source withdrawal, revoke first (prevent writes), then let the host
        salvage its owner's pending draft. Never call discard_recovery here.
        """
        if get_ident() != self._thread or candidate is None or self._candidate is not candidate:
            return False
        self._candidate = None
        self._epoch = object()
        return True

    def close(self):
        """Retire this provider after host cleanup; never clear any host state."""
        if get_ident() != self._thread:
            raise ValueError("候选操作须在创建它的界面线程执行。")
        self._enabled = False
        self._candidate = None
        self._epoch = object()
