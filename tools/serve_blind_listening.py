"""Serve only the blind A0 listening page and its audio, never the answer key."""

from __future__ import annotations

import argparse
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
PAGE = EXPERIMENT / "ui/a0-blind-listen.html"
AUDIO_ROOT = EXPERIMENT / "audio"


class BlindListeningHandler(BaseHTTPRequestHandler):
    def _serve(self, *, head_only: bool) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/" or path == "/ui/a0-blind-listen.html":
            target = PAGE
        elif path.startswith("/audio/"):
            relative = Path(path.removeprefix("/audio/"))
            if relative.is_absolute() or ".." in relative.parts:
                self.send_error(400, "Invalid audio path")
                return
            target = (AUDIO_ROOT / relative).resolve()
            if not target.is_relative_to(AUDIO_ROOT.resolve()):
                self.send_error(400, "Audio path escapes the audio directory")
                return
        else:
            self.send_error(404, "Not found")
            return

        if not target.is_file():
            self.send_error(404, "Not found")
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        size = target.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head_only:
            with target.open("rb") as source:
                while chunk := source.read(64 * 1024):
                    self.wfile.write(chunk)

    def do_GET(self) -> None:  # noqa: N802
        self._serve(head_only=False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve(head_only=True)

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[blind-listen] {self.address_string()} - {fmt % args}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "localhost"))
    parser.add_argument("--port", type=int, default=8773)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    if not PAGE.is_file() or not AUDIO_ROOT.is_dir():
        parser.error("blind listening page or audio directory is missing")
    server = ThreadingHTTPServer((args.host, args.port), BlindListeningHandler)
    print(f"Blind listening only: http://{args.host}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBlind listening server stopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
