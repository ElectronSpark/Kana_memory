from pathlib import Path
import json
import os
import signal
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def stage(monkeypatch):
    from kanamemory import backup_stage
    return backup_stage


@pytest.mark.parametrize("data", [b"PK\x03\x04", b"{}\n"], ids=["zip", "stream"])
def test_initial_table_failure_immediately_releases_stage_and_connection(tmp_path, monkeypatch, data):
    from kanamemory import record_transport as transport

    class FullDisk(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql.startswith("CREATE TABLE row_data"):
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args, **kwargs)

    connect = sqlite3.connect
    connections = []

    def open_stage(*args, **kwargs):
        db = connect(*args, **kwargs, factory=FullDisk)
        connections.append(db)
        return db

    monkeypatch.setattr(transport.sqlite3, "connect", open_stage)
    with pytest.raises(sqlite3.OperationalError, match="disk is full") as failure:
        transport.decode(data, SimpleNamespace(data_dir=tmp_path), outer_limit=1024)
    # The exception's traceback still owns the staging tables. Cleanup must not depend on GC.
    assert failure.value.__traceback__ is not None and len(connections) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connections[0].execute("SELECT 1")
    assert not list(tmp_path.glob(".backup-stage-*"))


def abandoned(stage, folder):
    owner=stage.StageOwner(folder)
    (owner.path/'stage.sqlite3').write_bytes(b'synthetic stage')
    stage._release(owner.handle)
    owner.handle=None
    return owner.path


