"""Validated transcription preferences shared by the UI and processor."""

import logging
from collections.abc import Mapping

logger = logging.getLogger(__name__)


def supported_compute_types(device: str = "cpu") -> list[str]:
    from importlib import import_module

    from pydantic import TypeAdapter

    ctranslate2 = import_module("ctranslate2")

    return sorted(
        TypeAdapter(set[str]).validate_python(ctranslate2.get_supported_compute_types(device, 0))
        - {"auto", "default"}
    )


def cpu_compute_type(runtime: Mapping[str, object]) -> str:
    requested = runtime.get("whisper_compute_type") or "float32"
    supported = supported_compute_types()
    if isinstance(requested, str) and requested in supported:
        return requested
    logger.warning("Unsupported saved CPU precision %s; using float32", requested)
    if "float32" not in supported:
        raise RuntimeError("This CPU backend does not support the required float32 fallback")
    return "float32"


def provenance_matches(source: Mapping[str, object], runtime: Mapping[str, object]) -> bool:
    """Legacy transcripts are CPU/float32; explicit reuse is handled by the caller."""
    device = runtime.get("whisper_device", "cpu")
    if device == "cuda":
        from app.core.cuda_setup import ready

        if not ready(runtime):
            device = "cpu"
            runtime = dict(runtime, whisper_compute_type="float32")
    precision = (
        runtime.get("whisper_cuda_compute_type", "float16")
        if device == "cuda"
        else cpu_compute_type(runtime)
    )
    matches = (source.get("device", "cpu"), source.get("compute_type", "float32")) == (
        device,
        precision,
    )
    if device == "cuda":
        from app.core.cuda_runtime import MANIFEST

        matches = matches and source.get("cuda_bundle") == MANIFEST["id"]
    return matches
