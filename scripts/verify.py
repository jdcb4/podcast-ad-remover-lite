#!/usr/bin/env python3
"""Run local verification checks for Podcast Ad Remover."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def executable(name: str) -> str:
    if os.name == "nt":
        resolved = shutil.which(f"{name}.cmd") or shutil.which(f"{name}.exe")
        if resolved:
            return resolved
    return shutil.which(name) or name


def run(command: list[str], label: str) -> None:
    print(f"\n==> {label}")
    print("$ " + " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run project verification checks.")
    parser.add_argument(
        "--docker",
        action="store_true",
        help="Also build the Docker image locally as podcast-ad-remover-lite:verify.",
    )
    parser.add_argument(
        "--full", action="store_true", help="Include Docker and the upgrade and rollback rehearsal."
    )
    parser.add_argument("--image", help="Smoke-test this existing image during full verification.")
    args = parser.parse_args()
    if args.image is not None and not re.fullmatch(
        r"jdcb4/podcast-ad-remover-lite@sha256:[0-9a-f]{64}", args.image
    ):
        parser.error("--image requires an immutable Lite image digest")
    if args.image and (not args.full or args.docker):
        parser.error("--image requires --full without --docker")
    if args.full and not shutil.which("ffmpeg"):
        parser.error("Full verification requires FFmpeg for audio regression tests.")

    with tempfile.TemporaryDirectory(prefix="lite-verify-") as data:
        os.environ.update(
            DATA_DIR=data,
            MEDIA_DIR="",
            SESSION_SECRET_KEY="synthetic-local-verification",
            PYTHON_DOTENV_DISABLED="1",
            OPENAI_API_KEY="",
            OPENROUTER_API_KEY="",
            ANTHROPIC_API_KEY="",
            GEMINI_API_KEY="",
        )
        verify(docker=args.docker or args.full, image=args.image, rehearse=args.full)
    return 0


def verify(*, docker: bool, image: str | None, rehearse: bool) -> None:

    run([executable("npm"), "run", "quality"], "Quality checks")
    run([sys.executable, "-m", "compileall", "-q", "app", "scripts"], "Python syntax check")
    run([sys.executable, "-m", "pytest", "-q"], "Python unit tests")
    with tempfile.TemporaryDirectory() as directory:
        css = Path(directory) / "output.css"
        run(
            [
                executable("tailwindcss"),
                "-i",
                "app/web/static/css/input.css",
                "-o",
                str(css),
                "--minify",
            ],
            "Tailwind CSS build",
        )
        if css.read_bytes() != (ROOT / "app/web/static/css/output.css").read_bytes():
            sys.exit("Stale CSS. Run npm run build:css and review the difference.")
    run([sys.executable, "scripts/audit_frontend.py"], "Frontend dependency audit")
    run([sys.executable, "-m", "pip_audit", "--progress-spinner", "off"], "Python dependency audit")

    if docker and not image:
        run(
            [executable("docker"), "build", "-t", "podcast-ad-remover-lite:verify", "."],
            "Docker image build",
        )

    if docker:
        run(
            [
                executable("docker"),
                "run",
                "--rm",
                "--network",
                "none",
                image or "podcast-ad-remover-lite:verify",
                "python",
                "scripts/container_smoke.py",
            ],
            "Offline Lite smoke test",
        )

    if rehearse:
        run([sys.executable, "scripts/rehearse_lite.py"], "Upgrade and rollback rehearsal")
    print("\nVerification completed.")


if __name__ == "__main__":
    raise SystemExit(main())
