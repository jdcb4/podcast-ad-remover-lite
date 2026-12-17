import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import List, Optional

from app.core.models import Episode
from app.core.time_utils import now_utc
from app.infra.database import get_db_connection
from app.infra.jobs import JobRepository as JobRepository
from app.infra.jobs import _enqueue_job, _schedule_retry_job, _settle_cancelled_archives
from app.infra.subscriptions import SubscriptionRepository as SubscriptionRepository
from app.infra.tokens import ApiRateLimitRepository as ApiRateLimitRepository
from app.infra.tokens import ApiTokenRepository as ApiTokenRepository
from app.infra.tokens import FeedTokenRepository as FeedTokenRepository


class StaleAttempt(RuntimeError):
    """A cancelled/replaced worker must not write episode state."""


class EpisodeRepository:
    def __init__(self, attempt: tuple[int, str] | None = None):
        self.attempt = attempt
        self.pending_metadata = {}
        self.transcription_seconds: float | None = None

    def record_work_directory(self, episode_id: int, directory: str) -> None:
        if self.attempt is None:
            raise StaleAttempt("No active claim")
        with self._write_connection(episode_id) as conn:
            conn.execute(
                "UPDATE jobs SET work_directory=? WHERE id=? AND locked_by=?",
                (directory, *self.attempt),
            )
            conn.commit()

    def owns_attempt(self, episode_id: int) -> bool:
        if self.attempt is None:
            return self.get_status(episode_id) == "processing"
        with get_db_connection() as conn:
            return self._owns_attempt(conn, episode_id)

    def _owns_attempt(self, conn, episode_id):
        job_id, token = self.attempt
        return (
            conn.execute(
                """
            SELECT 1 FROM jobs j JOIN episodes e ON e.id=j.episode_id
            JOIN subscriptions s ON s.id=e.subscription_id
            WHERE j.id=? AND j.episode_id=? AND j.locked_by=?
            AND j.status='running' AND j.cancel_requested=0
            AND e.status='processing' AND s.is_active=1 AND s.deletion_status IS NULL
        """,
                (job_id, episode_id, token),
            ).fetchone()
            is not None
        )

    @contextmanager
    def _write_connection(self, episode_id):
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if self.attempt and not self._owns_attempt(conn, episode_id):
                raise StaleAttempt("Processing attempt was cancelled or replaced")
            yield conn

    def create_or_ignore(self, episode: dict) -> bool:
        """Returns True if created, False if already exists."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if episode.get("_source_feed_url"):
                current = conn.execute(
                    "SELECT feed_url FROM subscriptions WHERE id=?", (episode["subscription_id"],)
                ).fetchone()
                if not current or current[0] != episode["_source_feed_url"]:
                    return False
            alias = conn.execute(
                "SELECT 1 FROM episode_source_aliases WHERE subscription_id=? AND guid=?",
                (episode["subscription_id"], episode["guid"]),
            ).fetchone()
            if alias:
                return False
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO episodes (subscription_id, guid, title, pub_date, original_url, duration, description, status, file_size, discovered_at)
                    SELECT :subscription_id, :guid, :title, :pub_date, :original_url,
                           :duration, :description, :status, :file_size, CURRENT_TIMESTAMP
                    WHERE EXISTS (
                        SELECT 1 FROM subscriptions
                        WHERE id = :subscription_id
                          AND is_active = 1
                          AND deletion_status IS NULL
                    )
                """,
                    episode,
                )
                if cursor.rowcount == 0:
                    return False
                if episode.get("status") == "pending":
                    _enqueue_job(conn, cursor.lastrowid)
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def get_queue(self) -> List[dict]:
        with get_db_connection() as conn:
            # Get full processing queue with details (including rate_limited)
            rows = conn.execute("""
                SELECT e.*,
                       s.title as podcast_title,
                       j.id as job_id,
                       j.archive_batch_id,
                       j.status as job_status,
                       j.attempts as job_attempts,
                       j.locked_at as job_locked_at,
                       j.locked_by as job_locked_by,
                       j.next_run_at as job_next_run_at,
                       j.error as job_error
                FROM episodes e
                JOIN subscriptions s ON e.subscription_id = s.id
                LEFT JOIN jobs j ON j.episode_id = e.id
                    AND j.type = 'process_episode'
                    AND j.status IN ('queued', 'running', 'retry_scheduled', 'rate_limited')
                WHERE e.status IN ('processing', 'pending', 'rate_limited')
                OR (e.status = 'failed' AND e.next_retry_at IS NOT NULL)
                ORDER BY 
                    CASE COALESCE(j.status, e.status)
                        WHEN 'running' THEN 1
                        WHEN 'processing' THEN 1 
                        WHEN 'queued' THEN 2
                        WHEN 'pending' THEN 2 
                        WHEN 'retry_scheduled' THEN 3
                        WHEN 'rate_limited' THEN 3
                        ELSE 4 
                    END,
                    COALESCE(j.priority, 100) ASC,
                    COALESCE(j.next_run_at, e.next_retry_at, e.pub_date) ASC,
                    e.id ASC
            """).fetchall()
            return [dict(row) for row in rows]

    def get_recently_processed(self, days: int = 3) -> List[dict]:
        """Get episodes completed or failed in the last N days for audit trail."""
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT e.*, s.title as podcast_title 
                FROM episodes e
                JOIN subscriptions s ON e.subscription_id = s.id
                WHERE e.status IN ('completed', 'failed', 'ignored')
                AND e.processed_at IS NOT NULL
                AND e.processed_at >= datetime('now', ?)
                ORDER BY e.processed_at DESC
                LIMIT 50
            """,
                (f"-{days} days",),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_by_id(self, id: int) -> Optional[Episode]:
        with get_db_connection() as conn:
            row = conn.execute("SELECT * FROM episodes WHERE id = ?", (id,)).fetchone()
            if row:
                return Episode.model_validate(dict(row))
            return None

    def get_by_subscription(self, subscription_id: int) -> List[Episode]:
        with get_db_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM episodes WHERE subscription_id = ?", (subscription_id,)
            ).fetchall()
            return [Episode.model_validate(dict(row)) for row in rows]

    def get_completed_by_subscription(self, subscription_id: int) -> List[dict]:
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM episodes
                WHERE subscription_id = ?
                  AND local_filename IS NOT NULL AND status != 'ignored'
                ORDER BY pub_date DESC
                """,
                (subscription_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_completed_with_subscription_info(self, user_id: int | None = None) -> List[dict]:
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT e.*,
                       s.title AS podcast_title,
                       s.slug AS podcast_slug,
                       s.image_url AS podcast_image
                FROM episodes e
                JOIN subscriptions s ON e.subscription_id = s.id
                WHERE e.local_filename IS NOT NULL AND e.status != 'ignored' AND s.deletion_status IS NULL
                  AND (? IS NULL OR EXISTS (SELECT 1 FROM user_subscriptions u WHERE u.subscription_id=s.id AND u.user_id=?))
                ORDER BY e.pub_date DESC
                """,
                (user_id, user_id),
            ).fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def _episode_filter(subscription_id, search=None, filter="all"):
        clauses, params = ["subscription_id = ?"], [subscription_id]
        if search:
            clauses.append("title LIKE ? ESCAPE '\\'")
            params.append(
                "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            )
        filters = {
            "all": "1=1",
            "completed": "local_filename IS NOT NULL AND status != 'ignored'",
            "manual": "is_manual_download=1",
            "not-downloaded": "local_filename IS NULL AND status IN ('unprocessed','failed','pending','rate_limited')",
            "ignored": "status='ignored'",
            "played": "COALESCE(listen_count,0)>0",
        }
        if filter not in filters:
            raise ValueError("Unknown episode filter")
        clauses.append(filters[filter])
        return " AND ".join(clauses), params

    def get_by_subscription_paginated(
        self,
        subscription_id: int,
        limit: int = 20,
        offset: int = 0,
        search: str = None,
        filter: str = "all",
    ) -> list:
        where, params = self._episode_filter(subscription_id, search, filter)
        with get_db_connection() as conn:
            return conn.execute(
                f"SELECT * FROM episodes WHERE {where} ORDER BY pub_date DESC, id DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(100, limit)), max(0, offset)),
            ).fetchall()

    def count_by_subscription(
        self, subscription_id: int, search: str = None, filter: str = "all"
    ) -> int:
        where, params = self._episode_filter(subscription_id, search, filter)
        with get_db_connection() as conn:
            return conn.execute(f"SELECT COUNT(*) FROM episodes WHERE {where}", params).fetchone()[
                0
            ]

    def get_status(self, id: int) -> Optional[str]:
        with get_db_connection() as conn:
            row = conn.execute("SELECT status FROM episodes WHERE id = ?", (id,)).fetchone()
            if row:
                return row["status"]
            return None

    def reset_status(self, id: int, processing_flags: str = None):
        """Reset episode status to unprocessed."""
        with get_db_connection() as conn:
            conn.execute(
                """
                UPDATE episodes 
                SET status = 'unprocessed', 
                    processing_step = NULL, 
                    progress = 0, 
                    error_message = NULL,
                    retry_count = 0,
                    next_retry_at = NULL,
                    processing_flags = ?,
                    ai_summary = ai_summary
                WHERE id = ?
                  AND EXISTS (
                      SELECT 1 FROM subscriptions s
                      WHERE s.id = episodes.subscription_id
                        AND s.is_active = 1
                        AND s.deletion_status IS NULL
                  )
            """,
                (processing_flags, id),
            )
            JobRepository().cancel_active_for_episode(id, conn=conn)
            conn.commit()

    def requeue_stuck(self):
        """Reset all 'processing' episodes to 'failed' on startup."""
        with get_db_connection() as conn:
            conn.execute("""
                UPDATE episodes 
                SET status = 'failed', 
                    error_message = 'Interrupted by system restart',
                    processing_step = 'interrupted', 
                    progress = 0,
                    next_retry_at = NULL
                WHERE status = 'processing'
            """)
            conn.execute("""
                UPDATE jobs
                SET status = CASE
                        WHEN episode_id IN (SELECT id FROM episodes WHERE status = 'ignored')
                            THEN 'cancelled'
                        ELSE 'retry_scheduled'
                    END,
                    locked_at = NULL,
                    locked_by = NULL,
                    error = CASE
                        WHEN episode_id IN (SELECT id FROM episodes WHERE status = 'ignored')
                            THEN 'Cancellation acknowledged after worker restart'
                        ELSE 'Interrupted by system restart'
                    END,
                    next_run_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                WHERE status = 'running'
            """)
            _settle_cancelled_archives(conn)
            conn.commit()

    def update_retry(self, id: int, retry_count: int, next_retry_at: datetime, error: str):
        with self._write_connection(id) as conn:
            cursor = conn.execute(
                """
                UPDATE episodes 
                SET status = 'failed', 
                    retry_count = ?, 
                    next_retry_at = ?, 
                    error_message = ? 
                WHERE id = ?
                  AND status = 'processing'
                  AND EXISTS (
                      SELECT 1 FROM subscriptions s
                      WHERE s.id = episodes.subscription_id
                        AND s.is_active = 1
                        AND s.deletion_status IS NULL
                  )
            """,
                (retry_count, next_retry_at, error, id),
            )
            if cursor.rowcount:
                _schedule_retry_job(conn, id, next_retry_at, error)
            else:
                JobRepository().cancel_active_for_episode(id, conn=conn)
            conn.commit()

    def update_rate_limited(self, id: int, next_retry_at: datetime, error: str):
        """Set episode to rate_limited status with scheduled retry at API quota reset."""
        with self._write_connection(id) as conn:
            cursor = conn.execute(
                """
                UPDATE episodes 
                SET status = 'rate_limited', 
                    next_retry_at = ?, 
                    error_message = ?,
                    processing_step = 'Waiting for API quota reset'
                WHERE id = ?
                  AND status = 'processing'
                  AND EXISTS (
                      SELECT 1 FROM subscriptions s
                      WHERE s.id = episodes.subscription_id
                        AND s.is_active = 1
                        AND s.deletion_status IS NULL
                  )
            """,
                (next_retry_at, error, id),
            )
            if cursor.rowcount:
                _schedule_retry_job(conn, id, next_retry_at, error, status="rate_limited")
            else:
                JobRepository().cancel_active_for_episode(id, conn=conn)
            conn.commit()

    def mark_non_episode(self, id: int, reason: str):
        """Finish an owned attempt without publishing or scheduling another attempt."""
        with self._write_connection(id) as conn:
            cursor = conn.execute(
                """UPDATE episodes SET status='ignored',
                processing_step='skipped/non-episode', error_message=?, next_retry_at=NULL,
                progress=100, publication_pending=1 WHERE id=? AND status='processing'""",
                (reason, id),
            )
            if cursor.rowcount:
                JobRepository().complete_for_episode(id, conn=conn)
            conn.commit()

    def update_status(
        self, id: int, status: str, error: str = None, filename: str = None, file_size: int = None
    ):
        with self._write_connection(id) as conn:
            eligibility = ""
            if status in {"pending", "completed", "failed"}:
                eligibility = """
                  AND EXISTS (
                      SELECT 1 FROM subscriptions s
                      WHERE s.id = episodes.subscription_id
                        AND s.is_active = 1
                        AND s.deletion_status IS NULL
                  )
                """
            if status in {"completed", "failed"}:
                eligibility += " AND status = 'processing'"
            cursor = conn.execute(
                f"""
                UPDATE episodes
                SET status = ?, error_message = ?, local_filename = COALESCE(?, local_filename), file_size = COALESCE(?, file_size),
                    processed_at = COALESCE(?, processed_at),
                    processed_at_is_utc = CASE WHEN ? = 'completed' THEN 1 ELSE processed_at_is_utc END,
                    next_retry_at = NULL
                WHERE id = ? {eligibility}
                """,
                (
                    status,
                    error,
                    filename,
                    file_size,
                    now_utc() if status == "completed" else None,
                    status,
                    id,
                ),
            )
            if status == "completed" and cursor.rowcount:
                if self.pending_metadata:
                    columns = ", ".join(f"{key}=?" for key in self.pending_metadata)
                    conn.execute(
                        f"UPDATE episodes SET {columns} WHERE id=?",
                        (*self.pending_metadata.values(), id),
                    )
                conn.execute(
                    "UPDATE episodes SET publication_pending=1, processing_step='completed', progress=100 WHERE id=?",
                    (id,),
                )
                from app.core.statistics import record_completion

                record_completion(conn, id, self.transcription_seconds)

            if status == "pending":
                if cursor.rowcount:
                    _enqueue_job(conn, id)
            elif status == "completed":
                if cursor.rowcount:
                    JobRepository().complete_for_episode(id, conn=conn)
                else:
                    JobRepository().cancel_active_for_episode(id, conn=conn)
            elif status == "failed":
                if cursor.rowcount:
                    JobRepository().fail_running_for_episode(
                        id, error or "Processing failed", conn=conn
                    )
                else:
                    JobRepository().cancel_active_for_episode(id, conn=conn)
            conn.commit()

    def update_progress(
        self,
        id: int,
        step: str,
        progress: int,
        transcript_path: str = None,
        ad_report_path: str = None,
        report_path: str = None,
    ):
        if self.attempt:
            for key, value in [
                ("transcript_path", transcript_path),
                ("ad_report_path", ad_report_path),
                ("report_path", report_path),
            ]:
                if value:
                    self.pending_metadata[key] = value
            transcript_path = ad_report_path = report_path = None
        with self._write_connection(id) as conn:
            updates = ["processing_step = ?", "progress = ?"]
            params = [step, progress]

            if transcript_path:
                updates.append("transcript_path = ?")
                params.append(transcript_path)

            if ad_report_path:
                updates.append("ad_report_path = ?")
                params.append(ad_report_path)

            if report_path:
                updates.append("report_path = ?")
                params.append(report_path)

            params.append(id)

            sql = f"UPDATE episodes SET {', '.join(updates)} WHERE id = ? AND status = 'processing'"
            conn.execute(sql, params)
            conn.execute(
                """
                UPDATE jobs
                SET updated_at = CURRENT_TIMESTAMP
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status = 'running'
            """,
                (id,),
            )
            conn.commit()

    def update_description(self, id: int, description: str):
        if self.attempt:
            self.pending_metadata["description"] = description
            return
        with self._write_connection(id) as conn:
            conn.execute("UPDATE episodes SET description = ? WHERE id = ?", (description, id))
            conn.commit()

    def update_source_media_path(self, id: int, source_media_path: str) -> None:
        with self._write_connection(id) as conn:
            conn.execute(
                "UPDATE episodes SET source_media_path = ? WHERE id = ?",
                (source_media_path, id),
            )
            conn.commit()

    def update_ai_summary(self, id: int, summary: str):
        if self.attempt:
            self.pending_metadata["ai_summary"] = summary
            return
        with self._write_connection(id) as conn:
            conn.execute("UPDATE episodes SET ai_summary = ? WHERE id = ?", (summary, id))
            conn.commit()

    def update_status_by_guid(
        self,
        subscription_id: int,
        guid: str,
        status: str,
        condition_status: str = None,
        expected_feed_url: str | None = None,
    ):
        """Update status of an episode by GUID, optionally only if current status matches condition."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if (
                expected_feed_url is not None
                and not conn.execute(
                    "SELECT 1 FROM subscriptions WHERE id=? AND feed_url=?",
                    (subscription_id, expected_feed_url),
                ).fetchone()
            ):
                return
            alias = conn.execute(
                "SELECT e.guid FROM episode_source_aliases a JOIN episodes e ON e.id=a.episode_id WHERE a.subscription_id=? AND a.guid=?",
                (subscription_id, guid),
            ).fetchone()
            if alias:
                guid = alias[0]
            if condition_status:
                cursor = conn.execute(
                    """
                    UPDATE episodes 
                    SET status = ? 
                    WHERE subscription_id = ? AND guid = ? AND (status = ? or status = 'pending_manual')
                      AND EXISTS (
                          SELECT 1 FROM subscriptions s
                          WHERE s.id = episodes.subscription_id
                            AND s.is_active = 1
                            AND s.deletion_status IS NULL
                      )
                """,
                    (status, subscription_id, guid, condition_status),
                )
            else:
                cursor = conn.execute(
                    """
                    UPDATE episodes 
                    SET status = ? 
                    WHERE subscription_id = ? AND guid = ?
                      AND EXISTS (
                          SELECT 1 FROM subscriptions s
                          WHERE s.id = episodes.subscription_id
                            AND s.is_active = 1
                            AND s.deletion_status IS NULL
                      )
                """,
                    (status, subscription_id, guid),
                )
            if status == "pending" and cursor.rowcount:
                row = conn.execute(
                    "SELECT id FROM episodes WHERE subscription_id = ? AND guid = ?",
                    (subscription_id, guid),
                ).fetchone()
                if row:
                    _enqueue_job(conn, row["id"])
            conn.commit()

    def delete(self, id: int):
        with get_db_connection() as conn:
            conn.execute("DELETE FROM episodes WHERE id = ?", (id,))
            conn.commit()

    def increment_listen_count(self, id: int):
        """Increment the listen count for an episode."""
        with get_db_connection() as conn:
            conn.execute("UPDATE episodes SET listen_count = listen_count + 1 WHERE id = ?", (id,))
            conn.commit()

    def get_subscription_listen_count(self, subscription_id: int) -> int:
        """Get total listen count for all episodes in a subscription."""
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT SUM(listen_count) as total FROM episodes WHERE subscription_id = ? AND local_filename IS NOT NULL AND status != 'ignored'",
                (subscription_id,),
            ).fetchone()
            return row["total"] if row and row["total"] else 0

    def get_by_subscription_and_filename(
        self, subscription_id: int, filename: str
    ) -> Optional[Episode]:
        """Find episode by subscription and local filename (for audio tracking)."""
        with get_db_connection() as conn:
            # Try exact match first
            row = conn.execute(
                "SELECT * FROM episodes WHERE subscription_id = ? AND replace(local_filename, char(92), '/') = ?",
                (subscription_id, filename.replace("\\", "/")),
            ).fetchone()
            if row:
                return Episode.model_validate(dict(row))
            return None

    def request_deletion(self, id: int, *, automatic: bool = False) -> bool:
        """Mark an episode ignored and cancel queued work while retaining running-job ownership."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if (
                automatic
                and conn.execute(
                    "SELECT 1 FROM subscriptions s JOIN episodes e ON e.subscription_id=s.id WHERE e.id=? AND (s.keep_whole_show=1 OR s.processing_paused=1 OR (SELECT processing_paused FROM app_settings WHERE id=1)=1)",
                    (id,),
                ).fetchone()
            ):
                return False
            cursor = conn.execute(
                """
                UPDATE episodes 
                SET status = 'ignored',
                    local_filename = NULL,
                    transcript_path = NULL,
                    ad_report_path = NULL,
                    report_path = NULL,
                    progress = 0,
                    processing_step = 'cancellation requested',
                    next_retry_at = NULL
                WHERE id = ?
            """,
                (id,),
            )
            conn.execute(
                """
                UPDATE jobs
                SET status = 'cancelled',
                    locked_at = NULL,
                    locked_by = NULL,
                    error = 'Cancelled because episode deletion was requested',
                    updated_at = CURRENT_TIMESTAMP
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status IN ('queued', 'retry_scheduled', 'rate_limited')
            """,
                (id,),
            )
            conn.execute(
                """
                UPDATE jobs
                SET error = 'Cancellation requested because episode is being deleted', cancel_requested=1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status = 'running'
            """,
                (id,),
            )
            conn.commit()
            return cursor.rowcount > 0

    def soft_delete(self, id: int):
        """Backward-compatible alias for requesting safe episode deletion."""
        return self.request_deletion(id)
