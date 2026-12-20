from collections import Counter
from pathlib import Path

import pytest

from scripts.quality import Issue, check_base, evidence, key, run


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
    typed = issue._replace(rule="reportArgumentType")
    assert evidence(typed) != evidence(typed._replace(column=8))
    assert evidence(typed) != evidence(typed._replace(message="Different type"))


def test_base_allows_only_removals(tmp_path: Path) -> None:
    base = tmp_path / "base"
    base.write_text("a\nb\n")
    check_base(Counter(["b"]), base)
    with pytest.raises(ValueError, match="grew"):
        check_base(Counter(["b", "b"]), base)


def test_tools_cannot_silently_fail() -> None:
    import sys

    with pytest.raises(SystemExit, match="exited 2"):
        run(sys.executable, "-c", "raise SystemExit(2)", diagnostic=True)
