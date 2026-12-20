from pathlib import Path

import pytest

from Documentation.cloud_audio_lab import copy_ranges

FRAME = b"\xff\xfb\x90\x00" + bytes(413)


@pytest.mark.parametrize("data", [b"", FRAME])
def test_empty_fixture_or_selection_is_rejected(tmp_path: Path, data: bytes) -> None:
    source = tmp_path / "input.mp3"
    source.write_bytes(data)
    with pytest.raises(ValueError, match="Empty fixture selection"):
        copy_ranges(source, tmp_path / "result.mp3", [(1, 2)])


def test_lab_records_selected_frame_count_and_size(tmp_path: Path) -> None:
    source = tmp_path / "input.mp3"
    source.write_bytes(FRAME * 2)
    destination = tmp_path / "result.mp3"
    copy_ranges(source, destination, [(0, 1)])
    data = destination.read_bytes()
    assert data[36:40] == b"Xing"
    assert int.from_bytes(data[44:48], "big") == 2
    assert int.from_bytes(data[48:52], "big") == len(data)
    assert data[417:] == FRAME * 2
