from __future__ import annotations

import importlib.util
import json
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
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    with pytest.raises(
        OSError, match=f"worker stdin {failure_point} failed|worker stdout read failed"
    ):
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, lambda _event: None)

    assert stopped == [True]


def test_worker_reported_generation_error_does_not_stop_reusable_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = FakeWorker({"type": "error", "error": "model generation failed"})
    stopped: list[bool] = []
    monkeypatch.setattr(SERVER, "worker", worker)
    monkeypatch.setattr(SERVER, "worker_engine", "qwen")
    monkeypatch.setattr(SERVER, "worker_ready", {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    with pytest.raises(RuntimeError, match="model generation failed"):
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, lambda _event: None)

    assert stopped == []


@pytest.mark.parametrize("disconnect_error", [BrokenPipeError, ConnectionResetError, TimeoutError])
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
    monkeypatch.setattr(SERVER, "ensure_worker", lambda _engine: {"load_seconds": 0.0})
    monkeypatch.setattr(SERVER, "stop_worker", lambda: stopped.append(True))

    def disconnected(_event: dict) -> None:
        raise disconnect_error("downstream client disconnected")

    with pytest.raises(disconnect_error, match="downstream client disconnected"):
        SERVER.worker_synthesize_stream("qwen", {"text": "こんにちは"}, disconnected)

    assert stopped == [True]
