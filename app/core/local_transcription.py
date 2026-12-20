"""Narrow interface for legacy installations with optional local transcription."""

from collections.abc import Iterator
from importlib import import_module
from typing import Protocol, runtime_checkable


class Segment(Protocol):
    id: int
    start: float
    end: float
    text: str
    seek: int
    tokens: list[int]
    temperature: float
    avg_logprob: float
    compression_ratio: float
    no_speech_prob: float


class TranscriptionInfo:
    language: str
    language_probability: float


@runtime_checkable
class WhisperModel(Protocol):
    def transcribe(
        self, audio: str, *, beam_size: int
    ) -> tuple[Iterator[Segment], TranscriptionInfo]: ...


def load_whisper(
    model: str, *, device: str, compute_type: str, download_root: str, cpu_threads: int
) -> WhisperModel:
    loaded = import_module("faster_whisper").WhisperModel(
        model,
        device=device,
        compute_type=compute_type,
        download_root=download_root,
        cpu_threads=cpu_threads,
    )
    if not isinstance(loaded, WhisperModel):
        raise RuntimeError("Unsupported local transcription backend")
    return loaded
