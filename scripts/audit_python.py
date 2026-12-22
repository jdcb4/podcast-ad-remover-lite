"""Keep the reviewed Pillow advisory visible while it is inapplicable to Lite."""

import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

APP = Path(__file__).resolve().parents[1] / "app"
ADVISORY = "CVE-2026-137940"


class _AuditRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class _Finding(_AuditRecord):
    id: str
    fix_versions: list[str]
    aliases: list[str]


class _Package(_AuditRecord):
    name: str
    version: str
    vulns: list[_Finding]


class _Report(_AuditRecord):
    dependencies: list[_Package] = Field(min_length=1)
    fixes: list[object] = Field(max_length=0)


def _uses_image_math(app: Path) -> bool:
    # Even a potential new use needs review before continuing the exception.
    if not (app / "main.py").is_file():
        raise ValueError("Missing application sources for Pillow review")
    for path in app.rglob("*.py"):
        source = path.read_bytes().lower()
        if b"imagemath" in source or b"_imagingmath" in source:
            return True
    return False


def check_report(output: bytes, returncode: int, app: Path) -> int:
    report = _Report.model_validate_json(output)
    findings = [(pkg, issue) for pkg in report.dependencies for issue in pkg.vulns]
    if returncode != int(bool(findings)):
        raise ValueError("pip-audit exit status disagrees with its findings")
    failed = False
    for pkg, issue in findings:
        label = f"{pkg.name} {pkg.version} {issue.id}"
        if (
            pkg.name == "pillow"
            and pkg.version == "13.0.0"
            and issue.id == ADVISORY
            and not issue.fix_versions
            and not _uses_image_math(app)
        ):
            print(f"WARNING: {label} remains unpatched. Lite does not use ImageMath (SECURITY.md).")
        else:
            print(f"BLOCKED: {label} (fix versions: {', '.join(issue.fix_versions) or 'none'})")
            failed = True
    return int(failed)


def main() -> int:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip_audit",
            "--strict",
            "--format",
            "json",
            "--desc",
            "off",
            "--progress-spinner",
            "off",
        ],
        stdout=subprocess.PIPE,
    )
    try:
        return check_report(result.stdout, result.returncode, APP)
    except (ValidationError, ValueError) as exc:
        print(f"Invalid or failed pip-audit report: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
