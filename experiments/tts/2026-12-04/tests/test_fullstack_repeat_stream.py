from __future__ import annotations

import http.client
import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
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


def test_stream_synthesize_observes_disconnect_while_waiting_for_upstream_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    downstream, downstream_peer = socket.socketpair()
    entered = threading.Event()
    release = threading.Event()
    upstream_closed = threading.Event()

    class DelayedHeadersHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            entered.set()
            release.wait(2)
            self.connection.settimeout(1)
            if self.connection.recv(1) == b"":
                upstream_closed.set()

        def log_message(self, _fmt: str, *_args: object) -> None:
            pass

    upstream_server = HTTPServer(("127.0.0.1", 0), DelayedHeadersHandler)
    upstream_thread = threading.Thread(target=upstream_server.serve_forever, daemon=True)
    upstream_thread.start()
    monkeypatch.setattr(drill, "TTS_STREAM_URL", f"http://127.0.0.1:{upstream_server.server_port}")
    monkeypatch.setattr(drill, "transcribe", lambda _audio: pytest.fail("ASR after disconnect"))
    failures: list[BaseException] = []

    def run_stream() -> None:
        try:
            drill.stream_synthesize(
                "こんにちは", ["こんにちは"], lambda _event: None, downstream_socket=downstream
            )
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=run_stream, daemon=True)
    thread.start()
    try:
        assert entered.wait(1)
        downstream_peer.close()
        thread.join(1)
        assert not thread.is_alive(), "header wait did not observe downstream EOF"
        assert failures and isinstance(failures[0], drill.DownstreamClientDisconnected)
        release.set()
        assert upstream_closed.wait(1), "proxy did not close upstream while cancelling header wait"
    finally:
        release.set()
        thread.join(2)
        upstream_server.shutdown()
        upstream_server.server_close()
        upstream_thread.join(2)
        downstream.close()
        downstream_peer.close()
        assert not thread.is_alive(), "stream thread did not exit after header-wait cancellation"


@pytest.mark.parametrize("transfer_mode", ["close-delimited", "chunked"])
def test_upstream_header_wait_reader_preserves_body_framing(
    transfer_mode: str,
) -> None:
    expected = b'{"type":"done","meta":{}}\n'

    class FramedHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            if transfer_mode == "chunked":
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            if transfer_mode == "chunked":
                self.wfile.write(f"{len(expected):X}\r\n".encode() + expected + b"\r\n0\r\n\r\n")
            else:
                self.wfile.write(expected)
            self.wfile.flush()

        def log_message(self, _fmt: str, *_args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), FramedHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    downstream, downstream_peer = socket.socketpair()
    request = drill.urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/stream",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with drill.open_upstream_stream_response(request, downstream, timeout=1) as response:
            assert response.status == 200
            assert list(drill.iter_upstream_stream_lines(response, downstream)) == [expected]
    finally:
        downstream.close()
        downstream_peer.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_upstream_header_wait_obeys_inactivity_deadline_and_closes_socket() -> None:
    entered = threading.Event()
    release = threading.Event()
    upstream_closed = threading.Event()

    class SilentHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            entered.set()
            release.wait(2)
            self.connection.settimeout(1)
            if self.connection.recv(1) == b"":
                upstream_closed.set()

        def log_message(self, _fmt: str, *_args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), SilentHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    downstream, downstream_peer = socket.socketpair()
    request = drill.urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}/stream",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with pytest.raises(TimeoutError, match="response header wait timed out"):
            with drill.open_upstream_stream_response(request, downstream, timeout=0.02):
                pytest.fail("silent upstream unexpectedly returned headers")
        assert entered.is_set()
        release.set()
        assert upstream_closed.wait(1), "timed-out header wait did not close upstream"
    finally:
        release.set()
        downstream.close()
        downstream_peer.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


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


