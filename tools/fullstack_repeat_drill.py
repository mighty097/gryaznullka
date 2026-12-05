#!/usr/bin/env python3
"""Local browser drill: streaming Qwen TTS -> microphone -> Kotoba Whisper -> JapaneseValidator."""

from __future__ import annotations

import argparse
import contextlib
import http.client
import io
import json
import re
import select
import socket
import sys
import time
import traceback
import unicodedata
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
SENSEI_ROOT = Path.home() / "Projects" / "japanese-sensei"
MAIN_SRC = SENSEI_ROOT / "src"
DICTIONARY = SENSEI_ROOT / "data" / "dictionaries" / "jmdict.sqlite"
if str(MAIN_SRC) not in sys.path:
    sys.path.insert(0, str(MAIN_SRC))
from japanese_sensei.dictionary import DictionaryRepository  # noqa: E402
from japanese_sensei.japanese_validator import JapaneseValidator  # noqa: E402

UI = ROOT / "experiments/tts/2026-12-04/ui/fullstack-repeat-stream.html"
TTS_URL = "http://127.0.0.1:8767"
TTS_STREAM_URL = "http://127.0.0.1:8770"
ASR_URL = "http://127.0.0.1:8769"
UI_DIR = ROOT / "experiments/tts/2026-12-04/ui"
SAMPLE_RATE = 16_000
MAX_AUDIO_BYTES = 1_000_000
MAX_AUDIO_SECONDS = 12
STREAMING_INTERVAL = 0.25
MAX_UPSTREAM_NDJSON_LINE_BYTES = 1024 * 1024
STREAM_SPEAKER = "serena"
STREAM_SPEAKERS = ("ono_anna", "serena", "uncle_fu", "ryan")
DRILLS = {
    "hello": {"text": "こんにちは", "variants": ["こんにちは"], "label": "こんにちは — привет"},
}


class DownstreamClientDisconnected(Exception):
    """The downstream request socket closed or a streamed response write failed."""


def downstream_socket_is_closed(downstream_socket) -> bool:
    """Return whether the peer has ended its request-side TCP stream."""
    try:
        readable, _, exceptional = select.select([downstream_socket], [], [downstream_socket], 0)
    except (OSError, ValueError):
        return True
    if downstream_socket not in readable and downstream_socket not in exceptional:
        return False
    try:
        data = downstream_socket.recv(1, socket.MSG_PEEK | getattr(socket, "MSG_DONTWAIT", 0))
    except BlockingIOError:
        return False
    except OSError:
        return True
    return not data


