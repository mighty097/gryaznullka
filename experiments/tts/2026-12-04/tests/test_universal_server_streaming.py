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
