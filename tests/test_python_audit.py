import json
from pathlib import Path

import pytest

from scripts.audit_python import check_report


def report(
    *,
    name: str = "pillow",
    version: str = "13.0.0",
    ids: tuple[str, ...] = ("CVE-2026-137940",),
    fixes: tuple[str, ...] = (),
) -> bytes:
    issues = [{"id": key, "fix_versions": fixes, "aliases": ()} for key in ids]
    package = {"name": name, "version": version, "vulns": issues}
    return json.dumps({"dependencies": [package], "fixes": []}).encode()


def test_pillow_exception_prints_warning_and_preserves_other_findings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "main.py").write_text("from PIL import Image")
    assert check_report(report(), 1, tmp_path) == 0
    warning = capsys.readouterr().out
    assert "WARNING: pillow 13.0.0 CVE-2026-137940" in warning
    assert check_report(report(ids=("CVE-2026-137940", "another")), 1, tmp_path) == 1
    assert "BLOCKED: pillow 13.0.0 another" in capsys.readouterr().out
    assert check_report(report(ids=()), 0, tmp_path) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "data",
    [
        report(name="other"),
        report(version="13.0.1"),
        report(fixes=("13.0.1",)),
        report(ids=("CVE-2026-000000",)),
    ],
)
def test_exception_is_specific_to_current_unpatched_finding(data: bytes, tmp_path: Path) -> None:
    (tmp_path / "main.py").touch()
    assert check_report(data, 1, tmp_path) == 1


@pytest.mark.parametrize("module", ["ImageMath", "_imagingmath"])
def test_new_image_math_reference_blocks_exception(module: str, tmp_path: Path) -> None:
    (tmp_path / "main.py").touch()
    (tmp_path / "core").mkdir()
    (tmp_path / "core/art.py").write_text(f"from PIL import {module} as math")
    assert check_report(report(), 1, tmp_path) == 1


@pytest.mark.parametrize(
    ("data", "status"),
    [
        (b"invalid", 1),
        (b'{"dependencies":[],"fixes":[]}', 0),
        (b'{"dependencies":[{"name":"pillow","skip_reason":"error"}],"fixes":[]}', 1),
        (report().replace(b'"fix_versions": []', b'"fix_versions": null'), 1),
        (report(), 2),
        (report(ids=()), 1),
        (report(), 0),
    ],
)
def test_audit_failures_block_verification(data: bytes, status: int, tmp_path: Path) -> None:
    (tmp_path / "main.py").touch()
    with pytest.raises(ValueError, match="validation|exit status"):
        check_report(data, status, tmp_path)