def iter_upstream_stream_lines(response, downstream_socket):
    """Read decoded NDJSON while also waiting for browser-side disconnects."""
    upstream_socket = response.fp.raw._sock
    response_buffer = response.fp
    pending = bytearray()
    while True:
        # HTTPResponse parses headers through a BufferedReader. The same read
        # can prefetch body bytes, making the raw socket no longer readable
        # even though response.read1() already has data waiting in user space.
        # Peek non-blockingly before select so buffered NDJSON is not delayed
        # until another network packet (or the inactivity deadline).
        peek = getattr(response_buffer, "peek", None)
        buffered = b""
        if callable(peek):
            previous_timeout = upstream_socket.gettimeout()
            try:
                upstream_socket.setblocking(False)
                buffered = peek(1) or b""
            except (TimeoutError, BlockingIOError):
                buffered = b""
            except BaseException:
                try:
                    upstream_socket.settimeout(previous_timeout)
                except OSError:
                    pass
                raise
            upstream_socket.settimeout(previous_timeout)

        read_fds = [] if buffered else [upstream_socket]
        if downstream_socket is not None:
            read_fds.append(downstream_socket)
        try:
            exceptional_fds = [downstream_socket] if downstream_socket is not None else []
            readable, _, exceptional = select.select(
                read_fds, [], exceptional_fds, 0 if buffered else upstream_socket.gettimeout()
            )
        except (OSError, ValueError) as exc:
            if downstream_socket_is_closed(downstream_socket):
                raise DownstreamClientDisconnected(
                    "downstream socket failed while waiting for upstream stream"
                ) from exc
            if isinstance(exc, ValueError):
                raise OSError("upstream socket descriptor is not selectable") from exc
            raise

        if not readable and not buffered:
            raise TimeoutError("upstream stream read timed out")

        if downstream_socket is not None and (
            downstream_socket in exceptional or downstream_socket in readable
        ):
            try:
                data = downstream_socket.recv(65536, getattr(socket, "MSG_DONTWAIT", 0))
            except BlockingIOError:
                data = b"connected"
            except OSError as exc:
                raise DownstreamClientDisconnected(
                    "downstream socket closed while waiting for upstream stream"
                ) from exc
            if not data:
                raise DownstreamClientDisconnected(
                    "downstream client disconnected while waiting for upstream stream"
                )
            # The downstream response is Connection: close. Discard pipelined
            # bytes but keep watching for a FIN queued behind those bytes.

        if upstream_socket in readable or buffered:
            raw = response.read1(65536)
            if not raw:
                break
            pending.extend(raw)
            while True:
                newline = pending.find(b"\n")
                if newline < 0:
                    if len(pending) > MAX_UPSTREAM_NDJSON_LINE_BYTES:
                        raise RuntimeError(
                            "Qwen upstream NDJSON event exceeds the 1 MiB framing limit"
                        )
                    break
                if newline + 1 > MAX_UPSTREAM_NDJSON_LINE_BYTES:
                    raise RuntimeError("Qwen upstream NDJSON event exceeds the 1 MiB framing limit")
                line = bytes(pending[: newline + 1])
                del pending[: newline + 1]
                yield line

    if pending.strip():
        raise RuntimeError("Qwen upstream ended with an incomplete NDJSON event")


def log_private_exception(exc: BaseException) -> bool:
    """Best-effort local traceback; a broken log must not mask stream failure."""
    try:
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
        sys.stderr.flush()
    except Exception:
        return False
    return True


def public_stream_error(exc: BaseException) -> str:
    """Do not forward arbitrary upstream exception text or local paths to browsers."""
    if isinstance(exc, TimeoutError):
        detail = "истекло время ожидания upstream-потока"
    else:
        detail = "ошибка потокового тренажёра; подробности в локальном журнале"
    return f"{type(exc).__name__}: {detail}"


def public_request_error(exc: BaseException) -> str:
    """Keep private exception text and local paths out of browser JSON errors."""
    return f"{type(exc).__name__}: ошибка обработки запроса; подробности в локальном журнале"


class _PrefixedSocketRaw(io.RawIOBase):
    """Expose bytes read while waiting for HTTP headers, then the live socket."""

    def __init__(self, sock: socket.socket, prefix: bytes) -> None:
        self._sock = sock
        self._prefix = bytearray(prefix)

    def readable(self) -> bool:
        return True

    def readinto(self, target) -> int:
        if self._prefix:
            count = min(len(target), len(self._prefix))
            target[:count] = self._prefix[:count]
            del self._prefix[:count]
            return count
        data = self._sock.recv(len(target))
        if not data:
            return 0
        target[: len(data)] = data
        return len(data)

    def close(self) -> None:
        if not self.closed:
            self._sock.close()
        super().close()


class _PrefixedSocket:
    """Minimal socket facade required by http.client.HTTPResponse."""

    def __init__(self, sock: socket.socket, prefix: bytes) -> None:
        self.sock = sock
        self.prefix = prefix

    def makefile(self, mode: str):
        if mode != "rb":
            raise ValueError("upstream response requires a binary read stream")
        return io.BufferedReader(_PrefixedSocketRaw(self.sock, self.prefix))


