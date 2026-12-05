#!/usr/bin/env python3
"""Local multi-engine TTS lab API; model-specific workers are loaded on demand."""

from __future__ import annotations

import base64
import io
import json
import os
import pathlib
import select
import socket
import subprocess
import sys
import threading
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = pathlib.Path(__file__).resolve().parent
OUT = BASE / "output"
REFS = BASE / "references"
LOGS = BASE / "logs"
WEB = BASE / "universal.html"
SBV2_URL = "http://127.0.0.1:8766"
QWEN_MODEL_ID = os.environ.get(
    "SENSEI_QWEN_TTS_MODEL_ID",
    "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-6bit",
)
QWEN_MODEL_NAME = (
    "Qwen3-TTS 0.6B CustomVoice · 4-bit"
    if "0.6B" in QWEN_MODEL_ID
    else "Qwen3-TTS 1.7B CustomVoice · 6-bit"
)
WORKERS = {
    "qwen": ("/tmp/japanese-sensei-audio-lab/qwen-mlx/bin/python", BASE / "qwen_worker.py"),
    "irodori": (
        "/tmp/japanese-sensei-audio-lab/irodori-env/bin/python",
        BASE / "irodori_worker.py",
    ),
}
MODELS = {
    "sbv2": {
        "id": "sbv2",
        "name": "Style-Bert-VITS2 · JVNV-F1 JP-Extra",
        "languages": ["Japanese"],
        "default_language": "Japanese",
        "device": "Apple MPS",
        "controls": "sbv2",
        "supports_reference_audio": False,
        "supports_compare": True,
        "model": "jvnv-F1-jp",
    },
    "qwen": {
        "id": "qwen",
        "name": QWEN_MODEL_NAME,
        "languages": [
            "Japanese",
            "Russian",
            "English",
            "Chinese",
            "German",
            "Italian",
            "Portuguese",
            "Spanish",
            "Korean",
            "French",
        ],
        "default_language": "Japanese",
        "device": "Apple MLX",
        "controls": "qwen",
        "speakers": [
            "serena",
            "vivian",
            "ono_anna",
            "sohee",
            "aiden",
            "ryan",
            "uncle_fu",
            "eric",
            "dylan",
        ],
        "supports_reference_audio": False,
        "supports_compare": True,
        "model": QWEN_MODEL_ID,
    },
    "irodori": {
        "id": "irodori",
        "name": "Irodori-TTS 500M v3",
        "languages": ["Japanese"],
        "default_language": "Japanese",
        "device": "Apple MPS",
        "controls": "irodori",
        "supports_reference_audio": True,
        "supports_caption": False,
        "supports_compare": False,
        "model": "Aratako/Irodori-TTS-500M-v3",
        "note": (
            "Поддерживает голосовой образец (reference audio). Caption/style prompt в этом "
            "checkpoint не поддерживается."
        ),
    },
}
worker_lock = threading.RLock()
worker = None
worker_engine = None
worker_log = None
worker_ready = None
worker_stdout_buffer = bytearray()
worker_stop_failed = False
WORKER_LOG_MAX_BYTES = 2 * 1024 * 1024
WORKER_LOG_BACKUP_COUNT = 3
WORKER_STREAM_IDLE_TIMEOUT_SECONDS = 180
MAX_WORKER_JSONL_LINE_BYTES = 1024 * 1024


class DownstreamClientDisconnected(Exception):
    """The downstream request socket closed or a streamed response write failed."""


class WorkerIOError(RuntimeError):
    """The Qwen worker could not be started or its JSONL pipe failed."""


def log_private_exception(exc):
    """Best-effort server-side traceback logging; never mask the active failure."""
    try:
        traceback.print_exception(type(exc), exc, exc.__traceback__, file=sys.stderr)
        sys.stderr.flush()
    except Exception:
        return False
    return True


def public_stream_error(exc):
    """Keep worker/server exception text and local paths out of NDJSON responses."""
    if isinstance(exc, TimeoutError):
        detail = "истекло время ожидания потоковой генерации"
    elif isinstance(exc, WorkerIOError):
        detail = (
            "истекло время ожидания TTS worker"
            if isinstance(exc.__cause__, TimeoutError)
            else "ошибка обмена с TTS worker"
        )
    else:
        detail = "ошибка потоковой генерации; подробности в приватном журнале"
    return f"{type(exc).__name__}: {detail}"


