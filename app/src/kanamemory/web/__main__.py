"""CLI entry point for the KanaMemory Web companion server.

Usage:
    python -m kanamemory.web [--host 127.0.0.1] [--port 8765] [--data-dir PATH]
                             [--content-root PATH] [--demo] [--simulate-no-tts] [--open]
"""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
import webbrowser

from .server import create_web_server


def _default_static_dir() -> Path:
    # Repo layout: kana_memory/app/src/kanamemory/web/__main__.py -> kana_memory/web/dist
    return Path(__file__).resolve().parents[4] / "web" / "dist"


def _ensure_demo_content(target: Path) -> Path:
    if (target / "content.sqlite3").is_file() and (target / "teaching_content.sqlite3").is_file():
        return target
    repo_root = Path(__file__).resolve().parents[4]
    demo_json = repo_root / "demo" / "content.json"
    if not demo_json.is_file():
        raise FileNotFoundError("找不到 demo/content.json，无法自动生成演示内容库。")
    from tools.build_demo_content import build_demo

    build_demo(target, demo_json)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start the KanaMemory Web frontend server.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765, 0 for auto)")
    parser.add_argument("--data-dir", type=Path, default=None, help="Learner SQLite directory (default: isolated temp dir)")
    parser.add_argument("--content-root", type=Path, default=None, help="Read-only content pack directory")
    parser.add_argument("--demo", action="store_true", help="Build/use isolated public demo content pack")
    parser.add_argument("--static-dir", type=Path, default=_default_static_dir(), help="Compiled frontend dist directory")
    parser.add_argument("--simulate-no-tts", action="store_true", help="Force tts_ready=False to test degradation flows")
    parser.add_argument("--open", action="store_true", dest="open_browser", help="Open the URL in the default browser")
    args = parser.parse_args(argv)

    data_dir = args.data_dir or (Path(tempfile.gettempdir()) / "kanamemory-web-session")
    data_dir.mkdir(parents=True, exist_ok=True)
    content_root = args.content_root
    if args.demo and content_root is None:
        content_root = _ensure_demo_content(data_dir / "demo-content")

    server = create_web_server(
        data_dir=data_dir,
        content_root=content_root,
        static_dir=args.static_dir,
        host=args.host,
        port=args.port,
        simulate_no_tts=args.simulate_no_tts,
    )
    print(f"KanaMemory Web listening at {server.base_url} (data={data_dir.name})", flush=True)
    if args.open_browser:
        webbrowser.open(server.base_url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.actor.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
