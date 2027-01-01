from record_test_support import decode_current, encode_current
"""Preflight and cancellation cannot initialize optional AI learner tables."""
import json
import pytest

from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore
from kanamemory.tutor_memory import TutorMemoryStore


def dump(store):
    return tuple(store._db.iterdump())


def has_memory(store):
    return store._db.execute("SELECT 1 FROM sqlite_master WHERE name='tutor_memory_meta'").fetchone() is not None


def test_valid_inspection_and_invalid_import_leave_optional_schema_absent(tmp_path):
    with StudyStore(tmp_path/'source') as source, StudyStore(tmp_path/'target') as target:
        LearningStore(source)
        TutorMemoryStore(source).record_message('request-1', 'Prefer short explanations')
        payload = source.export_backup()
        before = dump(target)
        assert not has_memory(target)
        target.inspect_backup(payload)
        assert dump(target) == before and not has_memory(target)
        invalid = decode_current(payload)
        invalid['tables']['tutor_memory_meta'][0]['value'] = 'not-a-version'
        with pytest.raises(ValueError):
            target.import_backup(encode_current(invalid))
        assert dump(target) == before and not has_memory(target)
        assert target.previous_backup() is None


def test_cancel_after_schema_addition_rolls_back_tables_metadata_and_existing_rows(tmp_path):
    with StudyStore(tmp_path/'source') as source, StudyStore(tmp_path/'target') as target:
        LearningStore(source)
        TutorMemoryStore(source).record_message('request-1', 'Prefer short explanations')
        payload = source.export_backup()
        target.set_setting('keep-me', {'value': 123})
        before = dump(target)
        def cancel_when_created():
            if has_memory(target):
                raise InterruptedError('cancelled during transactional restore')
        from kanamemory.progress_backup import import_backup
        with pytest.raises(InterruptedError):
            import_backup(target, payload, cancel_check=cancel_when_created)
        assert dump(target) == before and not has_memory(target)


@pytest.mark.parametrize("operation", ["inspect", "export"])
def test_cancel_enters_row_processing_and_closes_staging(tmp_path, operation):
    from kanamemory import progress_backup

    with StudyStore(tmp_path) as store:
        for i in range(120):
            store.set_setting(f"entry_{i}", "long enough to be handled as recorded rows")
        data = store.export_backup()
        before = dump(store)
        calls = 0

        def cancel():
            nonlocal calls
            calls += 1
            if calls == 10:
                raise InterruptedError("interrupted while processing the backup")

        with pytest.raises(InterruptedError):
            if operation == "inspect":
                progress_backup.inspect_backup(store, data, cancel_check=cancel)
            else:
                progress_backup.export_backup(store, cancel_check=cancel)
        assert calls == 10 and dump(store) == before and not store._db.in_transaction
        assert not list(tmp_path.glob(".backup-stage-*"))


def test_low_space_writing_recovery_keeps_live_rows_and_previous_backup(tmp_path, monkeypatch):
    from errno import ENOSPC
    from pathlib import Path
    from kanamemory import backup_ui, progress_backup

    with StudyStore(tmp_path / "source") as source, StudyStore(tmp_path / "live") as target:
        source.set_setting("replacement", True)
        data = source.export_backup()
        target.set_setting("original", "keep")
        previous = target.data_dir / "learning-before-restore-old.zip"
        previous.write_bytes(target.export_backup())
        before = dump(target), previous.read_bytes()
        write = progress_backup.os.replace

        def full(staged, dest):
            if Path(dest).name.startswith("learning-before-restore-"):
                assert Path(staged).stat().st_size > 0
                raise OSError(ENOSPC, "synthetic disk full")
            return write(staged, dest)

        monkeypatch.setattr(progress_backup.os, "replace", full)
        with pytest.raises(OSError) as error:
            target.import_backup(data)
        assert "可用存储空间不足" in backup_ui._backup_error_message(error.value)
        assert (dump(target), previous.read_bytes()) == before
        assert list(target.data_dir.glob("learning-before-restore-*.zip")) == [previous]
        assert not list(target.data_dir.glob(".learning-*.tmp"))
        assert not list(target.data_dir.glob(".backup-stage-*"))


def test_storage_full_hint_survives_sqlite_validation_wrapper():
    import sqlite3
    from kanamemory.backup_ui import _backup_error_message

    disk_error = sqlite3.OperationalError("database or disk is full")
    disk_error.sqlite_errorcode = sqlite3.SQLITE_FULL
    error = ValueError("备份无效：数据损坏或不兼容。")
    error.__cause__ = disk_error
    assert _backup_error_message(error) == "可用存储空间不足。请释放空间后重试。"
