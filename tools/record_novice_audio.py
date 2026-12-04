"""Local-only browser recorder for the 30 novice ASR evaluation utterances."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import wave
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/tts/2026-12-04"
TEMPLATE = EXPERIMENT / "scenarios/novice-asr-30-template.json"
LOCAL_MANIFEST = EXPERIMENT / "scenarios/novice-asr-30.local.json"
AUDIO_DIR = EXPERIMENT / "audio/user-recorded"
UI = EXPERIMENT / "ui/novice-recorder.html"
SAMPLE_RATE = 16_000
MAX_SECONDS = 15
MAX_BYTES = 1_000_000
ID_PATTERN = re.compile(r"^novice_[0-9]{2}_[a-z0-9_-]+$")


def load_manifest() -> dict:
    source = LOCAL_MANIFEST if LOCAL_MANIFEST.is_file() else TEMPLATE
    manifest = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(manifest.get("scenarios"), list) or len(manifest["scenarios"]) != 30:
        raise ValueError(f"Expected exactly 30 recording scenarios in {source}")
    return manifest


def ensure_local_manifest() -> dict:
    manifest = load_manifest()
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    for scenario in manifest["scenarios"]:
        relative = Path(scenario["audio_path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(f"unsafe audio path in local manifest: {scenario['audio_path']!r}")
        path = (EXPERIMENT / relative).resolve()
        if not path.is_relative_to(AUDIO_DIR.resolve()):
            raise ValueError(f"audio path escapes private recording directory: {relative}")
        if path.is_file():
            scenario["status"] = "recorded"
            scenario["file_bytes"] = path.stat().st_size
            scenario["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            scenario["status"] = "awaiting_user_recording"
            scenario.pop("file_bytes", None)
            scenario.pop("sha256", None)
    LOCAL_MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def validate_wav(payload: bytes) -> float:
    if not payload or len(payload) > MAX_BYTES:
        raise ValueError(f"WAV must be between 1 byte and {MAX_BYTES} bytes")
    try:
        with wave.open(BytesIO(payload), "rb") as wav:
            if wav.getnchannels() != 1:
                raise ValueError("Recording must be mono")
            if wav.getsampwidth() != 2:
                raise ValueError("Recording must use PCM16")
            if wav.getframerate() != SAMPLE_RATE:
                raise ValueError(f"Recording must be {SAMPLE_RATE} Hz")
            if wav.getcomptype() != "NONE":
                raise ValueError("Compressed WAV is not supported")
            frames = wav.getnframes()
    except wave.Error as exc:
        raise ValueError(f"Invalid WAV: {exc}") from exc
    duration = frames / SAMPLE_RATE
    if frames < SAMPLE_RATE // 5:
        raise ValueError("Recording is too short; record at least 0.2 seconds")
    if duration > MAX_SECONDS:
        raise ValueError(f"Recording exceeds the {MAX_SECONDS}-second model window")
    return duration


class RecorderHandler(BaseHTTPRequestHandler):
    server_version = "JapaneseSenseiLocalRecorder/1.0"

    def _json(self, status: int, value: dict) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/scenarios":
            self._json(200, ensure_local_manifest())
            return
        audio_prefix = "/api/audio/"
        if path.startswith(audio_prefix):
            scenario_id = unquote(path.removeprefix(audio_prefix))
            if not ID_PATTERN.fullmatch(scenario_id):
                self._json(400, {"error": "invalid scenario id"})
                return
            manifest = load_manifest()
            scenario = next(
                (item for item in manifest["scenarios"] if item["id"] == scenario_id), None
            )
            if scenario is None:
                self._json(404, {"error": "unknown scenario id"})
                return
            relative = Path(scenario["audio_path"])
            if relative.is_absolute() or ".." in relative.parts:
                self._json(400, {"error": "unsafe recording path in local manifest"})
                return
            audio_path = (EXPERIMENT / relative).resolve()
            if not audio_path.is_relative_to(AUDIO_DIR.resolve()):
                self._json(400, {"error": "recording path escapes private audio directory"})
                return
            if not audio_path.is_file():
                self._json(404, {"error": "recording not found"})
                return
            payload = audio_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)
            return
        if path != "/":
            self._json(404, {"error": "not found"})
            return
        if not UI.is_file():
            self._json(500, {"error": f"recorder UI is missing: {UI}"})
            return
        payload = UI.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:  # noqa: N802
        path = unquote(urlparse(self.path).path)
        prefix = "/api/record/"
        if not path.startswith(prefix):
            self._json(404, {"error": "not found"})
            return
        scenario_id = path.removeprefix(prefix)
        if not ID_PATTERN.fullmatch(scenario_id):
            self._json(400, {"error": "invalid scenario id"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "invalid Content-Length"})
            return
        if not 1 <= length <= MAX_BYTES:
            self._json(413, {"error": f"body must be 1..{MAX_BYTES} bytes"})
            return
        if self.headers.get_content_type() != "audio/wav":
            self._json(415, {"error": "Content-Type must be audio/wav"})
            return
        try:
            manifest = load_manifest()
            scenario = next(
                (item for item in manifest["scenarios"] if item["id"] == scenario_id), None
            )
            if scenario is None:
                self._json(404, {"error": "scenario id is not in the 30-clip template"})
                return
            payload = self.rfile.read(length)
            duration = validate_wav(payload)
            relative = Path(scenario["audio_path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("unsafe audio path in local scenario manifest")
            target = (EXPERIMENT / relative).resolve()
            if not target.is_relative_to(AUDIO_DIR.resolve()):
                raise ValueError("recording path escapes the private audio directory")
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(target.suffix + ".tmp")
            temporary.write_bytes(payload)
            temporary.replace(target)
            scenario.update(
                {
                    "status": "recorded",
                    "duration_seconds": round(duration, 4),
                    "file_bytes": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "recorded_at": datetime.now(timezone.utc).isoformat(),  # noqa: UP017 - Python 3.10 env
                }
            )
            LOCAL_MANIFEST.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            self._json(
                200,
                {
                    "id": scenario_id,
                    "status": "recorded",
                    "duration_seconds": round(duration, 4),
                    "sha256": scenario["sha256"],
                },
            )
        except (OSError, ValueError, StopIteration) as exc:
            self._json(400, {"error": f"{type(exc).__name__}: {exc}"})

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[recorder] {self.address_string()} - {fmt % args}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "localhost"))
    parser.add_argument("--port", type=int, default=8772)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    if not TEMPLATE.is_file() or not UI.is_file():
        parser.error("run build_novice_asr_30_template.py and ensure novice-recorder.html exists")
    manifest = ensure_local_manifest()
    completed = sum(item["status"] == "recorded" for item in manifest["scenarios"])
    server = ThreadingHTTPServer((args.host, args.port), RecorderHandler)
    print(
        f"Local-only recorder: http://{args.host}:{args.port}/ "
        f"({completed}/30 already recorded; audio stays on this Mac)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nRecorder stopped.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
