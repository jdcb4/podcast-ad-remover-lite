import asyncio
import json
import logging
import os
import shutil
from pathlib import Path
from uuid import uuid4

import aiofiles

from app.core.ai_services import (
    AdDetector,
    PermanentProviderError,
    RateLimitError,
    Transcriber,
)
from app.core.artifacts import episode_directory, source_fingerprint
from app.core.audio import AudioProcessor, EmptyAudioResult
from app.core.config import settings
from app.core.models import Episode, Subscription
from app.core.notifications import (
    EVENT_BREAKING_ERROR,
    EVENT_EPISODE_DOWNLOAD,
    send_notification_async,
)
from app.core.provider_budget import ProviderBudgetExceeded
from app.core.resource_budget import require_scratch
from app.core.rss_gen import RSSGenerator
from app.core.sources import get_source_adapter
from app.core.time_utils import now_utc
from app.infra.repository import (
    EpisodeRepository,
    JobRepository,
    StaleAttempt,
)

logger = logging.getLogger(__name__)


def _resolve_snapshot(sub: Subscription, ep_dict: dict, global_settings: dict):
    from app.core import timeline

    snapshot = (
        json.loads(ep_dict["processing_snapshot"])
        if ep_dict.get("processing_snapshot")
        else timeline.make_snapshot(sub.model_dump(), global_settings)
    )
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("version") != 1
        or snapshot.get("workflow") not in timeline.WORKFLOWS
    ):
        raise PermanentProviderError(
            "Unknown queued processing workflow; requeue with supported settings"
        )
    complete_timeline = snapshot["workflow"] == "complete_timeline"
    if complete_timeline:
        if snapshot.get("schema_version") != timeline.SCHEMA_VERSION:
            raise PermanentProviderError(
                "Queued timeline schema is not supported by this application version"
            )
        sub = sub.model_copy(
            update={**snapshot["options"], "processing_workflow": "complete_timeline"}
        )

    return snapshot, sub


def _reuse_requested(ep: Episode) -> bool:
    reuse = False
    if ep.processing_flags:
        try:
            flags = json.loads(ep.processing_flags)
            reuse = isinstance(flags, dict) and bool(flags.get("skip_transcription"))
        except ValueError:
            logger.warning("Invalid processing flags for episode %s", ep.id)
    return reuse


