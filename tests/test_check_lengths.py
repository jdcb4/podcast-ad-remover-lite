"""Boundary tests for the draft helper when both files are in the same directory."""

from pathlib import Path

import pytest

from scripts.check_lengths import check


@pytest.mark.parametrize(
    ("filename", "name", "limit"),
    [
        ("app.py", "run", 120),
        ("test_app.py", "test_run", 200),
        ("test_app.py", "make_fixture", 120),
    ],
)
def test_functions(tmp_path: Path, filename: str, name: str, limit: int) -> None:
    path = tmp_path / filename
    source = f'async def {name}() -> None:\n    """Doc."""\n    # comment\n\n'
    source += "    print(1)\n" * (limit - 1)
    path.write_text(source, encoding="utf-8")
    assert not list(check(path))
    path.write_text(source + "    print(2)\n", encoding="utf-8")
    assert len(list(check(path))) == 1


@pytest.mark.parametrize(("filename", "limit"), [("app.py", 800), ("test_app.py", 1000)])
def test_files(tmp_path: Path, filename: str, limit: int) -> None:
    path = tmp_path / filename
    source = "print(1)\n" * limit
    path.write_text(source, encoding="utf-8")
    assert not list(check(path))
    path.write_text(source + "print(2)\n", encoding="utf-8")
    assert len(list(check(path))) == 1
