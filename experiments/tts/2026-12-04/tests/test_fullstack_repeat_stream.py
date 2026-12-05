from __future__ import annotations

import json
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
    assert queue_guard < page.index("const binary = atob(event.audio_b64)")
    assert queue_guard < page.index("playbackContext.createBuffer")
    read_guard = page.index("const {value, done} = await reader.read();")
    stopped_guard = page.index("if (userStopped) return;", read_guard)
    decode_chunk = page.index("pending += decoder.decode(value, {stream:true});", read_guard)
    assert read_guard < stopped_guard < decode_chunk
