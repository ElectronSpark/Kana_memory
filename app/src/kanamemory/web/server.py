"""Stdlib ThreadingHTTPServer exposing KanaMemory Web API, SSE, media, and static UI.

Uses only Python standard library modules (zero extra PyPI dependencies).
Default bind is 127.0.0.1 with a per-run CSRF/session token on all POST routes.
"""
from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import queue
import re
import secrets
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

from ..build_info import VERSION
from ..content_library_rules import MAX_PACK_BYTES
from . import content_environment

if TYPE_CHECKING:
    from .actor import StoreActor, WebRuntime
    from .shell import WebShellController


def json_dumps(data):
    from .serialize import json_dumps as serialize
    return serialize(data)

MAX_JSON_BODY = 2 * 1024 * 1024
MAX_BACKUP_UPLOAD = 64 * 1024 * 1024
_UPLOAD_BLOCK_SIZE = 1024 * 1024
_LIBRARY_UPLOAD_TIMEOUT = 30
_ORIGIN_IMAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.png\Z", re.IGNORECASE)


class WebServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying the StoreActor, WebShellController, and session token."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        actor: StoreActor,
        shell: WebShellController,
        static_dir: Path | None = None,
        session_token: str | None = None,
    ) -> None:
        self.actor = actor
        self.shell = shell
        self.static_dir = Path(static_dir).resolve() if static_dir is not None else None
        self.session_token = session_token or secrets.token_urlsafe(24)
        super().__init__(server_address, _RequestHandler)

    @property
    def base_url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"

    def service_actions(self) -> None:
        self.shell.downloads.prune()

    def server_close(self) -> None:
        self.shell.downloads.close()
        super().server_close()


