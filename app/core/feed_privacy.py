"""Only public metadata belongs in generated feeds, including historical snapshots."""

import html
import re
from urllib.parse import unquote, urlsplit

# Source feeds can embed links in HTML attributes, escaped HTML and plain text.
_LINK = re.compile(r"""(?i)(?:https?:)?//[^\s"'<>]+""")
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
# Match the entire literal publisher ID. Decoding before this check could hide
# extra fields or turn an encoded path into an apparently public identifier.
_PUBLISHER_ID = re.compile(
    r"gid://art19-episode-locator/V0/[A-Za-z0-9_-]{43}"
    r"|https?://www\.podquiz\.com/quiz\.php\?q=pq/[1-9][0-9]{0,7}"
    r"|https://lexfridman\.com/\?p=[1-9][0-9]{0,7}"
)


def public_text(value: str) -> str:
    text = _INVALID_XML.sub("", value)
    # Decode only for detection. Keep ordinary titles and markup byte-for-byte.
    filtered = _LINK.sub("[link removed]", text)
    return "[link removed]" if _LINK.search(html.unescape(unquote(filtered))) else filtered


def is_safe_guid(guid: str, *, source_urls: tuple[str, ...] = ()) -> bool:
    """Opaque IDs, URNs and public permalinks can remain stable across upgrades."""
    if not guid.strip() or _INVALID_XML.search(guid):
        return False
    text = unquote(html.unescape(guid)).strip()
    for url in source_urls:
        source = unquote(html.unescape(url)).strip()
        if source and text.partition("#")[0].casefold() == source.partition("#")[0].casefold():
            return False
    if _PUBLISHER_ID.fullmatch(guid) or not _LINK.search(text):
        return True
    try:
        parts = urlsplit(text)
        return (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and parts.username is None
            and not any(c.isspace() for c in parts.netloc)
            and "\\" not in text
            and parts.port != 0
            and not parts.query
            and "=" not in parts.fragment
            and "?" not in parts.fragment
            and not _LINK.search(parts.path + parts.fragment)
        )
    except ValueError:
        return False


def public_guid(guid: str, episode_id: int, *, source_urls: tuple[str, ...] = ()) -> str:
    """Choose an opaque public ID only at first publication, never on a historical read."""
    if is_safe_guid(guid, source_urls=source_urls):
        return guid
    if episode_id <= 0:
        raise ValueError("A public identifier requires a persisted episode")
    return f"urn:podcast-ad-remover-lite:episode:{episode_id}"
