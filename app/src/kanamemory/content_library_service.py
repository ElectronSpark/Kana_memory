"""Content library registry, install, enable/disable and remove.

The registry ``content_libraries_v1`` is one app_setting JSON written through
StudyStore.set_setting; a mirror file in the library root lets content_pack
read the same registry while modules import. A chosen file is received into
a staging folder in blocks (open_staging; copied and hashed in one pass) and
stage_file unpacks each member once while validating it.
Installing moves the unpacked members into
``<root>/<library_id>/<version>.<sha 8>/`` and records state
pending_restart: content takes effect after the App restarts. Removing or
replacing a library records pending_delete before reclaiming its files. A folder
still in use is left for startup_sync. Progress tables
are never touched; availability is a read-time projection.

Wiring: packs are validated with the registry's
trusted keys (stage_bytes takes a registry read made on the store thread; the
precheck re-decides trust against the latest registry), an invalid signature
or a rule-c package error is refused whatever the learner chose
(accept_missing_references only skips missing-reference blocks), the registry
source records the signature status and key fingerprint, trust_signing_key
writes a confirmed key and install(accept_overrides=...) the accepted
overrides of the installed library.

Study routes: the install precheck fully validates each
route of the pack (study_routes.validate_route_spec over the installed
catalogue plus the pack's provides; kana identities from the injected
kana_identities callable, else the routes' own kana entries are taken as
known); a failing route is a warning and is ignored after install.
libraries() rows carry routes_ignored and routes_ignored_reasons for routes
of the running effective catalogue that the merge refused (prefix) or that
fail the same full check, i.e. the routes a RouteSet will skip.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from time import sleep

from . import content_library_rules as rules
from . import content_pack
from .content_caches import register as register_content_cache
from .app_clock import utc_now
from .build_info import VERSION as APP_VERSION
from .diagnostic_events import record_error

LEARNER_TABLES = frozenset({"study_card", "review_event", "session_checkpoint", "learning_unit", "app_setting",
                            "learning_content", "learning_question", "learning_event"})


UNPACKED_FOLDER = "pack"  # in a staging folder: the members of the staged pack, unpacked once


class PackStaging:
    """A pack file being received (ContentLibraryService.open_staging).

    The platform writes the file's bytes here block by block as they arrive; the same pass counts them
    against MAX_PACK_BYTES and hashes them, so the file is never held in memory or read again to hash it.
    File system only, so any one thread may write it. stage_file() then validates and unpacks it; discard()
    removes everything.
    """

    def __init__(self, root, source_name):
        root = Path(root)
        root.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(prefix=".incoming-", dir=root))
        self.archive = self.folder / "pack.zip"
        self.source_name = str(source_name)[:200]
        self.size = 0
        self._digest = hashlib.sha256()
        try:
            self._stream = open(self.archive, "wb")
        except OSError:
            # No staging handle is returned to the uploader on an open failure.
            shutil.rmtree(self.folder, ignore_errors=True)
            raise

    def write(self, block):
        """One block of the file; ValueError(PACK_TOO_LARGE) once the file passes MAX_PACK_BYTES."""
        if self._stream is None:
            raise ValueError("The pack file is already complete")
        size = len(block)
        if self.size + size > rules.MAX_PACK_BYTES:
            raise ValueError(rules.PACK_TOO_LARGE)
        self._digest.update(block)
        self._stream.write(block)
        self.size += size
        return size

    def write_all(self, data, block=1024 * 1024):
        """Bytes already in memory (an older caller), written block by block."""
        view = memoryview(data)
        for start in range(0, len(view), block):
            self.write(view[start:start + block])

    def named(self, name):
        """The file's display name once the platform knows it (the picker reports it after the choice)."""
        if name:
            self.source_name = str(name)[:200]

    def finish(self):
        """Close the file; its sha256."""
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        return self._digest.hexdigest()

    def discard(self):
        if self._stream is not None:
            try:
                self._stream.close()
            except OSError:
                # A buffered write can fail again on close when the disk is full.
                # Discarding must still remove the bytes and preserve the upload error.
                pass
            self._stream = None
        shutil.rmtree(self.folder, ignore_errors=True)


@dataclass(frozen=True)
class StagedPack:
    """A staged, file-level validated pack, its members unpacked; no learner database was touched.

    stage_file may run on a worker thread; precheck_staged then reads the
    registry and progress on the thread that owns the store connection.
    """
    staging: Path
    unpacked: Path
    report: rules.PackReport
    source_name: str
    source_sha256: str
    members: tuple = ()  # (path, size, modification time ns) of each unpacked member when it was checked

    @property
    def manifest(self):
        return self.report.manifest


@dataclass(frozen=True)
class PackInspection:
    """A staged, validated pack with its offline precheck."""
    staging: Path
    unpacked: Path
    report: rules.PackReport
    precheck: rules.PackPrecheck
    source_name: str
    source_sha256: str
    members: tuple = ()  # as StagedPack.members

    @property
    def manifest(self):
        return self.report.manifest


@dataclass(frozen=True)
class PreparedInstall:
    """An install up to its registry write (prepare_install): the folder is written, the registry not yet."""
    inspection: PackInspection
    base: dict          # the registry the install was prepared against
    registry: dict      # the registry to write
    entry: dict
    target: Path
    directory_stat: os.stat_result
    manifest_stat: os.stat_result

    def still_owns_target(self, root):
        """A later import can reuse this path after the first directory disappeared."""
        try:
            folder = _no_links(self.target, root).stat()
            manifest = _no_links(self.target / rules.MANIFEST_FILE, root).stat()
        except (OSError, ValueError):
            return False
        return (os.path.samestat(folder, self.directory_stat)
                and os.path.samestat(manifest, self.manifest_stat)
                and manifest.st_size == self.manifest_stat.st_size
                and manifest.st_mtime_ns == self.manifest_stat.st_mtime_ns)


class _RegistryReader:
    """The store of a snapshot(): one registry read, no write."""

    def __init__(self, registry, data_dir):
        self._registry = json.loads(json.dumps(registry))
        self.data_dir = data_dir

    def get_setting(self, key, default=None):
        return json.loads(json.dumps(self._registry)) if key == rules.REGISTRY_SETTING else default

    def set_setting(self, key, value):
        raise RuntimeError("A content library snapshot never writes the store")


def _no_store_read():
    raise RuntimeError("A content library snapshot reads no availability")


def _no_links(path, root):
    """``path`` (inside ``root``) with no symbolic link at or below the library's own folders.

    The folders from the root upwards are the system's, not a library's: on Android the app's
    files directory is reached through the link /data/user/0, and checking it made every
    installed manifest unreadable there (native8: an update compared against an empty library).
    """
    path, root = Path(path), Path(root)
    inside = len(path.relative_to(root).parts)  # ValueError: not inside the root
    if path.is_symlink() or any(parent.is_symlink() for parent in tuple(path.parents)[:inside - 1]):
        raise ValueError("Library directories cannot contain links")
    return path


def _remove_tree(root, target):
    """Delete only a directory inside the library root; follow no links."""
    root, target = Path(root).resolve(), Path(target)
    if target.is_symlink() or not target.is_dir():
        if target.exists() or target.is_symlink():
            raise ValueError("Refusing to delete a non-directory library entry")
        return
    if not target.resolve().is_relative_to(root) or target.resolve() == root:
        raise ValueError("Refusing to delete outside the library root")
    for current, directories, files in os.walk(target):
        for name in directories + files:
            if (Path(current) / name).is_symlink():
                raise ValueError("Library directories cannot contain links")
    shutil.rmtree(target)


def _learner_tables(path):
    with open(path, "rb") as stream:
        header = stream.read(16)
    if not header.startswith(b"SQLite format 3\0"):
        raise ValueError("Library database is not an SQLite file")
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if tables & LEARNER_TABLES:
        raise ValueError("Learner state must never enter a content library")


_DEPENDENCIES = []  # [(catalogue ids, {content id: depends_on})], one per process catalogue
register_content_cache(lambda: _DEPENDENCIES.clear(), "content_library_service._DEPENDENCIES")