def public_request_error(exc):
    """Keep arbitrary exception text out of browser-facing non-stream responses."""
    return f"{type(exc).__name__}: ошибка обработки запроса; подробности в приватном журнале"


def discard_worker_log():
    try:
        return open(os.devnull, "a", encoding="utf-8")
    except OSError:
        return None


def open_worker_log(engine):
    """Open a bounded private log, falling back to /dev/null if storage fails."""
    path = LOGS / f"{engine}-worker.log"
    rotation_required = False
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        if path.exists():
            rotation_required = path.stat().st_size >= WORKER_LOG_MAX_BYTES
        if rotation_required:
            for index in range(WORKER_LOG_BACKUP_COUNT, 0, -1):
                source = path if index == 1 else path.with_name(f"{path.name}.{index - 1}")
                target = path.with_name(f"{path.name}.{index}")
                if source.exists():
                    os.replace(source, target)
    except OSError:
        # Never append indefinitely to an already oversized file if rotation fails.
        if rotation_required:
            try:
                if path.exists() and path.stat().st_size >= WORKER_LOG_MAX_BYTES:
                    return discard_worker_log()
            except OSError:
                return discard_worker_log()
    try:
        return path.open("a", encoding="utf-8")
    except OSError:
        return discard_worker_log()


def stop_worker():
    global worker, worker_engine, worker_log, worker_ready, worker_stdout_buffer
    global worker_stop_failed
    process = worker
    try:
        process_running = process is not None and process.poll() is None
    except OSError as exc:
        log_private_exception(exc)
        worker_stop_failed = True
        return False
    if process_running:
        try:
            process.terminate()
        except OSError as exc:
            log_private_exception(exc)
        try:
            process.wait(timeout=8)
        except (OSError, subprocess.TimeoutExpired) as terminate_error:
            kill_error = None
            try:
                process.kill()
            except OSError as exc:
                kill_error = exc
            kill_wait_error = None
            try:
                process.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired) as exc:
                kill_wait_error = exc
            log_private_exception(terminate_error)
            if kill_error is not None:
                log_private_exception(kill_error)
            if kill_wait_error is not None:
                log_private_exception(kill_wait_error)
        try:
            process_running = process.poll() is None
        except OSError as exc:
            log_private_exception(exc)
            worker_stop_failed = True
            return False
        if process_running:
            # Keep the process and log references: starting another MLX worker
            # here could leave an orphan consuming memory beside its replacement.
            worker_stop_failed = True
            return False
    cleanup_failed = False
    if process is not None:
        for pipe in (getattr(process, "stdin", None), getattr(process, "stdout", None)):
            close = getattr(pipe, "close", None)
            if not callable(close):
                continue
            try:
                close()
            except Exception as exc:
                log_private_exception(exc)
                cleanup_failed = True
    if worker_log is not None:
        try:
            worker_log.close()
        except Exception as exc:
            log_private_exception(exc)
            cleanup_failed = True
    if cleanup_failed:
        # The process has exited, but at least one owned descriptor could not
        # be closed. Keep every reference so a later request can retry cleanup;
        # quarantine also prevents a replacement worker from overlapping it.
        worker_stop_failed = True
        return False

    worker_stop_failed = False
    worker = None
    worker_engine = None
    worker_ready = None
    worker_stdout_buffer.clear()
    worker_log = None
    return True


def worker_poll():
    """Read worker status and quarantine it if the OS cannot establish liveness."""
    global worker_stop_failed
    if worker is None:
        return None
    try:
        return worker.poll()
    except OSError as exc:
        log_private_exception(exc)
        worker_stop_failed = True
        raise RuntimeError(
            "статус процесса worker неизвестен; worker помещён в quarantine"
        ) from exc


def downstream_socket_is_closed(downstream_socket):
    """Return whether the peer has ended its request-side TCP stream."""
    try:
        readable, _, exceptional = select.select([downstream_socket], [], [downstream_socket], 0)
    except (OSError, ValueError):
        return True
    if downstream_socket not in readable and downstream_socket not in exceptional:
        return False
    try:
        pending = downstream_socket.recv(1, socket.MSG_PEEK | getattr(socket, "MSG_DONTWAIT", 0))
    except BlockingIOError:
        return False
    except OSError:
        return True
    return not pending