@contextlib.contextmanager
def open_upstream_stream_response(request, downstream_socket, timeout: float = 180):
    """Open a local HTTP stream while remaining cancellable during header wait."""
    parsed = urlparse(request.full_url)
    if parsed.scheme != "http" or not parsed.hostname:
        raise ValueError("streaming upstream must use a local HTTP URL")
    connection = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
    response = None
    try:
        selector = parsed.path or "/"
        if parsed.query:
            selector += "?" + parsed.query
        connection.request(
            request.get_method(),
            selector,
            body=request.data,
            headers=dict(request.header_items()),
        )
        upstream_socket = connection.sock
        if upstream_socket is None:
            raise OSError("upstream connection did not expose a socket")
        upstream_socket.setblocking(False)
        pending = bytearray()
        deadline = time.monotonic() + timeout
        while b"\r\n\r\n" not in pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("upstream response header wait timed out")
            read_fds = [upstream_socket]
            if downstream_socket is not None:
                read_fds.append(downstream_socket)
            try:
                readable, _, exceptional = select.select(
                    read_fds,
                    [],
                    [downstream_socket] if downstream_socket is not None else [],
                    remaining,
                )
            except (OSError, ValueError) as exc:
                if downstream_socket is not None and downstream_socket_is_closed(downstream_socket):
                    raise DownstreamClientDisconnected(
                        "downstream socket failed while waiting for upstream headers"
                    ) from exc
                raise
            if not readable:
                raise TimeoutError("upstream response header wait timed out")
            if downstream_socket is not None and (
                downstream_socket in readable or downstream_socket in exceptional
            ):
                try:
                    downstream_data = downstream_socket.recv(
                        65536, getattr(socket, "MSG_DONTWAIT", 0)
                    )
                except BlockingIOError:
                    downstream_data = b"connected"
                except OSError as exc:
                    raise DownstreamClientDisconnected(
                        "downstream socket closed while waiting for upstream headers"
                    ) from exc
                if not downstream_data:
                    raise DownstreamClientDisconnected(
                        "downstream client disconnected while waiting for upstream headers"
                    )
                # Discard pipelined request bytes; continue watching for FIN.
            if upstream_socket in readable:
                try:
                    data = upstream_socket.recv(65536)
                except BlockingIOError:
                    continue
                if not data:
                    raise http.client.RemoteDisconnected(
                        "upstream closed before sending response headers"
                    )
                pending.extend(data)
                if len(pending) > 65536:
                    raise http.client.HTTPException("upstream response headers exceed 64 KiB")
                deadline = time.monotonic() + timeout

        upstream_socket.settimeout(timeout)
        response = http.client.HTTPResponse(
            _PrefixedSocket(upstream_socket, bytes(pending)), method=request.get_method()
        )
        response.begin()
        yield response
    finally:
        if response is not None:
            response.close()
        connection.close()


