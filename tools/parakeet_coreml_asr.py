"""Minimal greedy CTC inference for the FluidInference Japanese Parakeet CoreML package."""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

import coremltools as ct
import numpy as np
import soundfile as sf
import torch
import torch.nn.functional as functional
from scipy.signal import resample_poly


class ParakeetJapaneseCTC:
    """Loads the three CoreML components once and transcribes <=15-second WAVs."""

    sample_rate = 16_000
    max_samples = 240_000
    blank_id = 3_072

    def __init__(self, model_dir: Path, *, compute_units: str = "all") -> None:
        self.model_dir = model_dir.expanduser().resolve()
        metadata_path = self.model_dir / "metadata.json"
        vocab_path = self.model_dir / "vocab.json"
        for required in (
            metadata_path,
            vocab_path,
            self.model_dir / "Preprocessor.mlpackage/Manifest.json",
            self.model_dir / "Encoder.mlpackage/Manifest.json",
            self.model_dir / "CtcDecoder.mlpackage/Manifest.json",
        ):
            if not required.is_file():
                raise FileNotFoundError(f"Parakeet model asset is missing: {required}")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if (
            metadata.get("sample_rate") != self.sample_rate
            or metadata.get("max_samples") != self.max_samples
        ):
            raise ValueError(
                "Unsupported Parakeet model metadata; expected 16 kHz / 240000 samples"
            )
        self.blank_id = int(metadata.get("blank_id", self.blank_id))
        self.vocab = json.loads(vocab_path.read_text(encoding="utf-8"))
        if not isinstance(self.vocab, list) or len(self.vocab) != self.blank_id:
            raise ValueError("Unexpected Parakeet vocabulary shape")
        units = {
            "all": ct.ComputeUnit.ALL,
            "cpu_and_ane": ct.ComputeUnit.CPU_AND_NE,
            "cpu_only": ct.ComputeUnit.CPU_ONLY,
        }[compute_units]
        started = time.perf_counter()
        self.preprocessor = ct.models.MLModel(
            str(self.model_dir / "Preprocessor.mlpackage"), compute_units=units
        )
        self.encoder = ct.models.MLModel(
            str(self.model_dir / "Encoder.mlpackage"), compute_units=units
        )
        self.decoder = ct.models.MLModel(
            str(self.model_dir / "CtcDecoder.mlpackage"), compute_units=units
        )
        # Inspect the actual CoreML package specs: the published README and
        # metadata disagree about two input names (notably CtcDecoder).
        self.preprocessor_inputs = {
            item.name for item in self.preprocessor.get_spec().description.input
        }
        self.encoder_inputs = {item.name for item in self.encoder.get_spec().description.input}
        self.decoder_input_name = self.decoder.get_spec().description.input[0].name
        if self.preprocessor_inputs != {"audio_signal", "audio_length"}:
            raise ValueError(f"Unexpected Parakeet preprocessor inputs: {self.preprocessor_inputs}")
        if self.encoder_inputs != {"mel_features", "mel_length"}:
            raise ValueError(f"Unexpected Parakeet encoder inputs: {self.encoder_inputs}")
        if self.decoder_input_name not in {"encoder", "encoder_output"}:
            raise ValueError(f"Unexpected Parakeet decoder input: {self.decoder_input_name}")
        self.load_seconds = time.perf_counter() - started

    def _load_audio(self, audio_path: Path) -> tuple[np.ndarray, float]:
        audio, source_rate = sf.read(audio_path, dtype="float32", always_2d=False)
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        if audio.ndim != 1 or audio.size == 0:
            raise ValueError(f"Audio must be a non-empty mono/stereo WAV: {audio_path}")
        if source_rate != self.sample_rate:
            divisor = math.gcd(int(source_rate), self.sample_rate)
            audio = resample_poly(
                audio,
                self.sample_rate // divisor,
                int(source_rate) // divisor,
            ).astype(np.float32, copy=False)
        duration = len(audio) / self.sample_rate
        if len(audio) > self.max_samples:
            raise ValueError(
                f"Audio is {duration:.2f}s; Parakeet fixed window is 15.0s. "
                "Split it explicitly rather than silently truncating."
            )
        return audio, duration

    def transcribe(self, audio_path: Path) -> dict[str, Any]:
        audio, duration = self._load_audio(audio_path)
        valid_length = len(audio)
        fixed_audio = np.zeros((1, self.max_samples), dtype=np.float32)
        fixed_audio[0, :valid_length] = audio
        started = time.perf_counter()
        preprocessed = self.preprocessor.predict(
            {
                "audio_signal": fixed_audio,
                "audio_length": np.asarray([valid_length], dtype=np.int32),
            }
        )
        encoded = self.encoder.predict(
            {
                "mel_features": preprocessed["mel_features"],
                "mel_length": preprocessed["mel_length"],
            }
        )
        encoded_name = next(name for name in encoded if name in {"encoder", "encoder_output"})
        decoded = self.decoder.predict({self.decoder_input_name: encoded[encoded_name]})
        raw_logits = np.asarray(decoded["ctc_logits"])
        # The model card explicitly warns that CoreML emits raw logits, not log-probs.
        log_probabilities = functional.log_softmax(torch.from_numpy(raw_logits), dim=-1)
        token_ids = np.argmax(log_probabilities.cpu().numpy(), axis=-1)[0]
        pieces: list[str] = []
        previous: int | None = None
        for token_id in token_ids:
            token = int(token_id)
            if token != self.blank_id and token != previous:
                if 0 <= token < len(self.vocab):
                    pieces.append(self.vocab[token])
            previous = token
        text = "".join(pieces).replace("▁", " ").strip()
        inference_seconds = time.perf_counter() - started
        return {
            "text": text,
            "audio_seconds": round(duration, 4),
            "inference_seconds": round(inference_seconds, 4),
            "rtf_wall": round(inference_seconds / duration, 4) if duration else None,
            "sample_rate": self.sample_rate,
            "source_audio": str(audio_path),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", type=Path)
    parser.add_argument(
        "--model-dir",
        type=Path,
        default=Path("/tmp/japanese-sensei-audio-lab/parakeet-0.6b-ja-coreml"),
    )
    parser.add_argument(
        "--compute-units", choices=("all", "cpu_and_ane", "cpu_only"), default="all"
    )
    args = parser.parse_args()
    model = ParakeetJapaneseCTC(args.model_dir, compute_units=args.compute_units)
    result = model.transcribe(args.audio)
    result.update(
        {
            "model": "FluidInference/parakeet-0.6b-ja-coreml",
            "model_load_seconds": round(model.load_seconds, 4),
            "compute_units": args.compute_units,
        }
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
