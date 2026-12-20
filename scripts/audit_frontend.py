"""Audit npm dependencies; one explicitly approved build-only exception."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Literal, NotRequired

from pydantic import TypeAdapter, ValidationError
from typing_extensions import TypedDict

ROOT = Path(__file__).resolve().parents[1]
ADVISORY = "https://github.com/advisories/GHSA-vfj7-8cjw-p6xm"
ALLOWED = {"braces", "chokidar", "micromatch", "fast-glob", "tailwindcss"}


class Advisory(TypedDict):
    url: str


class Vulnerability(TypedDict):
    severity: Literal["info", "low", "moderate", "high", "critical"]
    nodes: list[str]
    via: list[str | Advisory]


class Report(TypedDict):
    auditReportVersion: Literal[2]
    vulnerabilities: dict[str, Vulnerability]
    error: NotRequired[object]


class Package(TypedDict):
    dev: NotRequired[bool]


class Lockfile(TypedDict):
    packages: dict[str, Package]


_REPORT = TypeAdapter(Report)
_LOCK = TypeAdapter(Lockfile)


def audit_failures(report: object, lock: object) -> list[str]:
    try:
        parsed = _REPORT.validate_python(report, strict=True)
        packages = _LOCK.validate_python(lock, strict=True)["packages"]
    except ValidationError:
        raise ValueError("Invalid or failed npm audit response or lockfile") from None
    if "error" in parsed:
        raise ValueError("Invalid or failed npm audit response")
    vulnerabilities = parsed["vulnerabilities"]

    def excepted(name: str, seen: frozenset[str] = frozenset()) -> bool:
        if name not in ALLOWED or name in seen or name not in vulnerabilities:
            return False
        item = vulnerabilities[name]
        nodes = item["nodes"]
        if not nodes or not all(
            node in packages and packages[node].get("dev") is True for node in nodes
        ):
            return False
        via = item["via"]
        return bool(via) and all(
            excepted(cause, seen | {name})
            if isinstance(cause, str)
            else name == "braces" and cause.get("url") == ADVISORY
            for cause in via
        )

    return [
        name
        for name, item in vulnerabilities.items()
        if item["severity"] in {"moderate", "high", "critical"} and not excepted(name)
    ]


def main() -> int:
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise FileNotFoundError("npm is required for the dependency audit")
    result = subprocess.run([npm, "audit", "--json"], cwd=ROOT, capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise RuntimeError("npm audit failed to execute")
    report = json.loads(result.stdout)
    failures = audit_failures(report, json.loads((ROOT / "package-lock.json").read_text()))
    if "braces" in report["vulnerabilities"] and "braces" not in failures:
        print("WARNING: approved build-only exception: " + ADVISORY + " (see SECURITY.md)")
    if failures:
        print("Unexcepted dependency advisories: " + ", ".join(failures))
        return 1
    print("Dependency audit passed with the explicitly documented exception, if reported above.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