class EpisodePipeline:
    """One attempt owns a fenced repository, its staged files and the publication decision."""

    def __init__(
        self,
        episodes: EpisodeRepository,
        jobs: JobRepository,
        transcriber: Transcriber,
        detector: AdDetector,
        rss: RSSGenerator,
    ) -> None:
        self.ep_repo = episodes
        self.job_repo = jobs
        self.transcriber = transcriber
        self.ad_detector = detector
        self.rss_gen = rss

    def _remove_file_if_exists(self, path: str, action: str) -> None:
        """Remove a single file and log failures without masking the original error."""
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError as e:
            logger.warning(f"Failed to remove {action} file {path}: {e}")

    def _extract_text(self, start: float, end: float, segments: list) -> str:
        """Extract text from transcript overlapping with the given time range."""
        text = []
        for seg in segments:
            if seg["start"] < end and seg["end"] > start:
                text.append(seg["text"])
        return " ".join(text).strip()

    async def _classify_complete_timeline(
        self, ep, sub, transcript, input_path, fingerprint, snapshot, *, episode_root: Path
    ):
        from app.core import timeline

        duration = await asyncio.to_thread(AudioProcessor.get_duration, input_path)
        self.ep_repo.pending_metadata["duration"] = round(duration)
        units, notes = timeline.prepare_timeline(transcript, duration)
        metadata = {
            "podcast_name": sub.title,
            "episode_title": ep.title,
            "publication_date": str(ep.pub_date) if ep.pub_date else None,
        }
        if settings.CLOUD_AUDIO:
            # Freeze this derived prompt in the same cache identity as the model.
            snapshot = {
                **snapshot,
                "prompt_version": snapshot["prompt_version"] + "-compact-1",
                "prompt": snapshot["prompt"]
                + (
                    "\nCheck the first and last IDs of every Ad or Promo against their neighbors. "
                    "End at the last pitch or offer. A return to editorial discussion, including "
                    "discussion of advertising, stays Content. Teasing the next segment of this "
                    "same episode stays Content. Do not label a teaser as a cross-promotion."
                ),
            }
        key = timeline.cache_key(fingerprint, transcript, duration, snapshot)
        cache_path = self._attempt_dir / "analysis-cache.json"
        cache_paths = [cache_path]
        # A reprocess may reuse classification only if the newly acquired source
        # and transcript still match. Dynamic ad insertion changes the fingerprint.
        if ep.ad_report_path:
            previous = Path(ep.ad_report_path).resolve().parent
            if previous.is_relative_to(episode_root.resolve()):
                cache_paths.append(previous / "analysis-cache.json")
        analysis = None
        for path in cache_paths:
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if cached["key"] != key:
                    continue
                candidate = cached["analysis"]
                rows, summary = timeline.parse_response(json.dumps(candidate["response"]), units)
                if summary is not None and not timeline.valid_summary(summary):
                    continue
                analysis = {**candidate, "segments": rows, "summary": summary}
                if summary is None:
                    summary, error = await asyncio.to_thread(
                        self.ad_detector.repair_cached_timeline_summary,
                        units,
                        duration,
                        metadata,
                        snapshot,
                    )
                    analysis.update(summary=summary, summary_error=error)
                    analysis["summary_retry_at"] = None
                    analysis["response"]["summary"] = summary
                break
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if analysis is None:
            analysis = await asyncio.to_thread(
                self.ad_detector.classify_timeline,
                units,
                duration,
                metadata,
                snapshot,
            )
        cache_path.write_text(json.dumps({"key": key, "analysis": analysis}), encoding="utf-8")
        analysis = {
            **analysis,
            "timeline": units,
            "normalization_notes": notes,
            "duration": duration,
            "source_fingerprint": fingerprint,
            "cache_key": key,
        }
        for row in analysis["segments"]:
            row["text"] = self._extract_text(row["start"], row["end"], transcript["segments"])
        return analysis

    async def _prepare_source(
        self, ep: Episode, sub: Subscription, claim, global_settings, *, reuse: bool
    ):
        from app.core.attempt_cache import read_transcript, restore_source

        episode_dir = str(self._attempt_dir)
        cached = None
        if claim.get("resume_directory"):
            cached = await asyncio.to_thread(
                restore_source, Path(claim["resume_directory"]), self._attempt_dir
            )
        if self.ep_repo.attempt:
            self.ep_repo.record_work_directory(ep.id, episode_dir)
        transcript = None
        candidate = self._attempt_dir / "transcript.json"
        if cached and candidate.is_file():
            transcript = await asyncio.to_thread(read_transcript, candidate)
        elif reuse and ep.transcript_path:
            transcript = await asyncio.to_thread(read_transcript, Path(ep.transcript_path))
        if cached:
            input_path = str(cached)
        else:
            if not self._check_cancellation(ep):
                return
            logger.info(f"Downloading {ep.title}...")
            source_adapter = get_source_adapter(sub.source_type)
            input_path = await source_adapter.download(
                ep.original_url,
                episode_dir,
                progress_callback=lambda percent: self.ep_repo.update_progress(
                    ep.id, "downloading", percent
                ),
                cancellation_callback=lambda: not self._check_cancellation(ep),
            )

            file_size_mb = os.path.getsize(input_path) / (1024 * 1024)
            logger.info(f"Download complete: {file_size_mb:.2f} MB")

        if settings.CLOUD_AUDIO:
            from app.core.mp3_frames import prepare

            try:
                await asyncio.to_thread(prepare, input_path)
            except ValueError as exc:
                raise PermanentProviderError(str(exc)) from exc
        fingerprint = await asyncio.to_thread(source_fingerprint, input_path)
        if transcript and settings.CLOUD_AUDIO and not reuse:
            from app.core.cloud_stt import identity

            provenance = transcript.get("_source", {}) if isinstance(transcript, dict) else {}
            if provenance.get("sha256") != fingerprint or any(
                provenance.get(k) != v for k, v in identity(global_settings).items()
            ):
                transcript = None
        self.ep_repo.update_source_media_path(ep.id, input_path)
        (self._attempt_dir / "cache.json").write_text(
            json.dumps({"source_file": Path(input_path).name, "sha256": fingerprint}),
            encoding="utf-8",
        )

        await asyncio.to_thread(require_scratch, ep.duration, os.path.getsize(input_path))
        return input_path, fingerprint, transcript

    async def _transcribe(self, ep: Episode, input_path: str, fingerprint: str, global_settings):
        from time import monotonic

        self.ep_repo.update_progress(ep.id, "transcribing", 0)

        start_time = monotonic()
        logger.info(f"Starting transcription for {ep.title}...")

        # Shared state for callback to check
        cancellation_state = {"last_check": monotonic(), "is_cancelled": False}

        def transcribe_progress(current, total):
            def format_time(seconds):
                m, s = divmod(int(seconds), 60)
                h, m = divmod(m, 60)
                if h > 0:
                    return f"{h}:{m:02d}:{s:02d}"
                return f"{m}:{s:02d}"

            # Check for cancellation every 2 seconds
            if (monotonic() - cancellation_state["last_check"]) > 2.0:
                cancellation_state["last_check"] = monotonic()
                # We need to check DB status.
                # Since this runs in a thread, we use a new connection or the repo method if it handles it.
                # Repo methods open fresh connections so they are thread-safe.
                status = self.ep_repo.get_status(ep.id)
                if status != "processing":
                    cancellation_state["is_cancelled"] = True
                    raise Exception("CancelledByUser")

            percent = int((current / total) * 100) if total > 0 else 0

            remaining_str = ""
            if current > 0 and total > 0:
                elapsed = monotonic() - start_time
                if elapsed > 5:  # Give it a few seconds to stabilize
                    speed = current / elapsed
                    remaining_secs = (total - current) / speed
                    remaining_str = f", ~{format_time(remaining_secs)} left"

            step = f"transcribing ({format_time(current)} / {format_time(total)}{remaining_str})"
            self.ep_repo.update_progress(ep.id, step, percent)

        try:
            if settings.CLOUD_AUDIO:
                from app.core.cloud_stt import transcribe

                transcript = await asyncio.to_thread(
                    transcribe,
                    input_path,
                    global_settings,
                    transcribe_progress,
                    fingerprint=fingerprint,
                )
            else:
                transcript = await asyncio.to_thread(
                    self.transcriber.transcribe, input_path, progress_callback=transcribe_progress
                )
        except Exception as e:
            # Catch cancellation exception from thread
            if "CancelledByUser" in str(e) or cancellation_state["is_cancelled"]:
                logger.warning(f"Transcription cancelled for {ep.title}")
                self._acknowledge_cancellation(ep)
                return  # Stop processing this episode
            raise

        if not self._check_cancellation(ep):
            return  # Check after transcribe

        # Double check state
        if cancellation_state["is_cancelled"]:
            self._acknowledge_cancellation(ep)
            return

        duration = monotonic() - start_time
        self.ep_repo.transcription_seconds = duration
        logger.info(f"Transcription complete in {duration:.1f}s")

        execution = transcript.pop("_execution", {"device": "cpu", "compute_type": "float32"})
        if not settings.CLOUD_AUDIO:
            execution.setdefault(
                "whisper_model", global_settings.get("whisper_model", settings.WHISPER_MODEL)
            )
        transcript["_source"] = {"sha256": fingerprint, **execution}
        return transcript

    async def _publish_audio(
        self, ep: Episode, sub: Subscription, input_path: str, output_path: str
    ) -> None:
        # Validate before committing the active pointer. Files keep their immutable
        # attempt directory name, so old podcast-client URLs remain available.
        output_duration = await asyncio.to_thread(AudioProcessor.get_duration, output_path)
        if output_duration <= 0:
            raise RuntimeError("Processed audio failed duration validation")
        self.ep_repo.pending_metadata["output_duration"] = output_duration
        if ep.local_filename:
            self.ep_repo.pending_metadata["published_guid"] = f"{ep.guid}#revision-{uuid4().hex}"
        file_size = os.path.getsize(output_path)
        from app.core.media_storage import key_for, remove_original, stage_publication
        from app.core.media_storage import lock as media_lock

        separate_media = await asyncio.to_thread(stage_publication, output_path)
        # Preserve the previous committed revision before replacing its DB pointer.
        # This also repairs a marker missed by a crash just after the prior commit.
        if ep.local_filename:
            previous_dir = Path(ep.local_filename).parent
            if previous_dir.name.startswith("attempt-") and previous_dir.is_relative_to(
                Path(settings.PODCASTS_DIR)
            ):
                (previous_dir / "published.json").write_text(
                    json.dumps({"episode_id": ep.id}), encoding="utf-8"
                )
        self.ep_repo.update_status(ep.id, "completed", filename=output_path, file_size=file_size)
        # The DB pointer protects a newly committed attempt if marker writing fails.
        try:
            (self._attempt_dir / "published.json").write_text(
                json.dumps({"episode_id": ep.id}), encoding="utf-8"
            )
        except OSError as exc:
            logger.warning("Published revision marker could not be written: %s", exc)
        self._attempt_dir = None  # Published files are never cancellation cleanup.
        self._remove_file_if_exists(input_path, "source audio")
        if separate_media:
            # A cleanup error must not turn an already committed episode into a failed job.
            try:

                def cleanup_local_output():
                    with media_lock():
                        remove_original(key_for(output_path))

                await asyncio.to_thread(cleanup_local_output)
            except Exception as exc:
                logger.warning("Published audio retained locally pending storage cleanup: %s", exc)
        # Feed publication has its own durable retry flag; failure keeps audio.
        await self.publish_pending_feeds()

        logger.info(f"Successfully processed {ep.title}")
        await send_notification_async(
            EVENT_EPISODE_DOWNLOAD,
            "Episode available",
            f"{ep.title} from {sub.title} finished processing and is available in the feed.",
            severity="success",
        )

    async def _process_episode_inner(self, ep: Episode, sub: Subscription, ep_dict: dict):
        from app.core.episode_render import EpisodeRenderer

        logger.info(f"Processing {ep.title}...")
        from app.core.utils import get_global_settings

        global_settings = get_global_settings()
        ffmpeg_threads = int(global_settings.get("ffmpeg_threads") or 0)

        try:
            from app.core import timeline

            snapshot, sub = _resolve_snapshot(sub, ep_dict, global_settings)
            self.ep_repo.update_progress(ep.id, "Actively Processing", 0)

            if not self._check_cancellation(ep):
                return

            self.ep_repo.update_progress(ep.id, "processing", 10)

            reuse = _reuse_requested(ep)
            episode_root = episode_directory(sub.slug, ep.id)
            self._attempt_dir = episode_root / ("attempt-" + uuid4().hex)
            self._attempt_dir.mkdir(parents=True, exist_ok=False)
            source = await self._prepare_source(ep, sub, ep_dict, global_settings, reuse=reuse)
            if source is None:
                return
            input_path, fingerprint, transcript = source
            fresh = not transcript
            if fresh:
                transcript = await self._transcribe(ep, input_path, fingerprint, global_settings)
                if transcript is None:
                    return
            transcript_path = str(self._attempt_dir / "transcript.json")
            async with aiofiles.open(transcript_path, "w", encoding="utf-8") as handle:
                await handle.write(json.dumps(transcript))
            if fresh and settings.CLOUD_AUDIO:
                (self._attempt_dir / "stt-cache.json").unlink(missing_ok=True)
            self.ep_repo.update_progress(
                ep.id, "detecting_ads", 50, transcript_path=transcript_path
            )

            if not self._check_cancellation(ep):
                return

            # Classify the complete timeline, then deterministically choose cuts.
            analysis = await self._classify_complete_timeline(
                ep, sub, transcript, input_path, fingerprint, snapshot, episode_root=episode_root
            )
            if not self._check_cancellation(ep):
                return
            edit_policy = timeline.apply_preferences(analysis["segments"], snapshot["options"])
            ad_segments = edit_policy["segments"]

            # Enrich with Text
            for s in ad_segments:
                s["text"] = self._extract_text(s["start"], s["end"], transcript["segments"])

            renderer = EpisodeRenderer(
                self.ep_repo, self.ad_detector, self._attempt_dir, ffmpeg_threads
            )
            await renderer.reports(ep, analysis, edit_policy, transcript_path)
            if not self._check_cancellation(ep):
                return
            await renderer.edit(
                ep, input_path, ad_segments, analysis, bool(global_settings.get("cut_tone_enabled"))
            )
            if not self._check_cancellation(ep):
                return
            await renderer.introductions(ep, sub, analysis)
            if self._check_cancellation(ep):
                await self._publish_audio(ep, sub, input_path, renderer.output)
        except EmptyAudioResult as e:
            if self.ep_repo.owns_attempt(ep.id):
                self.ep_repo.mark_non_episode(ep.id, str(e))
                await self.publish_pending_feeds()
                self._cleanup_artifacts(ep)
            else:
                self._acknowledge_cancellation(ep)
            return
        except StaleAttempt:
            self._acknowledge_cancellation(ep)
            return
        except (PermanentProviderError, ProviderBudgetExceeded) as e:
            if self.ep_repo.owns_attempt(ep.id):
                self.ep_repo.update_status(ep.id, "failed", error=str(e))
            else:
                self._acknowledge_cancellation(ep)
            return
        except RateLimitError as e:
            if not self.ep_repo.owns_attempt(ep.id):
                logger.info(f"Discarding rate-limit result for cancelled episode {ep.id}")
                self._acknowledge_cancellation(ep)
                return
            # Special handling for API rate limits - wait until quota resets
            logger.warning(f"Rate limit hit for episode {ep.id}: {e}")
            next_retry = e.get_next_retry_time()
            retry_time_str = next_retry.strftime("%Y-%m-%d %H:%M:%S UTC")
            logger.info(
                f"Episode {ep.title} placed on hold until API quota resets at {retry_time_str}"
            )
            self.ep_repo.update_rate_limited(ep.id, next_retry, str(e))

        except Exception as e:
            await self._handle_failure(ep, sub, ep_dict, e)

    async def _handle_failure(
        self, ep: Episode, sub: Subscription, ep_dict: dict, e: Exception
    ) -> None:
        if not self.ep_repo.owns_attempt(ep.id):
            logger.info(f"Episode {ep.id} stopped because cancellation was requested")
            self._acknowledge_cancellation(ep)
            return

        logger.error(f"Failed to process episode {ep.id}: {e}")

        # Check if this might be a rate limit we didn't catch
        error_str = str(e).lower()
        rate_limit_patterns = [
            "resource_exhausted",
            "quota",
            "rate limit",
            "429",
            "too many requests",
        ]
        if any(pattern in error_str for pattern in rate_limit_patterns):
            # Treat as rate limit
            logger.warning(f"Detected possible rate limit in error: {e}")
            rate_error = RateLimitError(str(e), is_daily_limit=False, provider="unknown")
            next_retry = rate_error.get_next_retry_time()
            self.ep_repo.update_rate_limited(ep.id, next_retry, str(e))
            return

        # Regular Retry Logic
        retry_count = ep_dict.get("retry_count", 0) + 1
        retry_delays_minutes = (5, 10, 20, 40, 80, 180)
        if retry_count <= len(retry_delays_minutes):
            # Preserve the existing backoff, then allow one final retry three hours later.
            delay_minutes = retry_delays_minutes[retry_count - 1]
            from datetime import timedelta

            next_retry = now_utc() + timedelta(minutes=delay_minutes)

            logger.info(
                f"Scheduling retry {retry_count}/{len(retry_delays_minutes)} for {ep.title} in {delay_minutes} minutes"
            )
            self.ep_repo.update_retry(ep.id, retry_count, next_retry, str(e))
        else:
            logger.error(f"Max retries reached for {ep.title}")
            self.ep_repo.update_status(ep.id, "failed", error=str(e))
            await send_notification_async(
                EVENT_BREAKING_ERROR,
                "Episode processing failed",
                f"{ep.title} from {sub.title} failed after all retry attempts: {e}",
                severity="error",
            )

    def _check_cancellation(self, ep: Episode) -> bool:
        """
        Check if episode status in DB matches 'processing'.
        If it changed (e.g. to 'unprocessed'), abort and cleanup.
        Returns: True (Continue), False (Abort)
        """
        current_status = self.ep_repo.get_status(ep.id)
        if not self.ep_repo.owns_attempt(ep.id):
            logger.warning(
                f"Processing cancelled for {ep.title} (Status changed to {current_status})"
            )
            self._acknowledge_cancellation(ep)
            return False
        return True

    def _acknowledge_cancellation(self, ep: Episode) -> None:
        self._cleanup_artifacts(ep)
        if self.ep_repo.attempt:
            self.job_repo.acknowledge(*self.ep_repo.attempt)

    def _cleanup_artifacts(self, ep: Episode):
        """Only discard this attempt's staging files, never a published revision."""
        directory = getattr(self, "_attempt_dir", None)
        if directory is None:
            return
        root = Path(settings.PODCASTS_DIR).resolve()
        resolved = directory.resolve()
        if (
            directory == resolved
            and resolved.is_relative_to(root)
            and len(resolved.relative_to(root).parts) == 3
            and resolved.name.startswith("attempt-")
        ):
            from app.core.media_storage import delete_media
            from app.core.media_storage import lock as media_lock
            from app.infra.database import get_db_connection

            with media_lock(), get_db_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                published = conn.execute(
                    "SELECT 1 FROM episodes WHERE local_filename=?",
                    (str(resolved / "processed.mp3"),),
                ).fetchone()
                if published:
                    return
                delete_media(resolved.relative_to(root).as_posix(), conn, cancelled_attempt=True)
                conn.commit()
            shutil.rmtree(resolved, ignore_errors=False)
            self._attempt_dir = None

    async def publish_pending_feeds(self):
        from app.infra.database import get_db_connection

        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT id, subscription_id, local_filename FROM episodes WHERE publication_pending=1"
            ).fetchall()
        for row in rows:
            try:
                await asyncio.to_thread(self.rss_gen.generate_feed, row["subscription_id"])
                await asyncio.to_thread(self.rss_gen.generate_unified_feed)
                with get_db_connection() as conn:
                    conn.execute(
                        "UPDATE episodes SET publication_pending=0 WHERE id=? AND local_filename IS ?",
                        (row["id"], row["local_filename"]),
                    )
                    conn.commit()
            except Exception:
                logger.exception(
                    "Feed publication pending for episode %s; audio retained", row["id"]
                )
