"""Web adapter layer over KanaMemory's Python domain and use-case services.

This package mirrors the mobile app's navigation, chrome, session, and page
contracts without importing Toga, ui_components, or kanamemory.app.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from importlib import import_module
import os
from pathlib import Path

__all__ = [
    "StoreActor",
    "WebCapabilities",
    "WebPageSnapshot",
    "WebPlatform",
    "WebRuntime",
    "WebServer",
    "WebShellController",
    "create_web_server",
]


def __getattr__(name):
    # The course catalogue is frozen on import. Wait for the host's paths first.
    if name not in __all__:
        raise AttributeError(name)
    module = ("server" if name in {"WebServer", "create_web_server"} else
              "shell" if name in {"WebPageSnapshot", "WebShellController"} else "actor")
    return getattr(import_module(f".{module}", __name__), name)


@contextmanager
def content_environment(data_dir, content_root):
    """Use the same isolated bundle and library mirror for imports and serving."""
    with ExitStack() as stack:
        lib_root = Path(data_dir).resolve() / "content_libraries"
        lib_root.mkdir(parents=True, exist_ok=True)
        for key in ("KANAMEMORY_LIBRARY_ROOT", "KANAMEMORY_TEACHING_PACK"):
            if key in os.environ:
                stack.callback(os.environ.__setitem__, key, os.environ[key])
            else:
                stack.callback(os.environ.pop, key, None)
        os.environ["KANAMEMORY_LIBRARY_ROOT"] = str(lib_root)
        if content_root is not None:
            os.environ.pop("KANAMEMORY_TEACHING_PACK", None)
            content_root = Path(content_root).resolve()
        from ..content_pack import bundled_resources
        with bundled_resources(content_root):
            yield
