"""Backup work with a connection owned and closed by its worker thread."""
from __future__ import annotations
import asyncio
from dataclasses import dataclass
from threading import Event

from .domain import StudyStore


class BackupCancelled(Exception):
    pass


@dataclass(frozen=True)
class BackupResult:
    value: object
    committed: bool = False


class BackupJob:
    def __init__(self, action, data_dir, zone, data=None, options=None):
        if action not in {'export', 'previous', 'inspect', 'restore', 'convert', 'export_scoped', 'clean_history'}:
            raise ValueError('Unknown backup operation')
        if action in {'inspect', 'restore', 'convert'} and not isinstance(data, bytes):
            raise TypeError('The selected backup must be immutable bytes')
        self.action, self.data_dir, self.zone, self.data, self.options = action, data_dir, zone, data, options
        self.cancelled = Event()
        self.committed = None

    def cancel(self):
        self.cancelled.set()

    def check(self):
        if self.cancelled.is_set():
            raise BackupCancelled()

    def _did_commit(self, value):
        self.committed = value

    def _run(self):
        self.check()
        from . import progress_backup

        try:
            with StudyStore(self.data_dir, time_zone=self.zone) as store:
                self.check()
                if self.action == 'restore':
                    value = progress_backup.import_backup(store, self.data,
                        cancel_check=self.check, on_committed=self._did_commit)
                elif self.action == 'convert':
                    value = progress_backup.convert_legacy_backup(store, self.data,
                        cancel_check=self.check)
                elif self.action == 'inspect':
                    value = store.inspect_backup(self.data, cancel_check=self.check)
                elif self.action == 'previous':
                    value = store.previous_backup()
                    if value is not None and progress_backup.is_legacy_backup(value):
                        value = progress_backup.convert_legacy_backup(store, value,
                            cancel_check=self.check)
                elif self.action == 'export_scoped':
                    value = store.export_scoped_records(self.options, cancel_check=self.check)
                elif self.action == 'clean_history':
                    value = store.clean_learning_history(self.options, cancel_check=self.check)
                    if isinstance(value, dict) and value.get('cleaned'):
                        self._did_commit(value)
                else:
                    value = store.export_backup(cancel_check=self.check)
                if self.committed is None:
                    self.check()
                return BackupResult(value, self.committed is not None)
        except Exception:
            if self.committed is not None:
                # Reopening on the UI thread reloads all derived state. Never
                # label a completed transaction as a cancelled/failed restore.
                return BackupResult(self.committed, True)
            raise

    async def run(self):
        task = asyncio.create_task(asyncio.to_thread(self._run))
        while True:
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                # Cancelling an await does not stop a Python thread. Keep the
                # UI write barrier until rollback/commit and connection close.
                self.cancel()
                if task.done():
                    return task.result()


def verify_recovery_copy(path, original, check):
    # Bounded reads after close and publication, still inside the write barrier.
    check()
    if not original:
        raise ValueError("保护副本为空，已停止恢复。")
    with path.open("rb") as saved:
        expected = memoryview(original)
        for start in range(0, len(original), 262144):
            check()
            block = expected[start:start + 262144]
            if saved.read(len(block)) != block:
                raise ValueError("恢复前的保护副本与当前记录不一致，已停止恢复。")
        if saved.read(1):
            raise ValueError("恢复前的保护副本长度不符，已停止恢复。")
    check()
