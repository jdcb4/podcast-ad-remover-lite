"""Private per-attempt cache. Only publish verified source copies into a new attempt."""

import ast
import json
import logging
import shutil
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from app.core.artifacts import source_fingerprint
from app.core.processing_contracts import Transcript, validated_transcript

logger = logging.getLogger(__name__)


class SourceManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    source_file: str = Field(min_length=1)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")


def restore_source(previous: Path, destination: Path) -> Path | None:
    """Never reuse partial output or an unverified download after an interrupted job."""
    if previous.resolve() != previous or not previous.is_relative_to(destination.parent):
        return None
    try:
        manifest = SourceManifest.model_validate_json((previous / "cache.json").read_bytes())
        source = previous / manifest.source_file
        if source.parent != previous or not source.is_file() or source.is_symlink():
            return None
        staging = destination / ".source.part"
        shutil.copyfile(source, staging)
        if source_fingerprint(str(staging)) != manifest.sha256:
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


def read_transcript(path: Path) -> Transcript:
    """Some pre-JSON transcripts were saved as Python literals."""
    try:
        text = path.read_text(encoding="utf-8")
        try:
            return validated_transcript(json.loads(text))
        except json.JSONDecodeError:
            return validated_transcript(ast.literal_eval(text))
    except (OSError, SyntaxError, ValueError) as exc:
        from app.core.provider_errors import PermanentProviderError

        raise PermanentProviderError(
            "Saved transcript is unreadable. Request fresh transcription explicitly."
        ) from exc
