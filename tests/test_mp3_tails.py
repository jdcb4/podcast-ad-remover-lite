"""Regression fixtures contain synthetic frames, never episode data."""

import logging
import struct
from pathlib import Path

import pytest

from app.core.mp3_frames import MP3, render

FRAME = b"\xff\xfb\x90\x64" + bytes(413)
SMALL_FRAME = b"\xff\xfb\x10\x64" + bytes(100)  # 32 kbps at 44.1 kHz
ID3V1 = b"TAG" + bytes(125)


def ape(*, header: bool = True, size: int = 103, items: int = 1) -> bytes:
    # A 71-byte item plus a 32-byte footer. The header is outside the declared size.
    flags = 1 << 31 if header else 0
    item = struct.pack("<II", 57, 0) + b"Title\0" + b"x" * 57

    def block(bits: int) -> bytes:
        return struct.pack("<8sIIII8x", b"APETAGEX", 2000, size, items, bits)

    return (block(flags | (1 << 29)) if header else b"") + item + block(flags)


def acast_tag() -> bytes:
    tag = bytearray(ape())
    struct.pack_into("<I", tag, 20, 0xE0000000)
    struct.pack_into("<I", tag, len(tag) - 12, 0xD0000000)
    return bytes(tag)


@pytest.mark.parametrize(
    "tail",
    [
        ape(),
        acast_tag(),
        ape(header=False),
        ape() + ID3V1,
        FRAME[:-26],
        SMALL_FRAME[:-10],
        FRAME[:-33],
        SMALL_FRAME[:-11],
        FRAME[:4],
        FRAME[:149],
        b"\xff\xfb\x92\x64" + bytes(145),
        b"0" * 149,
        b"junk",
        bytes(2048),
        b"\xff",
    ],
    ids=[
        "ape",
        "acast",
        "footer_only",
        "ape_and_id3",
        "short_cbr",
        "short_vbr",
        "short",
        "small",
        "header",
        "fragment",
        "padded_frame",
        "ascii",
        "unknown",
        "limit",
        "byte",
    ],
)
def test_upload_and_render_exclude_tail(tmp_path: Path, tail: bytes) -> None:
    src = tmp_path / "source.mp3"
    payload = FRAME * 12
    src.write_bytes(payload + tail)
    audio = MP3(src)
    assert audio.count == 12
    assert audio.offsets[-1] == len(payload)
    assert audio.duration == pytest.approx(12 * 1152 / 44100)
    out = tmp_path / "slice.mp3"
    render(out, [(audio, 0, audio.count)])
    published = MP3(out)
    assert published.count == 12
    assert out.read_bytes()[published.offsets[0] :] == payload
    assert src.read_bytes() == payload + tail


def test_log_partial_frame_at_eof(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    src = tmp_path / "source.mp3"
    src.write_bytes(FRAME * 8 + FRAME[:-32])
    with caplog.at_level(logging.WARNING):
        audio = MP3(src)
    assert audio.count == 8
    assert "32 bytes short" in caplog.text


@pytest.mark.parametrize(
    "bad",
    [
        FRAME[:-26],
        FRAME + FRAME[:149],
        FRAME + b"junk",
        FRAME * 8 + FRAME[:-26] + ID3V1,
        FRAME * 8 + FRAME[:-26] + FRAME * 3,
        FRAME * 8 + b"bad" + FRAME * 3,
        FRAME * 8 + bytes(2049),
        FRAME * 8 + b"junk" + SMALL_FRAME,
        FRAME * 8 + b"\xff\xfa\x90\x64" + bytes(413),
        FRAME * 8 + b"\xff\xfb\x90\xc4" + bytes(387),
        FRAME * 8 + b"\xff\xfb\x00\x64",
        FRAME * 8 + ape(size=0xFFFFFFFF),
        FRAME * 8 + ape()[:32] + acast_tag()[32:],
        FRAME * 8 + acast_tag()[:32] + ape()[32:],
        FRAME * 8 + ape(items=2),
        FRAME * 8 + ape()[32:],
        FRAME * 8 + ape()[:-32] + ape(size=104)[-32:],
        FRAME * 8 + ape() + FRAME * 2,
        FRAME * 8 + ape()[:32] + b"\xff" * 4 + ape()[36:],
    ],
    ids=[
        "no_complete_frame",
        "one_frame_fragment",
        "one_frame_junk",
        "short_before_tag",
        "internal_truncation",
        "internal_junk",
        "oversized_tail",
        "later_frame",
        "unsupported_crc",
        "channel_change",
        "free_format",
        "oversized_tag",
        "acast_footer_only_mismatch",
        "acast_header_only_mismatch",
        "wrong_item_count",
        "missing_header",
        "header_mismatch",
        "internal_tag",
        "oversized_item",
    ],
)
def test_reject_damaged_streams(tmp_path: Path, bad: bytes) -> None:
    path = tmp_path / "damaged.mp3"
    path.write_bytes(bad)
    with pytest.raises(ValueError, match="MP3|APEv2"):
        MP3(path)