def normalize_transcript(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    return re.sub(r"[\s\u3000、。，．！？!?「」『』（）()・…]", "", value)


def validate_wav(payload: bytes) -> float:
    if not payload or len(payload) > MAX_AUDIO_BYTES:
        raise ValueError(f"WAV must be 1..{MAX_AUDIO_BYTES} bytes")
    try:
        with wave.open(BytesIO(payload), "rb") as wav:
            if (
                wav.getnchannels() != 1
                or wav.getsampwidth() != 2
                or wav.getframerate() != SAMPLE_RATE
            ):
                raise ValueError("Expected PCM16 mono WAV at 16 kHz")
            if wav.getcomptype() != "NONE":
                raise ValueError("Compressed WAV is not supported")
            frames = wav.getnframes()
    except wave.Error as exc:
        raise ValueError(f"Invalid WAV: {exc}") from exc
    duration = frames / SAMPLE_RATE
    if not 0.25 <= duration <= MAX_AUDIO_SECONDS:
        raise ValueError(f"Recording must be 0.25..{MAX_AUDIO_SECONDS} seconds")
    return duration


def synthesize(text: str, expected_variants: list[str]) -> tuple[bytes, dict]:
    payload = {
        "engine": "irodori",
        "text": text,
        "settings": {
            "num_steps": 10,
            "duration_scale": 1.0,
            "cfg_scale_text": 3.0,
            "t_schedule_mode": "linear",
            "sway_coeff": -1.0,
            "seed": 20261216,
        },
    }
    request = urllib.request.Request(
        TTS_URL + "/synthesize",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=120) as response:
        audio = response.read()
        import base64

        raw_meta = response.headers.get("X-Voice-Meta", "")
        meta = json.loads(base64.b64decode(raw_meta)) if raw_meta else {}
    meta["http_seconds"] = round(time.perf_counter() - started, 3)
    if not audio.startswith(b"RIFF") or b"WAVE" not in audio[:16]:
        raise RuntimeError("TTS returned a non-WAV payload")
    # Do not expose a generated prompt if it is laughter, unrelated speech, or
    # otherwise fails the exact-content check. This is a conservative ASR gate;
    # it can reject valid speech when ASR itself is uncertain.
    transcript, asr_meta, asr_seconds = transcribe(audio)
    normalized = normalize_transcript(transcript)
    exact = normalized in {normalize_transcript(value) for value in expected_variants}
    meta["prompt_content_gate"] = {
        "passed": exact,
        "expected": text,
        "asr_transcript": transcript,
        "normalized_transcript": normalized,
        "asr_seconds": round(asr_seconds, 3),
        "asr_model": "Kotoba-Whisper-v2.0 Q5_0",
    }
    if not exact:
        raise RuntimeError(
            "TTS prompt failed content verification; it was not sent to the learner "
            f"(expected {text!r}, ASR heard {transcript!r})"
        )
    return audio, meta


def stream_synthesize(
    text: str,
    expected_variants: list[str],
    emit_event,
    speaker: str = STREAM_SPEAKER,
    downstream_socket=None,
) -> dict:
    """Forward Qwen PCM chunks immediately, then verify the completed WAV."""
    speaker = str(speaker).strip().lower()
    if speaker not in STREAM_SPEAKERS:
        raise ValueError(f"Unsupported streaming speaker: {speaker}")
    payload = {
        "engine": "qwen",
        "text": text,
        "settings": {
            "language": "Japanese",
            "speaker": speaker,
            "stream": True,
            "stream_chunks": True,
            "streaming_interval": STREAMING_INTERVAL,
            "temperature": 0.7,
            "max_tokens": 256,
            "top_k": 50,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
        },
    }
    request = urllib.request.Request(
        TTS_STREAM_URL + "/synthesize-stream",
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    meta = None
    response_context = (
        open_upstream_stream_response(request, downstream_socket, timeout=180)
        if downstream_socket is not None
        else urllib.request.urlopen(request, timeout=180)
    )
    with response_context as response:
        if response.status != 200:
            raise RuntimeError(f"Qwen streaming backend returned HTTP {response.status}")
        upstream_lines = (
            iter_upstream_stream_lines(response, downstream_socket)
            if downstream_socket is not None
            else iter(response)
        )
        for raw_line in upstream_lines:
            if not raw_line.strip():
                continue
            event = json.loads(raw_line)
            event_type = event.get("type")
            if event_type == "chunk":
                emit_event(event)
            elif event_type == "done":
                meta = event.get("meta")
            elif event_type == "error":
                raise RuntimeError(event.get("error", "Qwen streaming synthesis failed"))
            else:
                raise RuntimeError(f"Unexpected Qwen stream event: {event_type!r}")
    if not isinstance(meta, dict):
        raise RuntimeError("Qwen stream ended without a completion event")

    relative_audio = Path(str(meta.get("wav_path", "")))
    audio_path = (UI_DIR / relative_audio).resolve()
    if relative_audio.is_absolute() or not audio_path.is_relative_to(UI_DIR.resolve()):
        raise RuntimeError("Qwen worker returned an audio path outside the local TTS lab")
    if not audio_path.is_file():
        raise RuntimeError("Qwen worker completed without leaving its WAV for content verification")
    transcript, asr_meta, asr_seconds = transcribe(audio_path.read_bytes())
    normalized = normalize_transcript(transcript)
    accepted = {normalize_transcript(value) for value in expected_variants}
    verification = {
        "passed": normalized in accepted,
        "expected": text,
        "asr_transcript": transcript,
        "normalized_transcript": normalized,
        "asr_seconds": round(asr_seconds, 3),
        "asr_model": "Kotoba-Whisper-v2.0 Q5_0",
    }
    public_meta = {key: value for key, value in meta.items() if key != "wav_path"}
    public_meta["speaker"] = speaker
    emit_event({"type": "done", "meta": public_meta, "verification": verification})
    return {"meta": meta, "verification": verification, "asr_metadata": asr_meta}


def transcribe(payload: bytes) -> tuple[str, dict, float]:
    boundary = "----SenseiFullstackMicBoundary"
    fields = {
        "language": "ja",
        "temperature": "0.0",
        "temperature_inc": "0.2",
        "response_format": "json",
    }
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        b'Content-Disposition: form-data; name="file"; filename="learner.wav"\r\n'
        b"Content-Type: audio/wav\r\n\r\n"
    )
    body.extend(payload)
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        ASR_URL + "/inference",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=60) as response:
        result = json.loads(response.read().decode("utf-8"))
    elapsed = time.perf_counter() - started
    text = result.get("text")
    if not isinstance(text, str):
        raise RuntimeError("Kotoba Whisper returned no text field")
    return text.strip(), result, elapsed


