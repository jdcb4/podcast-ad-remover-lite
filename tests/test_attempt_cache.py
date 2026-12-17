import json
from pathlib import Path

import pytest

from app.core.artifacts import source_fingerprint
from app.core.attempt_cache import read_transcript, restore_source


@pytest.mark.parametrize("corrupt", [True, False])
def test_retry_only_exposes_verified_media(tmp_path: Path, corrupt: bool) -> None:
    previous = tmp_path / "previous"
    current = tmp_path / "current"
    previous.mkdir()
    current.mkdir()
    audio = previous / "original.mp3"
    audio.write_bytes(b"original")
    manifest = {"source_file": audio.name, "sha256": source_fingerprint(str(audio))}
    (previous / "cache.json").write_text(json.dumps(manifest))
    (previous / "transcript.json").write_text("{'segments': []}")
    if corrupt:
        audio.write_bytes(b"changed")
    restored = restore_source(previous, current)
    if corrupt:
        assert restored is None
        assert not list(current.iterdir())
    else:
        assert restored is not None
        assert restored == current / audio.name
        assert restored.read_bytes() == b"original"
        assert read_transcript(current / "transcript.json") == {"segments": []}
