import json
import socket
import sqlite3
from datetime import datetime
from uuid import uuid4

from pydantic import ConfigDict, TypeAdapter, with_config
from typing_extensions import TypedDict

from app.core.models import Episode
from app.core.subscription_settings import resolve_subscription_row
from app.infra.database import get_db_connection
from app.infra.settings_store import read_settings


@with_config(ConfigDict(strict=True, extra="allow", hide_input_in_errors=True))
class Claim(TypedDict):
    id: int
    guid: str
    title: str
    status: str
    original_url: str
    subscription_id: int
    job_id: int
    claim_token: str
    job_attempts: int
    claim_attempt: int
    processing_snapshot: str | None
    resume_directory: str | None
    provider_call_count: int
    retry_count: int


def _claimed(row: sqlite3.Row, worker_id: str) -> Claim:
    data = dict(row, claim_token=worker_id, claim_attempt=row["job_attempts"] + 1)
    Episode.model_validate(data)
    return TypeAdapter(Claim).validate_python(data)


def _processing_snapshot(conn: sqlite3.Connection, episode_id: int) -> str:
    from app.core.timeline import make_snapshot

    row = conn.execute(
        "SELECT s.* FROM subscriptions s JOIN episodes e ON e.subscription_id=s.id WHERE e.id=?",
        (episode_id,),
    ).fetchone()
    global_settings = read_settings(conn)
    subscription = resolve_subscription_row(dict(row), global_settings) if row else {}
    return json.dumps(make_snapshot(subscription, global_settings))


def enqueue_job(
    conn: sqlite3.Connection,
    episode_id: int,
    job_type: str = "process_episode",
    priority: int = 100,
) -> int | None:
    eligible = conn.execute(
        """
        SELECT 1
        FROM episodes e
        JOIN subscriptions s ON s.id = e.subscription_id
        WHERE e.id = ?
          AND s.is_active = 1
          AND s.deletion_status IS NULL
    """,
        (episode_id,),
    ).fetchone()
    if not eligible:
        return None

    existing = conn.execute(
        """
        SELECT id,archive_batch_id FROM jobs
        WHERE episode_id = ?
          AND type = ?
          AND status IN ('queued', 'running', 'retry_scheduled', 'rate_limited')
        LIMIT 1
    """,
        (episode_id, job_type),
    ).fetchone()

    if existing:
        if existing["archive_batch_id"] is not None:
            return existing["id"]
        conn.execute(
            """
            UPDATE jobs
            SET status = CASE WHEN status = 'running' THEN status ELSE 'queued' END,
                priority = ?,
                next_run_at = CURRENT_TIMESTAMP,
                error = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """,
            (priority, existing["id"]),
        )
        return existing["id"]

    archived = conn.execute(
        """SELECT j.id FROM jobs j JOIN archive_batches b ON b.id=j.archive_batch_id
        WHERE j.episode_id=? AND j.type=? AND j.status IN ('cancelled','failed')
        AND b.status IN ('active','paused') ORDER BY j.id DESC LIMIT 1""",
        (episode_id, job_type),
    ).fetchone()
    if archived:
        conn.execute(
            "UPDATE jobs SET status='queued',next_run_at=CURRENT_TIMESTAMP,error=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (archived["id"],),
        )
        return archived["id"]
    cursor = conn.execute(
        """
        INSERT INTO jobs (episode_id, type, status, priority, next_run_at, processing_snapshot)
        VALUES (?, ?, 'queued', ?, CURRENT_TIMESTAMP, ?)
    """,
        (episode_id, job_type, priority, _processing_snapshot(conn, episode_id)),
    )
    return cursor.lastrowid


def schedule_retry_job(
    conn: sqlite3.Connection,
    episode_id: int,
    next_run_at: datetime,
    error: str,
    status: str = "retry_scheduled",
) -> None:
    cancelled = conn.execute(
        "SELECT j.id FROM jobs j JOIN archive_batches b ON b.id=j.archive_batch_id WHERE j.episode_id=? AND j.status='running' AND b.status='cancelled'",
        (episode_id,),
    ).fetchone()
    if cancelled:
        conn.execute(
            "UPDATE jobs SET status='cancelled',locked_by=NULL,locked_at=NULL WHERE id=?",
            (cancelled["id"],),
        )
        conn.execute(
            "UPDATE episodes SET status='failed',next_retry_at=NULL WHERE id=?", (episode_id,)
        )
        return
    existing = conn.execute(
        """
        SELECT id FROM jobs
        WHERE episode_id = ?
          AND type = 'process_episode'
          AND status IN ('queued', 'running', 'retry_scheduled', 'rate_limited')
        LIMIT 1
    """,
        (episode_id,),
    ).fetchone()

    if existing:
        conn.execute(
            """
            UPDATE jobs
            SET status = ?,
                locked_at = NULL,
                locked_by = NULL,
                next_run_at = ?,
                error = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """,
            (status, next_run_at, error, existing["id"]),
        )
        return

    conn.execute(
        """
        INSERT INTO jobs (episode_id, type, status, next_run_at, error, processing_snapshot)
        VALUES (?, 'process_episode', ?, ?, ?, ?)
    """,
        (episode_id, status, next_run_at, error, _processing_snapshot(conn, episode_id)),
    )


