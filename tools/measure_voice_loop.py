"""Measure an isolated ASR -> Ollama -> sentence gate -> Qwen-TTS voice loop.

This is a research harness, not a Japanese Sensei runtime component. The ASR
input is an already-recorded WAV, so the first timestamp is after end-of-speech
and excludes microphone capture/VAD. With ``--tts-stream-url`` the client
receives PCM chunks incrementally, then reassembles them for report artifacts;
the harness does not play them through a browser or speaker.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import platform
import re
import statistics
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIOS = ROOT / "experiments/tts/2026-12-04/scenarios/voice-loop-a0-10.json"
SENTENCE_END = re.compile(r"[。！？!?\n]")
VOICE_SYSTEM_PROMPT = (
    "Ты — голосовой учитель японского для A0. Выбери одну разрешённую строку. "
    "Верни её дословно, без JSON, кавычек, Markdown и пояснений."
)


def _run(command: list[str], *, timeout: float) -> tuple[str, float]:
    started = time.perf_counter()
    completed = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )
    return completed.stdout, time.perf_counter() - started


def _swap_used_mb() -> float | None:
    try:
        output = subprocess.run(
            ["sysctl", "vm.swapusage"], capture_output=True, text=True, timeout=2, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"used\s*=\s*([0-9.]+)M", output)
    return float(match.group(1)) if match else None


def _memory_snapshot() -> dict[str, Any]:
    snapshot: dict[str, Any] = {"swap_used_mb": _swap_used_mb()}
    try:
        output = subprocess.run(
            ["memory_pressure"], capture_output=True, text=True, timeout=3, check=True
        ).stdout
        match = re.search(r"System-wide memory free percentage:\s*(\d+)%", output)
        snapshot["memory_free_percent"] = int(match.group(1)) if match else None
    except (OSError, subprocess.SubprocessError):
        snapshot["memory_free_percent"] = None
    try:
        output = subprocess.run(
            ["ps", "-axo", "pid=,rss=,command="],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        ).stdout
        selected = []
        for line in output.splitlines():
            if any(
                token in line
                for token in (
                    "ollama serve",
                    "ollama runner",
                    "qwen_worker.py",
                    "whisper-cli",
                    "whisper-server",
                    "parakeet_asr_server.py",
                )
            ):
                parts = line.strip().split(maxsplit=2)
                if len(parts) == 3:
                    selected.append(
                        {
                            "pid": int(parts[0]),
                            "rss_mb": round(int(parts[1]) / 1024, 1),
                            "command": parts[2],
                        }
                    )
        snapshot["tracked_processes"] = selected
        snapshot["tracked_rss_mb"] = round(sum(item["rss_mb"] for item in selected), 1)
    except (OSError, ValueError, subprocess.SubprocessError):
        snapshot["tracked_processes"] = []
        snapshot["tracked_rss_mb"] = None
    return snapshot


class MemorySampler:
    def __init__(self, interval: float = 0.5) -> None:
        self.interval = interval
        self.samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)

    def _sample(self) -> None:
        while not self._stop.is_set():
            sample = {"elapsed_seconds": time.perf_counter() - self.started, **_memory_snapshot()}
            self.samples.append(sample)
            self._stop.wait(self.interval)

    def __enter__(self) -> MemorySampler:
        self.started = time.perf_counter()
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=4)
        self.samples.append(
            {"elapsed_seconds": time.perf_counter() - self.started, **_memory_snapshot()}
        )

    def summary(self) -> dict[str, Any]:
        swaps = [
            item["swap_used_mb"]
            for item in self.samples
            if isinstance(item.get("swap_used_mb"), (int, float))
        ]
        rss = [
            item["tracked_rss_mb"]
            for item in self.samples
            if isinstance(item.get("tracked_rss_mb"), (int, float))
        ]
        free = [
            item["memory_free_percent"]
            for item in self.samples
            if isinstance(item.get("memory_free_percent"), int)
        ]
        return {
            "sample_count": len(self.samples),
            "peak_tracked_rss_mb": max(rss) if rss else None,
            "swap_start_mb": swaps[0] if swaps else None,
            "swap_peak_mb": max(swaps) if swaps else None,
            "swap_end_mb": swaps[-1] if swaps else None,
            "min_memory_free_percent": min(free) if free else None,
            "samples": self.samples,
        }


def _transcribe_whisper_server(
    audio_path: Path, *, base_url: str, timeout: float
) -> tuple[str, float]:
    boundary = "----JapaneseSenseiVoiceLoopBoundary"
    body = bytearray()
    fields = {
        "language": "ja",
        "temperature": "0.0",
        "temperature_inc": "0.2",
        "response_format": "json",
    }
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        (
            f'Content-Disposition: form-data; name="file"; '
            f'filename="{audio_path.name}"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
    )
    body.extend(audio_path.read_bytes())
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/inference",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    started = time.perf_counter()
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    elapsed = time.perf_counter() - started
    transcript = payload.get("text")
    if not isinstance(transcript, str):
        raise RuntimeError("whisper-server JSON response has no string 'text' field")
    return transcript.strip(), elapsed


def transcribe(
    audio_path: Path,
    *,
    cli: Path,
    model: Path,
    threads: int,
    timeout: float,
    server_url: str | None,
) -> tuple[str, float]:
    if server_url:
        return _transcribe_whisper_server(audio_path, base_url=server_url, timeout=timeout)
    with tempfile.TemporaryDirectory(prefix="sensei-asr-") as temporary:
        prefix = Path(temporary) / "transcript"
        command = [
            str(cli),
            "-m",
            str(model),
            "-l",
            "ja",
            "-t",
            str(threads),
            "-otxt",
            "-nt",
            "-of",
            str(prefix),
            str(audio_path),
        ]
        _, elapsed = _run(command, timeout=timeout)
        transcript_path = prefix.with_suffix(".txt")
        if not transcript_path.is_file():
            raise RuntimeError("ASR completed without producing its transcript file")
        return transcript_path.read_text(encoding="utf-8").strip(), elapsed


def _ollama_first_sentence(
    *,
    base_url: str,
    model: str,
    prompt: str,
    timeout: float,
    keep_alive: str,
    expected_prefix: str | None,
) -> tuple[str, float, float, dict[str, Any]]:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": VOICE_SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "stream": True,
        "think": False,
        "options": {"temperature": 0.0, "num_ctx": 2048, "num_predict": 64},
        "keep_alive": keep_alive,
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.perf_counter()
    chunks: list[str] = []
    first_token_seconds: float | None = None
    sentence = ""
    terminal: dict[str, Any] = {}
    with urllib.request.urlopen(request, timeout=timeout) as response:
        for line in response:
            if not line.strip():
                continue
            event = json.loads(line)
            if not isinstance(event, dict):
                raise RuntimeError("Ollama stream returned a non-object event")
            if event.get("error"):
                raise RuntimeError(f"Ollama error: {event['error']}")
            message = event.get("message", {})
            if not isinstance(message, dict) or not isinstance(message.get("content", ""), str):
                raise RuntimeError("Ollama stream message/content has an invalid shape")
            chunk = message.get("content", "")
            if chunk:
                if first_token_seconds is None:
                    first_token_seconds = time.perf_counter() - started
                chunks.append(chunk)
                current = "".join(chunks).lstrip()
                if expected_prefix and current.startswith(expected_prefix):
                    sentence = expected_prefix
                    # The exact A0 content string is the speech unit; do not wait for EOS.
                    break
                match = SENTENCE_END.search(current)
                if match:
                    sentence = current[: match.end()].strip()
                    # Closing the response cancels the rest of the streamed turn.
                    break
            if event.get("done") is True:
                terminal = event
                break
    elapsed = time.perf_counter() - started
    if not sentence:
        current = "".join(chunks).strip()
        if expected_prefix and current.startswith(expected_prefix):
            sentence = expected_prefix
        else:
            sentence = current.splitlines()[0].strip() if current else ""
    if not sentence:
        raise RuntimeError("Ollama returned no sentence")
    return sentence, first_token_seconds or elapsed, elapsed, terminal


def _synthesize_qwen(
    *,
    base_url: str,
    text: str,
    speaker: str,
    timeout: float,
    temperature: float,
    max_tokens: int,
    instruct: str,
    stream_url: str | None,
    streaming_interval: float = 0.25,
) -> tuple[dict[str, Any], float, bytes, float | None]:
    payload = {
        "engine": "qwen",
        "text": text,
        "settings": {
            "language": "Japanese",
            "speaker": speaker,
            "stream": True,
            "streaming_interval": streaming_interval,
            "instruct": instruct,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "top_k": 50,
            "top_p": 0.9,
            "repetition_penalty": 1.1,
        },
    }
    started = time.perf_counter()
    first_chunk_network_seconds = None
    if stream_url:
        request = urllib.request.Request(
            f"{stream_url.rstrip('/')}/synthesize-stream",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        pcm_parts: list[bytes] = []
        meta = None
        sample_rate = None
        channels = None
        with urllib.request.urlopen(request, timeout=timeout) as response:
            for line in response:
                if not line.strip():
                    continue
                event = json.loads(line.decode("utf-8"))
                if event.get("type") == "chunk":
                    if first_chunk_network_seconds is None:
                        first_chunk_network_seconds = time.perf_counter() - started
                    if event.get("format") != "pcm_s16le":
                        raise RuntimeError("Qwen stream returned an unsupported PCM format")
                    current_rate = int(event["sample_rate"])
                    current_channels = int(event.get("channels", 1))
                    if sample_rate is not None and current_rate != sample_rate:
                        raise RuntimeError("Qwen stream changed sample rate mid-response")
                    if channels is not None and current_channels != channels:
                        raise RuntimeError("Qwen stream changed channel count mid-response")
                    sample_rate = current_rate
                    channels = current_channels
                    pcm_parts.append(base64.b64decode(event["audio_b64"], validate=True))
                elif event.get("type") == "done":
                    meta = event.get("meta")
                elif event.get("type") == "error":
                    raise RuntimeError(event.get("error", "Qwen stream failed"))
        if not isinstance(meta, dict) or sample_rate is None or channels is None or not pcm_parts:
            raise RuntimeError("Qwen stream ended without audio chunks and final metadata")
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(b"".join(pcm_parts))
        wav = wav_buffer.getvalue()
        meta["client_first_chunk_seconds"] = round(first_chunk_network_seconds or 0.0, 4)
    else:
        request = urllib.request.Request(
            f"{base_url.rstrip('/')}/synthesize",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            wav = response.read()
            raw_meta = response.headers.get("X-Voice-Meta")
        if not raw_meta:
            raise RuntimeError("TTS response did not include X-Voice-Meta")
        meta = json.loads(base64.b64decode(raw_meta).decode("utf-8"))
    elapsed = time.perf_counter() - started
    if len(wav) < 44 or wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
        raise RuntimeError("TTS endpoint returned an invalid WAV")
    return meta, elapsed, wav, first_chunk_network_seconds


def warmup_components(scenario: dict[str, Any], *, args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    transcript, asr_seconds = transcribe(
        Path(scenario["audio_path"]).resolve(),
        cli=args.asr_cli,
        model=args.asr_model,
        threads=args.asr_threads,
        timeout=args.asr_timeout,
        server_url=args.asr_url,
    )
    allowed = scenario["allowed_japanese"]
    expected_prefix = allowed[0] if len(allowed) == 1 else None
    prompt = (
        f"Реплика ученика после ASR: {transcript}\n"
        f"Допустимая японская реплика: {json.dumps(allowed, ensure_ascii=False)}"
    )
    llm_text, llm_first_token, llm_elapsed, _ = _ollama_first_sentence(
        base_url=args.ollama_url,
        model=args.ollama_model,
        prompt=prompt,
        timeout=args.llm_timeout,
        keep_alive=args.ollama_keep_alive,
        expected_prefix=expected_prefix,
    )
    tts_meta, tts_response_seconds, wav, tts_first_chunk_network_seconds = _synthesize_qwen(
        base_url=args.tts_url,
        text=allowed[0],
        speaker=args.tts_speaker,
        timeout=args.tts_timeout,
        temperature=args.tts_temperature,
        max_tokens=args.tts_max_tokens,
        instruct=args.tts_instruct,
        stream_url=args.tts_stream_url,
        streaming_interval=args.tts_streaming_interval,
    )
    return {
        "performed": True,
        "total_seconds": round(time.perf_counter() - started, 4),
        "asr_seconds": round(asr_seconds, 4),
        "asr_transcript": transcript,
        "llm_first_token_seconds": round(llm_first_token, 4),
        "llm_first_content_seconds": round(llm_elapsed, 4),
        "llm_exact_content_match": llm_text in allowed,
        "tts_model_load_seconds": tts_meta.get("model_load_seconds"),
        "tts_first_chunk_internal_seconds": tts_meta.get("first_chunk_seconds"),
        "tts_first_chunk_network_seconds": (
            round(tts_first_chunk_network_seconds, 4)
            if tts_first_chunk_network_seconds is not None
            else None
        ),
        "tts_response_complete_seconds": round(tts_response_seconds, 4),
        "tts_audio_seconds": tts_meta.get("audio_seconds"),
        "tts_peak_memory_gb": tts_meta.get("peak_memory_gb"),
        "tts_wav_bytes_discarded": len(wav),
        "tts_max_tokens": args.tts_max_tokens,
    }


def run_scenario(
    scenario: dict[str, Any], *, args: argparse.Namespace, output_dir: Path, audio_dir: Path
) -> dict[str, Any]:
    started = time.perf_counter()
    result: dict[str, Any] = {
        "id": scenario["id"],
        "input_kind": scenario.get("input_kind", "unspecified"),
        "audio_path": str(Path(scenario["audio_path"]).resolve()),
        "reference_text": scenario.get("reference_text"),
    }
    transcript, asr_seconds = transcribe(
        Path(scenario["audio_path"]).resolve(),
        cli=args.asr_cli,
        model=args.asr_model,
        threads=args.asr_threads,
        timeout=args.asr_timeout,
        server_url=args.asr_url,
    )
    result.update({"transcript": transcript, "asr_seconds": round(asr_seconds, 4)})

    allowed = scenario.get("allowed_japanese")
    if (
        not isinstance(allowed, list)
        or not allowed
        or any(not isinstance(item, str) or not item for item in allowed)
    ):
        raise ValueError(f"{scenario['id']}: allowed_japanese must be a non-empty string list")
    expected_prefix = allowed[0] if len(allowed) == 1 else None
    prompt = (
        f"Реплика ученика после ASR: {transcript}\n"
        f"Допустимая японская реплика: {json.dumps(allowed, ensure_ascii=False)}"
    )
    llm_started = time.perf_counter()
    try:
        sentence, first_token_seconds, llm_elapsed, llm_terminal = _ollama_first_sentence(
            base_url=args.ollama_url,
            model=args.ollama_model,
            prompt=prompt,
            timeout=args.llm_timeout,
            keep_alive=args.ollama_keep_alive,
            expected_prefix=expected_prefix,
        )
        result["llm_first_content_seconds"] = round(llm_elapsed, 4)
        result["llm_first_sentence_seconds"] = round(llm_elapsed, 4)
        result["llm_first_token_seconds"] = round(first_token_seconds, 4)
        result["llm_stream_elapsed_seconds"] = round(llm_elapsed, 4)
        result["llm_trigger_mode"] = (
            "exact_allowed_prefix" if expected_prefix else "sentence_boundary"
        )
        result["llm_terminal_metrics"] = llm_terminal
    except (OSError, urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as exc:
        sentence = ""
        result["llm_error"] = f"{type(exc).__name__}: {exc}"
        result["llm_attempt_seconds"] = round(time.perf_counter() - llm_started, 4)

    validation_started = time.perf_counter()
    validation_status = "exact_content_match" if sentence in allowed else "rejected"
    validation_seconds = time.perf_counter() - validation_started
    retry_seconds = 0.0
    if validation_status == "rejected" and sentence:
        retry_prompt = (
            f"Предыдущая реплика отклонена: {sentence}\n"
            f"Верни одну допустимую строку: {json.dumps(allowed, ensure_ascii=False)}"
        )
        retry_started = time.perf_counter()
        try:
            retry, retry_first_token, retry_stream_elapsed, retry_terminal = _ollama_first_sentence(
                base_url=args.ollama_url,
                model=args.ollama_model,
                prompt=retry_prompt,
                timeout=args.llm_timeout,
                keep_alive=args.ollama_keep_alive,
                expected_prefix=expected_prefix,
            )
            retry_seconds = time.perf_counter() - retry_started
            result["llm_retry_first_token_seconds"] = round(retry_first_token, 4)
            result["llm_retry_stream_elapsed_seconds"] = round(retry_stream_elapsed, 4)
            result["llm_retry_terminal_metrics"] = retry_terminal
            if retry in allowed:
                sentence = retry
                validation_status = "exact_content_match_after_sentence_retry"
        except (OSError, urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as exc:
            result["llm_retry_error"] = f"{type(exc).__name__}: {exc}"
    if validation_status == "rejected":
        sentence = allowed[0]
        validation_status = "fallback_after_rejected_sentence"
    result.update(
        {
            "japanese_sentence": sentence,
            "validator": "exact_A0_content_allowlist",
            "validation_status": validation_status,
            "validation_seconds": round(validation_seconds, 4),
            "sentence_retry_seconds": round(retry_seconds, 4),
        }
    )

    tts_meta, tts_response_seconds, wav, tts_first_chunk_network_seconds = _synthesize_qwen(
        base_url=args.tts_url,
        text=sentence,
        speaker=args.tts_speaker,
        timeout=args.tts_timeout,
        temperature=args.tts_temperature,
        max_tokens=args.tts_max_tokens,
        instruct=args.tts_instruct,
        stream_url=args.tts_stream_url,
        streaming_interval=args.tts_streaming_interval,
    )
    audio_dir.mkdir(parents=True, exist_ok=True)
    audio_path = audio_dir / f"{scenario['id']}.wav"
    if audio_path.exists():
        raise FileExistsError(f"refusing to overwrite an existing voice-loop WAV: {audio_path}")
    audio_path.write_bytes(wav)
    llm_time_used = (
        float(
            result.get(
                "llm_first_content_seconds",
                result.get("llm_attempt_seconds", 0.0),
            )
        )
        + retry_seconds
    )
    tts_model_load_seconds = float(tts_meta.get("model_load_seconds") or 0.0)
    tts_first_chunk_seconds = float(tts_meta.get("first_chunk_seconds") or tts_response_seconds)
    result.update(
        {
            "tts_engine": tts_meta.get("engine"),
            "tts_model": tts_meta.get("model"),
            "tts_streaming_requested": tts_meta.get("streaming"),
            "tts_chunks": tts_meta.get("streaming_chunks"),
            "tts_first_chunk_internal_seconds": tts_first_chunk_seconds,
            "tts_first_chunk_network_seconds": (
                round(tts_first_chunk_network_seconds, 4)
                if tts_first_chunk_network_seconds is not None
                else None
            ),
            "tts_model_load_seconds": tts_model_load_seconds,
            "tts_response_complete_seconds": round(tts_response_seconds, 4),
            "tts_audio_seconds": tts_meta.get("audio_seconds"),
            "tts_rtf": tts_meta.get("rtf"),
            "tts_peak_memory_gb": tts_meta.get("peak_memory_gb"),
            "tts_wav_bytes": len(wav),
            "tts_wav_sha256": hashlib.sha256(wav).hexdigest(),
            "tts_wav_path": audio_path.relative_to(ROOT / "experiments/tts/2026-12-04").as_posix(),
            "tts_transport_is_buffered": not bool(args.tts_stream_url),
            "end_to_first_generated_chunk_seconds": round(
                asr_seconds
                + llm_time_used
                + validation_seconds
                + tts_model_load_seconds
                + tts_first_chunk_seconds,
                4,
            ),
            "end_to_first_http_audio_response_seconds": round(
                asr_seconds + llm_time_used + validation_seconds + tts_response_seconds, 4
            ),
            "end_to_first_network_audio_chunk_seconds": (
                round(
                    asr_seconds
                    + llm_time_used
                    + validation_seconds
                    + tts_first_chunk_network_seconds,
                    4,
                )
                if tts_first_chunk_network_seconds is not None
                else None
            ),
            "scenario_wall_seconds": round(time.perf_counter() - started, 4),
        }
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{scenario['id']}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenarios", type=Path, default=DEFAULT_SCENARIOS)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "experiments/tts/2026-12-04/reports/voice-loop-results.json",
    )
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--ollama-model", required=True)
    parser.add_argument("--ollama-keep-alive", default="5m")
    parser.add_argument("--tts-url", default="http://127.0.0.1:8767")
    parser.add_argument(
        "--tts-stream-url",
        help="optional universal streaming server base URL (e.g. http://127.0.0.1:8770)",
    )
    parser.add_argument("--tts-speaker", default="ono_anna")
    parser.add_argument("--tts-temperature", type=float, default=0.7)
    parser.add_argument("--tts-max-tokens", type=int, default=64)
    parser.add_argument("--tts-streaming-interval", type=float, default=0.25)
    parser.add_argument(
        "--tts-instruct",
        default="Short, clear Japanese pronunciation. Do not add or repeat words.",
    )
    parser.add_argument(
        "--asr-cli",
        type=Path,
        default=Path("/tmp/japanese-sensei-audio-lab/whisper.cpp/build/bin/whisper-cli"),
    )
    parser.add_argument(
        "--asr-model",
        type=Path,
        default=Path("/tmp/japanese-sensei-audio-lab/kotoba-whisper-v2.0-q5_0.bin"),
    )
    parser.add_argument("--asr-threads", type=int, default=4)
    parser.add_argument(
        "--asr-url",
        help="persistent HTTP ASR server base URL (e.g. Kotoba :8769 or Parakeet :8771)",
    )
    parser.add_argument(
        "--asr-label", default="Kotoba Whisper v2.0 Q5_0", help="human-readable ASR backend label"
    )
    parser.add_argument("--asr-timeout", type=float, default=90.0)
    parser.add_argument("--llm-timeout", type=float, default=120.0)
    parser.add_argument("--tts-timeout", type=float, default=180.0)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--memory-interval", type=float, default=0.5)
    parser.add_argument("--skip-warmup", action="store_true")
    parser.add_argument(
        "--preflight",
        action="store_true",
        help="validate inputs and endpoints without loading a model",
    )
    args = parser.parse_args(argv)
    if (
        args.limit < 1
        or args.asr_threads < 1
        or args.memory_interval <= 0
        or not 32 <= args.tts_max_tokens <= 8192
        or not 0.05 <= args.tts_temperature <= 2.0
        or not 0.25 <= args.tts_streaming_interval <= 5.0
    ):
        parser.error(
            "--limit, --asr-threads and --memory-interval must be positive; "
            "--tts-max-tokens must be 32..8192, --tts-temperature 0.05..2.0, "
            "and --tts-streaming-interval 0.25..5.0"
        )
    scenarios = json.loads(args.scenarios.read_text(encoding="utf-8"))
    if not isinstance(scenarios, list) or len(scenarios) < args.limit:
        parser.error(f"scenario file must contain at least {args.limit} entries")
    selected = scenarios[: args.limit]
    seen: set[str] = set()
    for item in selected:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in seen:
            parser.error("each scenario needs a unique string id")
        seen.add(item["id"])
        audio = Path(item.get("audio_path", "")).expanduser()
        if not audio.is_file():
            parser.error(f"{item['id']}: audio file not found: {audio}")
        if not isinstance(item.get("allowed_japanese"), list) or not item["allowed_japanese"]:
            parser.error(f"{item['id']}: allowed_japanese is required")
    if not args.asr_url:
        for required in (args.asr_cli, args.asr_model):
            if not required.is_file():
                parser.error(f"required ASR asset not found: {required}")
    if args.preflight:
        model_check = subprocess.run(
            ["ollama", "show", args.ollama_model],
            capture_output=True,
            text=True,
            check=False,
        )
        if model_check.returncode:
            parser.error(f"Ollama model is not available locally: {args.ollama_model}")
        try:
            tts_health_url = args.tts_stream_url or args.tts_url
            with urllib.request.urlopen(
                tts_health_url.rstrip("/") + "/health", timeout=3
            ) as response:
                if response.status != 200:
                    parser.error(f"Voice Lab TTS API returned HTTP {response.status}")
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            parser.error(f"Voice Lab TTS API is not reachable: {exc}")
        if args.asr_url:
            try:
                with urllib.request.urlopen(args.asr_url.rstrip("/") + "/", timeout=3) as response:
                    if response.status != 200:
                        parser.error(f"ASR server returned HTTP {response.status}")
            except (OSError, urllib.error.URLError, TimeoutError) as exc:
                parser.error(f"ASR server is not reachable: {exc}")
        print(
            json.dumps(
                {"valid": True, "scenario_count": len(selected), "ids": sorted(seen)},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    started_at = datetime.now(UTC)
    asr_service_metadata = None
    if args.asr_url:
        try:
            with urllib.request.urlopen(
                args.asr_url.rstrip("/") + "/health", timeout=3
            ) as response:
                if response.status == 200:
                    asr_service_metadata = json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            asr_service_metadata = None
    run_stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    audio_dir = ROOT / "experiments/tts/2026-12-04/audio/voice-loop-qwen" / run_stamp
    scenario_output_dir = args.output.parent / "voice-loop-scenarios" / run_stamp
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    warmup: dict[str, Any] | None = None
    with MemorySampler(args.memory_interval) as memory:
        if not args.skip_warmup:
            print("Warming ASR, Ollama prompt prefix and Qwen TTS…", flush=True)
            warmup = warmup_components(selected[0], args=args)
            print(
                "  warmup complete: "
                f"ASR {warmup['asr_seconds']:.2f}s | "
                f"LLM content {warmup['llm_first_content_seconds']:.2f}s | "
                f"TTS first chunk {warmup['tts_first_chunk_internal_seconds']}s",
                flush=True,
            )
        for index, scenario in enumerate(selected, 1):
            print(f"[{index}/{len(selected)}] {scenario['id']}", flush=True)
            try:
                row = run_scenario(
                    scenario,
                    args=args,
                    output_dir=scenario_output_dir,
                    audio_dir=audio_dir,
                )
                results.append(row)
                print(
                    f"  ASR {row['asr_seconds']:.2f}s | LLM first sentence "
                    f"{row.get('llm_first_content_seconds', 0):.2f}s | "
                    f"TTS first chunk internal {row.get('tts_first_chunk_internal_seconds')}s | "
                    "estimated generated-audio start "
                    f"{row['end_to_first_generated_chunk_seconds']:.2f}s",
                    flush=True,
                )
            except Exception as exc:
                errors.append({"id": scenario["id"], "error": f"{type(exc).__name__}: {exc}"})
                print(f"  ERROR: {errors[-1]['error']}", flush=True)
    generated_latency = [float(item["end_to_first_generated_chunk_seconds"]) for item in results]
    network_latency = [
        float(item["end_to_first_network_audio_chunk_seconds"])
        for item in results
        if isinstance(item.get("end_to_first_network_audio_chunk_seconds"), (int, float))
    ]
    latency = network_latency if args.tts_stream_url else generated_latency
    report = {
        "schema_version": 1,
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "host": {"platform": platform.platform(), "python": platform.python_version()},
        "configuration": {
            "ollama_model": args.ollama_model,
            "ollama_keep_alive": args.ollama_keep_alive,
            "tts_endpoint": args.tts_url,
            "tts_stream_endpoint": args.tts_stream_url,
            "tts_speaker": args.tts_speaker,
            "tts_temperature": args.tts_temperature,
            "tts_max_tokens": args.tts_max_tokens,
            "tts_streaming_interval": args.tts_streaming_interval,
            "tts_instruct": args.tts_instruct,
            "llm_num_ctx": 2048,
            "llm_num_predict": 64,
            "llm_system_prompt_prefix_constant": True,
            "asr_cli": str(args.asr_cli),
            "asr_model": str(args.asr_model),
            "asr_url": args.asr_url,
            "asr_backend": args.asr_label if args.asr_url else "per_file_whisper_cli",
            "asr_model_name": args.asr_label,
            "asr_service_metadata": asr_service_metadata,
            "scenario_count_requested": len(selected),
            "audio_output_dir": audio_dir.relative_to(
                ROOT / "experiments/tts/2026-12-04"
            ).as_posix(),
            "scenario_output_dir": str(scenario_output_dir),
        },
        "methodology": {
            "start_event": "audio file already complete; microphone capture and VAD excluded",
            "first_audio_metric": (
                "network first-chunk arrival when --tts-stream-url is set; otherwise an "
                "estimate from ASR, LLM content gate and worker-internal first chunk"
            ),
            "playback_metric": (
                "not measured; this harness receives PCM chunks and reassembles a WAV, "
                "but does not schedule browser audio or measure physical audible onset"
            ),
            "validator": (
                "exact match against A0 content allowlist; this is a closed-content gate, "
                "not a general Japanese grammar validator"
            ),
            "input_kind": (
                "scenario metadata records synthetic TTS or user-recorded audio; "
                "synthetic audio is not a substitute for novice recordings"
            ),
            "warmup": (
                "unless --skip-warmup is supplied, the first scenario is run once before "
                "measurement to warm ASR, the constant LLM system prefix and Qwen TTS; "
                "warmup latency is reported separately"
            ),
        },
        "warmup": warmup,
        "summary": {
            "completed": len(results),
            "failed": len(errors),
            "target_metric": (
                "end_to_first_network_audio_chunk_seconds"
                if args.tts_stream_url
                else "end_to_first_generated_chunk_seconds"
            ),
            "median_end_to_first_generated_chunk_seconds": round(
                statistics.median(generated_latency), 4
            )
            if generated_latency
            else None,
            "p95_end_to_first_generated_chunk_seconds": round(
                _percentile(generated_latency, 0.95), 4
            )
            if generated_latency
            else None,
            "median_end_to_first_network_audio_chunk_seconds": round(
                statistics.median(network_latency), 4
            )
            if network_latency
            else None,
            "p95_end_to_first_network_audio_chunk_seconds": round(
                _percentile(network_latency, 0.95), 4
            )
            if network_latency
            else None,
            "median_end_to_first_audio_chunk_seconds": round(statistics.median(latency), 4)
            if latency
            else None,
            "p95_end_to_first_audio_chunk_seconds": round(_percentile(latency, 0.95), 4)
            if latency
            else None,
            "target_median_le_3s": bool(latency) and statistics.median(latency) <= 3.0,
            "target_p95_le_5s": bool(latency)
            and (_percentile(latency, 0.95) or float("inf")) <= 5.0,
        },
        "memory": memory.summary(),
        "errors": errors,
        "scenarios": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"Report: {args.output}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
