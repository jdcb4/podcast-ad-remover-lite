"""Private per-attempt cache. Only publish verified source copies into a new attempt."""

import ast
import json
import logging
import shutil
from pathlib import Path

from app.core.artifacts import source_fingerprint

logger = logging.getLogger(__name__)


def restore_source(previous: Path, destination: Path) -> Path | None:
    """Never reuse partial output or an unverified download after an interrupted job."""
    if previous.resolve() != previous or not previous.is_relative_to(destination.parent):
        return None
    try:
        manifest = json.loads((previous / "cache.json").read_text(encoding="utf-8"))
        source = previous / manifest["source_file"]
        if source.parent != previous or not source.is_file() or source.is_symlink():
            return None
        staging = destination / ".source.part"
        shutil.copyfile(source, staging)
        if source_fingerprint(str(staging)) != manifest["sha256"]:
            logger.warning("Discarding retry source with a mismatched fingerprint")
            return None
        target = destination / source.name
        staging.replace(target)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.info("Retry source unavailable (%s)", type(exc).__name__)
        return None
    finally:
        (destination / ".source.part").unlink(missing_ok=True)
    for name in ("transcript.json", "analysis-cache.json", "stt-cache.json"):
        cached = previous / name
        if cached.is_file() and not cached.is_symlink():
            shutil.copyfile(cached, destination / name)
    return target


def read_transcript(path: Path) -> object:
    """Some pre-JSON transcripts were saved as Python literals."""
    try:
        text = path.read_text(encoding="utf-8")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return ast.literal_eval(text)
    except (OSError, SyntaxError, ValueError) as exc:
        logger.warning("Transcript unreadable, transcribing again (%s)", type(exc).__name__)
        return None
