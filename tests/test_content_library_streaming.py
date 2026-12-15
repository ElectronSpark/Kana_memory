"""The streamed import of a library pack (design 08 section 16.10). Synthetic packs only.

The file is copied and hashed in blocks as it arrives, each member is read from the archive once and written to
its place while it is hashed, install moves the unpacked members instead of reading the archive again, and no
step holds the pack or a large member in memory. Four named limits, each with its own sentence. A failed or
interrupted import leaves the installed library as it was, also across an app start.
"""
import base64
import hashlib
import os
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import tracemalloc
import zipfile

import pytest

from kanamemory import content_library_rules as rules
from kanamemory import content_pack
from kanamemory import platform_android as bridge
from kanamemory import platform_desktop
from kanamemory.content_library_service import ContentLibraryService, PendingRegistryMirrorError
from kanamemory.domain import StudyStore
from kanamemory.learning_store import LearningStore
from support.content_library_support import CORE_ITEMS, build_core_resources, extension_namespaces, pack_bytes
from support.content_library_support import no_ambient_bundled_stamp  # noqa: F401  (autouse: no ambient stamp)

MIB = 1024 * 1024


class Interrupted(BaseException):
    """The process going away in the middle of the work (not an error anything may catch)."""


@pytest.fixture
def world(tmp_path, monkeypatch):
    resources = build_core_resources(tmp_path / "resources")
    root = tmp_path / "libraries"
    monkeypatch.setenv("KANAMEMORY_TEACHING_PACK", str(resources / "teaching_content.sqlite3"))
    monkeypatch.setenv("KANAMEMORY_LIBRARY_ROOT", str(root))
    content_pack.clear_cache()
    store = StudyStore(tmp_path / "learner", time_zone="UTC")
    LearningStore(store)
    service = ContentLibraryService(store, catalogue_ids=lambda: set(CORE_ITEMS), catalogue_fingerprints=lambda: {},
                                    learned_ids=lambda: set(), word_exists=lambda word_id: False)
    yield SimpleNamespace(store=store, service=service, root=root, tmp=tmp_path)
    store.close()
    content_pack.clear_cache()


def _stage(service, data, name="n3.kmlib", block=64 * 1024):
    """Through the platform's way: the file written into the staging block by block."""
    staging = service.open_staging(name)
    try:
        for start in range(0, len(data), block):
            staging.write(data[start:start + block])
    except BaseException:
        staging.discard()
        raise
    return service.stage_file(staging, registry=service.registry())


def _install(service, data, name="n3.kmlib"):
    return service.install(service.precheck_staged(_stage(service, data, name)))


def _incoming(root):
    return sorted(p.name for p in Path(root).iterdir() if p.name.startswith((".incoming-", ".new-")))


def _tree(folder):
    """path -> sha256 of every file under ``folder``."""
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(folder).rglob("*") if p.is_file()}


# ------------------------------------------------------------------ the limits


def test_four_named_limits_each_with_its_own_sentence():
    assert rules.MAX_PACK_BYTES == 512 * MIB and rules.MAX_FILE_BYTES == 400 * MIB
    assert rules.MAX_UNPACKED_BYTES == 1024 * MIB and rules.MAX_PACK_MEMBERS == 20000
    sentences = [rules.PACK_TOO_LARGE, rules.MEMBER_TOO_LARGE, rules.UNPACKED_TOO_LARGE, rules.TOO_MANY_MEMBERS]
    assert len(set(sentences)) == 4
    for sentence, number in zip(sentences, ("512 MiB", "400 MiB", "1024 MiB", "20000")):
        assert number in sentence


def test_a_file_over_the_pack_limit_is_refused_while_it_is_copied(world, monkeypatch):
    data = pack_bytes("author.n3", extension_namespaces())
    monkeypatch.setattr(rules, "MAX_PACK_BYTES", len(data) - 1)
    with pytest.raises(ValueError) as refused:
        _stage(world.service, data, block=1000)
    assert str(refused.value) == rules.PACK_TOO_LARGE and rules.learner_error(refused.value) == rules.PACK_TOO_LARGE
    assert _incoming(world.root) == []
    monkeypatch.setattr(rules, "MAX_PACK_BYTES", len(data))  # exactly at the limit: accepted
    world.service.discard(_stage(world.service, data))


