import subprocess

import pytest

from app.core.audio import AudioProcessor


def test_audio_thread_args_only_apply_positive_values(monkeypatch: pytest.MonkeyPatch) -> None:
    commands: list[list[str]] = []

    def record(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(subprocess, "run", record)
    for threads in (0, None, 3, 100):
        AudioProcessor.prepare_for_transcription("input.mp3", "output.wav", threads)

    automatic, unset, explicit, capped = commands
    assert "-threads" not in automatic
    assert "-threads" not in unset
    for command, expected in [(explicit, "3"), (capped, "64")]:
        assert command.count("-threads") == 1
        assert command[command.index("-threads") + 1] == expected
