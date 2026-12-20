import subprocess
from typing import Never

import pytest

from app.core.audio import AudioProcessor
from app.core.audio_edits import calculate_keep_segments


def test_calculate_keep_segments_sorts_clamps_and_merges_remove_segments() -> None:
    keep_segments = calculate_keep_segments(
        100.0,
        [
            {"start": 20, "end": 30},
            {"start": 10, "end": 15},
            {"start": 14, "end": 25},
            {"start": 90, "end": 120},
            {"start": -5, "end": 2},
            {"start": 50, "end": 50},
            {"start": "bad", "end": 70},
            {"end": 80},
        ],
    )

    assert keep_segments == [(2.0, 10.0), (30.0, 90.0)]


def test_calculate_keep_segments_keeps_whole_file_when_nothing_valid_is_removed() -> None:
    assert calculate_keep_segments(42.0, []) == [(0.0, 42.0)]
    assert calculate_keep_segments(42.0, [{"start": 5, "end": 5}]) == [(0.0, 42.0)]


def test_remove_segments_uses_calculated_keep_segments_in_filter(
    local_audio_backend: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], int]] = []

    def fake_run(
        cmd: list[str], *, timeout: int, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, timeout))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def duration(path: str) -> float:
        return 100.0

    monkeypatch.setattr(AudioProcessor, "get_duration", staticmethod(duration))
    monkeypatch.setattr("app.core.audio.subprocess.run", fake_run)

    AudioProcessor.remove_segments(
        "input.mp3",
        "output.mp3",
        [
            {"start": 20, "end": 30},
            {"start": 10, "end": 15},
            {"start": 14, "end": 25},
            {"start": 90, "end": 120},
        ],
        ffmpeg_threads=2,
    )

    [(command, timeout)] = calls
    filter_index = command.index("-filter_complex") + 1
    filter_complex = command[filter_index]

    assert "atrim=start=0.0:end=10.0" in filter_complex
    assert "atrim=start=30.0:end=90.0" in filter_complex
    assert "concat=n=2:v=0:a=1" in filter_complex
    assert "-threads" in command
    assert "2" in command
    assert timeout == 7200


def test_ffmpeg_timeout_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(cmd: list[str], *, timeout: int, **kwargs: object) -> Never:
        raise subprocess.TimeoutExpired(cmd, timeout, stderr="still running")

    monkeypatch.setattr("app.core.audio.subprocess.run", fake_run)

    with pytest.raises(TimeoutError, match="FFmpeg audio preparation timed out") as failure:
        AudioProcessor.prepare_for_transcription("input.mp3", "output.wav")
    assert isinstance(failure.value.__cause__, subprocess.TimeoutExpired)
