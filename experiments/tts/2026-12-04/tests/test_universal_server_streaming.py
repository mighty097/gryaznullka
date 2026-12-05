from __future__ import annotations

import importlib.util
import io
import json
import os
import socket
from pathlib import Path

import pytest

SERVER_PATH = Path(__file__).resolve().parents[1] / "ui" / "universal_server.py"
SPEC = importlib.util.spec_from_file_location("sensei_universal_server", SERVER_PATH)
assert SPEC is not None and SPEC.loader is not None
SERVER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(SERVER)


class FakeInput:
    def write(self, _value: str) -> None:
        pass

    def flush(self) -> None:
        pass


class FakeOutput:
    def __init__(self, event: dict):
        self.line = json.dumps(event) + "\n"

    def readline(self) -> str:
        return self.line


class FakeWorker:
    def __init__(self, event: dict):
        self.stdin = FakeInput()
        self.stdout = FakeOutput(event)

    def poll(self) -> None:
        return None


@pytest.mark.parametrize("failure_point", ["write", "flush", "readline"])
def test_worker_pipe_oserror_stops_worker_and_preserves_original_error(
    monkeypatch: pytest.MonkeyPatch, failure_point: str
) -> None:
    class FailingInput:
        def write(self, _value: str) -> None:
            if failure_point == "write":
                raise OSError("worker stdin write failed")

        def flush(self) -> None:
            if failure_point == "flush":
                raise OSError("worker stdin flush failed")

    class FailingOutput:
        def readline(self) -> str:
            if failure_point == "readline":
                raise OSError("worker stdout read failed")
            raise AssertionError("stdout must not be read for this failure point")

    worker = FakeWorker({"type": "done", "ok": True, "meta": {}, "wav_path": "unused"})
    worker.stdin = FailingInput()
    worker.stdout = FailingOutput()
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    with pytest.raises(SERVER.WorkerIOError, match="Qwen worker I/O failure") as raised:
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, lambda _event: None)

    assert stopped == [True]
    assert isinstance(raised.value.__cause__, OSError)


@pytest.mark.parametrize(
    "pipe_error", [BrokenPipeError, ConnectionResetError, TimeoutError, OSError]
)
def test_worker_pipe_oserror_subclasses_remain_upstream_failures(
    monkeypatch: pytest.MonkeyPatch, pipe_error: type[OSError]
) -> None:
    worker = FakeWorker({"type": "done", "ok": True, "meta": {}, "wav_path": "unused"})

    class FailingOutput:
        def readline(self) -> str:
            raise pipe_error("synthetic worker pipe failure")

    worker.stdout = FailingOutput()
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    with pytest.raises(SERVER.WorkerIOError) as raised:
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, lambda _event: None)

    assert stopped == [True]
    assert isinstance(raised.value.__cause__, pipe_error)


def test_worker_reported_generation_error_does_not_stop_reusable_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = FakeWorker({"type": "error", "error": "model generation failed"})
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    with pytest.raises(RuntimeError, match="model generation failed"):
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, lambda _event: None)

    assert stopped == []


def test_unexpected_worker_stream_event_invalidates_worker_protocol_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = FakeWorker({"type": "progress", "step": 1})
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"type": "ready", "load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "worker_stop_failed", False)

    def invalidate_worker() -> None:
        stopped.append(True)
        SERVER.worker = None

    monkeypatch.setattr(SERVER, "stop_worker", invalidate_worker)

    with pytest.raises(RuntimeError, match="Unexpected Qwen streaming worker event"):
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, lambda _event: None)

    assert stopped == [True]
    assert SERVER.worker is None


@pytest.mark.parametrize(
    "disconnect_error", [BrokenPipeError, ConnectionResetError, TimeoutError, OSError]
)
def test_upstream_stream_disconnect_stops_the_qwen_worker(
    monkeypatch: pytest.MonkeyPatch, disconnect_error: type[Exception]
) -> None:
    worker = FakeWorker(
        {
            "type": "chunk",
            "index": 0,
            "audio_b64": "AQIDBA==",
            "sample_rate": 24000,
            "channels": 1,
            "frames": 2,
            "format": "pcm_s16le",
        }
    )
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    def disconnected(_event: dict) -> None:
        raise disconnect_error("downstream client disconnected")

    with pytest.raises(SERVER.DownstreamClientDisconnected) as raised:
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, disconnected)

    assert stopped == [True]
    assert isinstance(raised.value.__cause__, disconnect_error)