def deep_directory(tmp_path):
    # progress.sqlite3 fits, but both a staging journal and a rollback ZIP exceed MAX_PATH.
    root = tmp_path.resolve()
    return root / ("資料#%" + "x" * max(1, 211 - len(str(root).encode("utf-16-le")) // 2))


def test_deep_learner_directory_round_trips_and_preserves_failed_import(tmp_path, stage):
    from kanamemory.domain import StudyStore

    with StudyStore(deep_directory(tmp_path)) as store:
        store.set_setting("sample", "original")
        archive = store.export_backup()
        store.set_setting("sample", "later")
        root = stage.private_directory(store.data_dir)
        assert root.samefile(store.data_dir)
        # Only Windows needs (and gets) the extended form; elsewhere the directory is used as it is.
        assert str(root).startswith("\\\\?\\") if os.name == "nt" else root == store.data_dir
        assert stage.private_directory(root) == root
        before = tuple(store._db.iterdump())
        assert store.inspect_backup(archive)["sessions"] == 0
        with pytest.raises(ValueError):
            store.import_backup(archive[:70])
        assert tuple(store._db.iterdump()) == before
        assert store.previous_backup() is None
        assert not list(root.glob(".backup-stage-*"))

        restored = store.import_backup(archive)
        assert store.get_setting("sample") == "original"
        undo = store.previous_backup()
        assert undo and Path(restored["rollback_path"]).read_bytes() == undo
        store.import_backup(undo)
        assert store.get_setting("sample") == "later"
        assert not list(root.glob(".backup-stage-*"))
        assert not list(root.glob(".learning-*.tmp"))


def test_deep_stage_recovery_still_requires_lock_and_known_files(tmp_path, stage):
    directory = deep_directory(tmp_path)
    directory.mkdir()
    live = stage.StageOwner(directory)
    try:
        orphan = abandoned(stage, directory)
        assert live.path.parent.samefile(directory)
        extra = orphan / "unrecognized"
        extra.write_bytes(b"keep")
        result = stage.reclaim_orphans(directory)
        assert result["busy"] == result["unrecognized"] == 1
        assert extra.read_bytes() == b"keep"
        extra.unlink()
        assert stage.reclaim_orphans(directory)["reclaimed"] == 1
        assert not orphan.exists() and live.path.exists()
    finally:
        live.cleanup()
    assert not live.path.exists()


def child_stage(folder):
    code="""import json,os,sys
from kanamemory.backup_stage import StageOwner
owner=StageOwner(sys.argv[1])
(owner.path/'stage.sqlite3').write_bytes(b'synthetic child' * 1000)
print(json.dumps({'pid':os.getpid(),'path':str(owner.path)}),flush=True)
sys.stdin.readline()
owner.cleanup()
"""
    process=subprocess.Popen([sys.executable,'-X','utf8','-c',code,str(folder)],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
        env={**os.environ,'PYTHONPATH':os.pathsep.join(sys.path)},
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    state=json.loads(process.stdout.readline())
    return process,state


def test_actual_other_process_lock_is_preserved_then_kill_is_reclaimed(tmp_path,stage):
    process,state=child_stage(tmp_path)
    path=Path(state['path'])
    try:
        assert stage.reclaim_orphans(tmp_path)['busy']==1
        assert path.exists() and (path/'stage.sqlite3').exists()
        # Kill only the exact child PID returned by our just-spawned helper;
        # venv launchers can have a different parent PID on Windows.
        os.kill(state['pid'],signal.SIGTERM)
        process.wait(timeout=30)
        assert path.exists()
        assert stage.reclaim_orphans(tmp_path)['reclaimed']==1
        assert not path.exists()
    finally:
        if process.poll() is None:
            process.communicate('close\n',timeout=30)
        process.stdin.close();process.stdout.close();process.stderr.close()


def test_new_stage_reclaims_orphan_but_preserves_other_live_owner(tmp_path,stage):
    orphan=abandoned(stage,tmp_path)
    active=stage.StageOwner(tmp_path)
    assert not orphan.exists()
    (active.path/'stage.sqlite3').write_bytes(b'active')
    other=stage.StageOwner(tmp_path)
    assert active.path.exists() and other.path.exists()
    other.cleanup();active.cleanup()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('fault',['unknown_file','unknown_directory','no_marker','bad_token','bool_version','invalid_json','wrong_lock_size'])
def test_unrecognized_directory_is_never_deleted(tmp_path,stage,fault):
    path=abandoned(stage,tmp_path)
    if fault=='unknown_file':(path/'keep.txt').write_text('keep')
    elif fault=='unknown_directory':(path/'other').mkdir()
    elif fault=='no_marker':(path/stage.MARKER).unlink()
    elif fault in {'bad_token','bool_version'}:
        marker=json.loads((path/stage.MARKER).read_text())
        marker['token' if fault=='bad_token' else 'version']='0'*32 if fault=='bad_token' else True
        (path/stage.MARKER).write_text(json.dumps(marker))
    elif fault=='invalid_json':(path/stage.MARKER).write_text('broken')
    elif fault=='wrong_lock_size':(path/stage.LOCK).write_bytes(b'two')
    before={entry.name for entry in path.iterdir()}
    assert stage.reclaim_orphans(tmp_path)['unrecognized']==1
    assert path.exists() and {entry.name for entry in path.iterdir()}==before
    assert (path/'stage.sqlite3').read_bytes()==b'synthetic stage'


def test_hardlinked_database_is_not_removed(tmp_path,stage):
    path=abandoned(stage,tmp_path)
    original=tmp_path/'outside.sqlite3'
    original.write_bytes(b'outside sentinel')
    (path/'stage.sqlite3').unlink()
    os.link(original,path/'stage.sqlite3')
    assert stage.reclaim_orphans(tmp_path)['unrecognized']==1
    assert original.read_bytes()==b'outside sentinel' and path.exists()


@pytest.mark.parametrize('kind',['directory','database'])
def test_symbolic_links_are_not_followed(tmp_path,stage,kind):
    path=abandoned(stage,tmp_path)
    outside=tmp_path/'outside'
    outside.mkdir()
    (outside/'keep').write_bytes(b'keep')
    try:
        if kind=='database':
            (path/'stage.sqlite3').unlink()
            os.symlink(outside/'keep',path/'stage.sqlite3')
        else:
            target=tmp_path/(path.name+'target')
            path.rename(target)
            os.symlink(target,path,target_is_directory=True)
    except OSError as exc:
        pytest.skip('Host cannot create symlinks: '+str(exc))
    assert stage.reclaim_orphans(tmp_path)['reclaimed']==0
    assert path.exists() and (outside/'keep').read_bytes()==b'keep'


def test_delete_failure_keeps_owner_marker_for_safe_retry(tmp_path,stage,monkeypatch):
    owner=stage.StageOwner(tmp_path)
    (owner.path/'stage.sqlite3').write_bytes(b'synthetic stage')
    original=Path.unlink
    def fail(path,*args,**kwargs):
        if path==owner.path/'stage.sqlite3':raise PermissionError('temporary failure')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'unlink',fail)
    owner.cleanup()
    assert owner.path.exists() and (owner.path/stage.MARKER).exists()
    monkeypatch.setattr(Path,'unlink',original)
    assert stage.reclaim_orphans(tmp_path)['reclaimed']==1
    assert not owner.path.exists()


def test_process_exit_during_live_restore_preserves_original_and_retry(tmp_path):
    from kanamemory.domain import StudyStore

    live = tmp_path / "live"
    source_file = tmp_path / "synthetic-source.zip"
    with StudyStore(tmp_path / "source") as source:
        source.set_setting("replacement", True)
        source_file.write_bytes(source.export_backup())
    with StudyStore(live) as target:
        target.set_setting("original", "keep")
        before = tuple(target._db.iterdump())

    code = """
import os
from pathlib import Path
import sys
from kanamemory import progress_backup
from kanamemory.domain import StudyStore

with StudyStore(Path(sys.argv[1])) as store:
    def interrupt():
        if store._db.in_transaction and store.get_setting("original") is None:
            assert list(store.data_dir.glob("learning-before-restore-*.zip"))
            os._exit(81)
    progress_backup.import_backup(store, Path(sys.argv[2]).read_bytes(), cancel_check=interrupt)
"""
    exited = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(live), str(source_file)],
                            capture_output=True, text=True, timeout=30,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert exited.returncode == 81, exited.stderr
    with StudyStore(live) as target:
        assert tuple(target._db.iterdump()) == before
        assert target.get_setting("replacement") is None
        assert target.inspect_backup(target.previous_backup())["sessions"] == 0
        target.import_backup(source_file.read_bytes())
        assert target.get_setting("replacement") is True
        assert not list(live.glob(".backup-stage-*"))


def test_arbitrary_prefixed_and_parent_directories_are_untouched(tmp_path,stage):
    unknown=tmp_path/'.backup-stage-not-owned'
    unknown.mkdir();(unknown/'user.txt').write_text('keep')
    nested=tmp_path/'child';nested.mkdir()
    owner=stage.StageOwner(nested)
    assert stage.reclaim_orphans(tmp_path)['reclaimed']==0
    assert unknown.exists() and owner.path.exists()
    owner.cleanup()
