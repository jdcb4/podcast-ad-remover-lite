import sqlite3
from typing import List, Optional

from app.core.feed_urls import feed_key
from app.core.models import Subscription, SubscriptionCreate
from app.core.subscription_settings import resolve_subscription_row
from app.infra.database import get_db_connection


def _feed_identity(url: str) -> str:
    try:
        return feed_key(url)
    except (ValueError, UnicodeError):
        return url  # Preserve lookup compatibility for historical URLs.


class SubscriptionRepository:
    @staticmethod
    def _global_settings(conn) -> dict:
        row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
        return dict(row) if row else {}

    def _subscription_from_row(self, row, global_settings: dict) -> Subscription:
        return Subscription.model_validate(resolve_subscription_row(dict(row), global_settings))

    def create(
        self,
        sub: SubscriptionCreate,
        title: str,
        slug: str,
        *,
        image_url: str = None,
        description: str = None,
        retention_limit: int = 1,
        owner_user_id: int | None = None,
        inherit_retention: bool = True,
        source_type: str = "rss",
        source_external_id: str | None = None,
    ) -> Subscription:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                conn.execute("BEGIN IMMEDIATE")
                identity = _feed_identity(sub.feed_url)
                if any(
                    _feed_identity(row[0]) == identity
                    for row in conn.execute("SELECT feed_url FROM subscriptions")
                ):
                    raise ValueError("Subscription already exists")
                cursor.execute(
                    """
                    INSERT INTO subscriptions
                        (feed_url, title, slug, image_url, description, retention_limit, owner_user_id,
                         inherit_content_removal, inherit_retention, source_type, source_external_id,
                         inherit_default_features, inherit_custom_instructions, inherit_processing_workflow)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, 1, 1, 1)
                    """,
                    (
                        identity,
                        title,
                        slug,
                        image_url,
                        description,
                        retention_limit,
                        owner_user_id,
                        int(inherit_retention),
                        source_type,
                        source_external_id,
                    ),
                )
                sub_id = cursor.lastrowid
                if owner_user_id and owner_user_id > 0:
                    cursor.execute(
                        "INSERT OR IGNORE INTO user_subscriptions (user_id, subscription_id) VALUES (?, ?)",
                        (owner_user_id, sub_id),
                    )
                conn.commit()
                return self.get_by_id(sub_id)
            except sqlite3.IntegrityError:
                raise ValueError("Subscription already exists")

    def get_by_id(self, id: int) -> Optional[Subscription]:
        with get_db_connection() as conn:
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (id,)).fetchone()
            if row:
                return self._subscription_from_row(row, self._global_settings(conn))
            return None

    def get_all(
        self,
        user_id: int | None = None,
        only_user: bool = False,
        include_deleting: bool = False,
    ) -> List[Subscription]:
        with get_db_connection() as conn:
            deletion_filter = "" if include_deleting else " AND s.deletion_status IS NULL"
            if only_user and user_id and user_id > 0:
                rows = conn.execute(
                    f"""
                    SELECT s.*
                    FROM subscriptions s
                    JOIN user_subscriptions us ON us.subscription_id = s.id
                    WHERE us.user_id = ?
                    {deletion_filter}
                    ORDER BY s.title COLLATE NOCASE
                    """,
                    (user_id,),
                ).fetchall()
            else:
                where_clause = "" if include_deleting else " WHERE deletion_status IS NULL"
                rows = conn.execute(
                    f"SELECT * FROM subscriptions{where_clause} ORDER BY title COLLATE NOCASE"
                ).fetchall()
            global_settings = self._global_settings(conn)
            return [self._subscription_from_row(row, global_settings) for row in rows]

    def add_to_user_library(self, user_id: int | None, subscription_id: int) -> bool:
        if not user_id or user_id <= 0:
            return False
        with get_db_connection() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO user_subscriptions (user_id, subscription_id) VALUES (?, ?)",
                (user_id, subscription_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def remove_from_user_library(self, user_id: int | None, subscription_id: int) -> bool:
        if not user_id or user_id <= 0:
            return False
        with get_db_connection() as conn:
            cursor = conn.execute(
                "DELETE FROM user_subscriptions WHERE user_id = ? AND subscription_id = ?",
                (user_id, subscription_id),
            )
            conn.execute(
                "UPDATE subscriptions SET owner_user_id = NULL WHERE id = ? AND owner_user_id = ?",
                (subscription_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def is_in_user_library(self, user_id: int | None, subscription_id: int) -> bool:
        if not user_id or user_id <= 0:
            return False
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM user_subscriptions WHERE user_id = ? AND subscription_id = ?",
                (user_id, subscription_id),
            ).fetchone()
            return row is not None

    def count_user_library_members(self, subscription_id: int) -> int:
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count FROM user_subscriptions WHERE subscription_id = ?",
                (subscription_id,),
            ).fetchone()
            return int(row["count"]) if row else 0

    def get_owner_username(self, subscription_id: int) -> str | None:
        with get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT u.username
                FROM subscriptions s
                JOIN users u ON u.id = s.owner_user_id
                WHERE s.id = ?
                """,
                (subscription_id,),
            ).fetchone()
            return row["username"] if row else None

    def set_owner(self, subscription_id: int, owner_user_id: int | None) -> bool:
        with get_db_connection() as conn:
            if owner_user_id is not None:
                user = conn.execute(
                    "SELECT id FROM users WHERE id = ?",
                    (owner_user_id,),
                ).fetchone()
                if not user:
                    return False

            result = conn.execute(
                "UPDATE subscriptions SET owner_user_id = ? WHERE id = ?",
                (owner_user_id, subscription_id),
            )
            if result.rowcount == 0:
                return False

            if owner_user_id is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO user_subscriptions (user_id, subscription_id) VALUES (?, ?)",
                    (owner_user_id, subscription_id),
                )

            conn.commit()
            return True

    def get_by_url(self, url: str) -> Optional[Subscription]:
        with get_db_connection() as conn:
            row = conn.execute("SELECT * FROM subscriptions WHERE feed_url = ?", (url,)).fetchone()
            if row:
                return self._subscription_from_row(row, self._global_settings(conn))
            identity = _feed_identity(url)
            for row in conn.execute("SELECT * FROM subscriptions"):
                if _feed_identity(row["feed_url"]) == identity:
                    return self._subscription_from_row(row, self._global_settings(conn))
            return None

    def get_by_source_identity(
        self, source_type: str, external_id: str | None
    ) -> Optional[Subscription]:
        if not external_id:
            return None
        with get_db_connection() as conn:
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE source_type = ? AND source_external_id = ?",
                (source_type, external_id),
            ).fetchone()
            if row:
                return self._subscription_from_row(row, self._global_settings(conn))
            return None

    def available_slug(self, base_slug: str, source_external_id: str | None = None) -> str:
        candidate = base_slug or "podcast"
        with get_db_connection() as conn:
            if not conn.execute(
                "SELECT 1 FROM subscriptions WHERE slug = ?", (candidate,)
            ).fetchone():
                return candidate
            suffix = (source_external_id or "source")[-8:].lower()
            candidate = f"{candidate}-{suffix}"
            counter = 2
            while conn.execute(
                "SELECT 1 FROM subscriptions WHERE slug = ?", (candidate,)
            ).fetchone():
                candidate = f"{base_slug or 'podcast'}-{suffix}-{counter}"
                counter += 1
            return candidate

    def record_check_success(self, subscription_id: int, *, truncated: bool = False) -> None:
        with get_db_connection() as conn:
            conn.execute(
                """
                UPDATE subscriptions
                SET last_checked_at = CURRENT_TIMESTAMP,
                    last_check_error = NULL,
                    last_check_error_at = NULL,
                    source_truncated = ?
                WHERE id = ?
                """,
                (int(truncated), subscription_id),
            )
            conn.commit()

    def record_check_error(self, subscription_id: int, error: str) -> None:
        with get_db_connection() as conn:
            conn.execute(
                """
                UPDATE subscriptions
                SET last_check_error = ?, last_check_error_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (error[:1000], subscription_id),
            )
            conn.commit()

    def get_by_slug(self, slug: str) -> Optional[Subscription]:
        with get_db_connection() as conn:
            row = conn.execute("SELECT * FROM subscriptions WHERE slug = ?", (slug,)).fetchone()
            if row:
                return self._subscription_from_row(row, self._global_settings(conn))
            return None

    def begin_deletion(self, id: int) -> Optional[dict]:
        """Atomically deactivate a subscription and request cancellation of all work."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (id,)).fetchone()
            if not row:
                conn.commit()
                return None

            if row["deletion_status"] is None:
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET is_active = 0,
                        deletion_status = 'pending',
                        deletion_started_at = CURRENT_TIMESTAMP,
                        deletion_updated_at = CURRENT_TIMESTAMP,
                        deletion_error = NULL
                    WHERE id = ?
                    """,
                    (id,),
                )
                conn.execute(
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
                    WHERE subscription_id = ?
                    """,
                    (id,),
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'cancelled',
                        locked_at = NULL,
                        locked_by = NULL,
                        error = 'Cancelled because subscription deletion was requested',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE episode_id IN (
                        SELECT id FROM episodes WHERE subscription_id = ?
                    )
                      AND type = 'process_episode'
                      AND status IN ('queued', 'retry_scheduled', 'rate_limited')
                    """,
                    (id,),
                )
                conn.execute(
                    """
                    UPDATE jobs
                    SET error = 'Cancellation requested because subscription is being deleted',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE episode_id IN (
                        SELECT id FROM episodes WHERE subscription_id = ?
                    )
                      AND type = 'process_episode'
                      AND status = 'running'
                    """,
                    (id,),
                )

            conn.commit()
            current = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (id,)).fetchone()
            return dict(current) if current else None

    def count_running_deletion_jobs(self, id: int) -> int:
        with get_db_connection() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS count
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                WHERE e.subscription_id = ?
                  AND j.type = 'process_episode'
                  AND j.status = 'running'
                """,
                (id,),
            ).fetchone()
            return row["count"] if row else 0

    def list_pending_deletions(self) -> List[int]:
        with get_db_connection() as conn:
            rows = conn.execute(
                """
                SELECT id
                FROM subscriptions
                WHERE deletion_status IN ('pending', 'failed')
                   OR (
                       deletion_status = 'cleaning'
                       AND deletion_updated_at <= datetime(CURRENT_TIMESTAMP, '-5 minutes')
                   )
                ORDER BY deletion_started_at, id
                """
            ).fetchall()
            return [row["id"] for row in rows]

    def claim_deletion_cleanup(self, id: int) -> Optional[dict]:
        """Claim retryable physical cleanup after all running workers have acknowledged."""
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            running = conn.execute(
                """
                SELECT 1
                FROM jobs j
                JOIN episodes e ON e.id = j.episode_id
                WHERE e.subscription_id = ?
                  AND j.type = 'process_episode'
                  AND j.status = 'running'
                LIMIT 1
                """,
                (id,),
            ).fetchone()
            if running:
                conn.commit()
                return None

            cursor = conn.execute(
                """
                UPDATE subscriptions
                SET deletion_status = 'cleaning',
                    deletion_updated_at = CURRENT_TIMESTAMP,
                    deletion_error = NULL
                WHERE id = ?
                  AND (
                      deletion_status IN ('pending', 'failed')
                      OR (
                          deletion_status = 'cleaning'
                          AND deletion_updated_at <= datetime(CURRENT_TIMESTAMP, '-5 minutes')
                      )
                  )
                """,
                (id,),
            )
            if cursor.rowcount == 0:
                conn.commit()
                return None

            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (id,)).fetchone()
            conn.commit()
            return dict(row) if row else None

    def mark_deletion_failed(self, id: int, error: str) -> None:
        with get_db_connection() as conn:
            conn.execute(
                """
                UPDATE subscriptions
                SET deletion_status = 'failed',
                    deletion_updated_at = CURRENT_TIMESTAMP,
                    deletion_error = ?
                WHERE id = ?
                """,
                (error, id),
            )
            conn.commit()

    def delete(self, id: int):
        with get_db_connection() as conn:
            conn.execute(
                "DELETE FROM jobs WHERE episode_id IN (SELECT id FROM episodes WHERE subscription_id = ?)",
                (id,),
            )
            conn.execute("DELETE FROM episodes WHERE subscription_id = ?", (id,))
            conn.execute("DELETE FROM source_items WHERE subscription_id = ?", (id,))
            conn.execute("DELETE FROM user_subscriptions WHERE subscription_id = ?", (id,))
            conn.execute("DELETE FROM subscriptions WHERE id = ?", (id,))
            conn.commit()

    def update_settings(
        self,
        id: int,
        *,
        remove_ads: bool,
        remove_promos: bool,
        remove_intros: bool,
        remove_outros: bool,
        custom_instructions: str,
        append_summary: bool,
        append_title_intro: bool,
        ai_rewrite_description: bool,
        ai_audio_summary: bool,
        retention_days: int = 30,
        manual_retention_days: int = 14,
        retention_limit: int = 1,
        inherit_content_removal: bool | None = None,
        inherit_retention: bool | None = None,
        inherit_default_features: bool | None = None,
        inherit_custom_instructions: bool | None = None,
        watermark_artwork: bool | None = None,
        processing_workflow: str | None = None,
        inherit_processing_workflow: bool | None = None,
        remove_editorial_non_speech: bool | None = None,
        remove_non_editorial_non_speech: bool | None = None,
        minimum_retained_seconds: float | None = None,
        keep_whole_show: bool | None = None,
    ):
        from app.core.timeline import WORKFLOWS, threshold

        if processing_workflow is not None and processing_workflow not in WORKFLOWS:
            raise ValueError("Unknown processing workflow")
        if minimum_retained_seconds is not None:
            minimum_retained_seconds = threshold(minimum_retained_seconds)
        with get_db_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if keep_whole_show and inherit_retention:
                defaults = conn.execute(
                    "SELECT default_retention_limit,default_retention_days,default_manual_retention_days FROM app_settings WHERE id=1"
                ).fetchone()
                retention_limit, retention_days, manual_retention_days = defaults
                inherit_retention = False
            conn.execute(
                """
                UPDATE subscriptions 
                SET remove_ads = ?, 
                    remove_promos = ?, 
                    remove_intros = ?, 
                    remove_outros = ?, 
                    custom_instructions = ?,
                    append_summary = ?,
                    append_title_intro = ?,
                    ai_rewrite_description = ?,
                    ai_audio_summary = ?,
                    retention_days = ?,
                    manual_retention_days = ?,
                    retention_limit = ?,
                    inherit_content_removal = COALESCE(?, inherit_content_removal),
                    inherit_retention = COALESCE(?, inherit_retention),
                    inherit_default_features = COALESCE(?, inherit_default_features),
                    inherit_custom_instructions = COALESCE(?, inherit_custom_instructions),
                    watermark_artwork = COALESCE(?, watermark_artwork),
                    processing_workflow = COALESCE(?, processing_workflow),
                    inherit_processing_workflow = COALESCE(?, inherit_processing_workflow),
                    remove_editorial_non_speech = COALESCE(?, remove_editorial_non_speech),
                    remove_non_editorial_non_speech = COALESCE(?, remove_non_editorial_non_speech),
                    minimum_retained_seconds = COALESCE(?, minimum_retained_seconds)
                WHERE id = ?
            """,
                (
                    remove_ads,
                    remove_promos,
                    remove_intros,
                    remove_outros,
                    custom_instructions,
                    append_summary,
                    append_title_intro,
                    ai_rewrite_description,
                    ai_audio_summary,
                    retention_days,
                    manual_retention_days,
                    retention_limit,
                    None if inherit_content_removal is None else int(inherit_content_removal),
                    None if inherit_retention is None else int(inherit_retention),
                    None if inherit_default_features is None else int(inherit_default_features),
                    None
                    if inherit_custom_instructions is None
                    else int(inherit_custom_instructions),
                    None if watermark_artwork is None else int(watermark_artwork),
                    processing_workflow,
                    inherit_processing_workflow,
                    remove_editorial_non_speech,
                    remove_non_editorial_non_speech,
                    minimum_retained_seconds,
                    id,
                ),
            )
            if keep_whole_show is not None:
                conn.execute(
                    "UPDATE subscriptions SET keep_whole_show=?,inherit_retention=CASE WHEN ? THEN 0 ELSE inherit_retention END WHERE id=?",
                    (int(keep_whole_show), int(keep_whole_show), id),
                )
            conn.commit()