def test_stream_worker_cancels_after_downstream_eof_before_first_chunk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        stdin = FakeInput()

        @staticmethod
        def poll():
            return None

    worker = PipeWorker()
    worker.stdout = stdout
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    SERVER.worker_stdout_buffer.clear()
    try:
        downstream_peer.close()
        with pytest.raises(SERVER.DownstreamClientDisconnected):
            SERVER.worker_synthesize_stream(
                "qwen",
                {"text": "こんにちは"},
                lambda _event: None,
                downstream_socket=downstream,
            )
        assert stopped == [True]
    finally:
        downstream.close()
        os.close(write_fd)
        stdout.close()
        SERVER.worker_stdout_buffer.clear()


def test_stream_worker_does_not_forward_chunk_when_eof_and_worker_output_are_ready_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunk = {
        "type": "chunk",
        "index": 0,
        "audio_b64": "AQIDBA==",
        "sample_rate": 24000,
        "channels": 1,
        "frames": 2,
        "format": "pcm_s16le",
    }
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        @staticmethod
        def poll():
            return None

    worker = PipeWorker()

    class DisconnectAfterDispatch(FakeInput):
        def flush(self) -> None:
            downstream_peer.shutdown(socket.SHUT_WR)

    worker.stdin = DisconnectAfterDispatch()
    worker.stdout = stdout
    forwarded: list[dict] = []
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    SERVER.worker_stdout_buffer.clear()
    try:
        os.write(write_fd, (json.dumps(chunk) + "\n").encode())
        with pytest.raises(SERVER.DownstreamClientDisconnected):
            SERVER.worker_synthesize_stream(
                "qwen",
                {"text": "こんにちは"},
                forwarded.append,
                downstream_socket=downstream,
            )
        assert forwarded == []
        assert stopped == [True]
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        stdout.close()
        SERVER.worker_stdout_buffer.clear()


def test_stream_worker_preserves_done_record_when_eof_and_worker_output_are_ready_together(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wav_path = tmp_path / "completed.wav"
    wav_path.write_bytes(b"RIFF-test")
    done = {"type": "done", "ok": True, "meta": {}, "wav_path": str(wav_path)}
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        @staticmethod
        def poll():
            return None

    class DisconnectAfterDispatch(FakeInput):
        def flush(self) -> None:
            downstream_peer.shutdown(socket.SHUT_WR)

    worker = PipeWorker()
    worker.stdin = DisconnectAfterDispatch()
    worker.stdout = stdout
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "BASE", tmp_path)
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    SERVER.worker_stdout_buffer.clear()
    try:
        os.write(write_fd, (json.dumps(done) + "\n").encode())
        meta = SERVER.worker_synthesize_stream(
            "qwen",
            {"text": "こんにちは"},
            lambda _event: pytest.fail("completed event must not be forwarded as a chunk"),
            downstream_socket=downstream,
        )
        assert meta["wav_path"] == "completed.wav"
        assert stopped == []
        assert SERVER.worker is worker
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        stdout.close()
        SERVER.worker_stdout_buffer.clear()


@pytest.mark.parametrize(
    "truncated_record",
    [
        b'{"type":"done","ok":true,"meta":{},"wav_path":"completed.wav"}',
        b'{"type":"done","meta":{"speaker":"\xe3',
    ],
)
def test_stream_worker_rejects_unterminated_or_invalid_utf8_jsonl_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, truncated_record: bytes
) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        stdin = FakeInput()

        @staticmethod
        def poll():
            return None

    worker = PipeWorker()
    worker.stdout = stdout
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "BASE", tmp_path)
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    SERVER.worker_stdout_buffer.clear()
    try:
        os.write(write_fd, truncated_record)
        os.close(write_fd)
        write_fd = -1
        with pytest.raises(RuntimeError):
            SERVER.worker_synthesize_stream(
                "qwen", {"text": "こんにちは"}, lambda _event: None, downstream_socket=downstream
            )
        assert stopped == [True]
    finally:
        downstream.close()
        downstream_peer.close()
        if write_fd >= 0:
            os.close(write_fd)
        stdout.close()
        SERVER.worker_stdout_buffer.clear()


