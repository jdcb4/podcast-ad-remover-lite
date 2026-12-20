"""Validate and copy a qualified Dev image to release tags without rebuilding."""

import re
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, TypeAdapter, ValidationError


class Manifest(BaseModel):
    digest: str


class ImageConfig(BaseModel):
    Labels: dict[str, str]


class Image(BaseModel):
    Config: ImageConfig
    RepoDigests: list[str]
    Os: str
    Architecture: str


IMAGES = TypeAdapter(list[Image])
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
ROOT = Path(__file__).resolve().parents[1]


def capture(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True)


def descriptor(docker: str, reference: str, *, missing_ok: bool = False) -> str | None:
    result = capture(
        [docker, "buildx", "imagetools", "inspect", reference, "--format", "{{json .Manifest}}"]
    )
    if result.returncode:
        # Fail closed on access/transport errors; only an explicit missing manifest
        # permits creating a new immutable version tag.
        if missing_ok and result.stderr.strip().endswith(f"{reference}: not found"):
            return None
        raise SystemExit(f"Cannot inspect registry image {reference}; check Docker access.")
    try:
        value = Manifest.model_validate_json(result.stdout, strict=True).digest
    except ValidationError:
        raise SystemExit("Registry did not return an image digest.") from None
    if not DIGEST.fullmatch(value):
        raise SystemExit("Registry returned an invalid image digest.")
    return value


def require_clean_revision(git: str, revision: str) -> None:
    head = capture([git, "rev-parse", "HEAD"])
    state = capture([git, "status", "--porcelain", "--untracked-files=all"])
    if head.returncode or head.stdout.strip() != revision or state.returncode or state.stdout:
        raise SystemExit("Local verification requires the clean, exact release commit.")


def validate_image(docker: str, source: str, revision: str, version: str) -> None:
    inspected = capture([docker, "image", "inspect", source])
    if inspected.returncode:
        raise SystemExit("Cannot inspect the pulled release image.")
    try:
        (image,) = IMAGES.validate_json(inspected.stdout, strict=True)
    except ValueError:
        raise SystemExit("Expected a single valid Docker image inspection result.") from None
    labels = image.Config.Labels
    if (
        source not in image.RepoDigests
        or image.Os != "linux"
        or image.Architecture != "amd64"
        or labels.get("org.opencontainers.image.revision") != revision
        or labels.get("org.opencontainers.image.version") != version
        or labels.get("io.par.channel") != "dev"
    ):
        raise SystemExit(
            "Qualified Dev image must match the exact commit, package version and Linux AMD64 platform."
        )


def promote(
    source: str,
    repository: str,
    version: str,
    revision: str,
    *,
    docker: str,
    git: str,
    push: bool = False,
) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9./:_-]*", repository) or not re.fullmatch(
        r"[0-9a-f]{40}", revision
    ):
        raise SystemExit("Invalid release repository or commit SHA.")
    prefix = repository + "@"
    if not source.startswith(prefix) or not DIGEST.fullmatch(source[len(prefix) :]):
        raise SystemExit(
            "Select an immutable source image from the release repository: repository@sha256:..."
        )
    digest = source[len(prefix) :]
    # The approved commit may precede today's Dev tip, but must belong to Dev and
    # be exactly the commit already promoted to the remote production branch.
    subprocess.run([git, "fetch", "origin", "main", "dev"], cwd=ROOT, check=True)
    remote_main = capture([git, "rev-parse", "origin/main"])
    ancestor = capture([git, "merge-base", "--is-ancestor", revision, "origin/dev"])
    if remote_main.returncode or remote_main.stdout.strip() != revision or ancestor.returncode:
        raise SystemExit("main must match the exact promoted Dev commit on origin.")
    require_clean_revision(git, revision)
    if descriptor(docker, source) != digest:
        raise SystemExit("Source image digest mismatch.")
    subprocess.run([docker, "pull", "--platform", "linux/amd64", source], cwd=ROOT, check=True)
    validate_image(docker, source, revision, version)
    subprocess.run(
        [sys.executable, "scripts/verify.py", "--full", "--image", source],
        cwd=ROOT,
        check=True,
    )
    require_clean_revision(git, revision)
    version_tag, latest_tag = f"{repository}:{version}", f"{repository}:latest"
    existing = descriptor(docker, version_tag, missing_ok=True)
    if existing is not None and existing != digest:
        raise SystemExit(
            "This version already names another image. Bump the version before building and qualifying a new Dev image."
        )
    print(
        f"Qualified source: {source}\nRevision: {revision}\nRelease tags: {version_tag}, {latest_tag}"
    )
    if push:
        subprocess.run(
            [
                docker,
                "buildx",
                "imagetools",
                "create",
                "--prefer-index=false",
                "--tag",
                version_tag,
                "--tag",
                latest_tag,
                source,
            ],
            cwd=ROOT,
            check=True,
        )
        for tag in (version_tag, latest_tag):
            if descriptor(docker, tag) != digest:
                raise SystemExit(
                    f"Publication digest mismatch for {tag}. Inspect registry tags before retrying."
                )
    return version_tag
