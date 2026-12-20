from pathlib import Path

import pytest

from app.core.config import Settings


def test_processor_is_enabled_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PROCESSOR_ENABLED", raising=False)
    assert Settings().PROCESSOR_ENABLED is True


def test_processor_can_be_disabled_from_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PROCESSOR_ENABLED", "false")

    assert Settings().PROCESSOR_ENABLED is False