def test_upstream_reader_detects_browser_eof_during_silent_upstream_wait() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    failures: list[BaseException] = []

    def wait_for_event() -> None:
        try:
            next(drill.iter_upstream_stream_lines(Response(), downstream))
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=wait_for_event, daemon=True)
    thread.start()
    downstream_peer.shutdown(socket.SHUT_WR)
    thread.join(timeout=2)
    try:
        assert not thread.is_alive(), "downstream EOF did not wake the upstream wait"
        assert len(failures) == 1
        assert isinstance(failures[0], drill.DownstreamClientDisconnected)
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_reassembles_partial_ndjson_lines() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    try:
        upstream_peer.sendall(b'{"type":"do')
        upstream_peer.sendall(b'ne","meta":{}}\n')
        upstream_peer.shutdown(socket.SHUT_WR)
        lines = list(drill.iter_upstream_stream_lines(Response(), downstream))
        assert lines == [b'{"type":"done","meta":{}}\n']
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


@pytest.mark.parametrize("terminator", [b"", b"\n"])
def test_upstream_reader_rejects_oversized_ndjson_record_promptly(terminator: bytes) -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()
    upstream.settimeout(0.05)
    payload = b"x" * (drill.MAX_UPSTREAM_NDJSON_LINE_BYTES + 64) + terminator
    sent = threading.Event()
    failures: list[BaseException] = []

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    def send_oversized_record() -> None:
        try:
            upstream_peer.sendall(payload)
            sent.set()
        except OSError as exc:
            failures.append(exc)

    sender = threading.Thread(target=send_oversized_record, daemon=True)
    sender.start()
    try:
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="NDJSON event exceeds the 1 MiB framing limit"):
            next(drill.iter_upstream_stream_lines(Response(), downstream))
        assert time.monotonic() - started < 0.5
        sender.join(timeout=1)
        assert not sender.is_alive()
        assert sent.is_set()
        assert failures == []
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_oversized_upstream_record_closes_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream_closed = threading.Event()
    payload = b"x" * (drill.MAX_UPSTREAM_NDJSON_LINE_BYTES + 64)

    class OversizedStreamHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            self.connection.settimeout(1)
            if self.connection.recv(1) == b"":
                upstream_closed.set()

        def log_message(self, _fmt: str, *_args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), OversizedStreamHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    downstream, downstream_peer = socket.socketpair()
    monkeypatch.setattr(drill, "TTS_STREAM_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(
        drill, "transcribe", lambda _audio: pytest.fail("ASR must not run for invalid framing")
    )
    try:
        with pytest.raises(RuntimeError, match="NDJSON event exceeds the 1 MiB framing limit"):
            drill.stream_synthesize(
                "こんにちは", ["こんにちは"], lambda _event: None, downstream_socket=downstream
            )
        assert upstream_closed.wait(1), "proxy did not close upstream after framing rejection"
    finally:
        downstream.close()
        downstream_peer.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


