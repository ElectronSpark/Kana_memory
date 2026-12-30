"""Optional host wiring. No release, approvals or personal data originate here."""
from __future__ import annotations

from .diagnostic_events import record_error


def startup(app):
    """Keep the serving identity together with the session it gates."""
    try:
        app._course_speech_sync = app.content_library_service().startup_sync()
    except Exception as error:
        app._course_speech_sync = None
        record_error("content_library", "sync", error)


def detach(app):
    session = getattr(app, "_course_speech_session", None)
    if session is not None:
        from .speech_session import end_session
        try:
            end_session(app, session)
        except Exception as exc:
            # end_session invalidates the binding before attempting platform stop.
            record_error("course_speech", "detach", exc)


def _served(app, service, registry):
    from . import content_library_rules as rules
    from .speech_session import served_core

    if (registry is None or service.root_mismatch()
            or service.pending_restart(registry=registry)):
        return None
    current = served_core(getattr(app, "_course_speech_sync", None))
    entry = rules.registry_entry(registry, rules.CORE_LIBRARY_ID)
    # The saved registry can block use but can never select a release.
    if (not current or not entry or entry["state"] != "ready" or not entry["enabled"]
            or entry["source"]["kind"] != current.source or entry["library_version"] != current.version
            or current.source == "file" and entry["content_sha256"] != current.sha256):
        return None
    return current


def registry_saved(app, service, registry):
    """After the write, including if subsequent mirror publication fails."""
    if service.store is not app.store or getattr(app, "_course_speech_session", None) is None:
        return
    try:
        current = _served(app, service, registry)
        if current and current == app._course_speech_source["approved"]:
            return
    except Exception as exc:
        record_error("course_speech", "registry", exc)
    detach(app)


async def _load(app, session):
    try:
        await session.load()
    except Exception as exc:
        record_error("course_speech", "load", exc)
        if getattr(app, "_course_speech_session", None) is session:
            detach(app)


def resume(app):
    """The trusted host may supply bounded, pre-reviewed inputs. No discovery."""
    source = getattr(app, "_course_speech_source", None)
    if source is None or getattr(app, "_course_speech_sync", None) is None:
        detach(app)
        return
    from . import backup_runtime
    from .content_library_service import registry_for_availability
    from .speech_session import begin_session

    if backup_runtime.is_closing(app) or backup_runtime.is_busy(app) or backup_runtime.reopen_failed(app):
        return
    try:
        current = _served(app, app.content_library_service(), registry_for_availability(app.store))
        session = begin_session(app, served=current, **source)
        if session is not None:
            return app.loop.create_task(_load(app, session))
    except Exception as exc:
        record_error("course_speech", "resume", exc)
        detach(app)
