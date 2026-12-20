"""Reviewed RSS replacement and restart-safe archive batches."""

import hashlib
import json
import time
from contextlib import nullcontext
from datetime import datetime
from sqlite3 import Connection
from typing import Any, Literal
from urllib.parse import urljoin
from uuid import uuid4

import feedparser
from httpx import HTTPError
from pydantic import BaseModel, TypeAdapter, ValidationError
from typing_extensions import TypedDict

from app.core.feed import FeedManager
from app.core.feed_urls import feed_key
from app.core.network_policy import subscription_access
from app.infra.database import get_db_connection

DISCOVERY_SECONDS = 120


class HistoryEntry(TypedDict):
    guid: str
    original_url: str
    title: str
    description: str
    duration: int
    pub_date: str | None
    file_size: int


class PreviewItem(TypedDict):
    entry: HistoryEntry
    episode_id: int | None
    status: Literal["eligible", "completed", "active", "excluded"]
    candidates: list[int]


class PreviewData(TypedDict):
    url: str
    items: list[PreviewItem]


class Preview(TypedDict):
    preview_id: str
    kind: str
    items: list[PreviewItem]
    counts: dict[str, int]
    total: int
    existing_episodes: list[dict[str, Any]]


class Confirmation(TypedDict):
    status: str
    batch_id: int | None


class FeedLink(BaseModel):
    rel: str = ""
    href: str = ""


class FeedMetadata(BaseModel):
    title: str
    links: list[FeedLink] = []


class ParsedFeed(BaseModel):
    bozo: bool
    feed: FeedMetadata


_entry = TypeAdapter(HistoryEntry)
_preview = TypeAdapter(PreviewData)


def discover_history(url: str) -> list[HistoryEntry]:
    entries: list[HistoryEntry] = []
    seen_pages: set[str] = set()
    seen_guids: dict[str, str] = {}
    size = 0
    started = time.monotonic()
    for _ in range(50):
        if time.monotonic() - started > DISCOVERY_SECONDS:
            raise ValueError("Discovery time limit reached; history is incomplete.")
        if url in seen_pages:
            raise ValueError("Feed pagination loops; history discovery is incomplete.")
        seen_pages.add(url)
        raw = FeedManager.fetch_page(url)
        size += len(raw)
        if size > 50 * 1024 * 1024:
            raise ValueError("History exceeds the 50 MiB discovery limit; nothing was queued.")
        parsed = feedparser.parse(raw)
        page = ParsedFeed.model_validate(parsed)
        if page.bozo or not page.feed.title:
            raise ValueError("The source did not return a valid podcast feed.")
        for fields in FeedManager.episodes_from_parsed(parsed):
            published = fields["pub_date"]
            fields["pub_date"] = published.isoformat() if isinstance(published, datetime) else None
            item = _entry.validate_python(fields, strict=True)
            if item["guid"] in seen_guids and seen_guids[item["guid"]] != item["original_url"]:
                raise ValueError(
                    "Feed contains conflicting duplicate GUIDs; history is incomplete."
                )
            if item["guid"] not in seen_guids:
                seen_guids[item["guid"]] = item["original_url"]
                entries.append(item)
        if len(entries) > 10000:
            raise ValueError("History exceeds 10,000 episodes; nothing was queued.")
        links = [x.href for x in page.feed.links if x.rel == "next" and x.href]
        if not links:
            return entries
        if len(set(links)) != 1:
            raise ValueError("Ambiguous feed pagination; nothing was queued.")
        url = urljoin(getattr(raw, "url", url), links[0])
    raise ValueError("History exceeds 50 pages; nothing was queued.")


def _subscription(conn: Connection, sub_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE id=? AND deletion_status IS NULL", (sub_id,)
    ).fetchone()
    if not row or row["source_type"] != "rss" or not row["is_active"]:
        raise ValueError("This action requires an active RSS podcast.")
    return dict(row)


