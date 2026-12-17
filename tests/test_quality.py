from pathlib import Path

import pytest

from scripts.quality import Issue, key, run


def test_same_source_in_another_scope_cannot_spend_debt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "example.py"
    path.write_text("def first():\n    work()\n\ndef second():\n    work()\n")
    issue = Issue(str(path), 2, "PLR1702", "Too many nested blocks (5 > 4)")
    assert key(issue) != key(issue._replace(row=5))
    assert key(issue) != key(issue._replace(message="Too many nested blocks (6 > 4)"))
    assert key(issue) != key(issue._replace(rule="F821"))


def test_tools_cannot_silently_fail() -> None:
    import sys

    with pytest.raises(SystemExit, match="exited 2"):
        run(sys.executable, "-c", "raise SystemExit(2)", diagnostic=True)
