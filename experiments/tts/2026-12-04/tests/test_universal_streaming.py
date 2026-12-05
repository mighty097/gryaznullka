from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

SERVER_PATH = Path(__file__).resolve().parents[1] / "ui" / "universal_server.py"
ROOT = SERVER_PATH.parents[4]
sys.path.insert(0, str(ROOT))
SPEC = importlib.util.spec_from_file_location("tts_universal_server_test", SERVER_PATH)
assert SPEC is not None and SPEC.loader is not None
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)


class FakeStdin:
    def __init__(self) -> None:
        self.payload = ""
        self.closed = False

    def write(self, value: str) -> None:
        self.payload += value

    def flush(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class FakeStdout:
    def __init__(self, lines: list[str]) -> None:
        self.lines = iter(lines)

    def readline(self) -> str:
        return next(self.lines, "")


class FakeWorker:
    def __init__(self, lines: list[str]) -> None:
        self.stdin = FakeStdin()
        self.stdout = FakeStdout(lines)

    @staticmethod
    def poll() -> None:
        return None


class ReadyWorker(FakeWorker):
    def __init__(self) -> None:
        super().__init__([json.dumps({"type": "ready", "load_seconds": 0.01})])
        self.returncode = None

    def terminate(self) -> None:
        self.returncode = 0

    def wait(self, timeout: float) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    def poll(self) -> int | None:
        return self.returncode


def test_worker_stream_emits_chunks_and_returns_metadata(monkeypatch) -> None:
    chunk = {
        "type": "chunk",
        "index": 0,
        "audio_b64": "AQIDBA==",
        "sample_rate": 24000,
        "channels": 1,
        "frames": 2,
        "format": "pcm_s16le",
    }
    done = {
        "type": "done",
        "ok": True,
        "meta": {"engine": "Qwen3-TTS", "first_chunk_seconds": 0.42},
        "wav_path": str(server.BASE / "output/qwen/fake.wav"),
    }
    fake = FakeWorker([json.dumps(chunk), json.dumps(done)])
    ready = {"load_seconds": 1.25}

    def ensure_worker(engine: str, **_kwargs):
        assert engine == "qwen"
        server.worker = fake
        server.worker_engine = "qwen"
        server.worker_ready = ready
        return ready

    monkeypatch.setattr(server, "ensure_worker", ensure_worker)
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_ready", None)
    emitted = []
    meta = server.worker_synthesize_stream(
        "qwen",
        {"engine": "qwen", "text": "あ", "settings": {"stream": False}},
        emitted.append,
    )

    request = json.loads(fake.stdin.payload)
    assert request["settings"]["stream"] is True
    assert request["settings"]["stream_chunks"] is True
    assert emitted == [chunk]
    assert meta["engine"] == "Qwen3-TTS"
    assert meta["model_loaded_this_request"] is True
    assert meta["model_load_seconds"] == 1.25
    assert meta["wav_path"] == "output/qwen/fake.wav"


def test_worker_stream_propagates_worker_error(monkeypatch) -> None:
    fake = FakeWorker([json.dumps({"type": "error", "error": "synthetic failure"})])
    ready = {"load_seconds": 0.0}

    def ensure_worker(engine: str, **_kwargs):
        server.worker = fake
        server.worker_engine = engine
        server.worker_ready = ready
        return ready

    monkeypatch.setattr(server, "ensure_worker", ensure_worker)
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_ready", None)
    try:
        server.worker_synthesize_stream("qwen", {"text": "あ"}, lambda _: None)
    except RuntimeError as exc:
        assert "synthetic failure" in str(exc)
    else:
        raise AssertionError("worker error was not propagated")


def test_worker_stream_terminates_inference_when_client_disconnects(monkeypatch) -> None:
    chunk = {
        "type": "chunk",
        "index": 0,
        "audio_b64": "AQIDBA==",
        "sample_rate": 24000,
        "channels": 1,
        "frames": 2,
        "format": "pcm_s16le",
    }
    fake = FakeWorker([json.dumps(chunk)])
    ready = {"load_seconds": 0.0}
    stopped = []

    def ensure_worker(engine: str, **_kwargs):
        server.worker = fake
        server.worker_engine = engine
        server.worker_ready = ready
        return ready

    monkeypatch.setattr(server, "ensure_worker", ensure_worker)
    monkeypatch.setattr(server, "stop_worker", lambda: stopped.append(True))
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_ready", None)

    def disconnected(_event):
        raise BrokenPipeError

    try:
        server.worker_synthesize_stream("qwen", {"text": "あ"}, disconnected)
    except server.DownstreamClientDisconnected as exc:
        assert isinstance(exc.__cause__, BrokenPipeError)
    else:
        raise AssertionError("client disconnect was not propagated")

    assert stopped == [True]


@pytest.mark.parametrize("failure_mode", ["disconnect", "timeout"])
def test_cold_worker_start_is_cancellable_and_closes_pipes(
    monkeypatch, tmp_path, failure_mode: str
) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class Process:
        def __init__(self):
            self.stdin = FakeStdin()
            self.stdout = stdout
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout):
            return self.returncode

        def kill(self):
            self.returncode = -9

    process = Process()
    python = tmp_path / "python"
    script = tmp_path / "worker.py"
    python.touch()
    script.touch()
    log = io.StringIO()
    monkeypatch.setattr(server, "WORKERS", {"qwen": (str(python), script)})
    monkeypatch.setattr(server.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(server, "open_worker_log", lambda _engine: log)
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_log", None)
    monkeypatch.setattr(server, "worker_ready", None)
    server.worker_stdout_buffer.clear()
    if failure_mode == "disconnect":
        downstream_peer.close()
    else:
        monkeypatch.setattr(server, "WORKER_STREAM_IDLE_TIMEOUT_SECONDS", 0.01)
    try:
        if failure_mode == "disconnect":
            with pytest.raises(server.DownstreamClientDisconnected):
                server.worker_synthesize_stream(
                    "qwen",
                    {"text": "こんにちは"},
                    lambda _event: None,
                    downstream_socket=downstream,
                )
        else:
            with pytest.raises(server.WorkerIOError) as raised:
                server.worker_synthesize_stream(
                    "qwen",
                    {"text": "こんにちは"},
                    lambda _event: None,
                    downstream_socket=downstream,
                )
            assert isinstance(raised.value.__cause__, TimeoutError)
            assert "истекло время ожидания TTS worker" in server.public_stream_error(raised.value)
        assert server.worker is None
        assert process.stdin.closed
        assert process.stdout.closed
        assert log.closed
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        server.worker_stdout_buffer.clear()


def test_worker_stdout_wait_treats_tcp_write_half_close_as_stream_cancel(monkeypatch) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    client, peer = socket.socketpair()

    class PipeWorker:
        pass

    worker = PipeWorker()
    worker.stdout = stdout
    monkeypatch.setattr(server, "worker", worker)
    server.worker_stdout_buffer.clear()
    try:
        peer.shutdown(socket.SHUT_WR)
        with pytest.raises(server.DownstreamClientDisconnected):
            server.read_worker_line(downstream_socket=client)
    finally:
        client.close()
        peer.close()
        os.close(write_fd)
        stdout.close()
        server.worker_stdout_buffer.clear()


def test_worker_stdout_reader_preserves_multiple_buffered_jsonl_records(monkeypatch) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)

    class PipeWorker:
        pass

    worker = PipeWorker()
    worker.stdout = stdout
    monkeypatch.setattr(server, "worker", worker)
    server.worker_stdout_buffer.clear()
    try:
        os.write(write_fd, b'{"type":"chunk"}\n{"type":"done"}\n')
        assert json.loads(server.read_worker_line()) == {"type": "chunk"}
        assert json.loads(server.read_worker_line()) == {"type": "done"}
    finally:
        os.close(write_fd)
        stdout.close()
        server.worker_stdout_buffer.clear()


