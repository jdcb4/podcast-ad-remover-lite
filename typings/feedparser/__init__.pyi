"""Subset of feedparser's dynamic API used by the RSS adapter."""

class FeedParserDict(dict[str, object]):
    feed: FeedParserDict
    entries: list[FeedParserDict]
    bozo: bool
    bozo_exception: Exception
    title: str
    href: str
    image: FeedParserDict
    itunes_image: FeedParserDict

def parse(url_file_stream_or_string: bytes | str) -> FeedParserDict: ...
