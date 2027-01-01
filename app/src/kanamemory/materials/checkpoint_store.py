"""Optional private checkpoint files; explicit root/profile only, no app settings."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
import os
import stat

from .local_pack import LocalWriteCommittedError, LocalWriteConflictError, read_local, write_local
from .private_session import validate_checkpoint
from .production import encoded, fields, fingerprint, text

FORMAT = "kanamemory-private-checkpoints"
MAX_SLOTS = 255  # All nonempty selections of one bounded eight-entry package.


def _digest(value):
    if not isinstance(value, str) or re.fullmatch("[a-f0-9]{64}", value) is None:
        raise ValueError("包或选择标识无效。")
    return value


def _selection(ids):
    if not isinstance(ids, (list, tuple)) or not 1 <= len(ids) <= 8:
        raise ValueError("选择范围无效。")
    for identity in ids:
        _digest(identity)
    if len(set(ids)) != len(ids):
        raise ValueError("选择项重复。")
    return fingerprint(["private-selection-v1", sorted(ids)])


def _normal_path(path, *, directory):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) &
            getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            or not directory and info.st_nlink > 1):
        raise ValueError("私有保存位置不是独立的普通文件或目录。")
    return info


class PrivateCheckpointStore:
    """Host-owned adapter for panel.load_checkpoint/save_checkpoint.

    The host supplies a private absolute directory and a stable profile ID,
    never its display name. No directory is made merely to read an absent pack.
    """
    def __init__(self, private_root, profile_id):
        text(profile_id, 160)
        root = Path(private_root)
        if not root.is_absolute():
            raise ValueError("请明确提供私有保存目录的绝对位置。")
        if ".." in root.parts:
            raise ValueError("私有保存目录不得包含上级跳转。")
        if os.name == "nt":
            # Keep the explicitly supplied location, but support long Unicode
            # directories even when the Python host lacks a long-path manifest.
            slash = chr(92)
            prefix = slash * 2 + "?" + slash
            raw = str(root)
            if not raw.startswith(prefix):
                root = Path(prefix + "UNC" + slash + raw[2:] if raw.startswith(slash * 2) else prefix + raw)
        for component in (root, *root.parents):
            _normal_path(component, directory=True)
        self._root = root.resolve()
        self._profile = fingerprint(["private-material-profile-v1", profile_id])
        info = _normal_path(self._root, directory=True)
        self._root_identity = (info.st_dev, info.st_ino) if info else None

    def _root_ok(self, *, create=False):
        for component in (self._root, *self._root.parents):
            _normal_path(component, directory=True)
        if self._root.resolve() != self._root:
            raise ValueError("私有保存目录已变化。")
        info = _normal_path(self._root, directory=True)
        if info is None and create:
            self._root.mkdir(parents=True, exist_ok=True)
            info = _normal_path(self._root, directory=True)
        if info is not None:
            identity = info.st_dev, info.st_ino
            if self._root_identity is not None and identity != self._root_identity:
                raise ValueError("私有保存目录已更换。")
            self._root_identity = identity
        elif self._root_identity is not None:
            raise ValueError("私有保存目录已移除。")
        return info is not None

    def _path(self, pack, *, previous=False):
        _digest(pack)
        name = f"material-checkpoint-v1-{self._profile}-{pack}"
        return self._root / (name + (".previous.json" if previous else ".json"))

    def _safe_file(self, path):
        self._root_ok()
        if path.parent != self._root or path.resolve().parent != self._root:
            raise ValueError("文件不属于此私有保存目录。")
        _normal_path(path, directory=False)
        _normal_path(path.with_name(path.name + ".lock"), directory=False)

    def _validate(self, value, pack):
        encoded(value)
        fields(value, "payload sha256")
        body = value["payload"]
        fields(body, "format version profile pack_sha256 slots latest")
        _digest(body["latest"])
        if (body["format"] != FORMAT or type(body["version"]) is not int or body["version"] != 1
                or body["profile"] != self._profile or body["pack_sha256"] != pack
                or not isinstance(body["slots"], dict) or not 1 <= len(body["slots"]) <= MAX_SLOTS
                or body["latest"] not in body["slots"] or value["sha256"] != fingerprint(body)):
            raise ValueError("私有检查点容器与档案、包或版本不匹配。")
        for key, checkpoint in body["slots"].items():
            row = validate_checkpoint(checkpoint)
            if row["pack_sha256"] != pack or key != _selection(row["entry_ids"]):
                raise ValueError("私有检查点串入其他包或选择。")
        return deepcopy(value)

    def _read(self, pack, *, previous=False):
        path = self._path(pack, previous=previous)
        self._safe_file(path)
        try:
            return read_local(path, validator=lambda v: self._validate(v, pack))
        except FileNotFoundError:
            return None

    def load_checkpoint(self, pack_sha256, entry_ids=None):
        key = _selection(entry_ids) if entry_ids is not None else None
        value = self._read(pack_sha256)
        if value is None:
            return None
        body = value["payload"]
        return deepcopy(body["slots"].get(key or body["latest"]))

    def load_previous(self, pack_sha256, entry_ids):
        """Explicit recovery copy only; never silently fallback during normal load."""
        key = _selection(entry_ids)
        value = self._read(pack_sha256, previous=True)
        return deepcopy(value["payload"]["slots"].get(key)) if value else None

    def save_checkpoint(self, expected, proposed, guard):
        proposed = validate_checkpoint(proposed)
        pack, key = proposed["pack_sha256"], _selection(proposed["entry_ids"])
        if expected is not None:
            expected = validate_checkpoint(expected)
            if expected["pack_sha256"] != pack or _selection(expected["entry_ids"]) != key:
                raise ValueError("待保存的检查点不属于原选择。")
        if not callable(guard):
            raise ValueError("保存需要当前页面与档案守卫。")
        path = self._path(pack)

        def current_scope():
            self._safe_file(path)
            active = guard() is True
            self._safe_file(path)
            return active

        if not current_scope():
            raise ValueError("保存页面或档案已失效。")
        for _ in range(3):
            before = self._read(pack)
            old = before["payload"]["slots"].get(key) if before else None
            if old == proposed:
                if not current_scope():
                    raise ValueError("保存页面或档案已失效。")
                return  # Idempotent retry, not a new latest-open event.
            if old != expected:
                raise LocalWriteConflictError("这份选择的记录已变化，未覆盖。")
            body = deepcopy(before["payload"]) if before else {
                "format": FORMAT, "version": 1, "profile": self._profile,
                "pack_sha256": pack, "slots": {}, "latest": key}
            body["slots"][key], body["latest"] = deepcopy(proposed), key
            value = {"payload": body, "sha256": fingerprint(body)}
            self._validate(value, pack)
            if not current_scope():
                raise ValueError("保存页面或档案已失效。")
            self._root_ok(create=True)

            def commit_guard():
                if not current_scope():
                    return False
                # Under the main file's exclusive lock, keep the previous valid
                # container before publishing a replacement. A failure here
                # leaves the main file untouched. Each replace is atomic.
                if before is not None:
                    previous_path = self._path(pack, previous=True)
                    self._safe_file(previous_path)
                    previous = self._read(pack, previous=True)
                    if previous != before:
                        def previous_scope():
                            self._safe_file(previous_path)
                            active = current_scope()
                            self._safe_file(previous_path)
                            return active
                        try:
                            write_local(previous_path, before, validator=lambda v: self._validate(v, pack),
                                        expected_sha256=fingerprint(previous) if previous else None,
                                        commit_guard=previous_scope)
                        except LocalWriteCommittedError as exc:
                            raise OSError("恢复副本已保存，主文件尚未更新；请回读重试。") from exc
                return current_scope()

            try:
                write_local(path, value, validator=lambda v: self._validate(v, pack),
                            expected_sha256=fingerprint(before) if before else None, commit_guard=commit_guard)
                return
            except LocalWriteCommittedError:
                saved = self._read(pack)
                if saved and saved["payload"]["slots"].get(key) == proposed and current_scope():
                    return
                raise
            except LocalWriteConflictError:
                # Another selection may have won the whole-container CAS.
                # Re-read and merge boundedly; a changed target slot still fails.
                if not current_scope():
                    raise ValueError("保存页面或档案已失效。") from None
        raise LocalWriteConflictError("私有记录持续变化，请保留草稿后重试。")