def test_worker_done_record_wins_race_with_downstream_eof(monkeypatch) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    client, peer = socket.socketpair()

    class PipeWorker:
        pass

    worker = PipeWorker()
    worker.stdout = stdout
    monkeypatch.setattr(server, "worker", worker)
    server.worker_stdout_buffer.clear()
    try:
        os.write(write_fd, b'{"type":"done"}\n')
        peer.close()
        assert json.loads(server.read_worker_line(downstream_socket=client)) == {"type": "done"}
    finally:
        client.close()
        os.close(write_fd)
        stdout.close()
        server.worker_stdout_buffer.clear()


def test_worker_stdout_readiness_is_not_misclassified_as_disconnect(monkeypatch) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        pass

    worker = PipeWorker()
    worker.stdout = stdout
    monkeypatch.setattr(server, "worker", worker)
    server.worker_stdout_buffer.clear()
    try:
        downstream_peer.sendall(b"pipelined bytes")
        writer = threading.Thread(
            target=lambda: (threading.Event().wait(0.01), os.write(write_fd, b'{"type":"done"}\n')),
            daemon=True,
        )
        writer.start()
        assert json.loads(server.read_worker_line(downstream_socket=downstream)) == {"type": "done"}
        writer.join(timeout=1)
        assert not writer.is_alive()
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        stdout.close()
        server.worker_stdout_buffer.clear()


def test_worker_stdout_wait_detects_eof_after_pipelined_bytes(monkeypatch) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        pass

    worker = PipeWorker()
    worker.stdout = stdout
    monkeypatch.setattr(server, "worker", worker)
    server.worker_stdout_buffer.clear()
    try:
        downstream_peer.sendall(b"pipelined request")
        downstream_peer.shutdown(socket.SHUT_WR)
        with pytest.raises(server.DownstreamClientDisconnected):
            server.read_worker_line(downstream_socket=downstream, timeout=0.05)
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        stdout.close()
        server.worker_stdout_buffer.clear()


