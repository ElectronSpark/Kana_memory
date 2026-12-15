"""Read-only snapshots for the Windows core pack install tests, never shipped with the app."""
import os
from pathlib import Path


def _readers(files):
    """Restart Manager reports affected processes, not proof of what denied a rename."""
    import ctypes as c
    from ctypes import wintypes as w

    class Process(c.Structure):
        _fields_ = [("pid", w.DWORD), ("started", w.FILETIME), ("app", w.WCHAR * 256),
                    ("service", w.WCHAR * 64), ("kind", c.c_int), ("status", w.ULONG),
                    ("session", w.DWORD), ("restartable", w.BOOL)]

    api = c.WinDLL("rstrtmgr.dll", winmode=0x800)  # System32 only
    session = w.DWORD()
    code = api.RmStartSession(c.byref(session), 0, c.create_unicode_buffer(33))
    if code:
        raise c.WinError(code)
    try:
        names = (w.LPCWSTR * len(files))(*(str(file) for file in files))
        code = api.RmRegisterResources(session, len(files), names, 0, None, 0, None)
        if code:
            raise c.WinError(code)
        needed, size, reasons = w.UINT(), w.UINT(8), w.DWORD()
        for _ in range(3):
            rows = (Process * size.value)()
            code = api.RmGetList(session, c.byref(needed), c.byref(size), rows, c.byref(reasons))
            if code == 0:
                return sorted({rows[i].pid for i in range(size.value)})
            if code != 234 or not 1 <= needed.value <= 256:  # ERROR_MORE_DATA
                break
            size.value = needed.value
        raise c.WinError(code)
    finally:
        api.RmEndSession(session)


def observe_core_move(inspection, monkeypatch, request):
    """Capture only this synthetic pack, immediately before retries or staging cleanup."""
    if os.name != "nt":
        return
    source = Path(inspection.unpacked)
    files = tuple(file for file in source.rglob("*") if file.is_file() and not file.is_symlink()
                  and file.resolve().is_relative_to(source.resolve()))
    original = Path.rename

    def rename(path, *args, **kwargs):
        try:
            return original(path, *args, **kwargs)
        except OSError as error:
            code = getattr(error, "winerror", None)
            if path == source and code in (5, 32, 33):
                try:
                    pids = _readers(files)
                    others = [pid for pid in pids if pid != os.getpid()]
                    result = f"test_process={os.getpid() in pids} other_pids={others}"
                except Exception as why:
                    # A diagnostic must never replace the original failure or block the retry.
                    result = f"unavailable={type(why).__name__} code={getattr(why, 'winerror', None)}"
                note = f"winerror={code} staged_files={len(files)} {result}"
                request.node.user_properties.append(("core_move_readers", note))
                if hasattr(error, "add_note"):
                    error.add_note(note)
            raise

    monkeypatch.setattr(Path, "rename", rename)
