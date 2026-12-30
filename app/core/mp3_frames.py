"""Bounded MP3 frame indexing, upload slicing and lossless payload copying."""

import logging
import math
import struct
import subprocess
import tempfile
import wave
from array import array
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import BinaryIO

RATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
LOW = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)


logger = logging.getLogger(__name__)
# Footer flags -> required header flags. Accept only the observed Acast
# pair alongside standard APEv2, without masking unknown flag bits.
_APE_HEADER_FLAGS = {0x80000000: 0xA0000000, 0xD0000000: 0xE0000000}
_MAX_TAIL_BYTES = 2048


def _valid_header(h: bytes) -> bool:
    return (
        len(h) == 4 and h[0] == 255 and h[1] & 0xE7 == 0xE3 and h[1] & 24 != 8 and (h[2] & 12) != 12
    )


def _discard_tail(stream: BinaryIO, pos: int, end: int, frames: int, size: int = 0) -> bool:
    """Only ignore a small physical suffix. Never resume decoding after a gap."""
    remaining = end - pos
    if frames < 2 or remaining > _MAX_TAIL_BYTES or stream.seek(0, 2) != end:
        return False
    if size:
        logger.warning("Dropping incomplete final MP3 frame (%d bytes short)", size - remaining)
    else:
        stream.seek(pos)
        tail = stream.read(remaining)
        # An unsupported frame or more audio after junk is not padding.
        if any(tail[i] == 255 and tail[i + 1] >= 224 for i in range(len(tail) - 3)):
            return False
        logger.warning("Ignoring %d trailing bytes after the last MP3 frame", remaining)
    return True


def _check_ape_items(stream: BinaryIO, start: int, end: int, count: int) -> None:
    """Validate the item boundaries without loading values such as embedded artwork."""
    if count > 4096:
        raise ValueError("Too many APEv2 items")
    pos = start
    for _ in range(count):
        stream.seek(pos)
        # Four-byte length, four-byte flags, a 2..255 byte key and a null byte.
        prefix = stream.read(min(264, end - pos))
        terminator = prefix.find(b"\0", 8)
        if terminator < 10 or not all(32 <= b <= 126 for b in prefix[8:terminator]):
            raise ValueError("Invalid APEv2 item key")
        pos += terminator + 1 + int.from_bytes(prefix[:4], "little")
        if pos > end:
            raise ValueError("APEv2 item exceeds tag")
    if pos != end:
        raise ValueError("Inconsistent APEv2 item count")


def _audio_end(stream: BinaryIO, length: int) -> int:
    """Return the exclusive audio boundary. Never search for a new sync inside the stream."""
    if length >= 128:
        stream.seek(length - 128)
        if stream.read(3) == b"TAG":
            length -= 128
    if length < 32:
        return length
    stream.seek(length - 32)
    footer = stream.read(32)
    if not footer.startswith(b"APETAGEX"):
        return length
    version, size, count, flags = struct.unpack_from("<4I", footer, 8)
    if version != 2000 or not 32 <= size <= length or flags not in (0, *_APE_HEADER_FLAGS):
        raise ValueError("Invalid APEv2 footer")
    # APEv2 size includes the footer but excludes the optional matching header.
    items = length - size
    start = items
    if flags:
        start -= 32
        if start < 0:
            raise ValueError("Missing APEv2 header")
        stream.seek(start)
        expected = footer[:20] + struct.pack("<I", _APE_HEADER_FLAGS[flags]) + footer[24:]
        if stream.read(32) != expected:
            raise ValueError("Mismatched APEv2 header")
    _check_ape_items(stream, items, length - 32, count)
    return start


def _audio_start(stream: BinaryIO) -> int:
    head = stream.read(10)
    if head[:3] != b"ID3":
        return 0
    if len(head) != 10 or max(head[6:]) > 127:
        raise ValueError("Invalid ID3 header")
    size = sum(x << (7 * (3 - i)) for i, x in enumerate(head[6:]))
    return 10 + size + (10 if head[3] == 4 and head[5] & 16 else 0)


