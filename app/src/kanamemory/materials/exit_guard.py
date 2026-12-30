"""Normal app exit only. No installation, identity discovery or store close."""
from threading import get_ident


def prepare_private_exit(app):
    """Return a local finish action or veto by returning None.

    Run after the existing draft guards, while the editor still owns its page.
    The finish action must run only after the app checkpoint and archive succeed.
    """
    def installed():
        return getattr(app, "_private_material_preview_bridge", None)

    bridge = installed()
    if bridge is None:
        return lambda: installed() is None

    from ..backup_runtime import is_busy, is_closing, reopen_failed
    from ..material_runtime import file_busy
    from .recovery_bridge import PrivateRecoveryBridge

    if (type(bridge) is not PrivateRecoveryBridge or bridge.host._app is not app
            or get_ident() != bridge._thread or is_closing(app)):
        return None
    host = bridge.host
    manager = bridge._manager
    panel = host._panel
    token = getattr(app, "_page_token", None)
    if token is None:
        return None
    if panel is None:
        if (manager is not None or host.lease is not None or bridge._original is not None
                or bridge._gate_task is not None):
            return None  # A gate or retained draft must stay owned by the original visit.
        lease, epoch = None, host._epoch
        recovery = visit = active = None
    else:
        recovery = manager.recovery if manager is not None else None
        visit = getattr(recovery, "panel_visit", None)
        if not isinstance(visit, tuple) or len(visit) != 3 or recovery.panel is not panel:
            return None
        lease, epoch, mounted_token = visit
        active = host._candidate_active
        if lease is None or mounted_token != token or not callable(active):
            return None

    def same():
        return (installed() is bridge and host._original_drafts is bridge and host._app is app
                and app._page_token == token and host.lease is lease and host._epoch == epoch
                and host._panel is panel and bridge._manager is manager
                and host._recovery_payload is None and not host._mounting
                and not host._leaving and not host._handoff_preparing
                and not bridge._departing and bridge._preview is None
                and not is_busy(app) and not reopen_failed(app) and not file_busy(app)
                and (panel is None or (host._token == token and host._candidate_active is active
                    and not panel._busy and not panel._closed
                    and not manager._confirming and manager.recovery is recovery and recovery.panel is panel
                    and recovery.panel_visit is visit)))

    def current():
        # Source and ownership checks can invoke host callbacks.
        return same() and (bridge.attached() if panel is None else host._active(epoch)) and same()

    if getattr(bridge, "_checking_exit", False):
        return None
    bridge._checking_exit = True
    try:
        if not current():
            return None
        if panel is not None and (not panel.flush_for_app_exit() or not current()):
            return None
    except Exception:
        return None  # Never expose provider details or paths to an alert.
    finally:
        bridge._checking_exit = False

    used = False

    def finish():
        nonlocal used
        if used:
            return False
        used = True
        try:
            if not is_closing(app) or not current():
                return False
            if panel is not None and panel._session is not None:
                if (panel.checkpoint_for_recovery() != panel._saved
                        or panel._uncommitted_draft is not None or not panel._saved_verified):
                    return False
            return (same() and bridge.before_store_change(lease) is True
                    and installed() is bridge and app._page_token == token
                    and host.lease is None and host._recovery_payload is None
                    and not is_busy(app) and not file_busy(app) and not reopen_failed(app))
        except Exception:
            return False

    return finish