def test_upstream_reader_consumes_http_body_already_buffered_with_headers() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()
    upstream.settimeout(0.02)
    try:
        upstream_peer.sendall(
            b"HTTP/1.1 200 OK\r\n"
            b"Content-Type: application/x-ndjson\r\n"
            b"Connection: close\r\n\r\n"
            b'{"type":"chunk","data":"buffered"}\n'
        )
        response = http.client.HTTPResponse(upstream, method="POST")
        response.begin()
        assert not select.select([upstream], [], [], 0)[0]
        assert response.fp.peek(1).startswith(b'{"type":"chunk"')

        assert next(drill.iter_upstream_stream_lines(response, downstream)) == (
            b'{"type":"chunk","data":"buffered"}\n'
        )
        assert upstream.gettimeout() == 0.02
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_nonblocking_peek_preserves_idle_timeout() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()
    upstream.settimeout(0.02)
    try:
        upstream_peer.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nConnection: close\r\n\r\n"
        )
        response = http.client.HTTPResponse(upstream, method="POST")
        response.begin()
        started = time.monotonic()
        with pytest.raises(TimeoutError, match="upstream stream read timed out"):
            next(drill.iter_upstream_stream_lines(response, downstream))
        assert time.monotonic() - started < 0.2
        assert upstream.gettimeout() == 0.02
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_still_observes_disconnect_when_body_is_not_buffered() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()
    upstream.settimeout(0.5)
    try:
        upstream_peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\n\r\n")
        response = http.client.HTTPResponse(upstream, method="POST")
        response.begin()
        downstream_peer.shutdown(socket.SHUT_WR)
        with pytest.raises(drill.DownstreamClientDisconnected):
            next(drill.iter_upstream_stream_lines(response, downstream))
        assert upstream.gettimeout() == 0.5
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_does_not_misclassify_downstream_data_as_eof() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    try:
        downstream_peer.sendall(b"pipelined bytes")
        upstream_peer.sendall(b'{"type":"done","meta":{}}\n')
        upstream_peer.shutdown(socket.SHUT_WR)
        assert list(drill.iter_upstream_stream_lines(Response(), downstream)) == [
            b'{"type":"done","meta":{}}\n'
        ]
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_detects_eof_after_pipelined_bytes() -> None:
    upstream, upstream_peer = socket.socketpair()
    upstream.settimeout(0.05)
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    try:
        downstream_peer.sendall(b"pipelined request")
        downstream_peer.shutdown(socket.SHUT_WR)
        with pytest.raises(drill.DownstreamClientDisconnected):
            next(drill.iter_upstream_stream_lines(Response(), downstream))
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_preserves_socket_inactivity_timeout() -> None:
    upstream, upstream_peer = socket.socketpair()
    upstream.settimeout(0.02)
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    try:
        with pytest.raises(TimeoutError, match="upstream stream read timed out"):
            next(drill.iter_upstream_stream_lines(Response(), downstream))
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_timeout_is_reset_by_partial_body_progress() -> None:
    upstream, upstream_peer = socket.socketpair()
    upstream.settimeout(0.03)
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    def send_fragments() -> None:
        for fragment in (b'{"type":', b'"done",', b'"meta":{}'):
            upstream_peer.sendall(fragment)
            time.sleep(0.01)

    sender = threading.Thread(target=send_fragments, daemon=True)
    sender.start()
    try:
        with pytest.raises(TimeoutError, match="upstream stream read timed out"):
            next(drill.iter_upstream_stream_lines(Response(), downstream))
        sender.join(timeout=1)
        assert not sender.is_alive()
    finally:
        upstream.close()
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_descriptor_failure_is_not_misclassified_as_browser_disconnect() -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class Response:
        fp = FilePointer()

        @staticmethod
        def read1(_size: int) -> bytes:
            return b""

    upstream.close()
    try:
        with pytest.raises(OSError, match="upstream socket descriptor"):
            next(drill.iter_upstream_stream_lines(Response(), downstream))
    finally:
        upstream_peer.close()
        downstream.close()
        downstream_peer.close()


def test_upstream_reader_handles_fragmented_close_delimited_http_body() -> None:
    class FragmentedHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b'{"type":"do')
            self.wfile.flush()
            time.sleep(0.03)
            self.wfile.write(b'ne","meta":{}}\n')
            self.wfile.flush()

    httpd = HTTPServer(("127.0.0.1", 0), FragmentedHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    downstream, downstream_peer = socket.socketpair()
    request = drill.urllib.request.Request(
        f"http://127.0.0.1:{httpd.server_port}/stream",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with drill.urllib.request.urlopen(request, timeout=2) as response:
            assert response.will_close is True
            lines = list(drill.iter_upstream_stream_lines(response, downstream))
        assert lines == [b'{"type":"done","meta":{}}\n']
    finally:
        downstream.close()
        downstream_peer.close()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)


def test_stream_synthesize_closes_upstream_when_browser_disconnects_during_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream, upstream_peer = socket.socketpair()
    downstream, downstream_peer = socket.socketpair()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class TrackingResponse:
        status = 200
        fp = FilePointer()
        closed = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.closed = True
            upstream.close()
            return False

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    response = TrackingResponse()
    monkeypatch.setattr(drill, "open_upstream_stream_response", lambda *_args, **_kwargs: response)
    monkeypatch.setattr(
        drill, "transcribe", lambda _audio: pytest.fail("ASR must not run after disconnect")
    )
    failures: list[BaseException] = []

    def synthesize() -> None:
        try:
            drill.stream_synthesize(
                "こんにちは",
                ["こんにちは"],
                lambda _event: None,
                downstream_socket=downstream,
            )
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=synthesize, daemon=True)
    thread.start()
    downstream_peer.close()
    thread.join(timeout=2)
    try:
        assert not thread.is_alive(), "stream did not cancel after downstream EOF"
        assert len(failures) == 1
        assert isinstance(failures[0], drill.DownstreamClientDisconnected)
        assert response.closed is True
    finally:
        if not upstream.fileno() == -1:
            upstream.close()
        upstream_peer.close()
        downstream.close()