def _fingerprint(conn: Connection, sub_id: int) -> str:
    sub = _subscription(conn, sub_id)
    for key in ("last_checked_at", "last_check_error", "last_check_error_at", "source_truncated"):
        sub.pop(key, None)
    data = [
        sub,
        [
            tuple(r)
            for r in conn.execute(
                "SELECT id,guid,original_url,status FROM episodes WHERE subscription_id=? ORDER BY id",
                (sub_id,),
            )
        ],
        [
            tuple(r)
            for r in conn.execute(
                "SELECT j.id,j.status FROM jobs j JOIN episodes e ON e.id=j.episode_id WHERE e.subscription_id=? ORDER BY j.id",
                (sub_id,),
            )
        ],
    ]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def _match(conn: Connection, sub_id: int, item: HistoryEntry) -> dict[str, Any] | None:
    rows = conn.execute(
        """SELECT e.* FROM episodes e WHERE e.subscription_id=? AND
        (e.guid=? OR e.id IN (SELECT episode_id FROM episode_source_aliases WHERE subscription_id=? AND guid=?))""",
        (sub_id, item["guid"], sub_id, item["guid"]),
    ).fetchall()
    if len(rows) > 1:
        raise ValueError(
            "Conflicting source identifiers require correction before changing this feed."
        )
    if len(rows) == 1:
        return dict(rows[0])
    rows = conn.execute(
        "SELECT * FROM episodes WHERE subscription_id=? AND original_url=?",
        (sub_id, item["original_url"]),
    ).fetchall()
    return dict(rows[0]) if len(rows) == 1 else None


def reconcile_batches(conn: Connection) -> None:
    conn.execute("""UPDATE archive_batches SET status='completed' WHERE status IN ('active','paused')
        AND NOT EXISTS (SELECT 1 FROM jobs WHERE archive_batch_id=archive_batches.id
        AND status IN ('queued','running','retry_scheduled','rate_limited'))""")


def preview(sub_id: int, kind: str, url: str | None = None) -> Preview:
    if kind not in ("archive", "feed"):
        raise ValueError("Unknown podcast operation.")
    with get_db_connection() as conn:
        sub = _subscription(conn, sub_id)
        fingerprint = _fingerprint(conn, sub_id)
    if kind == "feed" and not url:
        raise ValueError("Enter a replacement feed URL.")
    url = feed_key(url or "") if kind == "feed" else str(sub["feed_url"])
    if kind == "feed" and url == sub["feed_url"]:
        raise ValueError("Choose a different feed URL.")
    try:
        with (
            subscription_access(bool(sub["network_trusted"]))
            if kind == "archive"
            else nullcontext()
        ):
            entries = discover_history(url)
    except (ValueError, RuntimeError, HTTPError, OSError, OverflowError) as exc:
        # Network exceptions can include credential-bearing source URLs.
        raise ValueError(
            "Could not discover complete available RSS history. Check the URL, feed validity and discovery limits (50 pages / 10,000 episodes / 50 MiB / 120 seconds)."
        ) from exc
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if fingerprint != _fingerprint(conn, sub_id):
            raise ValueError("Podcast changed during discovery. Preview again.")
        reconcile_batches(conn)
        _available(conn, sub_id, kind, url)
        result: list[PreviewItem] = []
        used: set[int] = set()
        existing: list[dict[str, Any]] = (
            [
                dict(r)
                for r in conn.execute(
                    "SELECT id,title,pub_date FROM episodes WHERE subscription_id=? ORDER BY pub_date DESC,id",
                    (sub_id,),
                )
            ]
            if kind == "feed"
            else []
        )
        for item in entries:
            old = _match(conn, sub_id, item)
            if old and old["id"] in used:
                raise ValueError(
                    "Multiple feed entries match one episode. Resolve the feed identities first."
                )
            if old:
                used.add(old["id"])
            active = bool(
                old
                and conn.execute(
                    "SELECT 1 FROM jobs WHERE episode_id=? AND status IN ('queued','running','retry_scheduled','rate_limited')",
                    (old["id"],),
                ).fetchone()
            )
            status = (
                "completed"
                if old and old["status"] == "completed"
                else "active"
                if active
                else "excluded"
                if old and old["status"] in ("ignored", "deleted", "processing")
                else "eligible"
            )
            candidates: list[int] = []
            if kind == "feed" and not old:
                candidates = [
                    r["id"]
                    for r in existing
                    if r["title"].casefold().strip() == item["title"].casefold().strip()
                    or (
                        r["pub_date"]
                        and item["pub_date"]
                        and r["pub_date"][:10] == item["pub_date"][:10]
                    )
                ][:20]
            result.append(
                {
                    "entry": item,
                    "episode_id": old["id"] if old else None,
                    "status": status,
                    "candidates": candidates,
                }
            )
        token = uuid4().hex
        payload = {"url": url, "items": result}
        conn.execute("DELETE FROM podcast_previews WHERE expires_at<?", (int(time.time()),))
        conn.execute(
            "INSERT INTO podcast_previews VALUES(?,?,?,?,?,?)",
            (token, sub_id, kind, fingerprint, json.dumps(payload), int(time.time()) + 1800),
        )
        conn.commit()
    return {
        "preview_id": token,
        "kind": kind,
        "items": result,
        "counts": {
            s: sum(x["status"] == s for x in result)
            for s in ("completed", "active", "excluded", "eligible")
        },
        "total": len(result),
        "existing_episodes": existing,
    }


