import asyncio

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.core.sources import resolve_source


class DirectoryItem(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    title: str | None = Field(None, alias="collectionName")
    feed_url: str | None = Field(None, alias="feedUrl")
    image: str | None = Field(None, alias="artworkUrl600")
    description: str | None = Field(None, alias="artistName")


class DirectoryResponse(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    results: list[DirectoryItem]


class PodcastSearcher:
    BASE_URL = "https://itunes.apple.com/search"

    @staticmethod
    async def search(term: str, limit: int = 10) -> list[dict[str, object]]:
        """Resolve RSS URLs or search podcasts through iTunes."""
        if term.strip().lower().startswith(("https://", "http://")):
            source = await asyncio.to_thread(resolve_source, term.strip())
            return [
                {
                    "title": source.title,
                    "feed_url": source.canonical_url,
                    "image": source.image_url,
                    "description": source.description,
                    "source_type": source.source_type,
                    "source_external_id": source.external_id,
                }
            ]
        params = {"term": term, "media": "podcast", "entity": "podcast", "limit": limit}

        async with httpx.AsyncClient() as client:
            try:
                resp = await client.get(PodcastSearcher.BASE_URL, params=params, timeout=10.0)
                resp.raise_for_status()
                data = DirectoryResponse.model_validate(resp.json())
                return [
                    {**item.model_dump(), "source_type": "rss", "source_external_id": None}
                    for item in data.results
                ]
            except (ValueError, httpx.HTTPError) as e:
                raise ValueError(
                    "Podcast search is unavailable. Try again or paste a direct RSS URL."
                ) from e
