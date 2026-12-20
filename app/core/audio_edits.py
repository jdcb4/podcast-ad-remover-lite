"""Shared time ranges for both frame editing and legacy rendering."""

import logging
import math
from collections.abc import Mapping, Sequence

logger = logging.getLogger(__name__)


class EmptyAudioResult(ValueError):
    """Removal deliberately retained no episode audio."""


def calculate_keep_segments(
    total_duration: float, remove_segments: Sequence[Mapping[str, object]]
) -> list[tuple[float, float]]:
    """Convert remove segments into clamped, ordered keep segments."""
    if total_duration <= 0:
        return []

    current_time = 0.0
    keep_segments: list[tuple[float, float]] = []

    normalized_remove_segments: list[tuple[float, float]] = []
    for segment in remove_segments:
        try:
            left, right = segment["start"], segment["end"]
            if not isinstance(left, (int, float, str)) or not isinstance(right, (int, float, str)):
                raise ValueError
            start, end = float(left), float(right)
            if not math.isfinite(start) or not math.isfinite(end):
                raise ValueError
            start, end = max(0.0, start), min(total_duration, end)
        except (KeyError, TypeError, ValueError, OverflowError):
            logger.warning("Skipping invalid remove segment")
            continue

        if end <= start:
            logger.warning("Skipping empty remove segment")
            continue

        normalized_remove_segments.append((start, end))

    for start, end in sorted(normalized_remove_segments, key=lambda item: item[0]):
        if start > current_time:
            keep_segments.append((current_time, start))
        current_time = max(current_time, end)

    if current_time < total_duration:
        keep_segments.append((current_time, total_duration))

    return keep_segments