class _RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def web_server(self) -> WebServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, data: Any) -> None:
        self._send_bytes(status, json_dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def _check_csrf(self) -> bool:
        token = self.headers.get("X-KM-Token", "")
        sec_site = self.headers.get("Sec-Fetch-Site")
        valid_token = secrets.compare_digest(token, self.web_server.session_token)
        valid_site = not sec_site or sec_site in {"same-origin", "same-site", "none"}
        if valid_token and valid_site:
            return True
        # Drain small request body before replying 403 so HTTP/1.1 clients on Windows
        # receive the 403 status cleanly instead of TCP RST (WinError 10053).
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if 0 < length <= 65536:
                self.rfile.read(length)
        except (ValueError, OSError):
            pass
        if not valid_token:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "会话令牌无效，请刷新页面。"})
        else:
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "拒绝跨站请求。"})
        return False

    def _read_json(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "无效的请求长度。"})
            return None
        if length < 0 or length > MAX_JSON_BODY:
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "请求体积过大。"})
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "JSON 格式无效。"})
            return None
        if not isinstance(parsed, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "请求体必须为对象。"})
            return None
        return parsed

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True, "version": VERSION})
            return
        if path == "/api/bootstrap":
            data = self.web_server.shell.bootstrap()
            data["session_token"] = self.web_server.session_token
            self._send_json(HTTPStatus.OK, data)
            return
        if path == "/api/screen":
            self._send_json(HTTPStatus.OK, {"ok": True, "screen": self.web_server.shell.current_screen()})
            return
        if path == "/api/events":
            self._serve_sse()
            return
        if path.startswith("/api/media/"):
            self._serve_media(unquote(path[len("/api/media/"):]))
            return
        if path.startswith("/api/origin-image/"):
            self._serve_origin_image(unquote(path[len("/api/origin-image/"):]))
            return
        if path.startswith("/api/download/"):
            self._serve_download(unquote(path[len("/api/download/"):]))
            return
        if path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "API 接口不存在。"})
            return
        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if not self._check_csrf():
            return
        if path == "/api/action":
            body = self._read_json()
            if body is None:
                return
            action = str(body.get("action") or "")
            params = body.get("params")
            if params is not None and not isinstance(params, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "params 必须为对象。"})
                return
            token = body.get("page_token")
            client_token = int(token) if isinstance(token, int) else None
            result = self.web_server.shell.dispatch_action(action, params or {}, client_token=client_token)
            self._send_json(HTTPStatus.OK, result)
            return
        if path == "/api/draft":
            body = self._read_json()
            if body is None:
                return
            token = body.get("page_token")
            kind = str(body.get("kind") or "")
            data = body.get("data")
            if not isinstance(token, int) or not kind or not isinstance(data, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "草稿参数不完整。"})
                return
            result = self.web_server.shell.update_draft(client_token=token, kind=kind, data=data)
            self._send_json(HTTPStatus.OK, result)
            return
        if path == "/api/capabilities":
            body = self._read_json()
            if body is None:
                return
            result = self.web_server.shell.update_capabilities(body)
            self._send_json(HTTPStatus.OK, result)
            return
        if path == "/api/upload/backup":
            self._handle_backup_upload()
            return
        if path == "/api/upload/library":
            self._handle_library_upload()
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "API 接口不存在。"})

    def _upload_length(self, limit: int) -> int | None:
        lengths = self.headers.get_all("Content-Length", [])
        try:
            if len(lengths) != 1 or self.headers.get("Transfer-Encoding") is not None:
                raise ValueError
            length = int(lengths[0])
        except ValueError:
            self.close_connection = True
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "无效的上传长度。"})
            return None
        if length <= 0 or length > limit:
            self.close_connection = True
            self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "上传文件大小超出限制。"})
            return None
        return length

    def _read_bounded_bytes(self, limit: int) -> bytes | None:
        length = self._upload_length(limit)
        if length is None:
            return None
        return self.rfile.read(length)

    def _handle_backup_upload(self) -> None:
        data = self._read_bounded_bytes(MAX_BACKUP_UPLOAD)
        if data is None:
            return
        hook = getattr(self.web_server.shell, "_stage_backup_bytes", None)
        if not callable(hook):
            self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"ok": False, "error": "备份上传未启用。"})
            return
        try:
            summary = self.web_server.actor.call(lambda rt: hook(rt, data))
        except Exception as exc:  # noqa: BLE001
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)[:240]})
            return
        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "summary": summary, "screen": self.web_server.shell.current_screen()},
        )

    def _handle_library_upload(self) -> None:
        length = self._upload_length(MAX_PACK_BYTES)
        if length is None:
            return
        filename = unquote(self.headers.get("X-KM-Filename") or "library.kmlib").strip()
        filename = Path(filename).name or "library.kmlib"
        shell, actor = self.web_server.shell, self.web_server.actor
        begin = getattr(shell, "_begin_library_upload", None)
        finish = getattr(shell, "_finish_library_upload", None)
        if not callable(begin) or not callable(finish):
            self.close_connection = True
            self._send_json(HTTPStatus.NOT_IMPLEMENTED, {"ok": False, "error": "内容库上传未启用。"})
            return
        staging = None
        try:
            upload_id, page_token, staging, registry, stage_file = actor.call(lambda rt: begin(rt, filename))
            self._stream_library_upload(staging, length)
            staged = stage_file(staging, registry=registry)
            info, screen = actor.call(lambda rt: finish(rt, upload_id, page_token, staged))
        except Exception as exc:  # noqa: BLE001
            if staging is not None:
                staging.discard()
            self.close_connection = True
            error = (str(exc)[:240] if isinstance(exc, ValueError)
                     else "未能上传内容库，请检查连接和可用存储后重试。")
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": error})
            return
        self._send_json(
            HTTPStatus.OK,
            {"ok": True, "info": info, "screen": screen},
        )

    def _stream_library_upload(self, staging, remaining: int) -> None:
        timeout = self.connection.gettimeout()
        self.connection.settimeout(_LIBRARY_UPLOAD_TIMEOUT)
        try:
            while remaining:
                block = self.rfile.read(min(_UPLOAD_BLOCK_SIZE, remaining))
                if not block:
                    raise ValueError("内容库上传不完整，请重新选择文件。")
                staging.write(block)
                remaining -= len(block)
        finally:
            self.connection.settimeout(timeout)

    def _serve_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        sub = self.web_server.shell.subscribe_sse()
        try:
            self.wfile.write(b"event: connected\ndata: {}\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = sub.get(timeout=20.0)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                payload = f"event: {msg['event']}\ndata: {json_dumps(msg['data'])}\n\n".encode("utf-8")
                self.wfile.write(payload)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.web_server.shell.unsubscribe_sse(sub)

    def _serve_media(self, relpath: str) -> None:
        normalized = relpath.lstrip("/")
        if not normalized.startswith("media/"):
            normalized = "media/" + normalized

        def _resolve(runtime: WebRuntime) -> Path | None:
            from ..enrichment_presentation import recording_path
            try:
                target = recording_path(runtime.resources_dir, {"local_path": normalized})
            except (ValueError, OSError):
                return None
            return target if target.is_file() else None

        target = self.web_server.actor.call(_resolve)
        if target is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "音频文件不存在。"})
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        data = target.read_bytes()
        self._send_bytes(
            HTTPStatus.OK,
            data,
            content_type,
            extra_headers={"Accept-Ranges": "bytes"},
        )

    def _serve_origin_image(self, filename: str) -> None:
        name = filename.strip("/")
        if "/" in name or "\\" in name or not _ORIGIN_IMAGE_NAME.fullmatch(name):
            self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "无效的字源图片路径。"})
            return

        def _resolve(runtime: WebRuntime) -> Path | None:
            base = (runtime.resources_dir / "glyph_origins").resolve()
            candidate = (base / name).resolve()
            if candidate.parent != base or not candidate.is_file():
                return None
            return candidate

        target = self.web_server.actor.call(_resolve)
        if target is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "字源图片不存在。"})
            return
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), "image/png")

    def _serve_download(self, token: str) -> None:
        with self.web_server.shell.downloads.lease(token) as item:
            if item is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "下载链接已失效，请重新导出。"})
                return
            filename, content_type, data = item
            safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "download.bin"
            self._send_bytes(
                HTTPStatus.OK,
                data,
                content_type,
                extra_headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
            )

    def _serve_static(self, raw_path: str) -> None:
        static_dir = self.web_server.static_dir
        if static_dir is None or not static_dir.is_dir():
            html = (
                "<!doctype html><meta charset='utf-8'><title>假名记忆 Web</title>"
                "<body style='font-family:sans-serif;padding:24px;background:#F3F6F2;color:#1E3430'>"
                "<h1>假名记忆 Web 后端已运行</h1>"
                "<p>尚未检测到前端构建产物（web/dist）。请先在 web 目录运行 <code>npm run build</code> "
                "或启动 Vite 开发服务器。</p></body>"
            ).encode("utf-8")
            self._send_bytes(HTTPStatus.OK, html, "text/html; charset=utf-8")
            return
        rel = unquote(raw_path).lstrip("/")
        target = (static_dir / (rel or "index.html")).resolve()
        if not target.is_relative_to(static_dir):
            self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "拒绝访问该路径。"})
            return
        if not target.is_file():
            target = static_dir / "index.html"
        if not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "静态资源不存在。"})
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {"application/javascript", "application/json"}:
            content_type += "; charset=utf-8"
        self._send_bytes(HTTPStatus.OK, target.read_bytes(), content_type)


def create_web_server(
    *,
    data_dir: Path,
    content_root: Path | None = None,
    static_dir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    simulate_no_tts: bool = False,
    session_token: str | None = None,
) -> WebServer:
    """Create and wire StoreActor + WebShellController + WebServer."""
    with content_environment(data_dir, content_root):
        from .actor import StoreActor
        from .shell import WebShellController

    actor = StoreActor(
        data_dir=data_dir,
        content_root=content_root,
        simulate_no_tts=simulate_no_tts,
    )
    shell = WebShellController(actor)
    from .handlers import register_all_handlers

    register_all_handlers(shell)
    return WebServer(
        (host, port),
        actor=actor,
        shell=shell,
        static_dir=static_dir,
        session_token=session_token,
    )