@pytest.mark.parametrize("limit, value, sentence", [
    ("MAX_FILE_BYTES", 100, rules.MEMBER_TOO_LARGE),
    ("MAX_UNPACKED_BYTES", 150, rules.UNPACKED_TOO_LARGE),
    ("MAX_PACK_MEMBERS", 1, rules.TOO_MANY_MEMBERS),
])
def test_a_member_limit_refuses_before_anything_is_unpacked(world, monkeypatch, limit, value, sentence):
    data = pack_bytes("author.n3", extension_namespaces(), extra_files={"media/a.bin": b"x" * 120})
    monkeypatch.setattr(rules, limit, value)
    read = []
    monkeypatch.setattr(rules, "_hash_member", lambda *args, **kwargs: read.append(args) or (_ for _ in ()).throw(
        AssertionError("decompressed")))
    with pytest.raises(rules.ContentLibraryError) as refused:
        _stage(world.service, data)
    assert rules.learner_error(refused.value) == sentence and not read
    assert _incoming(world.root) == []


def test_the_manifest_s_own_table_is_held_to_the_same_limits():
    files = {"NOTICE.txt": {"bytes": 1, "sha256": "0" * 64}, "media/a.bin": {"bytes": rules.MAX_FILE_BYTES + 1,
                                                                            "sha256": "0" * 64}}
    with pytest.raises(rules.ContentLibraryError, match="Library file exceeds its size limit"):
        rules._file_table(files)
    many = {f"media/{n}.bin": {"bytes": rules.MAX_UNPACKED_BYTES // 3, "sha256": "0" * 64} for n in range(4)}
    with pytest.raises(rules.ContentLibraryError, match="Library members exceed their total size limit"):
        rules._file_table(many)


# ------------------------------------------------------------------ one pass over each member


def test_each_member_is_read_from_the_archive_once_and_install_moves_it(world, monkeypatch):
    data = pack_bytes("author.n3", extension_namespaces(), extra_files={"media/a.bin": os.urandom(5000)})
    opened = []
    real_open = zipfile.ZipFile.open

    def counted(self, name, *args, **kwargs):
        opened.append(getattr(name, "filename", name))
        return real_open(self, name, *args, **kwargs)
    monkeypatch.setattr(zipfile.ZipFile, "open", counted)
    staged = _stage(world.service, data)
    assert not (staged.staging / "pack.zip").exists()  # the archive goes once its members are out
    assert _tree(staged.unpacked).keys() == {rules.MANIFEST_FILE, *staged.manifest["files"]}
    inspection = world.service.precheck_staged(staged)
    entry = world.service.install(inspection)
    members = [name for name in opened if name != rules.MANIFEST_FILE]
    assert sorted(members) == sorted(staged.manifest["files"])  # each once, from staging to install
    installed = world.root / entry["path"]
    assert all(_tree(installed)[name] == info["sha256"] for name, info in staged.manifest["files"].items())
    assert not staged.staging.exists() and _incoming(world.root) == []


def test_a_member_changed_after_the_check_is_refused_at_install(world):
    inspection = world.service.precheck_staged(_stage(world.service, pack_bytes("author.n3", extension_namespaces())))
    (inspection.unpacked / rules.NOTICE_FILE).write_bytes(b"swapped after the check")
    with pytest.raises(rules.ContentLibraryError) as refused:
        world.service.install(inspection)
    assert rules.learner_error(refused.value) == rules.DAMAGED_PACK
    assert [e["library_id"] for e in world.service.registry()["libraries"]] == [rules.CORE_LIBRARY_ID]
    assert not inspection.staging.exists()


def test_no_step_holds_a_large_member_in_memory(world):
    """A 6 MiB member that does not compress: copying, checking and installing stay far below its size."""
    big = os.urandom(6 * MIB)
    path = world.tmp / "big.kmlib"
    path.write_bytes(pack_bytes("author.big", extension_namespaces(), extra_files={"media/big.bin": big}))
    del big
    service = world.service
    tracemalloc.start()
    try:
        staging = service.open_staging("big.kmlib")
        platform_desktop.copy_library_file(path, staging)
        inspection = service.precheck_staged(service.stage_file(staging, registry=service.registry()))
        service.install(inspection)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 3 * MIB, peak


# ------------------------------------------------------------------ interrupted: the installed library stays


def _installed_v1(world):
    entry = _install(world.service, pack_bytes("author.n3", extension_namespaces()))
    return entry, world.service.registry(), _tree(world.root / entry["path"])


def _v2():
    namespaces = extension_namespaces()
    namespaces["lesson"]["_ITEMS"]["grammar:ext:masu"] = dict(namespaces["lesson"]["_ITEMS"]["grammar:ext:masu"],
                                                              revision=2, meaning="动词敬体（修订）")
    return pack_bytes("author.n3", namespaces, version="20260201", extra_files={"media/a.bin": os.urandom(4096)})


def _untouched(world, entry, registry, tree):
    assert world.service.registry() == registry
    assert _tree(world.root / entry["path"]) == tree
    assert _incoming(world.root) == [] and sorted(p.name for p in (world.root / "author.n3").iterdir()) == [
        Path(entry["path"]).name]


def test_failed_registry_save_releases_only_the_unpublished_version(world, monkeypatch):
    entry, registry, tree = _installed_v1(world)
    service = world.service
    prior_mirror = (world.root / rules.MIRROR_FILE).read_bytes()
    inspection = service.precheck_staged(_stage(service, _v2()))
    prepared = service.prepare_install(inspection)
    with monkeypatch.context() as scope:
        def disk_full(*args):
            raise sqlite3.OperationalError("database or disk is full")
        scope.setattr(world.store, "set_setting", disk_full)
        with pytest.raises(sqlite3.OperationalError, match="full"):
            service.commit_install(prepared)
    assert not prepared.target.exists()
    assert (world.root / rules.MIRROR_FILE).read_bytes() == prior_mirror
    _untouched(world, entry, registry, tree)
    assert _install(service, _v2())["library_version"] == "20260201"


@pytest.mark.parametrize("callback", ["commit", "cancel"])
def test_late_callback_cannot_register_or_discard_a_new_import_reusing_the_path(world, callback):
    entry, registry, tree = _installed_v1(world)
    service = world.service
    mirror = (world.root / rules.MIRROR_FILE).read_bytes()
    data = _v2()
    first = service.prepare_install(service.precheck_staged(_stage(service, data)))
    # Simulate an interrupted cleanup before the worker's callback reaches the store thread.
    first.target.rename(world.tmp / "interrupted")
    second = service.prepare_install(service.precheck_staged(_stage(service, data)))
    assert first.target == second.target
    second_tree = _tree(second.target)
    if callback == "commit":
        with pytest.raises(ValueError, match="目录已失效"):
            service.commit_install(first)
    else:
        service.abandon_install(first)
    assert not first.inspection.staging.exists()
    assert service.registry() == registry and (world.root / rules.MIRROR_FILE).read_bytes() == mirror
    assert _tree(world.root / entry["path"]) == tree and _tree(second.target) == second_tree
    assert service.commit_install(second)["path"] == second.entry["path"]
    assert _tree(second.target) == second_tree and not _incoming(world.root)


def test_replaced_manifest_invalidates_a_pending_install_without_removing_the_other_files(world):
    entry, registry, tree = _installed_v1(world)
    service = world.service
    prepared = service.prepare_install(service.precheck_staged(_stage(service, _v2())))
    manifest = prepared.target / rules.MANIFEST_FILE
    original = world.tmp / "saved-manifest"
    manifest.rename(original)
    manifest.write_bytes(original.read_bytes())
    with pytest.raises(ValueError, match="目录已失效"):
        service.commit_install(prepared)
    assert manifest.read_bytes() == original.read_bytes()
    assert service.registry() == registry and _tree(world.root / entry["path"]) == tree
    assert _install(service, _v2())["path"] != prepared.entry["path"]


def test_late_commit_and_cancel_cannot_delete_registered_files(world):
    service = world.service
    _installed_v1(world)
    prepared = service.prepare_install(service.precheck_staged(_stage(service, _v2())))
    service.commit_install(prepared)
    tree = _tree(prepared.target)
    assert tree
    with pytest.raises(ValueError, match="安装已经结束"):
        service.commit_install(prepared)
    service.abandon_install(prepared)
    assert _tree(prepared.target) == tree
    assert rules.registry_entry(service.registry(), "author.n3")["path"] == prepared.entry["path"]


def test_mirror_failure_after_install_keeps_both_versions_for_restart(world, monkeypatch):
    entry, _, tree = _installed_v1(world)
    service = world.service
    prepared = service.prepare_install(service.precheck_staged(_stage(service, _v2())))
    with monkeypatch.context() as scope:
        def denied(*args):
            raise PermissionError("file locked")
        scope.setattr(service, "write_mirror", denied)
        with pytest.raises(PendingRegistryMirrorError, match="安装已保存"):
            service.commit_install(prepared)
    assert _tree(world.root / entry["path"]) == tree
    assert prepared.target.is_dir() and not prepared.inspection.staging.exists()
    content_pack.clear_cache()
    service.startup_sync()  # repair the stale mirror, preserving this process's loaded version
    assert rules.registry_entry(service.registry(), "author.n3")["state"] == "pending_restart"
    content_pack.clear_cache()
    service.startup_sync()
    current = rules.registry_entry(service.registry(), "author.n3")
    assert current["path"] == prepared.entry["path"] and current["state"] == "ready"
    assert len(rules.library_versions(current)) == 2


def test_locked_staging_folder_preserves_previous_library(world, monkeypatch):
    entry, registry, tree = _installed_v1(world)
    service = world.service
    inspection = service.precheck_staged(_stage(service, _v2()))
    original = Path.rename

    def deny(source, target):
        if source == inspection.unpacked:
            raise PermissionError("file locked")
        return original(source, target)

    with monkeypatch.context() as scope:
        scope.setattr(Path, "rename", deny)
        with pytest.raises(PermissionError, match="locked"):
            service.install(inspection)
    _untouched(world, entry, registry, tree)
    assert _install(service, _v2())["library_version"] == "20260201"


@pytest.mark.parametrize("code", [5, 32, 33])
def test_transient_windows_move_conflict_only_retries_the_move(world, monkeypatch, code):
    from kanamemory import content_library_service as module
    entry, _, tree = _installed_v1(world)
    service = world.service
    inspection = service.precheck_staged(_stage(service, _v2()))
    original = Path.rename
    moves, delays = [], []

    def transient(source, target):
        if source == inspection.unpacked:
            moves.append(target)
            if len(moves) < 3:
                error = PermissionError("temporary sharing conflict")
                error.winerror = code
                raise error
        return original(source, target)

    monkeypatch.setattr(module, "sleep", delays.append)
    monkeypatch.setattr(Path, "rename", transient)
    result = service.install(inspection)
    assert moves == [world.root / result["path"]] * 3
    assert len(delays) == 2 and sum(delays) <= 0.1
    assert _tree(world.root / entry["path"]) == tree
    assert _incoming(world.root) == []


@pytest.mark.parametrize("change", ["staging", "destination", "permanent", "other"])
def test_failed_move_never_replaces_new_files_or_publishes_changed_members(world, monkeypatch, change):
    from kanamemory import content_library_service as module
    entry, registry, tree = _installed_v1(world)
    service = world.service
    inspection = service.precheck_staged(_stage(service, _v2()))
    original = Path.rename
    moves, delays = [], []

    def conflict(source, target):
        if source != inspection.unpacked:
            return original(source, target)
        moves.append(target)
        error = PermissionError("occupied")
        error.winerror = 3 if change == "other" else 5
        raise error

    def pause(delay):
        delays.append(delay)
        if change == "destination":
            moves[0].mkdir()
            (moves[0] / "keep").write_bytes(b"other")
        if change == "staging":
            (inspection.unpacked / "media/a.bin").write_bytes(b"changed")

    with monkeypatch.context() as scope:
        scope.setattr(module, "sleep", pause)
        scope.setattr(Path, "rename", conflict)
        with pytest.raises(rules.ContentLibraryError if change == "staging" else PermissionError):
            service.install(inspection)
    assert len(moves) == (3 if change == "permanent" else 1)
    assert len(delays) == {"staging": 1, "destination": 1, "permanent": 2, "other": 0}[change]
    assert service.registry() == registry and _tree(world.root / entry["path"]) == tree
    assert _incoming(world.root) == []
    if change == "destination":
        assert (moves[0] / "keep").read_bytes() == b"other"
    assert _install(service, _v2())["library_version"] == "20260201"


def test_an_import_interrupted_in_the_middle_of_a_member_leaves_the_installed_library_untouched(world, monkeypatch):
    entry, registry, tree = _installed_v1(world)
    monkeypatch.setattr(rules, "_BLOCK_BYTES", 512)  # the member arrives in several blocks
    real = rules._hash_member

    def cut(archive, info, expected_size, *, sink=None, keep=False):
        if info.filename == "media/a.bin":
            class Cut:
                written = 0

                def write(self, block):
                    sink.write(block)
                    Cut.written += len(block)
                    if Cut.written >= 1024:
                        raise Interrupted()
            return real(archive, info, expected_size, sink=Cut(), keep=keep)
        return real(archive, info, expected_size, sink=sink, keep=keep)
    monkeypatch.setattr(rules, "_hash_member", cut)
    with pytest.raises(Interrupted):
        _stage(world.service, _v2())
    _untouched(world, entry, registry, tree)
    content_pack.clear_cache()  # and across an app start
    world.service.startup_sync()
    assert rules.registry_entry(world.service.registry(), "author.n3")["library_version"] == "20260102"
    assert _tree(world.root / entry["path"]) == tree


def test_an_install_interrupted_while_its_folder_is_made_leaves_the_installed_library_untouched(world, monkeypatch):
    entry, registry, tree = _installed_v1(world)
    inspection = world.service.precheck_staged(_stage(world.service, _v2()))
    monkeypatch.setattr(ContentLibraryService, "_write_indexes", staticmethod(
        lambda directory, manifest: (_ for _ in ()).throw(Interrupted())))
    with pytest.raises(Interrupted):
        world.service.install(inspection)
    _untouched(world, entry, registry, tree)
    assert not inspection.staging.exists()
    content_pack.clear_cache()  # the next start settles the earlier install (ready) and nothing else
    world.service.startup_sync()
    after = rules.registry_entry(world.service.registry(), "author.n3")
    before = rules.registry_entry(registry, "author.n3")
    assert {**after, "state": None} == {**before, "state": None} and after["state"] == "ready"
    assert _tree(world.root / entry["path"]) == tree and _incoming(world.root) == []


# ------------------------------------------------------------------ the platforms write into the staging


def test_android_blocks_go_straight_into_the_staging_with_no_cache_file(world, tmp_path):
    data = pack_bytes("author.n3", extension_namespaces())
    blocks = iter(base64.b64encode(data[start:start + bridge._BACKUP_BLOCK_BYTES]).decode("ascii")
                  for start in range(0, len(data), bridge._BACKUP_BLOCK_BYTES))
    native = SimpleNamespace(readImportBlock=lambda: next(blocks, ""))
    cache = tmp_path / "cache"
    cache.mkdir()
    staging = world.service.open_staging("x")
    assert bridge._read_library_stream(native, str(cache), rules.MAX_PACK_BYTES, sink=staging) == len(data)
    assert not list(cache.iterdir())
    staged = world.service.stage_file(staging)
    assert staged.source_sha256 == hashlib.sha256(data).hexdigest()
    blocks = iter([base64.b64encode(b"x" * 10).decode("ascii")] * 3)
    native = SimpleNamespace(readImportBlock=lambda: next(blocks, ""))
    other = world.service.open_staging("y")
    with pytest.raises(bridge.PlatformError, match="MiB 限制"):
        bridge._read_library_stream(native, str(cache), 25, sink=other)
    other.discard()


def test_the_desktop_copies_a_picked_file_in_blocks_and_names_it(world, tmp_path):
    data = pack_bytes("author.n3", extension_namespaces())
    path = tmp_path / "KanaMemory-0.36.17.1-n3.kmlib"
    path.write_bytes(data)
    writes = []

    class Sink:
        def write(self, block):
            writes.append(len(block))
    assert platform_desktop.copy_library_file(path, Sink(), block=1000) == path.name
    assert sum(writes) == len(data) and max(writes) == 1000


def test_startup_sync_cleans_orphaned_temp_folders_and_keeps_installed_files(world):
    entry, _registry, tree = _installed_v1(world)
    content_pack.clear_cache()
    # Simulate folders/files left behind by a killed import/install/mirror write.
    orphan_incoming = world.root / ".incoming-killed123"
    (orphan_incoming / "pack").mkdir(parents=True)
    (orphan_incoming / "pack" / "teaching.sqlite3").write_bytes(b"orphaned payload")
    orphan_mirror = world.root / ".mirror-killed123.json"
    orphan_mirror.write_text("{}", encoding="utf-8")
    orphan_new = world.root / "author.n3" / ".new-killed123"
    orphan_new.mkdir(parents=True)
    (orphan_new / "manifest.json").write_text("{}", encoding="utf-8")
    # Existing .index files inside the active version directory must stay intact.
    assert any(k.startswith(".index/") for k in tree)

    world.service.startup_sync()

    assert not orphan_incoming.exists()
    assert not orphan_mirror.exists()
    assert not orphan_new.exists()
    assert (world.root / rules.MIRROR_FILE).is_file()
    assert _tree(world.root / entry["path"]) == tree


def test_commit_install_evicts_superseded_manifest_cache_entry(world):
    entry_v1, _registry, _tree_v1 = _installed_v1(world)
    assert world.service.installed_manifest(entry_v1) is not None
    old_key = (entry_v1["library_id"], entry_v1["content_sha256"])
    assert old_key in world.service._manifests
    entry_v2 = _install(world.service, _v2())
    assert entry_v2["content_sha256"] != entry_v1["content_sha256"]
    assert old_key not in world.service._manifests