def _catalogue_dependencies(ids):
    if _DEPENDENCIES and _DEPENDENCIES[0][0] == ids:
        return _DEPENDENCIES[0][1]
    from .learning_content import learning_item_views, OWN_ITEM_VIEWS
    items = learning_item_views(shared=True) if learning_item_views is OWN_ITEM_VIEWS else learning_item_views()
    dependencies = {item["id"]: tuple(item.get("depends_on") or ()) for item in items
                    if item.get("depends_on")}
    _DEPENDENCIES[:] = [(ids, dependencies)]
    return dependencies


def availability_catalogue(*, word_exists=None):
    """The effective catalogue as a content_availability.Catalogue.

    ids are the merged catalogue this process serves and ``effective`` the
    content_pack.effective_catalogue() of the same startup merge (owning
    library, retirements, missing required references; process constants).
    The Store adds the current registry and progress rows per read action.
    """
    from .content_availability import Catalogue
    from .learning_content import catalogue_ids
    ids = catalogue_ids()
    return Catalogue(ids=ids, effective=content_pack.effective_catalogue(), word_exists=word_exists,
                     dependencies=_catalogue_dependencies(ids))


def registry_for_availability(store):
    """The saved registry, or None before the first start wrote one; never writes."""
    raw = store.get_setting(rules.REGISTRY_SETTING, None)
    return None if raw is None else rules.validate_registry(raw)


def library_titles(store):
    """library_id -> display title for the learning library's 所属库 tags; never writes."""
    registry = registry_for_availability(store) or rules.default_registry()
    return {entry["library_id"]: ("核心库" if entry["library_id"] == rules.CORE_LIBRARY_ID
                                  else entry.get("summary", {}).get("title") or entry["library_id"])
            for entry in registry["libraries"]}


class PendingRegistryMirrorError(OSError):
    """The change is saved in the database, with publication to the mirror still pending."""


