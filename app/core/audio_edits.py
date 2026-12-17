"""Shared time ranges for both frame editing and legacy rendering."""

import logging

logger = logging.getLogger(__name__)


class EmptyAudioResult(ValueError):
    """Removal deliberately retained no episode audio."""


def calculate_keep_segments(
    total_duration: float, remove_segments: list[dict[str, float]]
) -> list[tuple[float, float]]:
    """Convert remove segments into clamped, ordered keep segments."""
    if total_duration <= 0:
        return []

    current_time = 0.0
    keep_segments: list[tuple[float, float]] = []

    normalized_remove_segments = []
    for segment in remove_segments:
        try:
            start = max(0.0, float(segment["start"]))
            end = min(total_duration, float(segment["end"]))
        except (KeyError, TypeError, ValueError):
            logger.warning(f"Skipping invalid remove segment: {segment}")
            continue

        if end <= start:
            logger.warning(f"Skipping empty remove segment: {segment}")
            continue

        normalized_remove_segments.append((start, end))

    for start, end in sorted(normalized_remove_segments, key=lambda item: item[0]):
        if start > current_time:
            keep_segments.append((current_time, start))
        current_time = max(current_time, end)

    if current_time < total_duration:
        keep_segments.append((current_time, total_duration))

    return keep_segments