def test_http_stream_route_cancels_silent_worker_and_serves_next_request(monkeypatch) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    stopped = threading.Event()

    class PipeWorker:
        stdin = FakeStdin()

        @staticmethod
        def poll():
            return None

    worker = PipeWorker()
    worker.stdout = stdout
    monkeypatch.setattr(server, "worker", worker)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_ready", {"load_seconds": 0.0})

    def stop_worker():
        stopped.set()
        server.worker = None
        return True

    monkeypatch.setattr(server, "stop_worker", stop_worker)
    server.worker_stdout_buffer.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    client = socket.create_connection(httpd.server_address, timeout=2)
    body = json.dumps({"engine": "qwen", "text": "あ"}).encode()
    client.sendall(
        b"POST /synthesize-stream HTTP/1.1\r\nHost: localhost\r\n"
        b"Content-Type: application/json\r\nConnection: close\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\n\r\n"
        + body
    )
    headers = bytearray()
    try:
        while b"\r\n\r\n" not in headers:
            headers.extend(client.recv(4096))
        client.close()
        assert stopped.wait(2), "worker was not stopped after browser EOF"
        with urllib.request.urlopen(
            f"http://127.0.0.1:{httpd.server_port}/models", timeout=2
        ) as response:
            assert response.status == 200
    finally:
        try:
            client.close()
        except OSError:
            pass
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)
        os.close(write_fd)
        stdout.close()
        server.worker_stdout_buffer.clear()


def test_http_endpoint_sends_close_delimited_ndjson(monkeypatch) -> None:
    chunk = {
        "type": "chunk",
        "index": 0,
        "audio_b64": "AQIDBA==",
        "sample_rate": 24000,
        "channels": 1,
        "frames": 2,
        "format": "pcm_s16le",
    }

    def fake_stream(engine, payload, emit_event, **_kwargs):
        assert engine == "qwen"
        assert payload["text"] == "あ"
        emit_event(chunk)
        return {"first_chunk_seconds": 0.1, "audio_seconds": 0.2}

    monkeypatch.setattr(server, "worker_synthesize_stream", fake_stream)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps({"engine": "qwen", "text": "あ", "settings": {}}).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/synthesize-stream",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            assert response.headers.get("Transfer-Encoding") is None
            assert response.headers.get("Connection") == "close"
            events = [json.loads(line) for line in response.read().decode().splitlines()]
        assert events[0] == chunk
        assert events[1] == {
            "type": "done",
            "meta": {"first_chunk_seconds": 0.1, "audio_seconds": 0.2},
        }
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_http_endpoint_reports_worker_io_failure_to_connected_client(monkeypatch) -> None:
    def failed_worker_stream(_engine, _payload, _emit_event, **_kwargs):
        raise server.WorkerIOError("Qwen worker I/O failure")

    monkeypatch.setattr(server, "worker_synthesize_stream", failed_worker_stream)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps({"engine": "qwen", "text": "あ", "settings": {}}).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/synthesize-stream",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            events = [json.loads(line) for line in response.read().decode().splitlines()]
        assert events == [{"type": "error", "error": "WorkerIOError: ошибка обмена с TTS worker"}]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_stream_player_route_accepts_trailing_slash_and_query() -> None:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        for suffix in ("/stream-player", "/stream-player/", "/stream-player/?source=direct"):
            with urllib.request.urlopen(
                f"http://127.0.0.1:{httpd.server_port}{suffix}", timeout=5
            ) as response:
                page = response.read().decode()
                assert response.status == 200
                assert "Qwen TTS — потоковая озвучка" in page
                assert "synthesize-stream" in page
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_speaker_audition_serves_page_and_only_named_wav_files(monkeypatch, tmp_path) -> None:
    ui = tmp_path / "ui"
    audio = tmp_path / "audio" / "qwen06b-speaker-sweep"
    ui.mkdir()
    audio.mkdir(parents=True)
    (ui / "qwen06b-speaker-audition.html").write_text("audition page", encoding="utf-8")
    (audio / "01_greeting_serena.wav").write_bytes(b"RIFFfake")
    monkeypatch.setattr(server, "BASE", ui)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        with urllib.request.urlopen(base + "/speaker-audition") as response:
            assert response.status == 200
            assert response.read() == b"audition page"
        with urllib.request.urlopen(
            base + "/speaker-audition/audio/01_greeting_serena.wav"
        ) as response:
            assert response.headers.get("Content-Type") == "audio/wav"
            assert response.read() == b"RIFFfake"
        for unsafe in ("../secret.wav", "%2e%2e%2fsecret.wav", "missing.mp3"):
            try:
                urllib.request.urlopen(base + "/speaker-audition/audio/" + unsafe)
            except urllib.error.HTTPError as exc:
                assert exc.code == 404
            else:
                raise AssertionError(f"unsafe or missing audio path was served: {unsafe}")
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_longform_audition_serves_page_and_audio_safely(monkeypatch, tmp_path) -> None:
    ui = tmp_path / "ui"
    audio = tmp_path / "audio" / "qwen06b-longform-serena-ryan"
    ui.mkdir()
    audio.mkdir(parents=True)
    (ui / "qwen06b-longform-audition.html").write_text("longform page", encoding="utf-8")
    (audio / "greeting_serena_r1.wav").write_bytes(b"RIFFlongform")
    monkeypatch.setattr(server, "BASE", ui)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        with urllib.request.urlopen(base + "/longform-audition") as response:
            assert response.status == 200
            assert response.read() == b"longform page"
        with urllib.request.urlopen(
            base + "/longform-audition/audio/greeting_serena_r1.wav"
        ) as response:
            assert response.headers.get("Content-Type") == "audio/wav"
            assert response.read() == b"RIFFlongform"
        for unsafe in ("../secret.wav", "%2e%2e%2fsecret.wav", "missing.mp3"):
            try:
                urllib.request.urlopen(base + "/longform-audition/audio/" + unsafe)
            except urllib.error.HTTPError as exc:
                assert exc.code == 404
            else:
                raise AssertionError(f"unsafe or missing audio path was served: {unsafe}")
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_voice_loop_client_reassembles_streamed_pcm(monkeypatch) -> None:
    from tools.measure_voice_loop import _synthesize_qwen

    chunk = {
        "type": "chunk",
        "index": 0,
        "audio_b64": "AQIDBA==",
        "sample_rate": 24000,
        "channels": 1,
        "frames": 2,
        "format": "pcm_s16le",
    }

    def fake_stream(engine, payload, emit_event, **_kwargs):
        emit_event(chunk)
        return {"first_chunk_seconds": 0.1, "audio_seconds": round(2 / 24000, 6)}

    monkeypatch.setattr(server, "worker_synthesize_stream", fake_stream)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        meta, elapsed, wav_bytes, first_chunk = _synthesize_qwen(
            base_url=base,
            stream_url=base,
            text="あ",
            speaker="ono_anna",
            timeout=5,
            temperature=0.7,
            max_tokens=64,
            instruct="short",
        )
        assert elapsed > 0
        assert first_chunk is not None
        assert meta["client_first_chunk_seconds"] > 0
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav_file:
            assert wav_file.getframerate() == 24000
            assert wav_file.getnchannels() == 1
            assert wav_file.getnframes() == 2
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_first_worker_start_creates_missing_logs_directory(monkeypatch, tmp_path) -> None:
    logs = tmp_path / "first-launch" / "logs"
    python = tmp_path / "python"
    script = tmp_path / "worker.py"
    python.touch()
    script.touch()
    fake = ReadyWorker()
    monkeypatch.setattr(server, "LOGS", logs)
    monkeypatch.setattr(server, "WORKERS", {"qwen": (str(python), script)})
    monkeypatch.setattr(server.subprocess, "Popen", lambda *args, **kwargs: fake)
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_log", None)
    monkeypatch.setattr(server, "worker_ready", None)

    ready = server.ensure_worker("qwen")

    assert ready["type"] == "ready"
    assert (logs / "qwen-worker.log").is_file()
    server.stop_worker()


