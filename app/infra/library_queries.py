"""Typed library projections for dashboard cards and the public subscription page."""

from pydantic import BaseModel, ConfigDict

from app.infra.database import get_db_connection


class EpisodeCard(BaseModel):
    model_config = ConfigDict(strict=True)
    title: str
    published_date: str | None
    status: str
    ai_summary: str | None
    description: str | None


class DashboardCard(BaseModel):
    model_config = ConfigDict(strict=True)
    published: list[EpisodeCard]
    pub_date: str | None
    processing_count: int
    user_library_count: int


class PublishedTotals(BaseModel):
    model_config = ConfigDict(strict=True)
    count: int
    title: str | None
    pub_date: str | None


def dashboard_card(subscription_id: int) -> DashboardCard:
    with get_db_connection() as conn:
        published = conn.execute(
            """SELECT title, pub_date AS published_date, status, ai_summary, description
               FROM episodes
               WHERE subscription_id=? AND local_filename IS NOT NULL AND status!='ignored'
               ORDER BY pub_date DESC,id DESC LIMIT 10""",
            (subscription_id,),
        )
        counts = conn.execute(
            """SELECT MAX(pub_date) AS pub_date, COUNT(*) FILTER (WHERE status IN ('processing','pending')) AS processing_count,
                (SELECT COUNT(*) FROM user_subscriptions WHERE subscription_id=?) AS user_library_count
               FROM episodes WHERE subscription_id=?""",
            (subscription_id, subscription_id),
        ).fetchone()
        return DashboardCard.model_validate(
            {**dict(counts), "published": [dict(row) for row in published]}
        )


def published_totals(subscription_id: int) -> PublishedTotals:
    with get_db_connection() as conn:
        row = conn.execute(
            """SELECT COUNT(*) OVER () AS count,title,pub_date FROM episodes
               WHERE subscription_id=? AND local_filename IS NOT NULL AND status!='ignored'
               ORDER BY pub_date DESC,id DESC LIMIT 1""",
            (subscription_id,),
        ).fetchone()
        if row is None:
            return PublishedTotals(count=0, title=None, pub_date=None)
        return PublishedTotals.model_validate(dict(row))


def library_statistics(total_podcasts: int) -> dict[str, int | float]:
    with get_db_connection() as conn:
        totals = conn.execute("""
            SELECT COUNT(*) AS episodes, COALESCE(SUM(COALESCE(output_duration, duration)),0) AS seconds,
                   COALESCE(SUM(file_size),0) AS bytes
            FROM episodes WHERE local_filename IS NOT NULL AND status != 'ignored'
        """).fetchone()
    return {
        "podcasts": total_podcasts,
        "episodes": totals["episodes"],
        "hours": round(totals["seconds"] / 3600, 1),
        "size_gb": round(totals["bytes"] / 1024**3, 2),
    }
