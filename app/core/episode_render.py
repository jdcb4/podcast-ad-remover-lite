"""Build reports, edited audio and optional spoken introductions before publication."""

import asyncio
import json
import logging
import os
import subprocess
from datetime import datetime
from pathlib import Path

import aiofiles
import httpx

from app.core.ai_services import AdDetector, RateLimitError
from app.core.audio import AudioProcessor
from app.core.models import Episode, Subscription
from app.core.processing_contracts import Analysis, Cut, EditPolicy
from app.core.reports import render_ad_report
from app.core.resource_budget import require_scratch
from app.infra.repository import EpisodeRepository

logger = logging.getLogger(__name__)


class EpisodeRenderer:
    def __init__(
        self, repository: EpisodeRepository, detector: AdDetector, directory: Path, threads: int
    ) -> None:
        self.ep_repo = repository
        self.ad_detector = detector
        self.directory = directory
        self.threads = threads
        self.output = str(directory / "processed.mp3")

    async def reports(
        self, ep: Episode, analysis: Analysis, edit_policy: EditPolicy, transcript_path: str
    ) -> None:
        episode_dir = self.directory
        ad_segments = edit_policy["segments"]
        # Save Ad Report (JSON)
        report_path = os.path.join(episode_dir, "report.json")
        report_data: dict[str, object] = {
            "episode_id": ep.id,
            "guid": ep.guid,
            "segments": ad_segments,
            "transcript_path": transcript_path,
        }
        report_data.update(workflow="complete_timeline", analysis=analysis, edit_policy=edit_policy)
        async with aiofiles.open(report_path, "w", encoding="utf-8") as f:
            await f.write(json.dumps(report_data, indent=2))

        # Generate Human-Readable Report (HTML)
        human_report_path = os.path.join(episode_dir, "report.html")

        html_content = render_ad_report(ep, ad_segments, analysis=analysis, edit_policy=edit_policy)

        async with aiofiles.open(human_report_path, "w", encoding="utf-8") as f:
            await f.write(html_content)

        self.ep_repo.update_progress(
            ep.id, "removing_ads", 75, ad_report_path=report_path, report_path=human_report_path
        )

    async def edit(
        self, ep: Episode, input_path: str, ad_segments: list[Cut], analysis: Analysis, tones: bool
    ) -> None:
        output_path = self.output
        ffmpeg_threads = self.threads
        await asyncio.to_thread(
            require_scratch, ep.duration, await asyncio.to_thread(os.path.getsize, input_path)
        )
        logger.info("Rendering edited audio...")
        tone_options: dict[str, bool] = dict.fromkeys(("start", "middle", "end"), tones)
        audio_options = (
            {"warning_tones": tone_options}
            if any(tone_options[position] for position in ("start", "middle", "end"))
            else {}
        )

        await asyncio.to_thread(
            AudioProcessor.remove_segments,
            input_path,
            output_path,
            ad_segments,
            ffmpeg_threads=ffmpeg_threads,
            **audio_options,
        )
        logger.info(f"Saved cleaned audio to {output_path}")
        if retry_at := analysis.get("summary_retry_at"):
            raise RateLimitError(
                analysis["summary_error"] or "Summary rate limit",
                provider="gemini",
                retry_at=datetime.fromisoformat(retry_at),
            )

    async def _speech(self, text: str, filename: str, *, validate: bool = False) -> str | None:
        path = str(self.directory / filename)
        try:
            if validate:
                await self.ad_detector.validate_tts()
            await self.ad_detector.generate_audio(text, path)
            return path
        except RateLimitError as exc:
            if exc.retry_at is not None:
                raise
            logger.warning("Speech quota exhausted for %s", filename)
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            httpx.HTTPError,
        ) as exc:
            # Optional provider failures must not discard the already edited episode.
            logger.warning("Optional speech failed for %s (%s)", filename, type(exc).__name__)
        return None

    async def _summary(self, ep: Episode, sub: Subscription, analysis: Analysis) -> str | None:
        text = analysis["summary"]
        self.ep_repo.update_ai_summary(ep.id, text if sub.ai_rewrite_description else None)
        if not (sub.ai_rewrite_description or sub.ai_audio_summary):
            return None
        if not text:
            logger.warning("Combined summary unavailable for episode %s", ep.id)
            return None
        try:
            await asyncio.to_thread(
                (self.directory / "summary.txt").write_text, text, encoding="utf8"
            )
        except OSError as exc:
            logger.warning("Optional summary file could not be saved: %s", exc)
        if sub.ai_audio_summary:
            return await self._speech(text, "summary.mp3", validate=True)
        return None

    def prepend(self, clips: list[str]) -> None:
        # Commit only a fully assembled file. A partial concat must never replace clean audio.
        candidate = self.directory / "with-intros.mp3"
        try:
            AudioProcessor.concat_files(
                str(candidate), [*clips, self.output], ffmpeg_threads=self.threads
            )
            candidate.replace(self.output)
            for clip in clips:
                Path(clip).unlink(missing_ok=True)
        finally:
            candidate.unlink(missing_ok=True)

    async def introductions(self, ep: Episode, sub: Subscription, analysis: Analysis) -> None:
        self.ep_repo.update_progress(ep.id, "generating_intros", 90)
        clips: list[str] = []
        try:
            if sub.append_title_intro:
                logger.info("Generating Title Intro...")
                date_str = ep.pub_date.strftime("%B %d, %Y") if ep.pub_date else "recently"
                p_title = sub.title or "Podcast"
                e_title = ep.title or "Episode"
                intro_text = f"You're listening to {p_title} from {date_str}, {e_title}"
                title = await self._speech(intro_text, "title_intro.mp3")
                if title:
                    clips.append(title)
            summary = await self._summary(ep, sub, analysis)
            if summary:
                clips.append(summary)
            if clips:
                await asyncio.to_thread(self.prepend, clips)
        except RateLimitError:
            raise
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            httpx.HTTPError,
        ) as exc:
            # Preserve the clean episode if an optional enhancement cannot be assembled.
            logger.warning("Optional introductions failed (%s)", type(exc).__name__)
