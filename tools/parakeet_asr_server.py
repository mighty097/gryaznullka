"""Persistent local HTTP wrapper for the Japanese Parakeet CoreML ASR model."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class ParakeetHandler(BaseHTTPRequestHandler):
    model: Any
    compute_units = "all"
    max_upload_bytes = 20 * 1024 * 1024

    def log_message(self, fmt: str, *args: Any) -> None:
        print("[Parakeet ASR] " + (fmt % args), flush=True)

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path not in ("/", "/health"):
            self._json(404, {"error": "not found"})
            return
        self._json(
            200,
            {
                "ready": True,
                "model": "FluidInference/parakeet-0.6b-ja-coreml",
                "compute_units": self.compute_units,
                "model_load_seconds": round(self.model.load_seconds, 4),
                "sample_rate": self.model.sample_rate,
                "max_audio_seconds": 15,
            },
        )

    def do_POST(self) -> None:
        if self.path != "/inference":
            self._json(404, {"error": "not found"})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "invalid Content-Length"})
            return
        if size <= 0 or size > self.max_upload_bytes:
            self._json(413, {"error": "audio upload must be 1..20 MiB"})
            return
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("multipart/form-data;"):
            self._json(400, {"error": "expected multipart/form-data"})
            return
        body = self.rfile.read(size)
        message = BytesParser(policy=policy.default).parsebytes(
            f"MIME-Version: 1.0\r\nContent-Type: {content_type}\r\n\r\n".encode() + body
        )
        audio_bytes = None
        for part in message.iter_parts() if message.is_multipart() else []:
            if part.get_param("name", header="content-disposition") == "file":
                audio_bytes = part.get_payload(decode=True)
                break
        if not audio_bytes:
            self._json(400, {"error": "multipart field 'file' is required"})
            return
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix="parakeet-asr-", suffix=".wav", delete=False
            ) as handle:
                handle.write(audio_bytes)
                temp_path = Path(handle.name)
            result = self.model.transcribe(temp_path)
            result.update(
                {
                    "model": "FluidInference/parakeet-0.6b-ja-coreml",
                    "model_load_seconds": round(self.model.load_seconds, 4),
                    "compute_units": self.compute_units,
                }
            )
            self._json(200, result)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - return local inference failure to caller
            self._json(500, {"error": f"{type(exc).__name__}: {exc}"})
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


def main() -> int:
    from tools.parakeet_coreml_asr import ParakeetJapaneseCTC

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8771)
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=Path("/tmp/japanese-sensei-audio-lab/parakeet-0.6b-ja-coreml"),
    )
    parser.add_argument(
        "--compute-units", choices=("all", "cpu_and_ane", "cpu_only"), default="all"
    )
    args = parser.parse_args()
    print("Loading Parakeet CoreML model…", flush=True)
    model = ParakeetJapaneseCTC(args.model_dir, compute_units=args.compute_units)
    ParakeetHandler.model = model
    ParakeetHandler.compute_units = args.compute_units
    server = HTTPServer((args.host, args.port), ParakeetHandler)
    print(
        json.dumps(
            {
                "ready": True,
                "host": args.host,
                "port": args.port,
                "model_load_seconds": round(model.load_seconds, 4),
                "compute_units": args.compute_units,
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