def _available(conn: Connection, sub_id: int, kind: str, url: str) -> None:
    if conn.execute(
        "SELECT 1 FROM archive_batches WHERE subscription_id=? AND status IN ('active','paused')",
        (sub_id,),
    ).fetchone():
        raise ValueError("Finish or cancel the existing archive batch first.")
    if kind == "feed":
        if conn.execute(
            "SELECT 1 FROM episodes WHERE subscription_id=? AND status='processing'", (sub_id,)
        ).fetchone():
            raise ValueError(
                "Wait for this podcast’s active processing to finish before changing its source."
            )
        if conn.execute(
            "SELECT 1 FROM jobs j JOIN episodes e ON e.id=j.episode_id WHERE e.subscription_id=? AND j.status IN ('queued','running','retry_scheduled','rate_limited')",
            (sub_id,),
        ).fetchone():
            raise ValueError(
                "Finish or cancel this podcast’s queued/running work before changing its source."
            )
        for row in conn.execute("SELECT id,feed_url FROM subscriptions WHERE id!=?", (sub_id,)):
            if feed_key(row["feed_url"]) == url:
                raise ValueError("Another podcast already uses this feed URL.")


def _review_choices(
    items: list[PreviewItem], kind: str, choices: dict[str, int | None], by_index: bool
) -> dict[str, int | None]:
    # Public references are scoped to a single preview. Publisher GUIDs can be private URLs.
    keys = {
        (str(index) if by_index else item["entry"]["guid"]): item["entry"]["guid"]
        for index, item in enumerate(items)
        if kind == "feed" and item["episode_id"] is None
    }
    if choices.keys() != keys.keys():
        raise ValueError("Review every unmatched entry before changing the feed.")
    return {guid: choices[key] for key, guid in keys.items()}


