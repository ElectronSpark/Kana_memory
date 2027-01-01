"""Opt-in private identity ledger. No learner DB, navigation, worker or defaults.

Receipts come from a trusted lifecycle host; this cannot inspect a database's
owner or prove a thread has stopped. No receipt is inferred from cancellation.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import re
from threading import get_ident
from uuid import uuid4

from .checkpoint_store import PrivateCheckpointStore
from .local_pack import LocalWriteCommittedError, LocalWriteConflictError, read_local, write_local
from .production import encoded, fields, fingerprint

FORMAT = "kanamemory-private-identity"
KINDS = ("create", "import", "clear", "cleanup", "replace")
OUTCOMES = ("unknown", "committed", "rolled_back")


def _uuid(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", value) is None:
        raise ValueError("私有身份标识无效。")
    return value


def validate_identity(value):
    encoded(value)
    fields(value, "payload sha256")
    p = value["payload"]
    fields(p, "format version revision state scope_id operation reason")
    if (p["format"] != FORMAT or type(p["version"]) is not int or p["version"] != 1
            or type(p["revision"]) is not int or not 1 <= p["revision"] <= 10**12
            or p["state"] not in ("active", "pending", "blocked") or value["sha256"] != fingerprint(p)):
        raise ValueError("私有身份登记版本或完整性无效。")
    op = p["operation"]
    fields(op, "operation_id kind previous_scope_id candidate_scope_id outcome")
    _uuid(op["operation_id"])
    _uuid(op["candidate_scope_id"])
    if op["previous_scope_id"] is not None:
        _uuid(op["previous_scope_id"])
    if (op["kind"] not in KINDS or op["outcome"] not in OUTCOMES
            or (op["previous_scope_id"] is None) != (op["kind"] == "create")
            or op["candidate_scope_id"] == op["previous_scope_id"]):
        raise ValueError("私有身份交接记录无效。")
    if p["state"] == "active":
        target = op["candidate_scope_id"] if op["outcome"] == "committed" else op["previous_scope_id"]
        if op["outcome"] == "unknown" or target is None or p["scope_id"] != target or p["reason"] is not None:
            raise ValueError("活动身份缺少确认的交接结果。")
    elif p["scope_id"] is not None or (p["state"] == "pending" and
            (op["outcome"] != "unknown" or p["reason"] is not None)) or (p["state"] == "blocked" and
            p["reason"] not in ("evidence_incomplete", "unverified_database")):
        raise ValueError("未决登记不能提供活动身份。")
    return deepcopy(value)


@dataclass(frozen=True)
class StartPermit:
    operation_id: str
    revision: int
    launch_id: str


@dataclass(frozen=True)
class OpenAttempt:
    opening_id: str
    scope_id: str
    revision: int


class PrivateIdentityRegistry:
    """Explicit private root only; all methods run on the constructing thread.

    Successful prepare/begin yields a pending snapshot, not a usable identity.
    Only that instance may consume its one-shot start permit. A cold instance
    can inspect the ledger or receive trusted outcome evidence, never relaunch.
    """
    def __init__(self, private_root):
        # Reuse the existing private path/reparse/hardlink/long-path boundary.
        # No checkpoint is read or created by this location helper.
        self._location = PrivateCheckpointStore(private_root, "identity-location-only")
        self._path = self._location._root / "material-identity-v1.json"
        self._owner, self._busy, self._epoch = get_ident(), False, 0
        self._start, self._opening, self._grant = None, None, None

    def _thread(self):
        if get_ident() != self._owner:
            raise RuntimeError("身份交接须由创建它的宿主线程处理。")

    def _read(self):
        self._location._safe_file(self._path)
        try:
            return read_local(self._path, validator=validate_identity)
        except FileNotFoundError:
            return None

    def snapshot(self):
        self._thread()
        return self._read()

    def revoke(self):
        self._thread()
        self._epoch += 1
        self._grant, self._opening, self._start = None, None, None

    def _guard(self, guard, epoch):
        if epoch != self._epoch:
            raise ValueError("本次宿主授权已撤销。")
        self._location._safe_file(self._path)
        result = callable(guard) and guard() is True
        self._location._safe_file(self._path)
        if not result or epoch != self._epoch:
            raise ValueError("宿主交接守卫已失效。")

    def _current(self, expected):
        expected = validate_identity(expected) if expected is not None else None
        if self._read() != expected:
            raise LocalWriteConflictError("身份登记已变化，未覆盖。")
        return expected

    def _commit(self, expected, payload, guard):
        self._thread()
        self.revoke()
        epoch = self._epoch
        if self._busy:
            raise ValueError("身份交接正在处理中。")
        self._busy = True
        try:
            value = validate_identity({"payload": payload, "sha256": fingerprint(payload)})
            self._guard(guard, epoch)
            self._current(expected)
            self._location._root_ok(create=True)
            def committed_guard():
                self._guard(guard, epoch)
                return True
            try:
                write_local(self._path, value, validator=validate_identity,
                    expected_sha256=fingerprint(expected) if expected is not None else None,
                    commit_guard=committed_guard)
            except LocalWriteCommittedError:
                # Keep the lock for explicit inspection. Never retry the job.
                self._guard(guard, epoch)
                if self._read() != value:
                    raise
            self._guard(guard, epoch)
            if self._read() != value:
                raise LocalWriteConflictError("身份登记提交后已变化。")
            return value
        finally:
            self._busy = False

    def _begin(self, expected, kind, guard):
        self.revoke()
        if kind not in KINDS:
            raise ValueError("不支持的换库操作。")
        previous = validate_identity(expected)["payload"] if expected is not None else None
        if ((previous is None) != (kind == "create") or previous is not None and previous["state"] != "active"):
            raise ValueError("只能从活动登记开始新交接，新建不得覆盖原登记。")
        payload = {"format": FORMAT, "version": 1, "revision": previous["revision"] + 1 if previous else 1,
            "state": "pending", "scope_id": None, "reason": None,
            "operation": {"operation_id": uuid4().hex, "kind": kind,
                "previous_scope_id": previous["scope_id"] if previous else None,
                "candidate_scope_id": uuid4().hex, "outcome": "unknown"}}
        result = self._commit(expected, payload, guard)
        self._start = fingerprint(result)
        return result

    def prepare_new(self, *, guard):
        """Explicit creation only; host must establish a new-database context."""
        return self._begin(None, "create", guard)

    def begin(self, expected, kind, *, guard):
        if kind == "create":
            raise ValueError("新建须使用显式prepare_new。")
        return self._begin(expected, kind, guard)

    def take_start_permission(self, expected, *, guard):
        self._thread()
        epoch = self._epoch
        ticket, self._start = self._start, None  # Consumed even on failure; never retry a worker blindly.
        if self._busy or ticket is None or fingerprint(expected) != ticket:
            raise ValueError("没有本次调用方的一次性启动许可。")
        self._guard(guard, epoch)
        current = self._current(expected)["payload"]
        if current["state"] != "pending" or self._path.with_name(self._path.name + ".lock").exists():
            raise ValueError("该交接不能再次启动。")
        self._guard(guard, epoch)
        self._current(expected)
        return StartPermit(current["operation"]["operation_id"], current["revision"], uuid4().hex)

    def observe(self, expected, receipt, *, guard):
        """Trusted facts for this operation, not a cancellation/status guess.

        database_ready refers to the store AFTER this outcome, never the old
        store's pre-operation readiness. Unknown receipts cannot activate.
        """
        self.revoke()
        fields(receipt, "operation_id outcome worker_exited database_ready")
        _uuid(receipt["operation_id"])
        if (receipt["outcome"] not in OUTCOMES or type(receipt["worker_exited"]) is not bool
                or type(receipt["database_ready"]) is not bool):
            raise ValueError("交接回执缺少明确事实。")
        p = deepcopy(validate_identity(expected)["payload"])
        op = p["operation"]
        if (p["state"] == "active" or p["reason"] == "unverified_database"
                or receipt["operation_id"] != op["operation_id"]):
            raise ValueError("回执不属于当前可继续的交接。")
        outcome = receipt["outcome"]
        if op["outcome"] != "unknown" and outcome not in ("unknown", op["outcome"]):
            raise ValueError("回执与已确认的事务结果矛盾。")
        if outcome != "unknown":
            op["outcome"] = outcome
        p.update(revision=p["revision"] + 1, state="blocked", scope_id=None, reason="evidence_incomplete")
        if outcome != "unknown" and receipt["worker_exited"] and receipt["database_ready"]:
            target = op["candidate_scope_id"] if outcome == "committed" else op["previous_scope_id"]
            if target is not None:
                p.update(state="active", scope_id=target, reason=None)
        return self._commit(expected, p, guard)

    def quarantine(self, expected, *, guard):
        """Unknown database provenance: no automatic escape/old-scope adoption."""
        self.revoke()
        p = deepcopy(validate_identity(expected)["payload"])
        p.update(revision=p["revision"] + 1, state="blocked", scope_id=None, reason="unverified_database")
        return self._commit(expected, p, guard)

    def begin_open(self, expected, *, guard):
        self.revoke()
        epoch = self._epoch
        expected = validate_identity(expected)
        self._guard(guard, epoch)
        p = self._current(expected)["payload"]
        if self._busy or p["state"] != "active" or self._path.with_name(self._path.name + ".lock").exists():
            raise ValueError("身份未就绪，不能打开私包。")
        self._guard(guard, epoch)
        self._current(expected)
        self._opening = OpenAttempt(uuid4().hex, p["scope_id"], p["revision"])
        return self._opening

    def confirm_open(self, attempt, receipt, *, guard):
        self._thread()
        current, self._opening, self._grant = self._opening, None, None
        self._epoch += 1
        epoch = self._epoch
        fields(receipt, "opening_id scope_id revision database_present database_ready workers_quiescent controlled_open")
        if current is None or attempt is not current or self._busy:
            raise ValueError("这不是本次打开回执。")
        if (receipt["opening_id"] != attempt.opening_id or receipt["scope_id"] != attempt.scope_id
                or type(receipt["revision"]) is not int or receipt["revision"] != attempt.revision):
            raise ValueError("打开回执绑定不一致。")
        for key in ("database_present", "database_ready", "workers_quiescent", "controlled_open"):
            if receipt[key] is not True:
                return False
        self._guard(guard, epoch)
        value = self._read()
        if value is None or (value["payload"]["state"], value["payload"]["scope_id"], value["payload"]["revision"]) != (
                "active", attempt.scope_id, attempt.revision):
            raise ValueError("打开期间登记已变化。")
        self._guard(guard, epoch)
        self._current(value)
        if self._path.with_name(self._path.name + ".lock").exists():
            return False
        self._grant = fingerprint(value), attempt.scope_id
        return True

    def current_identity(self):
        self._thread()
        if self._grant is None:
            return None
        grant, self._grant = self._grant, None
        value = self._read()  # A corrupt/missing/changed ledger cannot reuse a cached grant.
        if (value is None or fingerprint(value) != grant[0] or value["payload"]["state"] != "active"
                or self._path.with_name(self._path.name + ".lock").exists()):
            return None
        self._grant = grant
        return grant[1], self._location._root
