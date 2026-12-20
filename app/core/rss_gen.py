import logging
import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import uuid4
from xml.etree.ElementTree import Element, SubElement, tostring

from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.config import settings
from app.core.feed_privacy import is_safe_guid, public_text
from app.core.media_storage import key_for
from app.core.models import Subscription
from app.core.podcast_titles import podcast_feed_title
from app.core.publication import atomic_write, serialized_feed
from app.core.unified_feed import resolve_unified_feed_settings
from app.infra.published_audio import AUDIO_TYPES, valid_audio_key
from app.infra.repository import EpisodeRepository, SubscriptionRepository

logger = logging.getLogger(__name__)


class _CDATA(str):
    """Mark element text that must be serialized as an XML CDATA section."""


def cdata(text: str) -> _CDATA:
    return _CDATA(text or "")


def serialize_rss(rss: Element) -> str:
    replacements: list[tuple[Element, str, str]] = []
    try:
        for element in rss.iter():
            if isinstance(element.text, _CDATA):
                original = element.text
                token = f"PODCAST_AD_REMOVER_CDATA_{uuid4().hex}"
                replacements.append((element, original, token))
                element.text = token

        xml_str = tostring(rss, encoding="unicode")
    finally:
        for element, original, _token in replacements:
            element.text = original

    for _element, original, token in replacements:
        safe_text = str(original).replace("]]>", "]]]]><![CDATA[>")
        xml_str = xml_str.replace(token, f"<![CDATA[{safe_text}]]>")

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_str


class MissingFeed(LookupError):
    """No account owns this personal feed."""


class UnsafeFeed(ValueError):
    """A public feed could not be built without disclosing private data."""


class FeedEpisode(BaseModel):
    """Validated projection of the episode and optional joined subscription columns."""

    model_config = ConfigDict(
        strict=True, extra="ignore", frozen=True, hide_input_in_errors=True, allow_inf_nan=False
    )
    id: int | None = None
    subscription_id: int
    title: str
    podcast_title: str | None = None
    guid: str
    published_guid: str | None = None
    pub_date: str | datetime | None = None
    original_url: str
    local_filename: str
    file_size: int | None = None
    duration: float | None = None
    output_duration: float | None = None
    description: str | None = None
    ai_summary: str | None = None


@dataclass(frozen=True)
class FeedSnapshot:
    path: str
    xml: str


def get_feed_base_url(global_settings: dict[str, object]) -> str:
    from app.core.utils import get_lan_ip

    external = global_settings.get("app_external_url")
    base_url = external.strip() if isinstance(external, str) else ""
    if not base_url:
        base_url = settings.BASE_URL
        if "localhost" in base_url or "127.0.0.1" in base_url:
            lan_ip = get_lan_ip()
            if lan_ip and lan_ip != "localhost":
                base_url = re.sub(
                    r"(https?://)(localhost|127\.0\.0\.1)", rf"\g<1>{lan_ip}", base_url
                )
    parts = urlsplit(base_url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or "\\" in base_url
        or any(c.isspace() for c in base_url)
        or parts.port == 0
    ):
        raise UnsafeFeed("Invalid public feed base URL")
    return base_url.rstrip("/")


def _local_artwork(sub: Subscription | None, base_url: str) -> str | None:
    if not sub or not sub.watermark_artwork or not sub.watermarked_image_path:
        return None
    path = Path(sub.watermarked_image_path)
    if path.suffix not in {".png", ".jpg"} or not path.is_file():
        return None
    version = (sub.watermarked_image_hash or "current")[:12]
    if not re.fullmatch("[a-f0-9]+", version):
        version = "current"
    return f"{base_url}/artwork/{sub.id}{path.suffix}?v={version}"