def confirm(
    sub_id: int, token: str, choices: dict[str, int | None] | None = None, *, by_index: bool = False
) -> Confirmation:
    from app.infra.jobs import enqueue_job

    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM podcast_previews WHERE id=? AND subscription_id=?", (token, sub_id)
        ).fetchone()
        if (
            not row
            or row["expires_at"] < time.time()
            or row["fingerprint"] != _fingerprint(conn, sub_id)
        ):
            raise ValueError("Preview expired or the podcast changed. Preview again.")
        kind = row["kind"]
        if kind not in ("archive", "feed"):
            raise ValueError("Unknown podcast operation.")
        try:
            payload = _preview.validate_json(row["payload"], strict=True)
        except ValidationError as exc:
            raise ValueError("Invalid preview. Preview again.") from exc
        choices = _review_choices(payload["items"], kind, choices or {}, by_index)
        reconcile_batches(conn)
        _available(conn, sub_id, kind, payload["url"])
        items = payload["items"]
        batch_id = None
        if kind == "archive":
            if not any(x["status"] == "eligible" for x in items):
                raise ValueError("There are no eligible episodes to process.")
            batch_id = conn.execute(
                "INSERT INTO archive_batches(subscription_id,status) VALUES(?,'active')", (sub_id,)
            ).lastrowid
            # Freeze the effective discovery window before disabling inheritance.
            conn.execute(
                """UPDATE subscriptions SET
                retention_limit=CASE WHEN inherit_retention THEN (SELECT default_retention_limit FROM app_settings WHERE id=1) ELSE retention_limit END,
                retention_days=CASE WHEN inherit_retention THEN (SELECT default_retention_days FROM app_settings WHERE id=1) ELSE retention_days END,
                manual_retention_days=CASE WHEN inherit_retention THEN (SELECT default_manual_retention_days FROM app_settings WHERE id=1) ELSE manual_retention_days END,
                keep_whole_show=1,inherit_retention=0 WHERE id=?""",
                (sub_id,),
            )
        items.sort(
            key=lambda x: (
                x["entry"]["pub_date"] is None,
                x["entry"]["pub_date"] or "",
                x["entry"]["guid"],
            )
        )
        used: set[int] = set()
        for position, item in enumerate(items):
            data, episode_id = item["entry"], item["episode_id"]
            if kind == "archive" and item["status"] != "eligible":
                continue
            if kind == "feed" and episode_id is None:
                episode_id = choices[data["guid"]]
                if (
                    episode_id is not None
                    and not conn.execute(
                        "SELECT 1 FROM episodes WHERE id=? AND subscription_id=?",
                        (episode_id, sub_id),
                    ).fetchone()
                ):
                    raise ValueError("Selected episode does not belong to this podcast.")
            if episode_id is not None and episode_id in used:
                raise ValueError("Two incoming entries cannot map to one episode.")
            if episode_id is None:
                episode_id = conn.execute(
                    """INSERT INTO episodes(subscription_id,guid,title,pub_date,original_url,duration,description,status,file_size,discovered_at)
                    VALUES(?,?,?,?,?,?,?,'unprocessed',?,CURRENT_TIMESTAMP)""",
                    (
                        sub_id,
                        data["guid"],
                        data["title"],
                        data["pub_date"],
                        data["original_url"],
                        data["duration"],
                        data["description"],
                        data["file_size"],
                    ),
                ).lastrowid
            if episode_id is None:
                raise RuntimeError("Failed to insert episode")
            used.add(episode_id)
            if kind == "feed":
                conn.execute(
                    "INSERT INTO episode_source_aliases VALUES(?,?,?) ON CONFLICT(subscription_id,guid) DO UPDATE SET episode_id=excluded.episode_id",
                    (sub_id, data["guid"], episode_id),
                )
                conn.execute(
                    "UPDATE episodes SET original_url=? WHERE id=?",
                    (data["original_url"], episode_id),
                )
            else:
                conn.execute(
                    "UPDATE episodes SET status='pending',next_retry_at=NULL,retry_count=0 WHERE id=?",
                    (episode_id,),
                )
                job_id = enqueue_job(conn, episode_id, priority=200)
                conn.execute(
                    "UPDATE jobs SET archive_batch_id=?,archive_position=? WHERE id=?",
                    (batch_id, position, job_id),
                )
        if kind == "feed":
            conn.execute(
                "UPDATE subscriptions SET feed_url=?,network_trusted=0,last_check_error=NULL WHERE id=?",
                (payload["url"], sub_id),
            )
        conn.execute("DELETE FROM podcast_previews WHERE id=?", (token,))
        conn.commit()
    return {"status": "ok", "batch_id": batch_id}


def batches(sub_id: int) -> list[dict[str, Any]]:
    with get_db_connection() as conn:
        reconcile_batches(conn)
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM archive_batches WHERE subscription_id=? ORDER BY id DESC LIMIT 10",
                (sub_id,),
            )
        ]
        for row in rows:
            row["counts"] = dict(
                conn.execute(
                    "SELECT status,count(*) FROM jobs WHERE archive_batch_id=? GROUP BY status",
                    (row["id"],),
                ).fetchall()
            )
        conn.commit()
        return rows


def control(sub_id: int, batch_id: int, action: str) -> dict[str, str]:
    if action not in ("pause", "resume", "cancel"):
        raise ValueError("Unknown batch action.")
    with get_db_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM archive_batches WHERE id=? AND subscription_id=?", (batch_id, sub_id)
        ).fetchone()
        if not row or row["status"] not in ("active", "paused"):
            raise ValueError("This batch is no longer active.")
        conn.execute(
            "UPDATE archive_batches SET status=? WHERE id=?",
            ({"pause": "paused", "resume": "active", "cancel": "cancelled"}[action], batch_id),
        )
        if action == "cancel":
            conn.execute(
                "UPDATE episodes SET status='unprocessed',next_retry_at=NULL WHERE id IN (SELECT episode_id FROM jobs WHERE archive_batch_id=? AND status IN ('queued','retry_scheduled','rate_limited'))",
                (batch_id,),
            )
            conn.execute(
                "UPDATE jobs SET status='cancelled',updated_at=CURRENT_TIMESTAMP WHERE archive_batch_id=? AND status IN ('queued','retry_scheduled','rate_limited')",
                (batch_id,),
            )
        conn.commit()
    return {"status": "ok"}