def test_proxy_stream_route_cancels_upstream_and_serves_next_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream, upstream_peer = socket.socketpair()
    closed = threading.Event()

    class Raw:
        _sock = upstream

    class FilePointer:
        raw = Raw()

    class TrackingResponse:
        status = 200
        fp = FilePointer()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            upstream.close()
            closed.set()
            return False

        @staticmethod
        def read1(_size: int) -> bytes:
            return upstream.recv(65536)

    response = TrackingResponse()
    monkeypatch.setattr(drill, "open_upstream_stream_response", lambda *_args, **_kwargs: response)
    httpd = HTTPServer(("127.0.0.1", 0), drill.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    client = socket.create_connection(httpd.server_address, timeout=2)
    body = b'{"speaker":"serena"}'
    client.sendall(
        b"POST /api/prompt/hello/stream HTTP/1.1\r\nHost: localhost\r\n"
        b"Content-Type: application/json\r\nConnection: close\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\n\r\n"
        + body
    )
    headers = bytearray()
    try:
        while b"\r\n\r\n" not in headers:
            part = client.recv(4096)
            if not part:
                break
            headers.extend(part)
        assert b"200 OK" in headers
        client.shutdown(socket.SHUT_WR)
        assert closed.wait(2), "proxy did not close upstream after browser EOF"
        client.settimeout(2)
        trailing = bytearray()
        while True:
            part = client.recv(4096)
            if not part:
                break
            trailing.extend(part)
        assert b"0\r\n\r\n" not in trailing
        with drill.urllib.request.urlopen(
            f"http://127.0.0.1:{httpd.server_port}/api/drills", timeout=2
        ) as next_response:
            assert next_response.status == 200
    finally:
        client.close()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2)
        upstream_peer.close()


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


def test_fullstack_nonstream_prompt_error_hides_private_exception_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Writer:
        writes: list[bytes] = []

        def write(self, value: bytes) -> None:
            self.writes.append(value)

    class Headers(dict):
        pass

    class TestHandler(drill.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

    private_path = "/Users/private-user/Library/Application Support/tts/model.bin"
    monkeypatch.setattr(
        drill,
        "synthesize",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError(f"failed to load {private_path}")
        ),
    )
    logged: list[BaseException] = []
    monkeypatch.setattr(drill, "log_private_exception", lambda exc: logged.append(exc) or True)
    writer = Writer()
    writer.writes = []
    handler = object.__new__(TestHandler)
    handler.path = "/api/prompt/hello"
    handler.headers = Headers({"Content-Length": "0"})
    handler.rfile = BytesIO(b"")
    handler.wfile = writer

    handler.do_POST()

    payload = b"".join(writer.writes)
    assert private_path.encode() not in payload
    assert logged and isinstance(logged[0], RuntimeError)
    assert "локальном журнале".encode() in payload


def test_fullstack_validation_error_hides_private_exception_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Writer:
        writes: list[bytes] = []

        def write(self, value: bytes) -> None:
            self.writes.append(value)

    class Headers(dict):
        def get_content_type(self) -> str:
            return "audio/wav"

    class TestHandler(drill.Handler):
        def send_response(self, _status: int) -> None:
            pass

        def send_header(self, _name: str, _value: str) -> None:
            pass

        def end_headers(self) -> None:
            pass

    private_path = "/Users/private-user/Library/Application Support/whisper/model.bin"
    monkeypatch.setattr(
        drill,
        "validate_wav",
        lambda _payload: (_ for _ in ()).throw(RuntimeError(f"failed to read {private_path}")),
    )
    logged: list[BaseException] = []
    monkeypatch.setattr(drill, "log_private_exception", lambda exc: logged.append(exc) or True)
    writer = Writer()
    writer.writes = []
    handler = object.__new__(TestHandler)
    handler.path = "/api/validate/hello"
    handler.headers = Headers({"Content-Length": "4"})
    handler.rfile = BytesIO(b"RIFF")
    handler.wfile = writer

    handler.do_POST()

    payload = b"".join(writer.writes)
    assert private_path.encode() not in payload
    assert logged and isinstance(logged[0], RuntimeError)
    assert "локальном журнале".encode() in payload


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