class MP3:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.offsets = array("Q")
        file_size = self.path.stat().st_size
        with self.path.open("rb") as f:
            pos = _audio_start(f)
            length = _audio_end(f, file_size)
            f.seek(pos)
            while pos < length:
                h = f.read(4)
                if not _valid_header(h):
                    if _discard_tail(f, pos, length, len(self.offsets)):
                        break
                    raise ValueError(
                        f"Unsupported MP3 frame at byte {pos}. Cloud audio requires a continuous MP3 stream without CRC."
                    )
                version = h[1] >> 3 & 3
                full = version == 3
                rate = (44100, 48000, 32000)[(h[2] >> 2) & 3] // {3: 1, 2: 2, 0: 4}[version]
                mono = h[3] >> 6 == 3
                size = (144000 if full else 72000) * (RATES if full else LOW)[h[2] >> 4] // rate
                if not size:
                    raise ValueError("Invalid MP3 bitrate")
                size += h[2] >> 1 & 1
                if self.offsets and (rate, mono) != (self.rate, self.mono):
                    raise ValueError("MP3 format changes midstream")
                if pos + size > length:
                    if _discard_tail(f, pos, length, len(self.offsets), size):
                        break
                    raise ValueError("Invalid or truncated MP3 frame")
                if not self.offsets:
                    self.rate, self.mono, self.full = rate, mono, full
                    self.frame_time = (1152 if full else 576) / rate
                    self.side = (17 if mono else 32) if full else (9 if mono else 17)
                    self.header = h
                    first = f.read(size - 4)
                    if (
                        first[self.side : self.side + 4] in (b"Info", b"Xing")
                        or first[32:36] == b"VBRI"
                    ):
                        pos += size
                        continue
                else:
                    f.seek(size - 4, 1)
                self.offsets.append(pos)
                pos += size
            if not self.offsets:
                raise ValueError("No MP3 audio frames")
            self.offsets.append(pos)
        self.count = len(self.offsets) - 1
        self.duration = self.count * self.frame_time

    def windows(
        self, seconds: float = 1200, max_bytes: int = 22_000_000, overlap: float = 20
    ) -> Iterator[tuple[int, int]]:
        start = 0
        while start < self.count:
            stop = min(
                self.count,
                start + int(seconds / self.frame_time),
                bisect_right(self.offsets, self.offsets[start] + max_bytes - 4096) - 1,
            )
            if stop <= start:
                raise ValueError("Upload limit too small")
            yield start, stop
            if stop == self.count:
                break
            nxt = stop - round(overlap / self.frame_time)
            if nxt <= start:
                raise ValueError("Overlap exceeds window")
            start = nxt

    def synthetic_header(self, index: int) -> bytes:
        return self.header[:2] + bytes([index << 4 | self.header[2] & 12, self.header[3]])

    def frame_size(self, index: int) -> int:
        return (144000 if self.full else 72000) * (RATES if self.full else LOW)[index] // self.rate

    def primer(self, f: BinaryIO, start: int) -> bytes:
        if start == 0:
            return b""
        f.seek(self.offsets[start] + 4)
        ref = int.from_bytes(f.read(2), "big") >> (7 if self.full else 8)
        if not ref:
            return b""
        tail = b""
        i = start
        while i and len(tail) < (511 if self.full else 255):
            i -= 1
            pos = self.offsets[i] + 4 + self.side
            f.seek(pos)
            tail = f.read(self.offsets[i + 1] - pos) + tail
        if len(tail) < ref:
            raise ValueError("Missing MP3 bit reservoir")
        return self.synthetic_header(14) + tail.rjust(self.frame_size(14) - 4, b"\0")


def _copy_payload(src: BinaryIO, dst: BinaryIO, offset: int, end: int) -> None:
    src.seek(offset)
    remaining = end - offset
    while remaining:
        block = src.read(min(remaining, 256 * 1024))
        if not block:
            raise ValueError("Source changed while copying MP3")
        dst.write(block)
        remaining -= len(block)