class ContentLibraryService:
    def __init__(self, store, *, root=None, catalogue_ids=None, catalogue_fingerprints=None, learned_ids=None,
                 word_exists=None, catalogue_revisions=None, kana_identities=None, availability=None,
                 on_registry_saved=None):
        self.store = store
        self._availability = availability
        self._on_registry_saved = on_registry_saved
        self.root = Path(root) if root is not None else (content_pack.library_root()
                                                          or Path(store.data_dir) / rules.LIBRARIES_DIRECTORY)
        self._catalogue_ids = catalogue_ids
        self._catalogue_fingerprints = catalogue_fingerprints
        self._catalogue_revisions = catalogue_revisions
        self._learned_ids = learned_ids
        self._word_exists = word_exists
        self._kana_identities = kana_identities
        self._manifests = {}

    # ------------------------------------------------------------ registry

    def registry(self):
        """The validated registry; the first start writes the core-only default."""
        raw = self.store.get_setting(rules.REGISTRY_SETTING, None)
        if raw is None:
            registry = rules.default_registry(content_pack.bundled_stamp())
            self._write(registry)
            return registry
        return rules.validate_registry(raw)

    def _save_registry(self, registry):
        self._persist_registry(registry)
        self._notify_registry_saved(registry)

    def _persist_registry(self, registry):
        self.store.set_setting(rules.REGISTRY_SETTING, registry)

    def _notify_registry_saved(self, registry):
        if self._on_registry_saved is not None:
            self._on_registry_saved(self, registry)

    def _write(self, registry):
        registry = rules.validate_registry(registry)
        self._save_registry(registry)
        self.write_mirror(registry)
        return registry

    def _publish_removal(self, registry):
        """Persist the removal and publish it before collecting the old folders."""
        registry = rules.validate_registry(registry)
        self._save_registry(registry)
        try:
            self.write_mirror(registry)
        except OSError as error:
            record_error("content_library", "publish_removal", error)
            raise PendingRegistryMirrorError("已保存删除设置，内容库镜像会在下次启动时重试更新。") from error
        return registry

    def write_mirror(self, registry=None):
        registry = rules.validate_registry(registry if registry is not None else self.registry())
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / rules.MIRROR_FILE
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", prefix=".mirror-", suffix=".json",
                                             dir=self.root, delete=False)
        try:
            with handle:
                json.dump(registry, handle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            Path(handle.name).replace(target)
        except BaseException:
            Path(handle.name).unlink(missing_ok=True)
            raise
        return target

    # ------------------------------------------------------------ bundled content replaced a core pack

    def _bundled_notice_path(self):
        return self.root / rules.BUNDLED_NOTICE_FILE

    def _write_bundled_notice(self, notice):
        """Kept beside the mirror (device state, never in a backup) until the next library change."""
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self._bundled_notice_path().write_text(json.dumps(notice, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass  # the page then shows no notice; the registry change stands

    def _clear_bundled_notice(self):
        try:
            self._bundled_notice_path().unlink(missing_ok=True)
        except OSError:
            pass

    def bundled_notice(self):
        """Notice written after an App update switched the active core version, until the next library
        change (install, switch, enable/disable, delete, remove); else None."""
        try:
            value = json.loads(self._bundled_notice_path().read_text("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if not isinstance(value, dict):
            return None
        allowed = {"replaced_version", "bundled_version", "selected_version", "selected_kind", "previous_kind"}
        if not {"replaced_version", "bundled_version"} <= set(value) or set(value) - allowed:
            return None
        for key in ("replaced_version", "bundled_version", "selected_version"):
            if key in value and (not isinstance(value[key], str) or not rules.VERSION_TEXT.fullmatch(value[key])):
                return None
        for key in ("selected_kind", "previous_kind"):
            if key in value and value[key] not in rules.SOURCE_KINDS:
                return None
        return value

    def root_mismatch(self):
        """content_pack resolved another root; its libraries would never load."""
        loaded = content_pack.library_root()
        return loaded is not None and Path(loaded).resolve() != self.root.resolve()

    def startup_sync(self):
        """Reconcile the registry with what content_pack loaded in this process.

        Damaged libraries are marked (progress stays); an enabled library
        marked damaged earlier (not loaded by this process) is checked again
        and becomes ready when its files pass (damaged is not a
        final state); pending_restart entries that this process loaded become
        ready; superseded version folders of ready libraries and the folders
        listed in pending_delete (removed or replaced libraries)
        are deleted; the mirror is rewritten when it differs.

        Every saved change this process started with is settled here: a file entry pending_restart whose version
        and switch this process loaded becomes ready whether or not it was loaded, and the bundled core entry a
        removal left pending_restart becomes ready once this process serves the bundled content.
        an imported core pack not newer than the stamped bundled content is replaced by it first
        (bundled_core_replacement; the notice is kept for the libraries page).
        """
        registry = self.registry()
        loaded = content_pack.active_registry()
        status = content_pack.library_status()
        changed = False
        cleanup_entries = []
        # The bundled core entry stores the stamp's version ("bundled" without a valid stamp). A
        # registry written before, or by an app with other bundled content, is brought up here; content_pack
        # did the same to the registry it loaded, so this is no change that waits for a restart.
        current = rules.with_bundled_version(registry, content_pack.bundled_stamp())
        if current is not None:
            registry, changed = current, True
        serves_bundled = loaded is None or (rules.registry_entry(loaded, rules.CORE_LIBRARY_ID) or {}).get(
            "source", {}).get("kind") != "file"
        # Multi-version App-update rule: when the App or bundled content updated, choose the highest-version
        # core among bundled + retained imported versions, keeping all imported versions intact.
        selected = content_pack.core_app_update_selection(registry, self.root)
        if selected is not None:
            registry, notice = selected
            core_entry = rules.registry_entry(registry, rules.CORE_LIBRARY_ID)
            loaded_core = rules.registry_entry(loaded, rules.CORE_LIBRARY_ID) if loaded is not None else None
            loaded_matches_core = (
                (core_entry["source"]["kind"] == "bundled" and serves_bundled)
                or (
                    core_entry["source"]["kind"] == "file"
                    and loaded_core is not None
                    and loaded_core["source"]["kind"] == "file"
                    and loaded_core["path"] == core_entry["path"]
                    and loaded_core["content_sha256"] == core_entry["content_sha256"]
                )
            )
            if not loaded_matches_core:
                core_entry["state"] = "pending_restart"
            if notice is not None:
                self._write_bundled_notice(notice)
            changed = True
        absorbed = rules.integrated_curriculum(registry)
        if absorbed and absorbed["enabled"] and (loaded is None or rules.integrated_curriculum(loaded)):
            absorbed["enabled"] = False
            if absorbed["state"] == "pending_restart":
                absorbed["state"] = "ready"
            changed = True
        for entry in registry["libraries"]:
            if entry["source"]["kind"] != "file":
                # The bundled core after switching back to bundled: settled once this process serves it.
                if entry["state"] == "pending_restart" and serves_bundled:
                    entry["state"], changed = "ready", True
                cleanup_entries.append(entry)
                continue
            seen = status.get(entry["library_id"])
            if seen is not None and seen["state"] == "damaged":
                if entry["state"] != "damaged":
                    entry["state"], changed = "damaged", True
                    self._sync_active_version_state(entry, "damaged")
                continue
            if entry["state"] == "damaged" and entry["enabled"] and seen is None:
                if self._passes_recheck(entry):
                    entry["state"], changed = "ready", True  # loaded from the next start on
                    self._sync_active_version_state(entry, "ready")
                continue
            if entry["state"] == "pending_restart" and loaded is not None and entry["enabled"]:
                # This process started with this version switched on: the change is applied, loaded or not
                # (a library left out of this start is "ready" and its row says why it was not loaded).
                mirrored = rules.registry_entry(loaded, entry["library_id"])
                if (mirrored is not None and mirrored["path"] == entry["path"]
                        and mirrored["content_sha256"] == entry["content_sha256"]
                        and mirrored["enabled"]):
                    entry["state"], changed = "ready", True
                    self._sync_active_version_state(entry, "ready")
            if entry["state"] == "pending_restart" and not entry["enabled"] and loaded is not None:
                mirrored = rules.registry_entry(loaded, entry["library_id"])
                if mirrored is not None and not mirrored["enabled"]:
                    entry["state"], changed = "ready", True
                    self._sync_active_version_state(entry, "ready")
            if entry["state"] == "ready":
                cleanup_entries.append(entry)
        if changed:
            registry = self._write(registry)
        elif loaded != registry:
            self.write_mirror(registry)
        for entry in cleanup_entries:
            self._remove_superseded(entry)
        self._finish_pending_deletions(registry)
        self._cleanup_orphaned_temp_entries()
        return {"root_mismatch": self.root_mismatch(), "pending_restart": rules.pending_restart(registry)}

    def _cleanup_orphaned_temp_entries(self):
        """Remove leftover .incoming-*/.mirror-*.json and <lib>/.new-* left by a killed process.

        Called only from startup_sync(), when no import or install is running in this process.
        Never touches active layers, .index folders, or symlinks.
        """
        if not self.root.is_dir() or self.root.is_symlink():
            return
        reading = {
            Path(directory).resolve()
            for layer in content_pack.library_layers()
            if (directory := getattr(layer, "directory", None)) is not None
        }
        try:
            root_entries = list(self.root.iterdir())
        except OSError:
            return
        for child in root_entries:
            try:
                if child.is_symlink():
                    continue
                if child.name.startswith(".incoming-") and child.is_dir():
                    _remove_tree(self.root, child)
                elif child.name.startswith(".mirror-") and child.name.endswith(".json") and child.is_file():
                    child.unlink(missing_ok=True)
                elif child.is_dir() and not child.name.startswith("."):
                    for sub in child.iterdir():
                        if (sub.name.startswith(".new-") and sub.is_dir() and not sub.is_symlink()
                                and sub.resolve() not in reading):
                            try:
                                _remove_tree(self.root, sub)
                            except (OSError, ValueError):
                                continue
            except (OSError, ValueError):
                continue

    def _passes_recheck(self, entry):
        """A damaged library's files pass the startup checks again (manifest, sizes, teaching checksums).

        A merge failure is only seen by the next start's merge, which marks
        the library damaged again if it still fails.
        """
        layer = content_pack.LibraryLayer(entry, self.root / entry["path"])
        if layer.damaged:
            return False
        try:
            for name in sorted(layer.teaching):
                layer.read_namespace(name)
        except (OSError, ValueError, RecursionError):
            return False
        return True

    @staticmethod
    def _sync_active_version_state(entry, new_state):
        if entry["source"]["kind"] != "file" or "versions" not in entry:
            return
        for item in entry["versions"]:
            if item["path"] == entry["path"]:
                if new_state == "damaged":
                    item["state"] = "damaged"
                else:
                    item.pop("state", None)

    def _delete_pending(self, registry):
        """Delete pending_delete folders nothing uses any more; return the rows that are done.

        A folder any retained version in the registry still points into is kept;
        one a library layer of this process reads stays listed for a later start;
        so does one whose deletion failed (a locked file).
        """
        done = []
        if not registry.get("pending_delete"):
            return done
        used = [
            record["path"]
            for entry in registry["libraries"]
            for record in rules.library_versions(entry)
        ]
        reading = list(content_pack.loaded_layer_directories())
        for path in registry.get("pending_delete", ()):
            if any(row == path or row.startswith(path + "/") for row in used):
                done.append(path)
                continue
            target = self.root / path
            try:
                resolved = target.resolve()
                if any(folder == resolved or folder.is_relative_to(resolved) for folder in reading):
                    continue
                _remove_tree(self.root, target)
                if "/" in path:
                    parent = target.parent
                    if (parent.is_dir() and not parent.is_symlink()
                            and parent.resolve().parent == self.root.resolve()
                            and not any(parent.iterdir())):
                        parent.rmdir()
            except (OSError, ValueError):
                continue
            done.append(path)
        return done

    def _finish_pending_deletions(self, registry):
        """Reclaim unused folders after publication. A failed receipt can be retried on startup."""
        finished = self._delete_pending(registry)
        if finished:
            updated = rules.with_pending_delete(registry, drop=finished)
            try:
                self._write(updated)
            except (OSError, sqlite3.Error) as error:
                # Cleanup is idempotent. The old registry only retains a pending-delete receipt.
                record_error("content_library", "finish_pending_delete", error)
        return finished

    def _remove_superseded(self, entry):
        """Clean up unregistered crash-orphan folders under <root>/<library_id>/;
        NEVER deletes any version registered in ``entry['versions']`` or read by this process."""
        parent = self.root / entry["library_id"]
        if not parent.is_dir() or parent.is_symlink():
            return
        keep = {
            (self.root / record["path"]).resolve()
            for record in rules.library_versions(entry)
        }
        if entry["source"]["kind"] == "file" and entry["path"]:
            keep.add((self.root / entry["path"]).resolve())
        reading = {
            Path(directory).resolve()
            for layer in content_pack.library_layers()
            if (directory := getattr(layer, "directory", None)) is not None
        }
        for child in parent.iterdir():
            if (child.is_dir() and not child.is_symlink() and child.resolve() not in keep
                    and child.resolve() not in reading and not child.name.startswith(".")):
                try:
                    _remove_tree(self.root, child)
                except (OSError, ValueError):
                    continue

    # ------------------------------------------------------------ views

    def catalogue_ids(self):
        if self._catalogue_ids is not None:
            return frozenset(self._catalogue_ids())
        from .learning_content import catalogue_ids
        return catalogue_ids()

    def catalogue_fingerprints(self):
        if self._catalogue_fingerprints is not None:
            return dict(self._catalogue_fingerprints())
        from .learning_content import catalogue_fingerprints
        return catalogue_fingerprints()

    def catalogue_revisions(self, content_ids):
        """content id -> revision text of the core catalogue items among content_ids (rule c)."""
        if self._catalogue_revisions is not None:
            revisions = dict(self._catalogue_revisions())
            return {cid: str(revisions[cid]) for cid in content_ids if revisions.get(cid) is not None}
        from .learning_content import get_learning_item
        result = {}
        for content_id in content_ids:
            item = get_learning_item(content_id)
            if item is not None and item.get("revision") is not None:
                result[content_id] = str(item["revision"])
        return result

    def kana_identities(self):
        """kana:<id>:<script> identities for the route check, or None when no kana table was given."""
        if self._kana_identities is None:
            return None
        value = self._kana_identities()
        return None if value is None else frozenset(value)

    def learned_ids(self):
        if self._learned_ids is not None:
            return frozenset(self._learned_ids())
        return frozenset(self.store.queries.course_ids())

    def availability(self):
        """The AvailabilityView the home page counts from (LearningStore.availability())."""
        if self._availability is not None:
            return self._availability()
        from .learning_store import availability_view
        return availability_view(self.store)

    def installed_manifest(self, entry):
        if entry["source"]["kind"] != "file":
            return None
        key = (entry["library_id"], entry["content_sha256"])
        if key not in self._manifests:
            try:
                path = _no_links(self.root / entry["path"] / rules.MANIFEST_FILE, self.root)
                self._manifests[key] = rules.validate_manifest(json.loads(path.read_text("utf-8")))
            except (OSError, ValueError, UnicodeDecodeError):
                self._manifests[key] = None
        return self._manifests[key]

    def _provided_ids(self, entry):
        if entry["source"]["kind"] == "bundled":
            return self.catalogue_ids()
        manifest = self.installed_manifest(entry)
        return frozenset(manifest["provides"]["items"]) if manifest else frozenset()

    def _route_count(self, entry):
        """Study routes a file library provides; 0 for the bundled core."""
        manifest = self.installed_manifest(entry)
        if not manifest:
            return 0
        return sum(1 for route_id in manifest["provides"].get("routes", ())
                   if rules.route_id_problem(entry["library_id"], route_id) is None)

    def _ignored_routes(self, registry, catalogue):
        """library_id -> ((route_id, reason), ...): routes of this process's catalogue a RouteSet skips."""
        effective = content_pack.effective_catalogue()
        result = {}
        for library_id, _, route_id, reason in getattr(effective, "refused_routes", ()):
            result.setdefault(library_id, []).append((str(route_id)[:200], str(reason)[:200]))
        rows = tuple(effective.study_routes()) if callable(getattr(effective, "study_routes", None)) else ()
        if rows:
            known = set(catalogue)
            for entry in rules.effective_entries(registry):
                if entry["source"]["kind"] == "file":
                    known.update(self._provided_ids(entry))
            problems = rules.route_problems_in_catalogue(rows, catalogue_ids=known,
                                                         kana_identities=self.kana_identities())
            for library_id, found in problems.items():
                result.setdefault(library_id, []).extend(found)
        return {library_id: tuple(found) for library_id, found in result.items()}

    def libraries(self):
        """List rows for the settings page; no SQL, one registry read."""
        from .content_availability import ORPHANED, library_of_content, library_state_text
        registry = self.registry()
        status = content_pack.library_status()
        notes = content_pack.library_load_notes()
        catalogue, learned = self.catalogue_ids(), self.learned_ids()
        view = self.availability()
        orphans = {cid: library_of_content(view.catalogue, cid)
                   for cid, state in view.states.items() if state == ORPHANED}
        ignored = self._ignored_routes(registry, catalogue)
        stamp = content_pack.bundled_stamp()  # the bundled content's version, when stamped
        rows = []
        for entry in rules.effective_entries(registry) + [e for e in registry["libraries"]
                                                          if e not in rules.effective_entries(registry)]:
            summary = entry.get("summary", {})
            bundled = entry["source"]["kind"] == "bundled"
            provided = self._provided_ids(entry)
            if bundled:
                # The process catalogue also holds the items of the loaded extension libraries;
                # the core's own are those no library provides (native8: 语法 425 with a library on, 324 off).
                provided = frozenset(cid for cid in provided if view.catalogue.provider(cid) is None)
            # The home page's orphans, by owning library; one no
            # loaded library names counts for the installed library providing it.
            orphaned = 0 if bundled else sum(1 for cid, owner in orphans.items()
                                             if owner == entry["library_id"] or (owner is None and cid in provided))
            seen = status.get(entry["library_id"])
            if entry["state"] == "damaged":
                check = "校验失败，已视为停用" + (f"：{seen['reason']}" if seen and seen.get("reason") else "")
            elif entry is rules.integrated_curriculum(registry):
                check = "已整合至核心内容库"
            elif entry["state"] == "pending_restart":
                check = "重启后生效"
            elif bundled:
                check = "内置，随应用校验"
            elif seen is None:
                note = notes.get(entry["library_id"])
                check = "本次启动未载入" + (f"：{note}" if note else "")
            else:
                check = "校验通过"
            families = summary.get("families") if summary.get("families") else rules.count_families(provided)
            source = entry["source"]
            is_core = entry["library_id"] == rules.CORE_LIBRARY_ID
            bundled_version = stamp["library_version"] if bundled and stamp else None
            retained = rules.library_versions(entry)
            rows.append({"library_id": entry["library_id"], "title": summary.get("title") or entry["library_id"],
                         "version": bundled_version or entry["library_version"], "bundled_version": bundled_version,
                         "core_bundled_version": stamp["library_version"] if is_core and stamp else (rules.BUNDLED_VERSION if is_core else None),
                         "profile": entry["profile"], "enabled": entry["enabled"],
                         "state": entry["state"], "source_kind": source["kind"],
                         "source_name": source["name"], "signature_status": source["signature_status"],
                         "installed_at_utc": entry["installed_at_utc"], "source_sha256": source["sha256"],
                         "key_fingerprint": source.get("key_fingerprint"), "public_key_id": source.get("public_key_id"),
                         "check": check, "families": families, "item_count": summary.get("item_count", len(provided)),
                         "learned": len(provided & learned), "orphaned": orphaned,
                         "status_text": None if bundled else library_state_text(registry, entry["library_id"]),
                         "is_core": is_core, "removable": not bundled,
                         "version_count": len(retained),
                         "total_versions": len(retained) + (1 if is_core else 0),
                         "has_imported_versions": bool(retained),
                         "can_select_bundled": is_core and not bundled,
                         "active_version_key": rules.BUNDLED_VERSION_KEY if bundled else entry["path"],
                         "priority": registry["priority"].index(entry["library_id"]),
                         "route_count": self._route_count(entry),
                         "routes_ignored": len(ignored.get(entry["library_id"], ())),
                         "routes_ignored_reasons": ignored.get(entry["library_id"], ())})
        return rows

    def versions_of(self, library_id):
        """Detailed version inventory for one library (built-in bundled row + all retained imported versions)."""
        registry = self.registry()
        entry = rules.registry_entry(registry, library_id)
        if entry is None:
            raise ValueError("没有这个内容库。")
        loaded = content_pack.loaded_registry()
        loaded_entry = rules.registry_entry(loaded, library_id) if loaded is not None else None
        stamp = content_pack.bundled_stamp()
        is_core = library_id == rules.CORE_LIBRARY_ID
        records = []
        if is_core:
            bundled_active = entry["source"]["kind"] == "bundled"
            bundled_loaded = loaded_entry is None or loaded_entry["source"]["kind"] == "bundled"
            records.append({
                "version_key": rules.BUNDLED_VERSION_KEY,
                "path": "",
                "library_version": rules.bundled_core_version(stamp),
                "version_scheme": stamp["version_scheme"] if stamp else None,
                "is_bundled": True,
                "is_active": bundled_active,
                "is_loaded": bundled_loaded,
                "removable": False,
                "installed_at_utc": None,
                "source_kind": "bundled",
                "source_name": "内置资源",
                "source_sha256": None,
                "content_sha256": stamp["teaching_content_sha256"] if stamp else None,
                "signature_status": "unsigned",
                "key_fingerprint": None,
                "public_key_id": None,
                "state": entry["state"] if bundled_active else "ready",
                "item_count": None,
                "families": {},
                "title": "内置核心库",
            })
        for record in rules.library_versions(entry):
            active = entry["source"]["kind"] == "file" and entry["path"] == record["path"]
            is_loaded = (
                loaded_entry is not None
                and loaded_entry["source"]["kind"] == "file"
                and loaded_entry["path"] == record["path"]
                and loaded_entry["content_sha256"] == record["content_sha256"]
            )
            scheme = record.get("version_scheme") or content_pack.installed_version_scheme(record, self.root)
            summary = record.get("summary") or {}
            source = record["source"]
            records.append({
                "version_key": record["path"],
                "path": record["path"],
                "library_version": record["library_version"],
                "version_scheme": scheme,
                "is_bundled": False,
                "is_active": active,
                "is_loaded": is_loaded,
                "removable": True,
                "installed_at_utc": record["installed_at_utc"],
                "source_kind": "file",
                "source_name": source.get("name") or "",
                "source_sha256": source.get("sha256"),
                "content_sha256": record["content_sha256"],
                "signature_status": source.get("signature_status", "unsigned"),
                "key_fingerprint": source.get("key_fingerprint"),
                "public_key_id": source.get("public_key_id"),
                "state": entry["state"] if active else record.get("state", "ready"),
                "item_count": summary.get("item_count"),
                "families": summary.get("families") or {},
                "title": summary.get("title") or entry.get("summary", {}).get("title") or library_id,
            })
        return {
            "library_id": library_id,
            "title": entry.get("summary", {}).get("title") or library_id,
            "is_core": is_core,
            "enabled": entry["enabled"],
            "active_version_key": rules.BUNDLED_VERSION_KEY if entry["source"]["kind"] == "bundled" else entry["path"],
            "active_version": entry["library_version"],
            "active_kind": entry["source"]["kind"],
            "bundled_version": rules.bundled_core_version(stamp) if is_core else None,
            "versions": records,
        }

    def pending_restart(self, *, registry=None):
        """A saved change this process does not serve yet (it keeps the content it started with).

        A library installed, switched, enabled or disabled is marked pending_restart; a library
        removed, or overrides accepted or withdrawn, leave no such mark, so the registry this
        process loaded (content_pack.active_registry) is compared with the saved one for those.
        """
        if registry is None:
            registry = self.registry()
        if rules.pending_restart(registry):
            return True
        loaded = content_pack.active_registry()
        if loaded is None:
            return False
        kept = {entry["library_id"] for entry in registry["libraries"]}
        if any(entry["library_id"] not in kept for entry in rules.effective_entries(loaded)):
            return True
        if rules.accepted_overrides(loaded) != rules.accepted_overrides(registry):
            return True
        for entry in rules.effective_entries(registry):
            mirrored = rules.registry_entry(loaded, entry["library_id"])
            if mirrored is None:
                return True
            if (mirrored["source"]["kind"] != entry["source"]["kind"]
                    or mirrored["path"] != entry["path"]
                    or mirrored["content_sha256"] != entry["content_sha256"]):
                return True
        return False

    # ------------------------------------------------------------ install

    def open_staging(self, source_name="library.zip"):
        """A PackStaging in the library root that the platform writes the chosen file into (any thread)."""
        return PackStaging(self.root, source_name)

    def stage_file(self, staging, *, registry=None):
        """Validate a received pack file (a PackStaging) and unpack its members; safe on a worker thread.

        Only the file system and the archive are read here, never the store:
        pass ``registry`` (a registry() read made on the store thread) to judge
        the signature against its trusted keys; precheck_staged re-decides the
        trust against the latest registry either way. The staging folder lives
        in the library root; discard() removes it, and so does any failure here.

        Streaming: each member is read from the archive once, block by block, and
        written to its place in the staging folder while it is hashed; the databases are checked there; the
        archive itself is deleted once its members are out. Nothing holds the pack or a database in memory.
        """
        try:
            sha256 = staging.finish()
            if not staging.size:
                raise ValueError("请选择一个内容库文件。")
            unpacked = staging.folder / UNPACKED_FOLDER
            report = self._validate_archive(staging.archive, unpacked, registry=registry)
            staging.archive.unlink()
            return StagedPack(staging=staging.folder, unpacked=unpacked, report=report,
                              source_name=staging.source_name, source_sha256=sha256,
                              members=self._member_stamps(unpacked, report.manifest))
        except BaseException:
            staging.discard()
            raise

    def stage_bytes(self, data, source_name="library.zip", *, registry=None):
        """stage_file for pack bytes already in memory (an older caller, tests): written block by block."""
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise ValueError("请选择一个内容库文件。")
        if len(data) > rules.MAX_PACK_BYTES:
            raise ValueError(rules.PACK_TOO_LARGE)
        staging = self.open_staging(source_name)
        try:
            staging.write_all(data)
        except BaseException:
            staging.discard()
            raise
        return self.stage_file(staging, registry=registry)

    def precheck_staged(self, staged):
        """Offline merge precheck against the registry and progress (store thread).

        The signature's trust is re-decided against the current registry, so a
        key confirmed meanwhile (or a pack staged without a registry) is judged
        by the trusted keys of this moment.
        """
        try:
            registry = self.registry()
            report = replace(staged.report, signature=rules.pack_signature(staged.report, registry))
            precheck = self._precheck(report, registry, staged.unpacked)
        except BaseException:
            self.discard(staged)
            raise
        return PackInspection(staging=staged.staging, unpacked=staged.unpacked, report=report, precheck=precheck,
                              source_name=staged.source_name, source_sha256=staged.source_sha256,
                              members=staged.members)

    def inspect_bytes(self, data, source_name="library.zip"):
        """stage_bytes followed by precheck_staged on the calling thread."""
        return self.precheck_staged(self.stage_bytes(data, source_name, registry=self.registry()))

    @staticmethod
    def _refuse_early(manifest):
        """The refusals a manifest alone decides, before any member is unpacked."""
        if manifest["profile"] == "core" and manifest["library_id"] != rules.CORE_LIBRARY_ID:
            raise rules.ContentLibraryError("核心库的 library_id 必须是 " + rules.CORE_LIBRARY_ID)
        if manifest["profile"] != "core" and manifest["library_id"] == rules.CORE_LIBRARY_ID:
            raise rules.ContentLibraryError("扩展库不能使用核心库的 library_id")
        # A pack made for a newer app may hold content this app refuses lesson by lesson, or cannot read at
        # all: say so before anything is installed.
        needed = rules.app_too_old(manifest, APP_VERSION)
        if needed:
            raise rules.AppTooOldError(rules.APP_TOO_OLD.format(needed=needed, current=APP_VERSION))

    def _validate_archive(self, archive, unpacked, *, registry=None):
        """validate_library_pack, every member unpacked under ``unpacked`` in the same pass (typed values of the
        teaching documents decoded while each is in hand), then the database checks on the unpacked files."""
        unpacked.mkdir()

        def unpack(name):
            target = unpacked / name
            target.parent.mkdir(parents=True, exist_ok=True)
            return open(target, "xb")
        report = rules.validate_library_pack(archive, registry=registry, unpack=unpack,
                                             check_manifest=self._refuse_early, decode=content_pack.decode_value)
        for path in report.manifest["files"]:
            if path.endswith(".sqlite3"):
                _learner_tables(unpacked / path)
                if path == rules.TEACHING_PACK_FILE:
                    content_pack.validate_pack(unpacked / path)
        return report

    def _member_stamps(self, unpacked, manifest):
        """(path, size, modification time ns) of every unpacked member, manifest.json included, right after
        the check. Install checks these stamps before hashing the staged files."""
        rows = []
        for name in (rules.MANIFEST_FILE, *sorted(manifest["files"])):
            stat = _no_links(Path(unpacked) / name, self.root).stat()
            rows.append((name, stat.st_size, stat.st_mtime_ns))
        return tuple(rows)

    def _recheck_unpacked(self, inspection, registry):
        """Recheck staged file stamps, manifest and contents before re-evaluating signature trust."""
        unpacked = Path(inspection.unpacked)
        if not inspection.members:
            raise rules.ContentLibraryError("Library file checksum mismatch: " + rules.MANIFEST_FILE)
        for name, size, modified in inspection.members:
            try:
                stat = _no_links(unpacked / name, self.root).stat()
            except (OSError, ValueError) as error:
                raise rules.ContentLibraryError("Library file checksum mismatch: " + name[:200]) from error
            if (stat.st_size, stat.st_mtime_ns) != (size, modified):
                raise rules.ContentLibraryError("Library file checksum mismatch: " + name[:200])
        try:
            manifest = rules.validate_manifest(json.loads((unpacked / rules.MANIFEST_FILE).read_text("utf-8")))
        except (OSError, ValueError, UnicodeDecodeError) as error:
            raise rules.ContentLibraryError("Library file checksum mismatch: " + rules.MANIFEST_FILE) from error
        if manifest != inspection.manifest or {row[0] for row in inspection.members} != {
                rules.MANIFEST_FILE, *manifest["files"]}:
            raise ValueError("内容库文件在检查后发生了变化，请重新选择。")
        # A replacement can preserve both size and mtime. Bind the install to the checked bytes.
        for name, expected in manifest["files"].items():
            digest = hashlib.sha256()
            try:
                with _no_links(unpacked / name, self.root).open("rb") as stream:
                    while block := stream.read(1024 * 1024):
                        digest.update(block)
            except (OSError, ValueError) as error:
                raise rules.ContentLibraryError("Library file checksum mismatch: " + name[:200]) from error
            if digest.hexdigest() != expected["sha256"]:
                raise rules.ContentLibraryError("Library file checksum mismatch: " + name[:200])
        return replace(inspection.report, signature=rules.pack_signature(inspection.report, registry))

    def _precheck(self, report, registry=None, unpacked=None):
        """precheck_pack with the pack's signature, conflict rule c (installed revisions)
        and, given the staged pack's unpacked members, a trial merge with the installed libraries."""
        manifest = report.manifest
        registry = self.registry() if registry is None else registry
        existing = rules.registry_entry(registry, manifest["library_id"])
        installed, revisions = {}, {}
        core_fingerprints = {} if manifest["profile"] == "core" else self.catalogue_fingerprints()
        # The version being replaced does not stay installed. While it is loaded the process catalogue holds
        # its items (the pack then "conflicted" with its own old version); while it is switched off it holds
        # none (every item then counted as new). An id the catalogue serves from another owner still counts.
        previous, own = self._previous_and_own(manifest, registry)
        core_fingerprints = {cid: value for cid, value in core_fingerprints.items() if cid not in own}
        installed.update(core_fingerprints)
        for entry in rules.effective_entries(registry):
            if entry["library_id"] == manifest["library_id"] or entry["source"]["kind"] != "file":
                continue
            other = self.installed_manifest(entry)
            if other:
                installed.update(other["fingerprints"])
                for content_id in other["provides"]["items"]:
                    installed.setdefault(content_id, "")
                for content_id, revision in other.get("revisions", {}).items():
                    revisions.setdefault(content_id, revision)
        declared = manifest.get("revisions", {})
        core_candidates = sorted(cid for cid in declared if cid in core_fingerprints and cid not in revisions)
        if core_candidates:
            for content_id, revision in self.catalogue_revisions(core_candidates).items():
                revisions.setdefault(content_id, revision)
        catalogue = set(installed) | (set() if manifest["profile"] == "core" else set(self.catalogue_ids()) - own)
        merge_errors = (self._trial_merge(report, registry, unpacked, catalogue)
                        if unpacked is not None and manifest["profile"] != "core" else ())
        check = rules.precheck_pack(manifest, installed_fingerprints=installed, learned_ids=self.learned_ids(),
                                    installed_library_ids=[e["library_id"] for e in registry["libraries"]],
                                    catalogue_ids=catalogue,
                                    replaces_version=existing["library_version"] if existing else None,
                                    replaces_core=manifest["profile"] == "core",
                                    installed_revisions=revisions, signature=report.signature,
                                    routes=report.study_routes, kana_identities=self.kana_identities(),
                                    merge_errors=merge_errors, previous_ids=previous)
        stamp = content_pack.bundled_stamp()
        dup_warning, dup_exact = rules.duplicate_version_warning(manifest, existing, stamp)
        older_note = rules.older_core_note(manifest, stamp)
        if dup_warning or older_note:
            check = replace(
                check,
                duplicate_warning=dup_warning,
                duplicate_exact_content=dup_exact,
                older_core_note=older_note,
            )
        if previous:
            # Rule c against the version being replaced, loaded or not: an item whose content changed keeps its
            # revision only by a package error (saved lessons and their questions are matched by revision).
            old = self.installed_manifest(existing) or {}
            changed = {cid for cid, value in old.get("fingerprints", {}).items()
                       if value and manifest["fingerprints"].get(cid) not in (None, value)}
            stale = rules.revision_errors_of(manifest, old.get("revisions", {}), changed)
            if stale:
                check = replace(check, revision_errors=tuple(sorted({*check.revision_errors, *stale})))
        return check

    def _previous_and_own(self, manifest, registry):
        """The ids of the version being replaced, and those the running catalogue serves from it."""
        fixed = getattr(self, "_fixed_own", None)
        if fixed is not None and fixed[0] == manifest["library_id"]:
            return fixed[1], fixed[2]
        existing = rules.registry_entry(registry, manifest["library_id"])
        if manifest["profile"] == "core" and existing is not None and existing["source"]["kind"] == "bundled":
            # A core pack over the built-in core is an update of it: the built-in
            # content is the previous version (the catalogue's ids), so 新增 is only what it lacks. The
            # precheck of a core pack counts no catalogue item as installed, so none is "its own" here.
            return self._provided_ids(existing), frozenset()
        previous = (self._provided_ids(existing) if existing is not None and existing["source"]["kind"] == "file"
                    and manifest["profile"] != "core" else frozenset())
        provider = self.availability().catalogue.provider if previous else None
        return previous, frozenset(cid for cid in previous if provider(cid) == manifest["library_id"])

    def snapshot(self, manifest):
        """A read-only copy of this service for a worker thread, for one pack (``manifest``).

        Everything this pack's precheck and install read from the store (registry, learned ids, the
        availability of the version being replaced, kana identities) and from the in-memory catalogue
        is read HERE, on the store's thread; the copy then reads only files. Its registry() is this
        registry and it never writes: commit_install, on the store's thread, writes the registry.
        """
        registry = self.registry()
        learned = self.learned_ids()
        kana = self.kana_identities()
        ids = self.catalogue_ids()
        fingerprints = self.catalogue_fingerprints()
        previous, own = self._previous_and_own(manifest, registry)
        declared = sorted(cid for cid in manifest.get("revisions", {}) if cid in fingerprints)
        revisions = self.catalogue_revisions(declared) if declared else {}
        view = ContentLibraryService(_RegistryReader(registry, getattr(self.store, "data_dir", None)), root=self.root,
                                     catalogue_ids=lambda: ids, catalogue_fingerprints=lambda: fingerprints,
                                     catalogue_revisions=lambda: revisions, learned_ids=lambda: learned,
                                     word_exists=self._word_exists, kana_identities=lambda: kana,
                                     availability=_no_store_read)
        view._manifests = self._manifests
        view._fixed_own = (manifest["library_id"], previous, own)
        return view

    def _trial_merge(self, report, registry, unpacked, catalogue):
        """content_library_merge.offline_merge_problems: the pack over the enabled installed libraries.

        Installed extension layers are read as content_pack reads them at
        startup (an unreadable one is left out: it would not load either);
        core items stand in by id (their prerequisites never point into an
        extension). The pack takes its own library_id's place in priority.
        The pack's documents are read from its unpacked members (nothing is decompressed again).
        """
        from . import content_library_merge as merge
        manifest = report.manifest
        payloads = {}
        for name, path in report.teaching_documents:
            raw = _no_links(Path(unpacked) / path, self.root).read_text("utf-8")
            payloads[name] = content_pack.decode_value(json.loads(raw)["payload"])
            del raw
        candidate = merge.ExtensionLibrary(manifest["library_id"], manifest, payloads)
        libraries, placed = [], False
        for entry in rules.effective_entries(registry):
            if entry["library_id"] == manifest["library_id"]:
                libraries.append(candidate)
                placed = True
                continue
            if entry["source"]["kind"] != "file" or entry["profile"] == "core":
                continue
            layer = content_pack.LibraryLayer(entry, self.root / entry["path"])
            if layer.damaged:
                continue
            try:
                libraries.append(merge.ExtensionLibrary(layer.library_id, layer.manifest, {
                    name: layer.read_namespace(name) for name in sorted(layer.teaching)}))
            except (OSError, ValueError, RecursionError):
                continue
        if not placed:
            libraries.append(candidate)
        return merge.offline_merge_problems(core_items={cid: {} for cid in catalogue}, extensions=libraries,
                                            overrides_accepted=rules.accepted_overrides(registry))

    def discard(self, inspection):
        shutil.rmtree(inspection.staging, ignore_errors=True)

    def install(self, inspection, *, accept_missing_references=False, accept_overrides=False,
                confirm_duplicate=False, now=None):
        """Copy the staged pack into the library root and register it pending restart.

        All previously imported versions of this library are retained; this newly imported
        version becomes the active version by default (most recently imported). Importing
        an exact duplicate version requires ``confirm_duplicate=True``.

        prepare_install (files; on a worker with snapshot()) and commit_install
        (the registry write, on the store's thread) are its two halves.
        """
        return self.commit_install(self.prepare_install(
            inspection, accept_missing_references=accept_missing_references, accept_overrides=accept_overrides,
            confirm_duplicate=confirm_duplicate, now=now))

    def commit_install(self, prepared):
        """Write the registry prepare_install made (store thread). Refused, and the new folder removed, when the
        registry changed since it was prepared. The staging folder goes either way."""
        if not prepared.inspection.staging.is_dir():
            raise ValueError("此安装已经结束，请重新选择内容库文件。")
        try:
            if self.registry() != prepared.base:
                raise ValueError("内容库设置在安装期间有了变化，请重新添加这个内容库文件。")
            if not prepared.still_owns_target(self.root):
                raise ValueError("待安装的内容库目录已失效，请重新添加这个内容库文件。")
            entry = prepared.entry
            for key in [k for k in self._manifests if k[0] == entry["library_id"]]:
                self._manifests.pop(key, None)
            registry = rules.validate_registry(prepared.registry)
            self._persist_registry(registry)
        except BaseException:
            self._discard_unregistered(prepared)
            raise
        else:
            # The database owns this version now, even if a listener or the mirror fails.
            self._clear_bundled_notice()
            try:
                self._notify_registry_saved(registry)
            except Exception as error:
                record_error("content_library", "notify_install", error)
                raise PendingRegistryMirrorError(
                    "安装已保存，内容库同步未完成。请重新打开应用重试同步，无需重复安装。"
                ) from error
            try:
                self.write_mirror(registry)
            except OSError as error:
                record_error("content_library", "publish_install", error)
                raise PendingRegistryMirrorError(
                    "安装已保存，内容库镜像会在下次启动时重试更新。无需重复安装。"
                ) from error
            return entry
        finally:
            self.discard(prepared.inspection)

    def _discard_unregistered(self, prepared):
        """Never remove an active or retained version, even on a late callback."""
        try:
            registry = self.registry()
            if any(self.root / version["path"] == prepared.target
                   for library in registry["libraries"] for version in rules.library_versions(library)):
                return
            if prepared.still_owns_target(self.root):
                _remove_tree(self.root, prepared.target)
        except (OSError, sqlite3.Error, ValueError) as error:
            # If the registry itself is unreadable, keep the files and original failure.
            record_error("content_library", "discard_install", error)

    def abandon_install(self, prepared):
        """A prepared install that is not committed: its new folder and the staging go."""
        if prepared.inspection.staging.is_dir():
            self._discard_unregistered(prepared)
            self.discard(prepared.inspection)

    def prepare_install(self, inspection, *, accept_missing_references=False, accept_overrides=False,
                        confirm_duplicate=False, now=None):
        """install() without its registry write: the re-check and the move of the unpacked members into a fresh
        folder; reads only files on a snapshot(). Returns a PreparedInstall for commit_install; the staging goes
        on failure, and the installed libraries are untouched until commit_install writes the registry."""
        try:
            registry = self.registry()
            base = json.loads(json.dumps(registry))
            report = self._recheck_unpacked(inspection, registry)  # the staged members, re-checked
            refusal = rules.install_refusal(report)
            if refusal:
                raise ValueError(refusal)
            precheck = self._precheck(report, registry, inspection.unpacked)
            blocking = precheck.blocking_reasons()
            if blocking and (precheck.refusals() or not accept_missing_references):
                raise ValueError("；".join(blocking))
            if precheck.needs_duplicate_confirmation and not confirm_duplicate:
                raise ValueError("检测到相同版本的内容库，需要额外确认后才能重复导入。")
            manifest = report.manifest
            accepted = self._accepted_override_ids(manifest, registry, accept_overrides)
            existing = rules.registry_entry(registry, manifest["library_id"])
            # Review never delete or overwrite a folder this process may
            # still read; each import gets a fresh <version>.<sha 8>[-N] folder
            # and all previous versions remain retained until explicitly deleted.
            relative = self._fresh_path(manifest)
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            # An update keeps the learner's switch: a library that was turned off stays off (native8).
            enabled = existing is None or bool(existing["enabled"])
            version_record = {
                "library_version": manifest["library_version"],
                "version_scheme": manifest["version_scheme"],
                "content_sha256": manifest["content_sha256"],
                "installed_at_utc": rules.now_utc_text(now or utc_now()),
                "source": {"kind": "file", "name": inspection.source_name, "sha256": inspection.source_sha256,
                           **rules.source_signature_fields(report, registry)},
                "path": relative,
                "summary": rules.manifest_summary(manifest),
            }
            registry, entry = rules.with_installed_version(
                registry, version_record,
                profile=manifest["profile"], library_id=manifest["library_id"], enabled=enabled,
            )
            if accepted is not None:
                registry = rules.with_accepted_overrides(registry, entry["library_id"], accepted)
            drop_pending = tuple(p for p in (entry["library_id"], relative) if p in registry.get("pending_delete", ()))
            if drop_pending:
                registry = rules.with_pending_delete(registry, drop=drop_pending)
            # Finish validation and indexing before a single same-volume move.
            source = Path(inspection.unpacked)
            self._write_indexes(source, manifest)
            prepared = PreparedInstall(inspection=inspection, base=base, registry=rules.validate_registry(registry),
                                       entry=entry, target=target, directory_stat=source.stat(),
                                       manifest_stat=(source / rules.MANIFEST_FILE).stat())
            self._move_prechecked(inspection, target, base)
            return prepared
        except BaseException:
            self.discard(inspection)
            raise

    def _move_prechecked(self, inspection, target, registry):
        """Tolerate a short Windows sharing conflict without replacing another installation."""
        source = Path(inspection.unpacked)
        delays = iter((0.025, 0.075))
        while True:
            try:
                source.rename(target)
                return
            except OSError as error:
                # Only native Windows access/sharing/lock errors are candidates.
                # A collision, a missing source or a different error ends this install.
                delay = next(delays, None)
                if (getattr(error, "winerror", None) not in (5, 32, 33) or delay is None
                        or not source.is_dir() or target.exists() or target.is_symlink()):
                    raise
                sleep(delay)
                if _no_links(target, self.root).exists():
                    raise
                self._recheck_unpacked(inspection, registry)

    @staticmethod
    def _write_indexes(directory, manifest):
        """The indexes that let the next start read this library on demand; best effort.

        A document that cannot be indexed or a folder that cannot be written
        never fails the install: that start reads the document whole, as
        before, and tries again.
        """
        try:
            layer = content_pack.LibraryLayer(
                {"library_id": manifest["library_id"], "content_sha256": manifest["content_sha256"]}, directory)
            for name in sorted(layer.teaching):
                layer.build_index(name, validate=False)  # the precheck of this install decoded every document
        except (OSError, ValueError, RecursionError, MemoryError):
            pass

    def _fresh_path(self, manifest):
        """<library_id>/<version>.<content sha 8>, suffixed when that folder exists."""
        base = f"{manifest['library_id']}/{manifest['library_version']}.{manifest['content_sha256'][:8]}"
        relative, number = base, 1
        while (self.root / relative).exists() or (self.root / relative).is_symlink():
            number += 1
            relative = f"{base}-{number}"
        return rules.relative_path(relative)

    @staticmethod
    def _accepted_override_ids(manifest, registry, accept_overrides):
        """Override ids to record for this library, or None to leave overrides_accepted untouched."""
        declared = [row["id"] for row in manifest["overrides"]]
        library_id = manifest["library_id"]
        if accept_overrides is True:
            chosen = declared
        elif accept_overrides is False or accept_overrides is None:
            previous = [row["id"] for row in registry.get("overrides_accepted", ()) if row["library_id"] == library_id]
            kept = [cid for cid in previous if cid in set(declared)]
            return kept if kept != previous else None
        else:
            if isinstance(accept_overrides, (str, bytes)):
                raise ValueError("请选择要接受的替代项。")
            chosen = list(dict.fromkeys(accept_overrides))
            unknown = [cid for cid in chosen if cid not in set(declared)]
            if unknown:
                raise ValueError("只能接受本库在 overrides 中声明的替代项：" + unknown[0])
        if chosen and manifest["profile"] == "core":
            raise ValueError("核心库不需要接受替代。")
        return chosen

    def trust_signing_key(self, public_key_id, public_key, *, now=None):
        """TOFU: record one learner-confirmed signing key in the registry.

        The same key again is a no-op; a known key id with another public key
        is refused (ValueError). Written through the registry's set_setting.
        """
        return self._write(rules.with_trusted_key(self.registry(), public_key_id, public_key, now=now or utc_now()))

    # ------------------------------------------------------------ enable / remove

    def set_enabled(self, library_id, enabled):
        registry = self.registry()
        entry = rules.registry_entry(registry, library_id)
        if entry is None:
            raise ValueError("没有这个内容库。")
        if library_id == rules.CORE_LIBRARY_ID:
            raise ValueError("核心库始终启用。")
        if enabled and entry is rules.integrated_curriculum(registry):
            raise ValueError("此扩展已整合至核心内容库，无需重复启用。")
        if entry["enabled"] == bool(enabled) and not (enabled and entry["state"] == "damaged"):
            return entry
        entry["enabled"] = bool(enabled)
        if entry["state"] != "damaged" or entry["enabled"]:
            # Enabling a damaged library retries it at the next start.
            entry["state"] = "pending_restart"
        self._write(registry)
        self._clear_bundled_notice()
        return entry

    # ------------------------------------------------------------ version selection / deletion

    def select_bundled_core(self):
        """Switch kanamemory.core to the built-in bundled core, retaining all imported core versions."""
        registry = self.registry()
        updated, entry, changed = rules.with_selected_bundled_core(
            registry, content_pack.bundled_stamp(), loaded_registry=content_pack.loaded_registry(),
        )
        if changed:
            self._write(updated)
            self._clear_bundled_notice()
        return {"entry": entry, "changed": changed, "needs_restart": self.pending_restart()}

    def select_version(self, library_id, version_key):
        """Switch ``library_id`` to a retained version (or bundled core for CORE_LIBRARY_ID)."""
        if version_key == rules.BUNDLED_VERSION_KEY:
            if library_id != rules.CORE_LIBRARY_ID:
                raise ValueError("只有核心库有内置版本。")
            return self.select_bundled_core()
        registry = self.registry()
        updated, entry, changed = rules.with_selected_version(
            registry, library_id, version_key, loaded_registry=content_pack.loaded_registry(),
        )
        if changed:
            self._write(updated)
            self._clear_bundled_notice()
        return {"entry": entry, "changed": changed, "needs_restart": self.pending_restart()}

    def deletion_notice(self, library_id, version_keys):
        """Confirmation message for deleting one or more imported versions."""
        registry = self.registry()
        entry = rules.registry_entry(registry, library_id)
        if entry is None:
            raise ValueError("没有这个内容库。")
        targets = list(dict.fromkeys(version_keys))
        if not targets:
            raise ValueError("请先选择要删除的版本。")
        if rules.BUNDLED_VERSION_KEY in targets:
            raise ValueError("内置核心库不能删除。")
        versions = rules.library_versions(entry)
        by_path = {item["path"]: item for item in versions}
        if any(path not in by_path for path in targets):
            raise ValueError("包含不存在的版本记录，请刷新后重试。")
        remaining = [item for item in versions if item["path"] not in set(targets)]
        active_deleted = entry["source"]["kind"] == "file" and entry["path"] in set(targets)
        count = len(targets)
        if not active_deleted:
            return f"将删除所选的 {count} 个非当前版本，释放存储空间；当前使用版本与学习进度不受影响。"
        if library_id == rules.CORE_LIBRARY_ID:
            if remaining:
                fallback = max(remaining, key=lambda item: (item["installed_at_utc"], item["path"]))
                return (
                    f"将删除所选的 {count} 个核心库版本（含当前版本）；删除后自动切换为最近导入的 "
                    f"{fallback['library_version']}，学习进度保留，重启后生效。"
                )
            return (
                f"将删除所选的 {count} 个核心库版本（含当前版本）；删除后自动恢复为内置核心库，"
                "学习进度保留，重启后生效。"
            )
        if remaining:
            fallback = max(remaining, key=lambda item: (item["installed_at_utc"], item["path"]))
            return (
                f"将删除所选的 {count} 个版本（含当前版本）；删除后自动切换为最近导入的 "
                f"{fallback['library_version']}，学习进度保留，重启后生效。"
            )
        learned = len(self._provided_ids(entry) & self.learned_ids())
        return (
            f"将删除该库的全部 {count} 个版本并移除此内容库；已学项 {learned} 个将变为孤儿，进度保留；"
            "再次导入相同 library_id 即恢复。重启后生效。"
        )

    def delete_versions(self, library_id, version_keys):
        """Delete one or more retained imported versions (single or batch).

        Folders not currently read by this process are deleted immediately; folders still read
        stay safely in pending_delete until the next startup_sync.
        """
        registry = self.registry()
        updated, info = rules.with_deleted_versions(
            registry, library_id, version_keys,
            stamp=content_pack.bundled_stamp(),
            loaded_registry=content_pack.loaded_registry(),
        )
        updated = self._publish_removal(updated)
        if info["active_changed"]:
            self._clear_bundled_notice()
        for key in [k for k in self._manifests if k[0] == library_id]:
            self._manifests.pop(key, None)
        finished = set(self._finish_pending_deletions(updated))
        pending = [path for path in info["deleted_paths"] if path not in finished]
        return {**info, "needs_restart": self.pending_restart(), "cleanup_pending_paths": pending}

    def removal_notice(self, library_id):
        """Text for the confirmation page: learned items that become orphans."""
        registry = self.registry()
        entry = rules.registry_entry(registry, library_id)
        if entry is None:
            raise ValueError("没有这个内容库。")
        versions = rules.library_versions(entry)
        learned = len(self._provided_ids(entry) & self.learned_ids())
        if library_id == rules.CORE_LIBRARY_ID:
            if not versions:
                raise ValueError("内置核心库不能移除。")
            return (
                f"将删除已导入的 {len(versions)} 个核心库版本并恢复为内置核心库；"
                f"已学项 {learned} 个的内容以内置库为准，进度保留。重启后生效。"
            )
        return (
            f"将移除此内容库及其全部 {len(versions)} 个版本；已学项 {learned} 个将变为孤儿，进度保留；"
            "再次导入相同 library_id 即恢复。重启后生效。"
        )

    def remove(self, library_id):
        registry = self.registry()
        entry = rules.registry_entry(registry, library_id)
        if entry is None:
            raise ValueError("没有这个内容库。")
        versions = rules.library_versions(entry)
        if entry["source"]["kind"] == "bundled" and not versions:
            raise ValueError("内置核心库不能移除。")
        if versions:
            self.delete_versions(library_id, [item["path"] for item in versions])
            return self.registry()
        if library_id == rules.CORE_LIBRARY_ID:
            replacement = rules.core_entry(content_pack.bundled_stamp())
            replacement["state"] = "pending_restart"
            registry["libraries"][registry["libraries"].index(entry)] = replacement
        else:
            if any(row["library_id"] == library_id for row in registry.get("overrides_accepted", ())):
                registry = rules.with_accepted_overrides(registry, library_id, ())
                entry = rules.registry_entry(registry, library_id)
            registry["libraries"].remove(entry)
            registry["priority"].remove(library_id)
        registry = rules.with_pending_delete(registry, add=(entry["library_id"],))
        registry = self._publish_removal(registry)
        self._clear_bundled_notice()
        self._manifests.pop((entry["library_id"], entry["content_sha256"]), None)
        return registry
