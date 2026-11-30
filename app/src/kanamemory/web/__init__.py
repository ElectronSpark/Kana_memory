"""Web adapter layer over KanaMemory's Python domain and use-case services.

This package mirrors the mobile app's navigation, chrome, session, and page
contracts without importing Toga, ui_components, or kanamemory.app.
"""
from __future__ import annotations

from .actor import StoreActor, WebCapabilities, WebPlatform, WebRuntime
from .server import WebServer, create_web_server
from .shell import WebPageSnapshot, WebShellController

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
