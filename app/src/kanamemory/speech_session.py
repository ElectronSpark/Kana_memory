"""Read-only course identity and optional UI-loop boundaries. No startup hook."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .content_library_rules import CORE_LIBRARY_ID
from .speech_host import bind_prompt_pack
from .speech_install import SpeechInstaller
from .speech_pack import _digest


@dataclass(frozen=True)
class CoreEdition:
    """An authority names the exact core, not just a lesson ID or a display version."""

    source: str
    version: str
    sha256: str


def core_edition(entry, *, bundled_stamp=None):
    """Use the ready *served* core and, for bundled content, its already verified stamp."""
    if (not isinstance(entry, Mapping) or entry.get("library_id") != CORE_LIBRARY_ID
            or entry.get("state") != "ready" or entry.get("enabled") is not True
            or not isinstance(entry.get("source"), Mapping)):
        return None
    version = entry.get("library_version")
    source = entry["source"].get("kind")
    if source == "bundled":
        if (not isinstance(bundled_stamp, Mapping) or bundled_stamp.get("library_id") != CORE_LIBRARY_ID
                or bundled_stamp.get("library_version") != version):
            return None
        digest = bundled_stamp.get("teaching_content_sha256")
    elif source == "file":
        digest = entry.get("content_sha256")
    else:
        return None
    if not isinstance(version, str) or not version.strip() or not _digest(digest):
        return None
    return CoreEdition(source, version, digest)


def served_core(sync_status):
    """Resolve the running process's core after a successful library sync.

    The host passes the existing startup_sync result, never the next registry.
    This function neither initiates synchronization nor opens a learner store.
    """
    if (not isinstance(sync_status, Mapping) or sync_status.get("root_mismatch") is not False
            or sync_status.get("pending_restart") is not False):
        return None
    from . import content_library_rules as rules, content_pack as pack

    try:
        registry = pack.active_registry()
        entry = rules.registry_entry(registry, CORE_LIBRARY_ID) if registry is not None else None
        layers = [layer for layer in pack.library_layers() if layer.library_id == CORE_LIBRARY_ID]
        if registry is None or (entry and entry["source"]["kind"] == "bundled"):
            if layers or pack.pack_path() != pack.bundled_teaching()[1]:
                return None
            stamp = pack.bundled_stamp()
            return core_edition(entry or rules.core_entry(stamp), bundled_stamp=stamp)
        edition = core_edition(entry)
        if not edition or len(layers) != 1:
            return None
        layer = layers[0]
        if (layer.damaged or layer.teaching_pack is None or layer.teaching_pack != pack.pack_path()
                or not layer.teaching_pack.is_file()
                or layer.directory != pack.library_root() / entry["path"]
                or layer.manifest["library_id"] != CORE_LIBRARY_ID
                or layer.manifest["library_version"] != edition.version
                or layer.manifest["content_sha256"] != edition.sha256
                or pack.library_status().get(CORE_LIBRARY_ID, {}).get("state") != "ready"):
            return None
        return edition
    except (OSError, ValueError, KeyError, TypeError):
        return None


def end_session(app, session):
    """Retire this exact binding, without removing the installation or the saved selection."""
    if not isinstance(session, SpeechInstaller) or getattr(app, "_course_speech_session", None) is not session:
        return False
    app._course_speech_session = None
    session._retire()
    bind_prompt_pack(app, None)
    return True


def begin_session(app, root, *, served, approved, catalogue, lessons, releases):
    """Replace synchronously at a lifecycle boundary. Only schedule the returned handle's load().

    served comes from served_core on the active core. approved and releases come
    from the same external authority. Pass no approval while a switch is unsettled.
    """
    previous = getattr(app, "_course_speech_session", None)
    if not end_session(app, previous):
        bind_prompt_pack(app, None)
    if (not isinstance(served, CoreEdition) or served != approved or not _digest(served.sha256)
            or served.source not in ("file", "bundled") or not isinstance(served.version, str)
            or not served.version.strip() or not releases or not catalogue or not lessons
            or any(getattr(app, key, None) is None for key in ("store", "learning_store", "platform"))):
        return None
    try:
        session = SpeechInstaller(app, root, catalogue=catalogue, lessons=lessons, releases=releases)
    except (TypeError, ValueError, OSError):
        return None
    app._course_speech_session = session
    return session