def render(output: str | Path, parts: Sequence[tuple[MP3, int, int]]) -> float:
    """Write a Xing index and stream whole frame ranges. Return the initial primer delay."""
    first = parts[0][0]
    # Use a large enough metadata frame for all supported rates.
    size = first.frame_size(12)
    positions = array("Q")
    delay = 0.0
    with Path(output).open("wb") as dst:
        dst.write(bytes(size))
        for part_index, (audio, start, stop) in enumerate(parts):
            if not 0 <= start < stop <= audio.count or (audio.rate, audio.mono) != (
                first.rate,
                first.mono,
            ):
                raise ValueError("Incompatible MP3 range")
            with audio.path.open("rb") as src:
                primer = audio.primer(src, start)
                if primer and part_index == 0:
                    delay = first.frame_time
                if primer:
                    positions.append(dst.tell())
                    dst.write(primer)
                offset = audio.offsets[start]
                base = dst.tell() - offset
                positions.extend(base + audio.offsets[i] for i in range(start, stop))
                _copy_payload(src, dst, offset, audio.offsets[stop])
        length = dst.tell()
        toc = bytes(
            [0]
            + [
                min(255, 256 * positions[len(positions) * i // 100] // length)
                for i in range(1, 100)
            ]
        )
        dst.seek(0)
        dst.write(
            first.synthetic_header(12)
            + bytes(first.side)
            + b"Xing"
            + struct.pack(">III", 7, len(positions), length)
            + toc
        )
    return delay


def prepare(path: str | Path) -> None:
    """Convert AAC-in-MP4 only in a disposable job directory. Never expand a full WAV on disk."""
    path = Path(path)
    with path.open("rb") as src:
        mp4 = src.read(12)[4:8] == b"ftyp"
    if not mp4:
        MP3(path)
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        output = Path(folder) / "converted.mp3"
        with subprocess.Popen(["faad", "-q", "-w", str(path)], stdout=subprocess.PIPE) as decoder:
            try:
                subprocess.run(
                    ["lame", "--silent", "-b", "128", "-", str(output)],
                    stdin=decoder.stdout,
                    check=True,
                    timeout=1800,
                )
                if decoder.wait(timeout=10):
                    raise ValueError("AAC decoding failed")
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                raise ValueError("Unsupported or incomplete AAC source") from exc
            finally:
                if decoder.poll() is None:
                    decoder.kill()
        MP3(output)
        output.replace(path)


def duration(path: str | Path) -> float:
    with open(path, "rb") as f:
        if f.read(4) == b"RIFF":
            f.seek(0)
            with wave.open(f) as w:
                return w.getnframes() / w.getframerate()
    return MP3(path).duration


def _stereo_accessory(path: str | Path, dest: Path) -> str | Path:
    with wave.open(str(path), "rb") as src:
        if src.getnchannels() != 1:
            return path
        if src.getsampwidth() != 2:
            raise ValueError("Only 16-bit mono accessories can be expanded to stereo")
        output = dest.with_suffix(".stereo.wav")
        with wave.open(str(output), "wb") as stereo:
            stereo.setparams((2, 2, src.getframerate(), 0, "NONE", ""))
            while pcm := src.readframes(8192):
                samples = memoryview(pcm).cast("h")
                doubled = array("h", [0]) * (len(samples) * 2)
                doubled[::2] = doubled[1::2] = array("h", samples)
                stereo.writeframes(doubled.tobytes())
    return output


def accessory(path: str | Path, target: MP3, directory: str | Path) -> tuple[MP3, int, int]:
    """Encode only a short tone or voice clip to match the main episode."""
    dest = Path(directory) / f"{len(list(Path(directory).iterdir()))}.mp3"
    with open(path, "rb") as f:
        mp3 = f.read(4) != b"RIFF"
    if mp3 and not target.mono and MP3(path).mono:
        decoded = dest.with_suffix(".wav")
        subprocess.run(
            ["lame", "--silent", "--decode", str(path), str(decoded)],
            check=True,
            timeout=90,
        )
        path, mp3 = decoded, False
    if not mp3 and not target.mono:
        path = _stereo_accessory(path, dest)
    subprocess.run(
        [
            "lame",
            "--silent",
            *(["--mp3input"] if mp3 else []),
            "--resample",
            str(target.rate / 1000),
            "-m",
            "m" if target.mono else "s",
            "--nores",
            str(path),
            str(dest),
        ],
        check=True,
        timeout=90,
    )
    item = MP3(dest)
    return item, 0, item.count


def edit(
    source: str | Path,
    output: str | Path,
    cuts: Sequence[Mapping[str, object]],
    tones: Mapping[str, bool | str] | None,
) -> None:
    from app.core.audio_edits import EmptyAudioResult, calculate_keep_segments
    from app.core.warning_tones import tone_path

    audio = MP3(source)
    keep = calculate_keep_segments(audio.duration, cuts)
    ranges = [
        (math.ceil(a / audio.frame_time), min(audio.count, round(b / audio.frame_time)))
        for a, b in keep
    ]
    ranges = [(a, b) for a, b in ranges if a < b]
    if not ranges:
        raise EmptyAudioResult("No retained MP3 frames")
    with tempfile.TemporaryDirectory() as folder:
        parts: list[tuple[MP3, int, int]] = []
        cues: dict[str, tuple[MP3, int, int]] = {}

        def add(name: str) -> None:
            if tones and tones.get(name):
                if name not in cues:
                    cues[name] = accessory(tone_path(name), audio, folder)
                parts.append(cues[name])

        if ranges[0][0]:
            add("start")
        for start, stop in ranges:
            if parts and parts[-1][0] is audio:
                add("middle")
            parts.append((audio, start, stop))
        if ranges[-1][1] < audio.count:
            add("end")
        render(output, parts)


def prepend(output: str | Path, inputs: Sequence[str | Path]) -> None:
    audio = MP3(inputs[-1])
    with tempfile.TemporaryDirectory() as folder:
        parts = [accessory(p, audio, folder) for p in inputs[:-1]]
        render(output, [*parts, (audio, 0, audio.count)])