def test_worker_log_rotates_bounded_history(monkeypatch, tmp_path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    current = logs / "qwen-worker.log"
    current.write_text("current!", encoding="utf-8")
    (logs / "qwen-worker.log.1").write_text("previous", encoding="utf-8")
    monkeypatch.setattr(server, "LOGS", logs)
    monkeypatch.setattr(server, "WORKER_LOG_MAX_BYTES", 8)
    monkeypatch.setattr(server, "WORKER_LOG_BACKUP_COUNT", 2)

    handle = server.open_worker_log("qwen")
    try:
        assert current.read_text(encoding="utf-8") == ""
        assert (logs / "qwen-worker.log.1").read_text(encoding="utf-8") == "current!"
        assert (logs / "qwen-worker.log.2").read_text(encoding="utf-8") == "previous"
    finally:
        handle.close()


def test_oversized_worker_log_falls_back_when_rotation_is_denied(monkeypatch, tmp_path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    current = logs / "qwen-worker.log"
    current.write_text("existing log must remain unchanged", encoding="utf-8")
    monkeypatch.setattr(server, "LOGS", logs)
    monkeypatch.setattr(server, "WORKER_LOG_MAX_BYTES", 8)

    def deny_rotation(*_args, **_kwargs):
        raise PermissionError("simulated rotation denied")

    monkeypatch.setattr(server.os, "replace", deny_rotation)
    handle = server.open_worker_log("qwen")
    try:
        assert handle.name == os.devnull
        assert current.read_text(encoding="utf-8") == "existing log must remain unchanged"
    finally:
        handle.close()


def test_stream_handler_hides_private_exception_text_from_browser(monkeypatch) -> None:
    class Writer:
        writes: list[bytes] = []

        def write(self, value: bytes) -> None:
            self.writes.append(value)

        def flush(self) -> None:
            pass

    class TestHandler(server.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

    body = json.dumps({"engine": "qwen", "text": "こんにちは"}).encode()
    handler = object.__new__(TestHandler)
    handler.path = "/synthesize-stream"
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    writer = Writer()
    writer.writes = []
    handler.wfile = writer
    logged: list[BaseException] = []

    def fail_stream(*_args, **_kwargs):
        raise RuntimeError("failed to load /Users/private-user/model/config.json")

    monkeypatch.setattr(server, "worker_synthesize_stream", fail_stream)
    monkeypatch.setattr(server, "log_private_exception", lambda exc: logged.append(exc) or True)
    handler.do_POST()

    payload = b"".join(writer.writes)
    assert logged and isinstance(logged[0], RuntimeError)
    assert b"/Users/private-user" not in payload
    assert "приватном журнале".encode() in payload
    assert writer.writes[-1].endswith(b"\n")
    assert b"0\r\n\r\n" not in payload


def test_non_stream_handler_hides_private_exception_text_from_browser_even_if_logging_fails(
    monkeypatch,
) -> None:
    class Writer:
        def __init__(self) -> None:
            self.writes: list[bytes] = []

        def write(self, value: bytes) -> None:
            self.writes.append(value)

        def flush(self) -> None:
            pass

    class TestHandler(server.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

    body = json.dumps({"engine": "qwen", "text": "こんにちは"}).encode()
    handler = object.__new__(TestHandler)
    handler.path = "/synthesize"
    handler.headers = {"Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    writer = Writer()
    handler.wfile = writer
    logged: list[BaseException] = []

    def fail_synthesis(*_args, **_kwargs):
        raise RuntimeError("failed to load /Users/private-user/model/config.json")

    monkeypatch.setattr(server, "worker_synthesize", fail_synthesis)

    def record_exception(exc: BaseException) -> bool:
        logged.append(exc)
        return False

    monkeypatch.setattr(server, "log_private_exception", record_exception)
    handler.do_POST()

    payload = b"".join(writer.writes)
    assert logged and isinstance(logged[0], RuntimeError)
    assert b"/Users/private-user" not in payload
    assert "приватном журнале".encode() in payload


def test_worker_log_storage_failure_falls_back_without_blocking_worker(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(server, "LOGS", tmp_path / "logs")

    def fail_open(_path, *_args, **_kwargs):
        raise OSError("simulated log volume failure")

    monkeypatch.setattr(Path, "open", fail_open)
    handle = server.open_worker_log("qwen")
    assert handle is not None
    assert handle.name == os.devnull
    handle.close()


def test_worker_spawn_failure_closes_open_log_handle(monkeypatch, tmp_path) -> None:
    python = tmp_path / "python"
    script = tmp_path / "worker.py"
    python.touch()
    script.touch()
    log = io.StringIO()
    monkeypatch.setattr(server, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(server, "WORKERS", {"qwen": (str(python), script)})
    monkeypatch.setattr(server, "open_worker_log", lambda _engine: log)

    def fail_spawn(*_args, **_kwargs):
        raise OSError("simulated process spawn failure")

    monkeypatch.setattr(server.subprocess, "Popen", fail_spawn)
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_log", None)
    monkeypatch.setattr(server, "worker_ready", None)

    try:
        server.ensure_worker("qwen")
    except OSError as exc:
        assert "simulated process spawn failure" in str(exc)
    else:
        raise AssertionError("worker spawn failure was not propagated")

    assert log.closed
    assert server.worker_log is None


def test_stop_worker_retains_live_process_after_terminate_and_kill_failure(monkeypatch) -> None:
    class StubbornWorker:
        stdin = FakeStdin()
        stdout = io.BytesIO()

        def poll(self):
            return None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout):
            raise server.subprocess.TimeoutExpired("qwen_worker", timeout)

    process = StubbornWorker()
    log = io.StringIO()
    monkeypatch.setattr(server, "worker", process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_ready", {"type": "ready"})
    monkeypatch.setattr(server, "worker_log", log)

    assert server.stop_worker() is False
    assert server.worker is process
    assert server.worker_engine == "qwen"
    assert server.worker_log is log
    assert not log.closed
    assert server.worker_stop_failed is True
    assert not process.stdin.closed
    assert not process.stdout.closed
    with pytest.raises(RuntimeError, match="worker"):
        server.ensure_worker("qwen")
    assert server.worker is process


def test_ensure_worker_recovers_after_quarantined_process_exits(monkeypatch, tmp_path) -> None:
    class ExitedWorker:
        def __init__(self) -> None:
            self.stdin = FakeStdin()
            self.stdout = io.BytesIO()

        @staticmethod
        def poll() -> int:
            return -9

    python = tmp_path / "python"
    script = tmp_path / "worker.py"
    python.touch()
    script.touch()
    old_process = ExitedWorker()
    old_log = io.StringIO()
    replacement = ReadyWorker()
    monkeypatch.setattr(server, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(server, "WORKERS", {"qwen": (str(python), script)})
    monkeypatch.setattr(server.subprocess, "Popen", lambda *_args, **_kwargs: replacement)
    monkeypatch.setattr(server, "worker", old_process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_log", old_log)
    monkeypatch.setattr(server, "worker_ready", {"type": "ready", "stale": True})
    monkeypatch.setattr(server, "worker_stop_failed", True)

    ready = server.ensure_worker("qwen")

    assert ready["type"] == "ready"
    assert server.worker is replacement
    assert server.worker_stop_failed is False
    assert old_process.stdin.closed
    assert old_process.stdout.closed
    assert old_log.closed


def test_ensure_worker_keeps_quarantine_when_process_status_remains_unknown(monkeypatch) -> None:
    class UnknownWorker:
        stdin = FakeStdin()
        stdout = io.BytesIO()

        @staticmethod
        def poll():
            raise OSError("synthetic persistent waitpid failure")

    process = UnknownWorker()
    log = io.StringIO()
    server_log = io.StringIO()
    monkeypatch.setattr(server, "worker", process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_log", log)
    monkeypatch.setattr(server, "worker_ready", {"type": "ready"})
    monkeypatch.setattr(server, "worker_stop_failed", True)
    monkeypatch.setattr(server.sys, "stderr", server_log)

    with pytest.raises(RuntimeError, match="статус процесса worker неизвестен") as caught:
        server.ensure_worker("qwen")

    assert isinstance(caught.value.__cause__, OSError)
    assert server.worker is process
    assert server.worker_log is log
    assert not log.closed
    assert not process.stdin.closed
    assert not process.stdout.closed
    assert server.worker_stop_failed is True
    assert "synthetic persistent waitpid failure" in server_log.getvalue()


@pytest.mark.parametrize("failed_resource", ["stdin", "stdout", "log"])
def test_ensure_worker_retains_cleanup_state_when_close_fails(
    monkeypatch, tmp_path, failed_resource: str
) -> None:
    class RetryClose:
        def __init__(self, fail_once: bool = False) -> None:
            self.fail_once = fail_once
            self.closed = False
            self.close_calls = 0

        def close(self) -> None:
            self.close_calls += 1
            if self.fail_once:
                self.fail_once = False
                raise OSError(f"synthetic {failed_resource} close failure")
            self.closed = True

    class ExitedWorker:
        def __init__(self) -> None:
            self.stdin = RetryClose(failed_resource == "stdin")
            self.stdout = RetryClose(failed_resource == "stdout")

        @staticmethod
        def poll() -> int:
            return -9

    python = tmp_path / "python"
    script = tmp_path / "worker.py"
    python.touch()
    script.touch()
    old_process = ExitedWorker()
    old_log = RetryClose(failed_resource == "log")
    replacement = ReadyWorker()
    spawn_calls: list[bool] = []
    monkeypatch.setattr(server, "LOGS", tmp_path / "logs")
    monkeypatch.setattr(server, "WORKERS", {"qwen": (str(python), script)})
    monkeypatch.setattr(
        server.subprocess,
        "Popen",
        lambda *_args, **_kwargs: (spawn_calls.append(True), replacement)[1],
    )
    monkeypatch.setattr(server, "open_worker_log", lambda _engine: io.StringIO())
    monkeypatch.setattr(server, "worker", old_process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_log", old_log)
    monkeypatch.setattr(server, "worker_ready", {"type": "ready", "stale": True})
    monkeypatch.setattr(server, "worker_stop_failed", True)

    with pytest.raises(RuntimeError, match="очист"):
        server.ensure_worker("qwen")

    assert server.worker is old_process
    assert server.worker_log is old_log
    assert server.worker_stop_failed is True
    assert old_process.stdin.closed is (failed_resource != "stdin")
    assert old_process.stdout.closed is (failed_resource != "stdout")
    assert old_log.closed is (failed_resource != "log")
    assert spawn_calls == []

    ready = server.ensure_worker("qwen")

    assert ready["type"] == "ready"
    assert server.worker is replacement
    assert server.worker_stop_failed is False
    assert spawn_calls == [True]
    assert old_process.stdin.closed
    assert old_process.stdout.closed
    assert old_log.closed


def test_ensure_worker_preserves_private_log_when_popen_and_log_close_fail(
    monkeypatch, tmp_path
) -> None:
    class BrokenDiagnosticStream:
        def write(self, _value: str) -> None:
            raise OSError("synthetic diagnostic stream failure")

        def flush(self) -> None:
            raise OSError("synthetic diagnostic flush failure")

    class RetryCloseLog:
        def __init__(self) -> None:
            self.close_calls = 0
            self.closed = False

        def close(self) -> None:
            self.close_calls += 1
            if self.close_calls == 1:
                raise OSError("synthetic private log close failure")
            self.closed = True

    python = tmp_path / "python"
    script = tmp_path / "worker.py"
    python.touch()
    script.touch()
    private_log = RetryCloseLog()
    replacement_log = io.StringIO()
    replacement = ReadyWorker()
    spawn_error = OSError("synthetic Popen failure")
    spawn_calls = 0

    def popen(*_args, **_kwargs):
        nonlocal spawn_calls
        spawn_calls += 1
        if spawn_calls == 1:
            raise spawn_error
        return replacement

    monkeypatch.setattr(server, "WORKERS", {"qwen": (str(python), script)})
    monkeypatch.setattr(
        server,
        "open_worker_log",
        lambda _engine: private_log if spawn_calls == 0 else replacement_log,
    )
    monkeypatch.setattr(server.subprocess, "Popen", popen)
    monkeypatch.setattr(server, "worker", None)
    monkeypatch.setattr(server, "worker_engine", None)
    monkeypatch.setattr(server, "worker_ready", None)
    monkeypatch.setattr(server, "worker_log", None)
    monkeypatch.setattr(server, "worker_stop_failed", False)
    monkeypatch.setattr(server.sys, "stderr", BrokenDiagnosticStream())

    with pytest.raises(OSError) as caught:
        server.ensure_worker("qwen")

    assert caught.value is spawn_error
    assert server.worker is None
    assert server.worker_log is private_log
    assert server.worker_stop_failed is True
    assert private_log.close_calls == 1
    assert private_log.closed is False
    assert spawn_calls == 1

    ready = server.ensure_worker("qwen")

    assert ready["type"] == "ready"
    assert private_log.close_calls == 2
    assert private_log.closed is True
    assert server.worker is replacement
    assert server.worker_log is replacement_log
    assert server.worker_stop_failed is False
    assert spawn_calls == 2


@pytest.mark.parametrize("streaming", [False, True])
def test_synthesis_entrypoint_quarantines_worker_when_initial_poll_fails(
    monkeypatch, streaming: bool
) -> None:
    class UnknownWorker:
        stdin = FakeStdin()
        stdout = io.BytesIO()

        @staticmethod
        def poll():
            raise OSError("synthetic synthesis-entry poll failure")

    process = UnknownWorker()
    log = io.StringIO()
    server_log = io.StringIO()
    monkeypatch.setattr(server, "worker", process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_log", log)
    monkeypatch.setattr(server, "worker_ready", {"type": "ready"})
    monkeypatch.setattr(server, "worker_stop_failed", False)
    monkeypatch.setattr(server.sys, "stderr", server_log)

    with pytest.raises(RuntimeError, match="статус процесса worker неизвестен") as caught:
        if streaming:
            server.worker_synthesize_stream(
                "qwen", {"engine": "qwen", "text": "こんにちは"}, lambda _event: None
            )
        else:
            server.worker_synthesize("qwen", {"engine": "qwen", "text": "こんにちは"})

    assert isinstance(caught.value.__cause__, OSError)
    assert server.worker is process
    assert server.worker_log is log
    assert server.worker_stop_failed is True
    assert not process.stdin.closed
    assert not process.stdout.closed
    assert "synthetic synthesis-entry poll failure" in server_log.getvalue()


def test_stop_worker_logs_terminate_and_kill_failures_without_dropping_reference(
    monkeypatch,
) -> None:
    class UnkillableWorker:
        def poll(self):
            return None

        def terminate(self):
            pass

        def kill(self):
            raise PermissionError("synthetic kill denied")

        def wait(self, timeout):
            raise server.subprocess.TimeoutExpired("qwen_worker", timeout)

    process = UnkillableWorker()
    log = io.StringIO()
    server_log = io.StringIO()
    monkeypatch.setattr(server, "worker", process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_ready", {"type": "ready"})
    monkeypatch.setattr(server, "worker_log", log)
    monkeypatch.setattr(server.sys, "stderr", server_log)

    assert server.stop_worker() is False
    assert server.worker is process
    assert server.worker_log is log
    assert "TimeoutExpired" in server_log.getvalue()
    assert "PermissionError: synthetic kill denied" in server_log.getvalue()


@pytest.mark.parametrize("poll_failure_call", [1, 2])
def test_stop_worker_poll_failure_keeps_uncertain_worker_quarantined(
    monkeypatch, poll_failure_call: int
) -> None:
    class UncertainWorker:
        stdin = FakeStdin()
        stdout = io.BytesIO()

        def __init__(self) -> None:
            self.poll_calls = 0

        def poll(self):
            self.poll_calls += 1
            if self.poll_calls == poll_failure_call:
                raise OSError("synthetic waitpid status unavailable")
            return None

        def terminate(self):
            pass

        def kill(self):
            pass

        def wait(self, timeout):
            raise server.subprocess.TimeoutExpired("qwen_worker", timeout)

    process = UncertainWorker()
    log = io.StringIO()
    server_log = io.StringIO()
    ready = {"type": "ready", "load_seconds": 1.0}
    monkeypatch.setattr(server, "worker", process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_ready", ready)
    monkeypatch.setattr(server, "worker_log", log)
    monkeypatch.setattr(server.sys, "stderr", server_log)
    monkeypatch.setattr(server, "worker_stop_failed", False)

    try:
        stop_result = server.stop_worker()
    except OSError:
        stop_result = None
    if stop_result is None:
        # On the pre-fix path, a later successful poll incorrectly reuses the
        # stale ready state because the failed stop never set the guard.
        with pytest.raises(RuntimeError, match="worker"):
            server.ensure_worker("qwen")
    else:
        assert stop_result is False
        with pytest.raises(RuntimeError, match="worker"):
            server.ensure_worker("qwen")

    assert server.worker is process
    assert server.worker_log is log
    assert not log.closed
    assert not process.stdin.closed
    assert not process.stdout.closed
    assert server.worker_stop_failed is True
    assert "OSError: synthetic waitpid status unavailable" in server_log.getvalue()

    assert server.worker is process


@pytest.mark.parametrize("terminator", [b"", b"\n"])
def test_worker_stream_rejects_oversized_jsonl_record_and_stops_worker(
    monkeypatch, terminator: bytes
) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()
    writer_errors: list[OSError] = []
    sent = threading.Event()

    class Process:
        def __init__(self) -> None:
            self.stdin = FakeStdin()
            self.stdout = stdout
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout):
            return self.returncode

        def kill(self):
            self.returncode = -9

    process = Process()
    log = io.StringIO()
    monkeypatch.setattr(server, "worker", process)
    monkeypatch.setattr(server, "worker_engine", "qwen")
    monkeypatch.setattr(server, "worker_ready", {"type": "ready", "load_seconds": 0.0})
    monkeypatch.setattr(server, "worker_log", log)
    monkeypatch.setattr(server, "worker_stop_failed", False)
    monkeypatch.setattr(server, "WORKER_STREAM_IDLE_TIMEOUT_SECONDS", 0.1)
    monkeypatch.setattr(server, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    server.worker_stdout_buffer.clear()

    payload = b"x" * (server.MAX_WORKER_JSONL_LINE_BYTES + 64) + terminator

    def write_oversized_record() -> None:
        try:
            view = memoryview(payload)
            while view:
                view = view[os.write(write_fd, view) :]
            sent.set()
        except OSError as exc:
            writer_errors.append(exc)

    writer = threading.Thread(target=write_oversized_record, daemon=True)
    writer.start()
    try:
        with pytest.raises(server.WorkerIOError, match="Qwen worker I/O failure") as raised:
            server.worker_synthesize_stream(
                "qwen", {"text": "こんにちは"}, lambda _event: None, downstream_socket=downstream
            )

        assert isinstance(raised.value.__cause__, OSError)
        assert "JSONL record exceeds" in str(raised.value.__cause__)
        assert server.worker is None
        assert process.stdin.closed
        assert stdout.closed
        assert log.closed
        assert len(server.worker_stdout_buffer) == 0
        writer.join(timeout=1)
        assert not writer.is_alive()
        assert sent.is_set() or writer_errors
    finally:
        downstream.close()
        downstream_peer.close()
        try:
            os.close(write_fd)
        except OSError:
            pass
        writer.join(timeout=1)
        server.worker_stdout_buffer.clear()


def test_first_reference_upload_creates_missing_directory(monkeypatch, tmp_path) -> None:
    references = tmp_path / "first-launch" / "references"
    monkeypatch.setattr(server, "REFS", references)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        payload = b"RIFF-test-reference"
        body = json.dumps(
            {"name": "reference.wav", "data": base64.b64encode(payload).decode("ascii")}
        ).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/reference",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            result = json.loads(response.read())
        saved = references / result["reference_id"]
        assert references.is_dir()
        assert saved.read_bytes() == payload
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_http_access_log_records_safe_request_context(capsys) -> None:
    handler = object.__new__(server.Handler)
    handler.headers = {
        "User-Agent": "Firefox test agent",
        "Referer": "http://127.0.0.1:8770/stream-player?private=value",
        "Sec-Fetch-Dest": "empty",
    }

    server.Handler.log_message(handler, '"%s" %s', "GET /api/health HTTP/1.1", 404)

    logged = capsys.readouterr().out
    assert "GET /api/health HTTP/1.1" in logged
    assert "ua='Firefox test agent'" in logged
    assert "referer_path='/stream-player'" in logged
    assert "fetch_dest='empty'" in logged
    assert "private=value" not in logged


def test_http_access_log_failure_does_not_escape_handler(monkeypatch) -> None:
    def fail_print(*_args, **_kwargs):
        raise OSError("simulated full access-log volume")

    monkeypatch.setattr("builtins.print", fail_print)
    handler = object.__new__(server.Handler)
    handler.headers = {"User-Agent": "test", "Referer": "", "Sec-Fetch-Dest": "empty"}
    server.Handler.log_message(handler, '"%s" %s', "GET /health HTTP/1.1", 200)
