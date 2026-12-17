import asyncio
import copy
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

from app.core.ai_services import (
    AdDetector,
    Transcriber,
)
from app.core.artifacts import episode_directory, legacy_directory
from app.core.config import settings
from app.core.models import Episode
from app.core.notifications import (
    EVENT_BREAKING_ERROR,
    send_notification_async,
)
from app.core.provider_budget import current_claim
from app.core.rss_gen import RSSGenerator
from app.core.sources import get_source_adapter
from app.core.time_utils import now_utc
from app.infra.repository import (
    EpisodeRepository,
    JobRepository,
    SubscriptionRepository,
)

logger = logging.getLogger(__name__)

from app.core.episode_pipeline import EpisodePipeline


class Processor(EpisodePipeline):
    _manual_processor = None
    DELETION_ACK_TIMEOUT_SECONDS = 10.0
    DELETION_POLL_INTERVAL_SECONDS = 0.1

    def __init__(self):
        # Web handlers construct their own Processor even in a single interpreter.
        self._is_background_worker = False
        self._stopping = False
        self._active_task_ids = set()
        self._queue_lock = asyncio.Lock()
        self.sub_repo = SubscriptionRepository()
        super().__init__(
            EpisodeRepository(), JobRepository(), Transcriber(), AdDetector(), RSSGenerator()
        )
        self._tasks: set[asyncio.Task[None]] = set()

    def _schedule(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _remove_episode_directory(self, episode_dir: str, action: str, conn=None) -> bool:
        """Remove an episode directory only if it is contained by PODCASTS_DIR."""
        requested = Path(episode_dir).absolute()
        target = requested.resolve()
        podcasts_root = Path(settings.PODCASTS_DIR).resolve()

        try:
            relative = target.relative_to(podcasts_root)
        except ValueError:
            logger.error(f"Refusing to {action} outside podcast storage: {target}")
            return False

        if len(relative.parts) != 2 or requested != target:
            logger.error("Refusing to %s an aliased or non-episode path: %s", action, requested)
            return False

        from app.core.media_storage import delete_media

        if conn is None:
            from app.infra.database import get_db_connection

            with get_db_connection() as db:
                db.execute("BEGIN IMMEDIATE")
                delete_media(relative.as_posix(), db)
                db.commit()
        else:
            delete_media(relative.as_posix(), conn)
        if not target.exists():
            return True
        if not target.is_dir():
            logger.warning(f"Refusing to {action} non-directory episode path: {target}")
            return False

        shutil.rmtree(target)
        logger.info(f"{action.capitalize()} episode directory: {target}")
        return True

    def _remove_subscription_directory(self, subscription_slug: str) -> bool:
        """Idempotently remove one subscription directory within podcast storage."""
        podcasts_root = Path(settings.PODCASTS_DIR).resolve()
        target = (podcasts_root / subscription_slug).resolve()
        try:
            relative = target.relative_to(podcasts_root)
        except ValueError:
            logger.error(f"Refusing to delete subscription outside podcast storage: {target}")
            return False
        if len(relative.parts) != 1 or (podcasts_root / subscription_slug).absolute() != target:
            logger.error(f"Refusing to delete podcast storage root: {target}")
            return False
        from app.core.media_storage import delete_media
        from app.infra.database import get_db_connection

        with get_db_connection() as db:
            db.execute("BEGIN IMMEDIATE")
            delete_media(relative.as_posix(), db)
            db.commit()
        if not target.exists():
            return True
        if not target.is_dir():
            logger.warning(f"Refusing to delete non-directory subscription path: {target}")
            return False
        shutil.rmtree(target)
        logger.info(f"Deleted subscription directory: {target}")
        return True

    def _remove_subscription_feed(self, subscription_slug: str) -> bool:
        """Idempotently remove one generated feed within the configured feed directory."""
        feeds_root = Path(settings.FEEDS_DIR).resolve()
        target = (feeds_root / f"{subscription_slug}.xml").resolve()
        try:
            relative = target.relative_to(feeds_root)
        except ValueError:
            logger.error(f"Refusing to delete subscription feed outside feed storage: {target}")
            return False
        if not relative.parts:
            logger.error(f"Refusing to delete feed storage root: {target}")
            return False
        if not target.exists():
            return True
        if not target.is_file():
            logger.warning(f"Refusing to delete non-file subscription feed path: {target}")
            return False
        target.unlink()
        logger.info(f"Deleted subscription feed: {target}")
        return True

    def _cleanup_stale_temporary_files(self, max_age_hours: int = 24) -> int:
        """Remove stale processor temp files that are safe to recreate."""
        podcasts_root = Path(settings.PODCASTS_DIR).resolve()
        if not podcasts_root.exists():
            return 0

        cutoff = datetime.now().timestamp() - (max_age_hours * 60 * 60)
        removed = 0
        for path in podcasts_root.rglob("*"):
            if not path.is_file():
                continue
            if not (path.name.endswith(".part") or path.name.endswith(".tmp.mp3")):
                continue
            try:
                path.relative_to(podcasts_root)
                if path.stat().st_mtime >= cutoff:
                    continue
                path.unlink()
                removed += 1
            except OSError as e:
                logger.warning(f"Failed to remove stale temporary file {path}: {e}")
            except ValueError:
                logger.warning(f"Refusing to remove temporary file outside podcast storage: {path}")
        return removed

    async def check_feeds(self, subscription_id: int = None, limit: int = 5):
        """Check subscriptions for new episodes."""
        from app.core.utils import get_global_settings

        if subscription_id:
            sub = self.sub_repo.get_by_id(subscription_id)
            subs = [sub] if sub else []
        else:
            subs = self.sub_repo.get_all()

        for sub in subs:
            if get_global_settings().get("processing_paused") or sub.processing_paused:
                continue
            try:
                source_type = getattr(sub, "source_type", "rss")
                if not isinstance(source_type, str):
                    source_type = "rss"
                if source_type != "rss":
                    continue
                source_adapter = get_source_adapter(source_type)
                actual_limit = sub.retention_limit if sub.retention_limit is not None else limit
                # Use subscription limit if set, else default.
                # Limit of 0 is valid (means skip initial downloads)
                logger.info(
                    f"Checking {sub.title} (Sub Limit: {sub.retention_limit}, Ref Limit: {limit}, Final Limit: {actual_limit})..."
                )

                # Fetch ALL episodes
                discovery = await source_adapter.discover(source_type, sub.feed_url)
                episodes = discovery.entries

                for i, ep_data in enumerate(episodes):
                    ep_data["subscription_id"] = sub.id
                    ep_data["_source_feed_url"] = sub.feed_url

                    # Determine status based on limit
                    should_be_pending = i < actual_limit

                    if should_be_pending:
                        ep_data["status"] = "pending"
                    else:
                        ep_data["status"] = "unprocessed"

                    # Try to create. If exists, it returns False.
                    if self.ep_repo.create_or_ignore(ep_data):
                        if should_be_pending:
                            logger.info(f"New episode queued: {ep_data['title']}")
                    else:
                        # Episode exists. Backfill if needed.
                        # If we want it pending, and it's currently unprocessed (or failed), retry it.
                        if should_be_pending:
                            self.ep_repo.update_status_by_guid(
                                sub.id,
                                ep_data["guid"],
                                "pending",
                                condition_status="unprocessed",
                                expected_feed_url=sub.feed_url,
                            )
                self.sub_repo.record_check_success(sub.id)
            except Exception as e:
                logger.error("Error checking feed for podcast %s (%s)", sub.id, type(e).__name__)
                self.sub_repo.record_check_error(
                    sub.id, "Feed check failed; check the source URL and availability."
                )

    async def delete_episode(self, episode_id: int, *, automatic: bool = False):
        """Ignore an episode, wait for its worker, then remove artifacts safely."""
        ep = await asyncio.to_thread(self.ep_repo.get_by_id, episode_id)
        if not ep:
            return False

        # Get subscription for slug
        sub = await asyncio.to_thread(self.sub_repo.get_by_id, ep.subscription_id)
        if not sub:
            return False

        if not await asyncio.to_thread(
            self.ep_repo.request_deletion, episode_id, automatic=automatic
        ):
            return False

        deadline = asyncio.get_running_loop().time() + self.DELETION_ACK_TIMEOUT_SECONDS
        while await asyncio.to_thread(self.job_repo.is_running_for_episode, episode_id):
            if asyncio.get_running_loop().time() >= deadline:
                logger.warning(
                    f"Timed out waiting for episode {episode_id} worker cancellation; "
                    "the worker will clean up at its next checkpoint"
                )
                break
            await asyncio.sleep(self.DELETION_POLL_INTERVAL_SECONDS)

        if not await asyncio.to_thread(self.job_repo.is_running_for_episode, episode_id):
            await asyncio.to_thread(self._finalize_episode_deletion, episode_id)

        await asyncio.to_thread(self.rss_gen.generate_feed, sub.id)
        await asyncio.to_thread(self.rss_gen.generate_unified_feed)
        return True

    def _finalize_episode_deletion(self, episode_id: int):
        from app.core.media_storage import StorageUnavailable

        try:
            return self._finalize_episode_deletion_when_available(episode_id)
        except StorageUnavailable as exc:
            logger.info(
                "Episode %s cleanup deferred until storage is available: %s", episode_id, exc
            )
            return False

    def _finalize_episode_deletion_when_available(self, episode_id: int):
        from app.infra.database import get_db_connection

        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT e.*, s.slug FROM episodes e JOIN subscriptions s ON s.id=e.subscription_id WHERE e.id=? AND e.status='ignored'",
                (episode_id,),
            ).fetchone()
            running = conn.execute(
                "SELECT 1 FROM jobs WHERE episode_id=? AND status='running'", (episode_id,)
            ).fetchone()
            if not row or running or row["processing_step"] == "skipped/non-episode":
                return
            self._remove_episode_directory(
                str(episode_directory(row["slug"], episode_id)), "delete", conn
            )
            legacy = legacy_directory(row["slug"], row["guid"])
            # Legacy GUID sanitization was lossy. Never delete a directory another
            # episode could be using, even when this episode was explicitly deleted.
            if legacy:
                others = conn.execute(
                    "SELECT guid FROM episodes WHERE subscription_id=? AND id!=?",
                    (row["subscription_id"], episode_id),
                ).fetchall()
                if not any(
                    legacy_directory(row["slug"], other["guid"]) == legacy for other in others
                ):
                    self._remove_episode_directory(str(legacy), "delete", conn)
            conn.execute(
                "UPDATE episodes SET processing_step='deleted', file_size=0, publication_pending=1 WHERE id=?",
                (episode_id,),
            )
            conn.commit()

    def _finalize_subscription_deletion(self, subscription_id: int) -> str:
        """Run one claimed, retryable subscription cleanup outside the web event loop."""
        sub = self.sub_repo.claim_deletion_cleanup(subscription_id)
        if not sub:
            return "deletion_pending"

        try:
            if not self._remove_subscription_directory(sub["slug"]):
                raise RuntimeError("subscription directory failed path-containment validation")
            if not self._remove_subscription_feed(sub["slug"]):
                raise RuntimeError("subscription feed failed path-containment validation")
            from app.core.artwork import ArtworkWatermarker

            ArtworkWatermarker().clear(subscription_id)
            self.rss_gen.generate_unified_feed()
            self.sub_repo.delete(subscription_id)
            logger.info(f"Completed deletion of subscription {subscription_id} ({sub['title']})")
            return "deleted"
        except Exception as e:
            logger.error(f"Subscription {subscription_id} cleanup failed and will be retried: {e}")
            self.sub_repo.mark_deletion_failed(subscription_id, str(e))
            return "deletion_pending"

    async def delete_subscription(self, subscription_id: int) -> str:
        """Atomically cancel a subscription, wait briefly for workers, and clean it up."""
        sub = await asyncio.to_thread(self.sub_repo.begin_deletion, subscription_id)
        if not sub:
            return "deleted"

        deadline = asyncio.get_running_loop().time() + self.DELETION_ACK_TIMEOUT_SECONDS
        while await asyncio.to_thread(self.sub_repo.count_running_deletion_jobs, subscription_id):
            if asyncio.get_running_loop().time() >= deadline:
                logger.warning(
                    f"Subscription {subscription_id} deletion is pending worker acknowledgement; "
                    "cleanup will be retried by the processor loop"
                )
                return "deletion_pending"
            await asyncio.sleep(self.DELETION_POLL_INTERVAL_SECONDS)

        return await asyncio.to_thread(self._finalize_subscription_deletion, subscription_id)

    async def finalize_pending_subscription_deletions(self) -> int:
        """Retry safe cleanup for deletions whose workers have exited."""
        subscription_ids = await asyncio.to_thread(self.sub_repo.list_pending_deletions)
        completed = 0
        for subscription_id in subscription_ids:
            if await asyncio.to_thread(self.sub_repo.count_running_deletion_jobs, subscription_id):
                continue
            result = await asyncio.to_thread(self._finalize_subscription_deletion, subscription_id)
            if result == "deleted":
                completed += 1
        return completed

    async def version_episode(self, episode_id: int):
        """Reprocessing keeps the published GUID and paths until successful replacement."""
        return self.ep_repo.get_by_id(episode_id) is not None

    async def regenerate_all_feeds(self):
        """Regenerate all RSS feeds to ensure they use current base URL."""
        logger.info("Regenerating all RSS feeds...")
        try:
            subs = self.sub_repo.get_all()
            for sub in subs:
                self.rss_gen.generate_feed(sub.id)
            self.rss_gen.generate_unified_feed()
            logger.info(f"Successfully regenerated {len(subs) + 1} feeds.")
        except Exception as e:
            logger.error(f"Failed to regenerate feeds: {e}")

    async def process_queue(self):
        """Process pending episodes concurrently up to the configured limit."""
        if self._stopping or (settings.PROCESSOR_ENABLED and not self._is_background_worker):
            return
        if not settings.PROCESSOR_ENABLED and Processor._manual_processor is None:
            Processor._manual_processor = self
        if not settings.PROCESSOR_ENABLED and Processor._manual_processor is not self:
            return await Processor._manual_processor.process_queue()
        # Use lock to prevent race conditions from multiple callers WITHIN this process
        async with self._queue_lock:
            # 1. Fetch limit from settings
            from app.core.utils import get_global_settings

            db_settings = get_global_settings()
            limit = db_settings.get("concurrent_downloads", 2)
            if not limit or limit < 1:
                limit = 2
            if settings.CLOUD_AUDIO:
                from app.core.provider_settings import credential

                if not credential(db_settings.get("stt_provider", "openrouter"), db_settings):
                    return
                limit = 1

            repaired_jobs = self.job_repo.repair_missing_active_jobs()
            if repaired_jobs:
                logger.warning(
                    f"Recreated {repaired_jobs} missing processing job(s) for queued episode(s)"
                )

            recovered_jobs = self.job_repo.recover_stale_running()
            if recovered_jobs:
                logger.warning(f"Recovered or cleared {recovered_jobs} stalled processing job(s)")

            # 2. Check if we have room using DATABASE count (cross-process safe)
            currently_processing = self.job_repo.count_running()
            if currently_processing >= limit:
                return

            # 3. Claim jobs in one SQLite transaction, then launch them.
            capacity = limit - currently_processing
            claimed = self.job_repo.claim_due(capacity, max_running=limit)
            if not claimed:
                return

            for ep_dict in claimed:
                ep_id = ep_dict["id"]

                # Skip if already in our in-process tracking (for this process)
                if ep_id in self._active_task_ids:
                    continue

                # Add to in-process set and launch
                self._active_task_ids.add(ep_id)

                # Start background task
                self._schedule(self._process_single_episode_task(ep_dict))

    async def _process_single_episode_task(self, ep_dict: dict):
        """Wrapper to manage active task state and call the actual processor."""
        ep_id = ep_dict["id"]
        try:
            # Re-validate episode and subscription
            ep = Episode.model_validate(ep_dict)
            sub = self.sub_repo.get_by_id(ep.subscription_id)
            if not sub:
                logger.error(f"Subscription {ep.subscription_id} not found for episode {ep.id}")
                self.job_repo.fail_running_for_episode(ep_id, "Subscription not found")
                await send_notification_async(
                    EVENT_BREAKING_ERROR,
                    "Episode processing failed",
                    f"Episode {ep.id} could not be processed because its podcast no longer exists.",
                    severity="error",
                )
                return
            if not sub.is_active or sub.deletion_status is not None:
                logger.info(f"Skipping episode {ep.id}; subscription deletion is in progress")
                self.job_repo.cancel_active_for_episode(ep_id)
                return

            # Actually run the processing
            worker = copy.copy(self)
            worker.ad_detector = copy.copy(self.ad_detector)
            worker.ep_repo = EpisodeRepository(attempt=(ep_dict["job_id"], ep_dict["claim_token"]))
            heartbeat = asyncio.create_task(self._heartbeat_claim(ep_dict))
            budget_token = current_claim.set((ep_dict["job_id"], ep_dict["claim_token"]))
            try:
                await worker._process_episode_inner(ep, sub, ep_dict)
            finally:
                current_claim.reset(budget_token)
                heartbeat.cancel()
                try:
                    await heartbeat
                except asyncio.CancelledError:
                    pass

        except Exception as e:
            logger.error(f"Fatal error in episode task {ep_id}: {e}")
            await send_notification_async(
                EVENT_BREAKING_ERROR,
                "Episode task crashed",
                f"Episode task {ep_id} crashed before it could finish: {e}",
                severity="error",
            )
        finally:
            self.job_repo.acknowledge(ep_dict["job_id"], ep_dict["claim_token"])
            await asyncio.to_thread(self._finalize_episode_deletion, ep_id)
            # Ensure ID is removed from active set
            self._active_task_ids.discard(ep_id)
            try:
                from app.core.utils import get_global_settings

                global_settings = get_global_settings()
                if (
                    not self._active_task_ids
                    and global_settings.get("unload_whisper_after_job")
                    and self.job_repo.count_claimable() == 0
                ):
                    self.transcriber.unload_model()
            except Exception as e:
                logger.warning(f"Failed to unload Whisper model after job: {e}")
            # Proactively check queue again after finishing to keep pipeline full
            if not self._stopping:
                self._schedule(self.process_queue())

    async def _heartbeat_claim(self, claim):
        while True:
            await asyncio.to_thread(self.job_repo.heartbeat, claim["job_id"], claim["claim_token"])
            await asyncio.sleep(20)

    def _cleanup_abandoned_attempts(self, max_age_hours=48):
        from app.infra.database import get_db_connection

        with get_db_connection() as conn:
            protected = {
                Path(row[0]).resolve()
                for row in conn.execute(
                    "SELECT work_directory FROM jobs WHERE status IN ('running','queued','retry_scheduled','rate_limited') AND work_directory IS NOT NULL"
                )
            }
            protected.update(
                Path(row[0]).resolve().parent
                for row in conn.execute(
                    "SELECT local_filename FROM episodes WHERE local_filename IS NOT NULL"
                )
            )
        root = Path(settings.PODCASTS_DIR).resolve()
        cutoff = datetime.now().timestamp() - max_age_hours * 3600
        for directory in root.glob("*/episode-*/attempt-*"):
            if (
                directory.resolve() != directory
                or not directory.is_dir()
                or directory in protected
                or (directory / "published.json").exists()
            ):
                continue
            if directory.stat().st_mtime < cutoff:
                shutil.rmtree(directory)

    async def cleanup_old_logs(self):
        """Clean up old login-attempt rows; log files are handled by rotation."""
        from datetime import timedelta

        from app.infra.database import get_db_connection

        try:
            await asyncio.to_thread(self._cleanup_abandoned_attempts)
            # Clean up login_attempts table
            thirty_days_ago = (now_utc() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
            with get_db_connection() as conn:
                result = conn.execute(
                    "DELETE FROM login_attempts WHERE timestamp < ?", (thirty_days_ago,)
                )
                if result.rowcount > 0:
                    logger.info(f"Cleaned up {result.rowcount} old login attempts")
                conn.commit()

            # Clean up empty episode folders
            try:
                removed_temp_files = self._cleanup_stale_temporary_files()
                if removed_temp_files > 0:
                    logger.info(f"Cleaned up {removed_temp_files} stale temporary processor files")

                podcasts_dir = os.path.join(settings.DATA_DIR, "podcasts")
                if os.path.exists(podcasts_dir):
                    deleted_folders = 0
                    for subscription_folder in os.listdir(podcasts_dir):
                        sub_path = os.path.join(podcasts_dir, subscription_folder)
                        if not os.path.isdir(sub_path):
                            continue

                        for episode_folder in os.listdir(sub_path):
                            ep_path = os.path.join(sub_path, episode_folder)
                            if not os.path.isdir(ep_path):
                                continue

                            # Check if folder is empty
                            if not os.listdir(ep_path):
                                try:
                                    os.rmdir(ep_path)
                                    deleted_folders += 1
                                except Exception as e:
                                    logger.warning(f"Failed to delete empty folder {ep_path}: {e}")

                        # Check if subscription folder is empty (inside the loop where sub_path is defined)
                        if os.path.exists(sub_path) and not os.listdir(sub_path):
                            try:
                                os.rmdir(sub_path)
                                logger.info(
                                    f"Deleted empty subscription folder: {subscription_folder}"
                                )
                            except Exception as e:
                                logger.warning(
                                    f"Failed to delete empty subscription folder {sub_path}: {e}"
                                )

                    if deleted_folders > 0:
                        logger.info(f"Cleaned up {deleted_folders} empty episode folders")
            except Exception as e:
                logger.warning(f"Folder cleanup failed: {e}")

        except Exception as e:
            logger.warning(f"Log cleanup failed: {e}")

    async def cleanup_old_episodes(self):
        """Clean up episodes per retention policies: Manual (Time) + Auto (Count)."""
        from app.infra.database import get_db_connection

        try:
            ids_to_delete = []
            with get_db_connection() as conn:
                from app.core.media_storage import processing_blocked

                if (
                    processing_blocked(conn)
                    or conn.execute(
                        "SELECT processing_paused FROM app_settings WHERE id=1"
                    ).fetchone()[0]
                ):
                    return
                # 1. Manual Downloads (Time Based)
                # processed_at < now - manual_retention_days
                cursor = conn.execute("""
                    SELECT e.id, e.title FROM episodes e
                    LEFT JOIN subscriptions s ON e.subscription_id = s.id
                    CROSS JOIN app_settings a
                    WHERE e.status = 'completed' 
                      AND e.is_manual_download = 1
                      AND s.source_type='rss' AND s.keep_whole_show=0 AND s.processing_paused=0
                      AND datetime(e.processed_at) < datetime(
                          'now',
                          '-' || CASE
                              WHEN s.inherit_retention = 1
                                  THEN COALESCE(a.default_manual_retention_days, 14)
                              ELSE COALESCE(s.manual_retention_days, 14)
                          END || ' days'
                      )
                """)
                for row in cursor.fetchall():
                    logger.info(f"Cleanup: Expired Manual Download: {row['title']}")
                    ids_to_delete.append(row["id"])

                # 2. Auto Downloads (Count Based - Keep Last N)
                # Uses Window Functions (SQLite 3.25+)
                try:
                    cursor = conn.execute("""
                        SELECT t.id, t.title 
                        FROM (
                           SELECT e.id, e.title, e.subscription_id,
                                  ROW_NUMBER() OVER (
                                      PARTITION BY e.subscription_id
                                      ORDER BY e.pub_date DESC
                                  ) as rn
                           FROM episodes e
                           WHERE status='completed' 
                             AND (is_manual_download IS NULL OR is_manual_download=0)
                        ) t
                        JOIN subscriptions s ON t.subscription_id = s.id
                        CROSS JOIN app_settings a
                        WHERE s.source_type='rss' AND s.keep_whole_show=0 AND s.processing_paused=0 AND t.rn > CASE
                            WHEN s.inherit_retention = 1
                                THEN COALESCE(a.default_retention_limit, 1)
                            ELSE COALESCE(s.retention_limit, 1)
                        END
                    """)
                    for row in cursor.fetchall():
                        logger.info(f"Cleanup: Auto Download Exceeds Limit: {row['title']}")
                        ids_to_delete.append(row["id"])
                except Exception as e:
                    logger.error(f"Cleanup Auto Error (Window Function?): {e}")

            for ep_id in set(ids_to_delete):
                await self.delete_episode(ep_id, automatic=True)

        except Exception as e:
            logger.error(f"Episode cleanup failed: {e}")

    async def run_loop(self):
        """Main loop."""
        # Requeue entries that were interrupted
        logger.info("Resuming interrupted processes...")
        try:
            self.ep_repo.requeue_stuck()
        except Exception as e:
            logger.error(f"Failed to requeue stuck episodes: {e}")

        # 1. Initial Feed Sync/Regen on startup to clear stale URLs
        await self.regenerate_all_feeds()

        # Track last feed check
        from datetime import datetime

        last_feed_check = datetime.min

        while True:
            # Get latest interval from DB
            from app.core.utils import get_global_settings

            db_settings = get_global_settings()
            interval_minutes = db_settings.get(
                "check_interval_minutes", settings.CHECK_INTERVAL_MINUTES
            )
            interval_seconds = interval_minutes * 60

            try:
                await self.publish_pending_feeds()
                from app.infra.database import get_db_connection

                with get_db_connection() as conn:
                    deleted = conn.execute(
                        "SELECT id FROM episodes WHERE status='ignored' AND processing_step='cancellation requested'"
                    ).fetchall()
                for row in deleted:
                    await asyncio.to_thread(self._finalize_episode_deletion, row["id"])
                # 1. Finish any subscription deletions whose workers have acknowledged cancellation.
                await self.finalize_pending_subscription_deletions()

                # 2. Always process queue (high frequency)
                await self.process_queue()

                # 3. Check Feeds (low frequency)
                now = datetime.now()
                if (now - last_feed_check).total_seconds() > interval_seconds:
                    logger.info("Interval reached. Checking feeds/maintenance...")
                    await self.cleanup_old_logs()
                    await self.cleanup_old_episodes()
                    await self.check_feeds()
                    last_feed_check = datetime.now()
                    from app.core.worker_health import record_feed_check

                    await asyncio.to_thread(record_feed_check, interval_minutes)

            except Exception as e:
                logger.error(f"Error in background processor loop: {e}")
                await send_notification_async(
                    EVENT_BREAKING_ERROR,
                    "Background processor error",
                    f"The background processor loop hit an unrecovered error: {e}",
                    severity="error",
                )

            # Short sleep to be responsive to new queue items (e.g. Manual Download/Reprocess)
            await asyncio.sleep(10)