class Handler(BaseHTTPRequestHandler):
    server_version = "SenseiFullstackDrill/1.0"
    protocol_version = "HTTP/1.1"

    def send_json(self, status: int, value: dict) -> None:
        raw = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            try:
                with urllib.request.urlopen(TTS_STREAM_URL + "/models", timeout=2) as response:
                    stream_models = json.loads(response.read()).get("models", {})
                stream_model = stream_models.get("qwen", {}).get("model")
            except Exception:
                stream_model = None
            self.send_json(
                200,
                {
                    "ready": True,
                    "tts_legacy": TTS_URL,
                    "tts_stream": TTS_STREAM_URL,
                    "tts_model": stream_model,
                    "tts_settings": {
                        "speaker": STREAM_SPEAKER,
                        "available_speakers": list(STREAM_SPEAKERS),
                        "streaming_interval": STREAMING_INTERVAL,
                        "format": "pcm_s16le/24000/mono",
                    },
                    "asr": ASR_URL,
                    "validator": "JapaneseValidator/JMdict",
                },
            )
            return
        if path == "/api/drills":
            self.send_json(200, {"drills": [{"id": key, **value} for key, value in DRILLS.items()]})
            return
        if path != "/" or not UI.is_file():
            self.send_json(404, {"error": "not found"})
            return
        raw = UI.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_json(400, {"error": "invalid Content-Length"})
        if size < 0 or size > 15_000_000:
            return self.send_json(413, {"error": "request size outside allowed limit"})
        body = self.rfile.read(size) if size else b""
        if path.startswith("/api/prompt/") and path.endswith("/stream"):
            drill_id = path.removeprefix("/api/prompt/").removesuffix("/stream")
            drill = DRILLS.get(drill_id)
            if drill is None:
                return self.send_json(404, {"error": "unknown drill"})
            try:
                prompt_options = json.loads(body.decode("utf-8")) if body else {}
                speaker = str(prompt_options.get("speaker", STREAM_SPEAKER)).lower()
                if speaker not in STREAM_SPEAKERS:
                    return self.send_json(400, {"error": "unsupported speaker"})
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                return self.send_json(400, {"error": "invalid JSON prompt options"})
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            client_connected = True

            def emit_stream_event(event: dict) -> None:
                nonlocal client_connected
                if not client_connected:
                    raise DownstreamClientDisconnected("stream client is disconnected")
                raw = (json.dumps(event, ensure_ascii=False) + "\n").encode()
                try:
                    self.wfile.write(f"{len(raw):X}\r\n".encode() + raw + b"\r\n")
                    self.wfile.flush()
                except OSError as exc:
                    client_connected = False
                    raise DownstreamClientDisconnected(
                        "stream client disconnected during write"
                    ) from exc

            try:
                downstream_socket = getattr(self, "connection", None)
                if downstream_socket is None:
                    stream_synthesize(
                        drill["text"], drill["variants"], emit_stream_event, speaker=speaker
                    )
                else:
                    stream_synthesize(
                        drill["text"],
                        drill["variants"],
                        emit_stream_event,
                        speaker=speaker,
                        downstream_socket=downstream_socket,
                    )
            except DownstreamClientDisconnected:
                client_connected = False
                self.log_message("stream client disconnected")
            except Exception as exc:
                if client_connected:
                    log_private_exception(exc)
                    try:
                        emit_stream_event({"type": "error", "error": public_stream_error(exc)})
                    except DownstreamClientDisconnected:
                        self.log_message("stream client disconnected while sending error")
            finally:
                if client_connected:
                    try:
                        self.wfile.write(b"0\r\n\r\n")
                        self.wfile.flush()
                    except OSError:
                        self.log_message("stream client disconnected during finalization")
            return
        if path.startswith("/api/prompt/"):
            drill_id = path.removeprefix("/api/prompt/")
            drill = DRILLS.get(drill_id)
            if drill is None:
                return self.send_json(404, {"error": "unknown drill"})
            try:
                audio, meta = synthesize(drill["text"], drill["variants"])
            except Exception as exc:
                log_private_exception(exc)
                return self.send_json(
                    502,
                    {"error": f"TTS prompt rejected before playback: {public_request_error(exc)}"},
                )
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(audio)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-TTS-Meta", json.dumps(meta))
            self.send_header("Access-Control-Expose-Headers", "X-TTS-Meta")
            self.end_headers()
            self.wfile.write(audio)
            return
        if path.startswith("/api/validate/"):
            drill_id = path.removeprefix("/api/validate/")
            drill = DRILLS.get(drill_id)
            if drill is None:
                return self.send_json(404, {"error": "unknown drill"})
            if not 1 <= size <= MAX_AUDIO_BYTES or self.headers.get_content_type() != "audio/wav":
                return self.send_json(413, {"error": "Expected audio/wav body up to 1 MB"})
            payload = body
            try:
                duration = validate_wav(payload)
                transcript, asr_meta, asr_seconds = transcribe(payload)
                normalized = normalize_transcript(transcript)
                expected = drill["text"]
                exact = normalized in drill["variants"]
                lexical = self.server.validator.validate(
                    transcript,
                    known_terms={expected},
                    max_new_terms=0,
                )
                passed = exact and lexical.accepted
                return self.send_json(
                    200,
                    {
                        "passed": passed,
                        "expected": expected,
                        "transcript": transcript,
                        "normalized_transcript": normalized,
                        "exact_match": exact,
                        "lexical_accepted": lexical.accepted,
                        "lexical_issues": lexical.issues,
                        "duration_seconds": round(duration, 3),
                        "asr_seconds": round(asr_seconds, 3),
                        "tts_model": "Aratako/Irodori-TTS-500M-v3",
                        "tts_settings": {
                            "num_steps": 10,
                            "duration_scale": 1.0,
                            "cfg_scale_text": 3.0,
                        },
                        "asr_model": "Kotoba-Whisper-v2.0 Q5_0",
                        "validator": "JapaneseValidator + JMdict",
                        "privacy": "audio processed locally and not saved by this server",
                        "asr_metadata": {
                            k: v
                            for k, v in asr_meta.items()
                            if k in ("language", "duration", "text")
                        },
                    },
                )
            except Exception as exc:  # surface local pipeline errors in the browser
                log_private_exception(exc)
                return self.send_json(400, {"error": public_request_error(exc)})
        self.send_json(404, {"error": "not found"})

    def log_message(self, fmt: str, *args: object) -> None:
        try:
            print(f"[fullstack] {self.address_string()} - {fmt % args}", flush=True)
        except Exception:
            # Request/error logging must not break the proxy response on a full disk.
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "localhost"))
    parser.add_argument("--port", type=int, default=8774)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be 1024..65535")
    if not DICTIONARY.is_file() or not UI.is_file():
        parser.error(f"Missing local dictionary or UI: {DICTIONARY} / {UI}")
    with DictionaryRepository(DICTIONARY) as dictionary:
        validator = JapaneseValidator(dictionary)
        server = HTTPServer((args.host, args.port), Handler)
        server.validator = validator
        print(f"Local full-stack drill: http://{args.host}:{args.port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
