"""Explicit, single-operation host handoff. No executor, polling or app hooks."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import os
from threading import Event, Lock, get_ident
from uuid import uuid4

from .local_pack import read_local
from .private_identity import validate_identity
from .production import encoded, fields


class _Gate:
    """Cooperative lifetime exclusion, separate from the short ledger write lock."""
    def __init__(self, registry):
        self.location = registry._location
        self.path = self.location._root / "material-handoff.lock"
        self.data = encoded({"format": "private-handoff-gate-v1", "holder": uuid4().hex})
        self.stream, self.identity = None, None

    def acquire(self):
        if self.stream is not None:
            self.check()
            return
        if self.identity is not None:
            raise ValueError("原交接占用尚未清理，不能重新取得占用。")
        self.location._safe_file(self.path)
        self.location._root_ok(create=True)
        stream = self.path.open("xb")  # No waiting, stealing or timestamp-based recovery.
        self.stream = stream
        stat = os.fstat(stream.fileno())
        self.identity = stat.st_dev, stat.st_ino
        stream.write(self.data)
        stream.flush()
        os.fsync(stream.fileno())
        self.check()

    def check(self):
        if self.stream is None or self.stream.closed:
            raise ValueError("交接占用已经失效。")
        self._verify_file()

    def _verify_file(self):
        self.location._safe_file(self.path)
        stat = self.path.stat()
        with self.path.open("rb") as source:
            content = source.read(len(self.data) + 1)
        if (stat.st_dev, stat.st_ino) != self.identity or content != self.data:
            raise ValueError("交接占用已被替换，未触碰其他占用。")

    def release(self):
        self._verify_file()
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        self._verify_file()
        self.path.unlink()
        self.identity = None  # Keep ownership through close/unlink failures for guarded cleanup retry.


@dataclass(frozen=True)
class ReopenAttempt:
    operation_id: str
    revision: int
    nonce: str


class WorkPort:
    """Worker-facing claim/cancellation only; no completion-report authority."""
    def __init__(self, owner):
        self._owner = owner

    @property
    def operation_id(self):
        return self._owner.operation_id

    @property
    def launch_id(self):
        return self._owner._permit.launch_id

    def cancelled(self):
        return self._owner._cancel.is_set()

    def claim(self):
        return self._owner._claim()


def prepare_private_handoff(registry, expected, kind, *, post_to_owner, guard, enabled=False):
    """No side effects unless explicitly enabled; no implicit job launch."""
    if enabled is not True:
        return None
    return PrivateHandoff(registry, expected, kind, post_to_owner=post_to_owner, guard=guard)


class PrivateHandoff:
    """One host-owned operation, retained independently of any UI page.

    schedule(port, on_stopped) supplies work to a host executor. The supervisor,
    NOT the worker itself, reports actual operation-thread stop and connection
    closure. A Future cancellation/exception is never completion evidence.
    """
    def __init__(self, registry, expected, kind, *, post_to_owner, guard):
        if not callable(post_to_owner) or not callable(guard):
            raise ValueError("交接需要明确的宿主派送与守卫。")
        self.registry, self._post, self._host_guard = registry, post_to_owner, guard
        self._owner, self._epoch = get_ident(), 0
        self._mutex, self._cancel = Lock(), Event()
        self._gate = _Gate(registry)
        self._permit, self._opening = None, None
        self._attempted = self._scheduled = self._claimed = self._claim_seen = False
        self._detached = self._conflict = self._processing = self._settled = False
        self._opening_busy = self._sealed = False
        self._outcome, self._stopped = "unknown", False
        self._serial, self._applied = 0, ("unknown", False, False)
        self._launch_error = self._post_failed = False
        try:
            self._gate.acquire()
            self._record = registry.begin(expected, kind, guard=lambda: self._guard(0))
        except BaseException:
            # No executor has been called; release only an intact owned gate.
            if self._gate.stream is not None:
                try:
                    self._gate.release()
                except (ValueError, OSError):
                    if self._gate.stream is not None:
                        self._gate.stream.close()
            raise
        self.operation_id = self._record["payload"]["operation"]["operation_id"]

    def _thread(self):
        if get_ident() != self._owner:
            raise RuntimeError("宿主交接应在创建线程处理；监督回执须派送回该线程。")

    def _guard(self, epoch):
        if epoch != self._epoch:
            return False
        self._gate.check()
        allowed = self._host_guard() is True
        self._gate.check()
        return allowed and epoch == self._epoch

    def _notify(self):
        try:
            self._post(self.drain)
        except Exception:
            # Retain facts. Explicit owner drain/reopen may retry; no timer/poll.
            with self._mutex:
                self._post_failed = True

    def _claim(self):
        # Called by worker. No UI callbacks or thread-owned registry methods.
        with self._mutex:
            if (self._claim_seen or not self._scheduled or self._cancel.is_set()
                    or self._stopped or self._conflict):
                return None
            self._claim_seen = True
            try:
                self._gate.check()
                self.registry._location._safe_file(self.registry._path)
                if self.registry._path.with_name(self.registry._path.name + ".lock").exists():
                    return None
                current = read_local(self.registry._path, validator=validate_identity)
                if (current != self._record or current["payload"]["state"] != "pending"
                        or current["payload"]["operation"]["operation_id"] != self.operation_id):
                    return None
            except (ValueError, OSError):
                return None
            self._claimed = True
            return self._permit

    def launch(self, schedule):
        self._thread()
        with self._mutex:
            if self._attempted or self._cancel.is_set() or self._detached or self._stopped:
                raise ValueError("本次交接不可再次启动。")
            self._attempted = True
        epoch = self._epoch
        try:
            self._permit = self.registry.take_start_permission(self._record, guard=lambda: self._guard(epoch))
            with self._mutex:
                if self._cancel.is_set() or self._detached or epoch != self._epoch:
                    raise ValueError("启动授权已撤销。")
                self._scheduled = True  # Set before calling arbitrary scheduler code.
            schedule(WorkPort(self), self._supervisor_report)
        except Exception:
            with self._mutex:
                self._launch_error = True
                self._cancel.set()
                if not self._scheduled:
                    self._outcome, self._stopped = "rolled_back", True
                # A synchronous valid terminal report must not be downgraded.
                self._serial += 1
            self.drain()
            return False
        return True

    def _supervisor_report(self, report):
        """Only a supervisor after observing thread exit may assert both flags."""
        fields(report, "operation_id launch_id outcome thread_stopped connections_closed")
        if (report["outcome"] not in ("unknown", "committed", "rolled_back")
                or type(report["thread_stopped"]) is not bool or type(report["connections_closed"]) is not bool):
            raise ValueError("监督回执缺少明确事实。")
        with self._mutex:
            if (self._permit is None or report["operation_id"] != self.operation_id
                    or report["launch_id"] != self._permit.launch_id):
                return False
            if self._settled or self._sealed:
                return False
            previous = self._outcome, self._stopped, self._conflict
            outcome = report["outcome"]
            if (outcome == "committed" and not self._claimed or self._outcome != "unknown"
                    and outcome not in ("unknown", self._outcome)):
                self._conflict = True
                self._cancel.set()
            else:
                if outcome != "unknown":
                    self._outcome = outcome
                # Both facts must be true in the SAME receipt. Earlier closure
                # while a thread was running cannot be reused after it reopens.
                self._stopped |= report["thread_stopped"] and report["connections_closed"]
            changed = previous != (self._outcome, self._stopped, self._conflict)
            if changed:
                self._serial += 1
        if changed:
            self._notify()
        return True

    def cancel(self):
        self._thread()
        with self._mutex:
            self._cancel.set()
            if not self._scheduled:
                # We own the only path that can call schedule. It has not run.
                self._outcome, self._stopped = "rolled_back", True
            self._serial += 1
        self.drain()

    def revoke(self):
        self._thread()
        self._epoch += 1
        self._opening = None
        self.registry.revoke()
        self.cancel()

    def detach(self):
        self._thread()
        self._detached = True
        self.revoke()  # UI departure requests cancellation, never proves exit.

    def _release_receipted_gate(self):
        # Cleanup is separate from persisting facts: retrying delivery must not
        # strand an owned gate after a duplicate receipt or abandoned reopen.
        if self._opening is not None or self._opening_busy or self._processing:
            return False
        with self._mutex:
            facts = self._outcome, self._stopped, self._conflict
            if not self._stopped or self._conflict or (not self._settled and self._applied != facts):
                return False
            try:
                if self.registry.snapshot() != self._record:
                    return False
                if self._gate.identity is not None:
                    self._gate.release()
                return not self._gate.path.exists()
            except (ValueError, OSError):
                return False

    def drain(self):
        """Explicit/event-driven owner delivery; retained facts survive post failure."""
        self._thread()
        if self._processing or self._opening_busy:
            return False
        if self._settled:
            return self._release_receipted_gate()
        with self._mutex:
            serial, outcome, stopped, conflict = self._serial, self._outcome, self._stopped, self._conflict
        if self._applied == (outcome, stopped, conflict) and not (
                self._launch_error and self._record["payload"]["state"] == "pending"):
            if stopped:
                self._release_receipted_gate()
            return not conflict
        self._processing = True
        epoch = self._epoch
        try:
            self._gate.acquire()
            if conflict:
                self._record = self.registry.quarantine(self._record, guard=lambda: self._guard(epoch))
                self._applied = outcome, stopped, conflict
                return False  # Conflicting supervision never releases a live gate.
            value = {"operation_id": self.operation_id, "outcome": outcome,
                     "worker_exited": stopped, "database_ready": False}
            self._record = self.registry.observe(self._record, value, guard=lambda: self._guard(epoch))
            self._applied = outcome, stopped, conflict
            with self._mutex:
                unchanged = self._serial == serial and not self._conflict
            return unchanged
        except (ValueError, OSError):
            return False  # Original ledger/gate and in-memory facts remain for inspection/retry.
        finally:
            self._processing = False
            self._release_receipted_gate()  # Durable exit fact before exclusion is removed.

    def begin_reopen(self):
        self._thread()
        if self._opening_busy:
            raise ValueError("重开检查尚未返回，不可重入签发。")
        self._opening = None
        self.drain()
        with self._mutex:
            ready = (self._stopped and self._outcome != "unknown" and not self._conflict
                     and self._applied == (self._outcome, self._stopped, self._conflict))
        if not ready or self._detached or self._settled or self._record["payload"]["state"] != "blocked":
            raise ValueError("尚无可用于重开的确定终态。")
        self._opening_busy = True
        try:
            self._gate.acquire()
            epoch = self._epoch
            if not self._guard(epoch) or self._detached or self.registry.snapshot() != self._record:
                raise ValueError("重开前交接已经变化。")
            self._opening = ReopenAttempt(self.operation_id, self._record["payload"]["revision"], uuid4().hex)
            return self._opening
        finally:
            self._opening_busy = False
            self._release_receipted_gate()

    def confirm_reopen(self, attempt, *, database_ready):
        """Fresh owner check for the store corresponding to this terminal outcome."""
        self._thread()
        if self._opening_busy:
            raise ValueError("重开检查尚未返回，不可重入确认。")
        current, self._opening = self._opening, None
        if attempt is not current or current is None or self._detached or self._settled:
            self._release_receipted_gate()
            raise ValueError("该重开回执已失效。")
        self._opening_busy = True
        try:
            epoch = self._epoch
            if not self._guard(epoch) or not callable(database_ready) or database_ready(attempt) is not True:
                return False
            if not self._guard(epoch) or self._detached or attempt.revision != self._record["payload"]["revision"]:
                return False
            with self._mutex:
                if (not self._stopped or self._conflict or self._outcome == "unknown"
                        or self._applied != (self._outcome, self._stopped, self._conflict)):
                    return False
                # Linearization point: freeze accepted supervision, before CAS.
                # Later reports return False, including synchronous callbacks.
                # Never hold this mutex while invoking a caller's guard.
                self._sealed = True
                outcome = self._outcome
            self._record = self.registry.observe(self._record, {"operation_id": self.operation_id,
                "outcome": outcome, "worker_exited": True, "database_ready": True}, guard=lambda: self._guard(epoch))
            with self._mutex:
                self._settled = True
            return True  # Identity still requires a fresh registry begin_open/confirm_open.
        finally:
            with self._mutex:
                self._sealed = False
            self._opening_busy = False
            self._release_receipted_gate()

    def status(self):
        self._thread()
        with self._mutex:
            return {"operation_id": self.operation_id, "scheduled": self._scheduled, "claimed": self._claimed,
                "cancel_requested": self._cancel.is_set(), "worker_stopped": self._stopped,
                "outcome": self._outcome, "conflict": self._conflict, "detached": self._detached,
                "settled": self._settled, "launch_error": self._launch_error, "post_failed": self._post_failed,
                "record": deepcopy(self._record)}
