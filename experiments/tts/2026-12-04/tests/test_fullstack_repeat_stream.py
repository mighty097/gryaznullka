from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import pytest
from tools import fullstack_repeat_drill as drill

STREAM_PAGE = Path(__file__).resolve().parents[1] / "ui" / "fullstack-repeat-stream.html"


class FakeResponse:
    status = 200

    def __init__(self, events: list[dict]):
        self.lines = [json.dumps(event, ensure_ascii=False).encode() + b"\n" for event in events]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        return iter(self.lines)


def test_stream_synthesize_forwards_chunks_then_verifies_completed_wav(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    output = tmp_path / "output" / "qwen" / "prompt.wav"
    output.parent.mkdir(parents=True)
    output.write_bytes(b"RIFF-test-wav")
    monkeypatch.setattr(drill, "UI_DIR", tmp_path)
    monkeypatch.setattr(drill, "TTS_STREAM_URL", "http://127.0.0.1:8770")
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(json.loads(request.data.decode("utf-8")))
        return FakeResponse(
            [
                {
                    "type": "chunk",
                    "index": 0,
                    "audio_b64": "AQIDBA==",
                    "sample_rate": 24000,
                    "channels": 1,
                    "frames": 2,
                    "format": "pcm_s16le",
                },
                {
                    "type": "done",
                    "meta": {"wav_path": "output/qwen/prompt.wav", "generation_seconds": 1.2},
                },
            ]
        )

    monkeypatch.setattr(drill.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(drill, "transcribe", lambda audio: ("あお", {}, 0.25))
    emitted: list[dict] = []

    result = drill.stream_synthesize("あお", ["あお", "青"], emitted.append, speaker="serena")

    assert requests[0]["settings"]["speaker"] == "serena"
    assert emitted[0]["type"] == "chunk"
    assert emitted[1]["type"] == "done"
    assert emitted[1]["verification"]["passed"] is True
    assert result["verification"]["asr_seconds"] == 0.25


def test_stream_synthesize_rejects_unknown_speaker_before_network(monkeypatch) -> None:
    monkeypatch.setattr(
        drill.urllib.request,
        "urlopen",
        lambda *_args, **_kwargs: pytest.fail("must reject unknown speaker before network"),
    )
    with pytest.raises(ValueError, match="Unsupported streaming speaker"):
        drill.stream_synthesize(
            "こんにちは", ["こんにちは"], lambda _event: None, speaker="unknown"
        )


def test_stream_synthesize_rejects_audio_path_traversal(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(drill, "UI_DIR", tmp_path)
    monkeypatch.setattr(
        drill.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse(
            [{"type": "done", "meta": {"wav_path": "../../outside.wav"}}]
        ),
    )
    monkeypatch.setattr(
        drill,
        "transcribe",
        lambda _audio: pytest.fail("must reject path before reading/transcribing"),
    )

    with pytest.raises(RuntimeError, match="outside the local TTS lab"):
        drill.stream_synthesize("あお", ["あお"], lambda _event: None)


def test_stream_synthesize_propagates_upstream_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(drill, "UI_DIR", tmp_path)
    monkeypatch.setattr(
        drill.urllib.request,
        "urlopen",
        lambda request, timeout: FakeResponse([{"type": "error", "error": "synthetic failure"}]),
    )

    with pytest.raises(RuntimeError, match="synthetic failure"):
        drill.stream_synthesize("あお", ["あお"], lambda _event: None)


def test_stream_synthesize_closes_upstream_response_on_browser_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TrackingResponse(FakeResponse):
        closed = False

        def __exit__(self, *_args):
            self.closed = True
            return False

    response = TrackingResponse(
        [
            {
                "type": "chunk",
                "index": 0,
                "audio_b64": "AQIDBA==",
                "sample_rate": 24000,
                "channels": 1,
                "frames": 2,
                "format": "pcm_s16le",
            }
        ]
    )
    monkeypatch.setattr(drill, "TTS_STREAM_URL", "http://127.0.0.1:8770")
    monkeypatch.setattr(drill.urllib.request, "urlopen", lambda *_args, **_kwargs: response)
    monkeypatch.setattr(
        drill,
        "transcribe",
        lambda _audio: pytest.fail("ASR must not run after the browser disconnects"),
    )

    def disconnect(_event: dict) -> None:
        raise BrokenPipeError("browser disconnected")

    with pytest.raises(BrokenPipeError, match="browser disconnected"):
        drill.stream_synthesize("こんにちは", ["こんにちは"], disconnect)

    assert response.closed is True


@pytest.mark.parametrize(
    "disconnect_error", [BrokenPipeError, ConnectionResetError, TimeoutError, OSError]
)
def test_fullstack_handler_stops_writing_and_closes_upstream_on_socket_error(
    monkeypatch: pytest.MonkeyPatch, disconnect_error: type[OSError]
) -> None:
    class TrackingResponse(FakeResponse):
        closed = False

        def __exit__(self, *_args):
            self.closed = True
            return False

    class FailingWriter:
        writes = 0

        def write(self, _value: bytes) -> None:
            self.writes += 1
            raise disconnect_error("downstream socket failed")

        def flush(self) -> None:
            pass

    class Headers(dict):
        pass

    class TestHandler(drill.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

        def log_message(self, fmt: str, *args: object) -> None:
            logs.append(fmt % args)

    chunk = {
        "type": "chunk",
        "index": 0,
        "audio_b64": "AQIDBA==",
        "sample_rate": 24000,
        "channels": 1,
        "frames": 2,
        "format": "pcm_s16le",
    }
    response = TrackingResponse([chunk])
    monkeypatch.setattr(drill.urllib.request, "urlopen", lambda *_args, **_kwargs: response)
    writer = FailingWriter()
    logs: list[str] = []
    handler = object.__new__(TestHandler)
    handler.path = "/api/prompt/hello/stream"
    handler.headers = Headers({"Content-Length": len(b'{"speaker":"serena"}')})
    handler.rfile = BytesIO(b'{"speaker":"serena"}')
    handler.wfile = writer

    handler.do_POST()

    assert response.closed is True
    assert writer.writes == 1, (
        "handler must not retry writes or send a terminal chunk after disconnect"
    )
    assert logs == ["stream client disconnected"]


def test_fullstack_handler_reports_upstream_timeout_to_connected_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Writer:
        writes: list[bytes] = []

        def write(self, value: bytes) -> None:
            self.writes.append(value)

        def flush(self) -> None:
            pass

    class Headers(dict):
        pass

    class TestHandler(drill.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

        def log_message(self, _fmt: str, *_args: object) -> None:
            pass

    def upstream_timeout(*_args, **_kwargs):
        raise TimeoutError("upstream worker read timed out")

    monkeypatch.setattr(drill, "stream_synthesize", upstream_timeout)
    writer = Writer()
    writer.writes = []
    handler = object.__new__(TestHandler)
    handler.path = "/api/prompt/hello/stream"
    handler.headers = Headers({"Content-Length": len(b'{"speaker":"serena"}')})
    handler.rfile = BytesIO(b'{"speaker":"serena"}')
    handler.wfile = writer

    handler.do_POST()

    payload = b"".join(writer.writes)
    assert "истекло время ожидания upstream-потока".encode() in payload
    assert writer.writes[-1] == b"0\r\n\r\n"


def test_fullstack_browser_stream_cancels_and_stops_queued_audio() -> None:
    page = STREAM_PAGE.read_text(encoding="utf-8")
    assert "let streamController = null, streamReader = null" in page
    assert "let userStopped = false" in page
    assert "streamReader.cancel()" in page
    assert "source.disconnect()" in page
    assert "MAX_QUEUED_SECONDS = 30" in page
    assert "activeSources.size === 0" in page
    assert "Поток закрыт без события done" in page
    assert "PCM-чанк получен после события done" in page
    assert "Поток завершился без PCM-чанков" in page
    assert "HTTP-ответ не содержит потокового тела" in page
    queue_guard = page.index("queuedSeconds + chunkSeconds > MAX_QUEUED_SECONDS")
    base64_guard = page.index("event.audio_b64.length !== expectedBase64Length")
    decode = page.index("const binary = atob(event.audio_b64)")
    assert queue_guard < base64_guard < decode
    assert queue_guard < page.index("playbackContext.createBuffer")
    read_guard = page.index("const {value, done} = await reader.read();")
    stopped_guard = page.index("if (userStopped) return;", read_guard)
    decode_chunk = page.index("pending += decoder.decode(value, {stream:true});", read_guard)
    assert read_guard < stopped_guard < decode_chunk


def test_fullstack_stream_error_hides_private_exception_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Writer:
        writes: list[bytes] = []

        def write(self, value: bytes) -> None:
            self.writes.append(value)

        def flush(self) -> None:
            pass

    class Headers(dict):
        pass

    class TestHandler(drill.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

        def log_message(self, _fmt: str, *_args: object) -> None:
            pass

    monkeypatch.setattr(
        drill,
        "stream_synthesize",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("failed to load /Users/private-user/model/config.json")
        ),
    )
    logged: list[BaseException] = []
    monkeypatch.setattr(drill, "log_private_exception", lambda exc: logged.append(exc) or True)
    writer = Writer()
    writer.writes = []
    body = b'{"speaker":"serena"}'
    handler = object.__new__(TestHandler)
    handler.path = "/api/prompt/hello/stream"
    handler.headers = Headers({"Content-Length": str(len(body))})
    handler.rfile = BytesIO(body)
    handler.wfile = writer

    handler.do_POST()

    payload = b"".join(writer.writes)
    assert logged and isinstance(logged[0], RuntimeError)
    assert b"/Users/private-user" not in payload
    assert "локальном журнале".encode() in payload
    assert writer.writes[-1] == b"0\r\n\r\n"


def test_fullstack_access_log_failure_does_not_escape_handler(monkeypatch) -> None:
    class BrokenLog:
        def write(self, _value: str) -> None:
            raise OSError("simulated full proxy log")

        def flush(self) -> None:
            raise AssertionError("flush must not run after write failure")

    monkeypatch.setattr(drill.sys, "stdout", BrokenLog())
    handler = object.__new__(drill.Handler)
    handler.client_address = ("127.0.0.1", 12345)
    drill.Handler.log_message(handler, '"%s" %s', "GET /health HTTP/1.1", 200)


def test_fullstack_traceback_log_failure_does_not_escape(monkeypatch) -> None:
    class BrokenLog:
        def write(self, _value: str) -> None:
            raise OSError("simulated full traceback log")

        def flush(self) -> None:
            raise AssertionError("flush must not run after write failure")

    monkeypatch.setattr(drill.sys, "stderr", BrokenLog())
    assert drill.log_private_exception(RuntimeError("original upstream failure")) is False
