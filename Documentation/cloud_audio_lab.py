"""Offline experiment for controlled, untagged 20-minute fixtures only.

No application imports, external programs or API calls. See CLOUD_AUDIO.md.
"""

import argparse
from pathlib import Path
from time import perf_counter

BITRATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
SAMPLES = 1152
RATE = 44100


def copy_ranges(source: Path, output: Path, intervals: list[tuple[int, int]]) -> None:
    """Keep frames whose start lies in an ordered fixture window."""
    index = written = joins = refs = 0
    tail = b""
    keeping = False
    xing_header: bytes | None = None
    with source.open("rb") as src, output.open("xb") as dst:
        # Reserve a 128 kbps Xing frame. Set actual length after copying.
        dst.write(bytes(417))
        while header := src.read(4):
            if (
                len(header) != 4
                or header[:2] != b"\xff\xfb"
                or header[2] & 12
                or header[3] >> 6 == 3
                or not BITRATES[header[2] >> 4]
            ):
                raise ValueError("Expected untagged MPEG-1 Layer III stereo, 44.1 kHz, no CRC")
            size = 144000 * BITRATES[header[2] >> 4] // RATE + ((header[2] >> 1) & 1)
            payload = src.read(size - 4)
            if len(payload) != size - 4:
                raise ValueError("Truncated frame")
            if index == 0:
                if payload[32:36] in (b"Xing", b"Info") or b"VBRI" in payload[:64]:
                    raise ValueError("Generate fixtures without a seek header")
                xing_header = header[:2] + bytes([0x90, header[3]])
            ref = int.from_bytes(payload[:2], "big") >> 7
            refs += ref > 0
            if ref > len(tail):
                raise ValueError("Missing reservoir")
            t = index * SAMPLES / RATE
            keep = any(a <= t < b for a, b in intervals)
            if keep:
                if not keeping and index and ref:
                    # A 320 kbps frame has room for the full 511-byte reservoir.
                    # Zero side information gives empty granules. The next
                    # frame can reference the same bytes as in the original.
                    dst.write(
                        header[:2]
                        + bytes([0xE0, header[3]])
                        + bytes(1044 - 4 - 511)
                        + tail.rjust(511, b"\0")
                    )
                    written += 1
                    joins += 1
                dst.write(header + payload)
                written += 1
            keeping = keep
            tail = (tail + payload[32:])[-511:]
            index += 1
        if xing_header is None or not written:
            raise ValueError("Empty fixture selection")
        length = dst.tell()
        dst.seek(0)
        dst.write(
            xing_header
            + bytes(32)
            + b"Xing"
            + (3).to_bytes(4, "big")
            + written.to_bytes(4, "big")
            + length.to_bytes(4, "big")
        )
    print(
        f"{output.name}  {refs}/{index} back-references, {joins} priming frames, {written * SAMPLES / RATE:.3f}s, {length} bytes"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("destination", type=Path, help="New directory for disposable results")
    args = parser.parse_args()
    args.destination.mkdir()
    for name, ranges in [
        ("cut", [(0, 60), (90, 580), (670, 1160), (1170, 1201)]),
        ("upload", [(65, 140)]),
    ]:
        start = perf_counter()
        copy_ranges(args.fixture, args.destination / f"{name}.mp3", ranges)
        print(f"{perf_counter() - start:.3f}s wall time")


if __name__ == "__main__":
    main()