def read_worker_line(downstream_socket=None, timeout=None):
    """Read one JSONL record, optionally waking on downstream TCP disconnect."""
    global worker_stdout_buffer
    if worker is None or worker.stdout is None:
        return ""
    try:
        stdout_fd = worker.stdout.fileno()
    except (AttributeError, io.UnsupportedOperation):
        # Lightweight test doubles retain the historical readline interface.
        line = worker.stdout.readline()
        return line.decode("utf-8") if isinstance(line, bytes) else line
    except ValueError as exc:
        raise OSError("worker stdout descriptor is closed") from exc

    while True:
        newline = worker_stdout_buffer.find(b"\n")
        if newline >= 0:
            if newline + 1 > MAX_WORKER_JSONL_LINE_BYTES:
                raise OSError("Qwen worker JSONL record exceeds the 1 MiB framing limit")
            raw = bytes(worker_stdout_buffer[: newline + 1])
            del worker_stdout_buffer[: newline + 1]
            return raw.decode("utf-8")
        if len(worker_stdout_buffer) > MAX_WORKER_JSONL_LINE_BYTES:
            raise OSError("Qwen worker JSONL record exceeds the 1 MiB framing limit")

        read_fds = [stdout_fd]
        exceptional_fds = []
        if downstream_socket is not None:
            read_fds.append(downstream_socket)
            exceptional_fds.append(downstream_socket)
        try:
            readable, _, exceptional = select.select(read_fds, [], exceptional_fds, timeout)
        except (OSError, ValueError) as exc:
            if downstream_socket is not None and downstream_socket_is_closed(downstream_socket):
                raise DownstreamClientDisconnected(
                    "downstream socket failed while waiting for worker output"
                ) from exc
            if isinstance(exc, ValueError):
                raise OSError("worker stdout descriptor is not selectable") from exc
            raise

        if not readable:
            raise TimeoutError("Qwen worker stdout idle timeout")

        # Prefer an already-ready worker record when both descriptors become
        # readable together. In particular, consume a final `done` record before
        # reacting to EOF so a completed, reusable worker is not killed merely
        # because the browser closed at the same instant.
        if stdout_fd in readable:
            try:
                chunk = os.read(stdout_fd, 65536)
            except OSError:
                raise
            if chunk:
                worker_stdout_buffer.extend(chunk)
                continue
            if worker_stdout_buffer:
                # JSONL records are newline-terminated. EOF with residual
                # bytes is a truncated protocol record, not a final line;
                # returning it could accept valid JSON without its framing
                # delimiter or leak a UnicodeDecodeError past worker cleanup.
                worker_stdout_buffer.clear()
                return ""
            return ""

        if downstream_socket is not None and (
            downstream_socket in exceptional or downstream_socket in readable
        ):
            try:
                pending = downstream_socket.recv(65536, getattr(socket, "MSG_DONTWAIT", 0))
            except BlockingIOError:
                pending = b"connected"
            except OSError as exc:
                raise DownstreamClientDisconnected(
                    "downstream socket closed while waiting for worker output"
                ) from exc
            if not pending:
                raise DownstreamClientDisconnected(
                    "downstream client disconnected while waiting for worker output"
                )
            # The streaming response explicitly disables keep-alive. Discard
            # pipelined bytes, but keep monitoring: a FIN may follow those bytes
            # in the same TCP receive queue and must still cancel the worker.