def settle_cancelled_archives(conn: sqlite3.Connection) -> None:
    ids = [
        r[0]
        for r in conn.execute(
            "SELECT j.id FROM jobs j JOIN archive_batches b ON b.id=j.archive_batch_id WHERE b.status='cancelled' AND j.status IN ('queued','retry_scheduled','rate_limited')"
        )
    ]
    for job_id in ids:
        conn.execute(
            "UPDATE episodes SET status='unprocessed',next_retry_at=NULL WHERE id=(SELECT episode_id FROM jobs WHERE id=?) AND status IN ('pending','failed','rate_limited')",
            (job_id,),
        )
        conn.execute(
            "UPDATE jobs SET status='cancelled',locked_by=NULL,locked_at=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (job_id,),
        )


class JobRepository:
    """SQLite-backed jobs with transaction-based claiming and fenced ownership."""

    def heartbeat(self, job_id: int, token: str) -> None:
        with get_db_connection() as conn:
            conn.execute(
                "UPDATE jobs SET updated_at=CURRENT_TIMESTAMP WHERE id=? AND locked_by=? AND status='running'",
                (job_id, token),
            )
            conn.commit()

    def acknowledge(self, job_id: int, token: str) -> None:
        """Release only this claim; cancellation/restart cannot release a successor."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT j.episode_id, e.status FROM jobs j JOIN episodes e ON e.id=j.episode_id WHERE j.id=? AND j.locked_by=? AND j.status='running'",
                (job_id, token),
            ).fetchone()
            if not row:
                return
            requeue = row["status"] in ("pending", "processing")
            if row["status"] == "processing":
                conn.execute(
                    "UPDATE episodes SET status='pending', processing_step='worker interrupted' WHERE id=?",
                    (row["episode_id"],),
                )
            conn.execute(
                "UPDATE jobs SET status=?, locked_by=NULL, locked_at=NULL, cancel_requested=0, updated_at=CURRENT_TIMESTAMP WHERE id=? AND locked_by=?",
                ("queued" if requeue else "cancelled", job_id, token),
            )
            settle_cancelled_archives(conn)
            conn.commit()

    DEFAULT_STALE_AFTER_MINUTES = 180

    def enqueue(
        self, episode_id: int, job_type: str = "process_episode", priority: int = 100
    ) -> int | None:
        with get_db_connection() as conn:
            job_id = enqueue_job(conn, episode_id, job_type, priority)
            conn.commit()
            return job_id

    def count_running(self) -> int:
        with get_db_connection() as conn:
            row = conn.execute("""
                SELECT COUNT(*) AS count
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                WHERE j.status = 'running'
                  AND e.status IN ('processing', 'ignored')
            """).fetchone()
            return row["count"] if row else 0

    def is_running_for_episode(self, episode_id: int) -> bool:
        with get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM jobs
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status = 'running'
                LIMIT 1
                """,
                (episode_id,),
            ).fetchone()
            return row is not None

    def count_claimable(self) -> int:
        with get_db_connection() as conn:
            row = conn.execute("""
                SELECT COUNT(*) AS count
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                JOIN subscriptions s ON s.id = e.subscription_id
                WHERE j.type = 'process_episode'
                  AND j.status IN ('queued', 'retry_scheduled', 'rate_limited')
                  AND (j.next_run_at IS NULL OR j.next_run_at <= CURRENT_TIMESTAMP)
                  AND (j.archive_batch_id IS NULL OR EXISTS (SELECT 1 FROM archive_batches b WHERE b.id=j.archive_batch_id AND b.status='active'))
                  AND e.status IN ('pending', 'failed', 'rate_limited')
                  AND s.is_active = 1
                  AND s.deletion_status IS NULL
            """).fetchone()
            return row["count"] if row else 0

    def repair_missing_active_jobs(self) -> int:
        """Recreate claimable jobs for episodes that are queue-visible but lack an active job row."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("""
                SELECT e.id, e.status, e.next_retry_at
                FROM episodes e
                JOIN subscriptions s ON s.id = e.subscription_id
                WHERE (
                    e.status = 'pending'
                    OR (
                        e.status IN ('failed', 'rate_limited')
                        AND e.next_retry_at IS NOT NULL
                    )
                )
                AND s.is_active = 1
                AND s.deletion_status IS NULL
                AND NOT EXISTS (
                    SELECT 1
                    FROM jobs j
                    WHERE j.episode_id = e.id
                      AND j.type = 'process_episode'
                      AND j.status IN ('queued', 'running', 'retry_scheduled', 'rate_limited')
                )
            """).fetchall()

            for row in rows:
                if row["status"] == "pending":
                    enqueue_job(conn, row["id"])
                else:
                    schedule_retry_job(
                        conn,
                        row["id"],
                        row["next_retry_at"],
                        "Recreated missing processing job",
                        status="rate_limited"
                        if row["status"] == "rate_limited"
                        else "retry_scheduled",
                    )

            conn.commit()
            return len(rows)

    def claim_due(
        self, limit: int, worker_id: str | None = None, *, max_running: int | None = None
    ) -> list[Claim]:
        if limit <= 0:
            return []

        worker_id = worker_id or f"{socket.gethostname()}:{uuid4().hex}"
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            from app.core.media_storage import processing_blocked

            if processing_blocked(conn) or read_settings(conn)["processing_paused"]:
                return []
            if max_running is not None:
                running = conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status='running'"
                ).fetchone()[0]
                limit = min(limit, max(0, max_running - running))
            rows = conn.execute(
                """
                SELECT j.id AS job_id,
                       j.attempts AS job_attempts, j.work_directory AS resume_directory, j.provider_call_count,
                       j.processing_snapshot,
                       e.*
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                JOIN subscriptions s ON s.id = e.subscription_id
                WHERE j.type = 'process_episode'
                  AND j.status IN ('queued', 'retry_scheduled', 'rate_limited')
                  AND (j.next_run_at IS NULL OR j.next_run_at <= CURRENT_TIMESTAMP)
                  AND (j.archive_batch_id IS NULL OR EXISTS (SELECT 1 FROM archive_batches b WHERE b.id=j.archive_batch_id AND b.status='active'))
                  AND e.status IN ('pending', 'failed', 'rate_limited')
                  AND s.is_active = 1 AND s.processing_paused=0 AND s.source_type='rss'
                  AND s.deletion_status IS NULL
                ORDER BY j.priority ASC, j.archive_batch_id ASC, j.archive_position ASC, j.created_at ASC, j.id ASC
                LIMIT ?
            """,
                (limit,),
            ).fetchall()

            import shutil

            from app.core.config import settings
            from app.core.resource_budget import estimated_scratch

            remaining = shutil.disk_usage(settings.DATA_DIR).free - settings.MIN_FREE_SPACE_BYTES
            remaining -= conn.execute(
                "SELECT COALESCE(SUM(reserved_bytes),0) FROM jobs WHERE status='running'"
            ).fetchone()[0]
            admitted: list[sqlite3.Row] = []
            for row in rows:
                reserve = estimated_scratch(row["duration"])
                if reserve > remaining:
                    conn.execute(
                        "UPDATE episodes SET processing_step='Waiting for free scratch space' WHERE id=?",
                        (row["id"],),
                    )
                    continue
                remaining -= reserve
                admitted.append(row)
                conn.execute(
                    "UPDATE jobs SET reserved_bytes=? WHERE id=?", (reserve, row["job_id"])
                )
            rows = admitted
            job_ids = [row["job_id"] for row in rows]
            for job_id in job_ids:
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'running',
                        attempts = attempts + 1,
                        locked_at = CURRENT_TIMESTAMP,
                        locked_by = ?,
                        error = NULL, cancel_requested = 0,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """,
                    (worker_id, job_id),
                )

            for row in rows:
                conn.execute(
                    """
                    UPDATE episodes
                    SET status = 'processing',
                        processing_step = 'queued',
                        progress = 0,
                        error_message = NULL
                    WHERE id = ?
                """,
                    (row["id"],),
                )

            claims = [_claimed(row, worker_id) for row in rows]
            conn.commit()
            return claims

    def recover_stale_running(self, max_age_minutes: int | None = None) -> int:
        """Return stale running jobs to the queue after a worker crash or restart."""
        max_age_minutes = max_age_minutes or self.DEFAULT_STALE_AFTER_MINUTES
        stale_modifier = f"-{int(max_age_minutes)} minutes"

        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            inconsistent_rows = conn.execute("""
                SELECT j.id AS job_id, j.episode_id, e.status AS episode_status
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                WHERE j.type = 'process_episode'
                  AND j.status = 'running'
                  AND e.status != 'processing'
                  AND e.status != 'ignored'
                  AND j.cancel_requested = 0
            """).fetchall()

            for row in inconsistent_rows:
                replacement_status = (
                    "completed" if row["episode_status"] == "completed" else "cancelled"
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?,
                        locked_at = NULL,
                        locked_by = NULL,
                        error = 'Cleared inconsistent running job state',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """,
                    (replacement_status, row["job_id"]),
                )

            stale_cancellations = conn.execute(
                """
                SELECT j.id AS job_id
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                WHERE j.type = 'process_episode'
                  AND j.status = 'running'
                  AND (e.status = 'ignored' OR j.cancel_requested = 1)
                  AND (
                      COALESCE(j.updated_at, j.locked_at) IS NULL
                      OR COALESCE(j.updated_at, j.locked_at) <= datetime(CURRENT_TIMESTAMP, ?)
                  )
            """,
                (stale_modifier,),
            ).fetchall()

            for row in stale_cancellations:
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled',
                        locked_at = NULL,
                        locked_by = NULL,
                        error = 'Cancellation acknowledged after stale worker timeout',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """,
                    (row["job_id"],),
                )

            rows = conn.execute(
                """
                SELECT j.id AS job_id, j.episode_id
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                WHERE j.type = 'process_episode'
                  AND j.status = 'running'
                  AND e.status = 'processing'
                  AND (
                    COALESCE(j.updated_at, j.locked_at) IS NULL
                    OR COALESCE(j.updated_at, j.locked_at) <= datetime(CURRENT_TIMESTAMP, ?)
                  )
            """,
                (stale_modifier,),
            ).fetchall()

            if not rows and not inconsistent_rows and not stale_cancellations:
                conn.commit()
                return 0

            job_ids = [row["job_id"] for row in rows]
            episode_ids = [row["episode_id"] for row in rows]

            conn.executemany(
                """
                UPDATE jobs
                SET status = 'queued',
                    locked_at = NULL,
                    locked_by = NULL,
                    next_run_at = CURRENT_TIMESTAMP,
                    error = 'Recovered stale running job after worker interruption',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """,
                [(job_id,) for job_id in job_ids],
            )

            conn.executemany(
                """
                UPDATE episodes
                SET status = 'pending',
                    processing_step = 'retry scheduled after worker interruption',
                    progress = 0
                WHERE id = ?
            """,
                [(episode_id,) for episode_id in episode_ids],
            )

            settle_cancelled_archives(conn)
            conn.commit()
            return len(rows) + len(inconsistent_rows) + len(stale_cancellations)

    def complete_for_episode(self, episode_id: int, conn: sqlite3.Connection | None = None) -> None:
        if conn is None:
            with get_db_connection() as own_conn:
                self.complete_for_episode(episode_id, conn=own_conn)
                own_conn.commit()
            return

        conn.execute(
            """
                UPDATE jobs
                SET status = 'completed',
                    locked_at = NULL,
                    locked_by = NULL,
                    error = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status IN ('queued', 'running', 'retry_scheduled', 'rate_limited')
            """,
            (episode_id,),
        )

    def cancel_active_for_episode(
        self, episode_id: int, conn: sqlite3.Connection | None = None
    ) -> None:
        if conn is None:
            with get_db_connection() as own_conn:
                self.cancel_active_for_episode(episode_id, conn=own_conn)
                own_conn.commit()
            return

        conn.execute(
            """
                UPDATE jobs
                SET status = CASE WHEN status='running' THEN 'running' ELSE 'cancelled' END,
                    cancel_requested = 1,
                    locked_at = CASE WHEN status='running' THEN locked_at ELSE NULL END,
                    locked_by = CASE WHEN status='running' THEN locked_by ELSE NULL END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status IN ('queued', 'running', 'retry_scheduled', 'rate_limited')
            """,
            (episode_id,),
        )

    def fail_running_for_episode(
        self, episode_id: int, error: str, conn: sqlite3.Connection | None = None
    ) -> None:
        if conn is None:
            with get_db_connection() as own_conn:
                self.fail_running_for_episode(episode_id, error, conn=own_conn)
                own_conn.commit()
            return

        conn.execute(
            """
                UPDATE jobs
                SET status = 'failed',
                    locked_at = NULL,
                    locked_by = NULL,
                    error = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE episode_id = ?
                  AND type = 'process_episode'
                  AND status = 'running'
            """,
            (error, episode_id),
        )