def _append_item(
    channel: Element,
    episode: FeedEpisode,
    sub: Subscription | None,
    *,
    base_url: str,
    unified: bool,
    include_name: bool = False,
) -> None:
    guid = episode.published_guid or episode.guid
    source_urls = (episode.original_url, getattr(sub, "feed_url", ""))
    if not is_safe_guid(guid, source_urls=source_urls):
        raise UnsafeFeed(f"Episode {episode.id} needs review before publishing its historical GUID")
    key = key_for(episode.local_filename)
    suffix = Path(key).suffix.lower()
    if not valid_audio_key(key, published_guid=guid):
        raise UnsafeFeed(f"Episode {episode.id} has an unsupported publication path")
    item = SubElement(channel, "item")
    title = episode.title
    if include_name and episode.podcast_title:
        title = f"[{episode.podcast_title}] {title}"
    SubElement(item, "title").text = public_text(title)
    SubElement(item, "guid", isPermaLink="false").text = guid
    if episode.pub_date:
        date = episode.pub_date
        SubElement(item, "pubDate").text = format_datetime(
            datetime.fromisoformat(date) if isinstance(date, str) else date
        )
    duration = episode.output_duration or episode.duration
    if duration:
        SubElement(item, "itunes:duration").text = str(round(duration))
    enclosure = SubElement(item, "enclosure")
    enclosure.set("url", f"{base_url}/audio/{quote(key, safe='/:')}")
    enclosure.set("type", AUDIO_TYPES[suffix])
    if episode.file_size:
        enclosure.set("length", str(episode.file_size))
    description = episode.ai_summary or episode.description or ""
    if unified:
        if episode.podcast_title:
            description = f"From: {episode.podcast_title}\n\n" + description
        artwork = _local_artwork(sub, base_url)
        if artwork:
            SubElement(item, "itunes:image", href=artwork)
    SubElement(item, "description").text = cdata(public_text(description))


def _save(name: str, rss: Element) -> FeedSnapshot:
    if not name or name in {".", ".."} or any(c in name for c in "/\\:\x00"):
        raise UnsafeFeed("Invalid feed name")
    path = str(Path(settings.FEEDS_DIR) / f"{name}.xml")
    xml = serialize_rss(rss)
    atomic_write(path, xml)
    return FeedSnapshot(path, xml)


def _channel() -> tuple[Element, Element]:
    rss = Element(
        "rss", {"version": "2.0", "xmlns:itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
    )
    return rss, SubElement(rss, "channel")


def _episode(row: object) -> FeedEpisode:
    try:
        return FeedEpisode.model_validate(row)
    except ValidationError:
        raise UnsafeFeed("Stored episode metadata cannot be published") from None


class RSSGenerator:
    def __init__(self) -> None:
        self.sub_repo = SubscriptionRepository()
        self.ep_repo = EpisodeRepository()

    def generate_feed(self, subscription_id: int) -> str | None:
        snapshot = self.individual_snapshot(subscription_id)
        return snapshot.path if snapshot else None

    @serialized_feed
    def individual_snapshot(self, subscription_id: int) -> FeedSnapshot | None:
        from app.core.utils import get_global_settings

        sub = self.sub_repo.get_by_id(subscription_id)
        if not sub or not sub.slug or sub.deletion_status:
            return None
        values = get_global_settings()
        base_url = get_feed_base_url(values)
        episodes = [
            _episode(r) for r in self.ep_repo.get_completed_by_subscription(subscription_id)
        ]
        rss, channel = _channel()
        title = sub.title or sub.slug
        SubElement(channel, "title").text = public_text(podcast_feed_title(title, values))
        description = f"Ad-free version of {title}"
        if sub.description:
            description += f"\n\n{sub.description}"
        elif episodes:
            description += f"\n\nLatest: {episodes[0].title}"
        SubElement(channel, "description").text = public_text(description)
        SubElement(channel, "link").text = base_url
        image = _local_artwork(sub, base_url)
        if image:
            SubElement(channel, "itunes:image", href=image)
        for ep in episodes:
            _append_item(channel, ep, sub, base_url=base_url, unified=False)
        return _save(sub.slug, rss)

    def generate_unified_feed(self, user_id: int | None = None) -> str:
        return self.unified_snapshot(user_id).path

    @serialized_feed
    def unified_snapshot(self, user_id: int | None = None) -> FeedSnapshot:
        from app.core.utils import get_global_settings

        if user_id is not None:
            from app.infra.accounts import user_exists

            if not user_exists(user_id):
                raise MissingFeed
        values = get_global_settings()
        base_url = get_feed_base_url(values)
        feed = resolve_unified_feed_settings(values, base_url)
        episodes = self.ep_repo.get_completed_with_subscription_info(user_id=user_id)
        subscriptions = {sub.id: sub for sub in self.sub_repo.get_all()}
        rss, channel = _channel()
        SubElement(channel, "title").text = public_text(feed["title"])
        SubElement(channel, "description").text = public_text(feed["description"])
        SubElement(channel, "link").text = base_url
        # This is the operator's explicitly configured public artwork, never a source feed image.
        SubElement(channel, "itunes:image", href=feed["artwork_url"])
        for row in episodes:
            episode = _episode(row)
            _append_item(
                channel,
                episode,
                subscriptions.get(episode.subscription_id),
                base_url=base_url,
                unified=True,
                include_name=feed["include_podcast_name"],
            )
        name = "unified" if user_id is None else f"unified-user-{user_id}"
        return _save(name, rss)
