"""Use the actual dashboard HTTP shape in the compiled browser code."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from app.web import dashboard


def test_queue_refresh_keeps_last_result_until_valid_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = {
        "id": 7,
        "title": "Episode",
        "podcast_title": "Show",
        "status": "processing",
        "processing_step": "Transcribing",
        "progress": 20,
    }
    monkeypatch.setattr(dashboard.ep_repo, "get_queue", lambda: [item])
    payload = asyncio.run(dashboard.dashboard_queue())
    script = Path("tests/dashboard_queue_dom.cjs")
    subprocess.run(
        ["node", str(script)], input=json.dumps(payload), text=True, timeout=30, check=True
    )