def ensure_worker(engine, downstream_socket=None, timeout=None):
    global worker, worker_engine, worker_log, worker_ready, worker_stdout_buffer
    if worker is not None and worker_stop_failed:
        process_running = worker_poll() is None
        if process_running:
            raise RuntimeError("Предыдущий worker всё ещё жив после неудачной остановки")
    if worker is not None and not worker_stop_failed and worker_poll() is None:
        if worker_engine == engine:
            return worker_ready
    if not stop_worker():
        raise RuntimeError("Предыдущий worker не завершился или не удалось очистить его ресурсы")
    py, script = WORKERS[engine]
    if not pathlib.Path(py).is_file() or not script.is_file():
        raise RuntimeError(f"Окружение или worker для {engine} не найден")
    worker_log = open_worker_log(engine)
    worker_stdout_buffer.clear()
    try:
        worker = subprocess.Popen(
            [py, str(script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=worker_log if worker_log is not None else subprocess.DEVNULL,
            text=False,
            bufsize=0,
        )
        if hasattr(worker.stdin, "fileno"):
            worker.stdin = io.TextIOWrapper(worker.stdin, encoding="utf-8", line_buffering=True)
    except OSError:
        # Popen may fail before creating a child, or stdin wrapping may fail
        # after Popen has already returned one. Reuse the normal ownership and
        # quarantine path so neither a live child nor an unclosed log is lost.
        try:
            if worker is not None or worker_log is not None:
                stop_worker()
        except Exception as cleanup_exc:
            try:
                log_private_exception(cleanup_exc)
            except Exception:
                pass
        raise
    worker_engine = engine
    try:
        line = read_worker_line(downstream_socket=downstream_socket, timeout=timeout)
    except UnicodeError as exc:
        log_private_exception(exc)
        stop_worker()
        raise RuntimeError(f"{engine} worker emitted invalid UTF-8 protocol data") from exc
    except OSError:
        stop_worker()
        raise
    if not line:
        code = worker_poll()
        stop_worker()
        raise RuntimeError(
            f"{engine} worker завершился при загрузке модели (exit={code}); "
            f"см. logs/{engine}-worker.log"
        )
    try:
        ready = json.loads(line)
    except Exception as exc:
        stop_worker()
        raise RuntimeError(f"{engine} worker вернул некорректный ready: {line[:300]}") from exc
    if not isinstance(ready, dict):
        stop_worker()
        raise RuntimeError(f"{engine} worker вернул ready не в виде JSON-объекта")
    if ready.get("type") != "ready":
        stop_worker()
        raise RuntimeError(f"{engine} worker не готов: {ready}")
    worker_ready = ready
    return ready


def worker_synthesize(engine, payload):
    with worker_lock:
        previous_worker = worker
        previous_engine = worker_engine
        previous_stop_failed = worker_stop_failed
        ready = ensure_worker(engine)
        started = (
            previous_worker is None
            or previous_stop_failed
            or previous_engine != engine
            or worker is not previous_worker
        )
        if worker is None or worker_poll() is not None:
            raise RuntimeError(f"{engine} worker недоступен")
        try:
            worker.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            worker.stdin.flush()
        except OSError as exc:
            log_private_exception(exc)
            try:
                stop_worker()
            except Exception as cleanup_exc:
                log_private_exception(cleanup_exc)
            raise WorkerIOError(f"{engine} worker I/O failure") from exc
        try:
            line = read_worker_line()
        except UnicodeError as exc:
            log_private_exception(exc)
            try:
                stop_worker()
            except Exception as cleanup_exc:
                log_private_exception(cleanup_exc)
            raise RuntimeError(f"{engine} worker emitted invalid UTF-8 protocol data") from exc
        except OSError as exc:
            log_private_exception(exc)
            try:
                stop_worker()
            except Exception as cleanup_exc:
                log_private_exception(cleanup_exc)
            raise WorkerIOError(f"{engine} worker I/O failure") from exc
        if not line:
            code = worker_poll()
            stop_worker()
            raise RuntimeError(
                f"{engine} worker завершился во время синтеза (exit={code}); "
                f"см. logs/{engine}-worker.log"
            )
        try:
            result = json.loads(line)
        except json.JSONDecodeError as exc:
            stop_worker()
            raise RuntimeError(
                f"{engine} worker wrote non-protocol output; see logs/{engine}-worker.log"
            ) from exc
        if not isinstance(result, dict):
            stop_worker()
            raise RuntimeError(f"{engine} worker вернул результат не в виде JSON-объекта")
        if not result.get("ok"):
            raise RuntimeError(result.get("error", "Ошибка worker"))
        result["meta"]["model_loaded_this_request"] = bool(started)
        result["meta"]["model_load_seconds"] = ready.get("load_seconds", 0.0) if started else 0.0
        wav_path = pathlib.Path(result["wav_path"]).resolve()
        if not wav_path.is_relative_to(BASE.resolve()):
            raise RuntimeError("Worker returned path outside lab")
        return wav_path.read_bytes(), result["meta"]


def worker_synthesize_stream(engine, payload, emit_event, downstream_socket=None):
    if engine != "qwen":
        raise ValueError("Chunked PCM streaming is currently supported only by Qwen")
    with worker_lock:
        try:
            previous_worker = worker
            previous_engine = worker_engine
            previous_stop_failed = worker_stop_failed
            ready = ensure_worker(
                engine,
                downstream_socket=downstream_socket,
                timeout=WORKER_STREAM_IDLE_TIMEOUT_SECONDS,
            )
            started = (
                previous_worker is None
                or previous_stop_failed
                or previous_engine != engine
                or worker is not previous_worker
            )
            if worker is None or worker_poll() is not None:
                raise RuntimeError(f"{engine} worker недоступен")
            # ensure_worker() prefers a ready record when readiness and browser
            # EOF arrive together. Recheck before dispatch so a request that
            # vanished during cold startup never starts an MLX generation.
            if downstream_socket is not None and downstream_socket_is_closed(downstream_socket):
                raise DownstreamClientDisconnected(
                    "downstream client disconnected before worker request dispatch"
                )
            request = dict(payload)
            settings = dict(request.get("settings") or {})
            settings["stream"] = True
            settings["stream_chunks"] = True
            request["settings"] = settings
            worker.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            worker.stdin.flush()
            while True:
                line = read_worker_line(
                    downstream_socket=downstream_socket,
                    timeout=WORKER_STREAM_IDLE_TIMEOUT_SECONDS,
                )
                if not line:
                    code = worker_poll()
                    stop_worker()
                    raise RuntimeError(
                        f"{engine} worker завершился во время streaming (exit={code})"
                    )
                try:
                    event = json.loads(line)
                except json.JSONDecodeError as exc:
                    stop_worker()
                    raise RuntimeError(
                        f"{engine} worker wrote non-protocol output; see logs/{engine}-worker.log"
                    ) from exc
                if not isinstance(event, dict):
                    stop_worker()
                    raise RuntimeError(
                        f"{engine} worker returned a stream event that is not a JSON object"
                    )
                event_type = event.get("type")
                if event_type == "chunk":
                    # read_worker_line() deliberately consumes worker output
                    # first when stdout and downstream EOF become ready
                    # together, so a terminal `done` record is not discarded.
                    # A PCM chunk is different: never forward it after that
                    # same readiness race has exposed a disconnected client.
                    if downstream_socket is not None and downstream_socket_is_closed(
                        downstream_socket
                    ):
                        raise DownstreamClientDisconnected(
                            "downstream client disconnected before PCM forwarding"
                        )
                    try:
                        emit_event(event)
                    except OSError as exc:
                        raise DownstreamClientDisconnected(
                            "downstream client disconnected while forwarding PCM"
                        ) from exc
                    continue
                if event_type == "error" or event.get("ok") is False:
                    raise RuntimeError(event.get("error", "Ошибка Qwen streaming worker"))
                if event_type != "done" or event.get("ok") is not True:
                    # A worker-reported generation error above is recoverable,
                    # but an unknown/malformed protocol record leaves request
                    # framing ambiguous. Do not reuse this worker for a later
                    # synthesis request.
                    stop_worker()
                    raise RuntimeError(f"Unexpected Qwen streaming worker event: {event}")
                if worker_stdout_buffer:
                    stop_worker()
                    raise RuntimeError(
                        "Qwen streaming worker emitted data after its terminal done event"
                    )
                meta = event.get("meta")
                wav_path = pathlib.Path(event.get("wav_path", "")).resolve()
                if not isinstance(meta, dict) or not wav_path.is_relative_to(BASE.resolve()):
                    raise RuntimeError("Qwen streaming worker returned invalid metadata/path")
                meta["model_loaded_this_request"] = bool(started)
                meta["model_load_seconds"] = ready.get("load_seconds", 0.0) if started else 0.0
                meta["wav_path"] = str(wav_path.relative_to(BASE.resolve()))
                return meta
        except DownstreamClientDisconnected as exc:
            # The worker cannot receive a cancellation command while its MLX
            # generator is running. Stop it when the downstream consumer is gone.
            log_private_exception(exc)
            stop_worker()
            raise
        except UnicodeError as exc:
            # A newline-terminated record with invalid UTF-8 is a protocol
            # failure just like malformed JSON. Do not leave buffered records
            # available to be misattributed to the next synthesis request.
            log_private_exception(exc)
            stop_worker()
            raise RuntimeError("Qwen worker emitted invalid UTF-8 protocol data") from exc
        except OSError as exc:
            # Keep worker-pipe/startup failures distinct from downstream socket
            # failures so the HTTP handler can report an upstream stream error.
            log_private_exception(exc)
            stop_worker()
            raise WorkerIOError("Qwen worker I/O failure") from exc


def sbv2_synthesize(payload):
    body = json.dumps(
        {"text": payload["text"], "settings": payload.get("settings", {})}, ensure_ascii=False
    ).encode()
    req = urllib.request.Request(
        SBV2_URL + "/synthesize",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            wav = response.read()
            meta = json.loads(response.headers.get("X-SBV2-Meta", "{}"))
            meta.update(
                {"engine": "Style-Bert-VITS2", "model": "jvnv-F1-jp", "language": "Japanese"}
            )
            return wav, meta
    except urllib.error.URLError as exc:
        raise RuntimeError(f"SBV2JE backend на {SBV2_URL} недоступен: {exc}") from exc


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        headers = getattr(self, "headers", None)
        user_agent = headers.get("User-Agent", "-") if headers else "-"
        referer = headers.get("Referer", "") if headers else ""
        referer_path = urllib.parse.urlsplit(referer).path[:160]
        fetch_dest = headers.get("Sec-Fetch-Dest", "-") if headers else "-"
        try:
            print(
                "[HTTP]",
                fmt % args,
                f"ua={user_agent[:120]!r}",
                f"referer_path={referer_path!r}",
                f"fetch_dest={fetch_dest[:32]!r}",
                flush=True,
            )
        except Exception:
            # Access logging is best-effort; ENOSPC/closed stderr must not abort HTTP.
            pass

    def send_json(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        route = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
        if route in ("/", "/index.html"):
            raw = WEB.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        elif route == "/stream-player":
            raw = (BASE / "qwen_stream_player.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        elif route == "/speaker-audition":
            raw = (BASE / "qwen06b-speaker-audition.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        elif route == "/longform-audition":
            raw = (BASE / "qwen06b-longform-audition.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
        elif route.startswith("/longform-audition/audio/"):
            filename = route.removeprefix("/longform-audition/audio/")
            if (
                not filename
                or pathlib.Path(filename).name != filename
                or not filename.endswith(".wav")
            ):
                return self.send_json(404, {"error": "not found"})
            audio_root = (BASE.parent / "audio" / "qwen06b-longform-serena-ryan").resolve()
            audio_path = (audio_root / filename).resolve()
            if audio_path.parent != audio_root or not audio_path.is_file():
                return self.send_json(404, {"error": "not found"})
            raw = audio_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(raw)
        elif route.startswith("/speaker-audition/audio/"):
            filename = route.removeprefix("/speaker-audition/audio/")
            if (
                not filename
                or pathlib.Path(filename).name != filename
                or not filename.endswith(".wav")
            ):
                return self.send_json(404, {"error": "not found"})
            audio_path = (BASE.parent / "audio" / "qwen06b-speaker-sweep" / filename).resolve()
            audio_root = (BASE.parent / "audio" / "qwen06b-speaker-sweep").resolve()
            if audio_path.parent != audio_root or not audio_path.is_file():
                return self.send_json(404, {"error": "not found"})
            raw = audio_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(raw)
        elif route == "/models":
            self.send_json(200, {"models": MODELS})
        elif route == "/health":
            try:
                with urllib.request.urlopen(SBV2_URL + "/health", timeout=2) as r:
                    sbv2 = json.loads(r.read())
            except Exception:
                sbv2 = {"ready": False}
            self.send_json(
                200,
                {
                    "ready": True,
                    "server": "Universal Voice Lab",
                    "active_worker": worker_engine,
                    "sbv2_ready": bool(sbv2.get("ready")),
                    "models": list(MODELS),
                },
            )
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        try:
            route = urllib.parse.urlsplit(self.path).path.rstrip("/") or "/"
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 15_000_000:
                return self.send_json(413, {"error": "request size outside allowed limit"})
            body = json.loads(self.rfile.read(size))
            if route == "/reference":
                raw = base64.b64decode(body.get("data", ""), validate=True)
                if len(raw) > 10_000_000:
                    return self.send_json(413, {"error": "reference audio exceeds 10 MB"})
                REFS.mkdir(parents=True, exist_ok=True)
                name = str(body.get("name", "reference.wav"))
                suffix = pathlib.Path(name).suffix.lower()
                if suffix not in (".wav", ".flac"):
                    return self.send_json(400, {"error": "Используй WAV или FLAC"})
                ref_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f") + suffix
                (REFS / ref_id).write_bytes(raw)
                return self.send_json(
                    200,
                    {"reference_id": ref_id, "bytes": len(raw), "name": pathlib.Path(name).name},
                )
            if route not in ("/synthesize", "/synthesize-stream"):
                return self.send_json(404, {"error": "not found"})
            engine = str(body.get("engine", ""))
            if engine not in MODELS:
                return self.send_json(400, {"error": "Unknown engine"})
            text = str(body.get("text", "")).strip()
            if not text:
                return self.send_json(400, {"error": "Введите текст"})
            if len(text) > 5000:
                return self.send_json(400, {"error": "Текст длиннее 5000 символов"})
            if route == "/synthesize-stream":
                if engine != "qwen":
                    return self.send_json(
                        400, {"error": "Streaming is currently available only for Qwen"}
                    )
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.close_connection = True
                client_connected = True

                def emit_event(event):
                    nonlocal client_connected
                    if not client_connected:
                        raise DownstreamClientDisconnected("downstream client disconnected")
                    raw = (json.dumps(event, ensure_ascii=False) + "\n").encode()
                    try:
                        self.wfile.write(raw)
                        self.wfile.flush()
                    except OSError as exc:
                        client_connected = False
                        raise DownstreamClientDisconnected(
                            "downstream client disconnected during write"
                        ) from exc

                try:
                    downstream_socket = getattr(self, "connection", None)
                    if downstream_socket is None:
                        meta = worker_synthesize_stream(engine, body, emit_event)
                    else:
                        meta = worker_synthesize_stream(
                            engine, body, emit_event, downstream_socket=downstream_socket
                        )
                    emit_event({"type": "done", "meta": meta})
                except DownstreamClientDisconnected:
                    client_connected = False
                    print("[HTTP] streaming client disconnected", flush=True)
                except Exception as exc:
                    if client_connected:
                        log_private_exception(exc)
                        try:
                            emit_event({"type": "error", "error": public_stream_error(exc)})
                        except DownstreamClientDisconnected:
                            client_connected = False
                return
            if engine == "sbv2":
                with worker_lock:
                    if not stop_worker():
                        raise RuntimeError(
                            "Предыдущий worker не завершился; SBV2 не будет запущен параллельно"
                        )
                wav, meta = sbv2_synthesize(body)
            else:
                wav, meta = worker_synthesize(engine, body)
            rawmeta = base64.b64encode(json.dumps(meta, ensure_ascii=False).encode()).decode()
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(wav)))
            self.send_header("X-Voice-Meta", rawmeta)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Expose-Headers", "X-Voice-Meta")
            self.end_headers()
            self.wfile.write(wav)
        except OSError:
            print("[HTTP] client disconnected before response completed", flush=True)
        except Exception as exc:
            log_private_exception(exc)
            try:
                self.send_json(400, {"error": public_request_error(exc)})
            except OSError:
                pass


if __name__ == "__main__":
    port = int(os.environ.get("VOICE_LAB_PORT", "8767"))
    print(f"[Universal Voice Lab] http://127.0.0.1:{port}", flush=True)
    try:
        preload_engine = os.environ.get("VOICE_LAB_PRELOAD_ENGINE", "").strip().lower()
        if preload_engine:
            if preload_engine not in WORKERS:
                raise ValueError(f"Unknown VOICE_LAB_PRELOAD_ENGINE: {preload_engine}")
            ready = ensure_worker(preload_engine)
            print(
                f"[Universal Voice Lab] preloaded {preload_engine} in "
                f"{ready.get('load_seconds', 0.0):.3f}s",
                flush=True,
            )
        ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
    finally:
        with worker_lock:
            stop_worker()
