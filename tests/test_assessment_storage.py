from pathlib import Path

import pytest

from app.core import storage_cleanup
from app.core.config import settings


@pytest.mark.parametrize("suffix", ["", ".", "show", "show/..", "show/."])
def test_episode_cleanup_rejects_storage_and_subscription_roots(
    isolated_data_dir: Path, suffix: str
) -> None:
    root = Path(settings.PODCASTS_DIR)
    sibling = root / "show" / "keep" / "processed.mp3"
    sibling.parent.mkdir(parents=True)
    sibling.write_bytes(b"published")
    assert not storage_cleanup.remove_episode_directory(str(root / suffix), "clean")
    assert sibling.read_bytes() == b"published"


def test_subscription_cleanup_rejects_nested_paths(isolated_data_dir: Path) -> None:
    path = Path(settings.PODCASTS_DIR) / "show" / "episode"
    path.mkdir(parents=True)
    assert not storage_cleanup.remove_subscription_directory("show/episode")
    assert path.exists()
