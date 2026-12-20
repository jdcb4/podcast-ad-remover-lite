from pathlib import Path


def test_sponsorblock_execution_removed() -> None:
    source = "".join(
        Path("app/core", name).read_text(encoding="utf-8")
        for name in ("processor.py", "episode_pipeline.py", "episode_render.py")
    )
    assert "sponsorblock" not in source.lower()
    assert not Path("app/core/sponsorblock.py").exists()