def test_stream_worker_does_not_dispatch_after_disconnect_during_cold_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class RecordingInput(FakeInput):
        def __init__(self) -> None:
            self.writes: list[str] = []

        def write(self, value: str) -> None:
            self.writes.append(value)

    audio = tmp_path / "completed.wav"
    audio.write_bytes(b"RIFF-test")
    worker = FakeWorker({"type": "done", "ok": True, "meta": {}, "wav_path": str(audio)})
    worker.stdin = RecordingInput()
    downstream, downstream_peer = socket.socketpair()
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "BASE", tmp_path)
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"type": "ready", "load_seconds": 1.0})
    # Model the race where ensure_worker consumed a ready record just as EOF
    # became visible on the browser socket.
    monkeypatch.setattr(
        SERVER,
        "ensure_worker",
        lambda _engine, **_kwargs: {"type": "ready", "load_seconds": 1.0},
    )
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    SERVER.worker_stdout_buffer.clear()
    try:
        downstream_peer.shutdown(socket.SHUT_WR)
        with pytest.raises(SERVER.DownstreamClientDisconnected):
            SERVER.worker_synthesize_stream(
                "qwen",
                {"text": "こんにちは"},
                lambda _event: None,
                downstream_socket=downstream,
            )
        assert worker.stdin.writes == []
        assert stopped == [True]
    finally:
        downstream.close()
        downstream_peer.close()
        SERVER.worker_stdout_buffer.clear()


def test_stream_worker_idle_timeout_stops_worker_and_preserves_timeout_cause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        stdin = FakeInput()

        @staticmethod
        def poll():
            return None

    worker = PipeWorker()
    worker.stdout = stdout
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    monkeypatch.setattr(SERVER, "WORKER_STREAM_IDLE_TIMEOUT_SECONDS", 0.01)
    SERVER.worker_stdout_buffer.clear()
    try:
        with pytest.raises(SERVER.WorkerIOError) as raised:
            SERVER.worker_synthesize_stream(
                "qwen",
                {"text": "こんにちは"},
                lambda _event: None,
                downstream_socket=downstream,
            )
        assert isinstance(raised.value.__cause__, TimeoutError)
        assert stopped == [True]
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        stdout.close()
        SERVER.worker_stdout_buffer.clear()


def test_closed_worker_stdout_is_reported_as_worker_io_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read_fd, write_fd = os.pipe()
    stdout = os.fdopen(read_fd, "rb", buffering=0)
    stdout.close()
    downstream, downstream_peer = socket.socketpair()

    class PipeWorker:
        stdin = FakeInput()

        @staticmethod
        def poll():
            return None

    worker = PipeWorker()
    worker.stdout = stdout
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine, **_kwargs: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))
    SERVER.worker_stdout_buffer.clear()
    try:
        with pytest.raises(SERVER.WorkerIOError) as raised:
            SERVER.worker_synthesize_stream(
                "qwen",
                {"text": "こんにちは"},
                lambda _event: None,
                downstream_socket=downstream,
            )
        assert isinstance(raised.value.__cause__, OSError)
        assert stopped == [True]
    finally:
        downstream.close()
        downstream_peer.close()
        os.close(write_fd)
        SERVER.worker_stdout_buffer.clear()


def test_worker_io_failure_is_not_misclassified_as_downstream_disconnect() -> None:
    # The HTTP handler can now send an NDJSON error while the client is still connected.
    assert not issubclass(SERVER.WorkerIOError, OSError)
    assert not issubclass(SERVER.DownstreamClientDisconnected, OSError)


def test_server_private_traceback_preserves_chained_worker_io_cause(monkeypatch) -> None:
    log = io.StringIO()
    monkeypatch.setattr(SERVER.sys, "stderr", log)
    try:
        try:
            raise TimeoutError("synthetic worker pipe timeout")
        except TimeoutError as cause:
            raise SERVER.WorkerIOError("Qwen worker I/O failure") from cause
    except SERVER.WorkerIOError as exc:
        assert SERVER.log_private_exception(exc) is True

    rendered = log.getvalue()
    assert "TimeoutError: synthetic worker pipe timeout" in rendered
    assert "WorkerIOError: Qwen worker I/O failure" in rendered


def test_server_traceback_log_failure_does_not_mask_active_exception(monkeypatch) -> None:
    class BrokenLog:
        def write(self, _value: str) -> None:
            raise OSError("simulated server log failure")

        def flush(self) -> None:
            raise AssertionError("flush must not run after write failure")

    monkeypatch.setattr(SERVER.sys, "stderr", BrokenLog())
    error = TimeoutError("original socket timeout")
    assert SERVER.log_private_exception(error) is False
    assert str(error) == "original socket timeout"


def test_public_stream_error_does_not_expose_local_exception_path() -> None:
    error = RuntimeError("failed to load /Users/private-user/model/config.json")
    public = SERVER.public_stream_error(error)
    assert "RuntimeError" in public
    assert "приватном журнале" in public
    assert "/Users/" not in public
    assert "config.json" not in public
