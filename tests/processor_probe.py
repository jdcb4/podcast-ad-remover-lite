"""Run one pipeline attempt at a time with real rows and no background scheduler."""

from pathlib import Path

import pytest

from app.core.models import Episode, Subscription
from app.core.processing_contracts import Analysis, Snapshot, TimedText, Transcript
from app.core.processor import Processor
from app.core.time_utils import now_utc
from app.infra.jobs import Claim


class ProcessorProbe(Processor):
    def episode(self, episode_id: int) -> Episode:
        result = self.ep_repo.get_by_id(episode_id)
        assert result is not None, f"Missing fixture episode {episode_id}"
        return result

    async def run_claim(self, claim: Claim) -> Episode:
        episode = self.episode(claim["id"])
        assert episode.subscription_id == claim["subscription_id"]
        sub = self.sub_repo.get_by_id(episode.subscription_id)
        assert sub is not None
        await self._process_episode_inner(episode, sub, claim)
        return self.episode(episode.id)

    def discard_attempt(self, episode_id: int, directory: Path) -> None:
        assert directory.is_dir()
        self._attempt_dir = directory
        self._cleanup_artifacts(self.episode(episode_id))

    def observe_cancellation(self, episode_id: int, directory: Path) -> None:
        self._attempt_dir = directory
        assert self._check_cancellation(self.episode(episode_id)) is False
        assert not self.job_repo.is_running_for_episode(episode_id)

    def finalize_episode_deletion(self, episode_id: int) -> None:
        """Apply the scheduler's deferred cleanup only after a worker relinquishes the episode."""
        assert self.episode(episode_id).status == "ignored"
        assert not self.job_repo.is_running_for_episode(episode_id)
        assert self._finalize_episode_deletion(episode_id) is not False


class TimelineProbe(ProcessorProbe):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root = root
        self._attempt_dir = root / "attempt"
        self._attempt_dir.mkdir()
        self.transcript_path = self._attempt_dir / "transcript.json"

    async def classify(
        self, transcript: Transcript, source: str, fingerprint: str, snapshot: Snapshot
    ) -> Analysis:
        return await self._classify_complete_timeline(
            Episode(
                id=1,
                subscription_id=1,
                guid="fixture",
                original_url="https://example.org/fixture",
                title="Episode",
                status="processing",
            ),
            Subscription(
                id=1,
                title="Show",
                feed_url="https://example.org/feed",
                is_active=True,
                created_at=now_utc(),
            ),
            transcript,
            source,
            fingerprint,
            snapshot,
            episode_root=self.root,
        )


def install_ad_fixture(processor: ProcessorProbe, monkeypatch: pytest.MonkeyPatch) -> None:
    def transcribe(*_args: object, **_kwargs: object) -> Transcript:
        return {
            "segments": [
                {"start": 0, "end": 1, "text": "hello"},
                {"start": 1, "end": 3, "text": "Ad"},
                {"start": 3, "end": 4, "text": "Closing"},
            ]
        }

    def classify(units: list[TimedText], *_args: object) -> Analysis:
        return fixture_analysis(units, 2)

    monkeypatch.setattr(processor.transcriber, "transcribe", transcribe)
    monkeypatch.setattr(processor.ad_detector, "classify_timeline", classify)


def fixture_analysis(units: list[TimedText], ad_id: int | None = None) -> Analysis:
    import json

    from app.core import timeline

    segments: list[dict[str, int | str]] = []
    for unit in units:
        assert "id" in unit
        index = unit["id"]
        segments.append(
            {
                "first_id": index,
                "last_id": index,
                "label": "Ad" if index == ad_id else "Content",
                "reason": "Fixture",
            }
        )
    response: dict[str, object] = {
        "segments": segments,
        "summary": "This episode includes discussion. It examines a topic.",
    }
    rows, summary = timeline.parse_response(json.dumps(response), units)
    return {
        "segments": rows,
        "summary": summary,
        "response": response,
        "provider": "gemini",
        "summary_error": None,
        "summary_retry_at": None,
        "schema_version": timeline.SCHEMA_VERSION,
        "prompt_version": timeline.PROMPT_VERSION,
        "output_mode": "json_schema",
        "model": "fixture",
    }
