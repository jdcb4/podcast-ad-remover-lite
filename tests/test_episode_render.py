from pathlib import Path
from unittest.mock import Mock

import pytest

from app.core.episode_render import AudioProcessor, EpisodeRenderer


def test_failed_intro_keeps_clean_audio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    renderer = EpisodeRenderer(Mock(), Mock(), tmp_path, 1)
    output = Path(renderer.output)
    output.write_bytes(b"clean")

    def fail(target: str, _sources: list[str], *, ffmpeg_threads: int) -> None:
        assert ffmpeg_threads == 1
        Path(target).write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(AudioProcessor, "concat_files", fail)
    with pytest.raises(OSError, match="disk full"):
        renderer.prepend(["intro.mp3"])
    assert output.read_bytes() == b"clean"
    assert not (tmp_path / "with-intros.mp3").exists()
